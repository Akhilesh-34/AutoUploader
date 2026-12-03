import json
from pathlib import Path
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

from core.ollama_client import OllamaClient, OllamaError
from core.video_analyzer import VideoAnalysisError, VideoAnalyzer


class OllamaCheckWorker(QThread):
    """Runs Ollama connection, model discovery, or verification off the UI thread."""

    finished_signal = pyqtSignal(dict)
    error_signal = pyqtSignal(str)

    def __init__(self, client: OllamaClient, mode: str, cfg: Dict[str, Any]):
        super().__init__()
        self.client = client
        self.mode = mode
        self.cfg = cfg

    def run(self):
        try:
            if self.mode == "connection":
                conn = self.client.check_connection()
                models = self.client.list_models() if conn["connected"] else []
                self.finished_signal.emit({"mode": "connection", "connection": conn, "models": models})
            elif self.mode == "models":
                models = self.client.list_models()
                self.finished_signal.emit({"mode": "models", "models": models})
            elif self.mode == "verify":
                ollama_cfg = self.cfg.get("ollama", {})
                results = self.client.verify_configured_models(
                    ollama_cfg.get("analysis_model", "llava"),
                    ollama_cfg.get("metadata_model", "qwen2.5:7b"),
                    ollama_cfg.get("decision_model", "qwen2.5:7b"),
                )
                self.finished_signal.emit({"mode": "verify", "verification": results})
        except OllamaError as exc:
            self.error_signal.emit(str(exc))
        except Exception as exc:
            self.error_signal.emit(str(exc))


class VideoAnalysisWorker(QThread):
    """Runs Phase 2 video analysis for one or more job IDs off the UI thread."""

    progress_signal = pyqtSignal(int, str, str)
    finished_signal = pyqtSignal(int, int)

    def __init__(self, db, client: OllamaClient, cfg: Dict[str, Any], root_dir: Path, job_ids: List[int]):
        super().__init__()
        self.db = db
        self.client = client
        self.cfg = cfg
        self.root_dir = root_dir
        self.job_ids = list(job_ids)

    def run(self):
        analyzer = VideoAnalyzer(self.db, self.client, self.cfg, self.root_dir)
        succeeded = 0
        failed = 0

        def on_progress(job_id: int, status: str, message: str):
            self.progress_signal.emit(job_id, status, message)

        for job_id in self.job_ids:
            try:
                analyzer.analyze_job(job_id, progress_cb=on_progress)
                succeeded += 1
            except VideoAnalysisError:
                failed += 1
            except Exception:
                failed += 1

        self.finished_signal.emit(succeeded, failed)


class AnalysisReportDialog(QDialog):
    """Displays a structured AI video analysis report and raw JSON."""

    def __init__(self, job: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"AI Analysis Report — {job['filename']}")
        self.resize(760, 620)
        layout = QVBoxLayout(self)

        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        raw_json = job["analysis_json"] or ""
        raw_resp = job["analysis_raw_response"] or ""
        status = job["analysis_status"] or "PENDING"
        err = job["analysis_error"] or ""

        video_info = (
            f"Duration: {job['video_duration'] or 'N/A'}s | "
            f"Resolution: {job['resolution'] or 'N/A'} | "
            f"FPS: {job['frame_rate'] or 'N/A'} | "
            f"Frames: {job['extracted_frame_count'] or 0} | "
            f"Model: {job['selected_ai_model'] or 'N/A'}"
        )

        parsed: Dict[str, Any] = {}
        if raw_json:
            try:
                parsed = json.loads(raw_json)
            except json.JSONDecodeError:
                parsed = {}

        if status == "ANALYSIS_COMPLETED" and parsed:
            structured = QWidget()
            form = QFormLayout(structured)
            info_lbl = QLabel(video_info)
            info_lbl.setWordWrap(True)
            form.addRow("Video info", info_lbl)

            fields = [
                ("Main subject", "main_subject"),
                ("Video category", "video_category"),
                ("Scene description", "scene_description"),
                ("Visual transformation or action", "visual_transformation_or_action"),
                ("Important objects", "important_objects"),
                ("Background and environment", "background_and_environment"),
                ("Dominant colours", "dominant_colours"),
                ("Visual style", "visual_style"),
                ("Beginning-to-ending progression", "beginning_to_ending_progression"),
                ("Most interesting visual moment", "most_interesting_visual_moment"),
                ("Suggested YouTube Shorts content angle", "suggested_youtube_shorts_content_angle"),
                ("Potential content-quality issues", "potential_content_quality_issues"),
                ("Confidence level", "confidence_level"),
            ]
            for label, key in fields:
                val = parsed.get(key, "Not provided")
                if isinstance(val, (list, dict)):
                    val = json.dumps(val, indent=2)
                lbl = QLabel(str(val))
                lbl.setWordWrap(True)
                form.addRow(label, lbl)
            tabs.addTab(structured, "Structured Report")

        # Error / Diagnostics tab
        diag_tab = QWidget()
        diag_form = QFormLayout(diag_tab)
        diag_form.addRow("Analysis status", QLabel(status))
        diag_form.addRow("Selected model", QLabel(str(job["selected_ai_model"] or "None")))
        diag_form.addRow("Extracted frames", QLabel(str(job["extracted_frame_count"] or 0)))
        diag_form.addRow("Raw model output", QLabel("Available" if raw_resp else "None received"))
        err_lbl = QLabel(err or ("None" if status == "ANALYSIS_COMPLETED" else "Analysis has not completed yet."))
        err_lbl.setWordWrap(True)
        diag_form.addRow("Failure reason", err_lbl)

        suggestion = "No action needed."
        if status != "ANALYSIS_COMPLETED":
            if "multimodal" in err.lower() or "vision" in err.lower():
                suggestion = (
                    "The selected model does not support images. Install/select a vision-capable "
                    "model (e.g. `ollama pull llava`), save it, and click 'Retry Failed Analysis'."
                )
            elif "connect" in err.lower() or "refused" in err.lower():
                suggestion = "Ensure Ollama is running (`ollama serve`) and click 'Test Connection'."
            else:
                suggestion = "Review the failure reason and raw output, then click 'Retry Failed Analysis'."
        sug_lbl = QLabel(suggestion)
        sug_lbl.setWordWrap(True)
        diag_form.addRow("Suggested action", sug_lbl)
        tabs.addTab(diag_tab, "Error / Diagnostics")

        # Raw JSON tab
        raw_tab = QWidget()
        raw_layout = QVBoxLayout(raw_tab)
        raw_edit = QTextEdit()
        raw_edit.setReadOnly(True)
        raw_edit.setPlainText(raw_json or raw_resp or "No model response was received.")
        raw_layout.addWidget(raw_edit)
        tabs.addTab(raw_tab, "Raw JSON")

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)
