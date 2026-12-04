import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.ffmpeg_engine import FFmpegError, resolve_ffmpeg
from core.logger import get_logger
from core.media_probe import MediaProbeError, probe_media
from core.scanner import scan_videos, sha256_file

logger = get_logger("autouploader.video_scanner")


def generate_thumbnail(
    video_path: Path,
    thumb_path: Path,
    ffmpeg_path: Optional[str] = None,
) -> Optional[Path]:
    """Extract a single JPEG thumbnail for UI preview."""
    try:
        ffmpeg = resolve_ffmpeg(ffmpeg_path)
    except FFmpegError:
        return None

    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-y",
        "-ss", "0.5",
        "-i", str(video_path),
        "-frames:v", "1",
        "-vf", "scale=320:-2",
        "-q:v", "4",
        str(thumb_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, shell=False, check=False)
        if proc.returncode == 0 and thumb_path.is_file() and thumb_path.stat().st_size > 0:
            return thumb_path
    except Exception as exc:
        logger.warning("Thumbnail generation failed for %s: %s", video_path.name, exc)
    return None


def scan_raw_folder(
    db,
    raw_folder: str,
    thumbnails_dir: Path,
    recursive: bool = False,
    ffmpeg_path: Optional[str] = None,
    ffprobe_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Scan raw_folder, extract metadata & thumbnails, and add unique videos to SQLite."""
    videos = scan_videos(raw_folder, recursive=recursive)
    added = 0
    skipped = 0
    errors: List[str] = []

    for vid in videos:
        try:
            content_hash = sha256_file(vid)
            meta = {"duration": 0.0, "resolution": "unknown", "file_size": vid.stat().st_size}
            try:
                meta = probe_media(vid, ffprobe_path=ffprobe_path)
            except MediaProbeError as exc:
                logger.warning("FFprobe failed for %s: %s", vid.name, exc)

            thumb_file = Path(thumbnails_dir) / f"{content_hash[:16]}.jpg"
            if not thumb_file.is_file():
                generate_thumbnail(vid, thumb_file, ffmpeg_path=ffmpeg_path)

            thumb_str = str(thumb_file) if thumb_file.is_file() else None
            if db.add_scanned_video(
                vid,
                content_hash=content_hash,
                duration=float(meta.get("duration") or 0.0),
                resolution=str(meta.get("resolution") or "unknown"),
                file_size=int(meta.get("file_size") or vid.stat().st_size),
                thumbnail_path=thumb_str,
            ):
                added += 1
            else:
                skipped += 1
        except Exception as exc:
            errors.append(f"{vid.name}: {exc}")
            logger.error("Failed scanning %s: %s", vid.name, exc)

    return {
        "total_found": len(videos),
        "added": added,
        "skipped_duplicates": skipped,
        "errors": errors,
    }
