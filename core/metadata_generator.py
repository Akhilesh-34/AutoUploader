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
    "hashtags",
    "tags",
    "suggested_category",
    "pinned_comment",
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
    if not isinstance(data["tags"], list):
        raise MetadataGenerationError("'tags' must be a list.")
    if not isinstance(data["hashtags"], list):
        raise MetadataGenerationError("'hashtags' must be a list.")
    return data


class MetadataGenerator:
    """Generates YouTube metadata locally using Ollama."""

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
    ) -> Dict[str, Any]:
        ollama_cfg = self.cfg.get("ollama", {})
        model = ollama_cfg.get("metadata_model", "qwen3.5:4b")
        timeout = int(ollama_cfg.get("request_timeout_seconds", 600))
        num_ctx = int(ollama_cfg.get("num_ctx", 8192))

        prompt = (
            "You are a YouTube Shorts metadata assistant.\n"
            "Generate accurate, non-clickbait YouTube metadata based ONLY on the provided facts.\n"
            "Do not invent events, locations, or people.\n"
            "Distinguish hashtags (for description) from YouTube search tags.\n\n"
            f"Filename: {filename}\n"
            f"Duration: {duration}s\n"
            f"Resolution: {resolution}\n"
            f"User topic / description: {user_topic.strip() or 'Not provided'}\n\n"
            f"Return valid JSON only with keys: {REQUIRED_METADATA_KEYS}\n"
            "- title_options: array of 3 concise title strings\n"
            "- recommended_title: string\n"
            "- description: natural SEO-friendly description string\n"
            "- hashtags: array of relevant hashtags (e.g. [\"#shorts\", \"#woodworking\"])\n"
            "- tags: array of YouTube search keywords\n"
            "- suggested_category: YouTube category ID string (e.g. \"22\")\n"
            "- pinned_comment: optional pinned comment string\n"
        )

        try:
            if frame_path and Path(frame_path).is_file():
                raw = self.client.chat_with_images(
                    model=model,
                    prompt=prompt,
                    image_paths=[Path(frame_path)],
                    timeout=timeout,
                    think=False,
                    options={"num_ctx": num_ctx},
                    response_format="json",
                )
            else:
                raw = self.client.chat(
                    model=model,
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

        return validate_metadata_payload(parsed)
