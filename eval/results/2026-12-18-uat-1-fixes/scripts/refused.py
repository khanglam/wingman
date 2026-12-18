"""Bug 5: replay 011649's passes after the first Background-mode refusal, with and without the REFUSED line; and the
second-opinion call with and without the refused list."""
import os
RUNS = os.path.expanduser("~/.wingman/runs")  # the run logs
OUT = os.environ.get("REPLAY_DIR", ".")  # prompts.json, results.jsonl

import json, glob, sys, threading, time, re
from dataclasses import replace
sys.path.insert(0, "src")
from wingman.config import load_settings
from wingman.live.protocol import live_system_prompt, reactive_profile, lines, parse_line, Check
# The wording tried (not kept in src: it made no difference, see README).
REFUSED_BLOCK = "REFUSED IN BACKGROUND MODE (they need the user's cursor or keyboard; never propose them again): "
REFUSED_ADVICE = ("IT CANNOT DO THESE HERE (Background mode refused them: they need the user's cursor or keyboard; "
                  "never advise them): ")

from wingman.actions import Action
from wingman.models import make_client
from wingman import author

s = load_settings()
prof = replace(reactive_profile(s.profile("qwen3-vl-fast"), s.live_max_tokens), json_mode=False)
SYSTEM = live_system_prompt(True, 1000, s.live_max_batch, True, True)
PREFILL = sys.argv[1] if len(sys.argv) > 1 else '{"check":'
REPS = int(sys.argv[2]) if len(sys.argv) > 2 else 3
f = glob.glob(RUNS + '/20261218-011649*/run.jsonl')[0]
passes = [json.loads(l) for l in open(f) if '"event": "pass"' in l]
out = open(OUT + "/refused.jsonl", "a")
client = make_client(replace(prof, live_prefill=""))
for n, r in enumerate(passes, start=1):
    if n < 9:
        continue
    p = r["prompt"]
    k = p.find("\n\nFRONTMOST APP:")
    stable, volatile = p[:k], p[k + 2:]
    for variant in ("as_logged", "refused_line"):
        st = stable
        if variant == "refused_line":
            parts = st.split("\n\nADVICE (")
            st = parts[0] + "\n\n" + REFUSED_BLOCK + "press cmd+space" + ("\n\nADVICE (" + parts[1] if len(parts) > 1 else "")
        for rep in range(REPS):
            kw = {"stable": st, "prefill": PREFILL}
            if r.get("nudged"):
                kw["temperature"] = s.retry_temperature
            t0 = time.monotonic()
            text = "".join(client.stream(SYSTEM, volatile, None, threading.Event(), **kw))
            secs = time.monotonic() - t0
            items = [parse_line(l) for l in lines([text]) if l.strip()]
            acts = [i for i in items if isinstance(i, Action)]
            rec = dict(kind="brain", pass_no=n, variant=variant, rep=rep, text=text, secs=round(secs, 2),
                       cmd_space=any(a.kind == "key" and "space" in (a.keys or "") for a in acts),
                       action=bool(acts) or any(type(i).__name__ in ("Say",) for i in items))
            out.write(json.dumps(rec) + "\n"); out.flush()
            print(n, variant, rep, rec["cmd_space"], rec["action"], repr(text[-120:]), flush=True)

# The second opinion before pass 13: the request, its last check, what it tried (full outcomes), the screen.
deliberate = make_client(s.profile("qwen3-vl-fast"))
p13 = passes[12]["prompt"]
els = p13[p13.find("UI ELEMENTS:\n") + len("UI ELEMENTS:\n"):p13.find("\n\nWHAT YOU DID")]
refusal = ("not done: that needs your real cursor or keyboard (key by hid_keys, after ax_menu: no effect), and Background "
           "mode never uses them; do it another way, or say what you could not do (Drive mode can)")
history = ["[Google Chrome] Opening Calculator -> ok", "[Google Chrome] Opening Calculator -> ok",
           "Opening Calculator -> not done: you did exactly this 2 times and nothing changed; do something else, or say what is in the way",
           "asked for advice -> The user wants to open Calculator and calculate 37 × 49, but the current app is Chrome, not Calculator.",
           "[Google Chrome] Opening Launchpad -> error: Command '['open', '-g', '-a', 'Launchpad']' returned non-zero exit status 1.",
           "[Google Chrome] Opening Launchpad -> error: Command '['open', '-g', '-a', 'Launchpad']' returned non-zero exit status 1.",
           "Opening Launchpad -> not done: you did exactly this 2 times and nothing changed; do something else, or say what is in the way",
           f"[Google Chrome] Pressing cmd+space -> {refusal}", f"[Google Chrome] Pressing cmd+space -> {refusal}",
           "Pressing cmd+space -> not done: you did exactly this 2 times and nothing changed; do something else, or say what is in the way"]
for variant in ("as_logged", "refused_list"):
    for rep in range(REPS * 2):
        t0 = time.monotonic()
        class WithList:  # the refused list as a block before WHAT IT TRIED, as the tried rethink(refused=...) did
            profile = deliberate.profile

            def complete(self, system, text, *a, **k):
                text = text.replace("WHAT IT TRIED", REFUSED_ADVICE + "press cmd+space\n\nWHAT IT TRIED", 1)
                return deliberate.complete(system, text, *a, **k)

        advice = author.rethink(WithList() if variant == "refused_list" else deliberate,
                                "Open Calculator and work out 37 times 49.", els, history,
                                "Chrome is active, not Calculator", "Google Chrome")
        rec = dict(kind="rethink", variant=variant, rep=rep, advice=advice, secs=round(time.monotonic() - t0, 2),
                   cmd_space=bool(re.search(r"cmd\s*\+\s*space|spotlight|command\s*\+\s*space", advice, re.I)))
        out.write(json.dumps(rec) + "\n"); out.flush()
        print(variant, rep, rec["cmd_space"], advice[:160], flush=True)
