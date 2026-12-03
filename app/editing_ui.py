import json
from typing import Any, Dict, List

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.editing_planner import EditingPlanError, EditingPlanner
from core.ollama_client import OllamaClient
from core.renderer import RenderEngine, RenderError


class EditingPlanWorker(QThread):
    """Runs Phase 3 editing-plan generation off the UI thread."""

    progress_signal = pyqtSignal(int, str, str)
    finished_signal = pyqtSignal(int, int)

    def __init__(self, db, client: OllamaClient, cfg: Dict[str, Any], job_ids: List[int]):
        super().__init__()
        self.db = db
        self.client = client
        self.cfg = cfg
        self.job_ids = list(job_ids)

    def run(self):
        planner = EditingPlanner(self.db, self.client, self.cfg)
        succeeded = 0
        failed = 0

        def on_progress(job_id: int, status: str, message: str):
            self.progress_signal.emit(job_id, status, message)

        for job_id in self.job_ids:
            try:
                planner.generate_plan(job_id, progress_cb=on_progress)
                succeeded += 1
            except EditingPlanError:
                failed += 1
            except Exception:
                failed += 1

        self.finished_signal.emit(succeeded, failed)


class EditingPlanDialog(QDialog):
    """Displays a structured AI editing plan, diagnostics, and raw JSON."""

    def __init__(self, job: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"AI Editing Plan — {job['filename']}")
        self.resize(780, 620)
        layout = QVBoxLayout(self)

        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        raw_plan = job["editing_plan_json"] or ""
        raw_resp = job["editing_plan_raw_response"] or ""
        status = job["editing_plan_status"] or "PENDING"
        err = job["editing_plan_error"] or ""

        parsed: Dict[str, Any] = {}
        if raw_plan:
            try:
                parsed = json.loads(raw_plan)
            except json.JSONDecodeError:
                parsed = {}

        if status in {"PLAN_READY", "APPROVED", "REJECTED"} and parsed:
            plan_tab = QWidget()
            form = QFormLayout(plan_tab)
            form.addRow("Editing required", QLabel("Yes" if parsed.get("editing_required") else "No (Preserve original)"))

            for label, key in (
                ("Overall assessment", "overall_assessment"),
                ("Preservation notes", "preservation_notes"),
                ("Detected issues", "detected_issues"),
                ("Confidence level", "confidence_level"),
                ("Target aspect ratio", "target_aspect_ratio"),
                ("Estimated output duration (s)", "estimated_output_duration_seconds"),
            ):
                val = parsed.get(key, "Not provided")
                if isinstance(val, (list, dict)):
                    val = json.dumps(val, indent=2)
                lbl = QLabel(str(val))
                lbl.setWordWrap(True)
                form.addRow(label, lbl)

            actions = parsed.get("recommended_actions") or []
            action_lines = []
            for a in actions:
                ts = ""
                if a.get("start_time_seconds") is not None or a.get("end_time_seconds") is not None:
                    ts = f" [{a.get('start_time_seconds')}s -> {a.get('end_time_seconds')}s]"
                action_lines.append(
                    f"- {a.get('action_type')}{ts} (risk: {a.get('risk_level')}): {a.get('reason')}"
                )
            actions_lbl = QLabel("\n".join(action_lines) if action_lines else "None")
            actions_lbl.setWordWrap(True)
            form.addRow("Recommended actions", actions_lbl)

            tabs.addTab(plan_tab, "Editing Plan")

        diag_tab = QWidget()
        diag_form = QFormLayout(diag_tab)
        diag_form.addRow("Plan status", QLabel(status))
        diag_form.addRow("Decision model", QLabel(str(job["selected_decision_model"] or "None")))
        diag_form.addRow("Raw model output", QLabel("Available" if raw_resp else "None received"))
        err_lbl = QLabel(err or ("None" if status == "PLAN_READY" else "Plan has not been generated yet."))
        err_lbl.setWordWrap(True)
        diag_form.addRow("Failure reason", err_lbl)
        tabs.addTab(diag_tab, "Diagnostics")

        raw_tab = QWidget()
        raw_layout = QVBoxLayout(raw_tab)
        raw_edit = QTextEdit()
        raw_edit.setReadOnly(True)
        raw_edit.setPlainText(raw_plan or raw_resp or "No editing plan JSON available.")
        raw_layout.addWidget(raw_edit)
        tabs.addTab(raw_tab, "Raw JSON")

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)


