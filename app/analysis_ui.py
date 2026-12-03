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

        # Structured tab
        structured = QWidget()
        form = QFormLayout(structured)

        video_info = (
            f"Duration: {job['video_duration'] or 'N/A'}s | "
            f"Resolution: {job['resolution'] or 'N/A'} | "
            f"FPS: {job['frame_rate'] or 'N/A'} | "
            f"Frames: {job['extracted_frame_count'] or 0} | "
            f"Model: {job['selected_ai_model'] or 'N/A'}"
        )
        info_lbl = QLabel(video_info)
        info_lbl.setWordWrap(True)
        form.addRow("Video info", info_lbl)

        parsed: Dict[str, Any] = {}
        raw_json = job["analysis_json"] or ""
        if raw_json:
            try:
                parsed = json.loads(raw_json)
            except json.JSONDecodeError:
                parsed = {}

        fields = [
            ("Main subject", "main_subject"),
            ("Category", "video_category"),
            ("Scene description", "scene_description"),
            ("Transformation / action", "visual_transformation_or_action"),
            ("Important objects", "important_objects"),
            ("Visual style", "visual_style"),
            ("Beginning-to-ending progression", "beginning_to_ending_progression"),
            ("Interesting moments", "most_interesting_visual_moment"),
            ("Content-quality issues", "potential_content_quality_issues"),
            ("Confidence level", "confidence_level"),
        ]
        for label, key in fields:
            val = parsed.get(key, "N/A")
            if isinstance(val, (list, dict)):
                val = json.dumps(val, indent=2)
            lbl = QLabel(str(val))
            lbl.setWordWrap(True)
            form.addRow(label, lbl)

        tabs.addTab(structured, "Structured Report")

        # Raw JSON tab
        raw_tab = QWidget()
        raw_layout = QVBoxLayout(raw_tab)
        raw_edit = QTextEdit()
        raw_edit.setReadOnly(True)
        raw_edit.setPlainText(raw_json or job["analysis_raw_response"] or "No JSON available.")
        raw_layout.addWidget(raw_edit)
        tabs.addTab(raw_tab, "Raw JSON")

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)
