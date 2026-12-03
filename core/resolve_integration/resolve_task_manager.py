import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from core.resolve_integration.models import ALLOWED_TASK_OPERATIONS, ResolveTask, ResolveTaskResponse


class ResolveTaskError(Exception):
    """Raised when a Resolve task or response is invalid."""


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class ResolveTaskManager:
    """File-based atomic JSON task queue for Resolve Workspace > Scripts."""

    def __init__(self, tasks_dir: Path):
        self.tasks_dir = Path(tasks_dir)
        self.tasks_dir.mkdir(parents=True, exist_ok=True)

    def create_task(self, operation: str, parameters: Optional[Dict[str, Any]] = None) -> ResolveTask:
        if operation not in ALLOWED_TASK_OPERATIONS:
            raise ResolveTaskError(f"Unsupported Resolve task operation: {operation!r}")
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        task = ResolveTask(
            task_id=task_id,
            operation=operation,
            created_at=datetime.now(timezone.utc).isoformat(),
            parameters=parameters or {},
            status="PENDING",
        )
        task_path = self.tasks_dir / f"{task_id}.task.json"
        _atomic_write_json(task_path, task.to_dict())
        return task

    def read_response(self, task_id: str) -> Optional[ResolveTaskResponse]:
        resp_path = self.tasks_dir / f"{task_id}.response.json"
        if not resp_path.is_file():
            return None
        try:
            data = json.loads(resp_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ResolveTaskError(f"Invalid response JSON for {task_id}: {exc}") from exc

        if data.get("task_id") != task_id:
            raise ResolveTaskError(
                f"Response task_id mismatch: expected {task_id}, got {data.get('task_id')}"
            )
        return ResolveTaskResponse(
            task_id=data["task_id"],
            success=bool(data.get("success", False)),
            result=data.get("result") or {},
            error=data.get("error"),
            resolve_version=data.get("resolve_version"),
            completed_at=str(data.get("completed_at") or ""),
        )

    def write_response(
        self,
        task_id: str,
        success: bool,
        result: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
        resolve_version: Optional[str] = None,
    ) -> Path:
        resp = ResolveTaskResponse(
            task_id=task_id,
            success=success,
            result=result or {},
            error=error,
            resolve_version=resolve_version,
            completed_at=datetime.now(timezone.utc).isoformat(),
        )
        resp_path = self.tasks_dir / f"{task_id}.response.json"
        _atomic_write_json(resp_path, resp.to_dict())
        return resp_path