class RenderWorker(QThread):
    """Runs Phase 3.2A FFmpeg rendering off the UI thread."""

    progress_signal = pyqtSignal(int, str, str)
    finished_signal = pyqtSignal(int, int, str)

    def __init__(self, db, cfg: Dict[str, Any], root_dir, job_ids: List[int], require_approval: bool = True):
        super().__init__()
        self.db = db
        self.cfg = cfg
        self.root_dir = root_dir
        self.job_ids = list(job_ids)
        self.require_approval = require_approval

    def run(self):
        engine = RenderEngine(self.db, self.cfg, self.root_dir)
        succeeded = 0
        failed = 0
        summaries: List[str] = []

        def on_progress(job_id: int, status: str, message: str):
            self.progress_signal.emit(job_id, status, message)

        for job_id in self.job_ids:
            try:
                report = engine.render_job(
                    job_id, require_approval=self.require_approval, overwrite=True, progress_cb=on_progress
                )
                succeeded += 1
                mode = report.get("technical_validation", {}).get("mode", "RENDER")
                summaries.append(f"Job {job_id} ({mode}): OK")
            except RenderError as exc:
                failed += 1
                summaries.append(f"Job {job_id}: FAILED ({exc})")
            except Exception as exc:
                failed += 1
                summaries.append(f"Job {job_id}: FAILED ({exc})")

        self.finished_signal.emit(succeeded, failed, "\n".join(summaries))


class RenderReportDialog(QDialog):
    """Displays technical render validation results and raw JSON."""

    def __init__(self, job: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Render Report — {job['filename']}")
        self.resize(780, 620)
        layout = QVBoxLayout(self)

        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        raw_report = job["render_report_json"] or ""
        status = job["render_status"] or "NOT_RENDERED"
        err = job["render_error"] or ""

        parsed: Dict[str, Any] = {}
        if raw_report:
            try:
                parsed = json.loads(raw_report)
            except json.JSONDecodeError:
                parsed = {}

        summary_tab = QWidget()
        form = QFormLayout(summary_tab)
        form.addRow("Render status", QLabel(status))
        form.addRow("Output path", QLabel(str(job["render_output_path"] or "None")))
        if parsed:
            form.addRow("Source duration (s)", QLabel(str(parsed.get("source_duration"))))
            form.addRow("Output duration (s)", QLabel(str(parsed.get("output_duration"))))
            form.addRow("Source resolution", QLabel(str(parsed.get("source_resolution"))))
            form.addRow("Output resolution", QLabel(str(parsed.get("output_resolution"))))
            form.addRow("Source SHA-256", QLabel(str(parsed.get("source_sha256"))))
            form.addRow("Output SHA-256", QLabel(str(parsed.get("output_sha256"))))
            form.addRow("Technical validation", QLabel(json.dumps(parsed.get("technical_validation"))))
            form.addRow(
                "Human visual inspection",
                QLabel("Required (technical metadata alone does not verify visual quality)"),
            )
        if err:
            err_lbl = QLabel(err)
            err_lbl.setWordWrap(True)
            form.addRow("Render error", err_lbl)
        tabs.addTab(summary_tab, "Render Summary")

        raw_tab = QWidget()
        raw_layout = QVBoxLayout(raw_tab)
        raw_edit = QTextEdit()
        raw_edit.setReadOnly(True)
        raw_edit.setPlainText(raw_report or err or "No render report available.")
        raw_layout.addWidget(raw_edit)
        tabs.addTab(raw_tab, "Raw JSON")

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)
