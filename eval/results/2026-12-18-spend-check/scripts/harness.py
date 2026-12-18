"""Shared harness for the spend check. Import AFTER setting WINGMAN_HOME (or call setup(home) before importing wingman).

- A scratch config (WINGMAN_CONFIG) with priced profiles for the three cheap models (and unpriced twins).
- Tee: an httpx transport handed to wingman.models.make_client (the client's own constructor argument). It
  * adds request options the profile has no field for (OpenRouter provider settings, reasoning off) to the JSON body,
  * optionally strips stream_options (check 2: a server that does not honour include_usage),
  * counts every request that actually leaves this process,
  * reads the generation id and the usage object from the stream (numbers only; no text is kept),
  * enforces this task's OWN hard budget per key, independent of Wingman's ledger: a request whose worst case could
    pass the budget is refused before it is sent. Spend is kept in budget.json (file-locked, shared by processes).
"""
from __future__ import annotations

import fcntl
import json
import math
import os
import threading
import time
from pathlib import Path

SC = Path(os.environ.get("SPENDCHECK_DIR", "/tmp/spendcheck"))
BUDGET_FILE = SC / "budget.json"
LIMITS = {"openai": 0.60, "openrouter": 0.40}

# Published prices, USD per 1M tokens (in, out, cached-in).
# gpt-4.1-mini: OpenAI standard tier as in eval/kit/providers.py (read 2026-12-17).
# OpenRouter: the model's catalog price (/api/v1/models), read 2026-12-18; per-endpoint prices range wider.
PRICES = {
    "gpt-4.1-mini": (0.40, 1.60, 0.10),
    "qwen/qwen4-35b-a3b": (0.06, 0.36, 0.003),
    "google/gemini-2.5-flash-lite": (0.10, 0.40, 0.01),
}
# The dearest endpoint price seen for each OpenRouter model (for this harness's worst-case budget only).
WORST = {"gpt-4.1-mini": (0.40, 1.60), "qwen/qwen4-35b-a3b": (0.12, 0.72), "google/gemini-2.5-flash-lite": (0.18, 0.72)}

OR_EXTRA = {
    "qwen/qwen4-35b-a3b": {"provider": {"data_collection": "deny", "zdr": True}, "reasoning": {"enabled": False}},
    "google/gemini-2.5-flash-lite": {"reasoning": {"enabled": False}},
}

CONFIG = """
[models.t-oa-mini]
provider = "openai"
model = "gpt-4.1-mini"
api_key_env = "OPENAI_API_KEY"
vision = false
json_mode = false
max_tokens = 300
input_usd_per_mtok = 0.40
output_usd_per_mtok = 1.60
cached_input_usd_per_mtok = 0.10

[models.t-or-qwen]
provider = "openrouter"
model = "qwen/qwen4-35b-a3b"
vision = false
json_mode = false
max_tokens = 300
input_usd_per_mtok = 0.06
output_usd_per_mtok = 0.36
cached_input_usd_per_mtok = 0.003

[models.t-or-gemini]
provider = "openrouter"
model = "google/gemini-2.5-flash-lite"
vision = false
json_mode = false
max_tokens = 300
input_usd_per_mtok = 0.10
output_usd_per_mtok = 0.40
cached_input_usd_per_mtok = 0.01

[models.u-oa-mini]
provider = "openai"
model = "gpt-4.1-mini"
api_key_env = "OPENAI_API_KEY"
vision = false
json_mode = false
max_tokens = 300

[models.u-or-qwen]
provider = "openrouter"
model = "qwen/qwen4-35b-a3b"
vision = false
json_mode = false
max_tokens = 300

[models.u-or-gemini]
provider = "openrouter"
model = "google/gemini-2.5-flash-lite"
vision = false
json_mode = false
max_tokens = 300
"""


