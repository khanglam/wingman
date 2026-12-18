"""(e) the live reaction page through the engine and (f) the first-action latency: the committed scripts, wrapped.

The scripts are run as they are (scripts/reactive_bench.py, scripts/e2e_first_action.py,
scripts/speech_first_action.py); the kit adds the machine record and writes their output into a dated result.

(e) shows a Chrome window on the real desktop (a corner stays on screen) and posts keys to that Chrome: it needs
--yes-window, and should run only when the Mac's owner agreed, ideally while away. Real page, key lane.
(f) touches nothing on the desktop (a fake app); it uses the configured local brain and triage (qwen4).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .common import REPO, Result

# Measured cost per trial of the OpenAI reactive model on the page (docs/experiments.md, Phase 2 S1): $0.00021 at
# 1 in flight, $0.00035 at 2, $0.00046 at 3. The wrapper refuses a run whose estimate (twice that) passes --max-spend.
OPENAI_PER_TRIAL = {1: 0.00021, 2: 0.00035, 3: 0.00046}


def cmd_page(a):
    if not a.yes_window:
        raise SystemExit("this test opens a Chrome window on the desktop and presses keys in it; rerun with "
                         "--yes-window once the Mac's owner has agreed")
    res = Result("page", {"script": "scripts/reactive_bench.py", "trials": a.trials, "overlap": a.overlap,
                          "gating": a.gating, "goal": a.goal, "load35b": a.load35b}, a.out, a.tag)
    res.data["spend"]["cap_usd"] = a.max_spend
    for brain in a.models.split(","):
        if brain == "openai":
            est = 2 * OPENAI_PER_TRIAL.get(a.overlap, 0.0005) * a.trials
            if est > a.max_spend:
                res.note(f"openai skipped: estimated ${est:.3f} > --max-spend {a.max_spend}")
                print(res.data["notes"][-1])
                continue
            from .providers import PROVIDERS, Refused, guard

            try:
                guard(PROVIDERS["openai"], a.allow_inspected, network=res.data["network"])
            except Refused as e:
                res.note(f"openai refused: {e}")
                print(e)
                continue
        out = Path(tempfile.mkstemp(suffix=".jsonl")[1])
        goal = a.goal if a.goal != "auto" else ("g2" if brain == "holo" else "g1")  # each model's own wording
        cmd = [sys.executable, "scripts/reactive_bench.py", "--brain", brain, "--trials", str(a.trials),
               "--overlap", str(a.overlap), "--goal", goal, "--out", str(out)]
        if a.gating:
            cmd.append("--gating")
        if a.load35b:
            cmd.append("--load35b")
        p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
        lines = [json.loads(l) for l in out.read_text().splitlines() if l.strip()] if out.exists() else []
        out.unlink(missing_ok=True)
        res.model("openai" if brain == "openai" else "mlx", {"holo": "mlx-community/Holo-3.1-4B-4bit",
                                                             "lfm": "mlx-community/LFM2.5-VL-450M-8bit",
                                                             "openai": "gpt-4.1-mini"}.get(brain, brain))
        for line in lines:
            line["brain"], line["goal"] = brain, goal
            res.row(line)
            res.data["summary"][brain] = {k: line.get(k) for k in line if not isinstance(line.get(k), (list, dict))}
        if p.returncode or not lines:
            res.note(f"{brain}: exit {p.returncode}: {p.stderr.strip()[-600:]}")
        res.checkpoint()
        print(brain, json.dumps(res.data["summary"].get(brain), default=str)[:400])
    res.save()


FIRST = re.compile(r"^(?P<s>[\d.]+|None)s\s+first=(?P<first>.*?)\s+triage=.*::\s*(?P<req>.+)$")
SPEECH = re.compile(r"^speech-end -> first action (?P<s>[\d.]+|None)s\s+first=(?P<first>.*?)\s+\[")
WHISPER = re.compile(r"^whisper (?P<name>\w+): (?P<audio>[\d.]+)s audio -> (?P<s>[\d.]+)s\s+(?P<text>.*)$")


def cmd_first_action(a):
    scripts = {"text": "scripts/e2e_first_action.py", "speech": "scripts/speech_first_action.py"}
    which = ["text", "speech"] if a.which == "both" else [a.which]
    res = Result("first-action", {"scripts": [scripts[w] for w in which], "runs": a.runs,
                                  "note": "read the last run; the first loads the model"}, a.out, a.tag)
    res.model("ollama", "configured live/triage profiles (qwen4 by default)")
    for w in which:
        for run in range(1, a.runs + 1):
            p = subprocess.run([sys.executable, scripts[w]], cwd=REPO, capture_output=True, text=True)
            for line in p.stdout.splitlines():
                for name, rx in (("first", FIRST), ("speech", SPEECH), ("whisper", WHISPER)):
                    m = rx.match(line.strip())
                    if m:
                        row = {"script": w, "run": run, "kind": name, **m.groupdict()}
                        if row.get("s") not in (None, "None"):
                            row["s"] = float(row["s"])
                        res.row(row)
            if p.returncode:
                res.note(f"{w} run {run}: exit {p.returncode}: {p.stderr.strip()[-600:]}")
        last = [r for r in res.data["rows"] if r["script"] == w and r["run"] == a.runs]
        res.data["summary"][w] = {r.get("req") or r.get("name") or r.get("first"): r.get("s") for r in last}
        print(w, res.data["summary"][w])
    res.save()


def add_parser(sub):
    p = sub.add_parser("page", help="(e) the live reaction page through the engine (shows a window: --yes-window)")
    p.add_argument("--models", default="holo,lfm", help="comma list of holo | lfm | openai")
    p.add_argument("--trials", type=int, default=20)
    p.add_argument("--overlap", type=int, default=1)
    p.add_argument("--gating", action="store_true")
    p.add_argument("--goal", default="auto", choices=["auto", "g1", "g2"],
                   help="auto (as measured): Holo g2, LFM and OpenAI g1. g1: LFM's wording; g2: Holo's wording")
    p.add_argument("--load35b", action="store_true")
    p.add_argument("--yes-window", action="store_true")
    p.add_argument("--max-spend", type=float, default=0.25)
    p.add_argument("--allow-inspected", action="append", default=[], metavar="HOST")
    p.add_argument("--out")
    p.add_argument("--tag")
    p.set_defaults(fn=cmd_page)
    p = sub.add_parser("first-action", help="(f) request/speech -> first action, fake app (no desktop)")
    p.add_argument("--which", choices=["text", "speech", "both"], default="text")
    p.add_argument("--runs", type=int, default=2)
    p.add_argument("--out")
    p.add_argument("--tag")
    p.set_defaults(fn=cmd_first_action)
