"""Score Wickvale runs from the page's own reports. Usage: grade_vale.py REPORTS.jsonl [SECONDS] [RUN_REGEX]"""

import collections, json, re, statistics, sys

only = re.compile(sys.argv[3] if len(sys.argv) > 3 else ".")

limit = float(sys.argv[2]) * 1000 if len(sys.argv) > 2 else 90_000
runs = collections.defaultdict(list)
for line in open(sys.argv[1]):
    try:
        r = json.loads(line)
    except ValueError:
        continue
    runs[r.get("run", "")].append(r)
by_version = collections.defaultdict(list)
for run, reps in sorted(runs.items()):
    if not only.search(run):
        continue
    start = next((r for r in reps if r["type"] == "start"), None)
    if not start:
        continue
    t0 = start["payload"]["t"]
    inside = [r for r in reps if r["type"] in ("kill", "hit", "death") and r["payload"]["t"] - t0 <= limit]
    c = collections.Counter(r["type"] for r in inside)
    played = max((r["payload"].get("t", 0) for r in reps if isinstance(r.get("payload"), dict)), default=t0) - t0
    kills = [r["payload"]["t"] - t0 for r in inside if r["type"] == "kill"]
    last = f"{max(kills)/1000:5.1f} s" if kills else "   -   "
    print(f"{run:14} kills {c['kill']:2}  hits {c['hit']:2}  deaths {c['death']}  last kill {last}  played {played/1000:5.1f} s")
    by_version[run.split("-")[0]].append((c["death"], c["kill"], c["hit"]))
for v, rs in by_version.items():
    med = lambda i: statistics.median(r[i] for r in rs)
    print(f"{v}: kills {sorted(r[1] for r in rs)} median {med(1)}  hits median {med(2)}  deaths total {sum(r[0] for r in rs)}")
