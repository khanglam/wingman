"""Bug 5, through the shipped ClientBrain (prefill + continuation): does the model stop re-proposing an action Background
mode refused when (1) the refused actions are listed in the stable part, or (2) the refusal line says it first?"""
import json, glob, sys, threading, time, os
sys.path.insert(0, "src")
from wingman.config import load_settings
from wingman.live.protocol import live_system_prompt, reactive_profile, lines, parse_line, _short, RECENT_CHARS
# The wording tried (not kept in src: it made no difference, see README).
REFUSED_BLOCK = "REFUSED IN BACKGROUND MODE (they need the user's cursor or keyboard; never propose them again): "
REFUSED_ADVICE = ("IT CANNOT DO THESE HERE (Background mode refused them: they need the user's cursor or keyboard; "
                  "never advise them): ")

from wingman.actions import Action
from wingman.live.brains import make_brain
RUNS = os.path.expanduser("~/.wingman/runs"); OUT = os.environ.get("REPLAY_DIR", ".")
s = load_settings()
brain = make_brain(reactive_profile(s.profile("qwen3-vl-fast"), s.live_max_tokens))
SYSTEM = live_system_prompt(True, 1000, s.live_max_batch, True, True)
REPS = int(sys.argv[1]) if len(sys.argv) > 1 else 3
OLD = ("not done: that needs your real cursor or keyboard (key by hid_keys, after ax_menu: no effect), and Background mode "
       "never uses them; do it another way, or say what you could not do (Drive mode can)")
NEW = ("not done: Background mode never uses your real cursor or keyboard, which that needs (key by hid_keys, after "
       "ax_menu: no effect); do it another way, or say what you could not do (Drive mode can)")
f = glob.glob(RUNS + "/20261218-011649*/run.jsonl")[0]
passes = [json.loads(l) for l in open(f) if '"event": "pass"' in l]
out = open(OUT + "/refused2.jsonl", "a")
for n, r in enumerate(passes, start=1):
    if n < 9:
        continue
    p = r["prompt"]
    k = p.find("\n\nFRONTMOST APP:")
    stable, volatile = p[:k], p[k + 2:]
    for variant in ("as_logged", "refused_line", "refusal_first"):
        st, vol = stable, volatile
        if variant == "refused_line":
            parts = st.split("\n\nADVICE (")
            st = parts[0] + "\n\n" + REFUSED_BLOCK + "press cmd+space" + ("\n\nADVICE (" + parts[1] if len(parts) > 1 else "")
        if variant == "refusal_first":
            old_line = _short("[Google Chrome] Pressing cmd+space -> " + OLD, RECENT_CHARS)
            new_line = _short("[Google Chrome] Pressing cmd+space -> " + NEW, RECENT_CHARS)
            assert old_line in vol, n
            vol = vol.replace(old_line, new_line)
        for rep in range(REPS):
            kw = {"temperature": s.retry_temperature} if r.get("nudged") else {}
            t0 = time.monotonic()
            text = "".join(brain.stream(SYSTEM, vol, None, threading.Event(), stable=st, **kw))
            items = [parse_line(l) for l in lines([text]) if l.strip()]
            acts = [i for i in items if isinstance(i, Action)]
            rec = dict(pass_no=n, variant=variant, rep=rep, text=text, secs=round(time.monotonic() - t0, 2),
                       cmd_space=any(a.kind == "key" and "space" in (a.keys or "") for a in acts),
                       acted=bool(acts) or any(type(i).__name__ == "Say" for i in items))
            out.write(json.dumps(rec) + "\n"); out.flush()
            print(n, variant, rep, rec["cmd_space"], rec["acted"], repr(text[-110:]), flush=True)
