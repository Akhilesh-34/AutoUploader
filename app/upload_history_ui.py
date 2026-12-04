from pathlib import Path

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.cleanup_manager import CleanupError, safe_cleanup_job


class UploadHistoryTab(QWidget):
    """Upload History tab showing YouTube IDs, URLs, schedules, and cleanup status."""

    def __init__(self, dashboard=None):
        super().__init__(dashboard)
        self.dashboard = dashboard
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["ID", "Title", "YouTube ID", "YouTube URL", "Upload Status", "Scheduled Time", "Upload Date", "Cleanup"]
        )
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table, 1)

        row = QHBoxLayout()
        btn_open = QPushButton("Open YouTube Video")
        btn_copy = QPushButton("Copy YouTube URL")
        btn_meta = QPushButton("View Saved Metadata")
        btn_retry = QPushButton("Retry Cleanup")
        btn_diag = QPushButton("Cleanup Diagnostic")
        btn_del = QPushButton("Delete History Record")
        btn_open.clicked.connect(self.open_selected_url)
        btn_copy.clicked.connect(self.copy_selected_url)
        btn_meta.clicked.connect(self.view_saved_metadata)
        btn_retry.clicked.connect(self.retry_cleanup)
        btn_diag.clicked.connect(self.show_cleanup_diagnostic)
        btn_del.clicked.connect(self.delete_selected_record)
        for b in (btn_open, btn_copy, btn_meta, btn_retry, btn_diag, btn_del):
            row.addWidget(b)
        row.addStretch()
        layout.addLayout(row)

    def refresh(self, jobs):
        uploaded = [j for j in jobs if j["youtube_video_id"] or j["upload_status"] in {"UPLOADED", "SCHEDULED", "FAILED"}]
        self.table.setRowCount(len(uploaded))
        for r, j in enumerate(uploaded):
            vals = [
                j["id"],
                j["title"] or j["filename"],
                j["youtube_video_id"] or "-",
                j["youtube_url"] or "-",
                j["upload_status"] or "-",
                j["scheduled_publish_time"] or "-",
                j["upload_completed_at"] or "-",
                j["cleanup_status"] or "NOT_CLEANED",
            ]
            for c, val in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(str(val)))

    def _selected_job_id(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        return int(self.table.item(row, 0).text())

    def open_selected_url(self):
        row = self.table.currentRow()
        if row < 0:
            return
        url = self.table.item(row, 3).text()
        if url.startswith("http"):
            QDesktopServices.openUrl(QUrl(url))
        else:
            QMessageBox.information(self, "No URL", "No YouTube URL recorded for this row.")

    def copy_selected_url(self):
        row = self.table.currentRow()
        if row < 0:
            return
        url = self.table.item(row, 3).text()
        if url.startswith("http"):
            QApplication.clipboard().setText(url)
            if self.dashboard:
                self.dashboard.set_progress_text("YouTube URL copied to clipboard.")

    def view_saved_metadata(self):
        jid = self._selected_job_id()
        if jid is None or not self.dashboard:
            return
        job = self.dashboard.db.get_job(jid)
        if not job:
            return
        QMessageBox.information(
            self,
            f"Saved Metadata — {job['title'] or job['filename']}",
            f"Title: {job['title'] or '-'}\n"
            f"Category: {job['category_id'] or '-'}\n"
            f"Hashtags: {job['hashtags'] or '-'}\n"
            f"Tags: {job['tags'] or '-'}\n\n"
            f"Description:\n{job['description'] or '-'}",
        )

    def retry_cleanup(self):
        jid = self._selected_job_id()
        if jid is None or not self.dashboard:
            return
        from app.dashboard import absolute_path
        raw_root = Path(absolute_path(self.dashboard.cfg["folders"]["raw"]))
        final_root = Path(absolute_path(self.dashboard.cfg["folders"]["final"]))
        try:
            res = safe_cleanup_job(
                self.dashboard.db, jid, raw_root, final_root, enabled=True, confirmation_granted=True
            )
            self.dashboard.refresh_jobs()
            QMessageBox.information(self, "Cleanup Complete", f"Cleanup status: {res['cleanup_status']}")
        except (CleanupError, ValueError, Exception) as exc:
            self.dashboard.refresh_jobs()
            QMessageBox.warning(self, "Cleanup Failed", str(exc))

    def show_cleanup_diagnostic(self):
        if not self.dashboard:
            return
        from app.dashboard import absolute_path
        c_cfg = self.dashboard.cfg.get("cleanup", {})
        raw_root = Path(absolute_path(self.dashboard.cfg["folders"]["raw"]))
        final_root = Path(absolute_path(self.dashboard.cfg["folders"]["final"]))
        lines = [
            f"Auto cleanup enabled: {c_cfg.get('auto_recycle_after_verified_upload', True)}",
            f"Confirmation required: {c_cfg.get('require_confirmation', True)}",
            f"Configured raw folder: {raw_root}",
            f"Configured final folder: {final_root}",
        ]
        jid = self._selected_job_id()
        if jid is not None:
            job = self.dashboard.db.get_job(jid)
            if job:
                src = Path(job["source_path"]) if job["source_path"] else None
                fin = Path(job["final_path"]) if job["final_path"] else None
                lines.extend([
                    f"Job ID: {jid} | Cleanup status: {job['cleanup_status']}",
                    f"Raw path: {src} (exists={src.is_file() if src else False}, deleted={bool(job['raw_deleted'])})",
                    f"Final path: {fin} (exists={fin.is_file() if fin else False}, deleted={bool(job['final_deleted'])})",
                ])
        QMessageBox.information(self, "Cleanup Diagnostic", "\n".join(lines))

    def delete_selected_record(self):
        jid = self._selected_job_id()
        if jid is None or not self.dashboard:
            return
        ans = QMessageBox.question(
            self,
            "Delete Local History Record",
            "Delete this local AutoUploader history record?\n"
            "This will NOT delete the video from YouTube.",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.dashboard.db.delete_job(jid)
            self.dashboard.refresh_jobs()
