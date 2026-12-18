"""Practice: a saved routine gets better against its own score, measured, never assumed.

A routine says how well a run went with w.score() (higher is better: catches, points). Each round runs the current
version the way any run goes (verified from the screen) and records its score, then asks the coder for a version
that changes one thing. The candidate runs the same way, as many times, and replaces the current version only if
its scores are higher by more than the margin; otherwise it is dropped and the coder hears what was tried. Every
candidate and its score is logged. A kept version goes through the skill's history, so `wingman skills rollback`
undoes it. Practice ends after the rounds, or once two rounds in a row brought nothing better.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Callable

from wingman import author
from wingman.develop import same_program
from wingman.models import leaves_mac, was_cut_off
from wingman.skills import Skill, SkillStore, score_history


@dataclass
class Trial:
    """One run of a skill version, as practice measures it."""

    verified: bool              # it finished and the screen confirms the request is done
    score: float | None = None  # what it reported with w.score() (or the verifier read off the screen)
    label: str = ""
    summary: str = ""           # what it said at the end, or why it did not count
    seconds: float = 0.0
    trace: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    facts: str = ""             # its loop rate
    screen: str = ""            # the screen after it
    app: str = ""
    halted: bool = False        # stopped from outside: practice ends

    @property
    def counts(self) -> bool:
        return self.verified and self.score is not None

    def describe(self) -> str:
        if self.counts:
            return f"{self.score:g} {self.label}: {self.summary}".rstrip(": ")
        if self.verified:
            return f"done but no score reported (call w.score()): {self.summary}"
        return f"did not count: {self.summary or 'not confirmed from the screen'}"


@dataclass
class Round:
    number: int
    version: int                 # the current version that was run
    scores: list[float | None]   # its runs
    change: str = ""             # what the candidate changed
    candidate: list[float | None] = field(default_factory=list)
    kept: bool = False
    problem: str = ""            # why there was no candidate to run
    coder: str = "fast"          # which coder wrote the candidate


@dataclass
class PracticeResult:
    start_version: int
    version: int = 0
    rounds: list[Round] = field(default_factory=list)
    ended: str = ""


def mean_score(trials: list[Trial]) -> float | None:
    """The average score, or None when any run did not count: a candidate must work every time."""
    if not trials or not all(t.counts for t in trials):
        return None
    return sum(t.score for t in trials) / len(trials)


def beats(new: float | None, old: float | None, margin: float = 0.0) -> bool:
    if new is None:
        return False
    return old is None or new > old + margin


def _fmt(value: float | None) -> str:
    return "no score" if value is None else f"{value:g}"


def describe_program(code: str, notes: list[str]) -> str:
    """One paragraph on what a program does, read off its code and its notes (no model): the World calls it makes,
    the texts it looks for and what it wrote down; its first 30 lines when there is nothing to read off."""
    calls = sorted(set(re.findall(r"\bw\.(\w+)\(", code)))
    texts = list(dict.fromkeys(re.findall(r'(?:text=|has_text\(|wait_for\()\s*"([^"]{1,40})"', code)))[:6]
    if not calls:
        return "The current program:\n" + "\n".join(code.splitlines()[:30])
    parts = [f"The current program uses {', '.join(f'w.{c}' for c in calls)}"]
    if texts:
        parts.append("looks for " + ", ".join(f'"{t}"' for t in texts))
    said = [" ".join(n.split())[:80] for n in notes[:3] if n.strip()]
    if said:
        parts.append("and noted: " + "; ".join(said))
    return "; ".join(parts) + "."


def _fresh_note(score: float | None, tried: list[str], spread: float | None = None, described: str = "") -> str:
    """What a fresh write for practice is told, in a few hundred characters."""
    scored = _fmt(score) + (f" (its runs differ by {spread:g})" if spread else "")
    note = (f"a program for this already works and scores {scored}; write one that scores higher and calls "
            "w.score(number, \"what it counts\") before w.done(). Each run starts where the last one ended: press the "
            "start button yourself.")
    if described:
        note += f" {described}"
    if tried:
        note += " Changes that did not help: " + "; ".join(tried[-3:])
    return note[:1000]


def practice(store: SkillStore, name: str, run: Callable[[Skill], Trial], coder, *, rounds: int = 5,
             request: str = "", confirm_runs: int = 1, margin: float = 0.0, patience: int = 2, deep=None,
             deep_after: int = 3, log: Callable[[str], None] = print,
             record: Callable[[dict], None] = lambda _: None) -> PracticeResult:
    """Up to `rounds` rounds on the routine `name`. `run` runs one version (a Skill with that code) through the
    engine and reports the Trial; `record` gets one dict per candidate, for the run log. Candidates come from
    `deep` first, as a fresh write from a short note (the request, the score and its spread, what the current
    program does), then from `coder` (one change to the current program), and from `deep` again after `deep_after`
    rounds in a row whose candidate was not kept; a deep reply cut off at its limit hands the round to `coder` and
    ends deep candidates. With margin 0 a candidate must beat the current average by more than half the spread of
    the current version's own runs: one version's scores vary, and a gain smaller than that may be luck."""
    skill = store.get(name)
    if skill is None:
        raise ValueError(f"no skill named {name!r}")
    if skill.kind != "routine":
        raise ValueError(f"{name} is a {skill.kind}: only routines can practise (a macro replays fixed steps)")
    if skill.local:  # its code never goes to a model off this Mac
        if leaves_mac(coder):
            raise ValueError(f"{name} is kept on this Mac, and the coder is not: pick a coder on this Mac to practise")
        deep = None if leaves_mac(deep) else deep
    goal = request or skill.request or skill.description
    out = PracticeResult(start_version=skill.version, version=skill.version)
    tried: list[str] = []
    flat = 0  # rounds in a row without a better version
    fast_fails, deep_off = 0, deep is None
    own: dict[int, list[float]] = {}  # version -> every score its runs got in this session: its own spread

    def runs(version: Skill, what: str) -> list[Trial] | None:
        trials = []
        for i in range(max(1, confirm_runs)):
            t = run(version)
            if t.halted:
                return None
            log(f"   {what}{f' run {i + 1}' if confirm_runs > 1 else ''}: {t.describe()}")
            trials.append(t)
        return trials

    for number in range(1, rounds + 1):
        skill = store.get(name)
        if skill is None:
            out.ended = "the skill was deleted"
            return out
        log(f"🏋️  round {number}: v{skill.version}")
        current = runs(skill, f"v{skill.version}")
        if current is None:
            out.ended = "stopped"
            return out
        for t in current:
            if t.counts:
                store.record_score(name, t.score, t.label, skill.version)
                own.setdefault(skill.version, []).append(t.score)
        scores = own.get(skill.version, [])
        spread = max(scores) - min(scores) if len(scores) > 1 else 0.0
        need = margin if margin else spread / 2
        if spread:
            listed = " and ".join(f"{v:g}" for v in scores[-4:])
            log(f"   v{skill.version} scored {listed}: differences under about {spread:g} are within its own spread; "
                f"a candidate must beat its average by more than {need:g}")
        rnd = Round(number, skill.version, [t.score if t.counts else None for t in current])
        out.rounds.append(rnd)
        old = mean_score(current)
        last = current[-1]
        use_deep = not deep_off and (number == 1 or (deep_after > 0 and fast_fails >= deep_after))
        code, change = "", ""
        if use_deep:  # a fresh write: the big improve prompt is what makes a thinking coder overflow
            rnd.coder = "deep"
            note = _fresh_note(old, tried, spread, describe_program(skill.code, last.notes))
            try:
                code = author.write_routine(deep, goal, last.screen, last.app, note=note)
                change = "a new program from the deep coder"
            except author.Overrun as e:  # bounded before any code: the fast coder proposes instead
                rnd.problem, deep_off = f"the deep coder was stopped ({e})", True
            except author.AuthorError as e:
                rnd.problem = str(e)
            except Exception as e:  # noqa: BLE001 - the fast coder carries on
                rnd.problem, deep_off = f"the deep coder did not answer ({e})", True
            if was_cut_off(deep):
                code, deep_off = "", True
                rnd.problem = "the deep coder's reply was cut off at its token limit"
            if deep_off and not code:
                log(f"   ({rnd.problem}: the fast coder proposes instead)")
                use_deep, rnd.problem = False, ""
        if not use_deep:
            rnd.coder = "fast"
            try:
                code, change = author.improve_routine(
                    coder, goal, skill.code, score_history(store.get(name) or skill, dates=False),
                    last.describe(), last.facts, last.trace, last.notes, last.screen, last.app, tried)
            except author.AuthorError as e:
                code, change, rnd.problem = "", "", str(e)
            except Exception as e:  # noqa: BLE001 - a model failure ends practice, not the caller
                out.ended = f"the coder model did not answer ({e})"
                return out
        if code and same_program(code, skill.code):
            rnd.problem = "it returned the same program"
        if rnd.problem:
            log(f"↩️  no candidate this round: {rnd.problem}")
            tried.append(f"(no usable program: {rnd.problem})")
        else:
            rnd.change = change
            log(f"🧪 candidate{' (deep)' if use_deep else ''}: {change}")
            trials = runs(replace(skill, code=code), "candidate")
            if trials is None:
                out.ended = "stopped"
                return out
            rnd.candidate = [t.score if t.counts else None for t in trials]
            new = mean_score(trials)
            rnd.kept = beats(new, old, need)
            record({"event": "practice_candidate", "skill": name, "round": number, "version": skill.version,
                    "change": change, "code": code, "scores": rnd.candidate, "current": rnd.scores,
                    "kept": rnd.kept, "coder": rnd.coder})
            if rnd.kept:
                saved = store.rewrite(name, code, f"practice: {change}")
                if saved is None:
                    out.ended = "the skill was deleted"
                    return out
                for t in trials:
                    store.record_score(name, t.score, t.label, saved.version)
                out.version = saved.version
                log(f"✅ kept as v{saved.version}: {_fmt(new)} against {_fmt(old)}")
            else:
                tried.append(f"{change} (scored {_fmt(new)} against {_fmt(old)})")
                above = f"{_fmt(old)} + {need:g}" if need else _fmt(old)
                why = trials[-1].describe() if new is None else f"{_fmt(new)} is not above {above}"
                log(f"↩️  kept v{skill.version}: the candidate scored {why}")
        flat = 0 if rnd.kept else flat + 1
        fast_fails = 0 if rnd.kept or use_deep else fast_fails + 1
        if flat >= patience:
            out.ended = f"no better version for {flat} rounds"
            return out
    out.ended = f"{rounds} rounds done"
    return out
