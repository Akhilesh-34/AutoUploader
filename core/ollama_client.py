import base64
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.logger import get_logger

logger = get_logger("autouploader.ollama")

# 1x1 transparent PNG for lightweight vision capability probing
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class OllamaError(Exception):
    """Raised when an Ollama API request fails or returns an invalid response."""


class OllamaClient:
    """Reusable client for a local Ollama server."""

    def __init__(self, base_url: str = "http://localhost:11434", timeout: int = 60):
        self.base_url = (base_url or "http://localhost:11434").rstrip("/")
        self.timeout = max(1, int(timeout))

    def _request(
        self,
        method: str,
        endpoint: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout: Optional[int] = None,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}{endpoint}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        req_timeout = max(1, int(timeout if timeout is not None else self.timeout))

        try:
            with urllib.request.urlopen(req, timeout=req_timeout) as resp:
                raw = resp.read().decode("utf-8")
                if not raw.strip():
                    return {}
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise OllamaError(f"Unexpected non-object response from {endpoint}")
                return parsed
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            msg = f"Ollama HTTP {exc.code} on {endpoint}: {body or exc.reason}"
            if "context" in msg.lower() and ("exceed" in msg.lower() or "size" in msg.lower()):
                msg += " (Hint: reduce analysis.max_frames_per_request / max_frame_dimension or increase ollama.num_ctx.)"
            raise OllamaError(msg) from exc
        except urllib.error.URLError as exc:
            raise OllamaError(f"Cannot connect to Ollama at {self.base_url}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise OllamaError(f"Ollama request timed out after {req_timeout}s on {endpoint}") from exc
        except json.JSONDecodeError as exc:
            raise OllamaError(f"Invalid JSON response from Ollama on {endpoint}: {exc}") from exc

    def check_connection(self) -> Dict[str, Any]:
        """Check whether the Ollama server is reachable."""
        logger.info("Checking Ollama connection at %s", self.base_url)
        try:
            data = self._request("GET", "/api/version", timeout=min(self.timeout, 10))
            return {
                "connected": True,
                "url": self.base_url,
                "version": data.get("version"),
                "error": None,
            }
        except OllamaError as exc:
            logger.warning("Ollama connection failed: %s", exc)
            return {
                "connected": False,
                "url": self.base_url,
                "version": None,
                "error": str(exc),
            }

    def list_models(self) -> List[Dict[str, Any]]:
        """Retrieve installed models from Ollama (/api/tags)."""
        logger.info("Fetching installed Ollama models from %s", self.base_url)
        data = self._request("GET", "/api/tags", timeout=min(self.timeout, 15))
        models = data.get("models")
        if models is None:
            return []
        if not isinstance(models, list):
            raise OllamaError("Invalid 'models' list in /api/tags response.")

        result: List[Dict[str, Any]] = []
        for item in models:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("model") or ""
            size_bytes = item.get("size")
            size_mb = round(size_bytes / (1024 * 1024), 1) if isinstance(size_bytes, (int, float)) else None
            result.append({
                "name": name,
                "identifier": item.get("digest", "")[:12],
                "size": size_bytes,
                "size_mb": size_mb,
                "modified_at": item.get("modified_at", ""),
                "available": True,
            })
        return result

    @staticmethod
    def _match_model(configured: str, installed_names: List[str]) -> Optional[str]:
        target = (configured or "").strip()
        if not target:
            return None
        if target in installed_names:
            return target
        if ":" not in target and f"{target}:latest" in installed_names:
            return f"{target}:latest"
        return None

    def verify_vision_capability(self, model_name: str) -> Dict[str, Any]:
        """Verify whether an installed model supports image/vision input."""
        try:
            info = self._request("POST", "/api/show", {"name": model_name}, timeout=min(self.timeout, 15))
            capabilities = info.get("capabilities") or []
            if isinstance(capabilities, list) and "vision" in capabilities:
                return {"vision_supported": True, "reason": "Reported by /api/show capabilities."}
            details = info.get("details") or {}
            families = details.get("families") or []
            if isinstance(families, list) and any(f in {"clip", "mllama", "vision"} for f in families):
                return {"vision_supported": True, "reason": f"Vision family detected ({families})."}
        except OllamaError as exc:
            logger.warning("Failed /api/show for %s: %s", model_name, exc)

        # Fallback: lightweight 1x1 PNG chat probe
        try:
            self._request(
                "POST",
                "/api/chat",
                {
                    "model": model_name,
                    "messages": [{"role": "user", "content": "Reply with OK.", "images": [_TINY_PNG_B64]}],
                    "stream": False,
                },
                timeout=min(self.timeout, 30),
            )
            return {"vision_supported": True, "reason": "Verified via vision chat probe."}
        except OllamaError as exc:
            return {"vision_supported": False, "reason": str(exc)}

    def verify_configured_models(
        self, analysis_model: str, metadata_model: str, decision_model: str
    ) -> Dict[str, Dict[str, Any]]:
        """Verify configured models against installed Ollama models."""
        installed = self.list_models()
        installed_names = [m["name"] for m in installed]
        results: Dict[str, Dict[str, Any]] = {}

        for role, configured in (
            ("analysis_model", analysis_model),
            ("metadata_model", metadata_model),
            ("decision_model", decision_model),
        ):
            matched = self._match_model(configured, installed_names)
            if not matched:
                results[role] = {
                    "configured": configured,
                    "available": False,
                    "vision_supported": None,
                    "message": f"Model '{configured}' is not installed in Ollama.",
                }
                continue

            entry: Dict[str, Any] = {
                "configured": configured,
                "matched": matched,
                "available": True,
                "vision_supported": None,
                "message": f"Model '{matched}' is installed.",
            }
            if role == "analysis_model":
                vis = self.verify_vision_capability(matched)
                entry["vision_supported"] = vis["vision_supported"]
                if vis["vision_supported"]:
                    entry["message"] = f"Vision model '{matched}' is ready ({vis['reason']})."
                else:
                    entry["message"] = (
                        f"Model '{matched}' is installed but does not support vision: {vis['reason']}"
                    )
            results[role] = entry

        return results

    def chat_with_images(
        self,
        model: str,
        prompt: str,
        image_paths: List[Path],
        timeout: Optional[int] = None,
        think: Optional[bool] = None,
        options: Optional[Dict[str, Any]] = None,
        response_format: Optional[Any] = None,
    ) -> str:
        """Send a prompt and image files to Ollama's /api/chat endpoint."""
        encoded_images: List[str] = []
        for img_path in image_paths:
            raw_bytes = Path(img_path).read_bytes()
            encoded_images.append(base64.b64encode(raw_bytes).decode("ascii"))

        logger.info(
            "Sending %d image(s) to Ollama model '%s' (prompt %d chars, think=%s, format=%s, options=%s)",
            len(encoded_images),
            model,
            len(prompt),
            think,
            response_format,
            options,
        )
        payload: Dict[str, Any] = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": encoded_images,
                }
            ],
            "stream": False,
        }
        if think is not None:
            payload["think"] = think
        if options:
            payload["options"] = options
        if response_format is not None:
            payload["format"] = response_format

        data = self._request("POST", "/api/chat", payload=payload, timeout=timeout)
        if data.get("error"):
            raise OllamaError(f"Ollama API error: {data['error']}")
        message = data.get("message")
        if not isinstance(message, dict) or "content" not in message:
            raise OllamaError("Invalid /api/chat response: missing 'message.content'.")

        thinking_len = len(str(message.get("thinking") or ""))
        done_reason = data.get("done_reason")
        prompt_tokens = data.get("prompt_eval_count")
        eval_tokens = data.get("eval_count")
        logger.info(
            "Ollama response: done_reason=%s, thinking_len=%d, prompt_tokens=%s, eval_tokens=%s",
            done_reason,
            thinking_len,
            prompt_tokens,
            eval_tokens,
        )

        content = str(message["content"])
        if not content.strip():
            raise OllamaError(
                f"Ollama returned an empty response (done_reason={done_reason}, "
                f"thinking_len={thinking_len}, eval_tokens={eval_tokens})."
            )
        return content

    def chat(
        self,
        model: str,
        prompt: str,
        timeout: Optional[int] = None,
        think: Optional[bool] = None,
        options: Optional[Dict[str, Any]] = None,
        response_format: Optional[Any] = None,
    ) -> str:
        """Send a text-only prompt to Ollama's /api/chat endpoint."""
        return self.chat_with_images(
            model=model,
            prompt=prompt,
            image_paths=[],
            timeout=timeout,
            think=think,
            options=options,
            response_format=response_format,
        )
