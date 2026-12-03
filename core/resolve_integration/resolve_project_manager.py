from typing import Any, Dict

from core.resolve_integration.models import ResolveProjectProfile, ResolveTask
from core.resolve_integration.resolve_task_manager import ResolveTaskManager


class ResolveProjectManager:
    """Prepares Resolve project configuration tasks with safe defaults."""

    def __init__(self, task_manager: ResolveTaskManager):
        self.task_manager = task_manager

    def queue_configure_project(self, project_name: str, profile: ResolveProjectProfile) -> ResolveTask:
        if not project_name or not project_name.strip():
            raise ValueError("Project name cannot be empty.")
        params: Dict[str, Any] = {"project_name": project_name.strip(), **profile.to_dict()}
        return self.task_manager.create_task("CONFIGURE_PROJECT", params)
