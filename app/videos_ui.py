import os
from datetime import timezone
from pathlib import Path
from typing import Any, Dict, List

from PyQt6.QtCore import QDateTime, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDateTimeEdit,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.cleanup_manager import CleanupError, safe_cleanup_job
from core.video_scanner import scan_raw_folder
from core.watermark_processor import WatermarkError, apply_watermark
from core.youtube_client import YouTubeClient, YouTubeUploadError


class ScanWorker(QThread):
    finished_signal = pyqtSignal(dict)
    error_signal = pyqtSignal(str)

    def __init__(self, db, raw_folder: str, thumbs_dir: Path, recursive: bool, ffmpeg_path: str, ffprobe_path: str):
        super().__init__()
        self.db = db
        self.raw_folder = raw_folder
        self.thumbs_dir = thumbs_dir
        self.recursive = recursive
        self.ffmpeg_path = ffmpeg_path or None
        self.ffprobe_path = ffprobe_path or None

    def run(self):
        try:
            res = scan_raw_folder(
                self.db,
                self.raw_folder,
                self.thumbs_dir,
                recursive=self.recursive,
                ffmpeg_path=self.ffmpeg_path,
                ffprobe_path=self.ffprobe_path,
            )
            self.finished_signal.emit(res)
        except Exception as exc:
            self.error_signal.emit(str(exc))


class WatermarkWorker(QThread):
    progress_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(int, int, str)

    def __init__(self, db, cfg: Dict[str, Any], root_dir: Path, job_ids: List[int]):
        super().__init__()
        self.db = db
        self.cfg = cfg
        self.root_dir = Path(root_dir)
        self.job_ids = list(job_ids)

    def _abs(self, val: str) -> Path:
        p = Path(val).expanduser()
        return (self.root_dir / p).resolve() if not p.is_absolute() else p.resolve()

    def run(self):
        wm_cfg = self.cfg.get("watermark", {})
        folders = self.cfg.get("folders", {})
        ffmpeg_cfg = self.cfg.get("ffmpeg", {})
        wm_path = self._abs(folders.get("watermark_image", "storage/watermark/after_action_logo.png"))
        final_dir = self._abs(folders.get("final", "storage/final"))

        ok = 0
        fail = 0
        msgs: List[str] = []
        for jid in self.job_ids:
            job = self.db.get_job(jid)
            if not job:
                fail += 1
                continue
            self.progress_signal.emit(f"Watermarking {job['filename']}...")
            try:
                res = apply_watermark(
                    source_path=Path(job["source_path"]),
                    watermark_path=wm_path,
                    output_dir=final_dir,
                    position=wm_cfg.get("position", "bottom-right"),
                    scale_percent=float(wm_cfg.get("scale_percent", 18.0)),
                    opacity=float(wm_cfg.get("opacity", 0.85)),
                    margin_x=int(wm_cfg.get("margin_x", 24)),
                    margin_y=int(wm_cfg.get("margin_y", 24)),
                    ffmpeg_path=ffmpeg_cfg.get("ffmpeg_path") or None,
                    ffprobe_path=ffmpeg_cfg.get("ffprobe_path") or None,
                    overwrite=True,
                )
                self.db.update_watermark_result(jid, res["output_path"], "PROCESSED")
                ok += 1
            except WatermarkError as exc:
                self.db.update_watermark_result(jid, job["final_path"] or "", "FAILED", notes=str(exc))
                fail += 1
                msgs.append(f"{job['filename']}: {exc}")
        self.finished_signal.emit(ok, fail, "\n".join(msgs))