def setup(home: str) -> None:
    """Point Wingman at a scratch home and a scratch config. Must run before wingman is imported."""
    assert "wingman.config" not in __import__("sys").modules, "setup() must run before wingman is imported"
    h = SC / "home" / home
    h.mkdir(parents=True, exist_ok=True)
    cfg = SC / "config.toml"
    cfg.write_text(CONFIG)
    os.environ["WINGMAN_HOME"] = str(h)
    os.environ["WINGMAN_CONFIG"] = str(cfg)
    real = Path("~/.wingman").expanduser()
    assert not str(h).startswith(str(real)), "refusing to use the owner's real home"


def key_of(model: str) -> str:
    return "openai" if model.startswith("gpt-") else "openrouter"


# ------------------------------------------------------------------ this task's own budget (independent of Wingman)

def _locked(fn):
    BUDGET_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(str(BUDGET_FILE) + ".lock", "a") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            data = json.loads(BUDGET_FILE.read_text()) if BUDGET_FILE.exists() else {"openai": 0.0, "openrouter": 0.0,
                                                                                    "pending": {}}
            out = fn(data)
            BUDGET_FILE.write_text(json.dumps(data, indent=1))
            return out
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def budget() -> dict:
    return _locked(lambda d: dict(d))


def budget_add(key: str, usd: float, note: str = "") -> None:
    def f(d):
        d[key] = d.get(key, 0.0) + usd
        d.setdefault("log", []).append([round(time.time(), 1), key, round(usd, 8), note])
    _locked(f)


class BudgetStop(RuntimeError):
    pass


def worst_case(model: str, body: dict) -> float:
    pin, pout = WORST[model]
    chars = len(json.dumps(body.get("messages", "")))
    out = int(body.get("max_tokens") or body.get("max_completion_tokens") or 1000)
    return (math.ceil(chars / 3.0) * pin + out * pout) / 1e6


def reserve_budget(model: str, body: dict) -> tuple[str, float]:
    key, wc = key_of(model), worst_case(model, body)

    def f(d):
        pend = sum(v for k2, v in d.get("pending", {}).items() if k2.startswith(key + ":"))
        if d.get(key, 0.0) + pend + wc > LIMITS[key]:
            raise BudgetStop(f"own budget: {key} ${d.get(key, 0.0):.4f} spent + ${pend:.4f} pending + ${wc:.4f} "
                             f"would pass ${LIMITS[key]:.2f}")
        token = f"{key}:{os.getpid()}:{time.time_ns()}"
        d.setdefault("pending", {})[token] = wc
        return token
    return _locked(f), wc


def release_budget(token: str, usd: float, note: str) -> None:
    key = token.split(":")[0]

    def f(d):
        d.get("pending", {}).pop(token, None)
        d[key] = d.get(key, 0.0) + usd
        d.setdefault("log", []).append([round(time.time(), 1), key, round(usd, 8), note])
    _locked(f)


def provider_cost(model: str, usage: dict | None) -> float | None:
    """The call's cost from the provider's returned token counts at the published price (None: no usage)."""
    if not usage or usage.get("prompt_tokens") is None:
        return None
    pin, pout, pcache = PRICES[model]
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    fresh = usage["prompt_tokens"] - cached
    return (fresh * pin + cached * pcache + (usage.get("completion_tokens") or 0) * pout) / 1e6


# ------------------------------------------------------------------ the transport

import httpx  # noqa: E402


class _TeeStream(httpx.SyncByteStream):
    def __init__(self, inner, rec, done):
        self.inner, self.rec, self.done, self.buf = inner, rec, done, b""

    def __iter__(self):
        for chunk in self.inner:
            self.buf += chunk
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                self._line(line)
            yield chunk

    def _line(self, line: bytes):
        line = line.strip()
        if line.startswith(b"data:"):
            line = line[5:].strip()
        if not line.startswith(b"{"):
            return
        try:
            obj = json.loads(line)
        except ValueError:
            return
        if obj.get("id") and not self.rec.get("id"):
            self.rec["id"] = obj["id"]
        self.rec["chunks"] += 1
        u = obj.get("usage")
        if isinstance(u, dict):  # numbers only
            self.rec["usage"] = {k: v for k, v in u.items()
                                 if k in ("prompt_tokens", "completion_tokens", "total_tokens", "cost",
                                          "prompt_tokens_details", "completion_tokens_details", "is_byok")}
        for ch in obj.get("choices") or []:
            if ch.get("finish_reason"):
                self.rec["finish"] = ch["finish_reason"]

    def close(self):
        try:
            self.inner.close()
        finally:
            self.done(self.rec)


