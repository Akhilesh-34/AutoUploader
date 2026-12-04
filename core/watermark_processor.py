import os
import subprocess
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from core.ffmpeg_engine import FFmpegError, resolve_ffmpeg
from core.logger import get_logger
from core.media_probe import MediaProbeError, probe_media

logger = get_logger("autouploader.watermark")

SUPPORTED_WATERMARK_EXTS = {".png", ".webp"}


class WatermarkError(Exception):
    """Raised when watermark configuration or FFmpeg compositing fails."""


def _overlay_coords(position: str, mx: int, my: int) -> str:
    pos = (position or "bottom-right").lower()
    if pos == "top-left":
        return f"{mx}:{my}"
    if pos == "top-right":
        return f"W-w-{mx}:{my}"
    if pos == "bottom-left":
        return f"{mx}:H-h-{my}"
    return f"W-w-{mx}:H-h-{my}"


def compute_watermark_geometry(
    video_w: int,
    video_h: int,
    wm_img_w: int,
    wm_img_h: int,
    x_percent: float = 96.0,
    y_percent: float = 95.0,
    size_percent: float = 18.0,
    opacity: float = 0.85,
) -> Dict[str, Any]:
    """Single shared watermark geometry calculation for both preview and FFmpeg render.

    Convention: x_percent (0..100) and y_percent (0..100) position the watermark's
    top-left corner within the valid non-clipping range [0, video_w - wm_w] and
    [0, video_h - wm_h].
    """
    vw = max(1, int(video_w))
    vh = max(1, int(video_h))
    iw = max(1, int(wm_img_w))
    ih = max(1, int(wm_img_h))
    size_pct = max(2.0, min(95.0, float(size_percent)))
    wm_w = max(2, round(vw * (size_pct / 100.0)))
    wm_h = max(2, round(wm_w * (ih / iw)))
    # Ensure wm_h does not exceed video height
    if wm_h > vh:
        wm_h = vh
        wm_w = max(2, round(wm_h * (iw / ih)))

    max_x = max(0, vw - wm_w)
    max_y = max(0, vh - wm_h)
    xp = max(0.0, min(100.0, float(x_percent)))
    yp = max(0.0, min(100.0, float(y_percent)))
    x = round(max_x * (xp / 100.0))
    y = round(max_y * (yp / 100.0))
    alpha = max(0.0, min(1.0, float(opacity)))

    return {
        "wm_w": wm_w,
        "wm_h": wm_h,
        "x": x,
        "y": y,
        "opacity": alpha,
    }


