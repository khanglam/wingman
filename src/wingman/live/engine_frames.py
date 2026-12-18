"""The engine's loop for a Reactive model (engine.py): frames of the working window, when the brain may be asked
about one (rate, overlap, settling, privacy for a cloud brain), its events handled on the engine's thread, and each
action through the ActionRunner, with the real cursor as one switch."""

from __future__ import annotations

import math
import queue
import time
from contextlib import nullcontext

import numpy as np

from wingman.actions import Action
from wingman.control import WATCHER_OFF
from wingman.executor import parse_keys
from wingman.live import change, engine_parts
from wingman.live import events as ev
from wingman.live.brains import BrainEvent, Frame, Observation
from wingman.live.engine_parts import (AUTH_FAILURE, CURSOR_QUIET_S, DROP_WORDS, ERRORS_BACKOFF, ERRORS_STOP,
                                       GATING_HEARTBEAT_S, IDLE_AFTER_S, SETTLE_S, STALL_DROPS,
                                       STALL_S, TIMED_WINDOW_S, TYPED_QUIET_S, _cause, _page_key, _pct, _said,
                                       _split, _TaskState, _window_name)
from wingman.live.frames import Shot, pad, view_of
from wingman.perception import Observation as Read
from wingman.runner import succeeded


def _acting(event: BrainEvent) -> bool:
    return event.kind == "action" and event.action is not None and event.action.kind != "wait"


def _secure_why(secure_input_pid) -> str:
    """Why nothing may leave the Mac for secure input ("" when none is on): any process holding it, or it cannot be
    told."""
    try:
        holder = secure_input_pid()
    except Exception:  # noqa: BLE001 - cannot tell: nothing is sent
        return "cannot tell whether a password is being typed"
    return "secure input is on (a password is being typed, or an app such as Terminal keeps it on)" if holder else ""


def sorted_keys(combo: str) -> tuple[int, tuple[str, ...]]:
    code, mods = parse_keys(combo)
    return code, tuple(sorted(mods))


def _shown(obs, shape) -> "np.ndarray":
    """The grid cells (change.py, over the window box obs.box) of the region the model was shown (obs.frame.geometry):
    what its decision can depend on. The whole window when the box or the shown region is not known."""
    rows, cols = shape[:2]
    mask = np.zeros((rows, cols), dtype=bool)
    box = getattr(obs, "box", None)
    geo = obs.frame.geometry if obs.frame is not None else None
    if box is None or box[2] <= 0 or box[3] <= 0 or geo is None:
        mask[:] = True
        return mask
    x, y, w, h = geo.origin_x, geo.origin_y, geo.points_w, geo.points_h
    bx, by, bw, bh = box
    c0, c1 = math.floor((x - bx) / bw * cols), math.ceil((x + w - bx) / bw * cols)
    r0, r1 = math.floor((y - by) / bh * rows), math.ceil((y + h - by) / bh * rows)
    mask[max(r0, 0):max(min(r1, rows), 0), max(c0, 0):max(min(c1, cols), 0)] = True
    return mask


