"""Write a routine, check it, run it, and repair it until it works or the attempts run out.

Shared by the live session (which then has the brain verify a routine that says it finished) and by
scripts/probe_coder.py (which verifies against a simulated app's own state). Every repair is given something new
to act on: the reason it stopped (with the line of its own w.fail()), the texts it looked for that never
appeared and the ones that did, what it did, its notes, and the screen now. A program that is returned unchanged
is not run again, and one that filters for texts not on the screen is sent back before it runs.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

from wingman import author, grounding
from wingman.routines import RoutineResult, run_routine
from wingman.world import Halt, World

SAME_PROGRAM = "You returned exactly the same program as before. It fails for the reason below. Change it."


@dataclass
class Attempt:
    code: str
    model_seconds: float
    result: RoutineResult | None = None  # None: it was not run
    problem: str = ""


@dataclass
class Development:
    success: bool = False
    code: str | None = None
    result: RoutineResult | None = None  # of the last run
    world: World | None = None           # the last run's world: its memory and trace
    attempts: list[Attempt] = field(default_factory=list)
    halted: bool = False                 # stopped from outside: you, or the session
    problem: str = ""                    # why it did not succeed

    @property
    def actions(self) -> int:
        return sum(a.result.actions for a in self.attempts if a.result is not None)


def same_program(a: str, b: str) -> bool:
    return re.sub(r"\s+", "", a) == re.sub(r"\s+", "", b)


def develop(coder, goal: str, new_world: Callable[[dict | None], World], attempts: int, *, code: str | None = None,
            problem: str = "", trace: list[str] | None = None, notes: list[str] | None = None, facts: str = "",
            tried: list[str] | None = None, lessons: list[str] | None = None,
            verify: Callable[[], str | None] | None = None, stop: Callable[[], bool] = lambda: False,
            log: Callable[[str], None] = lambda _: None,
            status: Callable[[str, str], None] = lambda state, detail: None) -> Development:
    """Up to `attempts` model calls. With `code` and `problem`, start by repairing that program. `verify` checks a
    routine that says it finished: None if the request is really done, else what is still wrong."""
    dev = Development(code=code)
    previous, trace, notes = code, list(trace or []), list(notes or [])
    for _ in range(attempts):
        if stop():
            dev.halted = True
            return dev
        try:
            look = new_world(None)
            screen, app = look.describe(), look.app()
        except Halt:
            dev.halted = True
            return dev
        repairing = previous is not None
        status("thinking", "fixing the routine" if repairing else "writing a routine")
        log("🤖 fixing the routine" if repairing else f"🤖 writing a routine for: {goal}")
        started = time.monotonic()
        try:
            if repairing:
                new = author.repair_routine(coder, goal, previous, problem, trace, screen, app, notes, facts)
            else:
                new = author.write_routine(coder, goal, screen, app, tried or [], lessons or [])
        except author.AuthorError as e:
            dev.attempts.append(Attempt("", time.monotonic() - started, problem=str(e)))
            problem = f"{e}. Reply with one ```python block that defines def run(w):"
            continue
        except Exception as e:  # noqa: BLE001 - a model failure ends this, not the caller
            dev.problem = f"the coder model did not answer ({e})"
            return dev
        attempt = Attempt(new, time.monotonic() - started)
        dev.attempts.append(attempt)
        if previous is not None and same_program(new, previous):
            attempt.problem = "the same program was returned again"
            problem = problem if problem.startswith(SAME_PROGRAM) else f"{SAME_PROGRAM}\n{problem}"
            continue
        previous = dev.code = new
        unfounded = grounding.precheck(new, look.seen_labels, look.seen_values, goal)
        if unfounded:
            attempt.problem = problem = ("not run, because " + "; ".join(unfounded)
                                         + ". Use only texts shown in SCREEN NOW or given in the request.")
            trace, notes, facts = [], [], ""
            log(f"⚠️  the routine was not run: {'; '.join(unfounded)}")
            continue
        if stop():
            dev.halted = True
            return dev
        status("acting", "running the routine")
        world = new_world({})
        r = run_routine(new, world)
        attempt.result, dev.result, dev.world = r, r, world
        if r.halted:
            dev.halted, dev.problem = True, r.error
            return dev
        if r.success:
            still = verify() if verify is not None else None
            if not still:
                dev.success = True
                return dev
            problem = f"the routine reported success but the request is not complete: {still}"
        else:
            problem = r.problem()
        attempt.problem = problem
        trace, notes = world.trace, world.notes
        facts = grounding.check(new, world.seen_labels, world.seen_values).report()
        log(f"⚠️  the routine failed: {problem}")
    dev.problem = problem
    return dev
