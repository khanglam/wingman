"""Item 9: what the engine would do with each reply, per continuation variant, on the 30 round-1 prompts."""
import json, sys, threading, time
from dataclasses import replace
sys.path.insert(0, "src")
from wingman.config import load_settings
from wingman.live.protocol import live_system_prompt, reactive_profile, lines, parse_line, Check, Say
from wingman.actions import Action
from wingman.live.brains import ClientBrain
from wingman.models import make_client

OUT = sys.argv[1]  # REPLAY_DIR of scripts/select.py (prompts.json); results go to measure.jsonl there
variants = {"a_none": "", "d_action": '\n{"action":', "g_open": '\n{"'}
pick = sys.argv[2].split(",") if len(sys.argv) > 2 else list(variants)
reps = int(sys.argv[3]) if len(sys.argv) > 3 else 2
s = load_settings()
base = reactive_profile(s.profile("qwen3-vl-fast"), s.live_max_tokens)
SYSTEM = live_system_prompt(True, 1000, s.live_max_batch, True, True)
prompts = json.load(open(OUT + "/prompts.json"))

def engine(text, question):
    items = [parse_line(l) for l in lines([text]) if l.strip()]
    if not items or not isinstance(items[0], Check):
        return "no_check", ""
    if items[0].complete:
        return "end_complete", items[0].text + " " + items[0].next
    acts, said, done = 0, "", None
    for it in items[1:]:
        if isinstance(it, Check):
            break
        if isinstance(it, Say):
            said = it.text
        elif isinstance(it, Action):
            if it.kind == "done":
                done = it; break
            if it.kind == "ask_user":
                return "asks", it.question or ""
            acts += 1
    if acts:
        return "act", ""
    if done is not None:
        return "end_done", done.summary or ""
    if said and "?" not in said:
        return ("end_answered" if question else "claim"), said
    return "nothing", ""

with open(OUT + "/measure.jsonl", "a") as f:
    for v in pick:
        brain = ClientBrain(make_client(replace(base, live_continue=variants[v])))
        for rep in range(reps):
            for r in prompts:
                question = r["id"] < 15
                kw = {"temperature": s.retry_temperature} if r["nudged"] else {}
                t0 = time.monotonic()
                text = "".join(brain.stream(SYSTEM, r["volatile"], None, threading.Event(), stable=r["stable"], **kw))
                secs = time.monotonic() - t0
                outcome, words = engine(text, question)
                rec = dict(variant=v, rep=rep, id=r["id"], question=question, outcome=outcome, words=words,
                           continued=brain.continued, secs=round(secs, 2), text=text)
                f.write(json.dumps(rec) + "\n"); f.flush()
                print(v, rep, r["id"], outcome, brain.continued, repr(words[:60]), flush=True)
