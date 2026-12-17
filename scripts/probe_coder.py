"""Compare coder models on simulated apps: no desktop, no browser, nothing to click.

    uv run python scripts/probe_coder.py qwen3-vl qwen3-vl:30b-a3b-instruct-q4_K_M
    uv run python scripts/probe_coder.py claude --tasks tictactoe-random --seeds 1 2 3

Each name is a configured profile or else an Ollama model tag. Per model and task it writes a routine, runs it
against the simulated app (src/wingman/sims.py) and repairs it up to settings.routine_attempts times, the same
loop live mode uses, with live mode's stall rules. Per run it reports three separate facts: finished (the routine
ended itself with w.done and the sim agreed), goal reached (from the sim's own state: an X win, the right row
opened), and how the last run ended (done / gave up / stalled / budget / error). Solved = finished AND goal
reached: a routine that won by luck and then hung, or never noticed its win, is not solved. Also: attempts used,
model seconds per attempt, lines of the final program, and the last problem.
"""

from __future__ import annotations

import argparse
import time
from dataclasses import replace

from wingman.config import ModelProfile, load_settings
from wingman.develop import develop, ended_as
from wingman.models import make_client
from wingman.runner import ActionRunner
from wingman.sims import SIM_TASKS, SimClock
from wingman.world import Budget, World


def coder_profile(settings, name: str) -> ModelProfile:
    profile = settings.models.get(name) or ModelProfile(name=name, provider="ollama", model=name, vision=False,
                                                        timeout=600)
    return replace(profile, json_mode=False, max_tokens=max(profile.max_tokens, 2048))


def probe(client, task_id: str, seed: int, attempts: int, log=lambda _: None, deep=None, deep_after: int = 3,
          first: str = "fast") -> dict:
    task = SIM_TASKS[task_id]
    clock = SimClock()
    sim = task.make(seed, clock)
    runner = ActionRunner(sim, lambda description, reason: True, "never", None, log=lambda _: None)

    def new_world(memory):
        # Live mode's stall rules (8 actions or 20 s with nothing changing) and a 10-minute valve, in sim time: a
        # program that hangs shows up as stalled, not as a silent pass.
        return World(sim, runner, pid=sim.pid, memory=memory, budget=Budget(max_actions=2000, max_seconds=600),
                     clock=clock, sleep=clock.sleep, log=lambda _: None, pixels=sim if hasattr(sim, "grab") else None)

    started = time.monotonic()
    dev = develop(client, sim.request, new_world, attempts, verify=lambda: None if sim.solved() else sim.unsolved(),
                  log=log, deep=deep, deep_after=deep_after, coder_first=first)
    code = dev.code or ""
    finished, reached = dev.success, sim.solved()
    return {
        "task": task_id, "seed": seed, "finished": finished, "goal_reached": reached,
        "ended": ended_as(dev.result), "solved": finished and reached, "attempts": len(dev.attempts),
        "model_seconds": [round(a.model_seconds, 1) for a in dev.attempts],
        "coders": [a.coder for a in dev.attempts],
        "lines": len([l for l in code.splitlines() if l.strip()]),
        "problem": "" if finished and reached else (dev.problem or sim.unsolved()),
        "wall_seconds": time.monotonic() - started,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("models", nargs="+", help="profile names or Ollama model tags")
    ap.add_argument("--tasks", nargs="+", default=list(SIM_TASKS), choices=list(SIM_TASKS))
    ap.add_argument("--seeds", nargs="+", type=int, default=[1])
    ap.add_argument("--attempts", type=int, help="write + repairs per run (default: settings.routine_attempts)")
    ap.add_argument("--deep", help='the deep coder (default: settings.coder_deep_model; "" = none)')
    ap.add_argument("--deep-after", type=int, help="failed fast attempts before a deep one (default: the settings)")
    ap.add_argument("--first", choices=("deep", "fast"), help="who writes the first program (default: the settings)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print each attempt's problem as it happens")
    args = ap.parse_args()

    s = load_settings()
    attempts = args.attempts or s.routine_attempts
    deep_name = s.coder_deep_model if args.deep is None else args.deep
    deep = make_client(coder_profile(s, deep_name)) if deep_name else None
    deep_after = s.coder_deep_after if args.deep_after is None else args.deep_after
    first = args.first or s.coder_first
    rows = []
    for name in args.models:
        client = make_client(coder_profile(s, name))
        for task_id in args.tasks:
            for seed in args.seeds:
                print(f"… {name} · {task_id} · seed {seed}", flush=True)
                r = probe(client, task_id, seed, attempts, log=print if args.verbose else lambda _: None, deep=deep,
                          deep_after=deep_after, first=first)
                rows.append((name, r))
                print(f"  {'SOLVED' if r['solved'] else 'not solved'}: finished={r['finished']} "
                      f"goal={r['goal_reached']} ended={r['ended']} in {r['attempts']} attempt(s) "
                      f"({' '.join(r['coders'])}), model s {r['model_seconds']}, {r['lines']} lines"
                      + (f" · {r['problem']}" if r["problem"] else ""))
    print("\n| model | task | seed | solved | finished | goal reached | ended | attempts | model s per attempt "
          "| lines | final problem |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    yes = lambda b: "yes" if b else "no"
    for name, r in rows:
        secs = ", ".join(f"{x:.0f}" for x in r["model_seconds"]) or "-"
        problem = r["problem"].replace("|", "/").replace("\n", " ")[:120] or "-"
        print(f"| {name} | {r['task']} | {r['seed']} | {yes(r['solved'])} | {yes(r['finished'])} "
              f"| {yes(r['goal_reached'])} | {r['ended']} | {r['attempts']} | {secs} | {r['lines']} | {problem} |")


if __name__ == "__main__":
    main()
