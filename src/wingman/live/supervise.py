"""The Planner supervising a Reactive model's run (S3, smallest version).

- Start: one Planner call with the screen (elements, and the picture where the cloud-picture rule allows) writes the
  Reactive model's instruction for this screen (the sentence its fixed prompt carries), may take one step itself to
  get it going (a Start button), and says what "finished" looks like and how many rounds the request asks for.
- Progress: between frames, every `check_s`, a cheap check from counters and one window print: no action for
  `idle_s`, or actions with no change on screen for `idle_s`, means stuck; then the Planner looks once (same call)
  and rewrites the instruction, takes one step, ends with a line, or answers. After `tries` such looks in a row with
  no progress the task ends with "I'm stuck: ...". The count of rounds reached also asks for a look at once.
- Finish: an answer from the Planner goes through the existing result check (_claim_complete).
Every step goes through the engine's runner (its gate); the picture through picture_for (TextBrain.picture).
"""

from __future__ import annotations

import json
from collections import Counter

from wingman.actions import Action, ActionParseError, _extract_json
from wingman.live import change
from wingman.live import events as ev
from wingman.live.engine_parts import _cause
from wingman.live.protocol import parse_line, step_elements
from wingman.live.reactive import offered
from wingman.runner import succeeded
from wingman.world import Halt

REPEATS = 10  # the same action this many times in a row with nothing changing on screen: the Planner looks at once

SYSTEM = """You supervise a fast vision model that watches one window and answers every frame with one word.
It cannot plan, scroll or read; it reacts. Its prompt is: "Look at the screen. <instruction>. Reply with exactly one word: ...".
You get the user's request, the words it may answer, why you are asked, and the window (elements, maybe a picture).
Reply with one JSON object and nothing else. Keys (leave out what does not apply):
"instruction": one or two short sentences for the fast model about THIS screen: what to react to and which of its words to answer ("When the big box turns green, answer press at once; otherwise wait").
"step": one action you take now yourself, as an action line, to get it going or out of the way: {"action": "click", "element": 12} (a Start button, a "click to start" area, a dialog's OK), or {"action": "key", "keys": "space"}.
"finished": what the screen shows when the request is complete ("the results page with the average").
"count": how many rounds the request asks for, as a number.
"answer": only when the screen shows the request is complete: the answer to the request, read from the screen.
"end": only when it cannot be done here: one plain line saying why.
"met": only in a real-time phase, when the screen shows what ends the phase: one short line of what you see."""


