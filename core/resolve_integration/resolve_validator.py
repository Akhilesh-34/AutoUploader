from typing import Any, Dict, List, Optional


def build_timeline_validation_report(
    resolve_version: Optional[str],
    project_name: Optional[str],
    timeline_name: Optional[str],
    resolution: str,
    frame_rate: float,
    duration: float,
    video_clip_count: int,
    audio_clip_count: int,
    offline_media_count: int,
    missing_sources: List[str],
    unsupported_actions: List[str],
    in_seconds: float,
    out_seconds: float,
    expected_duration: Optional[float] = None,
    tolerance: float = 0.75,
) -> Dict[str, Any]:
    """Build a Stage D timeline validation report with PASS / WARNING / FAIL status."""
    reasons: List[str] = []
    status = "PASS"

    if offline_media_count > 0 or missing_sources or unsupported_actions or video_clip_count <= 0 or duration <= 0:
        status = "FAIL"
        if offline_media_count > 0:
            reasons.append(f"{offline_media_count} offline media item(s) detected.")
        if missing_sources:
            reasons.append(f"Missing source files: {', '.join(missing_sources)}")
        if unsupported_actions:
            reasons.append(f"Unsupported actions: {', '.join(unsupported_actions)}")
        if video_clip_count <= 0:
            reasons.append("No video clips found on timeline.")
    elif expected_duration is not None and abs(duration - expected_duration) > tolerance:
        status = "WARNING"
        reasons.append(f"Timeline duration ({duration}s) differs from expected ({expected_duration}s).")

    return {
        "resolve_version": resolve_version,
        "project_name": project_name,
        "timeline_name": timeline_name,
        "timeline_resolution": resolution,
        "timeline_frame_rate": frame_rate,
        "timeline_duration": duration,
        "video_clip_count": video_clip_count,
        "audio_clip_count": audio_clip_count,
        "offline_media_count": offline_media_count,
        "missing_source_files": missing_sources,
        "unsupported_actions": unsupported_actions,
        "in_seconds": in_seconds,
        "out_seconds": out_seconds,
        "validation_status": status,
        "reasons": reasons,
        "human_visual_inspection_required": True,
    }