class UploadWorker(QThread):
    progress_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)

    def __init__(self, db, cfg: Dict[str, Any], root_dir: Path, job_id: int, publish_at: str = None, confirm_cleanup: bool = False):
        super().__init__()
        self.db = db
        self.cfg = cfg
        self.root_dir = Path(root_dir)
        self.job_id = job_id
        self.publish_at = publish_at
        self.confirm_cleanup = confirm_cleanup

    def _abs(self, val: str) -> Path:
        p = Path(val).expanduser()
        return (self.root_dir / p).resolve() if not p.is_absolute() else p.resolve()

    def run(self):
        job = self.db.get_job(self.job_id)
        if not job:
            self.finished_signal.emit(False, "Job not found.")
            return
        video_to_upload = Path(job["final_path"] or job["source_path"])
        yt = YouTubeClient(
            self.root_dir / "config" / "client_secrets.json",
            self.root_dir / "config" / "youtube_token.json",
        )
        try:
            self.progress_signal.emit(f"Uploading {video_to_upload.name}...")
            res = yt.upload_video(
                video_path=video_to_upload,
                title=job["title"] or video_to_upload.stem,
                description=job["description"] or "",
                hashtags=job["hashtags"] or "",
                visibility=job["visibility"] or self.cfg.get("youtube", {}).get("visibility", "public"),
                publish_at=self.publish_at,
                progress_cb=lambda pct: self.progress_signal.emit(f"Uploading {video_to_upload.name}: {pct}%"),
            )
            status_str = "SCHEDULED" if self.publish_at else "UPLOADED"
            self.db.record_upload_result(
                self.job_id,
                upload_status=status_str,
                video_id=res["video_id"],
                url=res["url"],
                scheduled_publish_time=res.get("publish_at"),
                verified=True,
            )
            cleanup_cfg = self.cfg.get("cleanup", {})
            if cleanup_cfg.get("auto_recycle_after_verified_upload", False):
                raw_root = self._abs(self.cfg["folders"]["raw"])
                final_root = self._abs(self.cfg["folders"]["final"])
                safe_cleanup_job(
                    self.db,
                    self.job_id,
                    raw_root,
                    final_root,
                    enabled=True,
                    confirmation_granted=self.confirm_cleanup,
                )
            self.finished_signal.emit(True, f"{status_str}: {res['url']}")
        except (YouTubeUploadError, CleanupError, Exception) as exc:
            self.db.record_upload_result(self.job_id, upload_status="FAILED", verified=False)
            self.finished_signal.emit(False, str(exc))


