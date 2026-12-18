import sys, json, collections
sys.path.insert(0, "/private/tmp/claude-502/s/031750170331/scratchpad/hosted")
import benchlib as b

def load(f):
    try:
        return [json.loads(l) for l in open(b.D + f)]
    except FileNotFoundError:
        return []

def s(xs):
    xs = [x for x in xs if x is not None]
    if not xs:
        return "-"
    return f"{b.pct(xs,.5):.0f}/{b.pct(xs,.9):.0f} (min {min(xs):.0f}, max {max(xs):.0f}, n={len(xs)})"

rows = load("raw_timing.jsonl") + load("raw_realtime.jsonl")
g = collections.defaultdict(list)
for r in rows:
    g[(r["model"], r.get("route", "chat"), r["size"])].append(r)
summary = {}
print("model | route | size | cold first call ms | ttfb med/p90 | ttft med/p90 | done med/p90 | acc | false clicks | tin | tout | $/decision")
for k, rs in sorted(g.items()):
    cold = [r for r in rs if r.get("cold")]
    warm = [r for r in rs if not r.get("cold") and not r.get("error")]
    errs = [r for r in rs if r.get("error")]
    if not warm:
        print(k, "no successful calls", errs[:1]); continue
    acc = sum(r["correct"] for r in warm) / len(warm)
    fc = sum(1 for r in warm if r["answer"] == "click" and r["state"] != "green")
    nonG = sum(1 for r in warm if r["state"] != "green")
    miss = sum(1 for r in warm if r["state"] == "green" and r["answer"] != "click")
    cost = sum(r.get("cost", 0) for r in warm) / len(warm)
    tin = sum(r.get("tin", 0) for r in warm) / len(warm)
    tout = sum(r.get("tout", 0) for r in warm) / len(warm)
    done = [r.get("t_done") for r in warm]
    summary["|".join(map(str, k))] = dict(n=len(warm), acc=acc, false_clicks=fc, non_green=nonG, missed_green=miss,
        cost=cost, tin=tin, tout=tout, ttfb=[b.pct([r.get("ttfb") for r in warm if r.get("ttfb")], p) for p in (.5, .9)],
        ttft=[b.pct([r["ttft"] for r in warm if r.get("ttft")], p) for p in (.5, .9)],
        done=[b.pct([d for d in done if d], p) for p in (.5, .9)], min_done=min(d for d in done if d), max_done=max(d for d in done if d),
        cold=cold[0].get("t_done") if cold else None, errors=len(errs),
        other_answers=collections.Counter(r["answer"] for r in warm if r["answer"] not in ("click", "wait")).most_common(3))
    print(f"{k[0]} | {k[1]} | {k[2]} | {cold[0].get('t_done', cold[0].get('error')) if cold else '-'} | {s([r.get('ttfb') for r in warm])} | {s([r.get('ttft') for r in warm])} | {s(done)} | {acc:.2f} | {fc}/{nonG} (missed green {miss}) | {tin:.0f} | {tout:.1f} | {cost:.7f} | errs {len(errs)}")

sims = load("raw_sim.jsonl")
sg = collections.defaultdict(list)
for r in sims:
    sg[(r["model"], r["size"], r["k"], r["stagger_ms"])].append(r)
print("\nSIM model | size | k | stagger | reaction med/p90 | false-click | mean calls/trial | $/trial")
for k, rs in sorted(sg.items()):
    re = [r["reaction_ms"] for r in rs if r["reaction_ms"] is not None]
    fc = sum(r["false_click"] for r in rs)
    summary["SIM|" + "|".join(map(str, k))] = dict(n=len(rs), reaction=[b.pct(re, .5), b.pct(re, .9)], min=min(re) if re else None,
        max=max(re) if re else None, false_clicks=fc, calls=sum(r["calls"] for r in rs) / len(rs), cost=sum(r["cost"] for r in rs) / len(rs),
        no_click=sum(1 for r in rs if r["reaction_ms"] is None and not r["false_click"]))
    print(f"{k} | {s(re)} | {fc}/{len(rs)} | {sum(r['calls'] for r in rs)/len(rs):.1f} | {sum(r['cost'] for r in rs)/len(rs):.6f}")
json.dump(summary, open(b.D + "summary.json", "w"), indent=1)
print("\nspent", b.spent())
