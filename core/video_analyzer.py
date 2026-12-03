import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.frame_extractor import FrameExtractionError, extract_frames
from core.logger import get_logger
from core.ollama_client import OllamaClient, OllamaError

logger = get_logger("autouploader.analyzer")

ANALYSIS_PROMPT = """You are a professional video content analyst.

You are analysing a sequence of frames extracted from a single video.

Study the frames in chronological order and identify the visual content, objects, transformations, actions, scenes, and important events.

Do not invent events that are not visible in the provided frames.

If something is uncertain, explicitly indicate that it is uncertain.

Analyse the video and return a structured report containing:

1. Main subject
2. Video category
3. Scene description
4. Visual transformation or action
5. Important objects
6. Background and environment
7. Dominant colours
8. Visual style
9. Beginning-to-ending progression
10. Most interesting visual moment
11. Suggested YouTube Shorts content angle
12. Potential content-quality issues
13. Confidence level

Return valid JSON only.

Do not include Markdown code fences or additional explanations."""

EXPECTED_KEYS = [
    "main_subject",
    "video_category",
    "scene_description",
    "visual_transformation_or_action",
    "important_objects",
    "background_and_environment",
    "dominant_colours",
    "visual_style",
    "beginning_to_ending_progression",
    "most_interesting_visual_moment",
    "suggested_youtube_shorts_content_angle",
    "potential_content_quality_issues",
    "confidence_level",
]


class VideoAnalysisError(Exception):
    """Raised when video analysis fails."""


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def parse_and_validate_json(raw_text: str) -> Dict[str, Any]:
    """Parse JSON from model output and verify all required analysis fields."""
    cleaned = _strip_code_fences(raw_text)
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("Model response is not a non-empty JSON object.")
    missing = [k for k in EXPECTED_KEYS if k not in parsed]
    if missing:
        raise ValueError(f"Missing required analysis fields: {', '.join(missing)}")
    return parsed


