from pathlib import Path
from typing import Any, Dict

from core.resolve_integration.models import ResolveProjectProfile, ResolveTask
from core.resolve_integration.resolve_task_manager import ResolveTaskManager


class ResolveRenderError(Exception):
    """Raised when Resolve render pre-checks fail."""


class ResolveRenderManager:
    """Queues Resolve test-render tasks with overwrite protection."""

    def __init__(self, task_manager: ResolveTaskManager, renders_dir: Path):
        self.task_manager = task_manager
        self.renders_dir = Path(renders_dir)
        self.renders_dir.mkdir(parents=True, exist_ok=True)

    def queue_test_render(
        self,
        job_id: int,
        profile: ResolveProjectProfile,
        overwrite: bool = False,
    ) -> ResolveTask:
        output_name = f"Job_{job_id}_Resolve_Test_Render"
        target_file = self.renders_dir / f"{output_name}.mp4"
        if target_file.exists() and not overwrite:
            raise ResolveRenderError(f"Output file already exists: {target_file}")

        params: Dict[str, Any] = {
            "job_id": job_id,
            "output_dir": str(self.renders_dir.resolve()),
            "output_name": output_name,
            "target_file": str(target_file.resolve()),
            **profile.to_dict(),
        }
        return self.task_manager.create_task("SUBMIT_RENDER", params)
