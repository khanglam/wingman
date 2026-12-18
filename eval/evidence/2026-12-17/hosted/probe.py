"""Find working request params per model (one or a few calls each)."""
import sys, json
sys.path.insert(0, "/private/tmp/claude-502/s/031750170331/scratchpad/hosted")
import benchlib as b
from wingman import secrets

key = secrets.get("openai")
models = sys.argv[1:] or ["gpt-6-luna", "gpt-5.6-luna", "gpt-5.4-nano", "gpt-4o-mini", "gpt-4.1-mini",
                          "gpt-5.4-mini", "gpt-6.1-terra", "gpt-6-sol", "gpt-6.3-astra"]
cands = [
    {"max_tokens": 2, "reasoning_effort": "none", "temperature": 0},
    {"max_tokens": 2, "reasoning_effort": "none"},
    {"max_tokens": 2, "reasoning_effort": "minimal"},
    {"max_tokens": 2, "temperature": 0},
    {"max_tokens": 16, "reasoning_effort": "none", "temperature": 0},
    {"max_tokens": 16, "reasoning_effort": "none"},
    {"max_tokens": 16, "temperature": 0},
]
res = {}
c = b.make_client()
for m in models:
    for o in cands:
        r = b.call(c, key, m, "green", 256, o)
        print(m, o, r.get("status"), r.get("error", ""), repr(r.get("text")), r.get("tin"), r.get("tout"),
              r.get("reasoning_tokens"), round(r.get("t_done", 0)), flush=True)
        if r.get("status") == 200:
            res[m] = {"opts": o, "probe": r}
            break
json.dump(res, open(b.D + "probe_results.json", "a"), indent=1)
print("spent", b.spent())
