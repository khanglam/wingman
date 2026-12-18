"""Ongoing tasks: requests with no finish ("grind until I stop you", "for two hours", "keep doing X and get better at
it"). Nothing verifies them as "done"; they end when you stop them, at the time limit the request gave, or on a hard
failure. While one runs:

- what to measure is proposed at the start (tracking.py: numbers on screen, read from elements or a screen region)
  and sampled as it works (element trackers every pass, region trackers every `track_seconds` of work);
- every `checkpoint_minutes` of work, and early when the tracked number stalls or a tracker is lost, a checkpoint:
  facts read off the run's actions become notes (lessons.derive_facts), the deliberate model summarises the stretch,
  adds notes that cite what was observed, confirms or retires notes, and rewrites the strategy page if the numbers
  say so; a strategy version doing clearly worse than an earlier one is rolled back; the step history is compacted
  so the prompt does not grow with the session; the logs rotate; one plain line goes to the live log ("10 min: 420
  XP/min, up from 310. ...");
- the state (goal, place, strategy version, trackers and their numbers, the last checkpoint, notes pending) is saved
  atomically to <home>/ongoing.json, so `wingman resume` (or "resume" typed in the panel) carries on after a crash.

Time counts only while it works: a pause (you took over, a failure) is not part of any rate.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

from wingman import author, strategy
from wingman.lessons import RunFacts, plain_words, scope_site
from wingman.live.timeline import plain
from wingman.models import leaves_mac
from wingman.tracking import TrackerSpec, Tracking, crop_region, read_elements

if TYPE_CHECKING:
    from wingman.live.skill_driver import SkillDriver, Task

STATE_FILE = "ongoing.json"
MAX_GAP = 20.0            # seconds: a longer gap between two looks is not counted as work (a pause, a long call)
EARLY_SPACING = 120.0     # an early checkpoint (a stall, a lost tracker) at most this often, in seconds of work
SAVE_EVERY = 30.0         # the state file is rewritten at most this often between checkpoints
KEEP_RECENT = 8           # lines of step history kept at a checkpoint (the rest becomes one summary line)
HISTORY = 48              # checkpoint lines kept
TRACK_SAID = re.compile(r"\b(?:track|count|measure|keep track of|keep an eye on|watch)\s+(?:the |my |how much |"
                        r"how many )?(?P<what>[a-z][\w ]{1,30}?)(?:\s+too|\s+as well|\s+instead)?[.!]*$", re.IGNORECASE)


def state_path(home: Path) -> Path:
    return Path(home) / STATE_FILE


def load_state(home: Path) -> dict | None:
    try:
        data = json.loads(state_path(home).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("goal") else None


def clear_state(home: Path) -> None:
    try:
        state_path(home).unlink()
    except OSError:
        pass


def atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False, default=str)
    os.replace(tmp, path)


class Ongoing:
    def __init__(self, driver: "SkillDriver", task: "Task", minutes: float = 0.0, saved: dict | None = None):
        s = driver.session.s
        self.driver, self.task = driver, task
        self.goal = task.goal
        self.minutes = float(minutes or 0.0)
        self.every = max(60.0, s.checkpoint_minutes * 60)
        self.active = 0.0
        self.last_tick: float | None = None
        self.last_cp = 0.0
        self.last_early = -EARLY_SPACING
        self.checkpoints = 0
        self.app = self.site = ""
        self.goal_kind = ""
        self.key = ""
        self.strategy_text, self.strategy_v, self.strategy_local = "", 0, False
        self.unit = ""
        self.started_wall = time.time()
        run_dir = getattr(driver.session, "run_dir", None)
        self.tracking = Tracking(run_dir / "tracked.jsonl" if run_dir is not None else None)
        self.region_at: dict[str, float] = {}
        self.checks: deque = deque(maxlen=20)
        self.summary = ""
        self.history: deque = deque(maxlen=HISTORY)
        self.advisor_calls: deque = deque(maxlen=200)
        self.pending: list[dict] = []  # notes a checkpoint could not write yet (no memory, or an error)
        self.began = False
        self.trace_from = 0
        self.saved_at = -SAVE_EVERY
        self.took_over = 0.0
        if saved:
            self._restore(saved)

    # ------------------------------------------------------------------ persistence

    def to_json(self) -> dict:
        run_dir = getattr(self.driver.session, "run_dir", None)
        return {"goal": self.goal, "requests": list(self.task.requests), "minutes": self.minutes,
                "active_s": round(self.active, 1), "last_checkpoint_s": round(self.last_cp, 1),
                "checkpoints": self.checkpoints, "app": self.app, "site": self.site, "title": self.driver.session.target_title,
                "goal_kind": self.goal_kind, "strategy_key": self.key, "strategy_v": self.strategy_v,
                "unit": self.unit, "trackers": self.tracking.to_json(), "summary": self.summary,
                "history": list(self.history), "notes_pending": self.pending[-20:],
                "advisor_calls": list(self.advisor_calls), "run_dir": str(run_dir) if run_dir else "",
                "started_wall": self.started_wall, "saved_wall": time.time()}

    def _restore(self, d: dict) -> None:
        self.minutes = float(d.get("minutes") or 0.0)
        self.active = float(d.get("active_s") or 0.0)
        self.last_cp = float(d.get("last_checkpoint_s") or 0.0)
        self.checkpoints = int(d.get("checkpoints") or 0)
        self.app, self.site = d.get("app") or "", d.get("site") or ""
        self.goal_kind, self.key = d.get("goal_kind") or "", d.get("strategy_key") or ""
        self.strategy_v, self.unit = int(d.get("strategy_v") or 0), d.get("unit") or ""
        self.summary = d.get("summary") or ""
        self.history.extend(d.get("history") or [])
        self.pending = list(d.get("notes_pending") or [])
        self.advisor_calls.extend(float(t) for t in d.get("advisor_calls") or [])
        self.started_wall = float(d.get("started_wall") or time.time())
        path = self.tracking.path
        self.tracking = Tracking.from_json(d.get("trackers") or {}, path)
        for st in self.tracking.states.values():
            st.seg_from = self.active
            st.last_at = st.since_gain = self.active
        primary = self.tracking.primary()  # what was already credited to the strategy pages before the crash
        self._credited = {k: tuple(v) for k, v in (primary.by_version if primary is not None else {}).items()}
        if self.key:
            self._load_strategy()
        self.began = bool(self.app)

    def save(self, force: bool = False) -> None:
        if not force and self.active - self.saved_at < SAVE_EVERY:
            return
        home = self.driver.session.s.home
        if home is None or self.driver.session.dry_run:
            return
        self.saved_at = self.active
        try:
            atomic_write(state_path(home), self.to_json())
        except OSError as e:
            self.driver.session.detail(f"(could not save the long task's state: {e})")

    def finish(self) -> None:
        """The task ended (your stop, the time limit, a hard failure): the last stretch is credited to the strategy,
        what was used is marked, and the saved state is removed (nothing to resume)."""
        self._record_strategy()
        home = self.driver.session.s.home
        if home is not None:
            clear_state(home)

    # ------------------------------------------------------------------ time

    def tick(self, now: float) -> float:
        """Count work time since the last look (gaps over MAX_GAP are not work). Returns the seconds added."""
        if self.last_tick is None:
            self.last_tick = now
            return 0.0
        dt = min(max(now - self.last_tick, 0.0), MAX_GAP)
        self.last_tick = now
        self.active += dt
        self.tracking.tick(self.strategy_v, dt)
        return dt

    def paused(self) -> None:
        """A pause began: the time until the next look is not work."""
        self.last_tick = None

    def over(self) -> bool:
        return self.minutes > 0 and self.active >= self.minutes * 60

    def advisor_left(self) -> int:
        """Advisor calls still allowed in the last hour (settings.advisor_calls_per_hour)."""
        now = time.time()
        while self.advisor_calls and now - self.advisor_calls[0] > 3600:
            self.advisor_calls.popleft()
        return max(0, self.driver.session.s.advisor_calls_per_hour - len(self.advisor_calls))

    def count_advisor(self) -> None:
        self.advisor_calls.append(time.time())

    # ------------------------------------------------------------------ the prompt

    def rule(self) -> str:
        """For the stable part of the step prompt: this task has no finish."""
        until = ""
        if self.minutes:
            left = max(0.0, self.minutes - self.active / 60)
            until = f" (about {left:.0f} of {self.minutes:.0f} minutes left at the last checkpoint)"
        return ("THIS TASK HAS NO FINISH: keep at it until the user stops you" + until + ". Never write "
                '"complete": true. Get better at it: follow YOUR STRATEGY and the NOTES, and try what they suggest.')

    def strategy_block(self, off_machine: bool) -> str:
        """The strategy page for the step prompt: none for a model off this Mac when it is local (strategy.Version)."""
        if not self.strategy_text or (off_machine and self.strategy_local):
            return ""
        return f"YOUR STRATEGY (v{self.strategy_v}):\n{self.strategy_text}"

    def _load_strategy(self) -> None:
        cur = self._book().current(self.key)
        self.strategy_text, self.strategy_v, self.strategy_local = \
            (cur.text, cur.v, cur.local) if cur is not None else ("", 0, False)

    def tracked_line(self) -> str:
        return self.tracking.line(self.active)

    # ------------------------------------------------------------------ start

    def begin(self, obs, image_jpeg: bytes | None = None, geometry=None, origin=None, shot=None) -> None:
        """First look of the task: where it is, what to track, the strategy page for here and this kind of goal."""
        sess = self.driver.session
        self.began = True
        self.app = obs.app or self.task.app
        self.site = scope_site(obs, sess.target_title or "")
        self._origin, self._shot = origin, shot
        specs, kind = self._propose(obs, image_jpeg, geometry)
        self._shot = None  # not kept: a full window capture
        self.goal_kind = strategy.goal_kind(self.goal, kind)
        self.key = strategy.key_of(" · ".join(p for p in (self.app, self.site) if p), self.goal_kind)
        self._load_strategy()
        for spec in specs:
            self.tracking.add(spec)
        self.unit = specs[0].name if specs else ""
        names = ", ".join(sp.name + (" (from the screen's pixels)" if sp.region else "") for sp in specs) or "nothing"
        limit = f" for {self.minutes:.0f} min" if self.minutes else " until you stop it"
        sess.log(f"🔁 This task has no finish: working{limit}. Tracking {names}; a checkpoint every "
                 f"{self.every / 60:.0f} min.")
        if self.strategy_text:
            sess.log(f"🧭 Strategy v{self.strategy_v} for here: {plain(self.strategy_text, 160)}")
        sess.record_event({"event": "ongoing", "stage": "start", "minutes": self.minutes, "app": self.app,
                           "site": self.site, "goal_kind": self.goal_kind, "strategy_v": self.strategy_v,
                           "trackers": [vars(sp) for sp in specs]})
        self.save(force=True)

    def _propose(self, obs, image_jpeg, geometry, asked: str = "") -> tuple[list[TrackerSpec], str]:
        driver = self.driver
        client = driver.deliberate or driver.triager
        if client is None:
            return [], ""
        from wingman.live.protocol import step_elements

        screen = "\n".join(step_elements(obs, False, 60, 40)) or "(no readable elements)"
        vision = getattr(getattr(client, "profile", None), "vision", False)
        try:
            plan = author.propose_tracking(client, self.goal, screen, obs.app,
                                           image_jpeg if vision and _few_numbers(obs) else None, asked)
        except Exception as e:  # noqa: BLE001 - nothing tracked: checkpoints still run, judged by the model
            driver.session.detail(f"(no tracking proposal: {e})")
            return [], ""
        specs = []
        for t in plan.track:
            spec = TrackerSpec(t["name"], t["label"], better=t["better"], by="you" if asked else "model")
            if read_elements(spec, obs.elements)[0] is None:  # not in the elements: a region of the window
                box = self._locate(spec.label) or _to_window_box(t.get("box"), geometry,
                                                                 getattr(self, "_origin", None))
                if box is None:
                    driver.session.detail(f"(not tracking {t['name']}: it is not in the elements and no region was given)")
                    continue
                spec.box = box
            specs.append(spec)
        driver.session.record_event({"event": "ongoing", "stage": "track", "proposed": plan.track,
                                     "goal_kind": plan.goal_kind, "asked": asked or None,
                                     "kept": [vars(sp) for sp in specs]})
        return specs, plan.goal_kind

    def _locate(self, label: str) -> list | None:
        """The label's line of text found in a capture of the window by the digit reader (Vision): [x, y, w, h] in
        window points, or None. Preferred to the model's box: the local model rarely gives one (measured)."""
        shot = getattr(self, "_shot", None)
        if shot is None or not label:
            return None
        image, (_, _, ww, _) = shot
        try:
            box = self.driver.digit_reader().locate(image, label)
        except Exception:  # noqa: BLE001 - no reader: the model's box, if any
            return None
        if box is None:
            return None
        scale = image.width / ww if ww else 1.0
        x, y, w, h = (v / scale for v in box)
        w = min(w * 1.6, ww - x) if ww else w * 1.6  # room for the number to grow by a digit or two
        return [round(x, 1), round(y, 1), round(w, 1), round(h, 1)]

    def track_request(self, text: str, obs, image_jpeg=None, geometry=None, origin=None) -> bool:
        """"track gold too": the user names something to track. True if it was taken as that."""
        m = TRACK_SAID.search(" ".join((text or "").split()))
        if not m:
            return False
        self._origin = origin or getattr(self, "_origin", None)
        specs, _ = self._propose(obs, image_jpeg, geometry, asked=m.group("what"))
        for spec in specs:
            self.tracking.add(spec)
        if specs:
            self.driver.session.log(f"📈 Now also tracking {', '.join(sp.name for sp in specs)}")
        return bool(specs)

    # ------------------------------------------------------------------ each look

    def on_pass(self, obs, now: float, grab=None) -> None:
        """A look at the screen: count the time, read the trackers (element ones every look, region ones every
        track_seconds of work), keep the check line, save the state now and then."""
        self.tick(now)
        s = self.driver.session.s
        for name, st in self.tracking.states.items():
            if not st.spec.region:
                value, raw = read_elements(st.spec, obs.elements)
                self.tracking.sample(name, value, self.active, self.strategy_v, raw)
            elif self.active - self.region_at.get(name, -1e9) >= s.track_seconds and grab is not None:
                self.region_at[name] = self.active
                value, raw = self._read_region(st.spec, obs, grab)
                self.tracking.sample(name, value, self.active, self.strategy_v, raw)
        self.save()

    def _read_region(self, spec: TrackerSpec, obs, grab) -> tuple[float | None, str]:
        from wingman.tracking import parse_number

        try:
            shot = grab(obs.pid)
        except Exception:  # noqa: BLE001 - an unreadable sample
            shot = None
        if shot is None:
            return None, ""
        image, (_, _, ww, _) = shot
        scale = image.width / ww if ww else 1.0
        try:
            text = self.driver.digit_reader().read(crop_region(image, scale, spec.box))
        except Exception as e:  # noqa: BLE001
            return None, f"reader failed: {e}"[:60]
        return parse_number(text, spec.label), text

    def checked(self, text: str) -> None:
        if text:
            self.checks.append(text)

    # ------------------------------------------------------------------ checkpoints

    def due(self) -> str:
        """Why a checkpoint is due now, or "": the interval of work, or (at most every EARLY_SPACING s) the tracked
        number stalling or a tracker that can no longer be read."""
        if not self.began:
            return ""
        if self.active - self.last_cp >= self.every:
            return "interval"
        if self.active - max(self.last_cp, self.last_early) < EARLY_SPACING:
            return ""
        primary = self.tracking.primary()
        if primary is not None and primary.stalled(self.active) and self.active - self.last_cp >= EARLY_SPACING:
            return "stalled"
        if self.tracking.lost():
            return "lost tracker"
        return ""

    def checkpoint(self, reason: str, obs=None) -> str:
        """Summarise, take notes, maybe revise the strategy, compact, rotate, save. Returns the live-log line."""
        sess, driver, task = self.driver.session, self.driver, self.task
        if reason != "interval":
            self.last_early = self.active
        minutes = self.active / 60
        numbers = self.tracking.segment(self.active)
        prev = self.history[-1] if self.history else None
        primary = self.tracking.primary()
        rate = numbers.get(primary.spec.name, {}).get("rate") if primary is not None else None
        progressed = bool(rate and rate > 0) if primary is not None else True
        self._record_strategy()
        segment = task.trace[self.trace_from:]
        run = getattr(sess, "run_dir", None)
        run_id = run.name if run is not None else time.strftime("%Y%m%d-%H%M%S")
        facts_added = self._learn_facts(segment, progressed, run_id)
        happened = self._happened(segment)
        cp = author.Checkpoint()
        client = driver.deliberate
        store = driver.memory.lesson_store if driver.memory is not None and driver._learning else None
        notes: list[tuple[str, str]] = []
        local = False  # the checkpoint's prompt had something kept local in it: so is whatever it writes
        rolled = self._book().rollback_if_worse(self.key) if self.key else None
        if rolled is not None:
            self._load_strategy()
        elif client is not None:
            writer = self._writer(client)
            off_machine = leaves_mac(writer)
            notes, local = self._notes_for_prompt(off_machine)
            page = "" if off_machine and self.strategy_local else self.strategy_text
            local = local or (bool(page) and self.strategy_local)
            screen = "\n".join(_screen_lines(obs)) if obs is not None else ""
            prompt = author.checkpoint_prompt(self.goal, page, _numbers_text(numbers, self.history),
                                              happened, screen, [f"[{i}] {t}" for i, t in notes], self.app,
                                              [u["text"] for u in task.utterances[-5:]])
            sess._status("thinking", "checkpoint")
            try:
                cp = author.checkpoint(writer, prompt)
            except Exception as e:  # noqa: BLE001 - the numbers and facts are kept; the notes wait
                sess.detail(f"(checkpoint model call failed: {e})")
        for n in cp.notes:
            n["local"] = local
        added = self._apply(cp, notes, happened, screen_text="\n".join(_screen_lines(obs)) if obs else "",
                            store=store, run_id=run_id)
        revised = ""
        if rolled is None and cp.strategy and self._should_revise(numbers, primary, prev):
            v = self._book().write(self.key, " · ".join(p for p in (self.app, self.site) if p), self.goal_kind,
                                   cp.strategy, "advisor" if getattr(self, "_by_advisor", False) else "deliberate",
                                   cp.now or cp.summary, self.unit, local=local)
            self.strategy_text, self.strategy_v, self.strategy_local = v.text, v.v, v.local
            revised = f"v{v.v}"
        self.checkpoints += 1
        self.last_cp = self.active
        self.trace_from = 0
        line = self._line(minutes, numbers, primary, prev, rolled, revised, cp)
        # What later prompts carry (the step history, the task's ending) leaves out a local checkpoint's own words.
        told = cp if not local else author.Checkpoint()
        self.history.append({"minutes": round(minutes, 1), "rate": rate, "strategy_v": self.strategy_v,
                             "line": line, "reason": reason})
        if told.summary:
            self.summary = (self.summary + " " + told.summary).strip()[-600:]
        shared = self._line(minutes, numbers, primary, prev, rolled, revised, told)
        sess.compact_history(f"(checkpoint at {minutes:.0f} min: {plain(told.summary or shared, 200)})", KEEP_RECENT)
        del task.trace[:-20]
        sess.rotate_logs(self.checkpoints)
        sess.save_shot("checkpoint")
        if progressed:
            driver.reset_ladder()
        sess.log(f"📈 {line}")
        sess.record_event({"event": "checkpoint", "n": self.checkpoints, "reason": reason, "minutes": round(minutes, 2),
                           "numbers": numbers, "line": line, "summary": cp.summary, "notes_added": added,
                           "facts_added": facts_added, "confirmed": cp.confirm, "retired": list(cp.retire),
                           "strategy_v": self.strategy_v, "revised": revised,
                           "rolled_back": [rolled[0].v, rolled[1].v] if rolled else None})
        self.save(force=True)
        return line

    def _writer(self, client):
        """Who writes the checkpoint: the advisor when it is set up, allowed now and the number stalled twice in a row
        (within its per-hour budget), else the deliberate model."""
        self._by_advisor = False
        stalls = [h for h in list(self.history)[-2:] if not h.get("rate")]
        if len(stalls) < 2 or self.advisor_left() <= 0:
            return client
        choice = self.driver._advisor("advice")
        if choice is None:
            return client
        self._by_advisor = True
        self.count_advisor()
        return self.driver.advisor.client(choice.profile)

    def _should_revise(self, numbers: dict, primary, prev: dict | None) -> bool:
        """The numbers say the strategy should change: there is none yet, nothing is tracked (the model judges), the
        rate is 0, or it fell by more than strategy.ROLLBACK_MARGIN since the last checkpoint."""
        if not self.strategy_text or primary is None:
            return True
        rate = numbers.get(primary.spec.name, {}).get("rate") or 0.0
        if rate <= 0:
            return True
        before = (prev or {}).get("rate")
        return bool(before) and rate < before * (1 - strategy.ROLLBACK_MARGIN)

    def _record_strategy(self) -> None:
        primary = self.tracking.primary()
        if not self.key or not self.strategy_v or primary is None:
            return
        acc = primary.by_version.get(str(self.strategy_v))
        done = getattr(self, "_credited", {}).get(str(self.strategy_v), (0.0, 0.0))
        if not acc:
            return
        gain, secs = acc[0] - done[0], acc[1] - done[1]
        if secs > 0:
            self._book().record(self.key, self.strategy_v, gain, secs)
            self._credited = {**getattr(self, "_credited", {}), str(self.strategy_v): (acc[0], acc[1])}

    def _learn_facts(self, segment: list, progressed: bool, run_id: str) -> int:
        """Facts read off this stretch's actions (lessons.derive_facts), learned like a run's: a stretch that made
        progress counts as a success for the lessons it was shown."""
        driver = self.driver
        if driver.memory is None or not driver._learning or not segment:
            return 0
        run = RunFacts(run=run_id, app=self.app, goal=self.goal, success=progressed,
                       outcome=("PROGRESS: " if progressed else "NO PROGRESS: ") + f"checkpoint {self.checkpoints + 1}",
                       steps=list(segment), site=self.task.site, shown=list(self.task.shown_lessons))
        try:
            learned = driver.memory.lesson_store.learn(run)
        except Exception as e:  # noqa: BLE001
            driver.session.detail(f"(no facts from this stretch: {e})")
            return 0
        return len(learned.added)

    def _notes_for_prompt(self, off_machine: bool) -> tuple[list[tuple[str, str]], bool]:
        """(id, text) of the notes the checkpoint may confirm or retire: those for here most relevant to the goal, as
        its writer may be told them; and whether any of them is kept local."""
        driver = self.driver
        if driver.memory is None:
            return [], False
        from wingman.notebook import notebook_for

        got = notebook_for(driver.session.s.home).retrieve(
            self.app, self.site, [self.goal, self.strategy_text, " ".join(self.checks)], budget=900, limit=20,
            off_machine=off_machine)
        return list(zip(got.ids, got.texts)), got.local

    def _happened(self, segment: list) -> list[str]:
        sess = self.driver.session
        lines = [s.event() for s in segment[-25:]]
        lines += [f"its look: {c}" for c in list(self.checks)[-8:]]
        lines += [f"noted: {e}" for e in list(self.tracking.events)[-6:]]
        if self.took_over:
            lines.append(f"the user took over for {self.took_over:.0f} s")
            self.took_over = 0.0
        lines += [r for r in sess.recent[self.task.recent_start:][-10:] if "->" in r and r not in lines]
        return lines

    def _apply(self, cp: "author.Checkpoint", notes: list[tuple[str, str]], happened: list[str], screen_text: str,
               store, run_id: str) -> list[str]:
        """Write the checkpoint's notes (each must cite words found in what happened or on the screen), confirm and
        retire by id (only ids it was shown)."""
        if store is None:
            self.pending.extend(cp.notes)
            self.pending = self.pending[-20:]
            return []
        evidence = plain_words(" ".join(happened) + " " + screen_text + " " + json.dumps(self.tracking.to_json()))
        added = []
        for n in self.pending + cp.notes:
            cites = [c for c in n.get("cites", []) if plain_words(c) and plain_words(c) in evidence]
            if not cites:
                self.driver.session.detail(f"(note not kept, it cites nothing observed: {n.get('text', '')[:80]})")
                continue
            note, new = store.add_note(self.app, self.site, n["text"], n.get("tags"), "", "note", run_id,
                                       [f"cited: {c}" for c in cites], local=bool(n.get("local")))
            if note is not None and new:
                added.append(note.text)
        self.pending = []
        shown = {i for i, _ in notes}
        store.touch(confirm=[i for i in cp.confirm if i in shown],
                    retire={i: w for i, w in cp.retire.items() if i in shown}, run=run_id)
        return added

    def _line(self, minutes, numbers, primary, prev, rolled, revised, cp) -> str:
        """'10 min: 420 XP/min, up from 310. Now grinding the east cave because it gives more per fight.'"""
        head = f"{minutes:.0f} min"
        if primary is not None and primary.spec.name in numbers:
            rate = numbers[primary.spec.name]["rate"] or 0.0
            head += f": {rate:.0f} {primary.spec.name}/min"
            before = (prev or {}).get("rate")
            if before:
                word = "up" if rate > before * 1.05 else "down" if rate < before * 0.95 else "about the same as"
                head += f", {word} from {before:.0f}" if word != "about the same as" else f", about the same as before"
        parts = [head + "."]
        if rolled is not None:
            parts.append(f"Back to strategy v{rolled[1].v}: v{rolled[0].v} gave {rolled[0].rate:.0f}/min against "
                         f"{rolled[1].rate:.0f}.")
        elif revised:
            parts.append(f"New strategy {revised}.")
        if cp.now:
            parts.append(plain(cp.now[:1].upper() + cp.now[1:], 140).rstrip(".") + ".")
        return " ".join(parts)

    def _book(self) -> strategy.StrategyBook:
        return strategy.StrategyBook(self.driver.session.s.home)


