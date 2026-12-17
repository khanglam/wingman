"""Compare coder models on simulated apps: no desktop, no browser, nothing to click.

    uv run python scripts/probe_coder.py qwen3-vl qwen3-vl:30b-a3b-instruct-q4_K_M
    uv run python scripts/probe_coder.py claude --tasks tictactoe-random --seeds 1 2 3

Each name is a configured profile or else an Ollama model tag. Per model and task it writes a routine, runs it
against the simulated app (src/wingman/sims.py) and repairs it up to settings.routine_attempts times, the same
loop live mode uses. Solved means the sim's own state says so (an X win, the right row opened), never the
routine's claim. Prints one row per run: solved, attempts used, model seconds per attempt, lines of the final
program, and the last problem.
"""

from __future__ import annotations

import argparse
import time
from dataclasses import replace

from wingman.config import ModelProfile, load_settings
from wingman.develop import develop
from wingman.models import make_client
from wingman.runner import ActionRunner
from wingman.sims import SIM_TASKS, SimClock
from wingman.world import Budget, World


def coder_profile(settings, name: str) -> ModelProfile:
    profile = settings.models.get(name) or ModelProfile(name=name, provider="ollama", model=name, vision=False,
                                                        timeout=600)
    return replace(profile, json_mode=False, max_tokens=max(profile.max_tokens, 2048))


def probe(client, task_id: str, seed: int, attempts: int, log=lambda _: None) -> dict:
    task = SIM_TASKS[task_id]
    clock = SimClock()
    sim = task.make(seed, clock)
    runner = ActionRunner(sim, lambda description, reason: True, "never", None, log=lambda _: None)

    def new_world(memory):
        return World(sim, runner, pid=sim.pid, memory=memory, budget=Budget(max_actions=2000, max_seconds=3600),
                     clock=clock, sleep=clock.sleep, log=lambda _: None)

    started = time.monotonic()
    dev = develop(client, sim.request, new_world, attempts, verify=lambda: None if sim.solved() else sim.unsolved(),
                  log=log)
    code = dev.code or ""
    return {
        "task": task_id, "seed": seed, "solved": sim.solved(), "attempts": len(dev.attempts),
        "model_seconds": [round(a.model_seconds, 1) for a in dev.attempts],
        "lines": len([l for l in code.splitlines() if l.strip()]),
        "problem": "" if sim.solved() else (dev.problem or sim.unsolved()), "wall_seconds": time.monotonic() - started,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("models", nargs="+", help="profile names or Ollama model tags")
    ap.add_argument("--tasks", nargs="+", default=list(SIM_TASKS), choices=list(SIM_TASKS))
    ap.add_argument("--seeds", nargs="+", type=int, default=[1])
    ap.add_argument("--attempts", type=int, help="write + repairs per run (default: settings.routine_attempts)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print each attempt's problem as it happens")
    args = ap.parse_args()

    s = load_settings()
    attempts = args.attempts or s.routine_attempts
    rows = []
    for name in args.models:
        client = make_client(coder_profile(s, name))
        for task_id in args.tasks:
            for seed in args.seeds:
                print(f"… {name} · {task_id} · seed {seed}", flush=True)
                r = probe(client, task_id, seed, attempts, log=print if args.verbose else lambda _: None)
                rows.append((name, r))
                print(f"  {'SOLVED' if r['solved'] else 'failed'} in {r['attempts']} attempt(s), model s "
                      f"{r['model_seconds']}, {r['lines']} lines" + (f" · {r['problem']}" if r["problem"] else ""))
    print("\n| model | task | seed | solved | attempts | model s per attempt | lines | final problem |")
    print("|---|---|---|---|---|---|---|---|")
    for name, r in rows:
        secs = ", ".join(f"{x:.0f}" for x in r["model_seconds"]) or "-"
        problem = r["problem"].replace("|", "/").replace("\n", " ")[:120] or "-"
        print(f"| {name} | {r['task']} | {r['seed']} | {'yes' if r['solved'] else 'no'} | {r['attempts']} | {secs} "
              f"| {r['lines']} | {problem} |")


if __name__ == "__main__":
    main()
