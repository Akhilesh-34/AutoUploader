import copy
import json
import os
import sys
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QLineEdit, QFileDialog, QTableWidget, QTableWidgetItem,
    QMessageBox, QFrame, QHeaderView, QTabWidget, QFormLayout, QCheckBox,
    QComboBox, QDoubleSpinBox, QSpinBox, QGroupBox
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"
sys.path.insert(0, str(ROOT))
from database.db import JobDatabase
from core.scanner import scan_videos, sha256_file
from core.ollama_client import OllamaClient
from app.analysis_ui import AnalysisReportDialog, OllamaCheckWorker, VideoAnalysisWorker
from app.editing_ui import EditingPlanDialog, EditingPlanWorker, RenderReportDialog, RenderWorker
from app.resolve_ui import ResolveTab
from core.resolve_integration.otio_exporter import OTIOExportError, export_otio_timeline
from core.resolve_integration.resolve_bridge_client import get_bridge_status, write_canary_script
from core.resolve_integration.resolve_detector import detect_resolve

DEFAULT_CONFIG = {
    "folders": {
        "raw": "storage/input",
        "final": "storage/final",
        "music": "storage/music",
        "assets": "storage/assets",
        "processing": "storage/processing",
        "published": "storage/published",
        "failed": "storage/failed",
        "render_tests": "storage/render_tests",
        "recursive_scan": False,
    },
    "ffmpeg": {
        "ffmpeg_path": "",
        "ffprobe_path": "",
    },
    "ollama": {
        "base_url": "http://localhost:11434",
        "analysis_model": "qwen2.5vl:7b",
        "metadata_model": "qwen3.5:4b",
        "decision_model": "qwen3.5:4b",
        "request_timeout_seconds": 180,
        "num_ctx": 8192,
    },
    "analysis": {
        "frame_interval_seconds": 5,
        "max_frames": 20,
        "max_frame_dimension": 768,
        "max_frames_per_request": 3,
        "batch_size": 3,
        "auto_analyze_on_scan": False,
    },
    "video": {
        "target_aspect_ratio": "9:16",
        "max_duration_seconds": 180,
        "watermark_filename": "watermark.png",
        "watermark_position": "bottom-right",
        "watermark_opacity": 0.85,
    },
    "music": {
        "auto_select": True,
        "default_music_volume": 0.18,
        "avoid_reusing_track_until_exhausted": True,
    },
    "youtube": {
        "visibility": "public",
        "category": "22",
        "made_for_kids": False,
    },
    "cleanup": {
        "delete_raw_after_verified_upload": True,
        "delete_final_after_verified_upload": True,
        "require_confirmation": True,
        "use_recycle_bin_when_supported": True,
        "keep_upload_manifest": True,
    },
}

def load_config(config_path: Path = CONFIG_PATH):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if config_path.exists():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for section, values in loaded.items():
                    if isinstance(values, dict) and isinstance(cfg.get(section), dict):
                        cfg[section].update(values)
                    else:
                        cfg[section] = values
        except (OSError, json.JSONDecodeError):
            pass
    return cfg

def validate_config(cfg):
    if not isinstance(cfg, dict) or not cfg:
        raise ValueError("Configuration must be a non-empty dictionary.")
    for section in ("folders", "ollama", "video", "music", "youtube", "cleanup"):
        if section not in cfg or not isinstance(cfg[section], dict):
            raise ValueError(f"Missing or invalid configuration section: '{section}'.")

def save_config(cfg, config_path: Path = CONFIG_PATH):
    validate_config(cfg)
    payload = json.dumps(cfg, indent=2)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = config_path.with_suffix(".tmp")
    try:
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, config_path)
        reloaded = json.loads(config_path.read_text(encoding="utf-8"))
        if reloaded != cfg:
            raise ValueError("Configuration verification failed after writing to disk.")
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

def absolute_path(value):
    text = str(value or "").strip()
    if not text:
        return str(ROOT)
    p = Path(text).expanduser()
    return str((ROOT / p).resolve()) if not p.is_absolute() else str(p.resolve())

