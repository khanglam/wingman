"""Summarise reaction runs: python analyze.py results/react_*.jsonl"""
import json, sys, statistics as st, collections
rows = []
for p in sys.argv[1:]:
    for l in open(p):
        rows.append(json.loads(l))
groups = collections.OrderedDict()
for r in rows:
    s = r["summary"]
    key = (s["repo"].split("/")[-1], s["mode"], s["size"], s["gate"])
    groups.setdefault(key, []).append(r)
print(f"{'model':38s} {'mode':8s} {'size':7s} gate runs  trials  dec_med  react_med[per-run]          p90   best  worst  falseclk/redframes  green_frames>1  timeouts")
for k, rs in groups.items():
    allt = [t for r in rs for t in r["trials"]]
    rts = sorted(t["reaction_ms"] for t in allt if t.get("reaction_ms"))
    per = [round(r["summary"]["median"]) if r["summary"]["median"] else None for r in rs]
    fc = sum(t["false_click"] for t in allt)
    red = sum(t["red_calls"] for t in allt)
    extra = sum(1 for t in allt if t.get("reaction_ms") and t["calls"] - t["red_calls"] > 1)
    to = sum(1 for t in allt if t.get("timeout"))
    dec = [t["decision_ms"] for t in allt if t.get("decision_ms")]
    p90 = rts[min(len(rts) - 1, int(0.9 * len(rts)))] if rts else float("nan")
    print(f"{k[0]:38s} {k[1]:8s} {k[2]:7s} {'Y' if k[3] else '-':4s} {len(rs):4d} {len(allt):6d} {st.median(dec) if dec else float('nan'):8.1f} "
          f"{st.median(rts) if rts else float('nan'):8.1f} {str(per):18s} {p90:7.1f} {rts[0] if rts else 0:6.1f} {rts[-1] if rts else 0:6.1f} "
          f"{fc:5d}/{red:<8d} {extra:10d} {to:9d}")