class FramesLoop:
    """Engine methods for a brain that is shown frames (source "frames")."""

    # ------------------------------------------------------------------ a Reactive model: frames, events, actions

    def _emit(self, event: BrainEvent) -> None:
        """An event from a brain on a worker thread: handled on the engine's thread, at once (not at the next
        frame)."""
        self._queue.put(event)
        wake = getattr(self._frames, "wake", None)
        if wake is not None:
            wake()

    def _clear_queue(self) -> None:
        while True:
            try:
                event = self._queue.get_nowait()
            except queue.Empty:
                return
            self._meter(event)  # a call of an earlier run is still paid for

    def _meter(self, event: BrainEvent) -> float:
        """What the call an event ends cost. A hosted client charged it already (models._HttpClient: the ledger);
        a cloud brain that reports its own usage, or its request's size, is charged here, once."""
        usage = event.usage
        if usage is not None and getattr(usage, "charged", None) is not None:
            return usage.charged
        brain = self.reactive
        if brain is None or not brain.cloud or (usage is None and not event.request_tokens):
            return 0.0  # local, or not the end of a call (an early answer: its call is charged when it ends)
        return self.spend.charge(usage, event.request_tokens, profile=getattr(brain, "profile", None),
                                 role="reactive model")

    def _next_frame(self, st: "_TaskState") -> Observation | None:
        """The newest frame, when the brain may be asked about it: on screen, not covered, settled after an action,
        under the request rate and the overlap, and (a cloud brain) private."""
        shot = st.frames.next(st.last_shot, 0.05)
        if shot is None:
            gone = self._working_gone() if st.hosted else ""
            if gone:  # closed or minimised: said, and it waits (paused); never another window by itself
                self._ask_about_window(gone)
                return None
            if not getattr(st.frames, "visible", True):
                self._idle(st, "the window is not on screen")
            return None
        st.last_shot = shot.ts
        st.frame_count += 1
        if shot.stale:  # the task's window covered: brought forward once per task (uncover_target), else waited on
            self.check_covered()
            self._idle(st, "the window is covered, and a covered Chrome window stops painting")
            return None
        changed = st.diff.update(shot)
        st.changed_since_ask |= changed
        watch = getattr(st.brain, "watch", None)
        if watch is not None:
            watch(shot, changed)
        if st.acted_at is not None and shot.ts <= st.acted_at:
            return None  # the app has not shown the action's result yet: a frame from before it is not asked about
        if self.k.gating and st.settling:  # gating on: asked again once a frame differs, or after SETTLE_S
            if not (changed or self.clock() - st.acted_at > SETTLE_S):
                return None
        st.settling = False
        self._panel(st)
        if self.working.his_tab_in_front and st.hosted:  # the last read found one of his tabs in front: not shown
            if not self._back_to_task_tab():
                return None
            self._idle(st, "one of your own tabs was in front: back to my tab")
            return None
        if not self._may_ask(st):
            return None
        # the window as it is in this capture (its title may have changed since the task began); a frame source that
        # cannot name it is taken to show the run's window
        window = shot.window if shot.window is not None else _window_name(st.title)
        box = (shot.x, shot.y, shot.w, shot.h)
        number = getattr(shot, "number", None)
        if st.brain.cloud and st.elements is not None:
            fresh, masked = self._read_with_capture(st, shot, window, box, number)
        else:
            fresh, masked = st.elements.snapshot(window, box, number) if st.elements is not None else (False, [])
        if st.brain.cloud and not self._private_ok(st, fresh):
            return None
        if st.brain.cloud:  # the same rule as every picture off the Mac (yours._cloud_frame_why, picture_for)
            shot = self._cloud_shot(st, shot)
            if shot is None:
                return None
        obs = self._observation(st, shot, masked)
        st.diff.shown()
        st.changed_since_ask = False
        return obs

    def _cloud_shot(self, st, shot: Shot) -> Shot | None:
        """The frame for a cloud brain under the one rule for pictures that leave the Mac (yours._cloud_frame_why):
        his window only for an app he allowed, its tab strip and bookmarks bar blacked out (or nothing sent), nothing
        of a window the task made before its own page loaded. None (said once) when it must not go."""
        from dataclasses import replace

        from wingman.perception import Geometry

        read = st.elements.latest_read() if st.elements is not None else None
        img = shot.image.copy()
        geo = Geometry(img.width, img.height, shot.w, shot.h, shot.x, shot.y)
        why = self._cloud_frame_why(st.pid, read, img, geo, (shot.x, shot.y, shot.w, shot.h))
        if why:
            if st.private != why:
                st.private = why
                self.log(f"🔒 not sending this window to {st.brain.provider}: {why}")
            time.sleep(0.05)
            return None
        return replace(shot, image=img)

    def _read_with_capture(self, st, shot: Shot, window, box, number) -> tuple[bool, list]:
        """For a frame a cloud brain may be sent: a read of the window taken now, with the capture, and a frame
        captured after that read showing the same pixels, so the read's password fields are where the picture shows
        them (a read seconds old may be of a page since scrolled). (fresh, mask) as _Elements.snapshot; not fresh
        when the read fails or the window changed while it was read."""
        try:
            read = st.elements.read_now()
        except Exception:  # noqa: BLE001 - nothing it could be masked from
            return False, []
        if getattr(read, "cut_short", False):  # it ran out of time: a password field may be missing
            return False, []
        after = st.frames.next(time.monotonic(), 0.5)
        if after is None:
            return False, []
        moved = change.moving(change.fingerprint(shot.image), change.fingerprint(after.image))
        if moved is None or moved.any() or (after.x, after.y, after.w, after.h) != box:
            return False, []
        return st.elements.snapshot(window, box, number)

    def _idle(self, st: "_TaskState", why: str) -> None:
        if st.idle != why:
            st.idle = why
            self.log(f"⏸  waiting: {why}")
            self._status("waiting", why)
        time.sleep(0.1)

    def overlap(self, st: "_TaskState") -> int:
        """Requests in flight allowed now: the setting only in a timed phase (an action in the last few seconds),
        and 1 when the spend nears the soft target."""
        brain = st.brain or self.reactive
        if brain.max_inflight <= 1 or self.k.overlap <= 1:
            return 1
        if st.last_action is None or self.clock() - st.last_action > TIMED_WINDOW_S:
            return 1
        if brain.cloud and self.spend.per_hour() >= 0.8 * self.spend.soft:
            if not st.soft_said:
                st.soft_said = True
                self.log(f"💲 near the spend target (${self.spend.soft:.2f}/h): one request at a time")
            return 1
        return min(self.k.overlap, brain.max_inflight)

    def max_hz(self, st: "_TaskState") -> float:
        """The request rate: the setting; with gating off, at most 1 a second after IDLE_AFTER_S with no change; for
        a cloud brain, lower at the soft spend target."""
        hz = self.k.max_hz
        last_change = st.diff.last_change if st.diff is not None else 0.0
        if not self.k.gating and self.clock() - max(last_change, st.started) > IDLE_AFTER_S:
            hz = min(hz, 1.0)
        if (st.brain or self.reactive).cloud:
            rate, soft = self.spend.per_hour(), self.spend.soft
            if rate >= soft > 0:
                hz = min(hz, max(0.5, st.asked_rate() * soft / rate))
                if not st.slow_said:
                    st.slow_said = True
                    self.log(f"💲 at the spend target (${soft:.2f}/h): fewer requests")
        return hz

    def _may_ask(self, st: "_TaskState") -> bool:
        if st.idle:
            st.idle = ""
            self._status("acting", f"reactive model: {st.brain.name}")
        busy = st.brain.inflight()
        n = self.overlap(st)
        if busy >= n:
            return False
        now = self.clock()
        gap = 1.0 / max(self.max_hz(st), 0.01)
        if busy and n > 1:
            gap = max(gap, st.latency() / n)  # stagger the requests in flight across one answer's time
        if st.errors_row:  # a failing brain is asked less and less often
            gap = max(gap, ERRORS_BACKOFF[min(st.errors_row, len(ERRORS_BACKOFF)) - 1])
        if now - st.last_ask < gap:
            return False
        if self.k.gating and not st.changed_since_ask and not st.new_result and now - st.last_ask < GATING_HEARTBEAT_S:
            return False  # nothing changed: asked again only now and then, so a wrong "wait" is not final
        return True

    def _private_ok(self, st: "_TaskState", fresh: bool) -> bool:
        """A cloud brain is sent a frame only when nothing private can be in it: a fresh, whole read of the window
        it captures (to black out password fields; `fresh` is taken with the mask, _Elements.snapshot), no process
        holding secure input (a password is being typed somewhere; Terminal's Secure Keyboard Entry also keeps it on,
        and then nothing is sent either), and none of your typing in the last TYPED_QUIET_S (a password being typed
        may not be in a field it can find)."""
        why = ""
        elements = st.elements
        typed = getattr(self.control, "last_typed", None)
        if elements is None or not fresh:
            why = "cannot read the window it captures to black out password fields"
        elif (secure := _secure_why(self.secure_input_pid)):
            why = secure
        elif typed is not None and time.monotonic() - typed < TYPED_QUIET_S:
            why = "you are typing"
        if why:
            if st.private != why:
                st.private = why
                self.log(f"🔒 not sending this window to {st.brain.provider}: {why}")
            time.sleep(0.05)
            return False
        if elements.empty() and not st.empty_said:
            st.empty_said = True
            self.log(f"🔒 this window shows no accessibility information, so no password field can be blacked out "
                     f"in what is sent to {st.brain.provider}")
        st.private = ""
        return True

    def _observation(self, st, shot: Shot, masked) -> Observation:
        brain = st.brain or self.reactive
        rect = None
        if brain.view == "region":
            roi = st.diff.region(shot)
            rect = pad(roi, 12.0, shot) if roi is not None else None
        px = brain.px if rect is not None or brain.view != "region" else max(brain.px, 256)
        img, geo = view_of(shot, rect, px, masked)
        st.frame_no += 1
        frame = Frame(st.frame_no, img, geo, shot.ts, shot.wall, st.changed_since_ask, rect is not None)
        with self._guidance_lock:
            guidance, version = self.guidance, self.guidance_version
        st.new_result = False
        els = st.elements.latest() if st.elements is not None and getattr(brain, "wants_elements", False) else None
        return Observation(st.goal, guidance, version, list(st.results[-self.k.results:]) if self.k.results else [],
                           frame, els, sent=self.clock(), run=st.run, fp=st.diff._prev,
                           box=(shot.x, shot.y, shot.w, shot.h))

    def _drain(self, st, on_propose_done, final: bool = False) -> None:
        if st.brain is self.text:
            return  # answered as it went (synchronous)
        deadline = self.clock() + (2.0 if final else 0.0)
        while True:
            try:
                event = self._queue.get_nowait()
            except queue.Empty:
                if final and st.brain.inflight() and self.clock() < deadline:
                    time.sleep(0.01)
                    continue
                return
            self._handle(st, event, on_propose_done, final)

    def _handle(self, st, event: BrainEvent, on_propose_done=lambda why: False, final: bool = False) -> None:
        cost = self._meter(event)
        frame = event.obs.frame
        if event.obs.run != st.run:  # a reply to an earlier (stopped, paused or replaced) run: never acted on
            self._drop(st, event, None, "other run")
            return
        if event.kind == "usage":  # the metered end of a call whose answer came earlier
            mine = next((e for e in reversed(list(self.trace)[-20:]) if e.get("sent") == event.obs.sent), None)
            if mine is not None:
                mine["cost"] = cost
                mine["ended"] = event.decided
            return
        entry = {"frame": frame.id if frame else None, "captured": frame.ts if frame else None,
                 "wall": frame.wall if frame else None, "sent": event.obs.sent, "first_token": event.first_token,
                 "decided": event.decided, "kind": event.kind, "raw": event.raw, "cost": cost,
                 "action": event.action.kind if event.action else None, "error": event.error}
        self.trace.append(entry)
        st.answered += 1
        brain = st.brain or self.reactive
        self.events(ev.Call(id=self.events.next_id(), role="reactive model", model=brain.name, cloud=bool(brain.cloud),
                            seconds=round(max(event.decided - event.obs.sent, 0.0), 3), conclusion=event.raw,
                            first_token_s=None if event.first_token is None else
                            round(event.first_token - event.obs.sent, 3), error=event.error[:300]))
        if event.halt == "spend cap":  # the ledger refused the call before it was sent: not the model failing;
            self._capped_run = st.run  # the run stops at the cap with its line (_stop_reason, _summary)
            self._budget_line = event.error.partition(": ")[2] or event.error
            return
        if event.error:
            st.errors += 1
            st.errors_row += 1
            if AUTH_FAILURE.search(event.error):
                if st.auth:  # a reply already on its way when the first said so: said once
                    return
                st.auth = True
                self.log(f"❌ {brain.provider} did not accept the key for the reactive model: check it in Settings "
                         "▸ API keys")
            elif st.errors_row == ERRORS_STOP:
                self.log(f"❌ the reactive model failed {ERRORS_STOP} times in a row ({event.error[:120]}); paused. "
                         "Say resume to try again.")
            elif st.errors in (1, 10) or st.errors % 100 == 0:
                self.log(f"❌ {brain.provider} reactive model failed: {event.error[:160]}")
            return
        st.errors_row = 0
        if event.first_token is not None:
            st.latencies.append(event.decided - event.obs.sent)
            del st.latencies[:-200]
        why = self._too_late(st, event) if not final else "stopping"
        if event.first_token is not None:  # measured after the check: a reply never stretches its own limit
            self.decisions.append(event.decided - event.obs.sent)
            if _acting(event):  # a click answer is several tokens longer than "wait": its own measure
                self.act_decisions.append(event.decided - event.obs.sent)
        if why:
            self._drop(st, event, entry, why)
            if why != "stopping":
                self._stall(st, why)
            return
        if frame is not None:
            st.handled_ts = max(st.handled_ts, frame.ts)
        if not self._act_on(st, event, entry, on_propose_done):
            self._stall(st, "covered")  # refused where the click would land: dropped like a late decision
        else:
            st.kept_at, st.dropped_row, st.stalled = self.clock(), {}, False  # a kept decision ends the stretch

    def _act_on(self, st, event: BrainEvent, entry: dict, on_propose_done) -> bool:
        """A decision that passed the age and change checks, acted on. False when its action was refused because it
        would not land in the task's window (a banner or another window over the point): for the stall signal that
        is a dropped decision, not a kept one."""
        if event.invalid:
            st.invalid += 1
            entry["invalid"] = event.invalid
            if st.invalid in (1, 10) or st.invalid % 100 == 0:
                self.log(f"   (the reactive model's answer was not acted on: {event.invalid}: {event.raw[:40]!r})")
            return True
        if event.kind == "say" and event.text:
            self.log(f"💬 {event.text}")
            self.events(ev.Say(text=event.text))
            return True
        if event.kind == "propose_done":
            entry["proposed_done"] = True
            if on_propose_done(event.text):
                st.done = True
            else:
                self._result(st, "you proposed done; not confirmed, carry on")
            return True
        a = event.action
        if a is None or a.kind == "wait":
            return True
        if st.hosted and not self.task_active:  # an earlier reply in this batch ended the task (a human check)
            self._drop(st, event, entry, "ended")
            return True
        if st.cursor_gone or self._cursor_back(st):  # input of yours since a click with your cursor: no more
            self._drop(st, event, entry, "cursor")
            return True
        if a.kind in ("key", "key_down", "key_up") and not self._set_key(a.keys or self._task_key(st), st):
            self._drop(st, event, entry, "not the set key")  # enforced here, whatever a model or parser emits
            if not st.wrong_key_said:
                st.wrong_key_said = True
                key = self._task_key(st)
                self.log(f"⌨️  not pressing {a.keys or 'a key'}: " +
                         (f"this task's key is {key}" if key else "this task has no key set"))
            return True
        before = getattr(self.runner, "last", None)
        self._act(st, a, event, entry)
        last = getattr(self.runner, "last", None)
        refused = getattr(last[2], "refused", "") if last is not None and last is not before and last[2] else ""
        return refused != "covered"

    def _task_key(self, st=None) -> str:
        """The one key this task may press: the configured key, else the key the Reactive model's prompt offers
        (its `key`); "" when neither says one: then no key at all."""
        brain = (st.brain if st is not None else None) or self.reactive
        return self.k.key or str(getattr(brain, "key", "") or "")

    def _set_key(self, keys: str, st=None) -> bool:
        """`keys` is the task's key (_task_key: the same key and modifiers however written). With no key for the
        task, no key is. In a real-time phase (live/handoff.py) the phase's named keys instead, and only those."""
        phase = getattr(self, "_phase_keys", ())
        if phase:
            return bool(keys) and keys.strip().lower() in phase
        key = self._task_key(st)
        if not key or not keys:
            return False
        try:
            return sorted_keys(keys) == sorted_keys(key)
        except ValueError:  # not a key at all: not the set key
            return False

    def _drop(self, st, event: BrainEvent, entry: dict | None, why: str) -> None:
        """A reply not acted on, counted by reason. A dropped action (a press, a click) is also written as it
        happens, a "reactive_drop" record with the reason (run log, panel) and a line in agent.log, and counted for
        the bench (st.dropped_actions; self.drop_counts, by action kind then reason, across runs, and
        self.drops_by_run, per run): a dropped press can hide a false start. A reply to an earlier run is counted
        against the run it answered (drops_by_run), never in this run's counts.
        A dropped wait changes nothing and is only counted."""
        if entry is not None:
            entry["dropped"] = why
        mine = event.obs.run == st.run  # a reply to an earlier run counts against that run, not this one
        if mine:
            st.drops[why] = st.drops.get(why, 0) + 1
        a = event.action
        if event.kind != "action" or a is None or a.kind == "wait" or event.invalid:
            return
        if mine:
            st.dropped_actions[why] = st.dropped_actions.get(why, 0) + 1
            if a.kind == "key":
                st.dropped_presses += 1
        for counts in (self.drop_counts, self.drops_by_run.setdefault(event.obs.run, {})):
            kind = counts.setdefault(a.kind, {})
            kind[why] = kind.get(why, 0) + 1
        frame = event.obs.frame
        age = round((event.decided - frame.ts) * 1000) if frame is not None and event.decided else None
        self.record({"event": "reactive_drop", "reason": why, "action": a.kind, "keys": a.keys,
                     "point": [a.x, a.y] if a.x is not None else None, "frame": frame.id if frame else None,
                     "age_ms": age, "raw": (event.raw or "")[:60], "run": event.obs.run})
        self.detail(f"   (the reactive model's {a.describe()} was not acted on: {DROP_WORDS.get(why, why)})")

    def max_age(self, acting: bool = False) -> float:
        """The backstop on a reply's age in a timed phase: the setting, or twice this brain's median decision time
        (measured as it runs) when that is longer. For an action, the median of its action replies once there is
        one: with only "wait" (4 characters, ~130 ms on Holo) in the median, every "click X Y" (~340 ms) was "old"
        for 6 s after each action, and a reaction test measured 1.7 s a trial."""
        recent = sorted(self.act_decisions if acting and self.act_decisions else self.decisions)
        p50 = recent[len(recent) // 2] if recent else 0.0
        return max(self.k.max_age, 2 * p50)

    def _too_late(self, st, event: BrainEvent) -> str:
        """Why a reply must not be acted on ("" if it may): its frame is from before the last action ("stale"), its
        frame is older than one whose reply was already handled ("out of order"), the window has visibly changed
        since the frame it decided on ("changed": a GO that went back to Wait; every reply, the first of a run
        too), or, in a timed phase, it is older than max_age() ("old"). Frame differences are used only to reject
        a decision, never to make one."""
        frame = event.obs.frame
        if frame is None:
            return ""
        if st.acted_at is not None and frame.ts <= st.acted_at:
            return "stale"
        if frame.ts < st.handled_ts:
            return "out of order"
        if st.diff is not None and self._changed(st, event.obs, st.diff._prev):
            return "changed"
        if not self._timed(st):
            return ""
        if event.decided - frame.ts > self.max_age(_acting(event)):
            return "old"
        return ""

    def _changed(self, st, obs, now_fp) -> bool:
        """The decision `obs` led to is stale: a cell of the region the model was shown (_shown) differs in the window
        print `now_fp` from the frame it decided on, and that cell was stable before (FrameDiff.noisy: a clock, a
        ticker or an animation that kept changing in the frames leading up to the decision is ignored). A cell that
        was stable and then changed counts wherever it is in what the model saw (a status lamp far from the click
        point). A constantly animated target cannot be protected this way. A difference only ever cancels."""
        diff = st.diff
        if diff is None or obs is None or obs.fp is None or now_fp is None or diff._prev is None:
            return False
        moved = change.moving(obs.fp, now_fp)
        if moved is None:
            return False
        noise = diff.noisy(obs.frame.ts, moved.shape) if obs.frame is not None else np.zeros(moved.shape, bool)
        return bool((moved & ~noise & _shown(obs, moved.shape)).any())

    def _stall(self, st, why: str) -> None:
        """A decision was dropped (`why`): once every decision of the run has been for STALL_S, STALL_DROPS or more
        in a row, a stall is said in one line, written ("reactive" "stall"), shown as the status, and published
        (on_stall) for the Planner side to act on; a cloud model's run pauses with one line instead of spending on it.
        Once per stretch: a decision acted on ends it."""
        st.dropped_row[why] = st.dropped_row.get(why, 0) + 1
        n, since = sum(st.dropped_row.values()), st.started if st.kept_at is None else st.kept_at
        seconds = self.clock() - since
        if st.stalled or n < STALL_DROPS or seconds < STALL_S:
            return
        st.stalled = True
        reasons = ", ".join(f"{DROP_WORDS.get(k, k)} ({v})" for k, v in sorted(st.dropped_row.items(),
                                                                                key=lambda kv: -kv[1]))
        stall = {"event": "reactive", "stage": "stall", "dropped": n, "seconds": round(seconds, 1),
                 "reasons": dict(st.dropped_row), "run": st.run}
        self.log(f"⚠️  stalled: none of the reactive model's last {n} decisions was acted on in {seconds:.0f}s: "
                 f"{reasons}")
        self.record(stall)
        self._status("waiting", f"stalled: none of the last {n} decisions was acted on")
        brain = st.brain or self.reactive
        if brain is not None and brain.cloud:  # not spending on decisions that are all dropped
            st.stall_paused = True  # the run pauses (_stop_reason "stalled"); resume carries on
            self.log(f"⏸  Paused: the reactive model's decisions keep being dropped, so I am not spending more on "
                     f"it ({brain.provider}). Say resume to carry on.")
        self.on_stall(stall)

    def _timed(self, st) -> bool:
        return st.last_action is not None and self.clock() - st.last_action <= TIMED_WINDOW_S

    def _cursor_back(self, st) -> bool:
        """You moved the mouse or pressed a key since a click with your cursor, or macOS switched the input watcher
        off meanwhile (what you did then was not seen, so it counts as your input): it is given back at once."""
        if st.cursor_at is None:
            return False
        if not getattr(self.control, "tap_ok", False):
            self._give_back(st, "the input watcher is off now (macOS switched it off and it did not come back), so "
                                "I cannot see whether you use the mouse or keyboard",
                            then="Restart Wingman to let me use it again.")
            return True
        if getattr(self.control, "lost_at", 0.0) > st.cursor_at:
            self._give_back(st, "macOS switched the input watcher off for a moment, so I could not see whether you "
                                "used the mouse or keyboard")
            return True
        if getattr(self.control, "last_user_input", 0.0) > st.cursor_at:
            self._give_back(st, "you moved the mouse or pressed a key")
            return True
        return False

    def _run_decision(self, st, a: Action, read: Read) -> str:
        """A decision acted on through the runner. A run with no task (st.hosted False: only tests drive one; src
        runs the loop inside a task) is the one path the gate does not refuse for having no task (yours.py)."""
        bare, self._bare_run = self._bare_run, not st.hosted
        try:
            return self.runner.run(a, read)
        finally:
            self._bare_run = bare

    def _act(self, st, a: Action, event: BrainEvent, entry: dict) -> None:
        pid, app, brain = st.pid, st.app, st.brain or self.reactive
        read = (st.elements.latest_read() if st.elements is not None else None) or Read(app=app, elements=[], pid=pid)
        frame = event.obs.frame
        kind = "click_at" if a.kind == "click" and a.element is None else a.kind
        said = _said(a, self._task_key(st))
        aid = self.events.next_id()
        point = (a.x, a.y) if a.x is not None else None
        self.events(ev.ActionStart(id=aid, said=said, tool=a.kind, target="", point=point, model=brain.name,
                                   by="reactive model"))
        acting = self.clock()
        try:
            if st.tools is not None and kind not in st.tools:  # only what its prompt offered, in code
                outcome = f"not done: {a.kind} was not offered to the reactive model"
            elif kind == "click_at":
                outcome = self._cursor_click(st, a, read, frame, event)
            elif a.kind == "key" and (why := self._not_key_window(st, pid)):
                outcome = f"not done: {why}"
            else:
                if a.kind == "key" and not a.keys:
                    a.keys = self._task_key(st)
                read.geometry = frame.geometry if frame is not None else None
                outcome = self._run_decision(st, a, read)
                entry["acting"], entry["acted"] = acting, self.clock()
        except BaseException as e:  # every ActionStart gets its ActionEnd (docs/events.md): a Halt too
            outcome = f"error: {e}"
            self.events(ev.ActionEnd(id=aid, said=said, ok=False, cause=_cause(outcome), outcome=outcome,
                                     model=brain.name, seconds=round(self.clock() - acting, 3), point=point))
            raise
        cloud = "☁ " if brain.cloud else ""
        how = (getattr(self.runner, "last", None) or (None, None, None))[2]
        self.events(ev.ActionEnd(id=aid, said=said, ok=succeeded(outcome), cause=_cause(outcome), outcome=outcome,
                                 lane=getattr(how, "lane", "") or "", method=getattr(how, "method", "") or "",
                                 real_cursor=bool(getattr(how, "took_over", False)) or kind == "click_at" and
                                 succeeded(outcome), model=brain.name, seconds=round(self.clock() - acting, 3),
                                 point=point))
        if outcome.startswith("not done"):
            entry["outcome"] = outcome
            self.runner.detail(f"▶ {a.describe()} (reactive model, frame {frame.id if frame else '?'}) → {outcome}")
            self.record({"event": "action", "said": f"{cloud}{said}", "action": a.to_dict(), "outcome": outcome,
                         "brain": brain.name, "cloud": brain.cloud, "raw": event.raw})
            return
        entry.setdefault("acted", self.clock())
        entry["outcome"] = outcome
        st.acted_at = entry["acted"]
        st.settling = True
        st.last_action = st.acted_at
        st.actions += 1
        self.runner.detail(f"▶ {cloud}{a.describe()} (reactive model, frame {frame.id if frame else '?'}) → {outcome}")
        self.record({"event": "action", "said": f"{cloud}{said}", "action": a.to_dict(), "outcome": outcome,
                     "brain": brain.name, "cloud": brain.cloud, "timing": _split(entry), "raw": event.raw})
        self._result(st, f"{said}: {outcome}")

    def _result(self, st, line: str) -> None:
        st.results.append(line)
        del st.results[:-10]
        st.new_result = True

    def _not_key_window(self, st, pid: int) -> str:
        """A posted key goes to the app's focused window, and in a browser to its selected tab, which may not be the
        one being watched (two Chrome windows, even two with the same title; a new tab, or another tab selected,
        in the watched window): why not to press it now, or "". The window is matched by identity, the focused
        window's number against the captured window's (both of app `pid`), and its page by title: its title less
        an unread counter in brackets (_page_key) must be the title pinned for the run; anything else differing is
        another page. Another page there, or a title that cannot be read, stops the keys and pauses the run with one
        line; resume re-establishes the target (announced), and the next run pins its title. Only when either number
        is unknown are windows matched by title alone (said once). An unknown target never gets keys. Said once per
        run. With a desktop it agrees with the working window's rules (docs/working-window.md): the watched window
        must be the working window, and one of his tabs selected there (R5, by identity, a same-titled one too) gets
        no key. The title rule is stricter than R5 on purpose: the task's own tab navigating to another page pauses
        the Reactive keys (a key at reaction rate into a page the model was not shown), where the text brain may
        carry on there."""
        want = _window_name(st.title)
        watched = getattr(st.frames, "window_id", None)
        pause = False
        if not want and watched is None:
            why = "I do not know which window I am working in, so no key is sent"
        else:
            try:
                have_id = self.focused_window_id(pid) if watched is not None else None
            except Exception:  # noqa: BLE001 - cannot read it: fall back to the title
                have_id = None
            try:
                have = self.key_window(pid)
            except Exception:  # noqa: BLE001 - cannot read it: cannot tell where the key would go
                have = None
            if have_id is not None:
                pinned = st.key_title or st.title or have or ""
                if have_id != watched:
                    why = f'keys would go to another window of the app, not the window I am watching ("{want}")'
                elif self.desktop is not None and self.working.number_for(pid) != watched:
                    why = "the window I am watching is not the window I am working in now, so no key is sent"
                elif self.desktop is not None and self._his_tab_selected(pid, watched):
                    why = ("one of your own tabs is in front in the window I am watching, so no key is sent; paused: "
                           "switch back to my tab and say resume")
                    pause = True
                elif _page_key(have, st.app) is None or _page_key(pinned, st.app) is None:
                    why = ("cannot read which page the window I am watching shows now, so no key is sent; paused: say "
                           "resume to carry on there")
                    pause = True
                elif _page_key(have, st.app) != _page_key(pinned, st.app):
                    why = (f'the window I am watching shows another page now ("{_window_name(have)}", it showed '
                           f'"{_window_name(pinned)}"), so no key is sent; paused: say resume to carry on there')
                    pause = True
                else:
                    st.key_title = pinned
                    st.key_refused = ""
                    return ""
            elif not want:
                why = "I do not know which window I am working in, so no key is sent"
            else:
                if not st.title_only_said:
                    st.title_only_said = True
                    self.log(f'⌨️  matching the window I am watching by its title only ("{want}"): its window '
                             "number is not known")
                if have is not None and _window_name(have) == want:
                    st.key_refused = ""
                    return ""
                why = (f'keys would go to "{_window_name(have)}", not the window I am watching ("{want}")' if have
                       else f'cannot tell which window of the app would get the key; I am watching "{want}"')
        if pause:
            st.window_moved = why
        if st.key_refused != why:
            st.key_refused = why
            self.log(f"⌨️  not pressing: {why}")
        return why

    def focused_window_id(self, pid: int) -> int | None:
        """The number of app `pid`'s focused window (engine_parts._focused_window_id); a seam for tests."""
        return engine_parts._focused_window_id(pid)

    # --- the real cursor: one switch, one place

    def _cursor_click(self, st, a: Action, read: Read, frame: Frame | None, event: BrainEvent | None = None) -> str:
        """A click with no element to press (a canvas, a game): only with the real-cursor switch on and cursor use
        not Never, only with the input watcher running (else the run pauses and says why), never while you are
        using the mouse or keyboard (before it first takes the cursor it says it waits), said once, and given back
        the moment you move the mouse or press a key, also between its check and the click (it never takes it again
        until you say resume). Where it lands is the driver's one rule (lanes.Driver._click_check: the watched
        window, else the task's window, must be the topmost window at the point), checked with this rule just before the pointer is moved
        and again before each mouse-down; the window is also checked for change since the decided frame (`event`)
        just before the pointer is moved, after the window reads and the activation that follow the decision."""
        mode = getattr(self.runner, "mode", "drive")
        if mode == "background":  # cursor use "Never" in Settings wins over the reactive model's switch
            return "not done: it needs your cursor, and cursor use is set to Never in Settings"
        if not self.k.real_cursor:
            return "not done: that needs your real cursor, and the reactive model's real-cursor switch is off"
        if self.cursor_revoked:
            return "not done: you took your cursor back; say resume to let me use it again"
        if a.kind == "click":
            if frame is None or a.x is None:
                return "not done: no point to click"
            a = Action("click_at", x=a.x, y=a.y)
        if mode == "dry_run":
            return self._run_decision(st, a, read)
        driver = getattr(self.runner.executor, "driver", None)
        if driver is None or not hasattr(driver, "set_task_window"):  # nothing would check where the click lands
            return "not done: this executor cannot check where a click with your cursor would land"
        if not getattr(self.control, "tap_ok", False):  # he could not take it back, and Esc Esc would do nothing
            if not st.watcher_off:
                st.watcher_off = True  # the run pauses (_stop_reason "watcher"); resume tries again
                self.log(f"🖱 Not using your cursor: {WATCHER_OFF}. Paused.")
            return "not done: the input watcher is off, so I do not use your cursor"
        checked = time.monotonic()  # the input watcher's clock: input of yours from here on calls the click off
        quiet = getattr(self.control, "user_quiet_for", None)
        if quiet is not None and quiet() < CURSOR_QUIET_S:  # never while you are using it
            if not st.cursor_waiting:
                st.cursor_waiting = True
                self.log("🖱 waiting for you to stop using the mouse and keyboard before I use your cursor")
                self._status("waiting", "for you to stop using the mouse")
            return "not done: waiting for you to stop using the mouse and keyboard"
        st.cursor_waiting = False
        if st.cursor_at is None:
            self.notice("cursor", f"🖱 Using your cursor for clicks in {read.app or 'this window'}: move the mouse or press a key "
                     "to take it back")
            self.record({"event": "cursor", "stage": "take", "app": read.app})
        obs = event.obs if event is not None else None

        def blocked(stage: str = "") -> str:
            """Asked before the foreground lane is entered (lanes.Driver.last_moment, and the etiquette's hook), just
            before the pointer is moved ("move") and just before each mouse-down ("press"): the engine's rule is
            the only one, so the old wait-for-a-quiet-moment-then-click-anyway can never decide. The window is
            compared with the decided frame until the pointer moves; after that, what the pointer's hover changed
            would be taken for a change."""
            if not getattr(self.control, "tap_ok", False):
                return f"{WATCHER_OFF}; I did not click"
            if getattr(self.control, "lost_at", 0.0) > checked:
                return "macOS switched the input watcher off for a moment, so I did not click"
            if getattr(self.control, "last_user_input", 0.0) > checked:
                return "you used the mouse or keyboard, so I did not click"
            if stage != "press" and obs is not None and obs.frame is not None and st.frames is not None:
                shot = st.frames.next(obs.frame.ts, 0.0)  # the newest frame since the one it decided on
                if shot is not None and self._changed(st, obs, change.fingerprint(shot.image)):
                    return "the window changed since the frame I decided on, so I did not click"
            return ""

        task_window, withheld = driver.task_window, getattr(driver, "window_withheld", False)
        watched = getattr(st.frames, "window_id", None)
        if self.desktop is not None:  # the driver's task window is the working window (_sync_task_window)
            if watched is not None and watched != task_window and not withheld:
                return ("not done: the window I am watching is not the window I am working in now; I will watch "
                        "that one and decide again")
        self.runner.real_cursor_lane(True)
        driver.last_moment = blocked
        if self.desktop is None and watched is not None:
            driver.set_task_window(watched)  # no working window to follow: the watched window is the task's
        try:
            with self.foreground.only_if(blocked) if self.foreground is not None else nullcontext():
                outcome = self._run_decision(st, a, read)
        finally:
            self.runner.real_cursor_lane(False)
            driver.last_moment = None
            if self.desktop is None:
                driver.set_task_window(task_window, withheld=withheld)
        st.cursor_at = checked  # Wingman's own events are tagged: any input of yours after the check is you
        return outcome

    def _give_back(self, st, why: str, then: str = "Say resume to let me use it again.") -> None:
        self.cursor_revoked = True
        st.cursor_gone = True
        st.cursor_at = None
        self.notice("cursor", f"🖱 Gave your cursor back ({why}). {then}")
        self.record({"event": "cursor", "stage": "give_back", "why": why})

    # --- reporting

    def _panel(self, st, force: bool = False) -> None:
        now = self.clock()
        if not force and now - st.panel_at < 2.0:
            return
        st.panel_at = now
        self._notify({"event": "reactive", "stage": "running", **self.badge()})
        brain = st.brain or self.reactive
        if brain is not None and brain.cloud:
            self.events(ev.Spend(model=brain.name, cost=round(self.spend.total, 4),
                                 per_hour=round(self.spend.per_hour(), 3)))

    def badge(self) -> dict:
        brain = self.reactive
        b = {"brain": brain.name, "provider": brain.provider, "cloud": brain.cloud}
        if brain.cloud:
            b.update(cost=round(self.spend.total, 4), per_hour=round(self.spend.per_hour(), 3))
        return b

    def _summary(self, st, reason: str) -> None:
        elapsed = max(self.clock() - st.started, 1e-6)
        lat = sorted(st.latencies)
        rec = {"event": "reactive", "stage": "end", "reason": reason, "seconds": round(elapsed, 2),
               "frames": st.frame_count, "frames_changed": st.diff.changes, "asked": st.asked,
               "answered": st.answered, "actions": st.actions, "dropped_stale": st.drops.get("stale", 0),
               "dropped": dict(st.drops), "dropped_actions": dict(st.dropped_actions),
               "dropped_presses": st.dropped_presses, "max_age": round(self.max_age(), 3), "invalid": st.invalid,
               "errors": st.errors, "frames_per_s": round(st.frame_count / elapsed, 2),
               "answered_per_s": round(st.answered / elapsed, 2),
               "latency_p50": _pct(lat, 0.5), "latency_p90": _pct(lat, 0.9), **self.badge()}
        if st.brain.cloud:
            rec.update(cost=round(self.spend.task_total, 6), session_cost=round(self.spend.total, 6),
                       calls=self.spend.calls, estimated_calls=self.spend.estimated, tokens_in=self.spend.tokens_in,
                       tokens_cached=self.spend.tokens_cached, tokens_out=self.spend.tokens_out)
        self.record(rec)
        if reason == "budget":
            self._say_spend(self._budget_line or self.spend.blocked(getattr(st.brain, "profile", None))
                            or "⏸  Paused: a spend cap is reached. Say resume to carry on.")

    def _protect_for_task(self, pid: int | None) -> None:
        """A Reactive run of a task: the app's other windows (your own pages and tabs) are kept out (_guard), as
        while a task sets itself up. With a desktop they already are, by identity (_guard_pages: every task, both
        brains); titles are matched only without one."""
        if self.desktop is not None or self.windows is None or pid is None:
            return
        try:
            titles = set(self.windows.titles(pid)) - {self.target_title}
        except Exception:  # noqa: BLE001
            titles = set()
        if titles and self._user_pages is None:
            self._user_pages = (pid, titles, None)
