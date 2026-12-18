"""Planner fit on this Mac: memory and speed of a local Ollama Planner, alone and beside a Reactive Model in mlx-vlm.

Usage (from the repo root, project venv with mlx-vlm):
  uv run python eval/results/2026-12-17-m5/scripts/planner_fit.py <ollama-model> <out.jsonl> [--reactive REPO] [--n 25]

Phases, each recorded as one JSON line with a memory snapshot (ollama ps, memorystatus free %, vm.swapusage, vm_stat
swap/compressor counters, deltas since the start) and load average:
  base      nothing of ours loaded (Ollama models unloaded first)
  alone     the Ollama model loaded alone: N decisions + 5 generation-speed runs
  +idle     (with --reactive) a second process holds the Reactive Model loaded, idle: N decisions + 5 speed runs
  +active   the Reactive Model decides frames in a tight loop meanwhile: N decisions + 5 speed runs; its own latencies
Decisions mirror evidence/2026-12-17/react/ollama_bench.py: the reaction page's red/green frame, 'crop64' view,
instruction p0, one-word answer (num_predict 3), think off, temperature 0, num_ctx 16384 (Wingman's Ollama default).
Every frame is made byte-unique (frames.uniq), because Ollama caches identical images. Frame gating: OFF (every frame
is sent). Engine-drawn marks: OFF (plain frames). Generated frames only; no screen is captured, no input is posted.
"""
import argparse, json, os, re, statistics as st, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
REACT = os.path.abspath(os.path.join(HERE, "../../../evidence/2026-12-17/react"))
sys.path.insert(0, REACT)
os.environ.setdefault("PROMPT", "p0")

import requests  # noqa: E402
from frames import make_frame, view, uniq  # noqa: E402
from ollama_harness import OllamaDecider  # noqa: E402

URL = "http://127.0.0.1:11434"
NUM_CTX = 16384


def sh(*a):
    return subprocess.run(a, capture_output=True, text=True).stdout


def load_avg():
    return sh("uptime").strip().split("averages:")[-1].strip()


def vm():
    out = sh("vm_stat")
    page = int(re.search(r"page size of (\d+)", out).group(1))
    v = {k.strip().strip('"'): int(n) for k, n in re.findall(r"^([^:]+):\s+(\d+)\.", out, re.M)}
    keep = {"Swapins": "swapins", "Swapouts": "swapouts", "Pageouts": "pageouts",
            "Pages occupied by compressor": "compressor_pages", "Pages free": "free_pages"}
    r = {new: v.get(old) for old, new in keep.items()}
    r["compressor_gb"] = round(r.pop("compressor_pages") * page / 1e9, 2)
    r["free_gb"] = round(r.pop("free_pages") * page / 1e9, 2)
    return r


def snapshot():
    sw = sh("sysctl", "-n", "vm.swapusage")
    used = re.search(r"used = ([\d.]+)M", sw)
    return {"t": time.strftime("%H:%M:%S"), "load": load_avg(),
            "mem_free_pct": int(sh("sysctl", "-n", "kern.memorystatus_level").strip() or -1),
            "swap_used_gb": round(float(used.group(1)) / 1024, 2) if used else None,
            "vm": vm(), "ollama_ps": sh("ollama", "ps").strip().splitlines()[1:]}


def unload_all():
    for line in sh("ollama", "ps").strip().splitlines()[1:]:
        sh("ollama", "stop", line.split()[0])
    time.sleep(3)


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None


def decisions(d, n):
    frames = {s: view(make_frame(s), "crop64") for s in ("red", "green")}
    for s in ("red", "green"):
        d.decide(uniq(frames[s]), "gen")  # warm-up, not recorded
    rows = []
    for i in range(n):
        s = "green" if i % 2 else "red"
        r = d.decide(uniq(frames[s]), "gen")
        r["state"], r["correct"] = s, r["action"] == ("click" if s == "green" else "wait")
        rows.append(r)
    ttft = [r["ttft_ms"] for r in rows]
    tot = [r["total_ms"] for r in rows]
    return {"n": n, "ttft_med": st.median(ttft), "ttft_p90": q(ttft, .9), "total_med": st.median(tot),
            "total_p90": q(tot, .9), "srv_prompt_med": st.median(r["srv_prompt_ms"] for r in rows),
            "correct": sum(r["correct"] for r in rows), "prompt_tokens": rows[0]["ntok"],
            "example": rows[1]["detail"]}


