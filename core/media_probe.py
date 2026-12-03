import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from core.logger import get_logger

logger = get_logger("autouploader.media_probe")


class MediaProbeError(Exception):
    """Raised when FFprobe is missing or fails to inspect a media file."""


def resolve_ffprobe(ffprobe_path: Optional[str] = None) -> str:
    """Resolve the ffprobe executable from config or PATH."""
    if ffprobe_path and str(ffprobe_path).strip():
        candidate = Path(str(ffprobe_path).strip()).expanduser()
        if candidate.is_file():
            return str(candidate)
        raise MediaProbeError(f"Configured ffprobe executable not found: {candidate}")
    found = shutil.which("ffprobe")
    if not found:
        raise MediaProbeError(
            "ffprobe not found on PATH. Install FFmpeg (e.g. `winget install Gyan.FFmpeg`) and restart."
        )
    return found


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            return round(float(num) / d, 3) if d != 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return 0.0


def probe_media(media_path: Path, ffprobe_path: Optional[str] = None, timeout: int = 30) -> Dict[str, Any]:
    """Inspect a media file using ffprobe and return structured technical metadata."""
    path = Path(media_path)
    if not path.is_file():
        raise MediaProbeError(f"Media file not found: {path}")

    ffprobe = resolve_ffprobe(ffprobe_path)
    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False, check=False)
    except subprocess.TimeoutExpired as exc:
        raise MediaProbeError(f"ffprobe timed out inspecting {path.name}") from exc
    except OSError as exc:
        raise MediaProbeError(f"Failed to run ffprobe: {exc}") from exc

    if proc.returncode != 0:
        raise MediaProbeError(
            f"ffprobe failed on {path.name}: {proc.stderr.strip() or 'corrupted or unsupported file'}"
        )

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise MediaProbeError(f"Invalid ffprobe JSON output for {path.name}") from exc

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise MediaProbeError(f"No video stream found in {path.name}")

    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    duration_raw = fmt.get("duration") or video_stream.get("duration") or 0
    try:
        duration = round(float(duration_raw), 3)
    except (TypeError, ValueError):
        duration = 0.0

    fps = _parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "0/0")
    file_size = int(fmt.get("size") or path.stat().st_size)

    return {
        "filename": path.name,
        "duration": duration,
        "width": width,
        "height": height,
        "resolution": f"{width}x{height}" if width and height else "unknown",
        "fps": fps,
        "video_codec": video_stream.get("codec_name"),
        "audio_codec": audio_stream.get("codec_name") if audio_stream else None,
        "has_audio": audio_stream is not None,
        "file_size": file_size,
    }