class VideosTab(QWidget):
    """Videos tab: list, watermark, preview, and upload/schedule."""

    def __init__(self, dashboard):
        super().__init__()
        self.dashboard = dashboard
        self._wm_worker = None
        self._upload_worker = None
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Thumb", "ID", "Filename", "Duration", "Resolution", "Processing", "Upload"]
        )
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._on_select)
        layout.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        self.btn_watermark = QPushButton("Apply Watermark")
        self.btn_preview = QPushButton("Preview Processed Video")
        self.btn_watermark.clicked.connect(self.apply_watermark_selected)
        self.btn_preview.clicked.connect(self.preview_selected)
        btn_row.addWidget(self.btn_watermark)
        btn_row.addWidget(self.btn_preview)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        form_box = QGroupBox("Upload & Schedule Details")
        form = QFormLayout(form_box)
        self.title_edit = QLineEdit()
        self.desc_edit = QTextEdit()
        self.desc_edit.setMaximumHeight(65)
        self.tags_edit = QLineEdit()
        self.vis_combo = QComboBox()
        self.vis_combo.addItems(["public", "unlisted", "private"])
        self.sched_dt = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.sched_dt.setCalendarPopup(True)

        form.addRow("Title", self.title_edit)
        form.addRow("Description", self.desc_edit)
        form.addRow("Hashtags", self.tags_edit)
        form.addRow("Visibility", self.vis_combo)
        form.addRow("Schedule Time", self.sched_dt)

        up_row = QHBoxLayout()
        self.btn_upload_now = QPushButton("Upload Now")
        self.btn_schedule = QPushButton("Schedule Upload")
        self.btn_upload_now.clicked.connect(lambda: self.start_upload(scheduled=False))
        self.btn_schedule.clicked.connect(lambda: self.start_upload(scheduled=True))
        up_row.addWidget(self.btn_upload_now)
        up_row.addWidget(self.btn_schedule)
        up_row.addStretch()
        form.addRow("", up_row)
        layout.addWidget(form_box)

    def refresh(self, jobs):
        self.table.setRowCount(len(jobs))
        for r, j in enumerate(jobs):
            thumb_lbl = QLabel()
            thumb_path = j["thumbnail_path"] if "thumbnail_path" in j.keys() else None
            if thumb_path and Path(thumb_path).is_file():
                pix = QPixmap(thumb_path).scaled(64, 36, Qt.AspectRatioMode.KeepAspectRatio)
                thumb_lbl.setPixmap(pix)
            self.table.setCellWidget(r, 0, thumb_lbl)
            dur = f"{j['video_duration']:.1f}s" if j["video_duration"] else "-"
            vals = [
                j["id"],
                j["filename"],
                dur,
                j["resolution"] or "-",
                j["processing_status"] if "processing_status" in j.keys() else "NEW",
                j["upload_status"] if "upload_status" in j.keys() else "NOT_UPLOADED",
            ]
            for c, val in enumerate(vals, start=1):
                self.table.setItem(r, c, QTableWidgetItem(str(val or "")))

    def _selected_job_ids(self) -> List[int]:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        return [int(self.table.item(r, 1).text()) for r in rows]

    def _on_select(self):
        ids = self._selected_job_ids()
        if not ids:
            return
        job = self.dashboard.db.get_job(ids[0])
        if job:
            self.title_edit.setText(job["title"] or Path(job["filename"]).stem)
            self.desc_edit.setPlainText(job["description"] or "")
            self.tags_edit.setText(job["hashtags"] or "")

    def apply_watermark_selected(self):
        ids = self._selected_job_ids()
        if not ids:
            QMessageBox.information(self, "Select videos", "Select one or more videos first.")
            return
        if self._wm_worker and self._wm_worker.isRunning():
            return
        self.btn_watermark.setEnabled(False)
        self._wm_worker = WatermarkWorker(self.dashboard.db, self.dashboard.cfg, self.dashboard.root_dir, ids)
        self._wm_worker.progress_signal.connect(self.dashboard.set_progress_text)
        self._wm_worker.finished_signal.connect(self._on_wm_done)
        self._wm_worker.start()

    def _on_wm_done(self, ok: int, fail: int, errs: str):
        self.btn_watermark.setEnabled(True)
        self.dashboard.refresh_jobs()
        self.dashboard.set_progress_text(f"Watermark finished: {ok} succeeded, {fail} failed.")
        if errs:
            QMessageBox.warning(self, "Watermark warnings", errs)

    def preview_selected(self):
        ids = self._selected_job_ids()
        if not ids:
            return
        job = self.dashboard.db.get_job(ids[0])
        if not job:
            return
        target = job["final_path"] or job["source_path"]
        if target and Path(target).is_file():
            os.startfile(target)
        else:
            QMessageBox.warning(self, "Missing file", f"Video file not found: {target}")

    def start_upload(self, scheduled: bool):
        ids = self._selected_job_ids()
        if not ids:
            QMessageBox.information(self, "Select video", "Select a video first.")
            return
        jid = ids[0]
        self.dashboard.db.update_upload_metadata(
            jid,
            self.title_edit.text().strip(),
            self.desc_edit.toPlainText().strip(),
            self.tags_edit.text().strip(),
            self.vis_combo.currentText(),
        )
        publish_at = None
        if scheduled:
            dt = self.sched_dt.dateTime().toPyDateTime().astimezone(timezone.utc)
            publish_at = dt.isoformat().replace("+00:00", "Z")

        confirm_cleanup = True
        if self.dashboard.cfg.get("cleanup", {}).get("auto_recycle_after_verified_upload", False):
            if self.dashboard.cfg.get("cleanup", {}).get("require_confirmation", True):
                ans = QMessageBox.question(
                    self,
                    "Confirm Cleanup",
                    "Move raw and edited files to Recycle Bin after verified YouTube upload?",
                )
                confirm_cleanup = ans == QMessageBox.StandardButton.Yes

        self._upload_worker = UploadWorker(
            self.dashboard.db, self.dashboard.cfg, self.dashboard.root_dir, jid, publish_at, confirm_cleanup
        )
        self._upload_worker.progress_signal.connect(self.dashboard.set_progress_text)
        self._upload_worker.finished_signal.connect(self._on_upload_done)
        self._upload_worker.start()

    def _on_upload_done(self, ok: bool, msg: str):
        self.dashboard.refresh_jobs()
        self.dashboard.set_progress_text(msg)
        if ok:
            QMessageBox.information(self, "Upload Complete", msg)
        else:
            QMessageBox.critical(self, "Upload Failed", msg)
