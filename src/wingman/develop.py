"""Write a routine, check it, run it, and repair it until it works or the attempts run out.

Shared by the live session (which then has the brain verify a routine that says it finished) and by
scripts/probe_coder.py (which verifies against a simulated app's own state). Every repair is given something new
to act on: the reason it stopped (with the line of its own w.fail()), the texts it looked for that never
appeared and the ones that did, what it did, its notes, and the screen now. A program that is returned unchanged
is not run again, and one that filters for texts not on the screen is sent back before it runs.
"""

from __future__ import annotations

import inspect
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from wingman import author, grounding
from wingman.live.timeline import thought_line
from wingman.models import thinking_of, was_cut_off
from wingman.routines import RoutineResult, drop_provided_imports, run_routine
from wingman.skills import NOTHING_DONE
from wingman.world import Halt, World

SAME_PROGRAM = "You returned exactly the same program as before. It fails for the reason below. Change it."
BLIND_ROUNDS = 20  # a colour searched for this many times without one match was not what the program steered by
EARLY_SECONDS = 3.0  # a run that claims success this soon and is not confirmed stopped while things were going on
TOO_EARLY = "the task is still in progress on screen; your program stopped too early"
REPEATS = "not run: it repeats the search that found nothing: "
CUT_OFF = ("your reply was cut off at the token limit before the program was complete; write a shorter program "
           "(under 60 lines)")


def ended_as(r: RoutineResult | None) -> str:
    """How a run ended, in one word or two: done, gave up, stalled, budget, stopped, error, not run."""
    return "not run" if r is None else r.ended


@dataclass
class Attempt:
    code: str
    model_seconds: float
    result: RoutineResult | None = None  # None: it was not run
    problem: str = ""
    usage: dict = field(default_factory=dict)  # the coder call's finish, tokens and seconds, as its client reports
    coder: str = "fast"  # which coder wrote it: "fast" or "deep"
    dropped: list = field(default_factory=list)  # imports of what a routine already has, removed before running


@dataclass
class Development:
    success: bool = False
    code: str | None = None
    result: RoutineResult | None = None  # of the last run
    world: World | None = None           # the last run's world: its memory and trace
    attempts: list[Attempt] = field(default_factory=list)
    halted: bool = False                 # stopped from outside: you, or the session
    problem: str = ""                    # why it did not succeed
    fast_fails: int = 0                  # failed fast attempts in a row at the end (carried to the next call)
    deep_off: bool = False               # no more deep attempts in this task (one was cut off, or failed to answer)

    @property
    def actions(self) -> int:
        return sum(a.result.actions for a in self.attempts if a.result is not None)


LEAN_LOOP_HZ = 30
SLOW_LOOP_HZ = 10


def loop_rate(world: World, seconds: float, always: bool = False) -> str:
    """A fact for the repair when a pixel-reading loop ran slowly (with `always`, at any rate): its rate, and how
    many element reads each round cost (each one reads the whole app, the usual reason)."""
    if not world.pixel_reads or seconds <= 0.5:
        return ""
    rate = world.pixel_reads / seconds
    if rate >= SLOW_LOOP_HZ and not always:
        return ""
    per_round = world.element_reads / world.pixel_reads
    return (f"LOOP RATE: your loop ran {rate:.1f} rounds a second with {per_round:.1f} element reads per round; a "
            f"lean loop reaches {LEAN_LOOP_HZ} (elements once before the loop, the end text about once a second, "
            "one pixel search per colour per round)")


def _usage(client) -> dict:
    """The last call's finish, tokens and seconds, for the run log (nothing for clients that do not report)."""
    u = getattr(client, "last_usage", None)
    if u is None:
        return {}
    return {"finish": u.finish, "input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
            "call_seconds": round(u.total_s, 2)}


def _name(client) -> str:
    return getattr(getattr(client, "profile", None), "name", "") or ""


def blind(world: World) -> str:
    """Why a run that says it finished cannot count, when it never once found a colour it kept searching for."""
    keys = world.blind_searches(BLIND_ROUNDS)
    if not keys:
        return ""
    counts = ", ".join(f"{k} ({world.pixel_searches[k][0]} searches)" for k in keys)
    return (f"your program reported success, but it never saw {counts}: it could not have been steering by it. "
            f"{world.pixel_report()}")


def _verify(verify: Callable, world: World) -> str | None:
    """verify() or verify(world): a checker may take the run's World (its activity, for the verifier)."""
    try:
        takes = len(inspect.signature(verify).parameters) > 0
    except (TypeError, ValueError):
        takes = False
    return verify(world) if takes else verify()


