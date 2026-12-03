import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from core.logger import get_logger
from core.ollama_client import OllamaClient, OllamaError

logger = get_logger("autouploader.planner")

ALLOWED_ACTION_TYPES = {
    "TRIM_START",
    "TRIM_END",
    "TRIM_SEGMENT",
    "CROP_ASPECT_RATIO",
    "SCALE_ASPECT_RATIO",
    "BRIGHTNESS_ADJUST",
    "CONTRAST_ADJUST",
    "SATURATION_ADJUST",
    "PRESERVE_ORIGINAL",
}

ALLOWED_RISK_LEVELS = {"low", "medium", "high"}

REQUIRED_PLAN_KEYS = [
    "job_id",
    "source_filename",
    "editing_required",
    "overall_assessment",
    "preservation_notes",
    "detected_issues",
    "recommended_actions",
    "rejected_or_avoided_actions",
    "target_aspect_ratio",
    "estimated_output_duration_seconds",
    "confidence_level",
    "decision_model",
    "created_at",
]

REQUIRED_ACTION_KEYS = [
    "action_id",
    "action_type",
    "reason",
    "start_time_seconds",
    "end_time_seconds",
    "parameters",
    "risk_level",
    "requires_user_approval",
]


class EditingPlanError(Exception):
    """Raised when editing-plan generation or validation fails."""


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _validate_numeric_bounds(action_type: str, params: Dict[str, Any]) -> None:
    bounds = {
        "BRIGHTNESS_ADJUST": ("brightness", -0.5, 0.5),
        "CONTRAST_ADJUST": ("contrast", 0.5, 1.5),
        "SATURATION_ADJUST": ("saturation", 0.5, 1.5),
    }
    if action_type in bounds:
        key, low, high = bounds[action_type]
        if key in params:
            val = params[key]
            if not isinstance(val, (int, float)) or isinstance(val, bool) or not (low <= float(val) <= high):
                raise EditingPlanError(
                    f"Parameter '{key}' for {action_type} must be between {low} and {high}, got {val!r}."
                )


def validate_editing_plan(plan: Any, video_duration: Optional[float] = None) -> Dict[str, Any]:
    """Validate an editing plan dict against the strict Phase 3 schema and safety bounds."""
    if not isinstance(plan, dict) or not plan:
        raise EditingPlanError("Editing plan must be a non-empty JSON object.")

    missing = [k for k in REQUIRED_PLAN_KEYS if k not in plan]
    if missing:
        raise EditingPlanError(f"Editing plan missing required fields: {', '.join(missing)}")

    if not isinstance(plan["editing_required"], bool):
        raise EditingPlanError("'editing_required' must be a boolean.")
    if not isinstance(plan["detected_issues"], list):
        raise EditingPlanError("'detected_issues' must be a list.")
    if not isinstance(plan["recommended_actions"], list):
        raise EditingPlanError("'recommended_actions' must be a list.")
    if not isinstance(plan["rejected_or_avoided_actions"], list):
        raise EditingPlanError("'rejected_or_avoided_actions' must be a list.")

    est_dur = plan["estimated_output_duration_seconds"]
    if not isinstance(est_dur, (int, float)) or isinstance(est_dur, bool) or est_dur < 0:
        raise EditingPlanError("'estimated_output_duration_seconds' must be a non-negative number.")

    dur = float(video_duration) if video_duration is not None else None

    for idx, action in enumerate(plan["recommended_actions"]):
        if not isinstance(action, dict):
            raise EditingPlanError(f"Action at index {idx} must be an object.")
        missing_act = [k for k in REQUIRED_ACTION_KEYS if k not in action]
        if missing_act:
            raise EditingPlanError(
                f"Action at index {idx} missing required fields: {', '.join(missing_act)}"
            )

        atype = action["action_type"]
        if atype not in ALLOWED_ACTION_TYPES:
            raise EditingPlanError(f"Unsupported action_type: {atype!r}")

        risk = str(action["risk_level"]).lower()
        if risk not in ALLOWED_RISK_LEVELS:
            raise EditingPlanError(f"Invalid risk_level {action['risk_level']!r} in action {idx}.")

        if not isinstance(action["requires_user_approval"], bool):
            raise EditingPlanError(f"'requires_user_approval' must be a boolean in action {idx}.")

        if not isinstance(action["parameters"], dict):
            raise EditingPlanError(f"'parameters' must be an object in action {idx}.")

        start = action["start_time_seconds"]
        end = action["end_time_seconds"]

        for label, val in (("start_time_seconds", start), ("end_time_seconds", end)):
            if val is not None:
                if not isinstance(val, (int, float)) or isinstance(val, bool):
                    raise EditingPlanError(f"'{label}' must be a number or null in action {idx}.")
                if val < 0:
                    raise EditingPlanError(f"'{label}' cannot be negative in action {idx}.")
                if dur is not None and dur > 0 and val > dur:
                    raise EditingPlanError(
                        f"'{label}' ({val}s) exceeds video duration ({dur}s) in action {idx}."
                    )

        if start is not None and end is not None and start >= end:
            raise EditingPlanError(
                f"'start_time_seconds' ({start}) must be less than 'end_time_seconds' ({end}) in action {idx}."
            )

        _validate_numeric_bounds(atype, action["parameters"])

    return plan


