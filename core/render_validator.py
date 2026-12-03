from typing import Any, Dict, List


class RenderValidationError(Exception):
    """Raised when rendered output fails technical validation."""


def validate_preserve_output(
    source_meta: Dict[str, Any],
    output_meta: Dict[str, Any],
    source_hash: str,
    output_hash: str,
) -> Dict[str, Any]:
    """Validate that a PRESERVE_ORIGINAL copy is byte-for-byte identical."""
    if source_hash != output_hash:
        raise RenderValidationError(
            f"SHA-256 mismatch on preserved copy: source={source_hash[:12]} != output={output_hash[:12]}"
        )
    if source_meta.get("resolution") != output_meta.get("resolution"):
        raise RenderValidationError(
            f"Resolution mismatch: {source_meta.get('resolution')} != {output_meta.get('resolution')}"
        )
    if abs(float(source_meta.get("duration", 0)) - float(output_meta.get("duration", 0))) > 0.1:
        raise RenderValidationError("Duration mismatch on preserved copy.")
    return {
        "passed": True,
        "mode": "PRESERVE_ORIGINAL",
        "reencoded": False,
        "hash_match": True,
    }


def validate_trim_output(
    source_meta: Dict[str, Any],
    output_meta: Dict[str, Any],
    expected_duration: float,
    tolerance: float = 0.75,
) -> Dict[str, Any]:
    """Validate that a trimmed output is playable, shorter, and preserves resolution/audio."""
    out_dur = float(output_meta.get("duration") or 0.0)
    src_dur = float(source_meta.get("duration") or 0.0)
    if out_dur <= 0:
        raise RenderValidationError("Rendered output has zero or invalid duration.")
    if out_dur >= src_dur:
        raise RenderValidationError(
            f"Trimmed output duration ({out_dur}s) is not shorter than source ({src_dur}s)."
        )
    if abs(out_dur - expected_duration) > tolerance:
        raise RenderValidationError(
            f"Trimmed output duration ({out_dur}s) differs from expected ({expected_duration:.2f}s) "
            f"by more than {tolerance}s."
        )
    if source_meta.get("resolution") != output_meta.get("resolution"):
        raise RenderValidationError(
            f"Resolution changed during trim: {source_meta.get('resolution')} -> {output_meta.get('resolution')}"
        )
    if source_meta.get("has_audio") and not output_meta.get("has_audio"):
        raise RenderValidationError("Audio stream was lost during trim.")
    return {
        "passed": True,
        "mode": "TRIM",
        "reencoded": True,
        "expected_duration": round(expected_duration, 3),
        "actual_duration": out_dur,
    }


def build_render_report(
    source_meta: Dict[str, Any],
    output_meta: Dict[str, Any],
    source_hash: str,
    output_hash: str,
    applied_actions: List[Dict[str, Any]],
    render_seconds: float,
    validation_result: Dict[str, Any],
) -> Dict[str, Any]:
    """Build a structured render report distinguishing technical validation from visual inspection."""
    return {
        "source_filename": source_meta.get("filename"),
        "source_duration": source_meta.get("duration"),
        "source_resolution": source_meta.get("resolution"),
        "source_frame_rate": source_meta.get("fps"),
        "source_video_codec": source_meta.get("video_codec"),
        "source_audio_codec": source_meta.get("audio_codec"),
        "output_filename": output_meta.get("filename"),
        "output_duration": output_meta.get("duration"),
        "output_resolution": output_meta.get("resolution"),
        "output_frame_rate": output_meta.get("fps"),
        "output_video_codec": output_meta.get("video_codec"),
        "output_audio_codec": output_meta.get("audio_codec"),
        "source_sha256": source_hash,
        "output_sha256": output_hash,
        "applied_actions": applied_actions,
        "rendering_time_seconds": round(render_seconds, 3),
        "technical_validation": validation_result,
        "human_visual_inspection_required": True,
    }
