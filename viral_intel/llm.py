"""Pluggable pure-stdlib LLM client supporting OpenRouter (free or multimodal) and Azure OpenAI."""
from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_FREE_MODELS = [
    "baidu/ernie-5.5-flash-preview:free",
    "openrouter/free",
]
DEFAULT_VISION_MODEL = "google/gemini-2.5-flash"


def load_dotenv(path: Path = ENV_FILE) -> dict[str, str]:
    """Load key=value pairs from .env without overriding already-set process env vars."""
    loaded: dict[str, str] = {}
    if not path.exists():
        return loaded
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("\"'")
        if key:
            loaded[key] = value
            os.environ.setdefault(key, value)
    return loaded


def get_env(key: str, default: str = "") -> str:
    load_dotenv()
    return os.environ.get(key, default).strip()


def extract_json(text: str) -> Any:
    """Parse the largest valid JSON object/array from raw or markdown-fenced LLM output."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    best_obj: Any = None
    best_span = -1
    for i, ch in enumerate(cleaned):
        if ch not in "{[":
            continue
        try:
            obj, end = decoder.raw_decode(cleaned, i)
            if (end - i) > best_span:
                best_obj = obj
                best_span = end - i
        except json.JSONDecodeError:
            continue
    if best_obj is not None:
        return best_obj

    # Fallback: strip trailing commas before } or ] and retry once.
    repaired = re.sub(r",\s*([}\]])", r"\1", cleaned)
    for i, ch in enumerate(repaired):
        if ch not in "{[":
            continue
        try:
            obj, _ = decoder.raw_decode(repaired, i)
            return obj
        except json.JSONDecodeError:
            continue
    raise json.JSONDecodeError("No valid JSON object found in LLM output", cleaned[:200], 0)


def _encode_file_base64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _retry_delay(exc: urllib.error.HTTPError, attempt: int) -> float:
    retry_after = exc.headers.get("Retry-After") if exc.headers else None
    if retry_after:
        try:
            return max(1.0, min(60.0, float(retry_after)))
        except ValueError:
            pass
    return min(30.0, 4.0 * (attempt + 1))


class LLMClient:
    """Unified chat-completions client for OpenRouter and Azure OpenAI (pure stdlib)."""

    def __init__(
        self,
        provider: str = "auto",
        model: str | None = None,
        api_key: str | None = None,
        timeout: int = 90,
        max_retries: int = 3,
        opener=None,
        sleep=time.sleep,
    ) -> None:
        load_dotenv()
        self.timeout = timeout
        self.max_retries = max_retries
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep

        if provider == "auto":
            if os.environ.get("AZURE_OPENAI_ENDPOINT") and os.environ.get("AZURE_OPENAI_API_KEY"):
                provider = "azure"
            else:
                provider = "openrouter"
        self.provider = provider

        if self.provider == "azure":
            self.endpoint = get_env("AZURE_OPENAI_ENDPOINT").rstrip("/")
            self.api_key = api_key or get_env("AZURE_OPENAI_API_KEY")
            self.deployment = model or get_env("AZURE_OPENAI_DEPLOYMENT", "gpt-5.4-mini")
            self.api_version = get_env("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
            self.models = [self.deployment]
        elif self.provider == "openrouter":
            self.api_key = api_key or get_env("OPENROUTER_API_KEY")
            env_models = [m.strip() for m in get_env("VIRAL_INTEL_MODELS").split(",") if m.strip()]
            free_env = [m.strip() for m in get_env("OPENROUTER_FREE_MODELS").split(",") if m.strip()]
            if model:
                self.models = [model]
            elif env_models:
                self.models = env_models
            elif free_env:
                self.models = free_env
            else:
                self.models = list(DEFAULT_FREE_MODELS)
        else:
            raise ValueError(f"Unsupported provider: {self.provider!r}")

    def _request_spec(self, model_name: str) -> tuple[str, dict[str, str]]:
        if self.provider == "azure":
            url = (
                f"{self.endpoint}/openai/deployments/{model_name}/chat/completions"
                f"?api-version={self.api_version}"
            )
            headers = {
                "api-key": self.api_key,
                "Content-Type": "application/json",
            }
            return url, headers

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/manue/youtube-bot",
            "X-Title": "YouTubeBot ViralIntel",
        }
        return OPENROUTER_URL, headers

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        image_paths: list[str | Path] | None = None,
        audio_path: str | Path | None = None,
        expect_json: bool = False,
        required_keys: tuple[str, ...] = (),
        temperature: float = 0.3,
        max_tokens: int = 4096,
    ) -> dict[str, Any]:
        """Send a text or multimodal prompt and return {'text', 'json', 'model', 'provider'}."""
        if not self.api_key:
            raise RuntimeError(
                f"Missing API key for provider '{self.provider}'. "
                "Set OPENROUTER_API_KEY or AZURE_OPENAI_API_KEY in .env."
            )

        user_content: Any
        if image_paths or audio_path:
            parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            for img in image_paths or []:
                img_path = Path(img)
                if img_path.exists():
                    b64 = _encode_file_base64(img_path)
                    parts.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    })
            if audio_path:
                a_path = Path(audio_path)
                if a_path.exists():
                    fmt = a_path.suffix.lstrip(".").lower() or "mp3"
                    parts.append({
                        "type": "input_audio",
                        "input_audio": {
                            "data": _encode_file_base64(a_path),
                            "format": fmt,
                        },
                    })
            user_content = parts
        else:
            user_content = prompt

        messages: list[dict[str, Any]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user_content})

        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            model_name = self.models[attempt % len(self.models)]
            url, headers = self._request_spec(model_name)
            payload: dict[str, Any] = {
                "messages": messages,
            }
            is_gpt5_or_o = bool(re.match(r"^(gpt-5|gpt-6|o[134])", model_name.lower()))
            if self.provider == "azure" and is_gpt5_or_o:
                payload["max_completion_tokens"] = max_tokens
                if "chat" in model_name.lower():
                    payload["temperature"] = temperature
            else:
                payload["temperature"] = temperature
                payload["max_tokens"] = max_tokens
            if self.provider == "openrouter":
                payload["model"] = model_name
                if model_name.endswith(":free") or model_name == "openrouter/free":
                    payload["reasoning"] = {"effort": "low"}
            if expect_json:
                payload["response_format"] = {"type": "json_object"}

            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            try:
                with self.opener(req, timeout=self.timeout) as resp:
                    raw = json.loads(resp.read().decode("utf-8", errors="replace"))
                if "error" in raw:
                    raise RuntimeError(f"API error: {raw['error']}")
                choices = raw.get("choices") or []
                if not choices:
                    raise RuntimeError("Empty choices in LLM response")
                text = (choices[0].get("message") or {}).get("content") or ""
                if not isinstance(text, str) or not text.strip():
                    raise RuntimeError("Empty content in LLM response")
                parsed = extract_json(text) if expect_json else None
                if required_keys:
                    if not isinstance(parsed, dict) or not all(k in parsed for k in required_keys):
                        raise RuntimeError(
                            f"JSON missing required keys {required_keys}; got keys={list(parsed.keys()) if isinstance(parsed, dict) else type(parsed).__name__}"
                        )
                return {
                    "text": text.strip(),
                    "json": parsed,
                    "model": model_name,
                    "provider": self.provider,
                }
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", errors="replace")[:400]
                except Exception:
                    pass
                last_error = RuntimeError(f"HTTP {exc.code} ({model_name}): {body}")
                if exc.code in (401, 402, 403):
                    raise last_error from None
                # Some free models reject response_format=json_object -> retry without it on 400
                if exc.code == 400 and expect_json and attempt < self.max_retries - 1:
                    expect_json = False
                    continue
                if attempt < self.max_retries - 1:
                    self.sleep(_retry_delay(exc, attempt))
                    continue
            except Exception as exc:
                last_error = exc
                if attempt < self.max_retries - 1:
                    self.sleep(min(15.0, 3.0 * (attempt + 1)))
                    continue

        raise RuntimeError(f"LLM request failed after {self.max_retries} attempts: {last_error}")