class Tee(httpx.BaseTransport):
    def __init__(self, strip_usage: bool = False, extra: dict | None = None):
        self.inner = httpx.HTTPTransport()
        self.strip_usage = strip_usage
        self.extra = extra
        self.sent = 0
        self.records: list[dict] = []
        self.lock = threading.Lock()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read() or b"{}")
        model = body.get("model", "")
        extra = self.extra if self.extra is not None else OR_EXTRA.get(model, {})
        body.update(extra)
        if self.strip_usage:
            body.pop("stream_options", None)
        token, wc = reserve_budget(model, body)  # raises BudgetStop: nothing is sent
        headers = [(k, v) for k, v in request.headers.raw if k.lower() != b"content-length"]
        new = httpx.Request(request.method, request.url, headers=headers, content=json.dumps(body).encode(),
                            extensions=request.extensions)
        rec = {"t": time.time(), "model": model, "id": None, "usage": None, "chunks": 0, "status": None,
               "max_tokens": body.get("max_tokens") or body.get("max_completion_tokens"), "worst": wc}
        with self.lock:
            self.sent += 1
            self.records.append(rec)
        state = {"settled": False}

        def done(r):
            if state["settled"]:
                return
            state["settled"] = True
            got = r.get("usage") or {}
            if r["status"] and r["status"] >= 400:
                usd, note = 0.0, "http error"
            elif got.get("cost") is not None:
                usd, note = float(got["cost"]), "usage.cost"
            elif provider_cost(model, got) is not None:
                usd, note = provider_cost(model, got), "usage tokens x price"
            else:
                usd, note = wc, "no usage: worst case"
            r["budget_usd"], r["budget_note"] = usd, note
            release_budget(token, usd, f"{model} {note}")

        try:
            resp = self.inner.handle_request(new)
        except Exception:
            rec["status"] = -1
            release_budget(token, wc, f"{model} transport error: worst case")
            raise
        rec["status"] = resp.status_code
        return httpx.Response(resp.status_code, headers=resp.headers, stream=_TeeStream(resp.stream, rec, done),
                              extensions=resp.extensions, request=new)


# ------------------------------------------------------------------ OpenRouter account-side figures

def or_key_usage() -> float:
    from wingman import secrets
    r = httpx.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {secrets.get('openrouter')}"},
                  timeout=30)
    r.raise_for_status()
    return float(r.json()["data"]["usage"])


def or_generation(gen_id: str, tries: int = 8) -> dict | None:
    """OpenRouter's own record of one generation (cost and counts only)."""
    from wingman import secrets
    for i in range(tries):
        r = httpx.get("https://openrouter.ai/api/v1/generation", params={"id": gen_id},
                      headers={"Authorization": f"Bearer {secrets.get('openrouter')}"}, timeout=30)
        if r.status_code == 200:
            d = r.json()["data"]
            return {k: d.get(k) for k in ("total_cost", "usage", "tokens_prompt", "tokens_completion",
                                           "native_tokens_prompt", "native_tokens_completion", "native_tokens_reasoning",
                                           "cancelled", "finish_reason", "provider_name", "streamed")}
        time.sleep(3 + 2 * i)
    return None


def settle_key_usage(before: float, expect_min: float = 0.0, wait: float = 20.0, tries: int = 6) -> float:
    """The key's usage difference after a wait (it updates with a delay); re-read until stable."""
    last = None
    for _ in range(tries):
        time.sleep(wait)
        now = or_key_usage() - before
        if last is not None and abs(now - last) < 1e-9 and now >= expect_min * 0.5:
            return now
        last = now
    return last
