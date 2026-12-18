"""Playbooks: what worked in a place, saved when a task there ends successfully (and at its confirmed milestones), and
offered whole to the next task there that asks the same kind of thing, so it follows the steps with fewer looks and
reuses a real-time phase's instruction as it is (the supervisor rewrites it only once it stops making progress).

Stored in lessons.json as an entry of tier "playbook" (lessons.Lesson): `app` and `site` are the place (a page from
this Mac by host and path, lessons.local_place), `text` is the plain line `wingman memory` shows, `fact` holds
{"request", "steps": [...], "phases": [{"instruction", "keys", "until", "seconds", "actions", "met", "progress",
"presses"}], "facts": [...], "best_s", "last_s", "complete"}. `confirmed` counts the successful runs, `misses` the failed
runs in a row that followed it: FAILS_TO_RETIRE of them retire it (not offered again). Forgotten like any lesson.
"""

from __future__ import annotations

import re

from wingman.lessons import ACTIVE, PLAYBOOK, RETIRED, Lesson, LessonStore, lesson_id, similarity

MAX_STEPS, MAX_PHASES, MAX_FACTS, CHARS = 30, 6, 6, 160
FAILS_TO_RETIRE = 2
SAME_REQUEST = 0.5   # share of the request's words a playbook's request must have (skills.candidates' overlap)
SAME_UNTIL = 0.3     # word overlap of two phases' `until` at which they are the same situation
_TIMES = re.compile(r" \(×\d+\)$| for [\d.]+s\b")  # a fold count, a hold time: not what a step is


def same_request(a: str, b: str) -> bool:
    from wingman.skills import _tokens, normalize

    if normalize(a) == normalize(b):
        return bool(normalize(a))
    words = _tokens(a)
    return bool(words) and len(words & _tokens(b)) / len(words) >= SAME_REQUEST


def find(store: LessonStore, app: str, place: str, request: str) -> Lesson | None:
    """The active playbook for this app, place and kind of request, the most confirmed first; None if there is none."""
    if not app or not request:
        return None
    hits = [l for l in store.all() if l.tier == PLAYBOOK and l.status == ACTIVE and l.app.lower() == app.lower()
            and l.site == place and same_request(request, (l.fact or {}).get("request", ""))]
    return max(hits, key=lambda l: (l.confirmed, l.last_confirmed or 0.0), default=None)


def rate(p: dict) -> float:
    """Progress per second: a phase that reached its `until` counts 1, one that made progress 0.5."""
    return (1.0 if p.get("met") else 0.5 if p.get("progress") else 0.0) / max(1.0, float(p.get("seconds") or 0))


def best_phase(fact: dict, until: str) -> dict | None:
    """The saved phase for this situation (its `until` like this one) with the most progress per second."""
    cands = [p for p in fact.get("phases", []) if rate(p) > 0 and (similarity(p.get("until", ""), until) >= SAME_UNTIL
                                                                   or not until and not p.get("until"))]
    return max(cands, key=rate, default=None)


def _short(text: str) -> str:
    return " ".join(str(text).split())[:CHARS]


def steps_from(trace: list, phases: list[dict]) -> list[str]:
    """The ordered steps that mattered: the task's actions that were done and changed something (lessons.Step), with
    each real-time phase where it ran, repeats folded ("press e (×3)")."""
    by_after: dict[int, list[dict]] = {}
    for p in phases:
        by_after.setdefault(int(p.get("after_n", 0)), []).append(p)
    lines: list[str] = []
    counts: list[int] = []

    def add(line: str) -> None:
        if lines and lines[-1] == line:
            counts[-1] += 1
        else:
            lines.append(line)
            counts.append(1)

    for p in by_after.pop(0, []):
        add(phase_step(p))
    for s in trace:
        if s.ok and s.changed is not False and (s.said or s.kind):
            add(_short(s.said or s.phrase()))
        for p in by_after.pop(s.n, []):
            add(phase_step(p))
    for rest in by_after.values():
        for p in rest:
            add(phase_step(p))
    return [f"{t} (×{n})" if n > 1 else t for t, n in zip(lines, counts)][-MAX_STEPS:]


def phase_step(p: dict) -> str:
    keys = ", ".join(p.get("keys", []))
    return _short(f"real-time phase until {p.get('until') or 'the cap'} (keys {keys or 'any'}): "
                  f"{p.get('instruction', '')}")


def pressed(p: dict) -> str:
    """A phase's actions by the fast model, most first: "Pressing a ×20, Holding right ×8"."""
    top = sorted(p.get("presses", {}).items(), key=lambda kv: -kv[1])[:5]
    return ", ".join(f"{k} ×{n}" for k, n in top)


def plain_step(s: str) -> str:
    return _TIMES.sub("", s)


def followed(fact: dict, steps: list[str], phases_used: int) -> bool:
    """Whether a run followed a playbook: it used a saved phase instruction, or did most of its steps."""
    saved = {plain_step(s) for s in fact.get("steps", [])}
    done = {plain_step(s) for s in steps}
    return phases_used > 0 or bool(saved) and len(saved & done) / len(saved) >= 0.5


