"""B5: the fake Planner step (planner_prompt.py, the same messages the local 30B got) on a hosted model, text only.

Kinds, 20 trials each after one unrecorded warm-up of the same kind:
  newpage  system + stable unchanged, the page changed (a provider cache can reuse system + stable only)
  tail     only what it did and the plan changed (a provider cache can reuse system + stable + page)
max output 256 tokens (reasoning tokens count against it on reasoning models). Reported: time to first token,
total, prompt / cached / output / reasoning tokens, cost per step, projected cost per hour at one step every 3 s
(1200 steps) and every 10 s (360 steps). No image: frame gating and marks not applicable.
usage: planner_step_hosted.py OUT.jsonl PROVIDER MODEL [--extra JSON] [--n 20]
"""
import argparse, json, os, sys
from statistics import mean

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from common import summ  # noqa: E402
from hosted import Hosted  # noqa: E402
from planner_prompt import messages  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("provider")
ap.add_argument("model")
ap.add_argument("--extra", default="{}")
ap.add_argument("--n", type=int, default=20)
a = ap.parse_args()
h = Hosted(a.provider, a.model, max_tokens=256, extra=json.loads(a.extra), tag="planner_step")


def valid_first_line(text):
    first = next((l for l in text.splitlines() if l.strip()), "")
    try:
        return "check" in json.loads(first)
    except Exception:
        return False


for kind in ("newpage", "tail"):
    h.chat(messages(kind, 999))
    rows = []
    for i in range(a.n):
        text = h.chat(messages(kind, i))
        rows.append({**h.last, "valid": valid_first_line(text), "text": text})
    usd = mean(r["usd"] for r in rows)
    s = dict(provider=a.provider, model=a.model, extra=json.loads(a.extra), kind=kind, n=a.n,
             ttft_ms=summ([r["ttft_s"] * 1e3 for r in rows]), total_ms=summ([r["total_s"] * 1e3 for r in rows]),
             prompt_tokens=summ([r["prompt_tokens"] for r in rows]), cached_tokens=summ([r["cached_tokens"] for r in rows]),
             out_tokens=summ([r["out_tokens"] for r in rows]), reasoning_tokens=summ([r["reasoning_tokens"] for r in rows]),
             usd_per_step=round(usd, 6), usd_per_hour_3s=round(usd * 1200, 3), usd_per_hour_10s=round(usd * 360, 3),
             valid_first_line=sum(r["valid"] for r in rows), usage_missing=sum(r["usage_missing"] for r in rows),
             example=rows[0]["text"][:300])
    with open(a.out, "a") as f:
        f.write(json.dumps(s) + "\n")
    print(json.dumps(s), flush=True)