class EditingPlanner:
    """Generates and validates conservative AI editing plans using Ollama."""

    def __init__(self, db, client: OllamaClient, cfg: Dict[str, Any]):
        self.db = db
        self.client = client
        self.cfg = cfg

    def _build_prompt(self, job: Any) -> str:
        video_cfg = self.cfg.get("video", {})
        target_ratio = video_cfg.get("target_aspect_ratio", "9:16")
        max_duration = video_cfg.get("max_duration_seconds", 180)
        decision_model = self.cfg.get("ollama", {}).get("decision_model", "qwen3.5:4b")
        now_iso = datetime.now(timezone.utc).isoformat()

        return (
            "You are a conservative video editing planner for YouTube Shorts.\n"
            "Evaluate whether this video actually needs editing. If the video is already good, "
            "set editing_required to false and recommend PRESERVE_ORIGINAL.\n"
            "Never invent timestamps, events, or visual defects. Preserve the complete transformation.\n\n"
            f"Job ID: {job['id']}\n"
            f"Source filename: {job['filename']}\n"
            f"Duration (seconds): {job['video_duration']}\n"
            f"Resolution: {job['resolution']}\n"
            f"Frame rate: {job['frame_rate']}\n"
            f"Target aspect ratio: {target_ratio}\n"
            f"Maximum duration (seconds): {max_duration}\n"
            f"Decision model: {decision_model}\n"
            f"Timestamp: {now_iso}\n\n"
            f"Saved Phase 2 Analysis JSON:\n{job['analysis_json']}\n\n"
            f"Allowed action_type values: {sorted(ALLOWED_ACTION_TYPES)}\n"
            f"Required top-level JSON keys: {REQUIRED_PLAN_KEYS}\n"
            f"Required keys for each item in recommended_actions: {REQUIRED_ACTION_KEYS}\n"
            "Return valid JSON only with no Markdown code fences or extra text."
        )

    def generate_plan(self, job_id: int, progress_cb=None) -> Dict[str, Any]:
        """Generate, validate, and persist an editing plan for a completed Phase 2 job."""
        job = self.db.get_job(job_id)
        if not job:
            raise EditingPlanError(f"Job {job_id} not found.")
        if job["analysis_status"] != "ANALYSIS_COMPLETED" or not job["analysis_json"]:
            raise EditingPlanError(f"Job {job_id} does not have a completed Phase 2 analysis.")

        decision_model = self.cfg.get("ollama", {}).get("decision_model", "qwen3.5:4b")
        timeout = int(self.cfg.get("ollama", {}).get("request_timeout_seconds", 600))
        num_ctx = int(self.cfg.get("ollama", {}).get("num_ctx", 8192))

        try:
            self.db.reset_editing_plan_for_retry(job_id, decision_model=decision_model)
            if progress_cb:
                progress_cb(job_id, "PLANNING", f"Generating editing plan with {decision_model}...")

            prompt = self._build_prompt(job)
            raw_response = self.client.chat(
                model=decision_model,
                prompt=prompt,
                timeout=timeout,
                think=False,
                options={"num_ctx": num_ctx},
                response_format="json",
            )
            self.db.update_editing_plan_state(
                job_id, "PLANNING", editing_plan_raw_response=raw_response
            )

            def _parse_and_validate(text: str) -> Dict[str, Any]:
                cleaned = _strip_code_fences(text)
                parsed_obj = json.loads(cleaned)
                return validate_editing_plan(parsed_obj, video_duration=job["video_duration"])

            try:
                validated = _parse_and_validate(raw_response)
            except (json.JSONDecodeError, EditingPlanError) as first_err:
                logger.warning(
                    "Initial editing plan invalid for job %s (%s). Attempting one repair request.",
                    job_id,
                    first_err,
                )
                repair_prompt = (
                    "The previous editing plan response was invalid JSON or failed schema validation.\n"
                    f"Error: {first_err}\n"
                    f"Required top-level JSON keys: {REQUIRED_PLAN_KEYS}\n"
                    f"Required keys per recommended_actions item: {REQUIRED_ACTION_KEYS}\n"
                    f"Allowed action_type values: {sorted(ALLOWED_ACTION_TYPES)}\n"
                    "Return valid JSON only matching the schema.\n\n"
                    f"Original malformed response:\n{raw_response[:4000]}"
                )
                repaired_response = self.client.chat(
                    model=decision_model,
                    prompt=repair_prompt,
                    timeout=timeout,
                    think=False,
                    options={"num_ctx": num_ctx},
                    response_format="json",
                )
                combined_raw = json.dumps(
                    {"original_response": raw_response, "repaired_response": repaired_response},
                    indent=2,
                )
                self.db.update_editing_plan_state(
                    job_id, "PLANNING", editing_plan_raw_response=combined_raw
                )
                try:
                    validated = _parse_and_validate(repaired_response)
                except (json.JSONDecodeError, EditingPlanError) as second_err:
                    raise EditingPlanError(
                        f"Editing plan invalid after repair attempt: {second_err}"
                    ) from second_err

            self.db.save_editing_plan(
                job_id=job_id,
                editing_plan_json=json.dumps(validated, indent=2),
                decision_model=decision_model,
            )

            if progress_cb:
                progress_cb(job_id, "PLAN_READY", "Editing plan ready.")
            return validated

        except (OllamaError, EditingPlanError) as exc:
            logger.error("Editing plan failed for job %s: %s", job_id, exc)
            self.db.update_editing_plan_state(job_id, "PLAN_FAILED", editing_plan_error=str(exc))
            if progress_cb:
                progress_cb(job_id, "PLAN_FAILED", str(exc))
            raise EditingPlanError(str(exc)) from exc
        except Exception as exc:
            logger.exception("Unexpected editing plan error for job %s", job_id)
            self.db.update_editing_plan_state(job_id, "PLAN_FAILED", editing_plan_error=str(exc))
            if progress_cb:
                progress_cb(job_id, "PLAN_FAILED", str(exc))
            raise EditingPlanError(str(exc)) from exc
