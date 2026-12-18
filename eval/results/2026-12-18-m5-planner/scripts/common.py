"""Shared helpers for the 2026-12-18 Planner measurements on the M5 (32 GB).

Memory snapshots reuse planner_fit.py's method (ollama ps, kern.memorystatus_level, vm.swapusage, vm_stat swap and
compressor counters, load average). Ollama calls go straight to /api/chat so every server timing field is kept.
Generated inputs only: no screen capture, no input events, no real page content.
"""
import base64, io, json, os, statistics as st, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "../../../.."))
REACT = os.path.join(ROOT, "eval/evidence/2026-12-17/react")
FIT = os.path.join(ROOT, "eval/results/2026-12-17-m5/scripts")
for p in (REACT, FIT, os.path.join(ROOT, "src")):
    if p not in sys.path:
        sys.path.insert(0, p)
os.environ.setdefault("PROMPT", "p0")

import requests  # noqa: E402
from planner_fit import snapshot, load_avg, sh, q  # noqa: E402,F401

URL = "http://127.0.0.1:11434"
BIG = "qwen3-vl:30b-a3b-instruct-q4_K_M"   # the qwen3-vl-fast profile's model
HOLO = "mlx-community/Holo-3.1-4B-4bit"


def unload_all(wait=True):
    """Unload every Ollama model and wait until `ollama ps` is empty. Returns seconds taken."""
    t = time.perf_counter()
    for line in sh("ollama", "ps").strip().splitlines()[1:]:
        sh("ollama", "stop", line.split()[0])
    while wait and sh("ollama", "ps").strip().splitlines()[1:]:
        time.sleep(0.05)
    return time.perf_counter() - t


def chat(messages, model=BIG, num_ctx=16384, num_predict=3, keep_alive="15m", timeout=900, **opt):
    """One streamed /api/chat call. Returns client ttft/total and Ollama's own timings (ms) and token counts."""
    body = dict(model=model, messages=messages, stream=True, think=False, keep_alive=keep_alive,
                options=dict(temperature=0, num_predict=num_predict, num_ctx=num_ctx, seed=0, **opt))
    t0 = time.perf_counter()
    ttft, text, final = None, "", {}
    with requests.post(f"{URL}/api/chat", json=body, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            j = json.loads(line)
            if j.get("error"):
                raise RuntimeError(j["error"])
            c = j.get("message", {}).get("content", "")
            if c and ttft is None:
                ttft = time.perf_counter() - t0
            text += c
            if j.get("done"):
                final = j
    t1 = time.perf_counter()
    ms = lambda k: final.get(k, 0) / 1e6  # noqa: E731
    return dict(ttft_ms=(ttft or (t1 - t0)) * 1e3, total_ms=(t1 - t0) * 1e3, text=text,
                prompt_tokens=final.get("prompt_eval_count"), out_tokens=final.get("eval_count"),
                srv_load_ms=ms("load_duration"), srv_prompt_ms=ms("prompt_eval_duration"),
                srv_eval_ms=ms("eval_duration"), srv_total_ms=ms("total_duration"))


def png_b64(img):
    b = io.BytesIO()
    img.save(b, "PNG")
    return base64.b64encode(b.getvalue()).decode()


def summ(xs):
    xs = [x for x in xs if x is not None]
    return {"med": round(st.median(xs), 1), "p90": round(q(xs, .9), 1), "min": round(min(xs), 1),
            "max": round(max(xs), 1), "n": len(xs)} if xs else None


def writer(path):
    def rec(**kw):
        with open(path, "a") as f:
            f.write(json.dumps(kw) + "\n")
    return rec
