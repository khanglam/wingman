"""The engine's inputs (engine.py): what you typed or said and the panel's buttons, taken on the engine's thread;
control words (stop, pause, resume, watch me); a new task or a correction; the instant-request table, whose actions
go through the same ActionRunner; the tabs Wingman opened in a browser."""

from __future__ import annotations

import queue
import re

from wingman.actions import Action
from wingman.live import events as ev
from wingman.live import instant
from wingman.live.engine_parts import NEW_TAB_KEYS, _cause, _done, _short_text, _target_words
from wingman.live.text_brain import friendly
from wingman.live.words import action_line
from wingman.perception import Observation
from wingman.runner import resolve, succeeded

USE_IT = re.compile(r"(?:yes,?\s+)?(?:use\s+(?:it|that(?:\s+(?:one|window))?|this(?:\s+(?:one|window))?)|that\s+one)",
                    re.IGNORECASE)


class Inputs:
    """Engine methods for what comes in from you."""

    # ------------------------------------------------------------------ the session around the loop

    def _take_inputs(self, timeout: float) -> None:
        try:
            first = self.inputs.get(timeout=timeout)
        except queue.Empty:
            return
        batch = [first]
        while True:  # coalesce everything that queued up while we were busy
            try:
                batch.append(self.inputs.get_nowait())
            except queue.Empty:
                break
        for kind, payload in batch:
            if kind == "speech":
                text = self._transcribe(payload)
                self._notify({"event": "heard", "text": text})  # the ask box swaps its live words for these
                if text and self._control(text):
                    continue
                if text:
                    self.events(ev.User(text=text, spoken=True, as_="correction" if self.task_active else "request"))
                    self.typed.append(text)
                    self._new_instruction(text)  # first: a new task opens its run folder
                    self.log(f"🗣  {text}")
            elif kind == "text":
                if self._control(payload):
                    continue
                self.events(ev.User(text=payload, as_="correction" if self.task_active else "request"))
                self.typed.append(payload)
                self._new_instruction(payload)  # first: a new task opens its run folder
                self.log(f"⌨️  {payload}")
            elif kind == "unanswered":  # nobody can answer its question (no terminal): the task ends with it
                question = self.waiting_question
                if question:
                    self._unanswerable(question)
            elif kind == "brain":
                self.brain = payload
                self.log(f"🔁 brain: {payload.profile.name}")
                self._cloud_of.clear()
                self._status("idle", "")
            elif kind == "resume" and self.demo.active:
                self.demo.finish("you pressed resume")
            elif kind == "discard" and self.demo.active:
                self.demo.cancel("you pressed Stop")
                if self.task_active:
                    self._end_task("stopped: you pressed Stop")
            elif kind == "discard" and self.task_active:  # the panel's Stop
                self._end_task("💬 OK, I won't do that." if self._place_asked is not None else
                               "stopped: you pressed Stop")
            elif kind == "resume":
                self.control.reset()
                self._paused_announced = False
                self._fail_streak = 0
                if not self.task_active and self.s.home is not None:  # the panel's Resume with nothing running
                    from wingman.live.ongoing import load_state

                    saved = load_state(self.s.home)
                    if saved is not None:
                        self.resume_saved(saved)
                        continue
                if self.task_active and self._place_asked is not None:  # resuming chooses no app: asked again
                    self._answer_where("")
                    continue
                if self.task_active:
                    self.log("▶️  resuming" + self._took_over_note())
                    self._reestablish_target("you pressed resume", consented=self._window_asked)
                    self._want_full = True

    def _transcribe(self, audio) -> str:
        if self.ears is None:
            self.log("🙉 speech-to-text is off; type instead")
            return ""
        self._status("thinking", "transcribing")
        try:
            text = self.ears.transcribe(audio)
        except Exception as e:  # noqa: BLE001 - a failed transcription should not end the session
            self.log(f"❌ speech-to-text failed: {e}")
            self._status("error", "speech-to-text failed")
            return ""
        if not text:
            self.notice("not_heard", "💬 I didn't catch that. Hold the talk key a little longer and try again.")
            self._status("idle", "")
        return text

    def _new_instruction(self, text: str) -> None:
        was_active = self.task_active
        if was_active and self._use_it is not None and USE_IT.fullmatch(instant.normalize(text).strip(" .!")):
            self._take_answer(text)
            pid, number, self._use_it = *self._use_it, None
            if self._still_open(pid, number):
                self.working.mine.add(number)
                self.working.pointed.add(number)  # he chose it in answer to the question (G1a)
                self.target_pid, self._resolved_number = pid, number
                self._announce_target("you said use it")
            else:
                self._ask_for_a_window("That window is closed now. Click the window you mean, then say resume.", "which window")
            return
        if was_active and self._place_asked is not None:  # his answer to the where-question, never a task
            self._answer_where(text)
            return
        self.taken += 1
        self._said_seen = self._said_count  # this and what queued with it; anything later stops its waits
        if not was_active or self.desktop is None:
            # the app you were looking at when you asked; a correction keeps the settled working window (R4: nothing
            # moves the task to a window of his on its own)
            self.aim()
        if not was_active:
            self._front = self._front_window()  # and its window in front: what "this" points at
        self._task_actions = 0
        self.text.new_instruction()  # planned for what you said before
        if not was_active:
            self._goal = text
            self._cloud_of = {}  # where each model runs is read again: a tag renamed meanwhile counts from now
            self.working.__init__()  # pinned when the task's target is announced (below)
            self._gate_shut = False  # a no closed the gate for that task only (yours.py)
            self.unanswered = False
            self._use_it = None
            self.working.active = True
            self._pictures_said = {}
            self.task_no += 1
            self.events.task = self.task_no
            self.text.new_task()
            if hasattr(self.runner, "new_task"):
                self.runner.new_task()  # once-per-task lines and the driver's back-off start over
            self._look_print = None
            self._dead_scrolls = set()
            self._user_pages = None
            self._futile, self._acted_keys, self._refusals = {}, [], 0
        if not was_active or self.control.paused.is_set():
            self._forget_click()  # a new task, or a correction that resumes a pause: you may have navigated since
        self.control.reset()  # a new instruction resumes from a takeover pause
        self._paused_announced = False
        self.task_active = True
        self.steps = 0
        self._empty_passes = 0
        self._idle_passes, self._progressed, self._progress_at = 0, False, self.clock()
        self._want_full = True
        self._instant_text = text if (text and not was_active) else None  # a correction is the brain's to read
        if not was_active:
            if self.keep_awake is not None:
                self.keep_awake.hold()
            self._fail_streak, self._paused_at = 0, None
            self._open_run(text)
            if self.run_log is None or self.pinned_log:  # no record of its own: the panel still hears of it
                self._notify({"event": "task_start", "request": text})
            self._window_asked = False
            self._resolve_target(text)
            if self.pin_target is not None:
                self.target_pid = self.pin_target
            # where it works is settled before anything of a window that was there before the task is read
            # (a resumed long task continues in the place it had: resume_saved finds it, or asks)
            place = (self._settle_start(text) if self.desktop is not None and self.pin_target is None
                     and self._resume_saved is None else None)
            pinned = self.pin_target is not None
            self._announce_target(consented=pinned, pointed=pinned)  # a harness's pin is pointing (G1c)
            self.events(ev.TaskStart(request=text, app=self._app_name(), window=self.target_title))
            self._announce_model("--brain fast" if self.picked is self.reactive else "default")
            if place is not None:  # its own place: launched, a new window or tab, or it says why not and waits
                if self.inputs.empty():
                    self.cancel.clear()  # set by this very request: it must not stop its own page from opening
                place()
        if self.uncover is not None and not was_active:
            self.uncover.new_task()
        self.skills.begin(text, was_active)

    def _control(self, text: str) -> bool:
        """"stop", "pause" or "resume" said or typed on its own: done to the task at once, with no model call. True if
        it was one of those (a "continue" with no task to continue is a request like any other)."""
        if self.demo.handles(text):  # "watch me", "done", what you say while it watches, a correction of what it saw
            return True
        if not self.task_active and self.skills.remember(text):  # "remember ...", "next time ...": a lesson only
            return True
        what = instant.control_intent(text)
        if what == "resume" and not self.task_active and self.s.home is not None:
            from wingman.live.ongoing import load_state

            saved = load_state(self.s.home)
            if saved is not None:
                self.log(f"⌨️  {text}")
                self.resume_saved(saved)
                return True
            if instant.normalize(text).lower() == "resume":  # the word itself, with nothing saved: not a request
                self.log(f"⌨️  {text}")
                self.log("   (no unfinished long task to resume)")
                return True
        if not what or (what == "resume" and not self.task_active):
            return False
        self.events(ev.User(text=text, as_="control"))
        self.log(f"⌨️  {text}")
        if not self.task_active:
            self.log(f"   (nothing to {what}: no task is running)")
            return True
        self.record_event({"event": "instant", "intent": what, "request": text})
        if what == "stop":
            self.stops += 1  # a model call in flight ends on this
            self._end_task("💬 OK, I won't do that." if self._place_asked is not None else "stopped: you said stop")
        elif what == "pause":
            self.control.paused.set()
            self._paused_announced = True
            self._pause_began()
            self.log("⏸  paused: say or type resume to carry on")
            self._status("paused", "you asked")
        elif self._place_asked is not None:  # "continue" to the where-question chooses no app: asked again
            self._answer_where(text)
        else:
            self.control.reset()
            self._paused_announced = False
            self._fail_streak = 0
            self.log("▶️  resuming" + self._took_over_note())
            self._reestablish_target("you said resume", consented=self._window_asked)
            self._want_full = True
        return True

    def _try_instant(self, text: str) -> bool:
        """A new request the instant table answers (instant.py): its actions run through the ActionRunner, like any
        action, with no model call, and the task ends with their outcome. False: not one of those, or it does not
        apply to this window; the request goes on as usual."""
        if not instant.candidate(text):
            return False
        started = self.clock()
        try:
            obs = self._read_app()
            self._fresh_read = (obs, self.clock())  # the first pass may use it instead of reading again
            hit = instant.match(text, obs, self.apps)
        except Exception as e:  # noqa: BLE001 - the usual path still works
            self.log(f"   (instant check skipped: {e})")
            return False
        if hit is None:
            return False
        if hit.kind == "find":
            return self._instant_find(hit.text, obs, started)
        task = self.skills._task()
        task.method, task.learnable = "instant", False
        if hit.kind == "close tab" and not self._wingman_tab_in_front(obs.pid):
            said = "I only close tabs I opened, and the tab in front is not one of them"
            self.record_event({"event": "instant", "intent": hit.kind, "refused": said})
            self._end_task(f"🛑 {said}")
            return True
        self.log(f"⚡ {hit.kind}: no model needed")
        outcome, said = "ok", ""
        for action in hit.actions:
            tabs = self._titles_before_new_tab(action, obs)
            before = self._before_action(action)
            said = friendly(action, obs)
            point = resolve(action, obs)[1]
            aid = self.events.next_id()
            self._notify({"event": "acting", "said": said, "point": point})
            self.events(ev.ActionStart(id=aid, said=said, tool=action.kind, target=_target_words(said), point=point,
                                       by="instant"))
            self._status("acting", said)
            self.control.executing.set()
            acting = self.clock()
            outcome = "error: the action did not finish"
            try:
                outcome = self.runner.run(action, obs)
            except BaseException as e:
                outcome = f"error: {e}"
                raise
            finally:  # every ActionStart gets its ActionEnd (docs/events.md), whatever runner.run raised
                self.control.executing.clear()
                how = (getattr(self.runner, "last", None) or (None, None, None))[2]
                self.events(ev.ActionEnd(id=aid, said=said, ok=succeeded(outcome), cause=_cause(outcome),
                                         outcome=outcome, lane=getattr(how, "lane", "") or "",
                                         method=getattr(how, "method", "") or "",
                                         real_cursor=bool(getattr(how, "took_over", False)),
                                         seconds=round(self.clock() - acting, 3), point=point))
            if not self.task_active:  # the runner ended the task (a human-verification check): nothing more of it
                return True
            self._retarget(action)
            self._note_new_tab(action, obs, tabs, outcome)
            self._after_action(action, outcome, before)
            if hit.kind == "close tab" and succeeded(outcome) and obs.pid in self._tabs_opened:
                self._tabs_opened[obs.pid] -= 1
            self.recent.append(f"[{obs.app}] {said} -> {outcome}")
            self.record_event({"event": "instant", "intent": hit.kind, "request": text, "action": action.describe(),
                               "outcome": outcome, "seconds": round(self.clock() - started, 3), "said": said})
            self._task_actions += 1
            if not succeeded(outcome):
                break
        self._out(action_line(said, outcome) + " · no model needed")
        self.detail(f"▶ {said}  ({self.clock() - started:.1f}s, no model call)  → {outcome}")
        if self.dry_run and succeeded(outcome):
            self.end_dry_run(f"would be {_done(said)}, no model needed")
            return True
        self._end_task(f"✅ {_done(said)}" if succeeded(outcome) else f"🛑 {said}: {outcome}")
        return True

    def _instant_find(self, text: str, obs: Observation, started: float) -> bool:
        """"find <text>": one read of the whole page; the first match is brought into view and the matches are said.
        Nothing on the page contains it: False, and the request goes to the model (it may mean something else)."""
        read_all = getattr(self.observer, "read_all", None)
        page = read_all(self.target_pid) if read_all is not None else obs
        inside = page.elements[:page.content] if page.content is not None else page.elements
        want = text.lower()
        hits = [e for e in inside if want in f"{e.label} {e.value}".lower()]
        if not hits:
            self.log(f'   (find "{text}": not on the page; asking the model)')
            return False
        task = self.skills._task()
        task.method, task.learnable = "instant", False
        outcome = self.runner.scroll_to(hits[0], page)
        first = _short_text(" ".join(x for x in (hits[0].label, hits[0].value) if x), 80)
        said = f'found "{text}" {len(hits)} time{"s" if len(hits) > 1 else ""} on the page; the first: "{first}"'
        self.log(f"🔍 {said}  ({self.clock() - started:.1f}s, no model call)")
        self.record_event({"event": "instant", "intent": "find", "request": text, "matches": len(hits),
                           "outcome": outcome, "seconds": round(self.clock() - started, 3)})
        self._end_task(f"✅ {said}" + ("" if succeeded(outcome) else f" (could not bring it into view: {outcome})"))
        return True

    def _titles_before_new_tab(self, action: Action, obs: Observation) -> set[str] | None:
        """The browser's window titles before an action that opens a tab or window there (None for any other)."""
        opens = action.kind == "open_url" or (action.kind == "key" and (action.keys or "").replace(" ", "").lower()
                                              in NEW_TAB_KEYS)
        if not opens or obs.page is None or obs.pid is None or self.windows is None:
            return None
        return set(self.windows.titles(obs.pid))

    def _note_new_tab(self, action: Action, obs: Observation, before: set[str] | None, outcome: str) -> None:
        """Remember that Wingman opened a tab in this browser, which windows were the user's before the first, and
        the title the new tab shows."""
        if before is None or not succeeded(outcome):
            return
        self._own_titles.setdefault(obs.pid, before)
        self._tabs_opened[obs.pid] = self._tabs_opened.get(obs.pid, 0) + 1
        self._in_own_tab = True
        self._follow_own_tab(obs.pid)

    def _follow_own_tab(self, pid: int | None) -> None:
        """After an action in a tab Wingman opened, the title in front is that tab's (it navigated, it loaded)."""
        if not self._in_own_tab or pid is None or self.windows is None or pid not in self._tabs_opened:
            return
        self._in_own_tab = False
        front = self.windows.titles(pid)[:1]
        if front and front[0] not in self._own_titles.get(pid, set()):
            self._tab_titles.setdefault(pid, set()).add(front[0])

    def _wingman_tab_in_front(self, pid: int | None) -> bool:
        """The browser's front window shows a tab Wingman opened: a title its own tab showed, never one of the user's
        own pages (a page of the user's whose title changed is not taken for Wingman's)."""
        if pid is None or self.windows is None or self._tabs_opened.get(pid, 0) <= 0:
            return False
        front = self.windows.titles(pid)[:1]
        return (bool(front) and front[0] in self._tab_titles.get(pid, set())
                and front[0] not in self._own_titles.get(pid, set()))
