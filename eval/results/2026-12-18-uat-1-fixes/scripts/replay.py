"""Replay real Planner prompts from UAT round 1 against the local Ollama model, under several reply set-ups."""
import os
RUNS = os.path.expanduser("~/.wingman/runs")  # the run logs
OUT = os.environ.get("REPLAY_DIR", ".")  # prompts.json, results.jsonl

import json, sys, threading, time, statistics
from dataclasses import replace
sys.path.insert(0, "src")
from wingman.config import Settings, load_settings
from wingman.live.protocol import live_system_prompt, reactive_profile, lines, parse_line, Check
from wingman.actions import Action
from wingman.models import make_client

s = load_settings()
base = reactive_profile(s.profile("qwen3-vl-fast"), s.live_max_tokens)
base = replace(base, json_mode=False)  # as ClientBrain does
SYSTEM = live_system_prompt(True, 1000, s.live_max_batch, True, True)
W_LINE1 = SYSTEM.replace('First: {"check":', 'Line 1, always: {"check":')
assert W_LINE1 != SYSTEM

HINT = "\n\nReply with the check line, then on the next line the action for its next step."

def call(client, system, r, prefill, hint=False):
    temp = s.retry_temperature if r["nudged"] else None
    kw = {"stable": r["stable"], "prefill": prefill}
    if temp is not None:
        kw["temperature"] = temp
    t0 = time.monotonic()
    text = "".join(client.stream(system, r["volatile"] + (HINT if hint else ""), None, threading.Event(), **kw))
    u = client.last_usage
    return text, time.monotonic() - t0, u.finish, u.output_tokens, u.first_text_s

def score(text):
    ls = [l for l in lines([text])]
    items = [parse_line(l) for l in ls if l.strip()]
    first_check = bool(items) and isinstance(items[0], Check)
    acts = [i for i in items if isinstance(i, Action) or type(i).__name__ in ("Say", "Find", "Look", "SkillCall", "Automate")]
    bad = sum(1 for i in items if i is None or type(i).__name__ in ("Invalid", "Unknown"))
    complete = any(isinstance(i, Check) and i.complete for i in items)
    return dict(first_check=first_check, action=bool(acts), complete=complete, bad=bad,
                usable=first_check and bad == 0 and (bool(acts) or complete))

def run(variant, prompts, reps=1):
    out = []
    client = make_client(replace(base, live_prefill=""))
    for rep in range(reps):
        for r in prompts:
            system = W_LINE1 if "wording" in variant else SYSTEM
            prefill = "{\"check\":" if ("prefill" in variant or "continue" in variant or "hint" in variant) else ""
            text, secs, finish, toks, ftok = call(client, system, r, prefill, hint="hint" in variant)
            extra = None
            if "continue" in variant:
                sc = score(text)
                if sc["first_check"] and not sc["action"] and not sc["complete"]:
                    cont = text.rstrip() + '\n{"action":'
                    text2, secs2, finish2, toks2, _ = call(client, system, r, cont)
                    extra = dict(text2=text2, secs2=secs2, finish2=finish2)
                    text = cont + text2[len(cont):] if text2.startswith(cont) else cont + text2
                    secs += secs2
            rec = dict(variant=variant, rep=rep, id=r["id"], run=r["run"], nudged=r["nudged"], text=text, secs=round(secs, 3),
                       finish=finish, out_tokens=toks, first_text_s=ftok, orig_action=r["orig_action"], extra=extra, **score(text))
            out.append(rec)
            print(json.dumps({k: rec[k] for k in ("variant", "id", "first_check", "action", "complete", "usable", "secs", "finish")}), flush=True)
    return out

if __name__ == "__main__":
    prompts = json.load(open(OUT + "/prompts.json"))
    if len(sys.argv) > 3:
        ids = set(map(int, sys.argv[3].split(",")))
        prompts = [p for p in prompts if p["id"] in ids]
    variant, reps = sys.argv[1], int(sys.argv[2])
    res = run(variant, prompts, reps)
    with open(OUT + "/results.jsonl", "a") as f:
        for r in res:
            f.write(json.dumps(r) + "\n")