def _merge_phases(old: list[dict], new: list[dict]) -> list[dict]:
    """A new phase replaces the saved one for the same situation when it did better (more progress per second)."""
    out = [dict(p) for p in old]
    for p in new:
        p = {k: p[k] for k in ("instruction", "keys", "until", "seconds", "actions", "met", "progress", "presses")
             if k in p}
        twin = next((i for i, q in enumerate(out) if similarity(q.get("until", ""), p.get("until", "")) >= 0.6
                     or q.get("until", "") == p.get("until", "")), None)
        if twin is None:
            out.append(p)
        elif rate(p) > rate(out[twin]):
            out[twin] = p
    out.sort(key=rate, reverse=True)
    return out[:MAX_PHASES]


def _merge_facts(old: list[str], new: list[str]) -> list[str]:
    out = list(old)
    for f in (_short(x) for x in new if x and x.strip()):
        out = [o for o in out if similarity(o, f) < 0.6] + [f]
    return out[-MAX_FACTS:]


def _counts(l: Lesson) -> str:
    f = l.fact or {}
    won = f"won {l.confirmed}×, best {f.get('best_s') or 0:.0f} s" if l.confirmed else \
        "so far, up to a confirmed milestone"
    return f"{len(f.get('steps', []))} steps, {len(f.get('phases', []))} real-time phases ({won})"


def describe(l: Lesson) -> str:
    return f"Playbook for “{_short((l.fact or {}).get('request', ''))[:70]}”: {_counts(l)}"


def record(store: LessonStore, app: str, place: str, request: str, steps: list[str], phases: list[dict],
           facts: list[str], seconds: float, outcome: str, used: str = "", was_followed: bool = False) -> Lesson | None:
    """Update the place's playbook after a run, or at a milestone. outcome: "success" (confirmed: the steps are
    replaced when this run was faster, better phases replace worse ones), "milestone" (the stretch so far, saved only
    while no complete playbook exists), "failed" (a miss when it was followed; FAILS_TO_RETIRE in a row retire it).
    used: the id of the playbook this run was shown. Returns the entry written, or None."""
    if not app or not request:
        return None
    with store.lock:
        lessons, now = store.all(), store.clock()
        hit = next((l for l in lessons if l.id == used and l.status == ACTIVE), None) if used else None
        hit = hit or next((l for l in lessons if l.tier == PLAYBOOK and l.status == ACTIVE and l.app.lower() == app.lower()
                           and l.site == place and same_request(request, (l.fact or {}).get("request", ""))), None)
        if outcome == "failed":
            if hit is None or not was_followed or not (hit.fact or {}).get("complete"):
                return None
            hit.misses += 1
            hit.last_used = now
            if hit.misses >= FAILS_TO_RETIRE:
                hit.status, hit.retired_why = RETIRED, f"{hit.misses} runs in a row failed while following it"
            store.save(lessons)
            return hit
        if not steps and not phases:
            return None
        if hit is not None and outcome == "milestone" and (hit.fact or {}).get("complete"):
            return None  # a confirmed playbook is changed only by a whole run
        if hit is None:
            hit = Lesson(id=lesson_id(app, place, f"playbook {request}"), app=app, site=place, text="",
                         source="run", tier=PLAYBOOK, created=now, fact={"request": _short(request)})
            lessons.append(hit)
        f = dict(hit.fact or {})
        success = outcome == "success"
        if success or not f.get("complete"):
            best = f.get("best_s")
            if not f.get("complete") or best is None or seconds < best:
                f["steps"] = list(steps)
        f["phases"] = _merge_phases(f.get("phases", []), phases)
        f["facts"] = _merge_facts(f.get("facts", []), facts)
        if success:
            f["best_s"] = round(min(seconds, f.get("best_s") or seconds), 1)
            f["last_s"] = round(seconds, 1)
            f["complete"] = True
            hit.confirmed += 1
            hit.misses = 0
            hit.last_confirmed = now
        hit.last_used = now
        hit.fact = f
        hit.text = describe(hit)
        store.save(lessons)
        return hit


def prompt_block(l: Lesson) -> str:
    """The playbook as the Planner's prompt shows it: what worked here before, to follow with far fewer looks."""
    f = l.fact or {}
    head = (f"WHAT WORKED HERE BEFORE for this request ({_counts(l)}). Follow these steps in order without looking "
            "after every one; look only when the screen does not show what the next step needs. Positions and timing "
            "vary: hold keys as long as it takes.")
    lines = [head, "Steps:"] + [f"{i}. {s}" for i, s in enumerate(f.get("steps", []), start=1)]
    if f.get("phases"):
        lines.append("Real-time phases that worked (issue react with this instruction and keys as they are):")
        for p in f["phases"]:
            how = "reached its goal" if p.get("met") else "made progress"
            lines.append(f"- until {p.get('until') or '(no until)'}: “{p.get('instruction', '')}” keys "
                         f"{', '.join(p.get('keys', [])) or 'any'} ({how} in {float(p.get('seconds') or 0):.0f} s, "
                         f"{p.get('actions', 0)} actions" + (f"; the fast model: {pressed(p)}" if p.get("presses") else "")
                         + ")")
    if f.get("facts"):
        lines.append("Seen then:")
        lines += [f"- {x}" for x in f["facts"]]
    return "\n".join(lines)
