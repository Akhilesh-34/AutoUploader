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
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.cleanup_manager import CleanupError, safe_cleanup_job
from core.media_probe import MediaProbeError, probe_media
from core.metadata_generator import MetadataGenerationError, MetadataGenerator
from core.activity_manager import ActivityEvent
from core.ollama_client import OllamaClient
from core.video_scanner import scan_raw_folder
from core.watermark_processor import WatermarkError, apply_watermark, select_watermark_profile
from core.youtube_client import YouTubeClient, YouTubeUploadError


class ScanWorker(QThread):
    activity_signal = pyqtSignal(object)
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
        self.activity_signal.emit(
            ActivityEvent(
                operation="Raw Folder Scan",
                stage="Scanning",
                message="Scanning raw folder...",
                percentage=None,
                status="RUNNING",
            )
        )
        try:
            res = scan_raw_folder(
                self.db,
                self.raw_folder,
                self.thumbs_dir,
                recursive=self.recursive,
                ffmpeg_path=self.ffmpeg_path,
                ffprobe_path=self.ffprobe_path,
            )
            self.activity_signal.emit(
                ActivityEvent(
                    operation="Raw Folder Scan",
                    stage="Complete",
                    message=(
                        f"Found {res['total_found']} video(s). Added {res['added']} new, "
                        f"skipped {res['skipped_duplicates']} duplicate(s)."
                    ),
                    status="COMPLETED",
                )
            )
            self.finished_signal.emit(res)
        except Exception as exc:
            self.activity_signal.emit(
                ActivityEvent(
                    operation="Raw Folder Scan",
                    stage="Error",
                    message=f"Scan failed: {exc}",
                    status="FAILED",
                    error=str(exc),
                )
            )
            self.error_signal.emit(str(exc))


class WatermarkWorker(QThread):
    activity_signal = pyqtSignal(object)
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
        total = len(self.job_ids)
        if total > 0:
            self.activity_signal.emit(
                ActivityEvent(
                    operation="Batch Watermark",
                    stage="Starting",
                    message=f"Starting watermark batch ({total} video(s))...",
                    current=0,
                    total=total,
                    completed_count=0,
                    failed_count=0,
                    percentage=0,
                    status="RUNNING",
                )
            )
        for idx, jid in enumerate(self.job_ids, start=1):
            job = self.db.get_job(jid)
            if not job:
                fail += 1
                continue
            self.progress_signal.emit(f"Watermarking {job['filename']}...")
            self.activity_signal.emit(
                ActivityEvent(
                    operation="Batch Watermark",
                    stage="Watermarking",
                    message=f"Watermarking {job['filename']} ({idx}/{total})...",
                    filename=job["filename"],
                    current=idx,
                    total=total,
                    completed_count=ok,
                    failed_count=fail,
                    percentage=round((ok + fail) / total * 100) if total else 0,
                    status="RUNNING",
                )
            )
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
                    x_percent=prof.get("x_percent"),
                    y_percent=prof.get("y_percent"),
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
        self.activity_signal.emit(
            ActivityEvent(
                operation="Batch Watermark",
                stage="Complete",
                message=f"Watermark finished: {ok} succeeded, {fail} failed.",
                current=total,
                total=total,
                completed_count=ok,
                failed_count=fail,
                percentage=100,
                status="COMPLETED" if fail == 0 else "FAILED",
            )
        )
        self.finished_signal.emit(ok, fail, "\n".join(msgs))