class Dashboard(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.db = JobDatabase(ROOT / "database" / "autouploader.sqlite3")
        self._active_analysis_jobs = set()
        self._active_editing_jobs = set()
        self._ollama_worker = None
        self._analysis_worker = None
        self._editing_worker = None
        self._render_worker = None
        self.setWindowTitle("AutoUploader")
        self.resize(1180, 790)
        self.setMinimumSize(980, 650)
        self.setStyleSheet("""
            QMainWindow, QWidget { background:#FFFAF3; color:#2B1B1E; font-family:Segoe UI; font-size:10pt; }
            QLabel#brand { font-size:27px; font-weight:750; color:#2B1B1E; }
            QLabel#muted { color:#7A5C61; }
            QFrame#panel, QGroupBox { background:#FFF2DB; border:1px solid #FFE5BF; border-radius:10px; }
            QGroupBox { margin-top:12px; padding:12px; font-weight:650; }
            QGroupBox::title { subcontrol-origin:margin; left:12px; padding:0 5px; }
            QPushButton { background:#F62440; color:#FFFFFF; border:0; border-radius:7px; padding:8px 13px; font-weight:650; }
            QPushButton:hover { background:#FF4760; }
            QPushButton:disabled { background:#FFE5BF; color:#9E8287; }
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background:#FFFAF3; border:1px solid #FFE5BF; border-radius:6px; padding:7px; color:#2B1B1E; }
            QTableWidget { background:#FFFAF3; alternate-background-color:#FFF2DB; gridline-color:#FFE5BF; border:1px solid #FFE5BF; color:#2B1B1E; }
            QHeaderView::section { background:#FFE5BF; color:#2B1B1E; padding:8px; border:0; font-weight:650; }
            QTabWidget::pane { border:1px solid #FFE5BF; border-radius:8px; background:#FFFAF3; }
            QTabBar::tab { background:#FFF2DB; color:#7A5C61; padding:10px 18px; margin-right:3px; border-top-left-radius:6px; border-top-right-radius:6px; border:1px solid #FFE5BF; }
            QTabBar::tab:selected { background:#FFE5BF; color:#2B1B1E; font-weight:650; }
            QCheckBox { spacing:8px; }
        """)
        self._build()

    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(24,20,24,20)
        outer.setSpacing(14)

        head = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("AutoUploader")
        title.setObjectName("brand")
        sub = QLabel("AI-powered video transformation and YouTube publishing workflow")
        sub.setObjectName("muted")
        title_box.addWidget(title)
        title_box.addWidget(sub)
        head.addLayout(title_box)
        head.addStretch()
        self.scan_button = QPushButton("Scan raw folder")
        self.scan_button.clicked.connect(self.scan_folder)
        head.addWidget(self.scan_button)
        outer.addLayout(head)

        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        self._dashboard_tab()
        self._ai_analysis_tab()
        self._ai_editing_tab()
        self._resolve_tab()
        self.tabs.addTab(ResolveTab(ROOT, self), "DaVinci Resolve")
        self._folders_tab()
        self._ai_tab()
        self._workflow_tab()
        self._publishing_tab()
        self._cleanup_tab()

        note = QLabel("Phase 1: configurable UI, local settings and duplicate-aware queue. AI analysis, Resolve editing and publishing are future phases.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        outer.addWidget(note)
        self.refresh_jobs()

    def panel(self, title_text=None):
        f = QFrame()
        f.setObjectName("panel")
        l = QVBoxLayout(f)
        l.setContentsMargins(15,13,15,13)
        if title_text:
            t = QLabel(title_text)
            t.setStyleSheet("font-weight:700;")
            l.addWidget(t)
        return f, l

    def stat(self, name):
        f, l = self.panel()
        a = QLabel(name)
        a.setObjectName("muted")
        v = QLabel("0")
        v.setStyleSheet("font-size:26px;font-weight:750;")
        l.addWidget(a)
        l.addWidget(v)
        f.value_label = v
        return f

    def _dashboard_tab(self):
        page = QWidget()
        l = QVBoxLayout(page)
        cards = QHBoxLayout()
        self.total_card = self.stat("TRACKED VIDEOS")
        self.queued_card = self.stat("QUEUED")
        self.published_card = self.stat("PUBLISHED")
        self.failed_card = self.stat("FAILED")
        for c in [self.total_card,self.queued_card,self.published_card,self.failed_card]:
            cards.addWidget(c)
        l.addLayout(cards)
        f, fl = self.panel("Processing queue")
        self.table = QTableWidget(0,5)
        self.table.setHorizontalHeaderLabels(["ID","Raw video","Status","Upload verified","Updated"])
        self.table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4,QHeaderView.ResizeMode.ResizeToContents)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        fl.addWidget(self.table)
        l.addWidget(f,1)
        self.tabs.addTab(page,"Dashboard")

    def _ai_analysis_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)

        # Ollama Status Panel
        status_panel, status_layout = self.panel("Ollama status")
        info_row = QHBoxLayout()
        self.ollama_conn_label = QLabel("Status: Not checked")
        self.ollama_url_label = QLabel(f"URL: {self.cfg['ollama']['base_url']}")
        self.ollama_count_label = QLabel("Installed models: -")
        self.ollama_model_label = QLabel(f"Analysis model: {self.cfg['ollama']['analysis_model']}")
        for lbl in (self.ollama_conn_label, self.ollama_url_label, self.ollama_count_label, self.ollama_model_label):
            info_row.addWidget(lbl)
        status_layout.addLayout(info_row)

        self.ollama_verify_label = QLabel("Verification: Not verified")
        self.ollama_verify_label.setObjectName("muted")
        self.ollama_verify_label.setWordWrap(True)
        status_layout.addWidget(self.ollama_verify_label)

        btn_row = QHBoxLayout()
        self.btn_test_conn = QPushButton("Test Connection")
        self.btn_refresh_models = QPushButton("Refresh Models")
        self.btn_verify_models = QPushButton("Verify Configured Models")
        self.btn_test_conn.clicked.connect(lambda: self._run_ollama_check("connection"))
        self.btn_refresh_models.clicked.connect(lambda: self._run_ollama_check("models"))
        self.btn_verify_models.clicked.connect(lambda: self._run_ollama_check("verify"))
        for b in (self.btn_test_conn, self.btn_refresh_models, self.btn_verify_models):
            btn_row.addWidget(b)
        self.vision_model_combo = QComboBox()
        self.vision_model_combo.setMinimumWidth(180)
        self.vision_model_combo.addItem(self.cfg["ollama"]["analysis_model"])
        self.btn_use_model = QPushButton("Use Selected Model")
        self.btn_use_model.clicked.connect(self._use_selected_vision_model)
        btn_row.addWidget(self.vision_model_combo)
        btn_row.addWidget(self.btn_use_model)
        btn_row.addStretch()
        status_layout.addLayout(btn_row)
        layout.addWidget(status_panel)

        # Video Analysis Queue
        queue_panel, queue_layout = self.panel("Video analysis queue")
        self.analysis_table = QTableWidget(0, 6)
        self.analysis_table.setHorizontalHeaderLabels(
            ["ID", "Filename", "Status", "Duration (s)", "Frames", "Result"]
        )
        self.analysis_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.analysis_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.analysis_table.setAlternatingRowColors(True)
        self.analysis_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.analysis_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        queue_layout.addWidget(self.analysis_table)

        action_row = QHBoxLayout()
        self.btn_analyze_selected = QPushButton("Analyse Selected Video")
        self.btn_analyze_pending = QPushButton("Analyse Pending Videos")
        self.btn_retry_failed = QPushButton("Retry Failed Analysis")
        self.btn_view_report = QPushButton("View Analysis Report")
        self.btn_analyze_selected.clicked.connect(self.analyze_selected_video)
        self.btn_analyze_pending.clicked.connect(self.analyze_pending_videos)
        self.btn_retry_failed.clicked.connect(self.retry_failed_analyses)
        self.btn_view_report.clicked.connect(self.view_analysis_report)
        for b in (self.btn_analyze_selected, self.btn_analyze_pending, self.btn_retry_failed, self.btn_view_report):
            action_row.addWidget(b)
        action_row.addStretch()
        queue_layout.addLayout(action_row)

        render_row = QHBoxLayout()
        self.btn_approve_plan = QPushButton("Approve Plan")
        self.btn_render_approved = QPushButton("Render Approved Plan")
        self.btn_validate_renderer = QPushButton("Validate Renderer on Copies")
        self.btn_view_render_report = QPushButton("View Render Report")
        self.btn_open_render_folder = QPushButton("Open Test Output Folder")
        self.btn_approve_plan.clicked.connect(self.approve_selected_plan)
        self.btn_render_approved.clicked.connect(self.render_approved_plan)
        self.btn_validate_renderer.clicked.connect(self.validate_renderer_on_copies)
        self.btn_view_render_report.clicked.connect(self.view_render_report)
        self.btn_open_render_folder.clicked.connect(self.open_test_output_folder)
        for b in (
            self.btn_approve_plan,
            self.btn_render_approved,
            self.btn_validate_renderer,
            self.btn_view_render_report,
            self.btn_open_render_folder,
        ):
            render_row.addWidget(b)
        render_row.addStretch()
        queue_layout.addLayout(render_row)

        self.analysis_progress_label = QLabel("Idle")
        self.analysis_progress_label.setObjectName("muted")
        queue_layout.addWidget(self.analysis_progress_label)
        layout.addWidget(queue_panel, 1)

        self.tabs.addTab(page, "AI Analysis")

    def _ai_editing_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)

        queue_panel, queue_layout = self.panel("AI editing plan queue (Phase 2 completed videos)")
        self.editing_table = QTableWidget(0, 6)
        self.editing_table.setHorizontalHeaderLabels(
            ["ID", "Filename", "Plan Status", "Decision Model", "Render Status", "Result"]
        )
        self.editing_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.editing_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.editing_table.setAlternatingRowColors(True)
        self.editing_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.editing_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        queue_layout.addWidget(self.editing_table)

        action_row = QHBoxLayout()
        self.btn_gen_plan = QPushButton("Generate Editing Plan")
        self.btn_gen_pending_plans = QPushButton("Generate Plans for Pending Videos")
        self.btn_retry_plans = QPushButton("Retry Failed Plans")
        self.btn_view_plan = QPushButton("View Editing Plan")
        self.btn_gen_plan.clicked.connect(self.generate_selected_editing_plan)
        self.btn_gen_pending_plans.clicked.connect(self.generate_pending_editing_plans)
        self.btn_retry_plans.clicked.connect(self.retry_failed_editing_plans)
        self.btn_view_plan.clicked.connect(self.view_editing_plan)
        for b in (self.btn_gen_plan, self.btn_gen_pending_plans, self.btn_retry_plans, self.btn_view_plan):
            action_row.addWidget(b)
        action_row.addStretch()
        queue_layout.addLayout(action_row)

        render_row = QHBoxLayout()
        self.btn_approve_plan = QPushButton("Approve Plan")
        self.btn_render_approved = QPushButton("Render Approved Plan")
        self.btn_validate_renderer = QPushButton("Validate Renderer on Copies")
        self.btn_view_render_report = QPushButton("View Render Report")
        self.btn_open_render_folder = QPushButton("Open Test Output Folder")
        self.btn_approve_plan.clicked.connect(self.approve_selected_plan)
        self.btn_render_approved.clicked.connect(self.render_approved_plan)
        self.btn_validate_renderer.clicked.connect(self.validate_renderer_on_copies)
        self.btn_view_render_report.clicked.connect(self.view_render_report)
        self.btn_open_render_folder.clicked.connect(self.open_test_output_folder)
        for b in (
            self.btn_approve_plan,
            self.btn_render_approved,
            self.btn_validate_renderer,
            self.btn_view_render_report,
            self.btn_open_render_folder,
        ):
            render_row.addWidget(b)
        render_row.addStretch()
        queue_layout.addLayout(render_row)

        self.editing_progress_label = QLabel("Idle")
        self.editing_progress_label.setObjectName("muted")
        queue_layout.addWidget(self.editing_progress_label)
        layout.addWidget(queue_panel, 1)

        self.tabs.addTab(page, "AI Editing")

    def _resolve_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)

        det_panel, det_layout = self.panel("DaVinci Resolve 21.0 Free Detection & Bridge")
        info = detect_resolve()
        bridge = get_bridge_status()
        status_txt = (
            f"Installed: {'Yes' if info['installed'] else 'No'} | "
            f"Edition: {info['edition'] or 'Unknown'} | "
            f"Version: {info['version'] or 'Unconfirmed'} | "
            f"Executable: {info['executable_path'] or 'Not found'}"
        )
        self.resolve_status_label = QLabel(status_txt)
        self.resolve_status_label.setWordWrap(True)
        det_layout.addWidget(self.resolve_status_label)

        self.resolve_bridge_label = QLabel(f"Experimental bridge: {bridge['message']}")
        self.resolve_bridge_label.setObjectName("muted")
        self.resolve_bridge_label.setWordWrap(True)
        det_layout.addWidget(self.resolve_bridge_label)
        layout.addWidget(det_panel)

        exp_panel, exp_layout = self.panel("OTIO Timeline Handoff (storage/resolve_projects/)")
        self.resolve_job_combo = QComboBox()
        exp_layout.addWidget(self.resolve_job_combo)

        btn_row = QHBoxLayout()
        self.btn_export_otio = QPushButton("Export OTIO Timeline")
        self.btn_open_resolve_folder = QPushButton("Open Exported Project Folder")
        self.btn_write_canary = QPushButton("Create Diagnostic Canary Script")
        self.btn_export_otio.clicked.connect(self.export_selected_otio)
        self.btn_open_resolve_folder.clicked.connect(self.open_resolve_projects_folder)
        self.btn_write_canary.clicked.connect(self.create_resolve_canary)
        for b in (self.btn_export_otio, self.btn_open_resolve_folder, self.btn_write_canary):
            btn_row.addWidget(b)
        btn_row.addStretch()
        exp_layout.addLayout(btn_row)

        instructions = QLabel(
            "Import instructions: Open DaVinci Resolve 21.0 Free -> create a 9:16 vertical timeline -> "
            "File > Import > Timeline... -> select the exported .otio file -> verify clip is online and render manually."
        )
        instructions.setObjectName("muted")
        instructions.setWordWrap(True)
        exp_layout.addWidget(instructions)
        layout.addWidget(exp_panel)
        layout.addStretch()

        self.tabs.addTab(page, "Resolve Prototype")

    def _folder_field(self, form, label, key, is_file=False):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0,0,0,0)
        edit = QLineEdit(str(self.cfg["folders"].get(key,"")))
        btn = QPushButton("Browse")
        def browse():
            if is_file:
                path, _ = QFileDialog.getOpenFileName(self,"Choose file","", "Images (*.png *.jpg *.jpeg *.webp);;All files (*.*)")
            else:
                path = QFileDialog.getExistingDirectory(self,"Choose folder",absolute_path(edit.text()))
            if path:
                edit.setText(path)
        btn.clicked.connect(browse)
        h.addWidget(edit,1); h.addWidget(btn)
        form.addRow(label,row)
        return edit

    def _folders_tab(self):
        page = QWidget()
        l = QVBoxLayout(page)
        f, fl = self.panel("Workspace folders")
        form = QFormLayout()
        self.folder_edits = {}
        for label,key in [
            ("Raw videos folder","raw"),("Final exports folder","final"),
            ("Background music folder","music"),("Assets folder (watermark, overlays)","assets")
        ]:
            self.folder_edits[key] = self._folder_field(form,label,key)
        fl.addLayout(form)
        self.recursive_scan = QCheckBox("Scan subfolders recursively")
        self.recursive_scan.setChecked(bool(self.cfg["folders"].get("recursive_scan", False)))
        fl.addWidget(self.recursive_scan)
        hint = QLabel("Choose folders on your computer. These locations are saved in config.json and used by later processing phases.")
        hint.setObjectName("muted"); hint.setWordWrap(True)
        fl.addWidget(hint)
        l.addWidget(f)
        f2, f2l = self.panel("Internal working folders")
        f2l.addWidget(QLabel("Processing, Published, Failed and Logs folders are managed inside this project directory."))
        l.addWidget(f2)
        save = QPushButton("Save folder settings")
        save.clicked.connect(self.save_folder_settings)
        l.addWidget(save,alignment=Qt.AlignmentFlag.AlignRight)
        l.addStretch()
        self.tabs.addTab(page,"Folders")

    def _ai_tab(self):
        page=QWidget(); l=QVBoxLayout(page)
        f,fl=self.panel("Ollama connection")
        form=QFormLayout()
        self.ollama_url=QLineEdit(self.cfg["ollama"]["base_url"])
        self.analysis_model=QLineEdit(self.cfg["ollama"]["analysis_model"])
        self.metadata_model=QLineEdit(self.cfg["ollama"]["metadata_model"])
        self.decision_model=QLineEdit(self.cfg["ollama"]["decision_model"])
        self.ollama_timeout = QSpinBox()
        self.ollama_timeout.setRange(60, 1800)
        self.ollama_timeout.setSingleStep(30)
        self.ollama_timeout.setValue(int(self.cfg["ollama"].get("request_timeout_seconds", 600)))
        form.addRow("Ollama URL",self.ollama_url)
        form.addRow("Video analysis model",self.analysis_model)
        form.addRow("Title & description model",self.metadata_model)
        form.addRow("Editing decision model",self.decision_model)
        form.addRow("Ollama Request Timeout (seconds)", self.ollama_timeout)
        fl.addLayout(form)
        msg=QLabel("Model names must match models installed in Ollama. Suggested roles: a vision-capable model for frame analysis and a text model for metadata and editing decisions.")
        msg.setObjectName("muted"); msg.setWordWrap(True); fl.addWidget(msg)
        l.addWidget(f)
        save=QPushButton("Save AI settings"); save.clicked.connect(self.save_ai_settings)
        l.addWidget(save,alignment=Qt.AlignmentFlag.AlignRight); l.addStretch()
        self.tabs.addTab(page,"AI Models")

    def _workflow_tab(self):
        page=QWidget(); l=QVBoxLayout(page)
        f,fl=self.panel("Video and branding defaults")
        form=QFormLayout()
        self.ratio=QComboBox(); self.ratio.addItems(["9:16","1:1","16:9"])
        self.ratio.setCurrentText(self.cfg["video"]["target_aspect_ratio"])
        self.duration=QSpinBox(); self.duration.setRange(1,600); self.duration.setValue(self.cfg["video"]["max_duration_seconds"])
        self.watermark_pos=QComboBox(); self.watermark_pos.addItems(["bottom-right","bottom-left","top-right","top-left","center"])
        self.watermark_pos.setCurrentText(self.cfg["video"]["watermark_position"])
        self.opacity=QDoubleSpinBox(); self.opacity.setRange(0.05,1.0); self.opacity.setSingleStep(.05); self.opacity.setValue(self.cfg["video"]["watermark_opacity"])
        self.music_volume=QDoubleSpinBox(); self.music_volume.setRange(0,1); self.music_volume.setSingleStep(.05); self.music_volume.setValue(self.cfg["music"]["default_music_volume"])
        self.auto_music=QCheckBox("Let AI choose a suitable track from my music folder")
        self.auto_music.setChecked(self.cfg["music"]["auto_select"])
        form.addRow("Target aspect ratio",self.ratio)
        form.addRow("Maximum duration (seconds)",self.duration)
        form.addRow("Watermark position",self.watermark_pos)
        form.addRow("Watermark opacity",self.opacity)
        form.addRow("Background music volume",self.music_volume)
        form.addRow("",self.auto_music)
        fl.addLayout(form); l.addWidget(f)
        save=QPushButton("Save workflow settings"); save.clicked.connect(self.save_workflow_settings)
        l.addWidget(save,alignment=Qt.AlignmentFlag.AlignRight); l.addStretch()
        self.tabs.addTab(page,"Basic Settings")

    def _publishing_tab(self):
        page=QWidget(); l=QVBoxLayout(page)
        f,fl=self.panel("YouTube publishing defaults")
        form=QFormLayout()
        self.visibility=QComboBox(); self.visibility.addItems(["public","unlisted","private"])
        self.visibility.setCurrentText(self.cfg["youtube"]["visibility"])
        self.kids=QCheckBox("This channel's uploads are made for kids")
        self.kids.setChecked(self.cfg["youtube"]["made_for_kids"])
        self.category=QLineEdit(self.cfg["youtube"]["category"])
        form.addRow("Default visibility",self.visibility)
        form.addRow("YouTube category ID",self.category)
        form.addRow("",self.kids)
        fl.addLayout(form)
        warning=QLabel("Public is selected as requested. Later phases will add OAuth consent and an upload preview. The application will not publish until YouTube authentication is configured.")
        warning.setObjectName("muted"); warning.setWordWrap(True); fl.addWidget(warning)
        l.addWidget(f)
        save=QPushButton("Save publishing settings"); save.clicked.connect(self.save_publishing_settings)
        l.addWidget(save,alignment=Qt.AlignmentFlag.AlignRight); l.addStretch()
        self.tabs.addTab(page,"YouTube")

    def _cleanup_tab(self):
        page=QWidget(); l=QVBoxLayout(page)
        f,fl=self.panel("After successful YouTube upload")
        self.delete_raw=QCheckBox("Delete raw source video")
        self.delete_raw.setChecked(self.cfg["cleanup"]["delete_raw_after_verified_upload"])
        self.delete_final=QCheckBox("Delete final edited export")
        self.delete_final.setChecked(self.cfg["cleanup"]["delete_final_after_verified_upload"])
        self.require_confirm=QCheckBox("Ask for confirmation before deleting files")
        self.require_confirm.setChecked(self.cfg["cleanup"]["require_confirmation"])
        self.recycle=QCheckBox("Use Recycle Bin where supported (recommended)")
        self.recycle.setChecked(self.cfg["cleanup"]["use_recycle_bin_when_supported"])
        self.manifest=QCheckBox("Keep upload history and fingerprints after deleting videos")
        self.manifest.setChecked(self.cfg["cleanup"]["keep_upload_manifest"])
        for w in [self.delete_raw,self.delete_final,self.require_confirm,self.recycle,self.manifest]:
            fl.addWidget(w)
        safety=QLabel("Safety rule: files must never be deleted just because an upload was attempted. Cleanup is permitted only after YouTube confirms the uploaded video ID and the local database successfully records the public URL. The source fingerprint remains in the database to prevent duplicate uploads.")
        safety.setWordWrap(True); safety.setObjectName("muted"); fl.addWidget(safety)
        l.addWidget(f)
        save=QPushButton("Save cleanup settings"); save.clicked.connect(self.save_cleanup_settings)
        l.addWidget(save,alignment=Qt.AlignmentFlag.AlignRight); l.addStretch()
        self.tabs.addTab(page,"Cleanup")

    def _persist_config(self, candidate_cfg: dict, success_message: str) -> bool:
        try:
            save_config(candidate_cfg)
            self.cfg = load_config()
            QMessageBox.information(self, "Saved", success_message)
            return True
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", f"Could not save settings:\n{exc}")
            return False

    def save_folder_settings(self):
        candidate = copy.deepcopy(self.cfg)
        for key, edit in self.folder_edits.items():
            val = edit.text().strip()
            if not val:
                QMessageBox.warning(self, "Invalid folder", f"The '{key}' folder path cannot be empty.")
                return
            candidate["folders"][key] = val
        candidate["folders"]["recursive_scan"] = self.recursive_scan.isChecked()
        self._persist_config(candidate, "Folder settings saved.")

    def save_ai_settings(self):
        candidate = copy.deepcopy(self.cfg)
        candidate["ollama"].update({
            "base_url": self.ollama_url.text().strip(),
            "analysis_model": self.analysis_model.text().strip(),
            "metadata_model": self.metadata_model.text().strip(),
            "decision_model": self.decision_model.text().strip(),
            "request_timeout_seconds": self.ollama_timeout.value(),
        })
        if self._persist_config(candidate, "Ollama settings saved."):
            if hasattr(self, "ollama_url_label"):
                self.ollama_url_label.setText(f"URL: {self.cfg['ollama']['base_url']}")
            if hasattr(self, "ollama_model_label"):
                self.ollama_model_label.setText(f"Analysis model: {self.cfg['ollama']['analysis_model']}")
            if hasattr(self, "vision_model_combo"):
                self.vision_model_combo.setCurrentText(self.cfg["ollama"]["analysis_model"])

    def save_workflow_settings(self):
        candidate = copy.deepcopy(self.cfg)
        candidate["video"].update({
            "target_aspect_ratio": self.ratio.currentText(),
            "max_duration_seconds": self.duration.value(),
            "watermark_position": self.watermark_pos.currentText(),
            "watermark_opacity": self.opacity.value(),
        })
        candidate["music"].update({
            "auto_select": self.auto_music.isChecked(),
            "default_music_volume": self.music_volume.value(),
        })
        self._persist_config(candidate, "Basic settings saved.")

    def save_publishing_settings(self):
        candidate = copy.deepcopy(self.cfg)
        candidate["youtube"].update({
            "visibility": self.visibility.currentText(),
            "category": self.category.text().strip(),
            "made_for_kids": self.kids.isChecked(),
        })
        self._persist_config(candidate, "YouTube settings saved.")

    def save_cleanup_settings(self):
        candidate = copy.deepcopy(self.cfg)
        candidate["cleanup"].update({
            "delete_raw_after_verified_upload": self.delete_raw.isChecked(),
            "delete_final_after_verified_upload": self.delete_final.isChecked(),
            "require_confirmation": self.require_confirm.isChecked(),
            "use_recycle_bin_when_supported": self.recycle.isChecked(),
            "keep_upload_manifest": self.manifest.isChecked(),
        })
        self._persist_config(candidate, "Cleanup settings saved.")

    def scan_folder(self):
        try:
            raw = absolute_path(self.cfg["folders"]["raw"])
            recursive = bool(self.cfg["folders"].get("recursive_scan", False))
            videos = scan_videos(raw, recursive=recursive)
            added=0
            for video in videos:
                fingerprint=sha256_file(video)
                if self.db.add_video(video,fingerprint):
                    added+=1
            self.refresh_jobs()
            QMessageBox.information(self,"Scan complete",f"Found {len(videos)} video(s). Added {added} new unique video(s).\nDuplicates are skipped using SHA-256 fingerprints.")
        except Exception as e:
            QMessageBox.critical(self,"Scan failed",str(e))

    def _ollama_client(self):
        ollama_cfg = self.cfg.get("ollama", {})
        return OllamaClient(
            base_url=ollama_cfg.get("base_url", "http://localhost:11434"),
            timeout=int(ollama_cfg.get("request_timeout_seconds", 600)),
        )

    def _run_ollama_check(self, mode: str):
        if self._ollama_worker and self._ollama_worker.isRunning():
            return
        self.ollama_verify_label.setText("Checking Ollama...")
        self._ollama_worker = OllamaCheckWorker(self._ollama_client(), mode, self.cfg)
        self._ollama_worker.finished_signal.connect(self._on_ollama_check_done)
        self._ollama_worker.error_signal.connect(self._on_ollama_check_error)
        self._ollama_worker.start()

    def _on_ollama_check_done(self, data: dict):
        mode = data.get("mode")
        if mode == "connection":
            conn = data["connection"]
            models = data.get("models", [])
            if conn["connected"]:
                self.ollama_conn_label.setText(f"Status: Connected (v{conn.get('version') or '?'})")
                self.ollama_count_label.setText(f"Installed models: {len(models)}")
                self.ollama_verify_label.setText("Connection OK.")
            else:
                self.ollama_conn_label.setText("Status: Disconnected")
                self.ollama_count_label.setText("Installed models: 0")
                self.ollama_verify_label.setText(f"Error: {conn.get('error')}")
        elif mode == "models":
            models = data.get("models", [])
            names = [m["name"] for m in models]
            self.vision_model_combo.clear()
            if names:
                self.vision_model_combo.addItems(names)
                cur = self.cfg["ollama"]["analysis_model"]
                if cur in names:
                    self.vision_model_combo.setCurrentText(cur)
            self.ollama_conn_label.setText("Status: Ollama connected")
            self.ollama_count_label.setText(f"Installed models: {len(models)}")
            self.ollama_verify_label.setText(f"Models: {', '.join(names[:8]) or 'None'}")
        elif mode == "verify":
            res = data.get("verification", {})
            parts = [f"{k}: {v['message']}" for k, v in res.items()]
            self.ollama_verify_label.setText(" | ".join(parts))

    def _on_ollama_check_error(self, err: str):
        self.ollama_conn_label.setText("Status: Disconnected")
        self.ollama_verify_label.setText(f"Error: {err}")

    def _use_selected_vision_model(self):
        selected = self.vision_model_combo.currentText().strip()
        if not selected:
            return
        candidate = copy.deepcopy(self.cfg)
        candidate["ollama"]["analysis_model"] = selected
        try:
            save_config(candidate)
            self.cfg = load_config()
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", f"Could not save selected model:\n{exc}")
            return
        self.ollama_model_label.setText(f"Analysis model: {selected}")
        if hasattr(self, "analysis_model"):
            self.analysis_model.setText(selected)
        self._run_ollama_check("verify")

    def _is_ollama_generation_running(self) -> bool:
        return bool(
            (self._analysis_worker and self._analysis_worker.isRunning())
            or (self._editing_worker and self._editing_worker.isRunning())
        )

    def _set_analysis_buttons_enabled(self, enabled: bool):
        for b in (
            self.btn_analyze_selected,
            self.btn_analyze_pending,
            self.btn_retry_failed,
            self.btn_gen_plan,
            self.btn_gen_pending_plans,
            self.btn_retry_plans,
        ):
            b.setEnabled(enabled)

    def _start_analysis_jobs(self, job_ids: list):
        to_run = [jid for jid in job_ids if jid not in self._active_analysis_jobs]
        if not to_run:
            QMessageBox.information(self, "Analysis", "No eligible jobs to analyse (or already running).")
            return
        if self._is_ollama_generation_running():
            QMessageBox.information(self, "Ollama busy", "An Ollama generation job is already running.")
            return
        self._active_analysis_jobs.update(to_run)
        self._set_analysis_buttons_enabled(False)
        self.analysis_progress_label.setText(f"Starting analysis for {len(to_run)} job(s)...")
        self._analysis_worker = VideoAnalysisWorker(self.db, self._ollama_client(), self.cfg, ROOT, to_run)
        self._analysis_worker.progress_signal.connect(self._on_analysis_progress)
        self._analysis_worker.finished_signal.connect(self._on_analysis_finished)
        self._analysis_worker.start()

    def _on_analysis_progress(self, job_id: int, status: str, message: str):
        self.analysis_progress_label.setText(f"Job {job_id} [{status}]: {message}")
        self.refresh_jobs()

    def _on_analysis_finished(self, succeeded: int, failed: int):
        self._active_analysis_jobs.clear()
        self._set_analysis_buttons_enabled(True)
        self.refresh_jobs()
        self.analysis_progress_label.setText(f"Finished: {succeeded} succeeded, {failed} failed.")

    def analyze_selected_video(self):
        row = self.analysis_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select video", "Please select a video row first.")
            return
        job_id = int(self.analysis_table.item(row, 0).text())
        self._start_analysis_jobs([job_id])

    def analyze_pending_videos(self):
        jobs = self.db.list_pending_analysis_jobs()
        self._start_analysis_jobs([j["id"] for j in jobs])

    def retry_failed_analyses(self):
        jobs = self.db.list_failed_analysis_jobs()
        self._start_analysis_jobs([j["id"] for j in jobs])

    def view_analysis_report(self):
        row = self.analysis_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select video", "Please select a video row first.")
            return
        job_id = int(self.analysis_table.item(row, 0).text())
        job = self.db.get_job(job_id)
        if not job:
            return
        dlg = AnalysisReportDialog(job, self)
        dlg.exec()

    def _set_editing_buttons_enabled(self, enabled: bool):
        self._set_analysis_buttons_enabled(enabled)

    def _start_editing_jobs(self, job_ids: list):
        to_run = [jid for jid in job_ids if jid not in self._active_editing_jobs]
        if not to_run:
            QMessageBox.information(self, "AI Editing", "No eligible jobs to plan (or already running).")
            return
        if self._is_ollama_generation_running():
            QMessageBox.information(self, "Ollama busy", "An Ollama generation job is already running.")
            return
        self._active_editing_jobs.update(to_run)
        self._set_editing_buttons_enabled(False)
        self.editing_progress_label.setText(f"Generating editing plan for {len(to_run)} job(s)...")
        self._editing_worker = EditingPlanWorker(self.db, self._ollama_client(), self.cfg, to_run)
        self._editing_worker.progress_signal.connect(self._on_editing_progress)
        self._editing_worker.finished_signal.connect(self._on_editing_finished)
        self._editing_worker.start()

    def _on_editing_progress(self, job_id: int, status: str, message: str):
        self.editing_progress_label.setText(f"Job {job_id} [{status}]: {message}")
        self.refresh_jobs()

    def _on_editing_finished(self, succeeded: int, failed: int):
        self._active_editing_jobs.clear()
        self._set_editing_buttons_enabled(True)
        self.refresh_jobs()
        self.editing_progress_label.setText(f"Finished: {succeeded} succeeded, {failed} failed.")

    def generate_selected_editing_plan(self):
        row = self.editing_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select video", "Please select a video row first.")
            return
        job_id = int(self.editing_table.item(row, 0).text())
        self._start_editing_jobs([job_id])

    def generate_pending_editing_plans(self):
        jobs = self.db.list_pending_editing_jobs()
        self._start_editing_jobs([j["id"] for j in jobs])

    def retry_failed_editing_plans(self):
        jobs = self.db.list_failed_editing_jobs()
        self._start_editing_jobs([j["id"] for j in jobs])

    def view_editing_plan(self):
        row = self.editing_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select video", "Please select a video row first.")
            return
        job_id = int(self.editing_table.item(row, 0).text())
        job = self.db.get_job(job_id)
        if not job:
            return
        dlg = EditingPlanDialog(job, self)
        dlg.exec()

    def approve_selected_plan(self):
        row = self.editing_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select video", "Please select a video row first.")
            return
        job_id = int(self.editing_table.item(row, 0).text())
        job = self.db.get_job(job_id)
        if not job or not job["editing_plan_json"]:
            QMessageBox.warning(self, "No plan", "Generate an editing plan before approving.")
            return
        self.db.approve_editing_plan(job_id)
        self.refresh_jobs()
        self.editing_progress_label.setText(f"Job {job_id} editing plan approved.")

    def _start_render_jobs(self, job_ids: list, require_approval: bool = True):
        if self._render_worker and self._render_worker.isRunning():
            QMessageBox.information(self, "Rendering", "A render job is already running.")
            return
        self.btn_render_approved.setEnabled(False)
        self.btn_validate_renderer.setEnabled(False)
        self.editing_progress_label.setText(f"Starting render for {len(job_ids)} job(s)...")
        self._render_worker = RenderWorker(self.db, self.cfg, ROOT, job_ids, require_approval=require_approval)
        self._render_worker.progress_signal.connect(self._on_render_progress)
        self._render_worker.finished_signal.connect(self._on_render_finished)
        self._render_worker.start()

    def _on_render_progress(self, job_id: int, status: str, message: str):
        self.editing_progress_label.setText(f"Render Job {job_id} [{status}]: {message}")
        self.refresh_jobs()

    def _on_render_finished(self, succeeded: int, failed: int, summary: str):
        self.btn_render_approved.setEnabled(True)
        self.btn_validate_renderer.setEnabled(True)
        self.refresh_jobs()
        self.editing_progress_label.setText(f"Render finished: {succeeded} succeeded, {failed} failed.")
        if summary:
            QMessageBox.information(self, "Render Results", summary)

    def render_approved_plan(self):
        row = self.editing_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select video", "Please select a video row first.")
            return
        job_id = int(self.editing_table.item(row, 0).text())
        self._start_render_jobs([job_id], require_approval=True)

    def validate_renderer_on_copies(self):
        eligible = self.db.list_editing_eligible_jobs()
        preserve_job = None
        trim_job = None
        for j in eligible:
            if not j["editing_plan_json"]:
                continue
            try:
                p = json.loads(j["editing_plan_json"])
            except json.JSONDecodeError:
                continue
            acts = [a.get("action_type") for a in (p.get("recommended_actions") or [])]
            if not p.get("editing_required") and preserve_job is None:
                preserve_job = j["id"]
            if any(a in {"TRIM_START", "TRIM_END"} for a in acts) and trim_job is None:
                trim_job = j["id"]
        if preserve_job is None or trim_job is None:
            QMessageBox.information(
                self,
                "Two-video validation",
                "Two-video validation requires:\n"
                "1. A job with editing_required=false (PRESERVE_ORIGINAL).\n"
                "2. A job with a TRIM_START or TRIM_END plan.\n\n"
                f"Found preserve_job={preserve_job}, trim_job={trim_job}.",
            )
            return
        self._start_render_jobs([preserve_job, trim_job], require_approval=False)

    def view_render_report(self):
        row = self.editing_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select video", "Please select a video row first.")
            return
        job_id = int(self.editing_table.item(row, 0).text())
        job = self.db.get_job(job_id)
        if not job:
            return
        dlg = RenderReportDialog(job, self)
        dlg.exec()

    def open_test_output_folder(self):
        out_dir = Path(absolute_path(self.cfg.get("folders", {}).get("render_tests", "storage/render_tests")))
        out_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(out_dir))

    def export_selected_otio(self):
        if self.resolve_job_combo.count() == 0:
            QMessageBox.information(self, "No jobs", "No jobs with an editing plan are available.")
            return
        job_id = self.resolve_job_combo.currentData()
        job = self.db.get_job(job_id)
        if not job:
            return
        base_dir = ROOT / "storage" / "resolve_projects"
        ffprobe_path = self.cfg.get("ffmpeg", {}).get("ffprobe_path") or None
        try:
            res = export_otio_timeline(job, base_dir, ffprobe_path=ffprobe_path, overwrite=True)
            QMessageBox.information(
                self,
                "OTIO Exported",
                f"Exported timeline to:\n{res['otio_path']}",
            )
        except OTIOExportError as exc:
            QMessageBox.critical(self, "Export failed", str(exc))

    def open_resolve_projects_folder(self):
        out_dir = ROOT / "storage" / "resolve_projects"
        out_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(out_dir))

    def create_resolve_canary(self):
        out_dir = ROOT / "storage" / "resolve_projects"
        script_path = write_canary_script(out_dir)
        QMessageBox.information(
            self,
            "Canary Script Created",
            f"Read-only diagnostic canary written to:\n{script_path}\n\n"
            "Run it inside DaVinci Resolve via Workspace > Scripts.",
        )

    def refresh_jobs(self):
        jobs=self.db.list_jobs()
        counts=self.db.count_by_status()
        self.total_card.value_label.setText(str(len(jobs)))
        self.queued_card.value_label.setText(str(counts.get("queued",0)))
        self.published_card.value_label.setText(str(counts.get("published",0)))
        self.failed_card.value_label.setText(str(counts.get("failed",0)))
        self.table.setRowCount(len(jobs))
        for r,j in enumerate(jobs):
            vals=[j["id"],j["filename"],j["status"],"Yes" if j["upload_verified"] else "No",j["updated_at"]]
            for c,val in enumerate(vals):
                self.table.setItem(r,c,QTableWidgetItem(str(val or "")))
        if hasattr(self, "analysis_table"):
            self.analysis_table.setRowCount(len(jobs))
            for r, j in enumerate(jobs):
                a_status = j["analysis_status"] if "analysis_status" in j.keys() else "PENDING"
                dur = j["video_duration"] if "video_duration" in j.keys() and j["video_duration"] is not None else "-"
                frames = j["extracted_frame_count"] if "extracted_frame_count" in j.keys() and j["extracted_frame_count"] is not None else "-"
                result_summary = "Ready" if (j["analysis_json"] if "analysis_json" in j.keys() else None) else (j["analysis_error"] if "analysis_error" in j.keys() and j["analysis_error"] else "-")
                vals = [j["id"], j["filename"], a_status, dur, frames, result_summary]
                for c, val in enumerate(vals):
                    self.analysis_table.setItem(r, c, QTableWidgetItem(str(val or "")))
        if hasattr(self, "editing_table"):
            eligible = self.db.list_editing_eligible_jobs()
            self.editing_table.setRowCount(len(eligible))
            for r, j in enumerate(eligible):
                p_status = j["editing_plan_status"] if "editing_plan_status" in j.keys() else "PENDING"
                d_model = j["selected_decision_model"] if "selected_decision_model" in j.keys() and j["selected_decision_model"] else "-"
                r_status = j["render_status"] if "render_status" in j.keys() and j["render_status"] else "NOT_RENDERED"
                p_res = "Plan Ready" if (j["editing_plan_json"] if "editing_plan_json" in j.keys() else None) else (j["editing_plan_error"] if "editing_plan_error" in j.keys() and j["editing_plan_error"] else "-")
                vals = [j["id"], j["filename"], p_status, d_model, r_status, p_res]
                for c, val in enumerate(vals):
                    self.editing_table.setItem(r, c, QTableWidgetItem(str(val or "")))
            if hasattr(self, "resolve_job_combo"):
                self.resolve_job_combo.clear()
                for j in eligible:
                    if j["editing_plan_json"]:
                        self.resolve_job_combo.addItem(f"#{j['id']} — {j['filename']}", j["id"])

def run_app():
    app=QApplication(sys.argv)
    win=Dashboard()
    win.show()
    sys.exit(app.exec())
