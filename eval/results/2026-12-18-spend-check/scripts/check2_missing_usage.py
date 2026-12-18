"""Check 2: calls whose stream carries no usage (stream_options stripped on the way out by the test transport,
as a server that does not honour include_usage would). Ledger's estimate vs the real cost."""
import os
import json, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
H.setup("c2")
from wingman.config import load_settings
from wingman.live import spend
from wingman.models import make_client

N = 5
settings = load_settings(); L = spend.configure(settings)
assert str(L.path).startswith(str(H.SC))
SYSTEM = "You are a helpful assistant. Answer in two or three sentences."
PROMPTS = ["What does a lighthouse keeper do?", "Why is the sky blue?", "How does a bicycle stay upright?",
           "What is a sourdough starter?", "How do tides work?"]
out = {}
for name in ["t-oa-mini", "t-or-qwen", "t-or-gemini"]:
    prof = settings.profile(name)
    strip, normal = H.Tee(strip_usage=True), H.Tee()
    cs, cn = make_client(prof, transport=strip), make_client(prof, transport=normal)
    rows = []
    for p in PROMPTS[:N]:
        b = L.total; cs.complete(SYSTEM, p); charged = L.total - b
        rec = strip.records[-1]
        est_flag = cs.last_usage.final is not True
        b = L.total; cn.complete(SYSTEM, p); paired_ledger = L.total - b
        u = normal.records[-1].get("usage") or {}
        rows.append({"ledger_no_usage": charged, "estimated": est_flag, "usage_came_back": rec.get("usage") is not None,
                     "received_chars": cs.last_usage.received_chars, "id": rec.get("id"),
                     "paired_real": H.provider_cost(prof.model, u), "paired_tout": u.get("completion_tokens")})
    out[name] = rows
time.sleep(10)
for name, rows in out.items():
    for r in rows:
        if "or" in name and r["id"]:
            g = H.or_generation(r["id"]) or {}
            r["gen_cost_of_no_usage_call"] = g.get("total_cost"); r["gen_tout"] = g.get("native_tokens_completion")
        r.pop("id")
out["ledger_estimated_calls"] = L.estimated
json.dump(out, open(H.SC / "out" / "check2.json", "w"), indent=1)
for k, v in out.items():
    if isinstance(v, list):
        for r in v: print(k, r)
