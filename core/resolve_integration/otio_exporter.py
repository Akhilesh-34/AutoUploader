import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.media_probe import MediaProbeError, probe_media
from core.resolve_integration.manifest import build_manifest, write_readme

SUPPORTED_OTIO_ACTIONS = {"PRESERVE_ORIGINAL", "TRIM_START", "TRIM_END"}


class OTIOExportError(Exception):
    """Raised when OTIO timeline export fails validation or file creation."""


def _rational_time(seconds: float, rate: float) -> Dict[str, Any]:
    return {
        "OTIO_SCHEMA": "RationalTime.1",
        "value": round(seconds * rate, 4),
        "rate": rate,
    }


def _time_range(start_sec: float, duration_sec: float, rate: float) -> Dict[str, Any]:
    return {
        "OTIO_SCHEMA": "TimeRange.1",
        "start_time": _rational_time(start_sec, rate),
        "duration": _rational_time(duration_sec, rate),
    }


def export_otio_timeline(
    job: Any,
    base_export_dir: Path,
    ffprobe_path: Optional[str] = None,
    overwrite: bool = False,
) -> Dict[str, Any]:
    """Export an approved editing plan for `job` as an OTIO timeline package."""
    if not job:
        raise OTIOExportError("Job record is missing.")
    if not job["editing_plan_json"]:
        raise OTIOExportError(f"Job {job['id']} has no saved editing plan.")

    try:
        plan = json.loads(job["editing_plan_json"])
    except json.JSONDecodeError as exc:
        raise OTIOExportError(f"Invalid editing plan JSON: {exc}") from exc

    source_path = Path(job["source_path"])
    if not source_path.is_file():
        raise OTIOExportError(f"Source video file not found: {source_path}")

    actions: List[Dict[str, Any]] = plan.get("recommended_actions") or []
    action_types = [a.get("action_type") for a in actions]
    unsupported = [t for t in action_types if t not in SUPPORTED_OTIO_ACTIONS]
    if unsupported:
        raise OTIOExportError(
            f"Unsupported action(s) for OTIO export: {', '.join(str(u) for u in unsupported)}."
        )

    try:
        meta = probe_media(source_path, ffprobe_path=ffprobe_path)
        duration = float(meta["duration"])
        fps = float(meta["fps"]) or 30.0
        resolution = str(meta["resolution"])
    except MediaProbeError:
        duration = float(job["video_duration"] or 0.0)
        fps = float(job["frame_rate"] or 30.0)
        resolution = str(job["resolution"] or "1080x1920")

    if duration <= 0:
        raise OTIOExportError(f"Invalid source duration ({duration}s) for {source_path.name}.")

    in_sec = 0.0
    out_sec = duration
    is_preserve = (not plan.get("editing_required")) or ("PRESERVE_ORIGINAL" in action_types)
    if not is_preserve:
        for act in actions:
            if act.get("action_type") == "TRIM_START":
                val = act.get("end_time_seconds")
                if val is None:
                    val = act.get("start_time_seconds")
                if val is not None:
                    in_sec = float(val)
            elif act.get("action_type") == "TRIM_END":
                val = act.get("start_time_seconds")
                if val is None:
                    val = act.get("end_time_seconds")
                if val is not None:
                    out_sec = float(val)

    if in_sec < 0 or out_sec > duration or in_sec >= out_sec:
        raise OTIOExportError(
            f"Invalid timeline range [{in_sec}s -> {out_sec}s] for duration {duration}s."
        )

    package_dir = Path(base_export_dir) / f"{job['id']}_{source_path.stem}"
    timeline_name = f"AutoUploader_{job['id']}_{source_path.stem}"
    otio_path = package_dir / f"{timeline_name}.otio"
    manifest_path = package_dir / "manifest.json"
    readme_path = package_dir / "README.txt"

    if otio_path.exists() and not overwrite:
        raise OTIOExportError(f"Export already exists: {otio_path}")

    package_dir.mkdir(parents=True, exist_ok=True)
    clip_dur = out_sec - in_sec

    otio_doc = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": timeline_name,
        "metadata": {
            "autouploader": {
                "job_id": job["id"],
                "source_filename": source_path.name,
                "target_aspect_ratio": "9:16",
                "source_resolution": resolution,
                "frame_rate": fps,
            }
        },
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "name": "tracks",
            "children": [
                {
                    "OTIO_SCHEMA": "Track.1",
                    "name": "V1",
                    "kind": "Video",
                    "children": [
                        {
                            "OTIO_SCHEMA": "Clip.1",
                            "name": source_path.name,
                            "source_range": _time_range(in_sec, clip_dur, fps),
                            "media_reference": {
                                "OTIO_SCHEMA": "ExternalReference.1",
                                "target_url": source_path.resolve().as_uri(),
                                "available_range": _time_range(0.0, duration, fps),
                            },
                        }
                    ],
                }
            ],
        },
    }

    otio_path.write_text(json.dumps(otio_doc, indent=2), encoding="utf-8")
    manifest = build_manifest(
        job_id=job["id"],
        source_path=source_path,
        otio_path=otio_path,
        timeline_name=timeline_name,
        fps=fps,
        resolution=resolution,
        in_seconds=in_sec,
        out_seconds=out_sec,
        applied_actions=actions,
    )
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    write_readme(readme_path, otio_path.name, timeline_name)

    return {
        "package_dir": str(package_dir),
        "otio_path": str(otio_path),
        "manifest_path": str(manifest_path),
        "readme_path": str(readme_path),
        "manifest": manifest,
    }
