"""Check 1: 30 normal calls per model through make_client + the profile's prices; ledger vs provider."""
import os
import json
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..'))

H.setup("c1")
from wingman.config import load_settings  # noqa: E402
from wingman.live import spend  # noqa: E402
from wingman.models import make_client  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 30
PROFILES = sys.argv[2].split(",") if len(sys.argv) > 2 else ["t-oa-mini", "t-or-qwen", "t-or-gemini"]
settings = load_settings()
L = spend.configure(settings)
assert str(L.path).startswith(str(H.SC)), L.path
cases = [c for c in json.loads(open(REPO + "/tests/data/decide_cases.json").read())
         if c["src"] != "khang"]
SYSTEM = ("You are a desktop assistant's request classifier. Read the user's request and reply in two or three "
          "sentences: say what kind of request it is (act, answer, teach, watch) and why.")

out = {}
or_before = H.or_key_usage() if any("or" in p for p in PROFILES) else None
for name in PROFILES:
    prof = settings.profile(name)
    tee = H.Tee()
    client = make_client(prof, transport=tee)
    rows = []
    for i in range(N):
        c = cases[i % len(cases)]
        before = L.total
        try:
            client.complete(SYSTEM, c["text"])
        except H.BudgetStop as e:
            print("STOP", e)
            break
        except Exception as e:  # noqa: BLE001
            print("error", type(e).__name__, str(e)[:200])
        charged = L.total - before
        rec = tee.records[-1]
        u = rec.get("usage") or {}
        row = {"i": i, "ledger": charged, "usage_price": H.provider_cost(prof.model, u),
               "usage_cost": u.get("cost"), "tin": u.get("prompt_tokens"), "tout": u.get("completion_tokens"),
               "cached": (u.get("prompt_tokens_details") or {}).get("cached_tokens"),
               "reasoning": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
               "estimated": client.last_usage.final is not True, "id": rec.get("id")}
        rows.append(row)
    out[name] = {"rows": rows, "sent": tee.sent}
    print(name, "sent", tee.sent, "ledger", sum(r["ledger"] for r in rows))

# OpenRouter's own per-generation record (after a short wait), then the key's usage difference.
time.sleep(10)
for name, v in out.items():
    if "or" not in name:
        continue
    for r in v["rows"]:
        g = H.or_generation(r["id"]) if r["id"] else None
        r["gen_cost"] = g and g.get("total_cost")
        r["gen_provider"] = g and g.get("provider_name")
        r["gen_tout"] = g and g.get("tokens_completion")
        r["gen_native_tout"] = g and g.get("native_tokens_completion")
        r.pop("id", None)
for name, v in out.items():
    for r in v["rows"]:
        r.pop("id", None)
if or_before is not None:
    expect = sum(r["usage_cost"] or 0 for n, v in out.items() if "or" in n for r in v["rows"])
    out["or_key_usage_diff"] = H.settle_key_usage(or_before, expect)
out["ledger_total"] = L.total
out["ledger_day"] = L.today()
json.dump(out, open(H.SC / "out" / "check1.json", "w"), indent=1)
print(json.dumps({k: v for k, v in out.items() if not isinstance(v, dict)}))
