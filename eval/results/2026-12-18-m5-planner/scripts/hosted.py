"""Minimal streamed Chat Completions client for OpenAI and OpenRouter, with a spend ledger and hard caps.

Keys come from wingman.secrets.get(provider) and go only into the Authorization header; they are never printed,
logged or written. Only synthetic text prompts are sent (no images). Nothing from a response is kept except the
reply text and the token/cost numbers: no ids, fingerprints, provider or account fields.

Prices (USD per 1M tokens: input, cached input, output). OpenAI's are its list prices as mirrored in OpenRouter's
public model listing for openai/* (gpt-4.1-mini matches the constant in src/wingman/live/reactive.py); OpenRouter
calls use the cost OpenRouter returns in usage (usage.include), falling back to the listing's prices.
"""
import json, os, time
import httpx

from wingman import secrets

LEDGER = os.environ.get("SPEND_LEDGER", "/private/tmp/claude-501/s/236303350920/scratchpad/spend.jsonl")
CAP = {"openai": 1.00, "openrouter": 0.50}
MARGIN = {"openai": 0.03, "openrouter": 0.02}  # stop before a call that could cross the cap
BASE = {"openai": "https://api.openai.com/v1", "openrouter": "https://openrouter.ai/api/v1"}
PRICES = {  # in, cached in, out
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
    "qwen/qwen4-35b-a3b": (0.06, 0.003, 0.36),
    "google/gemini-2.5-flash-lite": (0.10, 0.01, 0.40),
    "google/gemma-4-26b-a4b-it:free": (0.0, 0.0, 0.0),
    "qwen/qwen3-vl-30b-a3b-instruct": (0.15, 0.15, 0.60),
}


class BudgetReached(RuntimeError):
    pass


class RateLimited(RuntimeError):
    pass


def spent(provider):
    if not os.path.exists(LEDGER):
        return 0.0
    return sum(json.loads(l)["usd"] for l in open(LEDGER) if json.loads(l)["provider"] == provider)


class Hosted:
    """complete(system, text) -> str, as decide.decide wants; chat(messages) for full control. last: the numbers of
    the last call (ttft_s, total_s, tokens, cost)."""

    def __init__(self, provider, model, max_tokens=1000, extra=None, tag=""):
        self.provider, self.model, self.max_tokens, self.extra, self.tag = provider, model, max_tokens, extra or {}, tag
        self._key = secrets.get(provider)
        if not self._key:
            raise SystemExit(f"no {provider} key")
        self.http = httpx.Client(timeout=120)
        self.last = None

    def complete(self, system, text, *a, **k):
        return self.chat([{"role": "system", "content": system}, {"role": "user", "content": text}])

    def chat(self, messages, max_tokens=None, retries=4):
        """A 429 (rate limit, common on free models) is retried after 5, 10, 20, 40 s; retries are counted."""
        for k in range(retries + 1):
            try:
                return self._chat(messages, max_tokens)
            except RateLimited:
                if k == retries:
                    raise
                self.retried = getattr(self, "retried", 0) + 1
                time.sleep(5 * 2 ** k)

    def _chat(self, messages, max_tokens=None):
        if spent(self.provider) >= CAP[self.provider] - MARGIN[self.provider]:
            raise BudgetReached(f"{self.provider} spend {spent(self.provider):.4f} near cap {CAP[self.provider]}")
        body = {"model": self.model, "messages": messages, "stream": True, **self.extra}
        mt = max_tokens or self.max_tokens
        if self.provider == "openai":
            body["max_completion_tokens"] = mt
            body["stream_options"] = {"include_usage": True}
        else:
            body["max_tokens"] = mt
            body["usage"] = {"include": True}
        t0 = time.perf_counter()
        ttft, text, usage = None, "", {}
        with self.http.stream("POST", f"{BASE[self.provider]}/chat/completions", json=body,
                              headers={"Authorization": f"Bearer {self._key}"}) as r:
            if r.status_code == 429:
                raise RateLimited(self.model)
            if r.status_code != 200:
                err = secrets.redact(r.read().decode(errors="replace"))[:300]
                raise RuntimeError(f"{self.provider} {self.model} HTTP {r.status_code}: {err}")
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                j = json.loads(data)
                if j.get("error"):
                    raise RuntimeError(f"{self.provider} {self.model}: {secrets.redact(str(j['error']))[:300]}")
                for ch in j.get("choices") or []:
                    c = (ch.get("delta") or {}).get("content") or ""
                    if c and ttft is None:
                        ttft = time.perf_counter() - t0
                    text += c
                if j.get("usage"):
                    usage = j["usage"]
        total = time.perf_counter() - t0
        pt = usage.get("prompt_tokens") or 0
        ct = usage.get("completion_tokens") or 0
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
        pin, pcache, pout = PRICES[self.model]
        computed = ((pt - cached) * pin + cached * pcache + ct * pout) / 1e6
        usd = float(usage["cost"]) if self.provider == "openrouter" and usage.get("cost") is not None else computed
        self.last = dict(ttft_s=ttft if ttft is not None else total, total_s=total, prompt_tokens=pt,
                         cached_tokens=cached, out_tokens=ct, reasoning_tokens=reasoning, usd=usd,
                         usd_computed=computed, usage_missing=not usage)
        with open(LEDGER, "a") as f:
            f.write(json.dumps({"provider": self.provider, "model": self.model, "tag": self.tag, "usd": usd,
                                "t": time.time()}) + "\n")
        return text
