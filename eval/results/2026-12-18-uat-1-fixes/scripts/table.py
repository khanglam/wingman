import os
RUNS = os.path.expanduser("~/.wingman/runs")  # the run logs
OUT = os.environ.get("REPLAY_DIR", ".")  # prompts.json, results.jsonl
import json,statistics,sys,collections
f=sys.argv[1] if len(sys.argv)>1 else OUT + '/results.jsonl'
rows=[json.loads(l) for l in open(f)]
by=collections.defaultdict(list)
for r in rows: by[r['variant']].append(r)
print("| Variant | Replies | Check line first | Action line present | Complete reported | Usable | Usable where the original was check-only | Median s | p90 s |")
print("|---|---|---|---|---|---|---|---|---|")
for v,rs in by.items():
    n=len(rs); secs=sorted(r['secs'] for r in rs)
    co=[r for r in rs if not r['orig_action']]
    print(f"| {v} | {n} | {sum(r['first_check'] for r in rs)}/{n} | {sum(r['action'] for r in rs)}/{n} | {sum(r['complete'] for r in rs)}/{n} | {sum(r['usable'] for r in rs)}/{n} | {sum(r['usable'] for r in co)}/{len(co)} | {statistics.median(secs):.2f} | {secs[int(0.9*(n-1))]:.2f} |")