class Supervisor:
    """One task's supervision of its Reactive runs. Engine.run calls begin() when a run starts and tick() between
    frames; neither touches windows: steps go through engine.runner."""

    def __init__(self, engine, task_no: int):
        self.e, self.task_no = engine, task_no
        self.instruction: str | None = None
        self.finished, self.count = "", 0
        self.calls = self.checks = self.tries = 0
        self.actions = 0          # the Reactive model's actions in this task, across runs
        self.counted = False      # the count was reached and a look was taken for it
        self.rep, self.rep_key, self.rep_changes = 0, "", None  # the same action in a row with no change on screen
        # A real-time phase of a step task (handoff.py): what ends it on screen, and why it ended ("" while it runs).
        # In a phase the Planner also looks every check_s (is `until` met?), and giving up or "end" ends the phase,
        # not the task: the step loop decides what next.
        self.until, self.ended, self.phase = "", "", False
        self.met = ""             # what the Planner saw that met `until` ("" until then)
        self.locked = False       # a saved instruction that worked here: rewritten only after the no-progress rule
        self.presses = Counter()  # the fast model's actions by what they did ("Pressing a"), for the playbook
        self._reset(None)

    def _reset(self, st) -> None:
        now = self.e.clock()
        self.run, self.seen_actions = (st.run, st.actions) if st is not None else (None, 0)
        self.checked_at = self.acted_at = self.changed_at = self.since = self.looked_at = now
        self.fp = None

    # --- the start of a run

    def begin(self, st) -> None:
        self._reset(st)
        if self.instruction is None:
            self.instruction = st.goal  # the request, until the Planner says better
            self._look(st, "the fast model is about to start")
        st.goal = self.instruction

    # --- between frames

    def tick(self, st) -> None:
        if not self.e.task_active:
            return
        now = self.e.clock()
        if st.actions != self.seen_actions:
            new = st.actions - self.seen_actions
            self.presses.update(r.split(": ")[0] for r in (st.results[-new:] if new > 0 else []))
            self.actions += new
            self.seen_actions, self.acted_at = st.actions, now
            if self._repeats(st):  # at once, not at the next check
                self._stuck(st, f"it repeated the same action {REPEATS} times with nothing changing on screen: "
                                f"{self.rep_key}")
                return
        if self.count and self.actions >= self.count and not self.counted:
            self.counted = True
            self._look(st, f"it has acted {self.actions} times, the count the request asks for: is it finished?")
            return
        k = self.e.k
        if now - self.checked_at < k.check_s:
            return
        self.checked_at, self.checks = now, self.checks + 1
        fp = st.diff._prev if st.diff is not None else None
        moved = change.moving(self.fp, fp)
        if moved is not None and moved.any():
            self.changed_at = now
        self.fp = fp
        if self.acted_at > self.since and self.changed_at > self.since:
            self.tries = 0  # it acted and the screen changed since the last look: progress
        waited = now - max(self.acted_at, self.since) >= k.idle_s
        futile = now - max(self.changed_at, self.since) >= k.idle_s
        if waited or futile:
            self._stuck(st, f"it has only answered wait for {k.idle_s:.0f} s" if waited else
                        f"it keeps acting but nothing changes on screen for {k.idle_s:.0f} s")
        elif self.phase and self.until and now - self.looked_at >= k.check_s:  # never more often than check_s
            self._look(st, f"a periodic look during the real-time phase: does the screen show this yet: {self.until}")

    def _stuck(self, st, why: str) -> None:
        """One more look as an intervention; after `tries` of them with no progress, the task ends stuck."""
        if self.tries >= self.e.k.tries:
            if self.phase:
                self.ended = f"the fast model made no progress after I stepped in {self.tries} times"
                return
            self.e._give_up(f"The fast model made no progress after I stepped in {self.tries} times.")
            return
        self.tries += 1
        self._look(st, why, stuck=True)
        self.since, self.fp = self.e.clock(), None

    def _repeats(self, st) -> bool:
        """The same action again (its result line, outcome left out) with no frame differing on screen since the
        first of them (FrameDiff.changes, counted per frame): True at REPEATS in a row."""
        key = st.results[-1].split(": ")[0] if st.results else ""
        changes = st.diff.changes if st.diff is not None else None  # frames that differed from the one last shown
        if key and key == self.rep_key and changes is not None and changes == self.rep_changes:
            self.rep += 1
        else:
            self.rep, self.rep_key, self.rep_changes = 1, key, changes
        if self.rep < REPEATS:
            return False
        self.rep = 0
        return True

    # --- one Planner look

    def _look(self, st, why: str, stuck: bool = False) -> None:
        """The Planner looks (the frame loop waits: no Reactive action while it and any result check run); replies
        to frames from before the look are then dropped as stale (the instruction may have changed)."""
        try:
            self._looked(st, why, stuck)
        finally:
            st.acted_at = self.looked_at = self.e.clock()

    def _looked(self, st, why: str, stuck: bool = False) -> None:
        e = self.e
        read = e.read(st.pid) if e.read is not None else None
        reply = self._ask(st, read, why)
        if not reply or not e.task_active:
            return
        answer = str(reply.get("answer") or "").strip()
        if answer:
            if e._claim_complete(answer) or not e.task_active:
                return
            missing = getattr(e, "_rejected_missing", "") or "not done yet"
            self._stuck(st, f"the result check did not accept your answer ({answer}): {missing}")  # at once
            return
        met = str(reply.get("met") or "").strip()
        if self.phase and met:
            self.ended = f"{self.until} is reached: {met}" if self.until else met
            self.met = met
            return
        end = str(reply.get("end") or "").strip()
        if end and self.phase:
            self.ended = end
            return
        if end:
            e.say(end)
            e._end_task(f"🛑 {end}")
            return
        if reply.get("instruction") and self.locked and not stuck:
            e.record({"event": "supervise", "kept": self.instruction, "why": "the saved instruction is making progress"})
        elif reply.get("instruction"):
            self.locked = False  # the no-progress rule fired: the Planner steps in
            self.instruction = st.goal = " ".join(str(reply["instruction"]).split()).rstrip(".")
            e.record({"event": "supervise", "instruction": self.instruction, "why": why})
            e.log(f"🧭 fast model: {self.instruction}")
        if reply.get("finished"):
            self.finished = str(reply["finished"])
        if isinstance(reply.get("count"), int) and reply["count"] > 0 and not self.count:
            self.count = reply["count"]
        step = reply.get("step")
        if isinstance(step, dict) and read is not None:
            self._step(st, step, read)

    def _ask(self, st, read, why: str) -> dict | None:
        e = self.e
        image = None
        text = e.text
        try:
            if read is not None and text.profile.vision and e.s.vision != "never":
                image = text.picture(read, None)  # the cloud-picture rule (picture_for), ids drawn on it
        except Exception:  # noqa: BLE001 - no picture: the elements alone
            image = None
        words = sorted(getattr(st.brain, "words", None) or offered(bool(getattr(st.brain, "clicks", False))))
        key = e._task_key(st) or "its key"
        how = (f"press presses {key}" if "press" in words else "each key word presses that key; arrows are held a "
               "moment") + "; click X Y is on a 0-1000 grid"
        lines = step_elements(read, image is not None, e.s.step_max_controls, e.s.step_max_text,
                              e.s.step_text_chars) if read is not None else []
        prompt = "\n".join([
            f"Request: {e._goal or st.goal}",
            f"The fast model's words: {', '.join(words)} ({how})",
            *([f"This is a real-time phase of a longer task; it ends when: {self.until or '(not said)'}"]
              if self.phase else []),
            f"Its instruction now: {self.instruction or '(none)'}",
            f"Finished looks like: {self.finished or '(not said yet)'}",
            f"Its actions so far: {self.actions}. Last results: {' | '.join(st.results[-3:]) or 'none'}",
            f"Why you are asked: {why}",
            f"Window: {st.app} {st.title}".rstrip(),
            "Elements:", *(lines or ["(none read)"]),
        ])
        self.calls += 1
        profile = getattr(e.brain, "profile", None)
        call = e.call_started("planner", profile)
        raw, error = "", ""
        try:
            raw = "".join(e.brain.stream(SYSTEM, prompt, image, e.cancel))
        except Halt:
            raise
        except Exception as ex:  # noqa: BLE001 - a failed look changes nothing
            error = f"{type(ex).__name__}: {ex}"
        finally:
            e.call_ended(call, raw[:300], error=error)
        try:
            data = _extract_json(raw) if raw.strip() else None
        except (ActionParseError, ValueError):
            data = None
        return data if isinstance(data, dict) else None

    def _step(self, st, step: dict, read) -> None:
        """The Planner's one step, through the runner (every guard), with its ActionStart/ActionEnd."""
        e = self.e
        item = parse_line(json.dumps(step))
        if not isinstance(item, Action) or item.kind in ("done", "wait"):
            return
        aid = e.events.next_id()
        said = item.describe()
        e.events(ev.ActionStart(id=aid, said=said, tool=item.kind, target="", point=None, model=e.text.name,
                                by="planner"))
        at = e.clock()
        outcome = "error: not run"
        cursor = bool(getattr(e.k, "real_cursor", False))  # his setting for this run: the cursor where nothing else can
        try:
            if cursor:
                e.runner.real_cursor_lane(True)  # as a step task's own action would have it (the driver's checks hold)
            outcome = e.runner.run(item, read, getattr(e.brain.profile, "coord_scale", 1.0))
        finally:
            if cursor:
                e.runner.real_cursor_lane(False)
            e.events(ev.ActionEnd(id=aid, said=said, ok=succeeded(outcome), cause=_cause(outcome), outcome=outcome,
                                  model=e.text.name, seconds=round(e.clock() - at, 3), point=None))
        e.recent.append(f"[{read.app}] {said} -> {outcome}")
        e.record({"event": "action", "said": said, "action": item.to_dict(), "outcome": outcome, "brain": "planner"})
        e.log(f"🧭 {said} → {outcome}")
