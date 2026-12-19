"""Ask a model through OpenRouter. The key comes from the Keychain (service "wingman", account "openrouter")."""

from __future__ import annotations

import base64
import io
import json
import re
import subprocess
import time

import httpx

from wingman.metrics import measure

URL = "https://openrouter.ai/api/v1/chat/completions"
_key: str | None = None
_client = httpx.Client(limits=httpx.Limits(keepalive_expiry=60))


class OutputLimit(RuntimeError):
    """A partial model answer cannot be used as a completed result."""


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
            with measure(model) as usage:
                r = _client.post(URL, json=body, headers={"Authorization": f"Bearer {key()}"}, timeout=600)
                r.raise_for_status()
                response = r.json()
                usage.update(response.get("usage") or {})
                choice = response["choices"][0]
                if choice.get("finish_reason") == "length":
                    raise OutputLimit("Model output limit reached. Request a shorter answer.")
                return choice["message"]
        except (httpx.HTTPError, KeyError) as e:
            if attempt == 2:
                raise RuntimeError(f"model call failed: {str(e)[:300]}") from None


def _speech_preview(call: dict) -> str:
    """Show the growing message from a say/finish call without executing partial arguments."""
    field = {"say": "text", "finish": "summary"}.get(call["name"])
    if not field:
        return ""
    match = re.search(r'"' + field + r'"\s*:\s*"((?:[^"\\]|\\.)*)', call["arguments"])
    if not match:
        return ""
    try:
        return json.loads('"' + match[1] + '"')
    except ValueError:
        return ""  # incomplete unicode escape


def stream(model: str, messages: list, tools: list, max_tokens: int = 16000):
    """Stream transient ("preview", text) updates, then ("call", tool_call) as soon as each tool call is complete, then
    ("done", message). Raises RuntimeError("model call failed ...") if nothing arrived."""
    if model.lower().startswith("anthropic/") or "claude" in model.lower():
        raise ValueError("Khang's rule: no Claude models through OpenRouter")
    body = {"model": model, "messages": messages, "max_tokens": max_tokens, "tools": tools, "stream": True}
    for attempt in range(3):
        content, calls, sent = "", {}, 0
        last_preview = 0.0
        finished = truncated = False
        try:
            with measure(model) as usage, _client.stream("POST", URL, json=body, headers={"Authorization": f"Bearer {key()}"}, timeout=600) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if line == "data: [DONE]":
                        finished = True
                        break
                    if not line.startswith("data: "):
                        continue
                    chunk = json.loads(line[6:])
                    usage.update(chunk.get("usage") or {})
                    if "error" in chunk:
                        raise httpx.HTTPError(str(chunk["error"])[:300])
                    choice = (chunk.get("choices") or [{}])[0]
                    if choice.get("finish_reason") == "length":
                        truncated = True
                    if truncated:
                        continue  # Still collect any trailing usage record.
                    if choice.get("finish_reason") in ("stop", "tool_calls"):
                        finished = True
                    delta = choice.get("delta") or {}
                    content += delta.get("content") or ""
                    if delta.get("content") and time.monotonic() - last_preview >= 0.05:
                        yield "preview", content
                        last_preview = time.monotonic()
                    for tc in delta.get("tool_calls") or []:
                        i = tc.get("index", 0)
                        if i < sent:
                            if (tc.get("function") or {}).get("arguments", "").strip():
                                raise ValueError("received more arguments for an executed call")
                            continue
                        c = calls.setdefault(i, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        c["id"] = tc.get("id") or c["id"]
                        c["function"]["name"] += (tc.get("function") or {}).get("name") or ""
                        c["function"]["arguments"] += (tc.get("function") or {}).get("arguments") or ""
                        if time.monotonic() - last_preview >= 0.05:
                            preview = _speech_preview(c["function"])
                            if preview:
                                yield "preview", preview
                                last_preview = time.monotonic()
                        # An object with a closing brace can be complete before the stream ends.
                        while sent in calls:
                            candidate = calls[sent]
                            fn = candidate["function"]
                            if not candidate["id"] or not fn["name"] or not fn["arguments"].rstrip().endswith("}"):
                                break
                            try:
                                args = json.loads(fn["arguments"])
                            except ValueError:
                                break
                            if not isinstance(args, dict):
                                raise ValueError("expected a tool argument object")
                            sent += 1
                            yield "call", candidate
            if truncated:
                raise OutputLimit("Model output limit reached. Request a shorter answer.")
            if not finished or sent != len(calls) or not (content or calls):
                raise ValueError("incomplete model response")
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
