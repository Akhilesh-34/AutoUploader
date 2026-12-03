import shutil
import subprocess
from pathlib import Path
from typing import List, Optional

from core.logger import get_logger

logger = get_logger("autouploader.ffmpeg")


class FFmpegError(Exception):
    """Raised when FFmpeg is missing, times out, or returns a non-zero exit code."""


def resolve_ffmpeg(ffmpeg_path: Optional[str] = None) -> str:
    """Resolve the ffmpeg executable from config or PATH."""
    if ffmpeg_path and str(ffmpeg_path).strip():
        candidate = Path(str(ffmpeg_path).strip()).expanduser()
        if candidate.is_file():
            return str(candidate)
        raise FFmpegError(f"Configured ffmpeg executable not found: {candidate}")
    found = shutil.which("ffmpeg")
    if not found:
        raise FFmpegError(
            "ffmpeg not found on PATH. Install FFmpeg (e.g. `winget install Gyan.FFmpeg`) and restart."
        )
    return found


def run_trim(
    source_path: Path,
    output_path: Path,
    start_time: Optional[float] = None,
    end_time: Optional[float] = None,
    has_audio: bool = True,
    ffmpeg_path: Optional[str] = None,
    timeout: int = 300,
) -> None:
    """Execute an accurate FFmpeg trim using argument lists (shell=False)."""
    ffmpeg = resolve_ffmpeg(ffmpeg_path)
    cmd: List[str] = [ffmpeg, "-y"]

    if start_time is not None and start_time > 0:
        cmd.extend(["-ss", f"{start_time:.3f}"])
    cmd.extend(["-i", str(source_path)])

    if end_time is not None:
        if start_time is not None and start_time > 0:
            duration = max(0.0, end_time - start_time)
            cmd.extend(["-t", f"{duration:.3f}"])
        else:
            cmd.extend(["-to", f"{end_time:.3f}"])

    cmd.extend(["-c:v", "libx264", "-preset", "fast", "-crf", "18"])
    if has_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    else:
        cmd.append("-an")
    cmd.extend(["-movflags", "+faststart", str(output_path)])

    logger.info("Running FFmpeg trim: %s -> %s", source_path.name, output_path.name)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False, check=False)
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"FFmpeg timed out after {timeout}s trimming {source_path.name}") from exc
    except OSError as exc:
        raise FFmpegError(f"Failed to execute FFmpeg: {exc}") from exc

    if proc.returncode != 0:
        stderr_tail = (proc.stderr or "").strip()[-800:]
        raise FFmpegError(f"FFmpeg exited with code {proc.returncode}: {stderr_tail or 'unknown error'}")
