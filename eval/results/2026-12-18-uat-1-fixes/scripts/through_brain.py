import os
RUNS = os.path.expanduser("~/.wingman/runs")  # the run logs
OUT = os.environ.get("REPLAY_DIR", ".")  # prompts.json, results.jsonl
import json, sys, threading, time
sys.path.insert(0, "src")
from wingman.config import load_settings
from wingman.live.protocol import live_system_prompt, reactive_profile, lines, parse_line, Check
from wingman.live.brains import make_brain
s = load_settings()
brain = make_brain(reactive_profile(s.profile("qwen3-vl-fast"), s.live_max_tokens))
SYSTEM = live_system_prompt(True, 1000, s.live_max_batch, True, True)
prompts = json.load(open(OUT + "/prompts.json"))
ok = 0; n = 0; cont = 0; secs = []
for r in prompts:
    kw = {"temperature": s.retry_temperature} if r["nudged"] else {}
    t0 = time.monotonic()
    text = "".join(brain.stream(SYSTEM, r["volatile"], None, threading.Event(), stable=r["stable"], **kw))
    secs.append(time.monotonic() - t0)
    items = [parse_line(l) for l in lines([text]) if l.strip()]
    good = bool(items) and isinstance(items[0], Check) and (len(items) > 1 or items[0].complete)
    n += 1; ok += good; cont += brain.continued
    print(r["id"], good, brain.continued, brain.client.last_usage.output_tokens, repr(text[:150]), flush=True)
import statistics
print(f"usable {ok}/{n}, continued {cont}, median {statistics.median(secs):.2f}s")
