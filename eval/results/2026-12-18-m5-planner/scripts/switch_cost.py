"""A1: switch cost for "never both loaded, switch by task" on this Mac.

30B Planner (qwen3-vl:30b-a3b q4_K_M, Ollama, num_ctx 16384), 5 repetitions per condition:
  cold      after `ollama stop` (nothing of ours loaded), load = one /api/chat "hi" (num_predict 1): client time to
            first token and Ollama's load_duration; then the first Planner step (planner_prompt "cold" kind, 256 out)
  afterholo after Holo-3.1-4B ran in mlx-vlm (loaded, ~100 crop64 decisions, process exited), then the same
  unload    time from `ollama stop` until `ollama ps` is empty (the model was loaded and used)
Holo-3.1-4B-4bit (mlx-vlm, a fresh process each time, HF_HUB_OFFLINE=1), 5 repetitions per condition:
  cold      nothing of ours loaded
  after30b  right after the 30B was loaded, used for 3 Planner steps and stopped
  reported: process start -> imports done, load() seconds, first decision (prefix warm-up + one decision, i.e. time
            to first usable answer after load), in-process unload (del model, gc, mx.clear_cache) seconds and the
            MLX active memory before/after, process exit seconds.
The model files may still be in the macOS file cache between repetitions (purge needs sudo, not used): these are
"warm disk" loads. Memory snapshot before every load. Frame gating OFF, marks OFF (generated frames).
usage: switch_cost.py OUT.jsonl [--reps 5]
"""
import argparse, json, os, subprocess, sys, time
from common import BIG, HOLO, REACT, chat, snapshot, unload_all, writer, summ, load_avg
from planner_prompt import messages

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--reps", type=int, default=5)
a = ap.parse_args()
rec = writer(a.out)

HELPER = r'''
import time, json, os, sys, gc
t0 = float(os.environ["T0"])
sys.path.insert(0, {react!r}); os.environ["PROMPT"] = "p0"
from frames import make_frame, view, uniq
from mlx_harness import MLXDecider
import mlx.core as mx
t_imp = time.time()
d = MLXDecider({repo!r})
fr = {{s: view(make_frame(s), "crop64") for s in ("red", "green")}}
t1 = time.perf_counter()
d.decide(uniq(fr["red"]), "prefix")
first = time.perf_counter() - t1
n = int(os.environ.get("LOOP", "0"))
ms = []
for i in range(n):
    s = "green" if i % 2 else "red"
    ms.append(d.decide(uniq(fr[s]), "prefix")["total_ms"])
act = mx.get_active_memory() / 1e9
t2 = time.perf_counter()
del d; gc.collect(); mx.clear_cache()
unload = time.perf_counter() - t2
print("RESULT " + json.dumps({{"import_s": t_imp - t0, "load_s": None, "first_decision_s": first, "loop_n": n,
      "loop_med_ms": sorted(ms)[len(ms)//2] if ms else None, "active_gb_loaded": act,
      "unload_s": unload, "active_gb_after": mx.get_active_memory() / 1e9, "t_end": time.time()}}))
'''
# MLXDecider records its own load time; pass it through
HELPER = HELPER.replace('"load_s": None', '"load_s": d.load_s if False else LOAD').replace(
    "d = MLXDecider({repo!r})", "d = MLXDecider({repo!r}); LOAD = d.load_s")


def holo(loop=0):
    env = dict(os.environ, HF_HUB_OFFLINE="1", T0=repr(time.time()), LOOP=str(loop))
    code = HELPER.format(react=REACT, repo=HOLO)
    p = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    t_exit = time.time()
    line = next((l for l in p.stdout.splitlines() if l.startswith("RESULT ")), None)
    if not line:
        raise SystemExit(p.stderr[-2000:])
    r = json.loads(line[7:])
    r["exit_s"] = t_exit - r.pop("t_end")
    return r


def load_30b():
    r = chat([{"role": "user", "content": "hi"}], num_predict=1)
    step = chat(messages("cold", int(time.time())), num_predict=256)
    return dict(load_ttft_ms=r["ttft_ms"], srv_load_ms=r["srv_load_ms"], first_step_ttft_ms=step["ttft_ms"],
                first_step_total_ms=step["total_ms"], first_step_out=step["out_tokens"])


def stop_30b():
    t = time.perf_counter()
    sh_out = subprocess.run(["ollama", "stop", BIG], capture_output=True, text=True)
    cmd_s = time.perf_counter() - t
    while subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout.strip().splitlines()[1:]:
        time.sleep(0.05)
    return dict(stop_cmd_s=cmd_s, unload_s=time.perf_counter() - t)


unload_all()
rows = {"30b_cold": [], "30b_afterholo": [], "30b_unload": [], "holo_cold": [], "holo_after30b": []}
for i in range(a.reps):
    # 30B cold
    unload_all(); time.sleep(2)
    m = snapshot()
    r = load_30b(); r.update(mem_before=m, rep=i); rows["30b_cold"].append(r)
    rec(case="30b_cold", **r); print("30b_cold", {k: v for k, v in r.items() if k != "mem_before"}, flush=True)
    u = stop_30b(); rows["30b_unload"].append(u); rec(case="30b_unload", rep=i, **u); print("unload", u, flush=True)
    # Holo cold (nothing loaded)
    time.sleep(2)
    m = snapshot()
    h = holo(); h.update(mem_before=m, rep=i); rows["holo_cold"].append(h)
    rec(case="holo_cold", **h); print("holo_cold", {k: v for k, v in h.items() if k != "mem_before"}, flush=True)
    # 30B after Holo ran (~100 decisions) and exited
    holo(loop=100)
    m = snapshot()
    r = load_30b(); r.update(mem_before=m, rep=i); rows["30b_afterholo"].append(r)
    rec(case="30b_afterholo", **r); print("30b_afterholo", {k: v for k, v in r.items() if k != "mem_before"}, flush=True)
    for k in range(2):
        chat(messages("newpage", 100 + k), num_predict=256)
    u = stop_30b(); rows["30b_unload"].append(u); rec(case="30b_unload", rep=i, **u)
    # Holo right after the 30B was used and stopped
    m = snapshot()
    h = holo(); h.update(mem_before=m, rep=i); rows["holo_after30b"].append(h)
    rec(case="holo_after30b", **h); print("holo_after30b", {k: v for k, v in h.items() if k != "mem_before"}, flush=True)

summary = {}
for k, rs in rows.items():
    keys = [x for x in rs[0] if isinstance(rs[0][x], (int, float)) and x != "rep"]
    summary[k] = {x: summ([r[x] for r in rs]) for x in keys}
rec(case="summary", summary=summary, load_end=load_avg())
print(json.dumps(summary, indent=1))
