"""A2: does the 30B Planner stop swapping beside Holo with a smaller context (num_ctx 16384 / 8192 / 4096)?

Same method as 2026-12-17-m5/scripts/planner_fit.py (its decisions(), gen_speed(), Holo helper and snapshot()), but
every phase starts from a clean state instead of being chained: all Ollama models unloaded, the Holo helper (if
any) started fresh, 5 s settle, memory noted, then the 30B is loaded at the phase's num_ctx.
Phases per num_ctx:
  alone    the 30B alone
  +idle    a Holo-3.1-4B process holds its model loaded, idle (started before the 30B loads)
  +active  Holo decides crop64 frames in a tight loop the whole phase (started before the 30B loads)
In each phase: 25 one-word decisions (crop64, byte-unique), 10 Planner steps (planner_prompt "newpage", 256 out),
5 decode-speed runs. A sampler thread reads swap used, free %, swapouts every 2 s; reported: before/after/peak and
pages swapped out during the phase (vm_stat Swapouts delta x 16 KB). macOS does not give swap back after an unload,
so absolute swap used carries over between phases; the per-phase deltas are the comparable number. Gating OFF, marks OFF.
usage: ctx_fit.py OUT.jsonl [--ctx 16384,8192,4096] [--phases alone,+idle,+active]
"""
import argparse, json, os, subprocess, sys, tempfile, threading, time
from common import BIG, HOLO, REACT, chat, snapshot, unload_all, writer, summ, load_avg
import planner_fit as pf
from ollama_harness import OllamaDecider
from planner_prompt import messages

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--ctx", default="16384,8192,4096")
ap.add_argument("--phases", default="alone,+idle,+active")
ap.add_argument("--n", type=int, default=25)
a = ap.parse_args()
rec = writer(a.out)
PAGE = 16384


class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop, self.peak_swap, self.min_free = threading.Event(), 0.0, 100

    def run(self):
        while not self.stop.is_set():
            s = snapshot()
            self.peak_swap = max(self.peak_swap, s["swap_used_gb"] or 0)
            self.min_free = min(self.min_free, s["mem_free_pct"])
            self.stop.wait(2)


def start_holo(active):
    tmp = tempfile.mkdtemp(prefix="ctxfit")
    files = {k: os.path.join(tmp, k) for k in ("ready", "go", "stop", "result")}
    p = subprocess.Popen([sys.executable, "-c", pf.HELPER.format(react=REACT, repo=HOLO, **files)],
                         env=dict(os.environ, HF_HUB_OFFLINE="1"))
    while not os.path.exists(files["ready"]):
        if p.poll() is not None:
            raise SystemExit("holo helper exited")
        time.sleep(0.3)
    if active:
        open(files["go"], "w").close()
    return p, files


def steps(ctx, k=10):
    rs = [chat(messages("newpage", 200 + i), num_ctx=ctx, num_predict=256) for i in range(k)]
    return dict(ttft_ms=summ([r["ttft_ms"] for r in rs]), total_ms=summ([r["total_ms"] for r in rs]),
                prompt_tokens=rs[0]["prompt_tokens"])


for ctx in [int(c) for c in a.ctx.split(",")]:
    pf.NUM_CTX = ctx
    for phase in a.phases.split(","):
        unload_all()
        holo = start_holo(phase == "+active") if phase != "alone" else None
        time.sleep(5)
        s0 = snapshot()
        sam = Sampler(); sam.start()
        t = time.perf_counter()
        load = chat([{"role": "user", "content": "hi"}], num_ctx=ctx, num_predict=1)
        d = OllamaDecider(BIG, num_ctx=ctx)
        dec = pf.decisions(d, a.n)
        st_ = steps(ctx)
        sp = pf.gen_speed(BIG)
        s1 = snapshot()
        sam.stop.set(); sam.join()
        hres = None
        if holo:
            p, files = holo
            open(files["stop"], "w").close()
            p.wait(timeout=120)
            hres = json.load(open(files["result"])) if os.path.exists(files["result"]) else None
        row = dict(num_ctx=ctx, phase=phase, seconds=round(time.perf_counter() - t), load_ttft_ms=load["ttft_ms"],
                   mem_before=s0, mem_after=s1, peak_swap_gb=sam.peak_swap, min_free_pct=sam.min_free,
                   swapped_out_gb=round((s1["vm"]["swapouts"] - s0["vm"]["swapouts"]) * PAGE / 1e9, 2),
                   swapped_in_gb=round((s1["vm"]["swapins"] - s0["vm"]["swapins"]) * PAGE / 1e9, 2),
                   decide=dec, step=st_, speed=sp, reactive_decide=hres)
        rec(**row)
        print(json.dumps({k: v for k, v in row.items() if k not in ("mem_before", "mem_after")}), flush=True)
unload_all()
