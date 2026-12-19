"""Run the golden set of real scenarios and write one table: pass, seconds, hosted calls, cost per scenario.

It drives the real desktop (and, for the reaction test, the real cursor). Tell Khang before running it.

    uv run python eval/golden.py LABEL              # every scenario, results in eval/results/LABEL/
    uv run python eval/golden.py LABEL calc wiki    # only these scenarios
    uv run python eval/golden.py --list

Models are pinned: every run gets --config results/2026-12-18-baseline/config.toml, and it stops if Settings
(~/.wingman/prefs.json, applied on top of any config) differ from the snapshot there, spend caps excepted.

Each scenario's numbers come from the run folders Wingman writes during it (~/.wingman/runs/*/run.jsonl):
the outcome from e:task_end, hosted calls from e:call with cloud true, cost from the last e:budget task_cost, and
the rules column from the rules that acted (e:rule_fired by name, plus the records rules wrote before it existed:
same_actions, stale_target, plan_check that fired, reactive_drop:<reason>, a pass that was nudged or continued).
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

RUNS = Path.home() / ".wingman" / "runs"
OUT = Path(__file__).parent / "results"
PIN = OUT / "2026-12-18-baseline"  # the same models before and after: config.toml passed as --config, Settings checked
CONFIG = ["--config", str(PIN / "config.toml")]


def settings_drift() -> list[str]:
    """Settings (prefs.json) apply on top of any config file, so a change there would leak into one side."""
    def load(path: Path) -> dict:
        d = json.loads(path.read_text()) if path.exists() else {}
        return {k: v for k, v in d.items() if not k.startswith("spend_")}
    pinned, live = load(PIN / "prefs.json"), load(Path.home() / ".wingman" / "prefs.json")
    return sorted(k for k in pinned.keys() | live.keys() if pinned.get(k) != live.get(k))


def textedit_text() -> str:
    r = subprocess.run(["osascript", "-e", 'tell application "TextEdit" to get text of front document'],
                       capture_output=True, text=True)
    return r.stdout.strip()


def three_lines(_: str) -> bool:
    lines = [ln.strip().lower() for ln in textedit_text().splitlines() if ln.strip()]
    return lines[-3:] == ["milk", "eggs", "bread"]


def signed_note(_: str) -> bool:
    lines = [ln.strip().lower() for ln in textedit_text().splitlines() if ln.strip()]
    return bool(lines) and lines[-1].rstrip(".") == "written by wingman" and any("bread" in ln for ln in lines)


@dataclass
class Scenario:
    key: str
    argv: list[str]
    timeout: float = 300
    check: Callable[[str], bool] | None = None  # extra check on the final message; Wingman's own outcome otherwise


def wm(goal: str, *flags: str) -> list[str]:
    return ["uv", "run", "wingman", "run", *CONFIG, *flags, goal]


CALC = "Open Calculator and work out 128 plus 256."
SCENARIOS = [
    Scenario("calc", wm(CALC), check=lambda msg: "384" in msg),
    Scenario("calc-replay", wm(CALC), check=lambda msg: "384" in msg),
    Scenario("note", wm("Open TextEdit and write a three-line note: milk, eggs, bread, each on its own line."),
             check=three_lines),
    Scenario("remember", wm("Remember this: whenever you write a note in TextEdit, end it with a last line that says: "
                            "written by Wingman")),
    Scenario("note-signed", wm("Open TextEdit and write a note that says buy bread."), check=signed_note),
    Scenario("front", wm("What app is in front and what does its window say?")),
    Scenario("wiki", wm("On Wikipedia, search for 'reaction time' and tell me the first sentence of the article.")),
    Scenario("form", wm("Fill in the form at httpbin.org/forms/post with any pizza order and submit it.")),
    Scenario("reaction", wm("Do the reaction time test on humanbenchmark.com/tests/reactiontime five times and tell me "
                            "the average.", "--brain", "fast", "--reactive-model", "holo"), timeout=150,
             check=lambda msg: "ms" in msg.lower()),
    Scenario("vale-1", ["uv", "run", "wingman", "bench", "vale", "--repeats", "1", *CONFIG], timeout=320),
    Scenario("vale-2", ["uv", "run", "wingman", "bench", "vale", "--repeats", "1", *CONFIG], timeout=320),
]


@dataclass
class Row:
    key: str
    passed: bool = False
    seconds: float = 0.0
    calls: int = 0
    cost: float = 0.0
    outcome: str = ""
    message: str = ""
    runs: list[str] = field(default_factory=list)
    rules: dict[str, int] = field(default_factory=dict)  # rule name -> times it acted in the scenario's runs


def rule_name(e: dict) -> str:
    """The rule an event of run.jsonl records acting ("" if it is not one)."""
    kind = e.get("event")
    if kind == "e:rule_fired":
        return str(e.get("name", ""))
    if kind == "reactive_drop":
        return f"reactive_drop:{e.get('reason', '')}"
    if kind in ("same_actions", "stale_target") or (kind == "plan_check" and e.get("fired")):
        return kind
    if kind == "pass":
        return "nudge" if e.get("nudged") else "continue" if e.get("continued") else ""
    return ""


def read_run(folder: Path, row: Row) -> None:
    cost = 0.0
    for line in (folder / "run.jsonl").read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = e.get("event")
        if name := rule_name(e):
            row.rules[name] = row.rules.get(name, 0) + 1
        if kind == "e:call" and e.get("cloud"):
            row.calls += 1
        elif kind == "e:budget":
            cost = e.get("task_cost") or cost
        elif kind == "e:task_end":
            row.outcome = e.get("outcome", "")
            row.message = e.get("result", "")
    row.cost += cost


def run(s: Scenario, label: str) -> Row:
    before = set(RUNS.iterdir()) if RUNS.exists() else set()
    t0 = time.monotonic()
    proc = subprocess.Popen(s.argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True)  # its own process group, so a timeout stops Wingman too
    try:
        out, code = proc.communicate(timeout=s.timeout)[0], proc.returncode
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGINT)
        try:
            out = proc.communicate(timeout=15)[0]
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out = proc.communicate()[0]
        code = None
    row = Row(s.key, seconds=round(time.monotonic() - t0, 1))
    for folder in sorted(p for p in set(RUNS.iterdir()) - before if (p / "run.jsonl").exists()):
        read_run(folder, row)
        row.runs.append(folder.name)
    if s.key.startswith("vale"):
        row.passed = code == 0 and bench_won()
        row.outcome = "win" if row.passed else (row.outcome or "lost")
    else:
        row.passed = code == 0 and row.outcome == "done"
    if code is None:
        row.outcome = "timeout"
    if row.passed and s.check:
        row.passed = s.check(row.message)
    (OUT / label / "logs").mkdir(parents=True, exist_ok=True)
    (OUT / label / "logs" / f"{s.key}.txt").write_text(out)
    return row


def bench_won() -> bool:
    results = Path.home() / ".wingman" / "bench" / "results.jsonl"
    return results.exists() and bool(json.loads(results.read_text().splitlines()[-1]).get("success"))


def table(rows: list[Row]) -> str:
    lines = ["| scenario | pass | seconds | hosted calls | cost $ | outcome | rules |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        said = ", ".join(f"{k} x{v}" for k, v in sorted(r.rules.items()))
        lines.append(f"| {r.key} | {'yes' if r.passed else 'no'} | {r.seconds} | {r.calls} | {r.cost:.2f} | "
                     f"{r.outcome} | {said} |")
    lines.append(f"| total | {sum(r.passed for r in rows)}/{len(rows)} | {sum(r.seconds for r in rows):.0f} | "
                 f"{sum(r.calls for r in rows)} | {sum(r.cost for r in rows):.2f} | | "
                 f"{sum(sum(r.rules.values()) for r in rows)} |")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if not argv or argv[0] == "--list":
        print("\n".join(f"{s.key}: {' '.join(s.argv)}" for s in SCENARIOS))
        return 0
    label, only = argv[0], set(argv[1:])
    if drift := settings_drift():
        print(f"Settings differ from the pinned snapshot ({', '.join(drift)}): not a like-for-like run.")
        return 1
    rows = []
    for s in SCENARIOS:
        if only and s.key not in only:
            continue
        print(f"-> {s.key}", flush=True)
        rows.append(run(s, label))
        print(table(rows[-1:]).splitlines()[-2], flush=True)
    folder = OUT / label
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "golden.jsonl").open("a") as f:
        for r in rows:
            f.write(json.dumps(r.__dict__) + "\n")
    (folder / "golden.md").write_text(table(rows) + "\n")
    print(table(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
