from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

ALLOWED_TASK_OPERATIONS = {
    "DIAGNOSE_CAPABILITIES",
    "CONFIGURE_PROJECT",
    "IMPORT_OTIO",
    "VALIDATE_TIMELINE",
    "SUBMIT_RENDER",
    "GET_RENDER_STATUS",
}

CAPABILITY_STATES = {
    "SUPPORTED",
    "UNSUPPORTED",
    "NOT_YET_VERIFIED",
    "FAILED_DURING_TESTING",
}

VALIDATION_STATUSES = {"PASS", "WARNING", "FAIL"}


@dataclass
class ResolveProjectProfile:
    timeline_width: int = 1080
    timeline_height: int = 1920
    aspect_ratio: str = "9:16"
    frame_rate: float = 29.97
    pixel_aspect_ratio: str = "Square"
    output_format: str = "MP4"
    video_codec: str = "H.264"
    audio_codec: str = "AAC"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ResolveTask:
    task_id: str
    operation: str
    created_at: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    status: str = "PENDING"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ResolveTaskResponse:
    task_id: str
    success: bool
    result: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    resolve_version: Optional[str] = None
    completed_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
