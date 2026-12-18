"""Timing distribution per (model, size). Usage: bench.py N model[,model...]  -> raw_timing.jsonl"""
import sys, json, time
sys.path.insert(0, "/private/tmp/claude-502/s/031750170331/scratchpad/hosted")
import benchlib as b
from wingman import secrets

key = secrets.get("openai")
N = int(sys.argv[1])
models = sys.argv[2].split(",")
sizes = [int(s) for s in (sys.argv[3].split(",") if len(sys.argv) > 3 else ["512", "256", "128"])]
OPTS = {
    "gpt-4o-mini": {"max_tokens": 2, "temperature": 0, "detail": "low"},
    "gpt-4.1-mini": {"max_tokens": 2, "temperature": 0},
    "gpt-6.3-astra": {"max_tokens": 200, "reasoning_effort": "low"},
}
DEFAULT = {"max_tokens": 16, "reasoning_effort": "none", "temperature": 0}
out = open(b.D + "raw_timing.jsonl", "a")
for m in models:
    o = OPTS.get(m, DEFAULT)
    client = b.make_client()  # fresh connection: first call is the cold one
    first = True
    for size in sizes:
        for i in range(N):
            st = b.STATES[i % 4]
            r = b.call(client, key, m, st, size, o)
            r["cold"] = first
            r["opts"] = o
            first = False
            out.write(json.dumps(r) + "\n"); out.flush()
            if r.get("error"):
                print(m, size, st, "ERR", r["error"], flush=True)
                if r.get("status") in (401, 403):
                    sys.exit("key rejected")
                time.sleep(1)
        print(m, size, "done; spent", round(sum(b.spent().values()), 5), flush=True)
    client.close()
