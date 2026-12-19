"""Ask a model through OpenRouter. The key comes from the Keychain (service "wingman", account "openrouter")."""

from __future__ import annotations

import base64
import io
import json
import subprocess

import httpx

URL = "https://openrouter.ai/api/v1/chat/completions"
_key: str | None = None


def key() -> str:
    global _key
    if not _key:
        _key = subprocess.run(["security", "find-generic-password", "-s", "wingman", "-a", "openrouter", "-w"],
                              capture_output=True, text=True).stdout.strip()
        if not _key:
            raise RuntimeError("no OpenRouter key in the Keychain (service wingman, account openrouter)")
    return _key


def ask(model: str, messages: list, tools: list | None = None, max_tokens: int = 16000) -> dict:
    """One completion. Returns the assistant message (content, tool_calls)."""
    if model.lower().startswith("anthropic/") or "claude" in model.lower():
        raise ValueError("Khang's rule: no Claude models through OpenRouter")
    body = {"model": model, "messages": messages, "max_tokens": max_tokens}
    if tools:
        body["tools"] = tools
    for attempt in range(3):
        try:
            r = httpx.post(URL, json=body, headers={"Authorization": f"Bearer {key()}"}, timeout=600)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]
        except (httpx.HTTPError, KeyError) as e:
            if attempt == 2:
                raise RuntimeError(f"model call failed: {str(e)[:300]}") from None


def stream(model: str, messages: list, tools: list, max_tokens: int = 16000):
    """A streamed completion. Yields ("call", tool_call) as soon as each tool call is complete, then
    ("done", message). Raises RuntimeError("model call failed ...") if nothing arrived."""
    if model.lower().startswith("anthropic/") or "claude" in model.lower():
        raise ValueError("Khang's rule: no Claude models through OpenRouter")
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "tools": tools, "stream": True}
    for attempt in range(3):
        content, calls, sent = "", {}, 0
        try:
            with httpx.stream("POST", URL, json=body, headers={"Authorization": f"Bearer {key()}"}, timeout=600) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    chunk = json.loads(line[6:])
                    if "error" in chunk:
                        raise httpx.HTTPError(str(chunk["error"])[:300])
                    delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                    content += delta.get("content") or ""
                    for tc in delta.get("tool_calls") or []:
                        i = tc.get("index", 0)
                        while sent < i:  # a new call began, so the ones before it are complete
                            yield "call", calls[sent]
                            sent += 1
                        c = calls.setdefault(i, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        c["id"] = tc.get("id") or c["id"]
                        c["function"]["name"] += (tc.get("function") or {}).get("name") or ""
                        c["function"]["arguments"] += (tc.get("function") or {}).get("arguments") or ""
            for i in range(sent, len(calls)):
                yield "call", calls[i]
            yield "done", {"role": "assistant", "content": content or None,
                           "tool_calls": [calls[i] for i in sorted(calls)] or None}
            return
        except (httpx.HTTPError, ValueError) as e:
            if sent or attempt == 2:
                raise RuntimeError(f"model call failed: {str(e)[:300]}") from None


def image_part(arr_or_path, max_width: int = 1280) -> dict:
    from PIL import Image

    im = Image.open(arr_or_path) if isinstance(arr_or_path, str) else Image.fromarray(arr_or_path)
    im = im.convert("RGB")
    if im.width > max_width:
        im = im.resize((max_width, round(im.height * max_width / im.width)))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}}
