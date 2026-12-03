import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.editing_planner import EditingPlanError, validate_editing_plan
from core.ffmpeg_engine import FFmpegError, run_trim
from core.logger import get_logger
from core.media_probe import MediaProbeError, probe_media
from core.render_validator import (
    RenderValidationError,
    build_render_report,
    validate_preserve_output,
    validate_trim_output,
)
from core.scanner import sha256_file

logger = get_logger("autouploader.renderer")

SUPPORTED_RENDER_ACTIONS = {"PRESERVE_ORIGINAL", "TRIM_START", "TRIM_END"}
UNSUPPORTED_RENDER_ACTIONS = {
    "TRIM_SEGMENT",
    "CROP_ASPECT_RATIO",
    "SCALE_ASPECT_RATIO",
    "BRIGHTNESS_ADJUST",
    "CONTRAST_ADJUST",
    "SATURATION_ADJUST",
}


class RenderError(Exception):
    """Raised when rendering pre-checks, execution, or output handling fails."""


class RenderEngine:
    """Orchestrates safe FFmpeg rendering and validation for approved editing plans."""

    def __init__(self, db, cfg: Dict[str, Any], root_dir: Path):
        self.db = db
        self.cfg = cfg
        self.root_dir = Path(root_dir)

    def default_test_output_dir(self) -> Path:
        raw = self.cfg.get("folders", {}).get("render_tests", "storage/render_tests")
        p = Path(raw).expanduser()
        return (self.root_dir / p).resolve() if not p.is_absolute() else p.resolve()

    def _tool_paths(self):
        tools = self.cfg.get("ffmpeg", {})
        return tools.get("ffmpeg_path") or None, tools.get("ffprobe_path") or None

    def render_job(
        self,
        job_id: int,
        output_dir: Optional[Path] = None,
        require_approval: bool = True,
        overwrite: bool = False,
        progress_cb=None,
    ) -> Dict[str, Any]:
        """Validate and execute the saved editing plan for job_id into output_dir."""
        job = self.db.get_job(job_id)
        if not job:
            raise RenderError(f"Job {job_id} not found.")

        if not job["editing_plan_json"]:
            raise RenderError(f"Job {job_id} has no saved editing plan.")

        if require_approval and job["editing_plan_status"] != "APPROVED":
            raise RenderError(
                f"Job {job_id} editing plan must be APPROVED before rendering "
                f"(current status: {job['editing_plan_status']})."
            )

        try:
            plan = json.loads(job["editing_plan_json"])
        except json.JSONDecodeError as exc:
            raise RenderError(f"Saved editing plan JSON is corrupted: {exc}") from exc

        if plan.get("job_id") != job_id:
            raise RenderError(f"Editing plan job_id ({plan.get('job_id')}) does not match job {job_id}.")

        source_path = Path(job["source_path"])
        if not source_path.is_file():
            raise RenderError(f"Source video file not found: {source_path}")

        source_hash = sha256_file(source_path)
        if job["content_hash"] and source_hash != job["content_hash"]:
            raise RenderError("Source video SHA-256 does not match stored database fingerprint.")

        ffmpeg_path, ffprobe_path = self._tool_paths()
        try:
            source_meta = probe_media(source_path, ffprobe_path=ffprobe_path)
        except MediaProbeError as exc:
            raise RenderError(str(exc)) from exc

        try:
            validate_editing_plan(plan, video_duration=source_meta["duration"])
        except EditingPlanError as exc:
            raise RenderError(f"Editing plan failed validation: {exc}") from exc

        actions: List[Dict[str, Any]] = plan.get("recommended_actions") or []
        action_types = [a["action_type"] for a in actions]

        unsupported = [t for t in action_types if t not in SUPPORTED_RENDER_ACTIONS]
        if unsupported:
            raise RenderError(
                f"Unsupported rendering action(s): {', '.join(unsupported)}. "
                "Phase 3.2A supports only PRESERVE_ORIGINAL, TRIM_START, and TRIM_END."
            )

        is_preserve = (not plan.get("editing_required")) or ("PRESERVE_ORIGINAL" in action_types)
        if is_preserve and any(t in {"TRIM_START", "TRIM_END"} for t in action_types):
            raise RenderError("Conflicting actions: PRESERVE_ORIGINAL cannot be combined with trim actions.")

        if action_types.count("TRIM_START") > 1 or action_types.count("TRIM_END") > 1:
            raise RenderError("Conflicting actions: multiple TRIM_START or TRIM_END actions in one plan.")

        trim_start: Optional[float] = None
        trim_end: Optional[float] = None
        if not is_preserve:
            for act in actions:
                if act["action_type"] == "TRIM_START":
                    trim_start = act.get("end_time_seconds")
                    if trim_start is None:
                        trim_start = act.get("start_time_seconds")
                elif act["action_type"] == "TRIM_END":
                    trim_end = act.get("start_time_seconds")
                    if trim_end is None:
                        trim_end = act.get("end_time_seconds")

            eff_start = float(trim_start) if trim_start is not None else 0.0
            eff_end = float(trim_end) if trim_end is not None else float(source_meta["duration"])
            if eff_start < 0 or eff_end > float(source_meta["duration"]) or eff_start >= eff_end:
                raise RenderError(
                    f"Invalid trim range [{eff_start}s -> {eff_end}s] for duration {source_meta['duration']}s."
                )
            expected_duration = eff_end - eff_start
        else:
            expected_duration = float(source_meta["duration"])

        target_dir = Path(output_dir) if output_dir else self.default_test_output_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        final_output = target_dir / source_path.name
        if final_output.exists() and not overwrite:
            raise RenderError(f"Output file already exists: {final_output}")

        temp_output = target_dir / f".tmp_{job_id}_{uuid.uuid4().hex[:8]}{source_path.suffix}"
        self.db.update_render_state(job_id, "RENDERING")
        if progress_cb:
            progress_cb(job_id, "RENDERING", f"Rendering {source_path.name}...")

        started = time.monotonic()
        try:
            if is_preserve:
                shutil.copy2(source_path, temp_output)
            else:
                run_trim(
                    source_path=source_path,
                    output_path=temp_output,
                    start_time=trim_start,
                    end_time=trim_end,
                    has_audio=bool(source_meta["has_audio"]),
                    ffmpeg_path=ffmpeg_path,
                )

            if not temp_output.is_file() or temp_output.stat().st_size == 0:
                raise RenderError("Rendered temporary output file is missing or empty.")

            output_meta = probe_media(temp_output, ffprobe_path=ffprobe_path)
            output_hash = sha256_file(temp_output)

            if is_preserve:
                val_res = validate_preserve_output(source_meta, output_meta, source_hash, output_hash)
            else:
                val_res = validate_trim_output(source_meta, output_meta, expected_duration=expected_duration)

            os.replace(temp_output, final_output)
            output_meta["filename"] = final_output.name
            elapsed = time.monotonic() - started

            report = build_render_report(
                source_meta=source_meta,
                output_meta=output_meta,
                source_hash=source_hash,
                output_hash=output_hash,
                applied_actions=actions,
                render_seconds=elapsed,
                validation_result=val_res,
            )
            self.db.save_render_result(
                job_id=job_id,
                render_output_path=str(final_output),
                render_report_json=json.dumps(report, indent=2),
            )
            if progress_cb:
                progress_cb(job_id, "RENDERED", f"Rendered and validated: {final_output.name}")
            return report

        except (RenderValidationError, MediaProbeError) as exc:
            if temp_output.exists():
                temp_output.unlink(missing_ok=True)
            self.db.update_render_state(job_id, "VALIDATION_FAILED", render_error=str(exc))
            if progress_cb:
                progress_cb(job_id, "VALIDATION_FAILED", str(exc))
            raise RenderError(str(exc)) from exc
        except (FFmpegError, RenderError, OSError) as exc:
            if temp_output.exists():
                temp_output.unlink(missing_ok=True)
            self.db.update_render_state(job_id, "RENDER_FAILED", render_error=str(exc))
            if progress_cb:
                progress_cb(job_id, "RENDER_FAILED", str(exc))
            raise RenderError(str(exc)) from exc
