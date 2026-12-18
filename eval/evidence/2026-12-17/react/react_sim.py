"""Real-time reaction-test simulation with the model in the loop (no real screen).

The frame source is a clock: the box is RED until a random switch time, then GREEN.
Loop: grab the current frame -> model decides -> if 'click', trial ends.
reaction_ms = (time the click decision is complete - switch time) + CAPTURE_MS + CLICK_MS.
A 'click' before the switch is a false click ("Too soon!"), trial counted as failed.

Usage: python react_sim.py <repo> <mode> <size> <trials> <out.jsonl> [gate] [delay_lo delay_hi]
  gate = 'gate' -> frame-difference gate: the model is only asked when the frame changed vs the
         last frame the model saw (engine decides WHEN to look; the model decides WHAT to do).
"""
import json, os, sys, time, random, statistics as st, subprocess
import numpy as np
from frames import make_frame, view, uniq
import os
if os.environ.get("BACKEND") == "ollama":
    from ollama_harness import OllamaDecider as MLXDecider
else:
    from mlx_harness import MLXDecider

CAPTURE_MS, CLICK_MS = 15.0, 10.0
repo, mode, size, trials, out = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
gate = len(sys.argv) > 6 and sys.argv[6] == "gate"
lo, hi = (float(sys.argv[7]), float(sys.argv[8])) if len(sys.argv) > 8 else (2.0, 5.0)
size = int(size) if size.isdigit() else size
red, green = view(make_frame("red"), size), view(make_frame("green"), size)
red_np, green_np = np.asarray(red), np.asarray(green)
# pre-rendered pools of byte-unique variants (noise cost kept out of the timed loop)
NPOOL = int(os.environ.get("NPOOL", "64"))  # Ollama caches repeated images: use a pool larger than #frames
POOL = {True: [uniq(green) for _ in range(NPOOL)], False: [uniq(red) for _ in range(NPOOL)]}
_pi = [0]


def nxt(g):
    _pi[0] += 1
    return POOL[g][_pi[0] % NPOOL]

d = MLXDecider(repo)
for _ in range(3):  # warm-up
    d.decide(red, mode); d.decide(green, mode)
d.reset_rolling(); d.prefix_cache = None
rnd = random.Random(1234)
ps = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout.strip().splitlines()[1:]
load0 = subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip().split("averages:")[-1]
results = []
for t in range(trials):
    delay = rnd.uniform(lo, hi)
    t_start = time.perf_counter()
    t_switch = t_start + delay
    calls, red_calls, last_seen = 0, 0, None
    while True:
        now = time.perf_counter()
        is_green = now >= t_switch
        frame_np = green_np if is_green else red_np
        if gate and last_seen is not None and np.array_equal(frame_np, last_seen):
            time.sleep(0.001)  # nothing changed: do not ask the model
            continue
        last_seen = frame_np
        res = d.decide(nxt(is_green), mode)
        calls += 1
        red_calls += (not is_green)
        t_done = time.perf_counter()
        if mode == "rolling" and d.roll and d.roll["n"] >= 40:
            d.reset_rolling()
        if res["action"] == "click":
            if t_done < t_switch or not is_green:
                r = dict(trial=t, false_click=True, reaction_ms=None)
            else:
                r = dict(trial=t, false_click=False,
                         reaction_ms=(t_done - t_switch) * 1e3 + CAPTURE_MS + CLICK_MS,
                         decision_ms=res["total_ms"])
            break
        if now - t_switch > 5.0:
            r = dict(trial=t, false_click=False, reaction_ms=None, timeout=True)
            break
    r.update(repo=repo, mode=mode, size=str(size), gate=gate, calls=calls, red_calls=red_calls, delay=delay)
    results.append(r)
    d.reset_rolling()
rts = sorted(x["reaction_ms"] for x in results if x.get("reaction_ms"))
fc = sum(x["false_click"] for x in results)
to = sum(1 for x in results if x.get("timeout"))
redc = sum(x["red_calls"] for x in results)
dec = [x["decision_ms"] for x in results if x.get("decision_ms")]
summ = dict(npool=NPOOL, repo=repo, mode=mode, size=str(size), gate=gate, trials=trials, delay=[lo, hi],
            median=st.median(rts) if rts else None,
            p90=rts[min(len(rts) - 1, int(0.9 * len(rts)))] if rts else None,
            best=rts[0] if rts else None, worst=rts[-1] if rts else None,
            false_clicks=fc, red_frames_judged=redc, timeouts=to,
            decision_median=st.median(dec) if dec else None,
            load_before=load0.strip(), load_after=subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip().split("averages:")[-1].strip(),
            ollama=ps, when=time.strftime("%H:%M:%S"))
with open(out, "a") as f:
    f.write(json.dumps(dict(summary=summ, trials=results)) + "\n")
print(json.dumps({k: (round(v, 1) if isinstance(v, float) else v) for k, v in summ.items() if k != "ollama"}), flush=True)
