import copy
import json
import os
import sys
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.app_paths import get_app_paths, migrate_legacy_data

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
APP_PATHS = get_app_paths(ROOT)
migrate_legacy_data(APP_PATHS)
CONFIG_PATH = APP_PATHS.config_path

from app.activity_ui import LiveActivityPanel
from app.settings_ui import SettingsTab
from app.upload_history_ui import UploadHistoryTab
from app.videos_ui import ScanWorker, VideosTab
from app.watermark_editor_ui import WatermarkEditorTab
from core.activity_manager import ActivityEvent, ActivityManager
from core.reset_manager import ResetError, perform_complete_reset
from core.version import APP_NAME, APP_VERSION
from database.db import JobDatabase

DEFAULT_CONFIG = {
    "folders": {
        "raw": "storage/input",
        "final": "storage/final",
        "watermark_image": "storage/watermark/after_action_logo.png",
        "thumbnails": "storage/thumbnails",
        "recursive_scan": False,
    },
    "watermark": {
        "position": "bottom-right",
        "scale_percent": 18.0,
        "opacity": 0.85,
        "margin_x_percent": 2.0,
        "margin_y_percent": 2.0,
    },
    "watermark_portrait": {
        "position": "bottom-right",
        "scale_percent": 9.0,
        "opacity": 0.85,
        "margin_x_percent": 4.0,
        "margin_y_percent": 5.0,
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
    "video": {
        "target_aspect_ratio": "9:16",
        "max_duration_seconds": 180,
    },
    "music": {
        "auto_select": True,
        "default_music_volume": 0.18,
    },
    "youtube": {
        "visibility": "public",
        "category": "22",
        "made_for_kids": False,
    },
    "cleanup": {
        "auto_recycle_after_verified_upload": True,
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
    for section in ("folders", "youtube", "cleanup"):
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
    base = APP_PATHS.app_data_dir
    if not text:
        return str(base)
    p = Path(text).expanduser()
    return str((base / p).resolve()) if not p.is_absolute() else str(p.resolve())


class Dashboard(QMainWindow):
    def __init__(self):
        super().__init__()
        self.app_paths = APP_PATHS
        self.root_dir = APP_PATHS.app_data_dir
        self.cfg = load_config()
        self.db = JobDatabase(APP_PATHS.db_path)
        self._scan_worker = None
        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        win_cfg = self.cfg.get("window", {})
        self.resize(int(win_cfg.get("width", 1280)), int(win_cfg.get("height", 768)))
        self.setMinimumSize(980, 650)
        if win_cfg.get("maximized"):
            self.showMaximized()
        self.setStyleSheet("""
            QMainWindow, QWidget { background:#17191F; color:#F5F5F7; font-family:Inter, "Segoe UI", sans-serif; font-size:13px; }
            QFrame#sidebar { background:#20232B; border-right:1px solid #383C47; }
            QLabel#brand { font-size:20px; font-weight:700; color:#F5F5F7; }
            QLabel#pageTitle { font-size:24px; font-weight:700; color:#F5F5F7; }
            QLabel#muted { color:#A8ABB5; font-size:12px; }
            QFrame#panel, QGroupBox { background:#272A33; border:1px solid #383C47; border-radius:10px; }
            QGroupBox { margin-top:14px; padding:14px; font-weight:600; font-size:14px; }
            QGroupBox::title { subcontrol-origin:margin; left:12px; padding:0 6px; color:#F5F5F7; }
            QPushButton { background:#30343E; color:#F5F5F7; border:1px solid #383C47; border-radius:8px; padding:8px 14px; font-weight:600; }
            QPushButton:hover { background:#3A3F4B; }
            QPushButton:disabled { background:#20232B; color:#777D89; border-color:#2D313B; }
            QPushButton#primaryBtn { background:#F02750; color:#FFFFFF; border:0; }
            QPushButton#primaryBtn:hover { background:#FF4268; }
            QPushButton#navBtn { background:transparent; color:#A8ABB5; border:0; border-radius:8px; text-align:left; padding:10px 14px; font-size:13px; }
            QPushButton#navBtn:hover { background:#272A33; color:#F5F5F7; }
            QPushButton#navBtn:checked { background:#F02750; color:#FFFFFF; font-weight:600; }
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QDateTimeEdit {
                background:#20232B; border:1px solid #383C47; border-radius:6px; padding:7px; color:#F5F5F7;
            }
            QTableWidget { background:#20232B; alternate-background-color:#272A33; gridline-color:#383C47; border:1px solid #383C47; color:#F5F5F7; }
            QHeaderView::section { background:#30343E; color:#F5F5F7; padding:8px; border:0; font-weight:600; }
            QScrollArea { border:0; background:transparent; }
            QCheckBox { spacing:8px; }
        """)
        self._build()

    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_lay = QHBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(16, 20, 16, 20)
        sb_lay.setSpacing(8)

        brand = QLabel("AutoUploader")
        brand.setObjectName("brand")
        sb_lay.addWidget(brand)
        ver = QLabel(f"v{APP_VERSION}")
        ver.setObjectName("muted")
        sb_lay.addWidget(ver)
        sb_lay.addSpacing(12)

        self.nav_buttons = []
        nav_items = ["Dashboard", "Videos", "Watermark Editor", "Upload History", "Settings"]
        self.pages = QStackedWidget()

        for idx, name in enumerate(nav_items):
            btn = QPushButton(name)
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _chk, i=idx: self.switch_page(i))
            sb_lay.addWidget(btn)
            self.nav_buttons.append(btn)

        sb_lay.addStretch()
        root_lay.addWidget(sidebar)

        # Main content area
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(24, 20, 24, 16)
        outer.setSpacing(14)

        head = QHBoxLayout()
        title_box = QVBoxLayout()
        self.page_title = QLabel("Dashboard")
        self.page_title.setObjectName("pageTitle")
        self.page_desc = QLabel("Scan -> Watermark -> AI Metadata -> Upload or Schedule -> Safe Cleanup")
        self.page_desc.setObjectName("muted")
        title_box.addWidget(self.page_title)
        title_box.addWidget(self.page_desc)
        head.addLayout(title_box)
        head.addStretch()

        yt_conn = "YouTube: Connected" if self.cfg.get("youtube", {}).get("connected") else "YouTube: Not Connected"
        self.yt_pill = QLabel(yt_conn)
        self.yt_pill.setObjectName("muted")
        head.addWidget(self.yt_pill)

        self.scan_button = QPushButton("Scan Raw Folder")
        self.scan_button.setObjectName("primaryBtn")
        self.scan_button.clicked.connect(self.scan_folder)
        head.addWidget(self.scan_button)
        outer.addLayout(head)

        outer.addWidget(self.pages, 1)

        self.activity_manager = ActivityManager()
        self.activity_panel = LiveActivityPanel()

        self._dashboard_tab()
        self.videos_tab = VideosTab(self)
        self.watermark_editor_tab = WatermarkEditorTab(self)
        self.history_tab = UploadHistoryTab(self)
        self.settings_tab = SettingsTab(self)
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setWidget(self.settings_tab)

        self.pages.addWidget(self.videos_tab)
        self.pages.addWidget(self.watermark_editor_tab)
        self.pages.addWidget(self.history_tab)
        self.pages.addWidget(settings_scroll)

        self.progress_label = QLabel("Ready")
        self.progress_label.setObjectName("muted")
        outer.addWidget(self.progress_label)
        root_lay.addWidget(content, 1)

        self.switch_page(0)
        self.refresh_jobs()

    def switch_page(self, index: int):
        titles = ["Dashboard", "Videos", "Watermark Editor", "Upload History", "Settings"]
        self.pages.setCurrentIndex(index)
        self.page_title.setText(titles[index])
        for i, btn in enumerate(self.nav_buttons):
            btn.setChecked(i == index)

    def panel(self, title_text=None):
        f = QFrame()
        f.setObjectName("panel")
        l = QVBoxLayout(f)
        l.setContentsMargins(15, 13, 15, 13)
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
        self.new_card = self.stat("NEW RAW VIDEOS")
        self.processed_card = self.stat("PROCESSED")
        self.uploaded_card = self.stat("UPLOADED")
        self.scheduled_card = self.stat("SCHEDULED")
        self.failed_card = self.stat("FAILED UPLOADS")
        for c in (self.new_card, self.processed_card, self.uploaded_card, self.scheduled_card, self.failed_card):
            cards.addWidget(c)
        l.addLayout(cards)
        l.addWidget(self.activity_panel)

        info_panel, info_l = self.panel("Recent Activity")
        self.recent_table = QTableWidget(0, 4)
        self.recent_table.setHorizontalHeaderLabels(["Filename", "Processing", "Upload", "Updated"])
        self.recent_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.recent_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.recent_table.setAlternatingRowColors(True)
        info_l.addWidget(self.recent_table)
        l.addWidget(info_panel, 1)
        self.pages.addWidget(page)

    def set_progress_text(self, text: str):
        self.progress_label.setText(text)

    def on_activity(self, event: ActivityEvent):
        recorded = self.activity_manager.record(event)
        self.activity_panel.apply_event(recorded, self.activity_manager)
        if recorded.message:
            self.set_progress_text(recorded.message)

    def persist_config(self, candidate_cfg: dict, success_message: str) -> bool:
        try:
            save_config(candidate_cfg)
            self.cfg = load_config()
            QMessageBox.information(self, "Saved", success_message)
            return True
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", f"Could not save settings:\n{exc}")
            return False

    def perform_application_reset(self) -> bool:
        try:
            res = perform_complete_reset(
                root_dir=self.root_dir,
                db_path=self.db.db_path,
                config_path=CONFIG_PATH,
                default_config=DEFAULT_CONFIG,
                dashboard=self,
                save_config_fn=save_config,
            )
        except ResetError as exc:
            QMessageBox.critical(self, "Reset Failed", str(exc))
            return False

        self.cfg = load_config()
        self.db = JobDatabase(self.db.db_path)
        self.activity_manager = ActivityManager()
        self.activity_panel.apply_event(
            ActivityEvent(
                operation="Idle",
                stage="Reset",
                message="Application reset complete.",
                status="IDLE",
            ),
            self.activity_manager,
        )
        self.yt_pill.setText("YouTube: Not Connected")
        if hasattr(self.settings_tab, "_refresh_oauth_status"):
            self.settings_tab._refresh_oauth_status()
        self.refresh_jobs()
        self.switch_page(0)
        self.set_progress_text("Application reset complete. Connect YouTube to begin.")
        QMessageBox.information(
            self,
            "Reset Complete",
            "AutoUploader has been reset to its initial state.\n\n"
            "YouTube has been disconnected and must be connected again before uploading.\n\n"
            f"Backup saved at:\n{res['backup_dir']}",
        )
        return True

    def scan_folder(self):
        if self._scan_worker and self._scan_worker.isRunning():
            return
        raw = absolute_path(self.cfg["folders"]["raw"])
        thumbs = Path(absolute_path(self.cfg["folders"].get("thumbnails", "storage/thumbnails")))
        recursive = bool(self.cfg["folders"].get("recursive_scan", False))
        ffmpeg_cfg = self.cfg.get("ffmpeg", {})
        self.scan_button.setEnabled(False)
        self.set_progress_text("Scanning raw folder...")
        self._scan_worker = ScanWorker(
            self.db,
            raw,
            thumbs,
            recursive,
            ffmpeg_cfg.get("ffmpeg_path", ""),
            ffmpeg_cfg.get("ffprobe_path", ""),
        )
        self._scan_worker.activity_signal.connect(self.on_activity)
        self._scan_worker.finished_signal.connect(self._on_scan_done)
        self._scan_worker.error_signal.connect(self._on_scan_err)
        self._scan_worker.start()

    def _on_scan_done(self, res: dict):
        self.scan_button.setEnabled(True)
        self.refresh_jobs()
        msg = (
            f"Found {res['total_found']} video(s). Added {res['added']} new, "
            f"skipped {res['skipped_duplicates']} duplicate(s)."
        )
        self.set_progress_text(msg)
        QMessageBox.information(self, "Scan Complete", msg)

    def _on_scan_err(self, err: str):
        self.scan_button.setEnabled(True)
        self.set_progress_text(f"Scan failed: {err}")
        QMessageBox.critical(self, "Scan Failed", err)

    def refresh_jobs(self):
        jobs = self.db.list_jobs()
        new_n = sum(1 for j in jobs if (j["processing_status"] if "processing_status" in j.keys() else "NEW") == "NEW")
        proc_n = sum(1 for j in jobs if (j["processing_status"] if "processing_status" in j.keys() else "") == "PROCESSED")
        up_n = sum(1 for j in jobs if (j["upload_status"] if "upload_status" in j.keys() else "") == "UPLOADED")
        sched_n = sum(1 for j in jobs if (j["upload_status"] if "upload_status" in j.keys() else "") == "SCHEDULED")
        fail_n = sum(1 for j in jobs if (j["upload_status"] if "upload_status" in j.keys() else "") == "FAILED")

        self.new_card.value_label.setText(str(new_n))
        self.processed_card.value_label.setText(str(proc_n))
        self.uploaded_card.value_label.setText(str(up_n))
        self.scheduled_card.value_label.setText(str(sched_n))
        self.failed_card.value_label.setText(str(fail_n))

        self.videos_tab.refresh(jobs)
        self.history_tab.refresh(jobs)
        if hasattr(self, "recent_table"):
            recent = jobs[:10]
            self.recent_table.setRowCount(len(recent))
            for r, j in enumerate(recent):
                vals = [
                    j["filename"],
                    j["processing_status"] if "processing_status" in j.keys() else "NEW",
                    j["upload_status"] if "upload_status" in j.keys() else "NOT_UPLOADED",
                    j["updated_at"],
                ]
                for c, val in enumerate(vals):
                    self.recent_table.setItem(r, c, QTableWidgetItem(str(val or "")))

    def closeEvent(self, event):
        try:
            candidate = copy.deepcopy(self.cfg)
            candidate["window"] = {
                "width": self.width(),
                "height": self.height(),
                "maximized": self.isMaximized(),
            }
            save_config(candidate)
        except Exception:
            pass
        super().closeEvent(event)


def run_app():
    from PyQt6.QtGui import QIcon

    app = QApplication(sys.argv)
    for icon_name in ("icon-p.png", "icon.png"):
        icon_path = APP_PATHS.assets_dir / icon_name
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
            break
    win = Dashboard()
    win.show()
    sys.exit(app.exec())
