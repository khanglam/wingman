"""Providers as a parameter: one streamed chat call with timings, for every provider the kit can test.

    openai        api.openai.com                     key: Keychain "openai" or OPENAI_API_KEY
    openrouter    openrouter.ai (OpenAI-compatible)  key: Keychain "openrouter" or OPENROUTER_API_KEY
    anthropic     api.anthropic.com                  key: Keychain "anthropic" or ANTHROPIC_API_KEY
    google        generativelanguage.googleapis.com  key: GEMINI_API_KEY or GOOGLE_API_KEY (env only)
    ollama-cloud  ollama.com (Ollama's /api/chat)     key: Keychain "ollama-cloud" or OLLAMA_API_KEY
    ollama        a local Ollama (OLLAMA_HOST, default 127.0.0.1:11434), no key, no network
    mlx           mlx-vlm in this process, no key, no network

Before the first call to a hosted provider, `guard()` refuses the host when
  - it is listed in WINGMAN_EVAL_BLOCKED_HOSTS (comma separated; checked before any connection is made), or
  - its HTTPS is inspected: the chain verifies against the Mac's store but not certifi's public roots
    (wingman.net.tls_inspected, a handshake only), unless the run was started with --allow-inspected HOST.
Keys come only from wingman.secrets (the Keychain, then the provider's environment variable) or, for Google, an
environment variable. A key is never printed or written; error text goes through wingman.secrets.redact.

Spend: every hosted call goes through Wingman's own spend ledger (wingman.live.spend, the owner's hourly and daily
caps, <home>/spend.json) via the run's `common.Ledger`, which adds the run's tighter `--max-spend` / `--max-calls`.
The ledger needs the model's prices to reserve a call before it is sent, so a hosted model has to have a price
(the table below or --price IN,OUT); only OpenRouter's ":free" models cost nothing and are not metered.
Privacy: a hosted call carries only synthetic or recorded-for-evaluation inputs (privacy.check_hosted).
"""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from dataclasses import dataclass, field

import httpx

from . import privacy
from .common import Ledger


@dataclass(frozen=True)
class Provider:
    id: str
    kind: str  # openai | anthropic | google | ollama | mlx
    base: str = ""
    host: str = ""  # the host the TLS guard checks; "" = local
    key_id: str | None = None  # wingman.secrets provider id
    key_env: tuple[str, ...] = ()
    headers: dict = field(default_factory=dict)

    @property
    def local(self) -> bool:
        return not self.host


def _ollama_base() -> str:
    h = os.environ.get("OLLAMA_HOST", "127.0.0.1:11434")
    return h if h.startswith("http") else f"http://{h}"