def gen_speed(model, k=5):
    """Decode speed: a 256-token reply about a fresh frame, eval_count / eval_duration from Ollama."""
    img = view(make_frame("blue"), 512)
    import base64, io
    tps, pps = [], []
    for _ in range(k):
        b = io.BytesIO(); uniq(img).save(b, "PNG")
        body = dict(model=model, stream=False, think=False, keep_alive="15m",
                    messages=[{"role": "user", "content": "Describe this screen in detail, element by element.",
                               "images": [base64.b64encode(b.getvalue()).decode()]}],
                    options=dict(temperature=0, num_predict=256, num_ctx=NUM_CTX, seed=0))
        j = requests.post(f"{URL}/api/chat", json=body, timeout=600).json()
        tps.append(j["eval_count"] / (j["eval_duration"] / 1e9))
        pps.append(j["prompt_eval_count"] / (j["prompt_eval_duration"] / 1e9))
    return {"decode_tok_s_med": st.median(tps), "decode_tok_s_min": min(tps), "prefill_tok_s_med": st.median(pps),
            "k": k}


HELPER = r'''
import os, sys, time, json, statistics as st
sys.path.insert(0, {react!r}); os.environ["PROMPT"] = "p0"
from frames import make_frame, view, uniq
from mlx_harness import MLXDecider
import mlx.core as mx
d = MLXDecider({repo!r})
fr = {{s: view(make_frame(s), "crop64") for s in ("red", "green")}}
for s in ("red", "green"): d.decide(fr[s], "prefix")
open({ready!r}, "w").write(json.dumps({{"load_s": d.load_s, "active_gb": mx.get_active_memory() / 1e9}}))
while not os.path.exists({go!r}):
    if os.path.exists({stop!r}): break
    time.sleep(0.05)
ms = []
i = 0
while not os.path.exists({stop!r}):
    s = "green" if i % 2 else "red"; i += 1
    ms.append(d.decide(uniq(fr[s]), "prefix")["total_ms"])
xs = sorted(ms)
open({result!r}, "w").write(json.dumps({{"n": len(ms), "med": st.median(ms) if ms else None,
    "p90": xs[int(0.9 * len(xs))] if xs else None, "peak_gb": mx.get_peak_memory() / 1e9}}))
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--reactive", default="")
    ap.add_argument("--n", type=int, default=25)
    a = ap.parse_args()
    rec = lambda **kw: open(a.out, "a").write(json.dumps({"model": a.model, **kw}) + "\n")
    unload_all()
    s0 = snapshot()
    rec(phase="base", mem=s0)
    print("base", s0, flush=True)
    d = OllamaDecider(a.model, num_ctx=NUM_CTX)
    res = decisions(d, a.n)
    sp = gen_speed(a.model)
    s1 = snapshot()
    rec(phase="alone", mem=s1, decide=res, speed=sp)
    print("alone", res, sp, s1, flush=True)
    if not a.reactive:
        return
    tmp = tempfile.mkdtemp(prefix="pfit")
    files = {k: os.path.join(tmp, k) for k in ("ready", "go", "stop", "result")}
    code = HELPER.format(react=REACT, repo=a.reactive, **files)
    env = dict(os.environ, HF_HUB_OFFLINE="1")
    p = subprocess.Popen([sys.executable, "-c", code], env=env)
    while not os.path.exists(files["ready"]):
        if p.poll() is not None:
            raise SystemExit("reactive helper exited")
        time.sleep(0.5)
    helper = json.load(open(files["ready"]))
    time.sleep(2)
    res = decisions(d, a.n)
    sp = gen_speed(a.model)
    s2 = snapshot()
    rec(phase="+idle", reactive=a.reactive, helper=helper, mem=s2, decide=res, speed=sp)
    print("+idle", helper, res, sp, s2, flush=True)
    open(files["go"], "w").close()
    time.sleep(2)
    res = decisions(d, a.n)
    sp = gen_speed(a.model)
    s3 = snapshot()
    open(files["stop"], "w").close()
    p.wait(timeout=120)
    hres = json.load(open(files["result"]))
    rec(phase="+active", reactive=a.reactive, mem=s3, decide=res, speed=sp, reactive_decide=hres)
    print("+active", res, sp, hres, s3, flush=True)


if __name__ == "__main__":
    main()
