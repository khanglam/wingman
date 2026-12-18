"""score.py RESULTS.jsonl : model accuracy (cases it was called on) and pipeline accuracy (fast path / gate / model)."""
import json, sys, statistics
from collections import Counter, defaultdict
D = "/private/tmp/claude-502/s/461034819459/scratchpad/decide/"
cases = {c["id"]: c for c in json.load(open(D + "cases.json"))}
rows = [json.loads(l) for l in open(sys.argv[1])]
def ok_kind(c, k): return k in c["kind"] if isinstance(c["kind"], list) else k == c["kind"]
def exp(c): return c["kind"] if isinstance(c["kind"], str) else "any-non-teach"
def report(name, preds):
    per = defaultdict(lambda: [0, 0]); conf = Counter(); attr = defaultdict(lambda: [0, 0]); attr_miss = []
    for i, p in preds.items():
        c = cases[i]; e = exp(c); ok = ok_kind(c, p["kind"]); per[e][0] += ok; per[e][1] += 1
        if not ok: conf[(e, p["kind"])] += 1
        if ok and p["kind"] == "act":
            for a in ("timed", "ongoing", "wait"):
                if c[a] is None: continue
                good = bool(p.get(a)) == c[a]; attr[a][0] += good; attr[a][1] += 1
                if not good: attr_miss.append(f"{a}={p.get(a)} want {c[a]} #{i} {c['text'][:60]}")
    tot = sum(v[0] for v in per.values()), sum(v[1] for v in per.values())
    print(f"== {name}: kind {tot[0]}/{tot[1]}  " + "  ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(per.items())))
    print("   attrs: " + "  ".join(f"{a} {v[0]}/{v[1]}" for a, v in attr.items()))
    for (e, g), n in conf.most_common(): print(f"   confusion {e} -> {g}: {n}")
    for (i, p) in preds.items():
        if not ok_kind(cases[i], p["kind"]): print(f"   KIND MISS #{i} want {exp(cases[i])} got {p['kind']}: {cases[i]['text'][:90]}")
    for m in attr_miss: print("   ATTR MISS", m)
    return tot
called = {r["id"]: r for r in rows if "kind" in r}
report("model alone (cases called)", called)
# subsets
t15 = {i: p for i, p in called.items() if cases[i]["src"] == "triage15"}
l24 = {i: p for i, p in called.items() if cases[i]["src"] == "long24"}
print(f"   triage15 kind+timed+wait: {sum(ok_kind(cases[i],p['kind']) and (cases[i]['timed'] is None or p['timed']==cases[i]['timed']) and (cases[i]['wait'] is None or p['wait']==cases[i]['wait']) for i,p in t15.items())}/{len(t15)}")
print(f"   long24 ongoing: {sum(p['ongoing']==cases[i]['ongoing'] and p['kind']=='act' for i,p in l24.items())}/{len(l24)}")
print(f"   told16 teach-vs-not: {sum((p['kind']=='teach')==(cases[i]['kind']=='teach') for i,p in called.items() if cases[i]['src']=='told16')}/{sum(cases[i]['src']=='told16' for i in called)}")
pipe = {}
for r in rows:
    if r["fast"]: pipe[r["id"]] = dict(kind=r["fast"][0])
    elif not r["gate"]: pipe[r["id"]] = dict(kind="act", timed=False, ongoing=False, wait=False)
    elif "kind" in r: pipe[r["id"]] = r
report("pipeline (fast path, gate, model)", pipe)
lat = sorted(r["s"] for r in rows if "s" in r)
if lat: print(f"latency n={len(lat)} median {statistics.median(lat):.2f}s p90 {lat[int(0.9*(len(lat)-1))]:.2f}s max {lat[-1]:.2f}s")
fired = [r for r in rows if not r["fast"] and r["gate"]]
print(f"fast path {sum(bool(r['fast']) for r in rows)}/{len(rows)}; gate fires {len(fired)}/{len(rows)} "
      f"(no task: {sum(1 for r in fired if not cases[r['id']]['task'])}/{sum(1 for r in rows if not r['fast'] and not cases[r['id']]['task'])}); no call {len(rows)-len(fired)}")
