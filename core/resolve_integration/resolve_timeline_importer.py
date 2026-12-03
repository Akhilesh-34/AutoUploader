import json
from pathlib import Path
from typing import Any, Dict

from core.resolve_integration.models import ResolveTask
from core.resolve_integration.resolve_task_manager import ResolveTaskManager


class ResolveTimelineImportError(Exception):
    """Raised when pre-import OTIO or media checks fail."""


class ResolveTimelineImporter:
    """Validates OTIO + source media before queuing an IMPORT_OTIO task."""

    def __init__(self, task_manager: ResolveTaskManager):
        self.task_manager = task_manager

    def validate_pre_import(self, otio_path: Path, source_path: Path) -> Dict[str, Any]:
        otio = Path(otio_path)
        src = Path(source_path)
        if not otio.is_file():
            raise ResolveTimelineImportError(f"OTIO file not found: {otio}")
        if not src.is_file():
            raise ResolveTimelineImportError(f"Source video file not found: {src}")
        try:
            doc = json.loads(otio.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ResolveTimelineImportError(f"Invalid OTIO file: {exc}") from exc
        return {"timeline_name": doc.get("name"), "otio_path": str(otio.resolve()), "source_path": str(src.resolve())}

    def queue_import_otio(self, otio_path: Path, source_path: Path) -> ResolveTask:
        info = self.validate_pre_import(otio_path, source_path)
        return self.task_manager.create_task("IMPORT_OTIO", info)