class MetadataWorker(QThread):
    activity_signal = pyqtSignal(object)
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
        self.activity_signal.emit(
            ActivityEvent(
                operation="AI Metadata Generation",
                stage="Generating",
                message=f"Generating AI metadata ({self.section}) for {self.filename}...",
                filename=self.filename,
                percentage=None,
                status="RUNNING",
            )
        )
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
            self.activity_signal.emit(
                ActivityEvent(
                    operation="AI Metadata Generation",
                    stage="Complete",
                    message=f"Generated AI metadata for {self.filename}.",
                    filename=self.filename,
                    status="COMPLETED",
                )
            )
            self.finished_signal.emit(res)
        except MetadataGenerationError as exc:
            self.activity_signal.emit(
                ActivityEvent(
                    operation="AI Metadata Generation",
                    stage="Error",
                    message=f"Metadata generation failed: {exc}",
                    filename=self.filename,
                    status="FAILED",
                    error=str(exc),
                )
            )
            self.error_signal.emit(str(exc))
        except Exception as exc:
            self.activity_signal.emit(
                ActivityEvent(
                    operation="AI Metadata Generation",
                    stage="Error",
                    message=f"Metadata generation failed: {exc}",
                    filename=self.filename,
                    status="FAILED",
                    error=str(exc),
                )
            )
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
    activity_signal = pyqtSignal(object)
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
        op_name = "YouTube Schedule" if self.publish_at else "YouTube Upload"
        try:
            video_to_upload = validate_upload_target(job)
        except YouTubeUploadError as exc:
            self.activity_signal.emit(
                ActivityEvent(
                    operation=op_name,
                    stage="Validation",
                    message=str(exc),
                    filename=job["filename"],
                    status="FAILED",
                    error=str(exc),
                )
            )
            self.finished_signal.emit(False, str(exc))
            return
        yt = YouTubeClient(
            self.root_dir / "storage" / "youtube" / "credentials" / "client_secrets.json"
        )
        try:
            self.progress_signal.emit(f"Uploading {video_to_upload.name}...")
            self.activity_signal.emit(
                ActivityEvent(
                    operation=op_name,
                    stage="Uploading",
                    message=f"Uploading {video_to_upload.name}...",
                    filename=video_to_upload.name,
                    percentage=0,
                    status="RUNNING",
                )
            )
            tags_list = [t.strip() for t in (job["tags"] or "").split(",") if t.strip()]
            yt_cfg = self.cfg.get("youtube", {})

            def _on_upload_progress(pct: int):
                self.progress_signal.emit(f"Uploading {video_to_upload.name}: {pct}%")
                self.activity_signal.emit(
                    ActivityEvent(
                        operation=op_name,
                        stage="Uploading",
                        message=f"Uploading {video_to_upload.name}: {pct}%",
                        filename=video_to_upload.name,
                        percentage=pct,
                        status="RUNNING",
                    )
                )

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
                progress_cb=_on_upload_progress,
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
        except (YouTubeUploadError, Exception) as exc:
            self.db.record_upload_result(self.job_id, upload_status="FAILED", verified=False)
            self.activity_signal.emit(
                ActivityEvent(
                    operation=op_name,
                    stage="Upload Error",
                    message=f"Upload failed: {exc}",
                    filename=video_to_upload.name,
                    status="FAILED",
                    error=str(exc),
                )
            )
            self.finished_signal.emit(False, str(exc))
            return

        # Separate cleanup phase: never overwrite a verified upload as FAILED
        cleanup_cfg = self.cfg.get("cleanup", {})
        auto_enabled = bool(cleanup_cfg.get("auto_recycle_after_verified_upload", True))
        self.activity_signal.emit(
            ActivityEvent(
                operation="Automatic Cleanup",
                stage="Cleaning up",
                message=f"Running post-upload cleanup for {video_to_upload.name}...",
                filename=video_to_upload.name,
                percentage=None,
                status="RUNNING",
            )
        )
        try:
            raw_root = self._abs(self.cfg["folders"]["raw"])
            final_root = self._abs(self.cfg["folders"]["final"])
            c_res = safe_cleanup_job(
                self.db,
                self.job_id,
                raw_root,
                final_root,
                enabled=auto_enabled,
                confirmation_granted=self.confirm_cleanup,
            )
            self.activity_signal.emit(
                ActivityEvent(
                    operation=op_name,
                    stage="Complete",
                    message=f"{status_str}: {res['url']} (Cleanup: {c_res['cleanup_status']})",
                    filename=video_to_upload.name,
                    percentage=100,
                    status="COMPLETED",
                )
            )
            self.finished_signal.emit(True, f"{status_str}: {res['url']} (Cleanup: {c_res['cleanup_status']})")
        except (CleanupError, ValueError, Exception) as exc:
            self.activity_signal.emit(
                ActivityEvent(
                    operation=op_name,
                    stage="Cleanup Warning",
                    message=f"{status_str}: {res['url']} (Cleanup failed: {exc})",
                    filename=video_to_upload.name,
                    percentage=100,
                    status="COMPLETED",
                    error=str(exc),
                )
            )
            self.finished_signal.emit(
                True,
                f"{status_str}: {res['url']}\n\nWarning: Video uploaded successfully, but local cleanup failed: {exc}",
            )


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
        outer = QVBoxLayout(self)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(self.splitter, 1)

        # --- LEFT / TOP: Video Library ---
        lib_box = QGroupBox("Video Library")
        lib_lay = QVBoxLayout(lib_box)

        lib_bar = QHBoxLayout()
        self.btn_select_all = QPushButton("Select All")
        self.btn_deselect_all = QPushButton("Deselect All")
        self.selected_count_lbl = QLabel("Selected: 0")
        self.btn_select_all.clicked.connect(lambda: self._set_all_checked(True))
        self.btn_deselect_all.clicked.connect(lambda: self._set_all_checked(False))
        lib_bar.addWidget(self.btn_select_all)
        lib_bar.addWidget(self.btn_deselect_all)
        lib_bar.addStretch()
        lib_bar.addWidget(self.selected_count_lbl)
        lib_lay.addLayout(lib_bar)

        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(
            ["", "Thumb", "ID", "Filename", "Duration", "Resolution", "Size", "Processing", "Upload"]
        )
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.itemChanged.connect(self._on_item_changed)
        lib_lay.addWidget(self.table, 1)
        self.splitter.addWidget(lib_box)

        # --- RIGHT / BOTTOM: 3-Stage Processing Workspace ---
        work_container = QWidget()
        work_lay = QVBoxLayout(work_container)

        self.stage_lbl = QLabel("Step 1 of 3: Watermark")
        self.stage_lbl.setStyleSheet("font-size:13pt; font-weight:700;")
        work_lay.addWidget(self.stage_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.stage_stack = QStackedWidget()
        scroll.setWidget(self.stage_stack)
        work_lay.addWidget(scroll, 1)

        # Stage 1: Watermark
        s1 = QWidget()
        s1_lay = QVBoxLayout(s1)
        self.stage1_preview = QLabel("Select a video from the library")
        self.stage1_preview.setMinimumHeight(180)
        self.stage1_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stage1_status = QLabel("Status: -")
        s1_btns = QHBoxLayout()
        self.btn_watermark = QPushButton("Apply Watermark")
        self.btn_preview = QPushButton("Preview Processed Video")
        self.btn_watermark.clicked.connect(self.apply_watermark_selected)
        self.btn_preview.clicked.connect(self.preview_selected)
        s1_btns.addWidget(self.btn_watermark)
        s1_btns.addWidget(self.btn_preview)
        s1_btns.addStretch()
        s1_lay.addWidget(self.stage1_preview)
        s1_lay.addWidget(self.stage1_status)
        s1_lay.addLayout(s1_btns)
        s1_lay.addStretch()
        self.stage_stack.addWidget(s1)

        # Stage 2: AI Metadata
        s2 = QWidget()
        s2_form = QFormLayout(s2)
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
        self.title_suggestions.currentTextChanged.connect(
            lambda txt: self.title_edit.setText(txt[2:] if txt.startswith("★ ") else txt) if txt else None
        )
        self.title_edit = QLineEdit()
        self.title_count_lbl = QLabel("0/100")
        self.title_edit.textChanged.connect(lambda t: self.title_count_lbl.setText(f"{len(t)}/100"))
        self.desc_edit = QTextEdit()
        self.desc_edit.setMinimumHeight(110)
        self.tags_edit = QLineEdit()
        self.yt_tags_edit = QLineEdit()
        self.yt_tags_edit.setPlaceholderText("Comma-separated YouTube search tags")
        self.keywords_lbl = QLabel("Primary: - | Quality: -")
        self.keywords_lbl.setWordWrap(True)
        self.cat_edit = QLineEdit("22")

        s2_form.addRow("Topic / context", self.topic_edit)
        s2_form.addRow("", meta_btn_row)
        s2_form.addRow("Title suggestions", self.title_suggestions)
        s2_form.addRow("Title", self.title_edit)
        s2_form.addRow("Title length", self.title_count_lbl)
        s2_form.addRow("Description", self.desc_edit)
        s2_form.addRow("Hashtags", self.tags_edit)
        s2_form.addRow("YouTube tags", self.yt_tags_edit)
        s2_form.addRow("SEO & Quality", self.keywords_lbl)
        s2_form.addRow("Category ID", self.cat_edit)
        self.stage_stack.addWidget(s2)

        # Stage 3: Upload or Schedule
        s3 = QWidget()
        s3_form = QFormLayout(s3)
        self.yt_conn_lbl = QLabel("YouTube: Check Settings for connection")
        self.upload_title_lbl = QLabel("-")
        self.vis_combo = QComboBox()
        self.vis_combo.addItems(["public", "unlisted", "private"])
        self.sched_dt = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.sched_dt.setCalendarPopup(True)
        up_row = QHBoxLayout()
        self.btn_upload_now = QPushButton("Upload Now")
        self.btn_schedule = QPushButton("Schedule Upload")
        self.btn_upload_now.clicked.connect(lambda: self.start_upload(scheduled=False))
        self.btn_schedule.clicked.connect(lambda: self.start_upload(scheduled=True))
        up_row.addWidget(self.btn_upload_now)
        up_row.addWidget(self.btn_schedule)
        up_row.addStretch()

        s3_form.addRow("Account", self.yt_conn_lbl)
        s3_form.addRow("Title", self.upload_title_lbl)
        s3_form.addRow("Visibility", self.vis_combo)
        s3_form.addRow("Schedule Time", self.sched_dt)
        s3_form.addRow("", up_row)
        self.stage_stack.addWidget(s3)

        # Navigation bar
        nav_row = QHBoxLayout()
        self.btn_back = QPushButton("Back")
        self.btn_continue = QPushButton("Continue")
        self.btn_back.clicked.connect(self.prev_stage)
        self.btn_continue.clicked.connect(self.next_stage)
        self.btn_back.setEnabled(False)
        nav_row.addWidget(self.btn_back)
        nav_row.addStretch()
        nav_row.addWidget(self.btn_continue)
        work_lay.addLayout(nav_row)

        self.splitter.addWidget(work_container)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "splitter"):
            self.splitter.setOrientation(
                Qt.Orientation.Vertical if self.width() < 1100 else Qt.Orientation.Horizontal
            )

    def _update_stage_ui(self):
        idx = self.stage_stack.currentIndex()
        names = ["Step 1 of 3: Watermark", "Step 2 of 3: AI Metadata", "Step 3 of 3: Upload or Schedule"]
        self.stage_lbl.setText(names[idx])
        self.btn_back.setEnabled(idx > 0)
        self.btn_continue.setEnabled(idx < 2)
        if idx == 2:
            self.upload_title_lbl.setText(self.title_edit.text().strip() or "-")

    def prev_stage(self):
        idx = self.stage_stack.currentIndex()
        if idx > 0:
            self.stage_stack.setCurrentIndex(idx - 1)
            self._update_stage_ui()

    def next_stage(self):
        idx = self.stage_stack.currentIndex()
        if idx == 1:
            ids = self._selected_job_ids()
            if ids:
                job = self.dashboard.db.get_job(ids[0])
                if job and (job["processing_status"] if "processing_status" in job.keys() else "NEW") != "PROCESSED":
                    QMessageBox.warning(self, "Watermark Required", "Apply watermark before proceeding to Upload.")
                    return
        if idx < 2:
            self.stage_stack.setCurrentIndex(idx + 1)
            self._update_stage_ui()

    def _set_all_checked(self, checked: bool):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item:
                item.setCheckState(state)
        self.table.blockSignals(False)
        self._update_selected_count()

    def _on_item_changed(self, item):
        if item.column() == 0:
            self._update_selected_count()

    def _update_selected_count(self):
        n = len(self._selected_job_ids())
        self.selected_count_lbl.setText(f"Selected: {n}")

    def refresh(self, jobs):
        self.table.blockSignals(True)
        self.table.setRowCount(len(jobs))
        for r, j in enumerate(jobs):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(r, 0, chk)

            thumb_lbl = QLabel()
            thumb_path = j["thumbnail_path"] if "thumbnail_path" in j.keys() else None
            if thumb_path and Path(thumb_path).is_file():
                pix = QPixmap(thumb_path).scaled(64, 36, Qt.AspectRatioMode.KeepAspectRatio)
                thumb_lbl.setPixmap(pix)
            self.table.setCellWidget(r, 1, thumb_lbl)
            dur = f"{j['video_duration']:.1f}s" if j["video_duration"] else "-"
            fsize = f"{round((j['file_size'] or 0) / (1024 * 1024), 1)} MB" if "file_size" in j.keys() and j["file_size"] else "-"
            vals = [
                j["id"],
                j["filename"],
                dur,
                j["resolution"] or "-",
                fsize,
                j["processing_status"] if "processing_status" in j.keys() else "NEW",
                j["upload_status"] if "upload_status" in j.keys() else "NOT_UPLOADED",
            ]
            for c, val in enumerate(vals, start=2):
                self.table.setItem(r, c, QTableWidgetItem(str(val or "")))
        self.table.blockSignals(False)
        self._update_selected_count()

    def _selected_job_ids(self) -> List[int]:
        checked = []
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                checked.append(int(self.table.item(r, 2).text()))
        if checked:
            return checked
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        return [int(self.table.item(r, 2).text()) for r in rows]

    def _on_select(self):
        ids = self._selected_job_ids()
        if not ids:
            return
        job = self.dashboard.db.get_job(ids[0])
        if job:
            self.stage1_status.setText(
                f"File: {job['filename']} | Status: {job['processing_status'] if 'processing_status' in job.keys() else 'NEW'}"
            )
            thumb_path = job["thumbnail_path"] if "thumbnail_path" in job.keys() else None
            if thumb_path and Path(thumb_path).is_file():
                self.stage1_preview.setPixmap(QPixmap(thumb_path).scaled(280, 180, Qt.AspectRatioMode.KeepAspectRatio))
            else:
                self.stage1_preview.setText(job["filename"])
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
        if hasattr(self.dashboard, "on_activity"):
            self._meta_worker.activity_signal.connect(self.dashboard.on_activity)
        self._meta_worker.finished_signal.connect(self._on_meta_done)
        self._meta_worker.error_signal.connect(self._on_meta_err)
        self._meta_worker.start()

    def _on_meta_done(self, res: dict):
        self.btn_gen_meta.setEnabled(True)
        sec = res.get("_section", "full")
        if sec in {"full", "titles"}:
            self.title_suggestions.clear()
            rec = str(res.get("recommended_title") or "").strip()
            opts = [str(t).strip() for t in (res.get("title_options") or []) if str(t).strip()]
            display_opts = [f"★ {t}" if t == rec else t for t in opts]
            self.title_suggestions.addItems(display_opts)
            if rec in opts:
                self.title_suggestions.setCurrentIndex(opts.index(rec))
            self.title_edit.setText(rec)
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
        if hasattr(self.dashboard, "on_activity"):
            self._wm_worker.activity_signal.connect(self.dashboard.on_activity)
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
        if self.dashboard.cfg.get("cleanup", {}).get("auto_recycle_after_verified_upload", True):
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
        if hasattr(self.dashboard, "on_activity"):
            self._upload_worker.activity_signal.connect(self.dashboard.on_activity)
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
