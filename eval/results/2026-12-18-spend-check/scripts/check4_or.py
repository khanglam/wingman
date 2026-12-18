import os
import json, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', '..'))
H.setup("c4-or-driver")
S = os.path.dirname(os.path.abspath(__file__))
before = H.or_key_usage()
args = sys.argv[1:]
res = []
for a in args:  # each a = "mode:profile:home"
    m, p, h = a.split(":")
    r = subprocess.run(["uv", "run", "python", f"{S}/check4_caps.py", m, p, h], capture_output=True, text=True,
                       cwd=REPO)
    res.append(json.loads(r.stdout.strip().splitlines()[-1]))
exp = sum(x["usage_cost_sum"] for x in res)
diff = H.settle_key_usage(before, exp)
print(json.dumps({"runs": res, "key_usage_diff": diff, "usage_cost_sum": exp}))