def same_program(a: str, b: str) -> bool:
    return re.sub(r"\s+", "", a) == re.sub(r"\s+", "", b)


def develop(coder, goal: str, new_world: Callable[[dict | None], World], attempts: int, *, code: str | None = None,
            problem: str = "", trace: list[str] | None = None, notes: list[str] | None = None, facts: str = "",
            tried: list[str] | None = None, lessons: list[str] | None = None,
            verify: Callable[[], str | None] | None = None, stop: Callable[[], bool] = lambda: False,
            retry_temperature: float | None = 0.7, deep=None, deep_after: int = 3, fast_fails: int = 0,
            deep_off: bool = False, coder_first: str = "fast", observed: str = "",
            failed_run: tuple[str, World] | None = None,
            log: Callable[[str], None] = lambda _: None,
            status: Callable[[str, str], None] = lambda state, detail: None,
            record: Callable[[dict], None] = lambda _: None) -> Development:
    """Up to `attempts` attempts. With `code` and `problem`, start by repairing that program. `verify` checks a
    routine that says it finished: None if the request is really done, else what is still wrong. A program
    returned unchanged is asked for once more within the attempt, at `retry_temperature` (None: never), unless the
    coder thinks (above temperature 0 a thinking profile overflowed its limit and returned nothing). `record` gets
    one dict per attempt (code, how it ended, problem, facts, the coder call's usage, which coder), for the run log.

    Two speeds. With coder_first="deep", `deep` writes the first program from scratch (a thinking coder gets
    strategy right at the first attempt) and `coder`, the fast one, does the repairs (a thinking repair overflows
    its limit). After `deep_after` failed fast attempts in a row `deep` gets another go, again as a fresh write from
    the request, the screen and a short note of what went wrong, never the big repair prompt. A deep write that is
    cut off or fails hands over to the fast coder and ends deep attempts for the task. `fast_fails` / `deep_off`
    carry that state across calls; the result hands it back. A deep write that thinks or waits past the client's
    limits before any code (author.Overrun) is aborted and hands over the same way.

    observed: what trying the first actions showed (scout.py), given to every coder call. A program written after a
    failed run (this call's, or `failed_run`: its code and World) that repeats a search which matched nothing there,
    after the same actions, is not run (unless `observed` shows what it searches for appearing); the repair is told
    so, and if the next program repeats it too, the one after is written afresh (by the
    deep coder when it may still write) with the last run's facts."""
    dev = Development(code=code, fast_fails=fast_fails, deep_off=deep_off or deep is None)
    other_next = False  # a thinking coder returned the same program: the next attempt goes to the other coder
    previous, trace, notes = code, list(trace or []), list(notes or [])
    warned = warned_now = False  # warned_now: the last reply was sent back with a warning
    acted = 0  # actions the last run took: the next program starts on a screen that is already mid-task
    last_run, last_facts = failed_run, facts  # the last failed run (code, World) and its facts: the evidence
    refused = 0  # programs in a row refused for repeating a search that found nothing
    fresh_next = False  # the next program is written afresh, not repaired
    seen_before: set[str] = set()  # texts the runs of this call saw: a later program may look for them
    if failed_run is not None:
        seen_before.update(t for t in [*failed_run[1].seen_labels, *failed_run[1].seen_values] if t)

    def note(attempt: Attempt, ended: str, world: World | None = None) -> None:
        r = attempt.result
        thought = thinking_of(deep if attempt.coder == "deep" else coder) if (deep or coder) is not None else ""
        record({"event": "routine_attempt", "goal": goal, "attempt": len(dev.attempts), "code": attempt.code,
                "ended": ended, "problem": attempt.problem, "facts": facts, "summary": r.summary if r else "",
                "actions": r.actions if r else 0, "seconds": round(r.seconds, 2) if r else 0.0,
                "model_seconds": round(attempt.model_seconds, 2), "notes": list(world.notes[-10:]) if world else [],
                "coder": attempt.coder, "coder_model": _name(deep if attempt.coder == "deep" else coder),
                "dropped_imports": attempt.dropped, "thinking": thought,
                **attempt.usage})
        if thought.strip():  # what the coder itself thought, briefly (the whole of it is in the record above)
            log(f"💭 coder: {thought_line(thought)}")

    def ask(client, temperature: float | None = None, fresh: bool = False) -> str:
        if fresh:  # the deep coder: the request, the screen and what went wrong, never the failed program
            return author.write_routine(client, goal, screen, app, tried or [], lessons or [], note=so_far(),
                                        temperature=temperature, observed=observed,
                                        facts=last_facts if last_run is not None else "")
        if previous is not None:
            return author.repair_routine(client, goal, previous, problem, trace, screen, app, notes, facts,
                                         temperature=temperature, under_way=under_way, observed=observed)
        return author.write_routine(client, goal, screen, app, tried or [], lessons or [], note=problem,
                                    temperature=temperature, observed=observed)

    def so_far() -> str:
        """What went wrong in the attempts so far, in a few hundred characters (or the problem given at the start)."""
        lines = [f"attempt {i}: {' '.join(a.problem.split())[:140]}" for i, a in enumerate(dev.attempts, start=1)
                 if a.problem]
        if not lines:
            return problem
        text = "; ".join(lines[-3:])
        return f"earlier programs for this failed: {text[-480:]}. Write a new program that avoids this."

    def settle() -> None:
        """The last attempt of this call failed: count it toward the next deep attempt."""
        if dev.attempts:
            dev.fast_fails = 0 if dev.attempts[-1].coder == "deep" else dev.fast_fails + 1

    for n in range(attempts):
        if n:
            settle()
        last_was = dev.attempts[-1].coder if dev.attempts else "fast"
        first_write = coder_first == "deep" and previous is None and not dev.attempts
        use_deep = not dev.deep_off and (first_write or (other_next and last_was == "fast") or fresh_next
                                         or (deep_after > 0 and dev.fast_fails >= deep_after))
        fresh, other_next, fresh_next = fresh_next, False, False
        client, which = (deep, "deep") if use_deep else (coder, "fast")
        if stop():
            dev.halted = True
            return dev
        try:
            look = new_world(None)
            screen, app = look.describe(), look.app()
            shown = ", ".join(f'"{t[:50]}"' for t in look.texts()[:8]) if acted else ""
        except Halt:
            dev.halted = True
            return dev
        under_way = (f"THE PREVIOUS PROGRAM ALREADY STARTED THIS ({acted} actions); the screen now shows: {shown}. "
                     "Carry on from there.") if acted else ""
        repairing = previous is not None and which != "deep" and not fresh
        tag = " (deep)" if which == "deep" else ""
        status("thinking", ("fixing the routine" if repairing else "writing a routine") + tag)
        log(f"🤖 fixing the routine{tag}" if repairing else f"🤖 writing a routine{tag} for: {goal}")
        started = time.monotonic()
        new, failed, overran = "", "", ""
        try:
            new = ask(client, fresh=which == "deep" or fresh)
            if (previous is not None and same_program(new, previous) and not warned_now and not was_cut_off(client)
                    and retry_temperature is not None and not author.thinks(client)):
                log("🎲 the same program again: asking once more, less predictably")
                problem = problem if problem.startswith(SAME_PROGRAM) else f"{SAME_PROGRAM}\n{problem}"
                new = ask(client, retry_temperature, fresh=which == "deep" or fresh)
        except author.Overrun as e:
            overran = str(e)
        except author.AuthorError as e:
            failed = str(e)
        except Exception as e:  # noqa: BLE001 - a model failure ends this, not the caller
            if which == "deep" and not was_cut_off(client):
                dev.deep_off = True  # the fast coder carries on
                failed = f"the deep coder did not answer ({e})"
                log(f"⚠️  {failed}; no more deep attempts for this request")
            elif not was_cut_off(client):  # a reply cut off before any text raises too: that one is retried
                dev.problem = f"the coder model did not answer ({e})"
                return dev
        seconds, usage = time.monotonic() - started, _usage(client)
        if overran:  # bounded: it thought or waited too long before any code
            dev.deep_off = dev.deep_off or which == "deep"
            dev.attempts.append(Attempt("", seconds, problem=f"stopped before any code: {overran}", usage=usage,
                                        coder=which))
            note(dev.attempts[-1], "aborted")
            log(f"⏱  the {'deep ' if which == 'deep' else ''}coder was stopped after {seconds:.0f} s: {overran}; "
                "the fast coder writes the program")
            continue
        if was_cut_off(client):
            dev.attempts.append(Attempt(new, seconds, problem=CUT_OFF, usage=usage, coder=which))
            note(dev.attempts[-1], "cut off")
            log("⚠️  the coder's reply was cut off at its token limit: asking for a shorter program")
            problem = CUT_OFF  # with no program to repair, the next write is told so
            if which == "deep":
                dev.deep_off = True
                log("   (no more deep attempts for this request: the deep coder ran out of room)")
            continue
        if failed:
            dev.attempts.append(Attempt("", seconds, problem=failed, usage=usage, coder=which))
            note(dev.attempts[-1], "no program")
            problem = f"{failed}. Reply with one ```python block that defines def run(w):"
            continue
        new, dropped = drop_provided_imports(new)
        if dropped:
            log(f"   (dropped {', '.join(dropped)}: already available to a routine)")
        attempt = Attempt(new, seconds, usage=usage, coder=which, dropped=dropped)
        dev.attempts.append(attempt)
        insists = warned_now and previous is not None and same_program(new, previous)
        warned_now = False
        if previous is not None and same_program(new, previous) and not insists:
            attempt.problem = "the same program was returned again"
            note(attempt, "same program")
            problem = problem if problem.startswith(SAME_PROGRAM) else f"{SAME_PROGRAM}\n{problem}"
            other_next = author.thinks(client)  # no warmer retry for a thinking coder: the other one tries
            continue
        previous = dev.code = new
        repeats = grounding.repeated_empty_searches(new, last_run[0], last_run[1].pixel_searches,
                                                    last_run[1].find_searches, observed) if last_run else []
        if repeats:
            refused += 1
            shown = last_run[1].pixel_report()
            attempt.problem = problem = (REPEATS + "; ".join(repeats) + "." + (f" {shown}." if shown else "")
                                         + " Search for what was there, or change what has to happen before the "
                                         "thing you search for can appear.")
            trace, notes, facts = [], [], last_facts
            log(f"⚠️  the routine was not run: it repeats a search that found nothing ({'; '.join(repeats)})")
            note(attempt, "not run (repeats)")
            if refused >= 2:  # told once and repeated anyway: a fresh program, with the facts
                fresh_next, refused = True, 0
                log("   (it repeated it again: the next program is written afresh)")
            continue
        told = " | ".join([goal, *author.suggested_texts(goal)])  # what the request and its guidance name
        # Refused only when nothing it looks for can be grounded (not on screen, not in the request, not seen by
        # trying or by an earlier run of this task); then warned once, and the same program runs if it insists.
        # Texts of later states (absent now, searched after an action or in a loop) are not held against it: which
        # of them never appeared is in the facts after the run.
        unfounded = grounding.precheck(new, look.seen_labels, look.seen_values, told, look.seen_roles,
                                       seen=sorted(seen_before), observed=observed)
        guessed = grounding.unseen_messages(new, look.seen_labels, look.seen_values, told)
        if unfounded and not warned:
            warned = warned_now = True
            attempt.problem = problem = (
                "WARNING, not run yet: nothing your program looks for is on the screen now, in the request or seen "
                "so far: " + "; ".join(unfounded[:8])
                + ". If you are guessing the wording, detect the state from the elements instead (for example: no"
                " empty squares left, three equal marks in a line). If you are sure they will appear, reply with the"
                " same program.")
            trace, notes, facts = [], [], ""
            log(f"⚠️  nothing the routine looks for is on screen or known: {'; '.join(unfounded[:4])}; asking once "
                "for a rewrite")
            note(attempt, "not run (warning)")
            continue
        if stop():
            dev.halted = True
            return dev
        status("acting", "running the routine")
        world = new_world({})
        world.guessed = set(guessed)  # it insisted on texts never seen: a wrong guess costs seconds, not minutes
        r = run_routine(new, world)
        attempt.result, dev.result, dev.world = r, r, world
        seen_before.update(t for t in [*world.seen_labels, *world.seen_values] if t)
        acted, refused = r.actions, 0
        if r.halted:
            dev.halted, dev.problem = True, r.error
            attempt.problem = r.error
            note(attempt, "stopped", world)
            return dev
        unseen = blind(world) if r.success else ""
        idle = r.success and not r.actions
        if idle:
            problem = NOTHING_DONE  # a finished state it found, not one it made: the verifier is not asked
        elif unseen:
            problem = unseen  # before the verifier is asked: it could not have been doing the task
        elif r.success:
            still = _verify(verify, world) if verify is not None else None
            if not still:
                dev.success = True
                note(attempt, "done", world)
                return dev
            problem = f"the routine reported success but the request is not complete: {still}"
            if r.seconds <= EARLY_SECONDS:  # the cheapest failure to repair: the repair sees the screen as it is now
                problem += f". {TOO_EARLY} ({r.seconds:.1f} s after it started)"
        else:
            problem = r.problem()
        attempt.problem = problem
        trace, notes = world.trace, world.notes
        facts = "\n\n".join(f for f in (grounding.check(new, world.seen_labels, world.seen_values).report(),
                                         loop_rate(world, r.seconds), "" if unseen else world.pixel_report()) if f)
        last_run, last_facts = (new, world), facts
        note(attempt, ("did nothing" if idle else "done but blind" if unseen else "done but not verified")
             if r.success else ended_as(r), world)
        log(f"⚠️  the routine failed: {problem}")
    settle()
    dev.problem = problem
    return dev
