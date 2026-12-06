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

    # Normalize titles (<= 100 chars, deduplicated)
    seen_titles = set()
    clean_titles: List[str] = []
    for t in data["title_options"]:
        s = str(t).strip()[:100]
        if s and s not in seen_titles:
            seen_titles.add(s)
            clean_titles.append(s)
    if not clean_titles:
        raise MetadataGenerationError("'title_options' must contain at least one non-empty title.")
    data["title_options"] = clean_titles
    data["recommended_title"] = str(data["recommended_title"]).strip()[:100]

    # Normalize hashtags (#prefix, deduplicated)
    seen_ht = set()
    clean_ht: List[str] = []
    for h in data["hashtags"]:
        s = str(h).strip().replace(" ", "")
        if not s:
            continue
        if not s.startswith("#"):
            s = f"#{s}"
        if s.lower() not in seen_ht:
            seen_ht.add(s.lower())
            clean_ht.append(s)
    data["hashtags"] = clean_ht

    # Normalize YouTube tags (distinct from hashtags, no '#' prefix, deduplicated)
    seen_tags = set()
    clean_tags: List[str] = []
    for tg in data["tags"]:
        s = str(tg).strip().lstrip("#")
        if s and s.lower() not in seen_tags:
            seen_tags.add(s.lower())
            clean_tags.append(s)
    data["tags"] = clean_tags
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
            "You are a professional YouTube Shorts creator and SEO strategist.\n"
            "First, carefully identify from the visual frame and provided context: main subject, main activity, "
            "important objects, category, visual details, whether a transformation/process is shown, final result, "
            "primary search keyword, and secondary search keywords.\n"
            "Generate engaging, natural, human-readable YouTube Shorts metadata based ONLY on what is actually shown.\n"
            "Never invent objects, events, or claims. Avoid ALL CAPS, generic filler ('Amazing Video', 'Watch This'), "
            "keyword stuffing, or fake trending claims.\n\n"
            f"Focus section: {section}\n"
            f"Filename: {filename}\n"
            f"Duration: {duration}s\n"
            f"Resolution: {resolution}\n"
            f"User topic / description: {user_topic.strip() or 'Not provided'}\n\n"
            "Return valid JSON only with these exact keys:\n"
            f"{REQUIRED_METADATA_KEYS}\n\n"
            "Requirements:\n"
            "- title_options: 5 genuinely different titles (45-75 chars preferred, max 100 chars each), "
            "each with 1-2 relevant emojis and optionally 1-3 natural hashtags, covering these styles as appropriate:\n"
            "  1) Curiosity-driven (e.g. 'You Won't Believe What's Inside This Shipping Container! 📦💀 #shorts')\n"
            "  2) Transformation (e.g. 'Watch this wood carving transformation! 🪵🐉 #satisfying #shorts')\n"
            "  3) Satisfying (e.g. 'Satisfying Tiger Wood Carving 🐅 #oddlysatisfying #woodcarving')\n"
            "  4) Question-based (e.g. 'Is this the perfect wood carving? 🤔 #woodworking #art #creative')\n"
            "  5) Descriptive & SEO-focused (e.g. 'Realistic Eagle Wood Carving Transformation 🦅 #woodcarving #art')\n"
            "- recommended_title: best overall title from title_options based on relevance, clarity, curiosity, and search intent (<100 chars)\n"
            "- description: 2-4 natural, concise sentences (Sentence 1: what is happening + primary keyword; "
            "Sentence 2: interesting detail/process/result; Sentence 3 optional: natural engagement question) + 3-5 niche hashtags at the end\n"
            "- primary_keyword: 1 main searchable keyword phrase\n"
            "- secondary_keywords: 5-10 relevant supporting keywords\n"
            "- related_search_phrases: array of related queries\n"
            "- long_tail_terms: array of specific long-tail search terms\n"
            "- hashtags: 3-5 content-specific hashtags (main subject, niche/activity, style, optional #shorts)\n"
            "- tags: 10-15 distinct YouTube search tags (without '#' prefix: subject, activity, niche, search variations, long-tail)\n"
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
