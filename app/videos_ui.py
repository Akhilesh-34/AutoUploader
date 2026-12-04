import os
from datetime import timezone
from pathlib import Path
from typing import Any, Dict, List

from PyQt6.QtCore import QDateTime, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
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
from core.media_probe import MediaProbeError, probe_media
from core.metadata_generator import MetadataGenerationError, MetadataGenerator
from core.ollama_client import OllamaClient
from core.video_scanner import scan_raw_folder
from core.watermark_processor import WatermarkError, apply_watermark, select_watermark_profile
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

    def __init__(self, db, cfg: Dict[str, Any], root_dir: Path, job_ids: List[int], overwrite: bool = False):
        super().__init__()
        self.db = db
        self.cfg = cfg
        self.root_dir = Path(root_dir)
        self.job_ids = list(job_ids)
        self.overwrite = overwrite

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
                src_p = Path(job["source_path"])
                ffprobe_p = ffmpeg_cfg.get("ffprobe_path") or None
                try:
                    meta = probe_media(src_p, ffprobe_path=ffprobe_p)
                    w, h = int(meta.get("width") or 1920), int(meta.get("height") or 1080)
                except MediaProbeError:
                    w, h = 1920, 1080
                prof = select_watermark_profile(w, h, self.cfg)
                res = apply_watermark(
                    source_path=src_p,
                    watermark_path=wm_path,
                    output_dir=final_dir,
                    position=prof["position"],
                    scale_percent=prof["scale_percent"],
                    opacity=prof["opacity"],
                    margin_x_percent=prof.get("margin_x_percent"),
                    margin_y_percent=prof.get("margin_y_percent"),
                    ffmpeg_path=ffmpeg_cfg.get("ffmpeg_path") or None,
                    ffprobe_path=ffprobe_p,
                    overwrite=self.overwrite,
                )
                self.db.update_watermark_result(jid, res["output_path"], "PROCESSED")
                ok += 1
            except WatermarkError as exc:
                self.db.update_watermark_result(jid, job["final_path"] or "", "FAILED", notes=str(exc))
                fail += 1
                msgs.append(f"{job['filename']}: {exc}")
        self.finished_signal.emit(ok, fail, "\n".join(msgs))


class MetadataWorker(QThread):
    finished_signal = pyqtSignal(dict)
    error_signal = pyqtSignal(str)

    def __init__(self, cfg: Dict[str, Any], filename: str, duration: float, resolution: str, user_topic: str, frame_path=None, section: str = "full"):
        super().__init__()
        self.cfg = cfg
        self.filename = filename
        self.duration = duration
        self.resolution = resolution
        self.user_topic = user_topic
        self.frame_path = frame_path
        self.section = section

    def run(self):
        try:
            ollama_cfg = self.cfg.get("ollama", {})
            client = OllamaClient(
                base_url=ollama_cfg.get("base_url", "http://localhost:11434"),
                timeout=int(ollama_cfg.get("request_timeout_seconds", 600)),
            )
            gen = MetadataGenerator(client, self.cfg)
            res = gen.generate_metadata(
                filename=self.filename,
                duration=self.duration,
                resolution=self.resolution,
                user_topic=self.user_topic,
                frame_path=self.frame_path,
                section=self.section,
            )
            res["_section"] = self.section
            self.finished_signal.emit(res)
        except MetadataGenerationError as exc:
            self.error_signal.emit(str(exc))
        except Exception as exc:
            self.error_signal.emit(str(exc))


