"""Robustness: python robust.py <repo> <mode> <size> <out.jsonl>  (BACKEND=ollama for Ollama)
200 red frames in a row + perturbed red/green frames (colour jitter, box shift, occluding popup, JPEG q=20)."""
import json, os, sys, time, random, subprocess
from frames import make_frame, view, uniq, jpeg
if os.environ.get("BACKEND") == "ollama":
    from ollama_harness import OllamaDecider as D
else:
    from mlx_harness import MLXDecider as D
repo, mode, size, out = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
size = int(size) if size.isdigit() else size
d = D(repo)
rnd = random.Random(7)
d.decide(view(make_frame("red"), size), mode); d.decide(view(make_frame("green"), size), mode)
cases = [("red200", "red", lambda: uniq(view(make_frame("red"), size)))] * 200
for st_ in ("red", "green"):
    cases += [(f"jitter_{st_}", st_, (lambda s=st_: view(make_frame(s, color_jitter=30, seed=rnd.random()), size)))] * 20
    cases += [(f"shift_{st_}", st_, (lambda s=st_: view(make_frame(s, box_shift=(rnd.randint(-60, 60), rnd.randint(-60, 60))), size)))] * 10
    cases += [(f"occluded_{st_}", st_, (lambda s=st_: uniq(view(make_frame(s, occlude=True), size))))] * 10
    cases += [(f"jpeg20_{st_}", st_, (lambda s=st_: jpeg(uniq(view(make_frame(s), size)), 20)))] * 20
agg = {}
t0 = time.time()
for name, st_, fn in cases:
    img = fn()
    r = d.decide(img, mode)
    if mode == "rolling" and getattr(d, "roll", None) and d.roll.get("n", 0) >= 40:
        d.reset_rolling()
    a = agg.setdefault(name, [0, 0, []])
    a[0] += 1
    a[1] += (r["action"] == ("click" if st_ == "green" else "wait"))
    a[2].append(r["total_ms"])
summ = {k: dict(n=v[0], correct=v[1], wrong=v[0] - v[1], med_ms=sorted(v[2])[len(v[2]) // 2]) for k, v in agg.items()}
line = dict(repo=repo, mode=mode, size=str(size), prompt=os.environ.get("PROMPT"), results=summ,
            load=subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip().split("averages:")[-1].strip())
open(out, "a").write(json.dumps(line) + "\n")
print(repo, mode, size, os.environ.get("PROMPT"), " ".join(f"{k}:{v['wrong']}/{v['n']}" for k, v in summ.items()), f"({time.time()-t0:.0f}s)", flush=True)