class VideoAnalyzer:
    """Coordinates frame extraction, Ollama vision analysis, and SQLite persistence."""

    def __init__(self, db, client: OllamaClient, cfg: Dict[str, Any], root_dir: Path):
        self.db = db
        self.client = client
        self.cfg = cfg
        self.root_dir = Path(root_dir)

    def _processing_dir(self, job_id: int) -> Path:
        base = self.cfg.get("folders", {}).get("processing", "storage/processing")
        p = Path(base).expanduser()
        if not p.is_absolute():
            p = (self.root_dir / p).resolve()
        return p / str(job_id) / "frames"

    def analyze_job(self, job_id: int, progress_cb=None) -> Dict[str, Any]:
        """Run full Phase 2 analysis for a single job ID."""
        job = self.db.get_job(job_id)
        if not job:
            raise VideoAnalysisError(f"Job {job_id} not found.")

        video_path = Path(job["source_path"])
        analysis_model = self.cfg.get("ollama", {}).get("analysis_model", "llava")
        num_ctx = int(self.cfg.get("ollama", {}).get("num_ctx", 8192))
        analysis_cfg = self.cfg.get("analysis", {})
        interval = float(analysis_cfg.get("frame_interval_seconds", 5))
        max_frames = int(analysis_cfg.get("max_frames", 20))
        max_dim = int(analysis_cfg.get("max_frame_dimension", 768))
        max_per_req = max(1, int(analysis_cfg.get("max_frames_per_request", analysis_cfg.get("batch_size", 3))))
        timeout = int(self.cfg.get("ollama", {}).get("request_timeout_seconds", 600))

        frames_dir = self._processing_dir(job_id)

        try:
            self.db.reset_analysis_for_retry(job_id, selected_ai_model=analysis_model)
            if progress_cb:
                progress_cb(job_id, "INSPECTING", f"Verifying vision model '{analysis_model}'...")
            vis = self.client.verify_vision_capability(analysis_model)
            if not vis.get("vision_supported"):
                raise VideoAnalysisError(
                    f"Model '{analysis_model}' does not support vision/image input ({vis.get('reason')}). "
                    "Select a vision-capable model (e.g. llava, llama3.2-vision, qwen2.5vl)."
                )

            if progress_cb:
                progress_cb(job_id, "INSPECTING", "Inspecting video metadata...")

            if progress_cb:
                progress_cb(job_id, "EXTRACTING_FRAMES", "Extracting representative frames...")
            self.db.update_analysis_state(job_id, "EXTRACTING_FRAMES")

            meta, frame_paths, timestamps = extract_frames(
                video_path,
                frames_dir,
                interval_seconds=interval,
                max_frames=max_frames,
                max_dimension=max_dim,
            )

            self.db.update_video_metadata(
                job_id,
                duration=meta["duration"],
                resolution=meta["resolution"],
                fps=meta["fps"],
                frame_count=len(frame_paths),
            )

            if progress_cb:
                progress_cb(job_id, "ANALYSING", f"Analysing {len(frame_paths)} frame(s) with {analysis_model}...")
            self.db.update_analysis_state(job_id, "ANALYSING")

            # Sample evenly across all extracted frames (beginning, middle, end)
            if len(frame_paths) > max_per_req:
                if max_per_req == 1:
                    indices = [0]
                else:
                    step = (len(frame_paths) - 1) / (max_per_req - 1)
                    indices = [round(i * step) for i in range(max_per_req)]
                selected_frames = [frame_paths[i] for i in indices]
                selected_ts = [timestamps[i] for i in indices]
            else:
                selected_frames = frame_paths
                selected_ts = timestamps

            logger.info(
                "Job %s: sending %d/%d frame(s) (max_dim=%d, num_ctx=%d) to '%s'",
                job_id,
                len(selected_frames),
                len(frame_paths),
                max_dim,
                num_ctx,
                analysis_model,
            )
            ts_note = ", ".join(f"{t:.2f}s" for t in selected_ts)
            prompt = (
                f"{ANALYSIS_PROMPT}\n\n"
                f"Video metadata: duration={meta['duration']}s, resolution={meta['resolution']}, "
                f"fps={meta['fps']}.\n"
                f"Extracted frame timestamps in chronological order: [{ts_note}].\n"
                f"Use snake_case keys: {', '.join(EXPECTED_KEYS)}."
            )

            raw_response = self.client.chat_with_images(
                model=analysis_model,
                prompt=prompt,
                image_paths=selected_frames,
                timeout=timeout,
                options={"num_ctx": num_ctx},
            )
            self.db.update_analysis_state(
                job_id,
                "ANALYSING",
                analysis_raw_response=raw_response,
            )

            try:
                report = parse_and_validate_json(raw_response)
            except (json.JSONDecodeError, ValueError) as first_err:
                logger.warning("Initial JSON validation failed for job %s: %s. Attempting repair.", job_id, first_err)
                repair_prompt = (
                    "The previous response was not valid JSON. "
                    "Convert it into valid JSON only, with no Markdown code fences or extra text. "
                    f"Previous output:\n{raw_response[:2000]}"
                )
                repaired = self.client.chat_with_images(
                    model=analysis_model,
                    prompt=repair_prompt,
                    image_paths=[],
                    timeout=timeout,
                )
                try:
                    report = parse_and_validate_json(repaired)
                except (json.JSONDecodeError, ValueError) as second_err:
                    self.db.update_analysis_state(
                        job_id,
                        "ANALYSIS_FAILED",
                        analysis_error=f"Invalid JSON after repair attempt: {second_err}",
                        analysis_raw_response=raw_response,
                    )
                    raise VideoAnalysisError(f"Invalid JSON from model after repair: {second_err}") from second_err

            self.db.save_analysis_result(
                job_id=job_id,
                analysis_json=json.dumps(report, indent=2),
                selected_ai_model=analysis_model,
            )

            # Clean up temporary frames only after successful save
            if frames_dir.exists():
                shutil.rmtree(frames_dir, ignore_errors=True)

            if progress_cb:
                progress_cb(job_id, "ANALYSIS_COMPLETED", "Analysis completed.")
            return report

        except (FrameExtractionError, OllamaError, VideoAnalysisError) as exc:
            logger.error("Analysis failed for job %s: %s", job_id, exc)
            self.db.update_analysis_state(job_id, "ANALYSIS_FAILED", analysis_error=str(exc))
            if progress_cb:
                progress_cb(job_id, "ANALYSIS_FAILED", str(exc))
            raise VideoAnalysisError(str(exc)) from exc
        except Exception as exc:
            logger.exception("Unexpected analysis error for job %s", job_id)
            self.db.update_analysis_state(job_id, "ANALYSIS_FAILED", analysis_error=str(exc))
            if progress_cb:
                progress_cb(job_id, "ANALYSIS_FAILED", str(exc))
            raise VideoAnalysisError(str(exc)) from exc
