"""Q3: is qwen/qwen4-35b-a3b still served under OpenRouter's strictest per-request no-retention setting, and do the
serving endpoints belong to the ZDR list? Text only: the fake Planner step (newpage, synthetic page).

Settings (OpenRouter provider-routing docs, read 2026-12-18): provider.data_collection "deny" + provider.zdr true.
"ZDR only" for Safety Retention endpoints is an account/guardrail setting, not a request field; it was not changed.
For each call it records only: HTTP status, whether the serving provider's name is among the ZDR-listed endpoints for
this model (from /api/v1/endpoints/zdr), a per-run index of distinct providers (no names), tokens and cost.
Nothing else from responses is kept. Spend goes to the same ledger and cap as hosted.py.
usage: routing_probe.py OUT.jsonl [--n 10] [--setting strict|none|strict_only_nonzdr]
"""
import argparse, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common2  # noqa: E402,F401  (paths)
import httpx  # noqa: E402
import hosted  # noqa: E402
from wingman import secrets  # noqa: E402
from planner_prompt import messages  # noqa: E402

M = "qwen/qwen4-35b-a3b"
SETTINGS = {"strict": {"data_collection": "deny", "zdr": True}, "none": None}
ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--n", type=int, default=10)
ap.add_argument("--setting", default="strict")
a = ap.parse_args()
h = {"Authorization": f"Bearer {secrets.get('openrouter')}"}
zdr = httpx.get("https://openrouter.ai/api/v1/endpoints/zdr", headers=h, timeout=60).json()["data"]
zdr_names = {e.get("provider_name") for e in zdr if e.get("model_id") == M}
seen = {}
for i in range(a.n):
    if hosted.spent("openrouter") >= hosted.CAP["openrouter"] - hosted.MARGIN["openrouter"]:
        raise SystemExit("budget")
    body = {"model": M, "messages": messages("newpage", 500 + i), "max_tokens": 256, "temperature": 0,
            "reasoning": {"enabled": False}, "usage": {"include": True}}
    if SETTINGS[a.setting]:
        body["provider"] = SETTINGS[a.setting]
    t0 = time.perf_counter()
    r = httpx.post(f"{hosted.BASE['openrouter']}/chat/completions", json=body, headers=h, timeout=120)
    dt = time.perf_counter() - t0
    row = dict(setting=a.setting, provider_settings=SETTINGS[a.setting], i=i, status=r.status_code, total_s=round(dt, 3))
    if r.status_code == 200:
        j = r.json()
        p = j.get("provider")
        seen.setdefault(p, len(seen))
        u = j.get("usage") or {}
        usd = float(u.get("cost") or 0)
        with open(hosted.LEDGER, "a") as f:
            f.write(json.dumps({"provider": "openrouter", "model": M, "tag": "routing_probe", "usd": usd, "t": time.time()}) + "\n")
        row.update(provider_index=seen[p], provider_in_zdr_list=p in zdr_names, usd=usd,
                   prompt_tokens=u.get("prompt_tokens"), out_tokens=u.get("completion_tokens"))
    else:
        row["error"] = secrets.redact(r.text)[:200]
    with open(a.out, "a") as f:
        f.write(json.dumps(row) + "\n")
    print(row, flush=True)
print("zdr endpoints for model:", len(zdr_names), "distinct providers served:", len(seen))
