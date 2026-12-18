"""Rolling context growth: python rolling_growth.py <repo> <size> <n>  -- n frames, no reset; every 10th frame green."""
import sys, json, re
from frames import make_frame, view, uniq
from mlx_harness import MLXDecider
repo, size, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
size = int(size) if size.isdigit() else size
d = MLXDecider(repo)
R, G = view(make_frame("red"), size), view(make_frame("green"), size)
d.decide(R, "logit"); d.reset_rolling()
out = []
for i in range(n):
    g = (i % 10 == 9)
    r = d.decide(uniq(G if g else R), "rolling")
    out.append((i, int(re.search(r"ctx=(\d+)", r["detail"]).group(1)), round(r["total_ms"], 1), r["action"] == ("click" if g else "wait")))
for k in range(0, n, max(1, n // 12)):
    seg = out[k:k + n // 12]
    ms = sorted(x[2] for x in seg)
    print(f"frames {k:4d}-{k+len(seg)-1:4d} ctx~{seg[0][1]:6d} median_ms={ms[len(ms)//2]:7.1f} correct={sum(x[3] for x in seg)}/{len(seg)}")
open("results/rolling_growth.jsonl", "a").write(json.dumps(dict(repo=repo, size=str(size), rows=out)) + "\n")