def select_watermark_profile(width: int, height: int, cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Select Landscape/Square or Portrait watermark profile based on video dimensions."""
    landscape = cfg.get("watermark", {})
    if height > width:
        portrait = cfg.get("watermark_portrait", {})
        return {
            "orientation": "portrait",
            "position": portrait.get("position", "bottom-right"),
            "x_percent": float(portrait.get("x_percent", 96.0)),
            "y_percent": float(portrait.get("y_percent", 95.0)),
            "scale_percent": float(portrait.get("scale_percent", 9.0)),
            "opacity": float(portrait.get("opacity", landscape.get("opacity", 0.85))),
            "margin_x_percent": float(portrait.get("margin_x_percent", 4.0)),
            "margin_y_percent": float(portrait.get("margin_y_percent", 5.0)),
        }
    return {
        "orientation": "landscape" if width > height else "square",
        "position": landscape.get("position", "bottom-right"),
        "x_percent": float(landscape.get("x_percent", 98.0)),
        "y_percent": float(landscape.get("y_percent", 98.0)),
        "scale_percent": float(landscape.get("scale_percent", 18.0)),
        "opacity": float(landscape.get("opacity", 0.85)),
        "margin_x_percent": float(landscape.get("margin_x_percent", 2.0)),
        "margin_y_percent": float(landscape.get("margin_y_percent", 2.0)),
        "margin_x": landscape.get("margin_x"),
        "margin_y": landscape.get("margin_y"),
    }


def apply_watermark(
    source_path: Path,
    watermark_path: Path,
    output_dir: Path,
    position: str = "bottom-right",
    scale_percent: float = 18.0,
    opacity: float = 0.85,
    margin_x: int = 24,
    margin_y: int = 24,
    margin_x_percent: Optional[float] = None,
    margin_y_percent: Optional[float] = None,
    x_percent: Optional[float] = None,
    y_percent: Optional[float] = None,
    ffmpeg_path: Optional[str] = None,
    ffprobe_path: Optional[str] = None,
    overwrite: bool = False,
    timeout: int = 600,
) -> Dict[str, Any]:
    """Composite a transparent PNG/WebP watermark onto source_path without modifying source."""
    src = Path(source_path)
    wm = Path(watermark_path)
    if not src.is_file():
        raise WatermarkError(f"Source video not found: {src}")
    if not wm.is_file():
        raise WatermarkError(f"Watermark image not found: {wm}")
    if wm.suffix.lower() not in SUPPORTED_WATERMARK_EXTS:
        raise WatermarkError(f"Unsupported watermark format '{wm.suffix}'. Use PNG or WebP.")

    ffmpeg = resolve_ffmpeg(ffmpeg_path)
    try:
        src_meta = probe_media(src, ffprobe_path=ffprobe_path)
    except MediaProbeError as exc:
        raise WatermarkError(f"Cannot inspect source video: {exc}") from exc

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    final_output = out_dir / f"{src.stem}_watermarked{src.suffix}"
    if final_output.exists() and not overwrite:
        raise WatermarkError(f"Output file already exists: {final_output}")

    temp_output = out_dir / f".tmp_wm_{uuid.uuid4().hex[:8]}{src.suffix}"
    src_w = int(src_meta.get("width") or 0)
    src_h = int(src_meta.get("height") or 0)

    if x_percent is not None and y_percent is not None and src_w > 0 and src_h > 0:
        try:
            wm_meta = probe_media(wm, ffprobe_path=ffprobe_path)
            wm_iw = int(wm_meta.get("width") or 100)
            wm_ih = int(wm_meta.get("height") or 100)
        except MediaProbeError:
            wm_iw, wm_ih = 100, 100
        geom = compute_watermark_geometry(
            src_w, src_h, wm_iw, wm_ih, x_percent, y_percent, scale_percent, opacity
        )
        filter_complex = (
            f"[1:v]scale={geom['wm_w']}:{geom['wm_h']},format=rgba,"
            f"colorchannelmixer=aa={geom['opacity']:.3f}[wm_a];"
            f"[0:v][wm_a]overlay={geom['x']}:{geom['y']}:format=auto[outv]"
        )
    else:
        scale_frac = max(0.02, min(0.95, float(scale_percent) / 100.0))
        alpha = max(0.05, min(1.0, float(opacity)))
        px_mx = round(src_w * float(margin_x_percent) / 100.0) if (margin_x_percent is not None and src_w > 0) else int(margin_x)
        px_my = round(src_h * float(margin_y_percent) / 100.0) if (margin_y_percent is not None and src_h > 0) else int(margin_y)
        coords = _overlay_coords(position, px_mx, px_my)
        filter_complex = (
            f"[1:v][0:v]scale2ref=w=main_w*{scale_frac:.4f}:h=-1[wm][base];"
            f"[wm]format=rgba,colorchannelmixer=aa={alpha:.3f}[wm_a];"
            f"[base][wm_a]overlay={coords}:format=auto[outv]"
        )

    cmd = [
        ffmpeg, "-y",
        "-i", str(src),
        "-i", str(wm),
        "-filter_complex", filter_complex,
        "-map", "[outv]",
        "-map", "0:a?",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(temp_output),
    ]

    logger.info("Applying watermark to %s -> %s", src.name, final_output.name)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False, check=False)
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip()[-600:]
            raise WatermarkError(f"FFmpeg watermark failed (code {proc.returncode}): {tail}")
        if not temp_output.is_file() or temp_output.stat().st_size == 0:
            raise WatermarkError("Watermarked output file is missing or empty.")

        out_meta = probe_media(temp_output, ffprobe_path=ffprobe_path)
        if out_meta.get("resolution") != src_meta.get("resolution"):
            raise WatermarkError(
                f"Resolution changed unexpectedly: {src_meta.get('resolution')} -> {out_meta.get('resolution')}"
            )
        os.replace(temp_output, final_output)
        return {
            "output_path": str(final_output),
            "source_meta": src_meta,
            "output_meta": out_meta,
        }
    except Exception:
        if temp_output.exists():
            temp_output.unlink(missing_ok=True)
        raise
