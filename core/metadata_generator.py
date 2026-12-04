import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.logger import get_logger
from core.ollama_client import OllamaClient, OllamaError

logger = get_logger("autouploader.metadata")

REQUIRED_METADATA_KEYS = [
    "title_options",
    "recommended_title",
    "description",
    "primary_keyword",
    "secondary_keywords",
    "related_search_phrases",
    "long_tail_terms",
    "hashtags",
    "tags",
    "suggested_category",
    "suggested_language",
    "pinned_comment",
    "content_summary",
    "topic_classification",
    "quality_assessment",
]


class MetadataGenerationError(Exception):
    """Raised when local Ollama metadata generation or validation fails."""


def _strip_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def validate_metadata_payload(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict) or not data:
        raise MetadataGenerationError("Metadata response must be a non-empty JSON object.")
    missing = [k for k in REQUIRED_METADATA_KEYS if k not in data]
    if missing:
        raise MetadataGenerationError(f"Metadata JSON missing required fields: {', '.join(missing)}")
    if not isinstance(data["title_options"], list) or len(data["title_options"]) < 1:
        raise MetadataGenerationError("'title_options' must be a non-empty list of titles.")
    if not str(data["recommended_title"]).strip():
        raise MetadataGenerationError("'recommended_title' cannot be empty.")
    for list_key in ("secondary_keywords", "related_search_phrases", "long_tail_terms", "hashtags", "tags"):
        if not isinstance(data[list_key], list):
            raise MetadataGenerationError(f"'{list_key}' must be a list.")
    qa = data.get("quality_assessment")
    if not isinstance(qa, dict) or "score" not in qa:
        raise MetadataGenerationError("'quality_assessment' must be an object with a 'score' field.")
    return data


class MetadataGenerator:
    """Generates professional YouTube Shorts SEO metadata locally using Ollama."""

    def __init__(self, client: OllamaClient, cfg: Dict[str, Any]):
        self.client = client
        self.cfg = cfg

    def generate_metadata(
        self,
        filename: str,
        duration: float,
        resolution: str,
        user_topic: str = "",
        frame_path: Optional[Path] = None,
        section: str = "full",
    ) -> Dict[str, Any]:
        ollama_cfg = self.cfg.get("ollama", {})
        text_model = ollama_cfg.get("metadata_model", "qwen3.5:4b")
        vision_model = ollama_cfg.get("analysis_model", "qwen2.5vl:7b")
        timeout = int(ollama_cfg.get("request_timeout_seconds", 600))
        num_ctx = int(ollama_cfg.get("num_ctx", 8192))

        prompt = (
            "You are a professional YouTube Shorts SEO strategist.\n"
            "Generate accurate, non-clickbait, human-readable YouTube metadata based ONLY on the provided facts.\n"
            "Never invent events, locations, people, or claims. Avoid keyword stuffing and ALL CAPS.\n"
            "Do not promise viral views or guaranteed rankings.\n\n"
            f"Focus section: {section}\n"
            f"Filename: {filename}\n"
            f"Duration: {duration}s\n"
            f"Resolution: {resolution}\n"
            f"User topic / description: {user_topic.strip() or 'Not provided'}\n\n"
            "Return valid JSON only with these exact keys:\n"
            f"{REQUIRED_METADATA_KEYS}\n\n"
            "Requirements:\n"
            "- title_options: 5 distinct titles (<100 chars each): "
            "[Search-focused, Curiosity-driven, Editorial, Descriptive, Best overall]\n"
            "- recommended_title: best overall title (<100 chars)\n"
            "- description: Opening (1-2 sentences) + Search relevance + Context + 3-5 Hashtags at the end\n"
            "- primary_keyword: 1 main search phrase\n"
            "- secondary_keywords: 5-10 relevant supporting keywords\n"
            "- related_search_phrases: array of related queries\n"
            "- long_tail_terms: array of specific long-tail search terms\n"
            "- hashtags: 3-5 relevant hashtags\n"
            "- tags: concise YouTube search tags\n"
            "- suggested_category: YouTube category ID string (e.g. '22')\n"
            "- suggested_language: ISO language code (e.g. 'en')\n"
            "- pinned_comment: optional engaging pinned comment\n"
            "- content_summary: 1-sentence summary\n"
            "- topic_classification: short topic label\n"
            "- quality_assessment: {score: 0-100, strengths: [], improvements: [], warnings: []}\n"
        )

        visual_used = False
        raw: Optional[str] = None
        if frame_path and Path(frame_path).is_file():
            try:
                raw = self.client.chat_with_images(
                    model=vision_model,
                    prompt=prompt,
                    image_paths=[Path(frame_path)],
                    timeout=timeout,
                    think=False,
                    options={"num_ctx": num_ctx},
                    response_format="json",
                )
                visual_used = True
            except OllamaError as exc:
                logger.warning("Vision model unavailable (%s); falling back to text model.", exc)

        if raw is None:
            try:
                raw = self.client.chat(
                    model=text_model,
                    prompt=prompt,
                    timeout=timeout,
                    think=False,
                    options={"num_ctx": num_ctx},
                    response_format="json",
                )
            except OllamaError as exc:
                raise MetadataGenerationError(f"Ollama metadata request failed: {exc}") from exc

        try:
            parsed = json.loads(_strip_fences(raw))
        except json.JSONDecodeError as exc:
            raise MetadataGenerationError(f"Invalid JSON from metadata model: {exc}") from exc

        validated = validate_metadata_payload(parsed)
        validated["visual_analysis_used"] = visual_used
        validated["keyword_source_note"] = "AI-generated keyword suggestions (not live YouTube search-volume data)"
        return validated
