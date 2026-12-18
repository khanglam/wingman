"""Check 3: a streamed call asked for 600 words (max_tokens 800), cancelled after ~20 tokens (80 characters)."""
import os
import json, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
H.setup("c3")
from wingman.config import load_settings
from wingman.live import spend
from wingman.models import make_client

N = 10
PROFILES = sys.argv[1].split(",") if len(sys.argv) > 1 else ["t-oa-mini", "t-or-qwen", "t-or-gemini"]
settings = load_settings(); L = spend.configure(settings)
assert str(L.path).startswith(str(H.SC))
SYSTEM = "You are a helpful assistant."
PROMPT = "Write a 600-word answer: how do lighthouses work, and how did they change over the last two centuries?"
out = {}
or_before = H.or_key_usage() if any("or" in p for p in PROFILES) else None
for name in PROFILES:
    prof = settings.profile(name)
    tee = H.Tee(); client = make_client(prof, transport=tee)
    rows = []
    for i in range(N):
        ev = threading.Event(); got = 0; b = L.total; t0 = time.monotonic()
        for d in client.stream(SYSTEM, PROMPT, cancel=ev, max_tokens=800):
            got += len(d)
            if got >= 80:
                ev.set()
        charged = L.total - b
        rec = tee.records[-1]
        pin, pout, _ = H.PRICES[prof.model]
        rows.append({"ledger": charged, "received_chars": got, "secs": round(time.monotonic() - t0, 2),
                     "usage_came_back": rec.get("usage") is not None, "id": rec.get("id"),
                     "worst_case_list": (client.last_usage and 0) or None})
        time.sleep(1)
    out[name] = rows
    print(name, "ledger", sum(r["ledger"] for r in rows))
time.sleep(30)  # let the provider finish (or stop) and OpenRouter record it
for name, rows in out.items():
    for r in rows:
        if "or" in name and r["id"]:
            g = H.or_generation(r["id"]) or {}
            r.update({"gen_cost": g.get("total_cost"), "gen_tin": g.get("tokens_prompt"),
                      "gen_tout_native": g.get("native_tokens_completion"), "gen_cancelled": g.get("cancelled"),
                      "gen_finish": g.get("finish_reason"), "gen_provider": g.get("provider_name")})
        r.pop("id")
if or_before is not None:
    exp = sum(r.get("gen_cost") or 0 for n, rows in out.items() if "or" in n for r in rows)
    out["or_key_usage_diff"] = H.settle_key_usage(or_before, exp)
json.dump(out, open(H.SC / "out" / "check3.json", "w"), indent=1)
for k, v in out.items():
    if isinstance(v, list):
        for r in v: print(k, r)
    else: print(k, v)
