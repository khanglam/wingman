"""The engine's loop for a Reactive model (engine.py): frames of the working window, when the brain may be asked
about one (rate, overlap, settling, privacy for a cloud brain), its events handled on the engine's thread, and each
action through the ActionRunner, with the real cursor as one switch."""

from __future__ import annotations

import queue
import time

from wingman.actions import Action
from wingman.live import change
from wingman.live import events as ev
from wingman.live.brains import BrainEvent, Frame, Observation
from wingman.live.engine_parts import (AUTH_FAILURE, CURSOR_QUIET_S, ERRORS_BACKOFF, ERRORS_STOP, GATING_HEARTBEAT_S,
                                       IDLE_AFTER_S, SETTLE_S, TIMED_WINDOW_S, TYPED_QUIET_S, _cause, _pct, _said,
                                       _split, _TaskState, _window_name)
from wingman.live.frames import Shot, pad, view_of
from wingman.perception import Observation as Read
from wingman.runner import succeeded


def _secure_why(secure_input_pid) -> str:
    """Why nothing may leave the Mac for secure input ("" when none is on): any process holding it, or it cannot be
    told."""
    try:
        holder = secure_input_pid()
    except Exception:  # noqa: BLE001 - cannot tell: nothing is sent
        return "cannot tell whether a password is being typed"
    return "secure input is on (a password is being typed, or an app such as Terminal keeps it on)" if holder else ""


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
        brain = self.reactive
        if brain is None or not brain.cloud:
            return 0.0
        return self.spend.charge(event.usage, 0 if event.usage is not None else event.request_tokens)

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
        if shot.stale:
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
        obs = self._observation(st, shot, masked)
        st.diff.shown()
        st.changed_since_ask = False
        return obs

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
        if brain.cloud and self.spend.per_hour() >= 0.8 * self.k.soft_per_hour:
            if not st.soft_said:
                st.soft_said = True
                self.log(f"💲 near the spend target (${self.k.soft_per_hour:.2f}/h): one request at a time")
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
            rate = self.spend.per_hour()
            if rate >= self.k.soft_per_hour > 0:
                hz = min(hz, max(0.5, st.asked_rate() * self.k.soft_per_hour / rate))
                if not st.slow_said:
                    st.slow_said = True
                    self.log(f"💲 at the spend target (${self.k.soft_per_hour:.2f}/h): fewer requests")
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
                           frame, els, sent=self.clock(), run=st.run, fp=st.diff._prev)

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
            st.drops["other run"] = st.drops.get("other run", 0) + 1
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
        if event.error:
            st.errors += 1
            st.errors_row += 1
            if AUTH_FAILURE.search(event.error):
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
        if why:
            entry["dropped"] = why
            st.drops[why] = st.drops.get(why, 0) + 1
            return
        if frame is not None:
            st.handled_ts = max(st.handled_ts, frame.ts)
        if event.invalid:
            st.invalid += 1
            entry["invalid"] = event.invalid
            if st.invalid in (1, 10) or st.invalid % 100 == 0:
                self.log(f"   (the reactive model's answer was not acted on: {event.invalid}: {event.raw[:40]!r})")
            return
        if event.kind == "say" and event.text:
            self.log(f"💬 {event.text}")
            self.events(ev.Say(text=event.text))
            return
        if event.kind == "propose_done":
            entry["proposed_done"] = True
            if on_propose_done(event.text):
                st.done = True
            else:
                self._result(st, "you proposed done; not confirmed, carry on")
            return
        a = event.action
        if a is None or a.kind == "wait":
            return
        if st.hosted and not self.task_active:  # an earlier reply in this batch ended the task (a human check)
            entry["dropped"] = "ended"
            st.drops["ended"] = st.drops.get("ended", 0) + 1
            return
        if st.cursor_gone or self._cursor_back(st):  # input of yours since a click with your cursor: no more
            entry["dropped"] = "cursor"
            return
        self._act(st, a, event, entry)

    def max_age(self) -> float:
        """The backstop on a reply's age in a timed phase: the setting, or twice this brain's median decision time
        (measured as it runs) when that is longer."""
        recent = sorted(self.decisions)
        p50 = recent[len(recent) // 2] if recent else 0.0
        return max(self.k.max_age, 2 * p50)

    def _too_late(self, st, event: BrainEvent) -> str:
        """Why a reply must not be acted on ("" if it may): its frame is from before the last action ("stale"), its
        frame is older than one whose reply was already handled ("out of order"), or, in a timed phase, the window
        has visibly changed since the frame it decided on ("changed": a GO that went back to Wait) or it is older
        than max_age() ("old"). Frame differences are used only to reject a decision, never to make one."""
        frame = event.obs.frame
        if frame is None:
            return ""
        if st.acted_at is not None and frame.ts <= st.acted_at:
            return "stale"
        if frame.ts < st.handled_ts:
            return "out of order"
        if not self._timed(st):
            return ""
        diff = st.diff
        if diff is not None and event.obs.fp is not None and diff._prev is not None:
            moved = change.moving(event.obs.fp, diff._prev)
            if moved is not None and (moved & ~diff.always()).any():
                return "changed"
        if event.decided - frame.ts > self.max_age():
            return "old"
        return ""

    def _timed(self, st) -> bool:
        return st.last_action is not None and self.clock() - st.last_action <= TIMED_WINDOW_S

    def _cursor_back(self, st) -> bool:
        """You moved the mouse or pressed a key since a click with your cursor: it is given back at once."""
        if st.cursor_at is not None and getattr(self.control, "last_user_input", 0.0) > st.cursor_at:
            self._give_back(st, "you moved the mouse or pressed a key")
            return True
        return False

    def _act(self, st, a: Action, event: BrainEvent, entry: dict) -> None:
        pid, app, brain = st.pid, st.app, st.brain or self.reactive
        read = (st.elements.latest_read() if st.elements is not None else None) or Read(app=app, elements=[], pid=pid)
        frame = event.obs.frame
        kind = "click_at" if a.kind == "click" and a.element is None else a.kind
        said = _said(a, self.k.key)
        aid = self.events.next_id()
        point = (a.x, a.y) if a.x is not None else None
        self.events(ev.ActionStart(id=aid, said=said, tool=a.kind, target="", point=point, model=brain.name,
                                   by="reactive model"))
        acting = self.clock()
        try:
            if st.tools is not None and kind not in st.tools:  # only what its prompt offered, in code
                outcome = f"not done: {a.kind} was not offered to the reactive model"
            elif kind == "click_at":
                outcome = self._cursor_click(st, a, read, frame)
            elif a.kind == "key" and (why := self._not_key_window(st, pid)):
                outcome = f"not done: {why}"
            else:
                if a.kind == "key" and not a.keys:
                    a.keys = self.k.key
                read.geometry = frame.geometry if frame is not None else None
                outcome = self.runner.run(a, read)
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
        """A posted key goes to the app's focused window, which may not be the one being watched (two Chrome
        windows): why not to press it now, or "". An unknown target never gets keys. Said once per run."""
        want = _window_name(st.title)
        if not want:
            why = "I do not know which window I am working in, so no key is sent"
        else:
            try:
                have = self.key_window(pid)
            except Exception:  # noqa: BLE001 - cannot read it: cannot tell where the key would go
                have = None
            if have is not None and _window_name(have) == want:
                st.key_refused = ""
                return ""
            why = (f'keys would go to "{_window_name(have)}", not the window I am watching ("{want}")' if have
                   else f'cannot tell which window of the app would get the key; I am watching "{want}"')
        if st.key_refused != why:
            st.key_refused = why
            self.log(f"⌨️  not pressing: {why}")
        return why

    # --- the real cursor: one switch, one place

    def _cursor_click(self, st, a: Action, read: Read, frame: Frame | None) -> str:
        """A click with no element to press (a canvas, a game): only with the real-cursor switch on and cursor use
        not Never, never while you are using the mouse or keyboard (it says it waits), said once, and given back
        the moment you move the mouse or press a key (it never takes it again until you say resume)."""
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
        quiet = getattr(self.control, "user_quiet_for", None)
        if mode != "dry_run" and quiet is not None and quiet() < CURSOR_QUIET_S:  # never while you are using it
            if not st.cursor_waiting:
                st.cursor_waiting = True
                self.log("🖱 waiting for you to stop using the mouse and keyboard before I use your cursor")
                self._status("waiting", "for you to stop using the mouse")
            return "not done: waiting for you to stop using the mouse and keyboard"
        st.cursor_waiting = False
        if st.cursor_at is None and mode != "dry_run":
            self.log(f"🖱 Using your cursor for clicks in {read.app or 'this window'}: move the mouse or press a key "
                     "to take it back")
            self.record({"event": "cursor", "stage": "take", "app": read.app})
        driver = getattr(self.runner.executor, "driver", None)
        if driver is not None:
            driver.background_only = False
        try:
            outcome = self.runner.run(a, read)
        finally:
            if driver is not None:
                driver.background_only = True
        if mode != "dry_run":
            st.cursor_at = self.clock()  # Wingman's own events are tagged: anything after this is you
        return outcome

    def _give_back(self, st, why: str) -> None:
        self.cursor_revoked = True
        st.cursor_gone = True
        st.cursor_at = None
        self.log(f"🖱 Gave your cursor back ({why}). Say resume to let me use it again.")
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
               "dropped": dict(st.drops), "max_age": round(self.max_age(), 3), "invalid": st.invalid,
               "errors": st.errors, "frames_per_s": round(st.frame_count / elapsed, 2),
               "answered_per_s": round(st.answered / elapsed, 2),
               "latency_p50": _pct(lat, 0.5), "latency_p90": _pct(lat, 0.9), **self.badge()}
        if st.brain.cloud:
            rec.update(cost=round(self.spend.task_total, 6), session_cost=round(self.spend.total, 6),
                       calls=self.spend.calls, estimated_calls=self.spend.estimated, tokens_in=self.spend.tokens_in,
                       tokens_cached=self.spend.tokens_cached, tokens_out=self.spend.tokens_out)
        self.record(rec)
        if reason == "budget":
            self.log(f"⏸  Paused: the reactive model reached its limit of ${self.k.budget_per_hour:.2f} an hour "
                     f"(${self.spend.last_hour():.2f} in the last hour). Say resume to carry on.")
