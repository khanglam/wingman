"""Two processes x 5 threads on one fresh scratch ledger, started at the same instant. usage: PROFILE HOME"""
import os
import json, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..'))
H.setup("c4-par-driver")
S = os.path.dirname(os.path.abspath(__file__))
prof, home = sys.argv[1], sys.argv[2]
or_ = "or" in prof
before = H.or_key_usage() if or_ else None
(H.SC / "START").write_text(str(time.time() + 12))
ps = [subprocess.Popen(["uv", "run", "python", f"{S}/check4_caps.py", "parallel", prof, home, "5"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                       cwd=REPO) for _ in range(2)]
res = []
for p in ps:
    o, e = p.communicate()
    res.append(json.loads(o.strip().splitlines()[-1]))
rec = json.loads((H.SC / "home" / home / "spend.json").read_text())
file_total = sum(r["total"] for r in rec["runs"].values())
out = {"runs": [{k: v for k, v in r.items() if k != "refusals"} | {"refusal_caps": [x["cap"] for x in r["refusals"]],
                 "line": r["refusals"][0]["line"] if r["refusals"] else ""} for r in res],
       "file_total": file_total, "file_reserved_left": sum(r.get("reserved", 0) for r in rec["runs"].values())}
if or_:
    exp = sum(r["usage_cost_sum"] for r in res)
    out["usage_cost_sum"] = exp
    out["key_before"] = before
    reads = []
    t0 = time.time()
    while time.time() - t0 < 360:
        time.sleep(30)
        reads.append([round(time.time() - t0), H.or_key_usage() - before])
        if reads[-1][1] >= exp - 1e-9:
            break
    out["key_usage_diff_reads"] = reads
    out["key_usage_diff"] = reads[-1][1]
print(json.dumps(out))
