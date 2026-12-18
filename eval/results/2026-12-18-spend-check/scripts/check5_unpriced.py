"""Check 5: profiles with no prices: charged at DEFAULT_PRICES ($15 / $75). Ledger vs the real cost."""
import os
import json, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
H.setup("c5")
from wingman.config import load_settings
from wingman.live import spend
from wingman.models import make_client
settings = load_settings(); L = spend.configure(settings)
assert str(L.path).startswith(str(H.SC))
SYSTEM = "You are a helpful assistant. Answer in two or three sentences."
PROMPTS = ["What does a lighthouse keeper do?", "Why is the sky blue?", "How do tides work?"]
out = {}
for name in ["u-oa-mini", "u-or-qwen", "u-or-gemini"]:
    prof = settings.profile(name); tee = H.Tee(); c = make_client(prof, transport=tee); rows = []
    for p in PROMPTS:
        b = L.total; c.complete(SYSTEM, p); ch = L.total - b
        u = tee.records[-1].get("usage") or {}
        rows.append({"ledger": ch, "real_list": H.provider_cost(prof.model, u), "usage_cost": u.get("cost"),
                     "tin": u.get("prompt_tokens"), "tout": u.get("completion_tokens")})
    out[name] = {"rows": rows, "reservation_300out_1500in": L.reserve(prof)}
out["notices"] = L.notices
json.dump(out, open(H.SC / "out" / "check5.json", "w"), indent=1)
print(json.dumps(out, indent=1))
