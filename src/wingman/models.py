"""Swappable model backends. Each takes (system prompt, user text, optional JPEG) and returns the reply text.

- ollama:    Ollama's native /api/chat (lets us raise num_ctx; the OpenAI-compatible endpoint keeps
             Ollama's small default context and silently truncates screenshots + element lists).
- openai:    any OpenAI-compatible /chat/completions server: LM Studio, llama.cpp, MLX, vLLM, OpenAI.
- anthropic: the Anthropic Messages API.
"""

from __future__ import annotations

import base64
from typing import Protocol

import httpx

from wingman.config import ModelProfile


class ModelError(RuntimeError):
    pass


class ModelClient(Protocol):
    profile: ModelProfile

    def complete(self, system: str, text: str, image_jpeg: bytes | None = None) -> str: ...


class _HttpClient:
    def __init__(self, profile: ModelProfile, transport: httpx.BaseTransport | None = None):
        self.profile = profile
        self._http = httpx.Client(timeout=profile.timeout, transport=transport)

    def _post(self, url: str, payload: dict, headers: dict | None = None) -> dict:
        try:
            r = self._http.post(url, json=payload, headers=headers or {})
        except httpx.HTTPError as e:
            raise ModelError(f"{self.profile.name}: cannot reach {url}: {e}") from e
        if r.status_code >= 400:
            raise ModelError(f"{self.profile.name}: HTTP {r.status_code} from {url}: {r.text[:500]}")
        return r.json()

    @staticmethod
    def _b64(image: bytes) -> str:
        return base64.b64encode(image).decode("ascii")


class OllamaClient(_HttpClient):
    def complete(self, system: str, text: str, image_jpeg: bytes | None = None) -> str:
        p = self.profile
        user: dict = {"role": "user", "content": text}
        if image_jpeg is not None and p.vision:
            user["images"] = [self._b64(image_jpeg)]
        payload: dict = {
            "model": p.model,
            "messages": [{"role": "system", "content": system}, user],
            "stream": False,
            "keep_alive": "30m",
            "options": {"temperature": p.temperature, "num_ctx": p.num_ctx, "num_predict": p.max_tokens},
        }
        if p.json_mode:
            payload["format"] = "json"
        if p.think is not None:
            payload["think"] = p.think
        data = self._post(f"{p.base_url.rstrip('/')}/api/chat", payload)
        return data.get("message", {}).get("content", "")


class OpenAICompatClient(_HttpClient):
    def complete(self, system: str, text: str, image_jpeg: bytes | None = None) -> str:
        p = self.profile
        content: list[dict] = [{"type": "text", "text": text}]
        if image_jpeg is not None and p.vision:
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{self._b64(image_jpeg)}"}})
        payload: dict = {
            "model": p.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "temperature": p.temperature,
            "max_tokens": p.max_tokens,
        }
        if p.json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {}
        key = p.api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        url = f"{p.base_url.rstrip('/')}/chat/completions"
        try:
            data = self._post(url, payload, headers)
        except ModelError as e:
            # Some local servers reject response_format; retry once without it.
            if not p.json_mode or "HTTP 4" not in str(e):
                raise
            payload.pop("response_format")
            data = self._post(url, payload, headers)
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError) as e:
            raise ModelError(f"{p.name}: unexpected response shape: {str(data)[:300]}") from e


class AnthropicClient(_HttpClient):
    def complete(self, system: str, text: str, image_jpeg: bytes | None = None) -> str:
        p = self.profile
        content: list[dict] = []
        if image_jpeg is not None and p.vision:
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": self._b64(image_jpeg)}})
        content.append({"type": "text", "text": text})
        payload = {
            "model": p.model,
            "max_tokens": p.max_tokens,
            "temperature": p.temperature,
            "system": system,
            "messages": [{"role": "user", "content": content}],
        }
        headers = {"x-api-key": p.api_key() or "", "anthropic-version": "2023-06-01"}
        data = self._post(f"{p.base_url.rstrip('/')}/v1/messages", payload, headers)
        return "".join(block.get("text", "") for block in data.get("content", []) if block.get("type") == "text")


def make_client(profile: ModelProfile, transport: httpx.BaseTransport | None = None) -> ModelClient:
    if profile.provider == "mlx-omni":
        raise ModelError(f"{profile.name} is a live-only brain: use it with `wingman live`")
    cls = {"ollama": OllamaClient, "openai": OpenAICompatClient, "anthropic": AnthropicClient}[profile.provider]
    return cls(profile, transport)


def check_reachable(profile: ModelProfile) -> str:
    """Return a one-line status for `wingman doctor` / `wingman models`."""
    try:
        if profile.provider == "ollama":
            r = httpx.get(f"{profile.base_url.rstrip('/')}/api/tags", timeout=5)
            names = {m["name"] for m in r.json().get("models", [])}
            if profile.model in names or f"{profile.model}:latest" in names:
                return "ready"
            return f"Ollama is up but {profile.model} is not pulled (ollama pull {profile.model})"
        if profile.provider == "openai":
            headers = {}
            if profile.api_key_env:
                headers["Authorization"] = f"Bearer {profile.api_key()}"
            r = httpx.get(f"{profile.base_url.rstrip('/')}/models", headers=headers, timeout=5)
            return "ready" if r.status_code < 400 else f"HTTP {r.status_code}"
        if profile.provider == "mlx-omni":
            try:
                from huggingface_hub import try_to_load_from_cache
            except ImportError:
                return "needs the local-omni extra: uv sync --extra local-omni"

            found = try_to_load_from_cache(profile.model, "config.json")
            return "downloaded (live only)" if isinstance(found, str) else f"not downloaded (hf download {profile.model})"
        profile.api_key()
        return "API key set (not called)"
    except Exception as e:  # noqa: BLE001 - a status line, not control flow
        return f"unavailable: {e}"
