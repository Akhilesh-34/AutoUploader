from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Deque, Dict, List, Optional

VALID_STATUSES = {"IDLE", "RUNNING", "COMPLETED", "FAILED", "CANCELLED"}


@dataclass
class ActivityEvent:
    operation: str
    stage: str = ""
    message: str = ""
    filename: Optional[str] = None
    current: Optional[int] = None
    total: Optional[int] = None
    percentage: Optional[int] = None
    status: str = "RUNNING"
    timestamp: str = field(default_factory=lambda: datetime.now().strftime("%H:%M:%S"))
    error: Optional[str] = None
    completed_count: int = 0
    failed_count: int = 0

    def __post_init__(self):
        if self.status not in VALID_STATUSES:
            raise ValueError(f"Invalid activity status: {self.status!r}")
        if self.percentage is not None:
            self.percentage = max(0, min(100, int(self.percentage)))

    @property
    def remaining_count(self) -> int:
        if self.total is None:
            return 0
        return max(0, int(self.total) - int(self.completed_count) - int(self.failed_count))


class ActivityManager:
    """In-memory activity state and bounded recent history (latest 50 events)."""

    MAX_HISTORY = 50

    def __init__(self):
        self.current_event: ActivityEvent = ActivityEvent(
            operation="Idle",
            stage="Waiting",
            message="Ready",
            status="IDLE",
        )
        self.history: Deque[ActivityEvent] = deque(maxlen=self.MAX_HISTORY)

    def record(self, event: ActivityEvent) -> ActivityEvent:
        self.current_event = event
        self.history.append(event)
        return event

    def get_history(self) -> List[ActivityEvent]:
        return list(self.history)

    @staticmethod
    def format_history_line(event: ActivityEvent) -> str:
        text = event.message or event.stage or event.operation
        if event.filename:
            text = f"{text} ({event.filename})"
        return f"{event.timestamp} — {text}"
