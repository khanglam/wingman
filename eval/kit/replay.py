"""(h) Replay of recorded Planner prompts on the local Planner: does it write the check line and a usable reply?

The prompts are real ones from Wingman's run logs (~/.wingman/runs), so they hold what was on the owner's screen.
They are replayed on a LOCAL model only, never sent to a hosted one, and never copied into the repository: the
selected prompts and the replies go to a scratch folder outside it (--dir). The scripts read the run logs in child
processes; what keeps them local is the check below (the profile they use must be local). This process is also
marked as holding private inputs (privacy.py), so nothing later in it can make a hosted call.

  select    pick the prompt set from the run logs into DIR/prompts.json (round 1 of UAT: the "what app is in front"
            passes and 15 evenly spaced Calculator passes, the TextEdit run left out, prompts with a screenshot left
            out)
  variant   replay DIR/prompts.json through the real OllamaClient under one reply set-up, REPS times:
            a_prefill | b_none | c_wording | d_continue | e_prefill_hint   (appends DIR/results.jsonl; the variants
            of that folder's README, same names)
  brain     replay it once through the shipped brain (make_brain -> ClientBrain, prefill and continuation as shipped)
  table     the table of usable replies per variant from DIR/results.jsonl

Scored with protocol.lines + parse_line: check line first, action line present, complete reported, usable (check line
first, no bad line, and an action or complete). The scripts are those of eval/results/2026-12-18-uat-1-fixes/scripts,
run unchanged; they use the `qwen3-vl-fast` profile, and this wrapper refuses to start if that profile is not local.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import privacy
from .common import REPO

SCRIPTS = REPO / "eval/results/2026-12-18-uat-1-fixes/scripts"
PROFILE = "qwen3-vl-fast"
VARIANTS = ("a_prefill", "b_none", "c_wording", "d_continue", "e_prefill_hint")  # the names in replay_results.jsonl


def _check(a) -> Path:
    d = Path(a.dir).expanduser().resolve()
    if d == REPO or REPO in d.parents:
        raise SystemExit(f"{d} is inside the repository: recorded prompts must stay outside it (use a scratch folder)")
    from wingman.config import load_settings

    if not load_settings().profile(PROFILE).local:
        raise SystemExit(f"the {PROFILE} profile is not local here: recorded prompts are replayed on a local model only")
    d.mkdir(parents=True, exist_ok=True)
    privacy.mark("replays prompts from Wingman's run logs")
    return d


def _run(script: str, d: Path, *args: str) -> int:
    env = dict(os.environ, REPLAY_DIR=str(d))
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], cwd=REPO, env=env).returncode


def cmd_replay(a):
    d = _check(a)
    if a.sub == "select":
        code = _run("select.py", d)
    elif a.sub == "variant":
        code = _run("replay.py", d, a.variant, str(a.reps), *([a.ids] if a.ids else []))
    elif a.sub == "brain":
        code = _run("through_brain.py", d)
    else:
        code = _run("table.py", d, str(d / "results.jsonl"))
    if code:
        raise SystemExit(code)


def add_parser(sub):
    p = sub.add_parser("replay", help="(h) recorded Planner prompts replayed on the local Planner (local only)")
    s = p.add_subparsers(dest="sub", required=True)
    for name, text in (("select", "pick the prompt set from the run logs"),
                       ("variant", "replay under one reply set-up"),
                       ("brain", "replay through the shipped brain"),
                       ("table", "usable replies per variant")):
        q = s.add_parser(name, help=text)
        q.add_argument("--dir", required=True, help="a scratch folder outside the repository")
        if name == "variant":
            q.add_argument("variant", choices=VARIANTS)
            q.add_argument("--reps", type=int, default=2)
            q.add_argument("--ids", help="comma list of prompt ids (default: all)")
        q.set_defaults(fn=cmd_replay)
