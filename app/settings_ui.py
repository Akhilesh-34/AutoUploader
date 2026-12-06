import copy
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.reset_manager import ResetError, get_running_workers
from core.youtube_client import YouTubeClient, YouTubeUploadError


class YouTubeAuthWorker(QThread):
    finished_signal = pyqtSignal(dict)
    error_signal = pyqtSignal(str)

    def __init__(self, client_secrets: Path, mode: str = "connect"):
        super().__init__()
        self.client_secrets = client_secrets
        self.mode = mode

    def run(self):
        yt = YouTubeClient(self.client_secrets)
        try:
            info = yt.authenticate() if self.mode == "connect" else yt.get_channel_info()
            self.finished_signal.emit(info)
        except YouTubeUploadError as exc:
            self.error_signal.emit(str(exc))
        except Exception as exc:
            self.error_signal.emit(str(exc))


class OAuthDropZone(QFrame):
    """Drag-and-drop area for importing client_secrets.json."""

    file_dropped = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setMinimumHeight(54)
        lay = QVBoxLayout(self)
        lbl = QLabel("Drag and drop client_secrets.json here, or click Browse")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(lbl)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls:
            self.file_dropped.emit(urls[0].toLocalFile())


class ResetConfirmationDialog(QDialog):
    """Confirmation dialog requiring exact 'RESET' text before resetting the app."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Confirm Complete Application Reset")
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)

        title = QLabel("Are you sure you want to permanently reset AutoUploader?")
        title.setStyleSheet("font-weight:700; font-size:14px;")
        lay.addWidget(title)

        details = QLabel(
            "• All locally stored application records will be deleted.\n"
            "• Video scanning and processing history will be cleared.\n"
            "• Upload history and locally stored scheduling information will be cleared.\n"
            "• Application settings will return to their default values.\n"
            "• YouTube will be disconnected and OAuth credentials removed locally.\n"
            "• Actual videos and other media files on the computer will NOT be deleted.\n"
            "• Videos already uploaded to YouTube will NOT be deleted."
        )
        details.setWordWrap(True)
        lay.addWidget(details)

        prompt = QLabel("Type RESET below to confirm:")
        prompt.setStyleSheet("font-weight:600; margin-top:8px;")
        lay.addWidget(prompt)

        self.confirm_input = QLineEdit()
        self.confirm_input.setPlaceholderText("RESET")
        lay.addWidget(self.confirm_input)

        btns = QHBoxLayout()
        btns.addStretch()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        self.confirm_btn = QPushButton("Permanently Reset Application")
        self.confirm_btn.setEnabled(False)
        self.confirm_btn.setStyleSheet(
            "background-color: #C92A2A; color: #FFFFFF; font-weight: 700; padding: 6px 12px;"
        )
        self.confirm_btn.clicked.connect(self.accept)
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.confirm_btn)
        lay.addLayout(btns)

        self.confirm_input.textChanged.connect(
            lambda txt: self.confirm_btn.setEnabled(txt == "RESET")
        )


class SettingsTab(QWidget):
    """Essential Settings tab: Folders, Watermark, YouTube, Cleanup, General."""

    def __init__(self, dashboard):
        super().__init__()
        self.dashboard = dashboard
        self._build()

    def _path_row(self, form, label: str, initial: str, is_file: bool = False):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        edit = QLineEdit(initial)
        btn = QPushButton("Browse")

        def browse():
            if is_file:
                p, _ = QFileDialog.getOpenFileName(
                    self, "Choose Watermark Image", "", "Images (*.png *.webp);;All files (*.*)"
                )
            else:
                p = QFileDialog.getExistingDirectory(self, "Choose Folder")
            if p:
                edit.setText(p)

        btn.clicked.connect(browse)
        h.addWidget(edit, 1)
        h.addWidget(btn)
        form.addRow(label, row)
        return edit

    def _build(self):
        layout = QVBoxLayout(self)
        cfg = self.dashboard.cfg

        # Folders
        f_box = QGroupBox("Folders")
        f_form = QFormLayout(f_box)
        self.raw_edit = self._path_row(f_form, "Raw Footage Folder", cfg["folders"].get("raw", "storage/input"))
        self.final_edit = self._path_row(f_form, "Final Footage Folder", cfg["folders"].get("final", "storage/final"))
        self.wm_edit = self._path_row(
            f_form,
            "Watermark Image (PNG/WebP)",
            cfg["folders"].get("watermark_image", "storage/watermark/after_action_logo.png"),
            is_file=True,
        )
        layout.addWidget(f_box)

        # Watermark — Landscape & Portrait profiles
        w_box = QGroupBox("Landscape Watermark (and Square)")
        w_form = QFormLayout(w_box)
        wm_cfg = cfg.get("watermark", {})
        self.wm_pos = QComboBox()
        self.wm_pos.addItems(["bottom-right", "bottom-left", "top-right", "top-left"])
        self.wm_pos.setCurrentText(wm_cfg.get("position", "bottom-right"))
        self.wm_scale = QDoubleSpinBox()
        self.wm_scale.setRange(2.0, 95.0)
        self.wm_scale.setValue(float(wm_cfg.get("scale_percent", 18.0)))
        self.wm_opacity = QDoubleSpinBox()
        self.wm_opacity.setRange(0.05, 1.0)
        self.wm_opacity.setSingleStep(0.05)
        self.wm_opacity.setValue(float(wm_cfg.get("opacity", 0.85)))
        self.wm_mx = QDoubleSpinBox()
        self.wm_mx.setRange(0.0, 40.0)
        self.wm_mx.setValue(float(wm_cfg.get("margin_x_percent", 2.0)))
        self.wm_my = QDoubleSpinBox()
        self.wm_my.setRange(0.0, 40.0)
        self.wm_my.setValue(float(wm_cfg.get("margin_y_percent", 2.0)))
        w_form.addRow("Position", self.wm_pos)
        w_form.addRow("Width / Scale (%)", self.wm_scale)
        w_form.addRow("Opacity", self.wm_opacity)
        w_form.addRow("Horizontal margin (%)", self.wm_mx)
        w_form.addRow("Vertical margin (%)", self.wm_my)
        layout.addWidget(w_box)

        wp_box = QGroupBox("Portrait / Shorts Watermark")
        wp_form = QFormLayout(wp_box)
        wmp_cfg = cfg.get("watermark_portrait", {})
        self.wmp_pos = QComboBox()
        self.wmp_pos.addItems(["bottom-right", "bottom-left", "top-right", "top-left"])
        self.wmp_pos.setCurrentText(wmp_cfg.get("position", "bottom-right"))
        self.wmp_scale = QDoubleSpinBox()
        self.wmp_scale.setRange(2.0, 95.0)
        self.wmp_scale.setValue(float(wmp_cfg.get("scale_percent", 9.0)))
        self.wmp_opacity = QDoubleSpinBox()
        self.wmp_opacity.setRange(0.05, 1.0)
        self.wmp_opacity.setSingleStep(0.05)
        self.wmp_opacity.setValue(float(wmp_cfg.get("opacity", wm_cfg.get("opacity", 0.85))))
        self.wmp_mx = QDoubleSpinBox()
        self.wmp_mx.setRange(0.0, 40.0)
        self.wmp_mx.setValue(float(wmp_cfg.get("margin_x_percent", 4.0)))
        self.wmp_my = QDoubleSpinBox()
        self.wmp_my.setRange(0.0, 40.0)
        self.wmp_my.setValue(float(wmp_cfg.get("margin_y_percent", 5.0)))
        wp_form.addRow("Position", self.wmp_pos)
        wp_form.addRow("Width / Scale (%)", self.wmp_scale)
        wp_form.addRow("Opacity", self.wmp_opacity)
        wp_form.addRow("Horizontal margin (%)", self.wmp_mx)
        wp_form.addRow("Vertical margin (%)", self.wmp_my)
        layout.addWidget(wp_box)

        # YouTube & Cleanup & General
        y_box = QGroupBox("YouTube, Cleanup & General")
        y_form = QFormLayout(y_box)
        yt_btn_row = QHBoxLayout()
        yt_btn = QPushButton("Connect YouTube")
        yt_btn.clicked.connect(self.connect_youtube)
        yt_disc_btn = QPushButton("Disconnect")
        yt_disc_btn.clicked.connect(self.disconnect_youtube)
        yt_test_btn = QPushButton("Test Connection")
        yt_test_btn.clicked.connect(self.test_youtube_connection)
        self.yt_refresh_btn = QPushButton("⟳ Refresh Connection")
        self.yt_refresh_btn.clicked.connect(self.refresh_youtube_connection)
        yt_guide_btn = QPushButton("OAuth Setup Guide")
        yt_guide_btn.clicked.connect(self.show_oauth_guide)
        yt_btn_row.addWidget(yt_btn)
        yt_btn_row.addWidget(yt_disc_btn)
        yt_btn_row.addWidget(yt_test_btn)
        yt_btn_row.addWidget(self.yt_refresh_btn)
        yt_btn_row.addWidget(yt_guide_btn)
        yt_cfg = cfg.get("youtube", {})
        secrets_path = self.dashboard.root_dir / "storage" / "youtube" / "credentials" / "client_secrets.json"
        creds_ok = "Valid / Imported" if secrets_path.is_file() else "Missing"
        self.yt_creds_label = QLabel(f"Google OAuth Credentials: {creds_ok}")
        y_form.addRow("Credentials status", self.yt_creds_label)

        self.oauth_drop = OAuthDropZone()
        self.oauth_drop.file_dropped.connect(self.import_oauth_file)
        cred_btn_row = QHBoxLayout()
        btn_browse_cred = QPushButton("Browse client_secrets.json")
        btn_browse_cred.clicked.connect(self.browse_oauth_file)
        btn_remove_cred = QPushButton("Remove Credentials")
        btn_remove_cred.clicked.connect(self.remove_oauth_file)
        cred_btn_row.addWidget(btn_browse_cred)
        cred_btn_row.addWidget(btn_remove_cred)
        y_form.addRow("", self.oauth_drop)
        y_form.addRow("", cred_btn_row)

        has_token = YouTubeClient(secrets_path).is_authenticated()
        if has_token and yt_cfg.get("connected") and yt_cfg.get("channel_title"):
            status_txt = f"Connected: {yt_cfg.get('channel_title')} ({yt_cfg.get('channel_id')}) | Last check: {yt_cfg.get('last_checked_at', '-')}"
        elif has_token:
            status_txt = "Token stored (click Test Connection to verify channel)"
        else:
            status_txt = "YouTube account: Not connected"
        self.yt_status = QLabel(status_txt)
        self.yt_status.setWordWrap(True)
        y_form.addRow(self.yt_status, yt_btn_row)

        self.vis_combo = QComboBox()
        self.vis_combo.addItems(["public", "unlisted", "private"])
        self.vis_combo.setCurrentText(cfg.get("youtube", {}).get("visibility", "public"))
        y_form.addRow("Default visibility", self.vis_combo)

        self.made_for_kids = QCheckBox("Uploads are made for kids (COPPA)")
        self.made_for_kids.setChecked(bool(cfg.get("youtube", {}).get("made_for_kids", False)))
        self.notify_subs = QCheckBox("Notify subscribers on publish")
        self.notify_subs.setChecked(bool(cfg.get("youtube", {}).get("notify_subscribers", True)))
        y_form.addRow("", self.made_for_kids)
        y_form.addRow("", self.notify_subs)

        self.auto_recycle = QCheckBox("Move original & edited files to Recycle Bin after verified upload")
        self.auto_recycle.setChecked(bool(cfg.get("cleanup", {}).get("auto_recycle_after_verified_upload", False)))
        self.req_confirm = QCheckBox("Require cleanup confirmation")
        self.req_confirm.setChecked(bool(cfg.get("cleanup", {}).get("require_confirmation", True)))
        y_form.addRow("", self.auto_recycle)
        y_form.addRow("", self.req_confirm)

        self.ffmpeg_edit = QLineEdit(cfg.get("ffmpeg", {}).get("ffmpeg_path", ""))
        y_form.addRow("FFmpeg executable path (blank = PATH)", self.ffmpeg_edit)
        layout.addWidget(y_box)

        save_btn = QPushButton("Save Settings")
        save_btn.clicked.connect(self.save_all)
        layout.addWidget(save_btn)

        layout.addSpacing(24)
        danger_box = QGroupBox("Danger Zone")
        danger_box.setStyleSheet("QGroupBox { border: 1px solid #C92A2A; border-radius: 6px; margin-top: 8px; padding-top: 10px; }")
        danger_lay = QVBoxLayout(danger_box)
        danger_desc = QLabel(
            "Restore AutoUploader to its initial state. This will erase local application data, "
            "settings, history, and connection credentials."
        )
        danger_desc.setWordWrap(True)
        danger_lay.addWidget(danger_desc)
        self.btn_complete_reset = QPushButton("Complete Reset")
        self.btn_complete_reset.setStyleSheet(
            "background-color: #C92A2A; color: #FFFFFF; font-weight: 700; padding: 8px 14px;"
        )
        self.btn_complete_reset.clicked.connect(self.on_complete_reset)
        danger_lay.addWidget(self.btn_complete_reset)
        layout.addWidget(danger_box)

        layout.addStretch()

    def _secrets_path(self) -> Path:
        return self.dashboard.root_dir / "storage" / "youtube" / "credentials" / "client_secrets.json"

    def on_complete_reset(self):
        running = get_running_workers(self.dashboard)
        if running:
            QMessageBox.warning(
                self,
                "Active Operations Running",
                "Cannot reset while background operations are running:\n"
                + ", ".join(running)
                + "\n\nPlease wait for active operations to finish and try again.",
            )
            return
        dlg = ResetConfirmationDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if hasattr(self.dashboard, "perform_application_reset"):
            self.dashboard.perform_application_reset()

    def browse_oauth_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select client_secrets.json", "", "JSON (*.json)")
        if p:
            self.import_oauth_file(p)

    def import_oauth_file(self, file_path: str):
        try:
            name = YouTubeClient.import_client_secrets(Path(file_path), self._secrets_path())
            self.yt_creds_label.setText(f"Google OAuth Credentials: Valid / Imported ({name})")
            QMessageBox.information(self, "Credentials Imported", f"Validated and imported {name}.")
        except YouTubeUploadError as exc:
            self.yt_creds_label.setText("Google OAuth Credentials: Invalid")
            QMessageBox.critical(self, "Invalid Credentials", str(exc))

    def remove_oauth_file(self):
        YouTubeClient.remove_client_secrets(self._secrets_path())
        self.yt_creds_label.setText("Google OAuth Credentials: Missing")
        QMessageBox.information(self, "Removed", "Removed stored OAuth client_secrets.json.")

    def connect_youtube(self):
        if hasattr(self, "_yt_worker") and self._yt_worker and self._yt_worker.isRunning():
            return
        self.yt_status.setText("Opening browser for Google OAuth...")
        self._yt_worker = YouTubeAuthWorker(self._secrets_path(), mode="connect")
        self._yt_worker.finished_signal.connect(self._on_yt_success)
        self._yt_worker.error_signal.connect(self._on_yt_error)
        self._yt_worker.start()

    def disconnect_youtube(self):
        yt = YouTubeClient(self._secrets_path())
        try:
            yt.disconnect()
        except YouTubeUploadError as exc:
            QMessageBox.warning(self, "Disconnect", str(exc))
            return
        self.dashboard.cfg.setdefault("youtube", {}).update({
            "connected": False,
            "channel_id": None,
            "channel_title": None,
            "last_checked_at": None,
        })
        from app.dashboard import save_config
        try:
            save_config(self.dashboard.cfg)
        except Exception:
            pass
        self.yt_status.setText("YouTube account: Not connected")
        QMessageBox.information(self, "Disconnected", "YouTube token removed from Windows Credential Manager.")

    def test_youtube_connection(self):
        if hasattr(self, "_yt_worker") and self._yt_worker and self._yt_worker.isRunning():
            return
        self.yt_status.setText("Verifying YouTube connection...")
        self._yt_worker = YouTubeAuthWorker(self._secrets_path(), mode="test")
        self._yt_worker.finished_signal.connect(self._on_yt_success)
        self._yt_worker.error_signal.connect(self._on_yt_error)
        self._yt_worker.start()

    def refresh_youtube_connection(self):
        if hasattr(self, "_yt_worker") and self._yt_worker and self._yt_worker.isRunning():
            return
        self.yt_refresh_btn.setEnabled(False)
        self.yt_refresh_btn.setText("Refreshing...")
        self.yt_status.setText("Refreshing: Checking authentication and channel information.")
        self._yt_worker = YouTubeAuthWorker(self._secrets_path(), mode="refresh")
        self._yt_worker.finished_signal.connect(self._on_yt_refresh_success)
        self._yt_worker.error_signal.connect(self._on_yt_refresh_error)
        self._yt_worker.start()

    def _on_yt_refresh_success(self, info: dict):
        self.yt_refresh_btn.setEnabled(True)
        self.yt_refresh_btn.setText("⟳ Refresh Connection")
        self.dashboard.cfg.setdefault("youtube", {}).update({
            "connected": True,
            "channel_id": info.get("channel_id"),
            "channel_title": info.get("channel_title"),
            "last_checked_at": info.get("checked_at"),
        })
        from app.dashboard import save_config
        try:
            save_config(self.dashboard.cfg)
        except Exception:
            pass
        if hasattr(self.dashboard, "yt_pill"):
            self.dashboard.yt_pill.setText("YouTube: Connected")
        self.yt_status.setText(
            f"Connected: {info.get('channel_title')} ({info.get('channel_id')}) | "
            f"Last check: {info.get('checked_at')}"
        )

    def _on_yt_refresh_error(self, err: str):
        self.yt_refresh_btn.setEnabled(True)
        self.yt_refresh_btn.setText("⟳ Refresh Connection")
        low = err.lower()
        if "not authenticated" in low or "no saved" in low:
            self.yt_status.setText("Disconnected: No saved OAuth credentials found.")
        elif "refresh failed" in low or "revoked" in low or "expired" in low or "invalid" in low and "token" in low:
            self.yt_status.setText(
                "Authentication expired: Your YouTube session has expired. Please reconnect your Google account."
            )
            QMessageBox.warning(
                self,
                "YouTube Session Expired",
                "Your YouTube session has expired. Please reconnect your Google account using Connect YouTube.",
            )
        elif "client_secrets" in low or "oauth credentials file not found" in low or "oauth client_secrets" in low:
            self.yt_status.setText(f"Configuration error: {err}")
            QMessageBox.warning(self, "YouTube Configuration Error", err)
        else:
            self.yt_status.setText(f"Connection error: {err}")
            QMessageBox.warning(self, "YouTube Connection Error", err)

    def _on_yt_success(self, info: dict):
        self.dashboard.cfg.setdefault("youtube", {}).update({
            "connected": True,
            "channel_id": info.get("channel_id"),
            "channel_title": info.get("channel_title"),
            "last_checked_at": info.get("checked_at"),
        })
        from app.dashboard import save_config
        try:
            save_config(self.dashboard.cfg)
        except Exception:
            pass
        self.yt_status.setText(
            f"Connected: {info.get('channel_title')} ({info.get('channel_id')}) | "
            f"Last check: {info.get('checked_at')}"
        )
        QMessageBox.information(
            self,
            "YouTube Connected",
            f"Channel: {info.get('channel_title')}\nID: {info.get('channel_id')}",
        )

    def _on_yt_error(self, err: str):
        self.yt_status.setText(f"Connection error: {err}")
        QMessageBox.warning(self, "YouTube Error", err)

    def show_oauth_guide(self):
        QMessageBox.information(
            self,
            "Google Cloud OAuth Setup Guide",
            "1. Create a Google Cloud project.\n"
            "2. Enable 'YouTube Data API v3'.\n"
            "3. Configure the OAuth consent screen.\n"
            "4. Create OAuth 2.0 Client ID (Application type: Desktop app).\n"
            "5. Download the JSON file and save it as:\n"
            f"   {self._secrets_path()}\n"
            "6. Click 'Connect YouTube' in Settings.",
        )

    def save_all(self):
        candidate = copy.deepcopy(self.dashboard.cfg)
        candidate["folders"]["raw"] = self.raw_edit.text().strip()
        candidate["folders"]["final"] = self.final_edit.text().strip()
        candidate["folders"]["watermark_image"] = self.wm_edit.text().strip()
        candidate["watermark"] = {
            "position": self.wm_pos.currentText(),
            "scale_percent": self.wm_scale.value(),
            "opacity": self.wm_opacity.value(),
            "margin_x_percent": self.wm_mx.value(),
            "margin_y_percent": self.wm_my.value(),
        }
        candidate["watermark_portrait"] = {
            "position": self.wmp_pos.currentText(),
            "scale_percent": self.wmp_scale.value(),
            "opacity": self.wmp_opacity.value(),
            "margin_x_percent": self.wmp_mx.value(),
            "margin_y_percent": self.wmp_my.value(),
        }
        candidate["youtube"]["visibility"] = self.vis_combo.currentText()
        candidate["youtube"]["made_for_kids"] = self.made_for_kids.isChecked()
        candidate["youtube"]["notify_subscribers"] = self.notify_subs.isChecked()
        candidate["cleanup"]["auto_recycle_after_verified_upload"] = self.auto_recycle.isChecked()
        candidate["cleanup"]["require_confirmation"] = self.req_confirm.isChecked()
        candidate.setdefault("ffmpeg", {})["ffmpeg_path"] = self.ffmpeg_edit.text().strip()
        self.dashboard.persist_config(candidate, "Settings saved.")
