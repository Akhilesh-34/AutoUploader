import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


def build_manifest(
    job_id: int,
    source_path: Path,
    otio_path: Path,
    timeline_name: str,
    fps: float,
    resolution: str,
    in_seconds: float,
    out_seconds: float,
    applied_actions: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Build a manifest dictionary for an exported Resolve OTIO handoff package."""
    return {
        "job_id": job_id,
        "source_filename": source_path.name,
        "source_path": str(source_path.resolve()),
        "otio_file": otio_path.name,
        "timeline_name": timeline_name,
        "target_aspect_ratio": "9:16",
        "frame_rate": fps,
        "source_resolution": resolution,
        "in_seconds": round(in_seconds, 3),
        "out_seconds": round(out_seconds, 3),
        "duration_seconds": round(max(0.0, out_seconds - in_seconds), 3),
        "applied_actions": applied_actions,
        "exported_at": datetime.now(timezone.utc).isoformat(),
    }


def write_readme(readme_path: Path, otio_filename: str, timeline_name: str) -> None:
    """Write manual DaVinci Resolve 21.0 Free import instructions."""
    content = (
        f"AutoUploader — DaVinci Resolve 21.0 Free Import Instructions\n"
        f"=============================================================\n\n"
        f"Timeline: {timeline_name}\n"
        f"OTIO file: {otio_filename}\n\n"
        f"1. Open DaVinci Resolve 21.0 Free.\n"
        f"2. Create or open a project with a 9:16 vertical timeline (e.g. 1080x1920).\n"
        f"3. Go to File > Import > Timeline... and select '{otio_filename}'.\n"
        f"4. Verify that the source clip is online, trim points match, and playback works.\n"
        f"5. Render manually from the Deliver page.\n"
    )
    readme_path.write_text(content, encoding="utf-8")
