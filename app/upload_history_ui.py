from PyQt6.QtGui import QDesktopServices
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)


class UploadHistoryTab(QWidget):
    """Upload History tab showing YouTube IDs, URLs, schedules, and cleanup status."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Title", "YouTube ID", "YouTube URL", "Upload Status", "Scheduled Time", "Upload Date", "Cleanup"]
        )
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table, 1)

        row = QHBoxLayout()
        btn_open = QPushButton("Open YouTube URL")
        btn_open.clicked.connect(self.open_selected_url)
        row.addWidget(btn_open)
        row.addStretch()
        layout.addLayout(row)

    def refresh(self, jobs):
        uploaded = [j for j in jobs if j["youtube_video_id"] or j["upload_status"] in {"UPLOADED", "SCHEDULED", "FAILED"}]
        self.table.setRowCount(len(uploaded))
        for r, j in enumerate(uploaded):
            vals = [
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

    def open_selected_url(self):
        row = self.table.currentRow()
        if row < 0:
            return
        url = self.table.item(row, 2).text()
        if url.startswith("http"):
            QDesktopServices.openUrl(QUrl(url))
        else:
            QMessageBox.information(self, "No URL", "No YouTube URL recorded for this row.")
