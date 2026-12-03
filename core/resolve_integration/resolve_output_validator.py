from pathlib import Path
from typing import Any, Dict

from core.media_probe import MediaProbeError, probe_media


class ResolveOutputValidationError(Exception):
    """Raised when a Resolve-rendered MP4 fails independent FFprobe validation."""


def validate_resolve_output(
    output_path: Path,
    expected_duration: float,
    expected_width: int = 1080,
    expected_height: int = 1920,
    expect_audio: bool = True,
    tolerance: float = 0.75,
    ffprobe_path: str = None,
) -> Dict[str, Any]:
    """Independently validate a Resolve-rendered MP4 using FFprobe."""
    path = Path(output_path)
    if not path.is_file() or path.stat().st_size == 0:
        raise ResolveOutputValidationError(f"Rendered output missing or empty: {path}")

    try:
        meta = probe_media(path, ffprobe_path=ffprobe_path)
    except MediaProbeError as exc:
        raise ResolveOutputValidationError(f"FFprobe failed on {path.name}: {exc}") from exc

    expected_res = f"{expected_width}x{expected_height}"
    if meta.get("resolution") != expected_res:
        raise ResolveOutputValidationError(
            f"Resolution mismatch: expected {expected_res}, got {meta.get('resolution')}"
        )

    out_dur = float(meta.get("duration") or 0.0)
    if out_dur <= 0 or abs(out_dur - expected_duration) > tolerance:
        raise ResolveOutputValidationError(
            f"Duration mismatch: expected ~{expected_duration}s, got {out_dur}s"
        )

    if expect_audio and not meta.get("has_audio"):
        raise ResolveOutputValidationError("Expected audio stream is missing in rendered output.")

    return {
        "validation_status": "PASS",
        "output_path": str(path.resolve()),
        "file_size": path.stat().st_size,
        "metadata": meta,
        "human_visual_inspection_required": True,
    }
