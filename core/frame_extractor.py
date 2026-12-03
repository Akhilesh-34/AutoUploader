import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Tuple

from core.logger import get_logger

logger = get_logger("autouploader.frames")


class FrameExtractionError(Exception):
    """Raised when FFprobe/FFmpeg inspection or frame extraction fails."""


def check_ffmpeg_tools() -> Dict[str, bool]:
    """Check whether ffmpeg and ffprobe are available on PATH."""
    return {
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "ffprobe": shutil.which("ffprobe") is not None,
    }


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


def inspect_video(video_path: Path) -> Dict[str, Any]:
    """Inspect a video file using ffprobe and return metadata."""
    path = Path(video_path)
    if not path.is_file():
        raise FrameExtractionError(f"Video file not found: {path}")

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise FrameExtractionError(
            "ffprobe not found on PATH. Install FFmpeg (e.g. `winget install Gyan.FFmpeg`) and restart."
        )

    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    except subprocess.TimeoutExpired as exc:
        raise FrameExtractionError(f"ffprobe timed out inspecting {path.name}") from exc
    except OSError as exc:
        raise FrameExtractionError(f"Failed to run ffprobe: {exc}") from exc

    if proc.returncode != 0:
        raise FrameExtractionError(f"ffprobe failed on {path.name}: {proc.stderr.strip() or 'corrupted or unsupported file'}")

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise FrameExtractionError(f"Invalid ffprobe JSON output for {path.name}") from exc

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise FrameExtractionError(f"No video stream found in {path.name}")

    has_audio = any(s.get("codec_type") == "audio" for s in streams)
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
        "duration": duration,
        "width": width,
        "height": height,
        "resolution": f"{width}x{height}" if width and height else "unknown",
        "fps": fps,
        "video_codec": video_stream.get("codec_name"),
        "has_audio": has_audio,
        "file_size": file_size,
    }


def calculate_timestamps(
    duration: float, interval_seconds: float = 5.0, max_frames: int = 20
) -> List[float]:
    """Calculate unique chronological timestamps including start and end portions."""
    if duration <= 0 or max_frames <= 0:
        return [0.0] if max_frames > 0 else []

    interval = max(0.5, float(interval_seconds))
    if duration <= 1.0:
        return [0.0]

    end_ts = round(max(0.0, duration - 0.25), 2)
    points: List[float] = [0.0]
    t = interval
    while t < end_ts:
        points.append(round(t, 2))
        t += interval
    if end_ts - points[-1] >= 0.25:
        points.append(end_ts)

    # Deduplicate nearly identical timestamps (within 0.25s)
    deduped: List[float] = []
    for p in points:
        if not deduped or (p - deduped[-1]) >= 0.25:
            deduped.append(p)

    # Cap to max_frames while preserving first and last
    if len(deduped) > max_frames:
        if max_frames == 1:
            return [deduped[0]]
        step = (len(deduped) - 1) / (max_frames - 1)
        deduped = [deduped[round(i * step)] for i in range(max_frames)]

    return deduped


def extract_frames(
    video_path: Path,
    output_dir: Path,
    interval_seconds: float = 5.0,
    max_frames: int = 20,
    max_dimension: int = 1024,
) -> Tuple[Dict[str, Any], List[Path], List[float]]:
    """Inspect video and extract representative JPEG frames to output_dir."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise FrameExtractionError(
            "ffmpeg not found on PATH. Install FFmpeg (e.g. `winget install Gyan.FFmpeg`) and restart."
        )

    meta = inspect_video(video_path)
    timestamps = calculate_timestamps(meta["duration"], interval_seconds, max_frames)

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    max_dim = max(128, int(max_dimension))
    scale_filter = (
        f"scale=w='if(gt(iw,ih),min({max_dim},iw),-2)':"
        f"h='if(gt(iw,ih),-2,min({max_dim},ih))'"
    )

    frame_paths: List[Path] = []
    extracted_timestamps: List[float] = []

    for idx, ts in enumerate(timestamps, start=1):
        frame_file = out_dir / f"frame_{idx:03d}_{ts:.2f}s.jpg"
        cmd = [
            ffmpeg,
            "-y",
            "-ss", f"{ts:.2f}",
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", scale_filter,
            "-q:v", "3",
            str(frame_file),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        except subprocess.TimeoutExpired as exc:
            raise FrameExtractionError(f"ffmpeg timed out extracting frame at {ts:.2f}s") from exc
        except OSError as exc:
            raise FrameExtractionError(f"Failed to run ffmpeg: {exc}") from exc

        if proc.returncode == 0 and frame_file.is_file() and frame_file.stat().st_size > 0:
            frame_paths.append(frame_file)
            extracted_timestamps.append(ts)
        else:
            logger.warning("Skipped frame at %.2fs for %s", ts, Path(video_path).name)

    if not frame_paths:
        raise FrameExtractionError(f"No frames could be extracted from {Path(video_path).name}")

    logger.info("Extracted %d frame(s) from %s", len(frame_paths), Path(video_path).name)
    return meta, frame_paths, extracted_timestamps