def validate_upload_target(job: Dict[str, Any]) -> Path:
    """Ensure only a non-empty, PROCESSED watermarked final_path is uploaded (never raw)."""
    proc_status = job["processing_status"] if "processing_status" in job.keys() else None
    if proc_status != "PROCESSED":
        raise YouTubeUploadError(
            f"Refusing upload: video processing_status is '{proc_status}', expected 'PROCESSED'."
        )
    final_path = job["final_path"]
    if not final_path:
        raise YouTubeUploadError("Refusing upload: no watermarked final_path recorded.")
    target = Path(final_path)
    if not target.is_file() or target.stat().st_size == 0:
        raise YouTubeUploadError(f"Refusing upload: watermarked file missing or empty: {target}")
    return target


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
        try:
            video_to_upload = validate_upload_target(job)
        except YouTubeUploadError as exc:
            self.finished_signal.emit(False, str(exc))
            return
        yt = YouTubeClient(
            self.root_dir / "storage" / "youtube" / "credentials" / "client_secrets.json"
        )
        try:
            self.progress_signal.emit(f"Uploading {video_to_upload.name}...")
            tags_list = [t.strip() for t in (job["tags"] or "").split(",") if t.strip()]
            yt_cfg = self.cfg.get("youtube", {})
            res = yt.upload_video(
                video_path=video_to_upload,
                title=job["title"] or video_to_upload.stem,
                description=job["description"] or "",
                hashtags=job["hashtags"] or "",
                tags=tags_list,
                visibility=job["visibility"] or yt_cfg.get("visibility", "public"),
                category_id=job["category_id"] or yt_cfg.get("category", "22"),
                made_for_kids=bool(yt_cfg.get("made_for_kids", False)),
                notify_subscribers=bool(yt_cfg.get("notify_subscribers", True)),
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
        self._meta_worker = None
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

        form_box = QGroupBox("AI Metadata & Upload Details")
        form = QFormLayout(form_box)
        self.topic_edit = QLineEdit()
        self.topic_edit.setPlaceholderText("Optional short description/topic to guide local Ollama metadata...")
        meta_btn_row = QHBoxLayout()
        self.btn_gen_meta = QPushButton("Generate Metadata")
        self.btn_regen_titles = QPushButton("Regenerate Titles")
        self.btn_regen_desc = QPushButton("Regenerate Description")
        self.btn_regen_kw = QPushButton("Regenerate Keywords")
        self.btn_copy_meta = QPushButton("Copy Metadata")
        self.btn_save_meta = QPushButton("Save Metadata")
        self.btn_gen_meta.clicked.connect(lambda: self.generate_ai_metadata("full"))
        self.btn_regen_titles.clicked.connect(lambda: self.generate_ai_metadata("titles"))
        self.btn_regen_desc.clicked.connect(lambda: self.generate_ai_metadata("description"))
        self.btn_regen_kw.clicked.connect(lambda: self.generate_ai_metadata("keywords"))
        self.btn_copy_meta.clicked.connect(self.copy_metadata)
        self.btn_save_meta.clicked.connect(self.save_metadata_only)
        for b in (
            self.btn_gen_meta,
            self.btn_regen_titles,
            self.btn_regen_desc,
            self.btn_regen_kw,
            self.btn_copy_meta,
            self.btn_save_meta,
        ):
            meta_btn_row.addWidget(b)
        meta_btn_row.addStretch()

        self.title_suggestions = QComboBox()
        self.title_suggestions.currentTextChanged.connect(lambda txt: self.title_edit.setText(txt) if txt else None)
        self.title_edit = QLineEdit()
        self.title_count_lbl = QLabel("0/100")
        self.title_edit.textChanged.connect(lambda t: self.title_count_lbl.setText(f"{len(t)}/100"))
        self.desc_edit = QTextEdit()
        self.desc_edit.setMaximumHeight(65)
        self.tags_edit = QLineEdit()
        self.yt_tags_edit = QLineEdit()
        self.yt_tags_edit.setPlaceholderText("Comma-separated YouTube search tags")
        self.keywords_lbl = QLabel("Primary: - | Quality: -")
        self.keywords_lbl.setWordWrap(True)
        self.cat_edit = QLineEdit("22")
        self.vis_combo = QComboBox()
        self.vis_combo.addItems(["public", "unlisted", "private"])
        self.sched_dt = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.sched_dt.setCalendarPopup(True)

        form.addRow("Topic / context", self.topic_edit)
        form.addRow("", meta_btn_row)
        form.addRow("Title suggestions", self.title_suggestions)
        form.addRow("Title", self.title_edit)
        form.addRow("Title length", self.title_count_lbl)
        form.addRow("Description", self.desc_edit)
        form.addRow("Hashtags", self.tags_edit)
        form.addRow("YouTube tags", self.yt_tags_edit)
        form.addRow("SEO & Quality", self.keywords_lbl)
        form.addRow("Category ID", self.cat_edit)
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
            self.topic_edit.setText(job["user_topic"] or "" if "user_topic" in job.keys() else "")
            self.title_edit.setText(job["title"] or Path(job["filename"]).stem)
            self.desc_edit.setPlainText(job["description"] or "")
            self.tags_edit.setText(job["hashtags"] or "")
            self.yt_tags_edit.setText(job["tags"] or "" if "tags" in job.keys() else "")
            self.cat_edit.setText(job["category_id"] or "22" if "category_id" in job.keys() else "22")

    def generate_ai_metadata(self, section: str = "full"):
        ids = self._selected_job_ids()
        if not ids:
            QMessageBox.information(self, "Select video", "Select a video first.")
            return
        if self._meta_worker and self._meta_worker.isRunning():
            return
        job = self.dashboard.db.get_job(ids[0])
        if not job:
            return
        self.btn_gen_meta.setEnabled(False)
        self.dashboard.set_progress_text(f"Generating AI metadata ({section}) for {job['filename']}...")
        thumb = job["thumbnail_path"] if "thumbnail_path" in job.keys() else None
        self._meta_worker = MetadataWorker(
            self.dashboard.cfg,
            job["filename"],
            float(job["video_duration"] or 0.0),
            str(job["resolution"] or "unknown"),
            self.topic_edit.text().strip(),
            frame_path=thumb,
            section=section,
        )
        self._meta_worker.finished_signal.connect(self._on_meta_done)
        self._meta_worker.error_signal.connect(self._on_meta_err)
        self._meta_worker.start()

    def _on_meta_done(self, res: dict):
        self.btn_gen_meta.setEnabled(True)
        sec = res.get("_section", "full")
        if sec in {"full", "titles"}:
            self.title_suggestions.clear()
            self.title_suggestions.addItems([str(t) for t in (res.get("title_options") or [])])
            self.title_edit.setText(str(res.get("recommended_title") or ""))
        if sec in {"full", "description"}:
            self.desc_edit.setPlainText(str(res.get("description") or ""))
            self.tags_edit.setText(" ".join(str(h) for h in (res.get("hashtags") or [])))
        if sec in {"full", "keywords"}:
            self.yt_tags_edit.setText(", ".join(str(t) for t in (res.get("tags") or [])))
        if sec == "full":
            self.cat_edit.setText(str(res.get("suggested_category") or "22"))
        qa = res.get("quality_assessment") or {}
        self.keywords_lbl.setText(
            f"Primary: {res.get('primary_keyword', '-')} | Quality: {qa.get('score', '-')}/100"
        )
        self.dashboard.set_progress_text("AI metadata generated. Review and click Save Metadata.")

    def copy_metadata(self):
        text = (
            f"Title: {self.title_edit.text()}\n\n"
            f"Description:\n{self.desc_edit.toPlainText()}\n\n"
            f"Hashtags: {self.tags_edit.text()}\n"
            f"Tags: {self.yt_tags_edit.text()}"
        )
        QApplication.clipboard().setText(text)
        self.dashboard.set_progress_text("Metadata copied to clipboard.")

    def _on_meta_err(self, err: str):
        self.btn_gen_meta.setEnabled(True)
        self.dashboard.set_progress_text(f"Metadata generation failed: {err}")
        QMessageBox.warning(self, "Metadata Failed", err)

    def save_metadata_only(self):
        ids = self._selected_job_ids()
        if not ids:
            return
        self.dashboard.db.update_upload_metadata(
            ids[0],
            self.title_edit.text().strip(),
            self.desc_edit.toPlainText().strip(),
            self.tags_edit.text().strip(),
            self.vis_combo.currentText(),
            tags=self.yt_tags_edit.text().strip(),
            category_id=self.cat_edit.text().strip() or "22",
            user_topic=self.topic_edit.text().strip(),
        )
        QMessageBox.information(self, "Saved", "Metadata saved to SQLite.")

    def apply_watermark_selected(self):
        ids = self._selected_job_ids()
        if not ids:
            QMessageBox.information(self, "Select videos", "Select one or more videos first.")
            return
        if self._wm_worker and self._wm_worker.isRunning():
            return
        final_dir = Path(self.dashboard.cfg.get("folders", {}).get("final", "storage/final"))
        if not final_dir.is_absolute():
            final_dir = (self.dashboard.root_dir / final_dir).resolve()
        overwrite = False
        for jid in ids:
            job = self.dashboard.db.get_job(jid)
            if job:
                src = Path(job["source_path"])
                if (final_dir / f"{src.stem}_watermarked{src.suffix}").exists():
                    ans = QMessageBox.question(
                        self,
                        "Overwrite Existing Output?",
                        "One or more watermarked output files already exist in Final folder. Overwrite?",
                    )
                    if ans != QMessageBox.StandardButton.Yes:
                        return
                    overwrite = True
                    break
        self.btn_watermark.setEnabled(False)
        self._wm_worker = WatermarkWorker(
            self.dashboard.db, self.dashboard.cfg, self.dashboard.root_dir, ids, overwrite=overwrite
        )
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
        if self._upload_worker and self._upload_worker.isRunning():
            QMessageBox.information(self, "Upload in progress", "An upload is already running.")
            return
        jid = ids[0]
        self.dashboard.db.update_upload_metadata(
            jid,
            self.title_edit.text().strip(),
            self.desc_edit.toPlainText().strip(),
            self.tags_edit.text().strip(),
            self.vis_combo.currentText(),
            tags=self.yt_tags_edit.text().strip(),
            category_id=self.cat_edit.text().strip() or "22",
            user_topic=self.topic_edit.text().strip(),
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
