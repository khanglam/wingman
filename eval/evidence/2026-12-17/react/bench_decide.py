"""Per-decision latency + correctness. Usage:
  python bench_decide.py <repo> <modes,comma> <sizes,comma> <reps> <out.jsonl>
"""
import json, sys, time, statistics as st, subprocess
from frames import make_frame, view, uniq
from mlx_harness import MLXDecider

repo, modes, sizes, reps, out = sys.argv[1], sys.argv[2].split(","), sys.argv[3].split(","), int(sys.argv[4]), sys.argv[5]
sizes = [int(s) if s.isdigit() else s for s in sizes]
STATES = ["blue", "red", "green", "toosoon", "result"]
d = MLXDecider(repo)
print(f"loaded {repo} in {d.load_s:.1f}s click_ids={d.click_ids} wait_ids={d.wait_ids}", flush=True)
import mlx.core as mx
load = subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip()
with open(out, "a") as f:
    for size in sizes:
        imgs = {s: view(make_frame(s), size) for s in STATES}
        for mode in modes:
            d.prefix_cache = None
            d.reset_rolling()
            for s in STATES:  # warmup (compile shapes)
                try:
                    d.decide(imgs[s], mode)
                except Exception as e:
                    print("ERR", mode, size, repr(e)[:300], flush=True)
                    break
            else:
                rows = []
                for r in range(reps):
                    for s in STATES:
                        res = d.decide(uniq(imgs[s]), mode)
                        res.update(repo=repo, mode=mode, size=str(size), state=s, rep=r,
                                   correct=(res["action"] == ("click" if s == "green" else "wait")))
                        rows.append(res)
                        f.write(json.dumps(res) + "\n")
                    if mode == "rolling" and d.roll and d.roll["n"] > 40:
                        d.reset_rolling()
                tot = [x["total_ms"] for x in rows]
                pre = [x["pre_ms"] for x in rows]
                acc = sum(x["correct"] for x in rows) / len(rows)
                fc = sum(1 for x in rows if x["state"] != "green" and x["action"] == "click")
                miss = sum(1 for x in rows if x["state"] == "green" and x["action"] != "click")
                ex = {s: next(x["detail"] for x in rows if x["state"] == s) for s in ("red", "green")}
                print(f"{repo.split('/')[-1]:40s} {mode:9s} {str(size):8s} ntok={rows[0]['ntok']:5d} "
                      f"pre={st.median(pre):6.1f} med={st.median(tot):7.1f} min={min(tot):7.1f} max={max(tot):7.1f} "
                      f"acc={acc:.2f} falseclick={fc} miss={miss} | {ex}", flush=True)
print("peak_mem_GB", mx.get_peak_memory() / 1e9, "| load:", load)