PROVIDERS: dict[str, Provider] = {p.id: p for p in (
    Provider("openai", "openai", "https://api.openai.com/v1", "api.openai.com", "openai"),
    Provider("openrouter", "openai", "https://openrouter.ai/api/v1", "openrouter.ai", "openrouter",
             headers={"X-OpenRouter-Title": "Wingman"}),
    Provider("anthropic", "anthropic", "https://api.anthropic.com/v1", "api.anthropic.com", "anthropic"),
    Provider("google", "google", "https://generativelanguage.googleapis.com/v1beta", "generativelanguage.googleapis.com",
             None, ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
    Provider("ollama-cloud", "ollama", "https://ollama.com", "ollama.com", "ollama-cloud"),
    Provider("ollama", "ollama", ""),
    Provider("mlx", "mlx"),
)}

# USD per 1M input / output tokens. OpenAI: standard tier, developers.openai.com/api/docs/pricing, read 2026-12-17
# (the figures today's runs were metered with). Anything else: pass --price IN,OUT (the spend ledger charges at it;
# OpenRouter's own usage.cost is kept beside it in each row as provider_cost). An OpenRouter model id ending ":free"
# costs 0. Local providers cost 0.
PRICES: dict[tuple[str, str], tuple[float, float]] = {
    ("openai", "gpt-6-luna"): (0.10, 0.50), ("openai", "gpt-5.6-luna"): (0.20, 1.20),
    ("openai", "gpt-5.4-nano"): (0.20, 1.25), ("openai", "gpt-4o-mini"): (0.15, 0.60),
    ("openai", "gpt-4.1-mini"): (0.40, 1.60), ("openai", "gpt-5.4-mini"): (0.75, 4.50),
    ("openai", "gpt-6.1-terra"): (1.00, 5.00), ("openai", "gpt-6-sol"): (2.00, 10.00),
    ("openai", "gpt-6.3-astra"): (8.00, 40.00),
    ("openai", "gpt-realtime-2.1-mini"): (0.80, 2.40), ("openai", "gpt-realtime-mini"): (0.80, 2.40),  # image input
}


# OpenRouter's documented free tier (":free" models): 20 requests a minute; 50 a day, 1,000 a day once $10 of credit
# has been bought. The kit paces ":free" models at 20 a minute by itself; the daily limit is --max-calls.
FREE_RPM = 20


class Refused(RuntimeError):
    """The kit will not send to this host (blocked, inspected, no key, no price)."""


def provider(pid: str) -> Provider:
    try:
        return PROVIDERS[pid]
    except KeyError:
        raise SystemExit(f"unknown provider {pid!r}; known: {', '.join(PROVIDERS)}") from None


def relays(model: str) -> bool:
    """An Ollama model whose prompts leave this Mac: a cloud tag, or any model when OLLAMA_HOST is another machine."""
    from urllib.parse import urlsplit

    from wingman.config import LOCAL_HOSTS, is_cloud_tag

    return is_cloud_tag(model) or urlsplit(_ollama_base()).hostname not in LOCAL_HOSTS


def blocked_hosts() -> set[str]:
    return {h.strip().lower() for h in os.environ.get("WINGMAN_EVAL_BLOCKED_HOSTS", "").split(",") if h.strip()}


def guard(p: Provider, allow_inspected=(), tls_check=None, network: dict | None = None) -> None:
    """Refuse a hosted provider's host when it is blocked here or its HTTPS is inspected (see the module doc).
    `network` (the result's network notes) gets one line per host checked."""
    if p.local:
        return
    host = p.host
    note = network if network is not None else {}
    if host.lower() in blocked_hosts():
        note[host] = "refused: listed in WINGMAN_EVAL_BLOCKED_HOSTS (no connection made)"
        raise Refused(f"{host} is listed in WINGMAN_EVAL_BLOCKED_HOSTS on this machine; nothing was sent")
    if tls_check is None:
        from wingman import net

        tls_check = net.tls_inspected
    try:
        inspected = tls_check(host)
    except OSError as e:
        note[host] = f"unreachable: {type(e).__name__}"
        raise Refused(f"cannot reach {host}: {e}") from None
    if inspected and host not in set(allow_inspected):
        note[host] = "refused: HTTPS inspected (verifies only with a root installed on this Mac)"
        raise Refused(f"HTTPS to {host} is inspected on this network (the certificate verifies only with a root "
                      f"installed on this Mac, not the public roots). Rerun with --allow-inspected {host} to send "
                      "test frames through it anyway.")
    note[host] = "inspected, allowed by --allow-inspected" if inspected else "public roots verify (not inspected)"


def api_key(p: Provider) -> str:
    if p.local:
        return ""
    key = None
    if p.key_id:
        from wingman import secrets

        key = secrets.get(p.key_id)
    for env in p.key_env:
        key = key or os.environ.get(env)
    if not key:
        where = f"the Keychain (Settings → API keys) or {p.key_id and _env_of(p.key_id)}" if p.key_id else " or ".join(p.key_env)
        raise Refused(f"no key for {p.id}: add one to {where}")
    return key


def _env_of(key_id: str) -> str:
    from wingman import secrets

    return secrets.PROVIDERS[key_id].env


def _redact(text: str) -> str:
    try:
        from wingman import secrets

        return secrets.redact(text)
    except Exception:  # noqa: BLE001 - redaction must never be the error
        return text


def is_free(pid: str, model: str) -> bool:
    return pid == "openrouter" and model.endswith(":free")


def price_of(pid: str, model: str, override: tuple[float, float] | None = None) -> tuple[float, float] | None:
    if PROVIDERS[pid].local or is_free(pid, model):
        return (0.0, 0.0)
    return override or PRICES.get((pid, model))


def parse_price(s: str | None) -> tuple[float, float] | None:
    if not s:
        return None
    a, b = s.split(",")
    return float(a), float(b)


def image_part(png: bytes, mime: str = "image/png", detail: str | None = None, *, origin: str) -> dict:
    """An image to attach. `origin` says where it came from: "synthetic" or "recorded-for-eval" may go to a hosted
    model; anything else (a live screen capture: "screen") only to a local one (privacy.check_hosted)."""
    return {"image": png, "mime": mime, "detail": detail, "origin": origin}


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


# ----------------------------------------------------------------------------------------------- request bodies
def body_openai(p: Provider, model: str, parts: list[dict], max_tokens: int | None, opts: dict,
                system: str = "", stable: str = "") -> dict:
    """Chat Completions, streamed with usage: the exact body today's OpenAI runs sent (benchlib.body). `stable`: a
    user message before the parts' message (the Planner step's system / stable / volatile layout). opts["extra"]:
    fields merged into the body as given (e.g. OpenRouter's reasoning switch)."""
    content = []
    for x in parts:
        if "text" in x:
            content.append({"type": "text", "text": x["text"]})
        else:
            img = {"url": f"data:{x['mime']};base64,{_b64(x['image'])}"}
            if x.get("detail") or opts.get("detail"):
                img["detail"] = x.get("detail") or opts["detail"]
            content.append({"type": "image_url", "image_url": img})
    b = {"model": model, "stream": True, "stream_options": {"include_usage": True},
         "messages": ([{"role": "system", "content": system}] if system else [])
         + ([{"role": "user", "content": stable}] if stable else []) + [{"role": "user", "content": content}]}
    if max_tokens is not None:
        b["max_completion_tokens" if p.id == "openai" else "max_tokens"] = max_tokens
    if opts.get("reasoning_effort"):
        b["reasoning_effort"] = opts["reasoning_effort"]
    if opts.get("temperature") is not None:
        b["temperature"] = opts["temperature"]
    if p.id == "openrouter":
        b["usage"] = {"include": True}  # OpenRouter reports its own cost too (usage.cost, kept as provider_cost)
    b.update(opts.get("extra") or {})
    return b


def body_anthropic(model, parts, max_tokens, opts, system: str = "", stable: str = "") -> dict:
    content = [{"type": "text", "text": stable}] if stable else []
    for x in parts:
        if "text" in x:
            content.append({"type": "text", "text": x["text"]})
        else:
            content.append({"type": "image", "source": {"type": "base64", "media_type": x["mime"],
                                                        "data": _b64(x["image"])}})
    b = {"model": model, "max_tokens": max_tokens or 16, "stream": True,
         "messages": [{"role": "user", "content": content}]}
    if system:
        b["system"] = system
    if opts.get("temperature") is not None:
        b["temperature"] = opts["temperature"]
    return b


def body_google(parts, max_tokens, opts, system: str = "", stable: str = "") -> dict:
    ps = ([{"text": stable}] if stable else []) + [
        {"text": x["text"]} if "text" in x else {"inline_data": {"mime_type": x["mime"], "data": _b64(x["image"])}}
        for x in parts]
    cfg = {"maxOutputTokens": max_tokens or 16}
    if opts.get("temperature") is not None:
        cfg["temperature"] = opts["temperature"]
    if opts.get("thinking_budget") is not None:
        cfg["thinkingConfig"] = {"thinkingBudget": opts["thinking_budget"]}
    b = {"contents": [{"role": "user", "parts": ps}], "generationConfig": cfg}
    if system:
        b["systemInstruction"] = {"parts": [{"text": system}]}
    return b


def body_ollama(model, parts, max_tokens, opts, system: str = "", stable: str = "", prefill: str = "") -> dict:
    """Ollama's /api/chat: one user message; its text parts joined, its images attached in order. `stable`: a user
    message before it; `prefill`: a trailing assistant message Ollama continues; opts["format"]: Ollama's format."""
    text = "\n".join(x["text"] for x in parts if "text" in x)
    imgs = [_b64(x["image"]) for x in parts if "image" in x]
    msg = {"role": "user", "content": text}
    if imgs:
        msg["images"] = imgs
    o = {"temperature": opts.get("temperature", 0), "seed": 0}
    if max_tokens is not None:
        o["num_predict"] = max_tokens
    if opts.get("num_ctx"):
        o["num_ctx"] = opts["num_ctx"]
    msgs = (([{"role": "system", "content": system}] if system else []) + ([{"role": "user", "content": stable}]
            if stable else []) + [msg] + ([{"role": "assistant", "content": prefill}] if prefill else []))
    b = {"model": model, "messages": msgs, "stream": True, "think": False, "keep_alive": "15m", "options": o}
    if opts.get("format") is not None:
        b["format"] = opts["format"]
    if opts.get("logprobs"):
        b.update(logprobs=True, top_logprobs=10)
    return b


# ----------------------------------------------------------------------------------------------- the call
class Chat:
    """One provider + model, over one keep-alive client. `call()` streams one request and returns its timings (ms
    from send): ttfb (response headers), ttft (first text), t_<watch> (when `watch` first appears in the text),
    t_done (finish reason), t_end (stream closed); text, tin, tout, cost, error."""

    def __init__(self, pid: str, model: str, *, ledger: Ledger | None = None, price=None, allow_inspected=(),
                 network: dict | None = None, http: httpx.Client | None = None, tls_check=None, timeout=30.0,
                 max_connections: int = 8, rpm: float | None = None):
        self.p = provider(pid)
        self.model = model
        if rpm is None and pid == "openrouter" and model.endswith(":free"):
            rpm = FREE_RPM  # OpenRouter's documented free-tier rate limit
        self.min_interval = 60.0 / rpm if rpm else 0.0
        self._next_send = 0.0
        self._pace = threading.Lock()
        self.ledger = ledger if ledger is not None else Ledger()  # no run limit: still the owner's ledger
        self.price = price_of(pid, model, price)
        # A model the local Ollama only relays (a cloud tag) or an Ollama server on another machine: what it is sent
        # leaves this Mac, so it is a hosted call (spend ledger, privacy check), as the product counts it.
        self.relayed = self.p.kind == "ollama" and self.p.local and relays(model)
        self.hosted = not self.p.local or self.relayed
        if self.relayed:
            self.price = price
            if self.price is None:
                raise Refused(f"{model} on Ollama leaves this Mac (a cloud model or a remote Ollama): pass --price "
                              "IN,OUT (USD per 1M tokens) so the spend ledger can reserve and charge its calls")
        if self.p.kind == "mlx":
            self._mlx = None
            return
        if not self.p.local:
            guard(self.p, allow_inspected, tls_check, network)
            self.key = api_key(self.p)
            if self.price is None:
                raise Refused(f"no price known for {pid}/{model}: pass --price IN,OUT (USD per 1M tokens) so the "
                              "spend ledger can reserve and charge its calls")
        else:
            self.key = ""
        if http is None:
            verify = True
            if not self.p.local:
                from wingman import net

                verify = net.system_trust()  # what the product trusts; the guard above already checked the chain
            http = httpx.Client(verify=verify, timeout=httpx.Timeout(timeout, connect=10.0),
                                limits=httpx.Limits(max_connections=max_connections,
                                                    max_keepalive_connections=max_connections))
        self.http = http

    # -- request shape per provider
    def _request(self, parts, max_tokens, opts, system="", stable="", prefill=""):
        p, k = self.p, self.key
        if p.kind == "openai":
            return (f"{p.base}/chat/completions", {"Authorization": f"Bearer {k}", **p.headers},
                    body_openai(p, self.model, parts, max_tokens, opts, system, stable))
        if p.kind == "anthropic":
            return (f"{p.base}/messages", {"x-api-key": k, "anthropic-version": "2023-06-01"},
                    body_anthropic(self.model, parts, max_tokens, opts, system, stable))
        if p.kind == "google":
            return (f"{p.base}/models/{self.model}:streamGenerateContent?alt=sse", {"x-goog-api-key": k},
                    body_google(parts, max_tokens, opts, system, stable))
        if p.kind == "ollama":
            base = p.base or _ollama_base()
            return (f"{base}/api/chat", {"Authorization": f"Bearer {k}"} if k else {},
                    body_ollama(self.model, parts, max_tokens, opts, system, stable, prefill))
        raise ValueError(p.kind)

    def call(self, parts: list[dict], max_tokens: int | None = 16, opts: dict | None = None, watch: str = "",
             system: str = "", stable: str = "", prefill: str = "") -> dict:
        """`stable`: text sent before the parts as its own user message (or first part); `prefill`: the reply is
        started with this text (Ollama continues a trailing assistant message; other providers refuse it). The
        returned text does not include the prefill."""
        opts = opts or {}
        if prefill and self.p.kind != "ollama":
            raise ValueError(f"prefill is an Ollama feature; {self.p.id} does not continue an assistant turn")
        if self.p.kind == "mlx":
            return self._call_mlx(([{"text": system}] if system else []) + ([{"text": stable}] if stable else [])
                                  + parts, max_tokens, watch)
        ticket = None
        if self.hosted:
            privacy.check_hosted(parts + ([{"text": stable}] if stable else []), system)
            ticket = self.ledger.allow(self._spend_profile(max_tokens),
                                       self._request_tokens(parts + ([{"text": stable}] if stable else []), system))
        r: dict = {"provider": self.p.id, "model": self.model}
        try:
            return self._send(r, ticket, parts, max_tokens, opts, watch, system, stable, prefill)
        except BaseException as e:
            if "cost" not in r:  # not settled yet: settle it as main's client does (models._HttpClient.stream)
                self._meter(r, ticket, answered=r.get("status", 999) < 400 or not isinstance(e, Exception))
            raise

    def _send(self, r, ticket, parts, max_tokens, opts, watch, system, stable, prefill) -> dict:
        if self.min_interval:
            with self._pace:  # requests per minute: space the sends out (timings start after the wait)
                wait = self._next_send - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._next_send = time.monotonic() + self.min_interval
        url, headers, body = self._request(parts, max_tokens, opts, system, stable, prefill)
        text = ""
        t0 = time.perf_counter()
        r["t_send"] = time.time()
        ms = lambda: (time.perf_counter() - t0) * 1000  # noqa: E731

        def got(c: str):
            nonlocal text
            if not c:
                return
            r.setdefault("ttft", ms())
            text += c
            if watch and watch in text.lower() and f"t_{watch}" not in r:
                r[f"t_{watch}"] = ms()

        try:
            with self.http.stream("POST", url, json=body, headers=headers) as resp:
                r["ttfb"] = ms()
                r["status"] = resp.status_code
                if resp.status_code != 200:
                    r["error"] = _redact(resp.read().decode(errors="replace"))[:300]
                    self._meter(r, ticket, answered=resp.status_code < 400)
                    return r
                for line in resp.iter_lines():
                    if self.p.kind == "ollama":
                        if not line.strip():
                            continue
                        ev = json.loads(line)
                        got(ev.get("message", {}).get("content", ""))
                        if ev.get("logprobs"):
                            r.setdefault("logprobs", []).extend(ev["logprobs"])
                        if ev.get("done"):
                            r["t_done"] = ms()
                            r["tin"], r["tout"] = ev.get("prompt_eval_count", 0), ev.get("eval_count", 0)
                            r["finish"] = ev.get("done_reason")
                            r["server_ms"] = {k: ev.get(k, 0) / 1e6 for k in
                                              ("prompt_eval_duration", "eval_duration", "total_duration",
                                               "load_duration")}
                        continue
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    ev = json.loads(payload)
                    self._event(ev, r, got, ms)
                r["t_end"] = ms()
        except httpx.HTTPError as e:  # never include headers
            r["error"] = _redact(f"{type(e).__name__}: {str(e)[:200]}")
            self._meter(r, ticket, answered=r.get("status", 999) < 400)  # its headers came back: the server took it
            return r
        r["text"] = text
        self._meter(r, ticket)
        return r

    def _event(self, ev: dict, r: dict, got, ms) -> None:
        k = self.p.kind
        if k == "openai":
            if ev.get("usage"):
                u = ev["usage"]
                r["tin"], r["tout"] = u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
                r["reasoning_tokens"] = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
                r["cached"] = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
                if "cost" in u:
                    r["provider_cost"] = float(u["cost"])
            for ch in ev.get("choices", []):
                got((ch.get("delta") or {}).get("content") or "")
                if ch.get("finish_reason") and "t_done" not in r:
                    r["t_done"], r["finish"] = ms(), ch["finish_reason"]
        elif k == "anthropic":
            t = ev.get("type")
            if t == "message_start":
                r["tin"] = ev["message"].get("usage", {}).get("input_tokens", 0)
            elif t == "content_block_delta":
                got(ev.get("delta", {}).get("text", ""))
            elif t == "message_delta":
                r["tout"] = ev.get("usage", {}).get("output_tokens", 0)
                r["t_done"], r["finish"] = ms(), ev.get("delta", {}).get("stop_reason")
        elif k == "google":
            for c in ev.get("candidates", []):
                for part in c.get("content", {}).get("parts", []):
                    if not part.get("thought"):
                        got(part.get("text", ""))
                if c.get("finishReason") and "t_done" not in r:
                    r["t_done"], r["finish"] = ms(), c["finishReason"]
            u = ev.get("usageMetadata")
            if u:
                r["tin"] = u.get("promptTokenCount", 0)
                r["tout"] = u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)

    def _spend_profile(self, max_tokens: int | None):
        """What the owner's ledger prices this call by (None: it costs nothing and is not metered)."""
        if not self.hosted or is_free(self.p.id, self.model):
            return None
        from types import SimpleNamespace

        return SimpleNamespace(name=f"{self.p.id}/{self.model} (evaluation)", model=f"{self.p.id}/{self.model}",
                               input_usd_per_mtok=self.price[0], output_usd_per_mtok=self.price[1],
                               cached_input_usd_per_mtok=None, max_tokens=max_tokens or 16)

    @staticmethod
    def _request_tokens(parts: list[dict], system: str) -> int:
        from wingman.live.spend import request_tokens

        n = request_tokens(system, *(x["text"] for x in parts if "text" in x))
        return n + sum(request_tokens(image=x["image"]) for x in parts if "image" in x)

    def _meter(self, r: dict, ticket=None, answered: bool = True) -> None:
        """The call's cost, as the owner's spend ledger charged it (from the returned token counts at the model's
        price; an estimate, never $0, when none came back; nothing for a refused or unreached request)."""
        if ticket is None:
            r["cost"] = 0.0
            return
        from wingman.models import Usage

        if answered and "tin" not in r:
            r["cost_estimated"] = True  # no usage returned: the ledger charged its conservative estimate
        r["cost"] = self.ledger.charge(ticket, Usage(input_tokens=r.get("tin"), output_tokens=r.get("tout"),
                                                     cache_read_tokens=r.get("cached") or None), answered=answered)

    # -- local mlx-vlm (pointing with local grounding models, the decision set)
    def _call_mlx(self, parts, max_tokens, watch):
        import io

        from PIL import Image

        if self._mlx is None:
            from mlx_vlm import load

            t = time.perf_counter()
            model, processor = load(self.model)
            self._mlx = (model, processor, time.perf_counter() - t)
        model, processor, _ = self._mlx
        from mlx_vlm import generate
        from mlx_vlm.prompt_utils import apply_chat_template

        text = "\n".join(x["text"] for x in parts if "text" in x)
        imgs = [Image.open(io.BytesIO(x["image"])).convert("RGB") for x in parts if "image" in x]
        prompt = apply_chat_template(processor, model.config, text, num_images=len(imgs))
        t0 = time.perf_counter()
        out = generate(model, processor, prompt, imgs or None, max_tokens=max_tokens or 16, temperature=0.0,
                       verbose=False)
        dt = (time.perf_counter() - t0) * 1000
        s = out if isinstance(out, str) else getattr(out, "text", str(out))
        r = {"provider": "mlx", "model": self.model, "text": s, "t_done": dt, "t_end": dt, "cost": 0.0,
             "tin": getattr(out, "prompt_tokens", None), "tout": getattr(out, "generation_tokens", None)}
        if watch and watch in s.lower():
            r[f"t_{watch}"] = dt
        return r

    def close(self):
        if getattr(self, "http", None) is not None:
            self.http.close()


class CompleteClient:
    """`complete(system, text)` over a Chat, for wingman.decide.decide (the decision regression set)."""

    def __init__(self, chat: Chat, max_tokens: int = 1000, origin: str | None = None, opts: dict | None = None):
        self.chat, self.max_tokens, self.calls, self.origin = chat, max_tokens, [], origin
        self.opts = {"temperature": 0, **(opts or {})}

    def complete(self, system: str, text: str, image_jpeg: bytes | None = None, **_):
        parts = [{"text": text}] + ([image_part(image_jpeg, "image/jpeg", origin=self.origin)] if image_jpeg else [])
        r = self.chat.call(parts, self.max_tokens, self.opts, system=system)
        self.calls.append({k: r.get(k) for k in ("t_done", "tin", "tout", "cost", "error")})
        if r.get("error"):
            raise RuntimeError(r["error"])
        return r.get("text", "")
