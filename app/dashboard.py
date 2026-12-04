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
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"
sys.path.insert(0, str(ROOT))

from app.settings_ui import SettingsTab
from app.upload_history_ui import UploadHistoryTab
from app.videos_ui import ScanWorker, VideosTab
from app.watermark_editor_ui import WatermarkEditorTab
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
        "auto_recycle_after_verified_upload": False,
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
    if not text:
        return str(ROOT)
    p = Path(text).expanduser()
    return str((ROOT / p).resolve()) if not p.is_absolute() else str(p.resolve())


class Dashboard(QMainWindow):
    def __init__(self):
        super().__init__()
        self.root_dir = ROOT
        self.cfg = load_config()
        self.db = JobDatabase(ROOT / "database" / "autouploader.sqlite3")
        self._scan_worker = None
        self.setWindowTitle("AutoUploader")
        win_cfg = self.cfg.get("window", {})
        self.resize(int(win_cfg.get("width", 1280)), int(win_cfg.get("height", 768)))
        self.setMinimumSize(980, 650)
        if win_cfg.get("maximized"):
            self.showMaximized()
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
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QDateTimeEdit {
                background:#FFFAF3; border:1px solid #FFE5BF; border-radius:6px; padding:7px; color:#2B1B1E;
            }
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
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(14)

        head = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("AutoUploader")
        title.setObjectName("brand")
        sub = QLabel("Scan -> Watermark -> Preview -> Upload or Schedule -> Safe Cleanup")
        sub.setObjectName("muted")
        title_box.addWidget(title)
        title_box.addWidget(sub)
        head.addLayout(title_box)
        head.addStretch()
        self.scan_button = QPushButton("Scan Raw Folder")
        self.scan_button.clicked.connect(self.scan_folder)
        head.addWidget(self.scan_button)
        outer.addLayout(head)

        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)

        self._dashboard_tab()
        self.videos_tab = VideosTab(self)
        self.watermark_editor_tab = WatermarkEditorTab(self)
        self.history_tab = UploadHistoryTab(self)
        self.settings_tab = SettingsTab(self)
        settings_scroll = QScrollArea()
        settings_scroll.setWidgetResizable(True)
        settings_scroll.setWidget(self.settings_tab)

        self.tabs.addTab(self.videos_tab, "Videos")
        self.tabs.addTab(self.watermark_editor_tab, "Watermark Editor")
        self.tabs.addTab(self.history_tab, "Upload History")
        self.tabs.addTab(settings_scroll, "Settings")

        self.progress_label = QLabel("Ready")
        self.progress_label.setObjectName("muted")
        outer.addWidget(self.progress_label)
        self.refresh_jobs()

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

        info_panel, info_l = self.panel("Workflow")
        lbl = QLabel(
            "1. Click 'Scan Raw Folder' to detect new videos.\n"
            "2. Open the 'Videos' tab to apply your watermark and preview.\n"
            "3. Enter Title, Description, Hashtags, and click 'Upload Now' or 'Schedule Upload'.\n"
            "4. Verified uploads are safely moved to the Windows Recycle Bin if enabled in Settings."
        )
        lbl.setWordWrap(True)
        info_l.addWidget(lbl)
        l.addWidget(info_panel)
        l.addStretch()
        self.tabs.addTab(page, "Dashboard")

    def set_progress_text(self, text: str):
        self.progress_label.setText(text)

    def persist_config(self, candidate_cfg: dict, success_message: str) -> bool:
        try:
            save_config(candidate_cfg)
            self.cfg = load_config()
            QMessageBox.information(self, "Saved", success_message)
            return True
        except Exception as exc:
            QMessageBox.critical(self, "Save failed", f"Could not save settings:\n{exc}")
            return False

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
    app = QApplication(sys.argv)
    win = Dashboard()
    win.show()
    sys.exit(app.exec())
