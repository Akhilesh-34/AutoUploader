import time
from typing import Optional

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QProgressBar,
    QVBoxLayout,
)

from core.activity_manager import ActivityEvent, ActivityManager


class LiveActivityPanel(QFrame):
    """Persistent compact Live Activity & Progress panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panel")
        self._start_time: Optional[float] = None
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._update_elapsed)
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(6)

        top = QHBoxLayout()
        self.op_lbl = QLabel("LIVE ACTIVITY — Idle")
        self.op_lbl.setStyleSheet("font-weight:700; font-size:13px;")
        self.status_lbl = QLabel("IDLE")
        self.status_lbl.setObjectName("muted")
        self.elapsed_lbl = QLabel("00:00")
        self.elapsed_lbl.setObjectName("muted")
        top.addWidget(self.op_lbl)
        top.addStretch()
        top.addWidget(self.elapsed_lbl)
        top.addWidget(self.status_lbl)
        lay.addLayout(top)

        self.detail_lbl = QLabel("Ready")
        self.detail_lbl.setObjectName("muted")
        self.detail_lbl.setWordWrap(True)
        lay.addWidget(self.detail_lbl)

        prog_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.batch_lbl = QLabel("")
        self.batch_lbl.setObjectName("muted")
        prog_row.addWidget(self.progress_bar, 1)
        prog_row.addWidget(self.batch_lbl)
        lay.addLayout(prog_row)

        self.history_list = QListWidget()
        self.history_list.setMaximumHeight(88)
        lay.addWidget(self.history_list)

    def _update_elapsed(self):
        if self._start_time is None:
            return
        secs = int(time.monotonic() - self._start_time)
        self.elapsed_lbl.setText(f"{secs // 60:02d}:{secs % 60:02d}")

    def apply_event(self, event: ActivityEvent, manager: ActivityManager):
        self.op_lbl.setText(f"LIVE ACTIVITY — {event.operation}")
        self.status_lbl.setText(event.status)

        if event.status == "RUNNING":
            if self._start_time is None:
                self._start_time = time.monotonic()
                self._timer.start()
        else:
            self._timer.stop()
            self._start_time = None

        detail = event.message or event.stage or ""
        if event.filename:
            detail = f"{event.filename} — {detail}" if detail else event.filename
        if event.error:
            detail = f"Error: {event.error}"
        self.detail_lbl.setText(detail or "Ready")

        if event.status == "RUNNING" and event.percentage is None:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            if event.percentage is not None:
                self.progress_bar.setValue(event.percentage)
            elif event.status == "COMPLETED":
                self.progress_bar.setValue(100)
            else:
                self.progress_bar.setValue(0)

        if event.total is not None and event.total > 0:
            self.batch_lbl.setText(
                f"{event.current or 0}/{event.total} | Done: {event.completed_count} | "
                f"Failed: {event.failed_count} | Left: {event.remaining_count}"
            )
        else:
            self.batch_lbl.setText("")

        self.history_list.clear()
        for item in reversed(manager.get_history()):
            self.history_list.addItem(ActivityManager.format_history_line(item))