def _few_numbers(obs) -> bool:
    """The elements show (almost) no numbers: what to track has to be found in the screenshot."""
    return sum(1 for e in obs.elements if re.search(r"\d", f"{e.label} {e.value}")) < 2


def _to_window_box(box, geometry, origin) -> list | None:
    """[x0, y0, x1, y1] in screenshot pixels -> [x, y, w, h] in points relative to the window's top-left corner
    (`origin`, in screen points), so the region follows the window if it moves."""
    if not box or geometry is None or origin is None:
        return None
    x0, y0 = geometry.to_points(box[0], box[1])
    x1, y1 = geometry.to_points(box[2], box[3])
    return [round(x0 - origin[0], 1), round(y0 - origin[1], 1), round(x1 - x0, 1), round(y1 - y0, 1)]


def _screen_lines(obs) -> list[str]:
    from wingman.live.protocol import step_elements

    return step_elements(obs, False, 40, 30) if obs is not None else []


def _numbers_text(numbers: dict, history) -> str:
    lines = []
    for name, n in numbers.items():
        lines.append(f"{name}: now {n['last']}, {n['rate']} per minute in this stretch, {n['overall']} per minute over "
                     f"the whole task" + (" (STALLED: no growth for 3 minutes)" if n.get("stalled") else ""))
    for h in list(history)[-6:]:
        lines.append(f"at {h['minutes']} min: {h.get('rate')} per minute under strategy v{h.get('strategy_v')}")
    return "\n".join(lines)
