"""The engine's loop for the text brain (engine.py, text_brain.py): what comes before a look (a long task's time and
checkpoints, the instant table, saved skills, triage and routines), the look itself, each event of its reply answered
as it streams (thoughts and claims of "done", what it says, each action through the ActionRunner), and what happens
after the reply (the ladder, the check that a look which needed an action got one, settling)."""

from __future__ import annotations

import os

import time

from wingman.actions import Action
from wingman.live import change
from wingman.live import events as ev
from wingman.live.brains import BrainEvent, Frame, Observation
from wingman.live.engine_parts import (ANSWER_READ_TEXT, FRESH_READ_S, QUESTION_FOREGROUND, SAME_ACTIONS,
                                       SCROLL_INSTEAD, _action_key, _cause, _going_in_circles, _scroll_key,
                                       _target_words, _TaskState)
from wingman.live.protocol import Automate, Check, React, SkillCall
from wingman.live.text_brain import NO_CHANGE, REJECTED, RETHINK, friendly, poor, short_text
from wingman.live.words import action_line, plain, stopped_note
from wingman.perception import WindowGone, Observation as Read
from wingman.perception import to_jpeg
from wingman.runner import resolve, succeeded

REPEATING = "I was repeating the same action without getting anywhere."
IDLE_KINDS = {"wait", "done", "ask_user"}  # actions that change nothing on the screen (_stuck_guard)
IDLE_PASSES = 6     # replies in a row without a successful action that changes anything: a second opinion; twice: stop
IDLE_SECONDS = 180.0  # ... or this long without one: stop


class LooksLoop:
    """Engine methods for the text brain (source "look")."""

    # ------------------------------------------------------------------ the text brain: looks and its events

    def _next_look(self, st: "_TaskState") -> Observation | None:
        """The text brain's next observation, when one is wanted: first what may make it unneeded (a long task's
        time limit or checkpoint, the instant table, a saved skill, triage and a routine), then a look of the app."""
        ongoing = self.skills.task.ongoing if self.skills.task is not None else None
        if ongoing is not None:
            if ongoing.over():
                self._end_task(f"✅ {ongoing.minutes:.0f} minutes are up. {ongoing.summary or ''}".strip())
                return None
            why = self.skills.checkpoint_due()
            if why:
                self.skills.checkpoint(why)
                if not self.task_active or self.control.killed.is_set():
                    return None
        self._want_full = False
        self.cancel.clear()  # set by the input that asked for this look; anything newer is still queued
        text, self._instant_text = self._instant_text, None
        if text and self._try_instant(text):  # needs no model: done, or refused, with no call at all
            return None
        if self.skills.fast is not None:
            if self.skills.fast_ready():  # what it works on is on screen
                self.skills.run_fast()  # a request it has done before: no model call for the actions
                self._task_actions += 1
                if self._interrupted() or not self.task_active:
                    return None
            elif not self.task_active:
                return None  # it is not on screen and cannot be set up: stopped, the skill not run
            # else the setup runs through the looks below, and the skill replays after it
        elif (self.skills.should_triage() and self.skills.triage() == "routine") or self.skills.setup_verified:
            if self.skills.ready_for_routine():  # what it acts on is on screen: no slow looks first
                self._task_actions += self.skills.after_ready()  # the saved skill that waited, else a routine
                if self._interrupted() or not self.task_active:
                    return None
            elif not self.task_active:
                return None  # it is not on screen and cannot be set up: stopped, nothing run or written
        if not self.task_active:
            return None  # triage ended it (a request to wait for something later)
        gone = self._working_gone()
        if gone:  # closed or minimised: said, and it waits; it never moves to another window by itself
            self._ask_about_window(gone)
            return None
        if self._blind():
            self._end_task("💬 I have no window to work in, so I stopped. Click the window you mean and ask again.")
            return None
        try:
            return self._look()
        except WindowGone as e:  # the pinned window could not be read (it closed during the look)
            self.detail(f"(the working window could not be read: {e})")
            self._ask_about_window("could not be read")
            return None

    def _blind(self) -> bool:
        """The brain would be sent no real window: nothing settled, or the terminal Wingman runs in (a question that
        needs no window is meant to be answered with none)."""
        ww = self.working
        if self.desktop is None or (self._meant is not None and self._meant.kind == "none"):
            return False
        return ww.withheld or ww.number is None or ww.pid in (self.runner.host_pid, os.getpid())

    def _look(self) -> Observation:
        """One look: the app's elements, whether the last actions changed anything (elements and pixels), the
        screenshot when the text brain wants one. Where the time goes is kept per look (_write_timing)."""
        self._pass_no += 1
        self._pass_at = self.clock()
        self._timing = t = {"pass": self._pass_no}
        self._timing_due = True
        self._pass_record = None
        self._reply_executed = 0
        self._notify({"event": "pass_start", "pass": self._pass_no})
        self._status("thinking", "")
        self.check_covered()
        frame = self.screen.latest() if self.screen is not None else None
        question = self.skills.task is not None and self.skills.is_question()
        read = self._read_app(full=self.text.full_next, many_texts=question)
        if self.working.his_tab_in_front:  # he switched to one of his tabs: not read; back to the task's own tab
            if not self._back_to_task_tab():
                return None
            read = self._read_app(full=self.text.full_next, many_texts=question)
            if self.working.his_tab_in_front:
                self._ask_for_a_window("One of your own tabs is still in front, so I am not reading it. Switch to "
                                       "my tab and say resume.", "your own tab is in front")
                return None
        notice = getattr(self.runner, "notice", None)
        if notice is not None:  # the site changed by itself after a click (an ad): it went back; say so
            went_back = notice(read)
            if went_back:
                self.recent.append(went_back)
                read = self._read_app(full=self.text.full_next, many_texts=question)
        t["read_s"] = self._since_pass()
        self._note_start_tabs(read)  # its first read: the tabs that are his
        self._follow_own_tab(read.pid)
        self.current_title()
        seen = self._print(read)  # the window's pixels now: did the last actions change them?
        self._seen_print = seen
        self._bound_memory()
        self._last_app = read.app
        changed = self._note_if_nothing_changed(read, seen)
        self._acted_keys = []  # what this look's reply does (the effect above was of the last reply's)
        image = self.text.picture(read, frame, None if self._read_reused else seen) if self.text.wants_picture(read, changed) else None
        self.skills.on_look(read)  # a long task's tracker takes its own picture, for its own model (picture_for)
        self.skills.commit_batch(changed)
        if changed is not None:
            self.runner.effect(changed)  # an input method that keeps doing nothing in this app is dropped
        shown = None
        if image is not None:
            shown = Frame(self._pass_no, image, read.geometry, self.clock(), time.time(), bool(changed), False)
        return Observation(self._goal, frame=shown, read=read, changed=changed, question=question,
                           sent=self.clock(), run=self._run_no, fp=seen)

    def _answer(self, event: BrainEvent) -> None:
        """An event of the text brain, answered on the event before its reply goes on."""
        kind = event.kind
        if kind == "thought":
            event.outcome = self._on_thought(event.reply, event.raw)
        elif kind == "say":
            text = event.text
            self.log(f"💬 {text}")
            self.say(text)
            self.events(ev.Say(text=text, asking=event.action is not None and event.action.kind == "ask_user"))
        elif kind == "propose_done":
            event.outcome = self._on_done(event.action)
        elif kind == "action":
            self._act_step(event)
        elif kind == "answered":
            try:
                self._after_reply(event.obs, event.reply)
                self._stuck_guard()
            finally:
                self._write_timing(self._timing)

    def _on_thought(self, item: Check, line: str) -> str:
        """Its check line. A claim of "done" is checked here: "done" (confirmed), "rejected", "no finish" (a long
        task), "verify" (a routine said it finished: the screen decides) or "" (go on)."""
        self._notify({"event": "check", "text": item.text, "next": item.next, "complete": item.complete})
        self.log(f"💭 {plain(item.text, 120)}" + (f" → next: {plain(item.next, 80)}"
                                                   if item.next and not item.complete else ""))
        self.events(ev.Thought(text=item.text, now=item.text, next=item.next, complete=item.complete,
                               model=self.text.name))
        self.skills.checked(item.text)
        nothing = not self._task_actions
        if item.complete and self._no_finish():
            return "no finish"
        if item.complete and (not nothing or self.skills.verifier is not None):
            return "done" if self._claim_complete(item.text, nothing_done=nothing) else "rejected"
        if self.skills.verifying:
            return "verify"
        return ""

    def _on_done(self, item: Action) -> str:
        if self._no_finish():
            return "no finish"
        if not item.success:
            self._end_task("🛑 " + (item.summary or "could not do it"))
            return "ended"
        return "done" if self._claim_complete(item.summary or "done") else "rejected"

    def dead_scroll(self, item: Action) -> str:
        if item.kind == "scroll" and _scroll_key(item) in self._dead_scrolls:
            self.rule_fired("dead_scroll", item.describe())
            return f"that scroll already failed to move the page; {SCROLL_INSTEAD}"
        return ""

    def refuse_repeat(self, item: Action, read: Read) -> str:
        """The same action on the same target changed nothing SAME_ACTIONS times in a row: why it is refused now."""
        key = _action_key(item, resolve(item, read)[0])
        if self._futile.get(key, 0) < SAME_ACTIONS:
            return ""
        why = f"you did exactly this {self._futile[key]} times and nothing changed; do something else, or say what " \
              "is in the way"
        self.recent.append(f"{friendly(item, read)} -> not done: {why}")
        self.log(f"   (not done: {why})")
        self.record_event({"event": "same_actions", "action": item.describe(), "times": self._futile[key]})
        return why

    def stopped_reply(self, why: str) -> None:
        self.rule_fired("batch_broken", why)
        self._out(stopped_note(why))  # plain on screen; agent.log gets the detail only
        self.detail(f"   (stopped the reply there: {why}; looking again)")

    def _act_step(self, event: BrainEvent) -> None:
        """One action of the text brain's reply: through the ActionRunner (every guard), recorded, its outcome on
        the event; event.halt says when the reply must stop here."""
        item, read, t = event.action, event.obs.read, self._timing
        if self.control.takeover_pauses and not self.control.wait_user_idle():
            self.control.paused.set()  # you kept moving the mouse: treat it as taking over
            event.halt, event.outcome = "paused", "not done: you took over"
            return
        key = _action_key(item, resolve(item, read)[0])
        if not self._reply_executed:  # the pixels just before acting, and what changed on its own
            before = self._print(read)
            self._busy, self._print_acted = change.moving(self._seen_print, before), before
        tabs = self._titles_before_new_tab(item, read)
        windows_before = self._before_action(item)
        self._in_own_tab = self._wingman_tab_in_front(read.pid)
        at = self.clock() - self._pass_at
        said = friendly(item, read)
        point = resolve(item, read)[1]
        aid = self.events.next_id()
        self._notify({"event": "acting", "said": said, "point": point})
        self.events(ev.ActionStart(id=aid, said=said, tool=item.kind, target=_target_words(said), point=point,
                                   model=self.text.name, by="text brain"))
        self._status("acting", said)
        self.control.executing.set()
        acting_at = self.clock()
        t.setdefault("first_action_s", round(acting_at - self._pass_at, 3))
        def unfinished(outcome: str) -> None:  # every ActionStart gets its ActionEnd (docs/events.md)
            self.events(ev.ActionEnd(id=aid, said=said, ok=False, cause=_cause(outcome), outcome=outcome,
                                     model=self.text.name, seconds=round(self.clock() - acting_at, 3), point=point))

        try:
            outcome = self.runner.run(item, read, self.brain.profile.coord_scale)
        except BaseException as e:  # a Halt too
            unfinished(f"error: {e}")
            raise
        finally:
            self.control.executing.clear()
        if not self.task_active:  # the runner ended the task (a human-verification check): nothing more of it
            unfinished(outcome)
            event.halt, event.outcome = "ended", outcome
            return
        self._reply_executed += 1
        done_at = self.clock()
        self._acted_keys.append(key)
        self._note_new_tab(item, read, tabs, outcome)
        how = (getattr(self.runner, "last", None) or (None, None, None))[2]
        self._record_action(t, self._reply_executed, item, event.raw, event.first_token or acting_at, acting_at,
                            done_at, outcome, said)
        self._acted_on_sig = self._current_sig
        self._retarget(item)
        self._after_action(item, outcome, windows_before)
        took = getattr(how, "took_over", False)
        if took and self.skills.task is not None:
            self.skills.task.foreground_actions += 1
            if self.skills.is_question() and self.skills.task.foreground_actions >= QUESTION_FOREGROUND:
                event.halt, event.text = "gave up", self._what_it_sees(read)  # reading should not need your cursor
        if item.kind == "scroll" and not succeeded(outcome):  # the executor's reason goes to the log
            self._dead_scrolls.add(_scroll_key(item))
            self.log(f"   (scroll failed: {outcome})")
            outcome = f"not done: scrolling did not move the page; {SCROLL_INSTEAD}"
        self.events(ev.ActionEnd(id=aid, said=said, ok=succeeded(outcome), cause=_cause(outcome), outcome=outcome,
                                 lane=getattr(how, "lane", "") or "", method=getattr(how, "method", "") or "",
                                 real_cursor=bool(took), model=self.text.name, seconds=round(done_at - acting_at, 3),
                                 point=point))
        event.outcome = outcome
        if succeeded(outcome) and item.kind not in IDLE_KINDS:
            self._progressed = True
        self.recent.append(f"[{read.app}] {said} -> {outcome}{event.text if event.halt != 'gave up' else ''}")
        self.skills.record(item, read, outcome)
        refused = getattr(self.runner, "refused", "") if not succeeded(outcome) else ""
        lenient = self._is_ongoing() or (event.obs.frame is not None and poor(read, self.s.vision_min_elements))
        if _going_in_circles(self.recent[self._guard_from:], lenient=lenient):
            event.halt = self._stuck_rung(REPEATING)  # the reply stops here; its pending work runs the rung
            if event.halt == "automate":
                self.log("🤖 I keep repeating myself: this looks like a job for a routine")
            return
        self._out(action_line(said, outcome, acting_at - self._pass_at if self._reply_executed == 1 else None))
        self.detail(f"▶ {item.describe()}  ({at:.1f}s)  → {outcome}")  # agent.log: one line per action
        if not event.halt and refused == "disabled":
            event.halt = "disabled"

    def _after_reply(self, obs: Observation, r) -> None:
        """After a reply: what it left to do (a skill, a routine, advice, a claim the check rejected), then the check
        that a look which needed an action got one, then the wait for the screen to settle and the next look."""
        if not self.task_active:
            return  # the task ended during the reply (a claim confirmed, a human-verification check): nothing is left
        if r.failed_with is not None:
            self._failure("the model", r.failed_with)
            return
        if r.raw or r.executed:
            self._fail_streak = 0
        if r.cut:  # the output cap cut the last line short: it did not run, and the brain is told
            self.rule_fired("reply_cut", short_text(r.cut, 80))
            self.log(f"   (reply cut off at the output cap; its last line did not run: {short_text(r.cut, 80)})")
            self.recent.append(f"(not run) your reply was cut off; its last line did not run: {short_text(r.cut, 60)}")
        if r.gave_up:
            self.log(f"💬 {r.gave_up}")
            self.say(r.gave_up)
            self.events(ev.Say(text=r.gave_up))
            self._end_task(f"🛑 {r.gave_up}", speak=False)
            return
        if r.dropped:
            note = f"dropped {r.dropped} later action{'s' if r.dropped > 1 else ''}: they were planned on that one " \
                   "working"
            self.rule_fired("later_dropped", note)
            self.log(f"   ({note})")
            self.recent.append(f"(not run) {note}")
            self.skills.not_clean("later actions were dropped")
        self._consume_inputs()
        executed = r.executed
        if r.done or self._interrupted():
            return
        if executed and self.dry_run:
            self.end_dry_run(f"the next {'step' if executed == 1 else f'{executed} steps'} shown above")
            return
        if r.pending is not None:
            ran = self._run_pending(r.pending)
            self._progressed = self._progressed or ran > 0  # a skill or routine's own steps
            executed += ran
            if self._interrupted() or not self.task_active:
                return
        self.steps += 1
        if executed == 0:
            if r.found:
                self._want_full = True  # it asked to find a text: that is not doing nothing
                return
            if r.look:  # it asked for a screenshot: not doing nothing, unless it already had this very picture
                same = obs.frame is not None and change.changed(self._look_print, obs.fp) is False
                self._look_print = obs.fp
                if not same:
                    self._want_full = True
                    return
                self.recent.append("look -> the screen is the same as at your last look (NOTHING changed)")
                self.text.looked_again()
                self._nothing_done()
                return
            if r.refused_repeat:  # told to do something else: look again at once; told twice, the ladder decides
                self._refusals += 1
                if self._refusals < 2:
                    self._want_full = self.task_active
                    return
                self._refusals = 0
                self._next_rung(REPEATING)
                return
            if r.said and "?" not in r.said and self.skills.is_question():
                self.skills.answered()  # the request was to be told something: the answer is the result
                self._end_task(f"✅ answered: {r.said}", speak=False)  # it was said already
                return
            if r.said and "?" not in r.said:
                # "The form has been submitted": a completion claim, checked like one, not a turn handed to you
                if self._claim_complete(r.said, nothing_done=not self._task_actions):
                    return
                self._run_pending(REJECTED)
                self._want_full = self.task_active and not self._interrupted()
                return
            if r.asked:
                self._end_task("💬 waiting for your answer")
                return
            self._nothing_done()  # a look that needed an action got none (a thought alone is not an action)
            return
        self._empty_passes = self._refusals = 0
        self._look_print = None
        self._task_actions += executed
        if self.skills.should_escalate(self.steps):
            self.log(f"🤖 {self.steps} passes and not done yet: asking for a routine")
            self._task_actions += self.skills.escalate()
            if self._interrupted():
                return
        if self.s.live_max_steps and self.steps >= self.s.live_max_steps:
            self._end_task(f"🛑 stopped after {self.steps} passes without finishing")
            return
        settle_at = self.clock()
        t = self._timing
        if r.wait_enabled:  # looking again at once would show the same disabled control
            self._status("watching", "waiting for it to be enabled")
            self._wait_for_change(3.0)
            t["settle_s"] = round(self.clock() - settle_at, 3)
            self._want_full = self.task_active
            return
        self._status("watching", "checking the result")
        if self.screen is not None:
            self.screen.wait_settled(after=r.last_action_at, timeout=1.5)
        t["settle_s"] = round(self.clock() - settle_at, 3)
        self._want_full = self.task_active

    def _record_action(self, t: dict, index: int, item: Action, line: str, checked_at: float, acting_at: float,
                       done_at: float, outcome: str, said: str = "") -> None:
        t["actions_s"] = round(t.get("actions_s", 0.0) + done_at - acting_at, 3)
        last = getattr(self.runner, "last", None)
        how = last[2] if last else None
        self.record_event({"event": "action", "in_pass": self._pass_no, "index": index, "action": item.describe(),
                           "line": line[:200], "start_s": round(acting_at - self._pass_at, 3),
                           "check_s": round(acting_at - checked_at, 3), "run_s": round(done_at - acting_at, 3),
                           "outcome": outcome, "method": getattr(how, "method", None), "lane": getattr(how, "lane", None),
                           "said": said})

    def pass_record(self, started, first_line_at, executed, done, raw, prompt=None, tokens=None,
                    stable_changed=None, nudged: str = "") -> None:
        """The look's record, kept until the look is over (_write_timing adds its timing and writes it)."""
        if self.run_log:
            usage = getattr(getattr(self.brain, "client", None), "last_usage", None)
            self._pass_record = {"event": "pass", "total_s": round(self.clock() - started, 3),
                                 "first_line_s": None if first_line_at is None else round(first_line_at, 3),
                                 "executed": executed, "done": done, "raw": raw, "prompt": prompt,
                                 "tokens_est": tokens, "input_tokens": getattr(usage, "input_tokens", None),
                                 "output_tokens": getattr(usage, "output_tokens", None),
                                 "finish": getattr(usage, "finish", None), "nudged": bool(nudged),
                                 "stable_changed": stable_changed,
                                 "continued": bool(getattr(self.brain, "continued", False))}

    def _write_timing(self, t: dict) -> None:
        """The look's record, written once it is over (settle included) with its timing in "timing", and one ⏱
        line in agent.log (not on screen)."""
        self._timing_due = False
        t.pop("_last_chunk", None)
        t["total_s"] = self._since_pass()
        record, self._pass_record = self._pass_record, None
        if record is not None and self.run_log:
            self.record_event({**record, "timing": t})
        else:
            self._notify({"event": "pass", "executed": t.get("executed", 0), "timing": t})
        parts = [("read", "read_s"), ("first token", "first_token_s"), ("first action", "first_action_s"),
                 ("model", "model_s"), ("actions", "actions_s"), ("settle", "settle_s"), ("total", "total_s")]
        shown = " · ".join(f"{name} {t[key]:.2f}" for name, key in parts if t.get(key) is not None)
        self._log_file(f"⏱ pass {t['pass']}: {shown} s")

    def _since_pass(self) -> float:
        return round(self.clock() - self._pass_at, 3)


    def _print(self, obs: Observation):
        """A cheap print of the target window's pixels (change.py), or None when it cannot be captured."""
        if obs.pid is None:
            return None
        at = self.clock()
        try:
            shot = self._grab_window(obs.pid)
        except Exception:  # noqa: BLE001 - no pixels: the elements alone decide
            shot = None
        finally:
            self._timing["print_s"] = round(self._timing.get("print_s", 0.0) + self.clock() - at, 3)
        return change.fingerprint(shot[0]) if shot is not None else None

    def _claim_complete(self, claim: str, nothing_done: bool = False) -> bool:
        """The brain says the request is done. That is a claim: with a deliberate model it is checked from the
        screen first. True if the task ended as a success. With nothing done in the task yet, the verifier is told
        so (the screen may show an earlier run's result), and a confirmed claim ends as "already done", which is
        not work: it saves and credits nothing."""
        verdict = self.skills.verify(claim, nothing_done=nothing_done)
        if verdict.get("unverifiable"):  # a canvas whose picture may not be sent: no loop on a check that cannot pass
            self._end_task(f"🛑 I believe it is done but could not verify: {claim} ({verdict['unverifiable']})")
            return True
        if verdict["complete"] and self.skills.setup_running():
            if self._user_page_in_front():  # nothing was opened, and it is there: it was on the user's page already
                self._user_pages = None
            self.skills.setup_confirmed(verdict.get("evidence") or claim)
            self.skills.milestone("the setup's result check passed")
            self._want_full = True  # the next tick writes the routine, against this screen
            return True
        if verdict["complete"]:
            if nothing_done:
                self.skills.already_done()
                self._end_task(f"✅ already done: {verdict.get('evidence') or claim}")
            else:
                self._end_task(f"✅ {verdict.get('evidence') or claim}")
            return True
        self._rejected_missing = verdict["missing"]
        self.rule_fired("claim_rejected", self._rejected_missing)
        return False

    def _stuck_rung(self, why: str) -> str:
        """The one decision when the run is not getting anywhere: the next rung of the ladder (automate, rethink),
        or "stop", which ends the task "I'm stuck" with why. Every detector below asks here."""
        rung = self.skills.next_rung()
        self.rule_fired("stuck_rung", f"{rung}: {why}")
        if rung == "stop":
            self._give_up(why)
        return rung

    def _next_rung(self, why: str) -> None:
        """Between replies: take that rung now, and look again."""
        rung = self._stuck_rung(why)
        if rung != "stop":
            self._task_actions += self.skills.escalate() if rung == "automate" else self.skills.rethink()
            self._want_full = self.task_active and not self._interrupted()

    def _stuck_guard(self) -> None:
        """After every reply: a task that keeps passing without a successful action that changes anything (only
        thoughts, finds, looks, or actions refused or not done) asks for a second opinion after IDLE_PASSES such
        replies in a row and ends after IDLE_PASSES more, or after IDLE_SECONDS with none, with one "I'm stuck" line.
        A long task with no finish waits by design and is left alone."""
        if not self.task_active or self._interrupted():
            return
        if self._progressed:
            self._progressed, self._idle_passes, self._progress_at = False, 0, self.clock()
            return
        if self._is_ongoing():
            return
        self._idle_passes += 1
        if self._progress_at is None:
            self._progress_at = self.clock()
        idle_for = self.clock() - self._progress_at
        if self._idle_passes >= 2 * IDLE_PASSES or idle_for >= IDLE_SECONDS:
            self.rule_fired("stuck_rung", "stop: nothing that changed anything")
            self._give_up(f"I went {self._idle_passes} passes ({idle_for / 60:.0f} min) without an action that "
                          "changed anything.")
            return
        if self._idle_passes == IDLE_PASSES:  # the second opinion; nothing to ask: the ending is at 2 * IDLE_PASSES
            if self.skills.next_rung() != "stop":
                self._next_rung("")

    def _nothing_done(self) -> None:
        """A pass with no action does not end a task: the screen may still change (an opponent's move, a page
        loading). After 3 such passes in a row, the escalation ladder decides. A reply that planned an action and
        wrote none is retried at once with a nudge (waiting would only show the same screen and get the same
        reply); that retry counts as another empty pass only if it is empty too."""
        self._empty_passes += 1
        if self._empty_passes < 3:
            if not self.nudge:
                self._status("watching", "waiting for the screen to change")
                self._wait_for_change(3.0)
            self._want_full = self.task_active
            return
        self._empty_passes = 0
        self._next_rung("I didn't find anything to do for that. Try rephrasing, or pick a stronger model."
                        if self._task_actions == 0 else
                        "I found nothing more to do, but the request does not look complete.")

    def _wait_for_change(self, timeout: float) -> bool:
        """Wait until the target app's state differs from what the last pass saw. True if it changed."""
        before, seen = self._current_sig, self._seen_print
        deadline = self.clock() + timeout
        while self.clock() < deadline and not self._interrupted():
            self.sleep(0.2)
            obs = self.observer.observe(vision=False, pid=self.target_pid)
            if tuple((e.role, e.label, e.value) for e in obs.elements) != before:
                return True
            if seen is not None and change.changed(seen, self._print(obs)):  # a canvas: its pixels changed
                return True
        return False


    def _run_pending(self, item) -> int:
        """Run what the brain's line asked for after its stream closed. Returns the actions taken."""
        if item is RETHINK:
            return self.skills.rethink()
        if item is REJECTED:
            rung = self.skills.rejected_claim(self._rejected_missing)
            if rung == "automate":
                return self.skills.automate()
            if rung == "rethink":
                return self.skills.rethink()
            if rung == "stop":
                self._give_up(f"I kept thinking it was done, but it is not: {self._rejected_missing}")
                return 0
            return 1
        if isinstance(item, SkillCall):
            return self.skills.run_skill(item.name, item.args)
        if isinstance(item, React):
            from wingman.live.handoff import react_phase

            done = react_phase(self, item)
            if self.task_active and self.recent and " is reached: " in self.recent[-1]:  # its `until` was seen
                self.skills.milestone("a real-time phase reached its goal")
            return done
        if isinstance(item, Automate):
            if item.asked and self.skills.triaged_by_hints():
                return self._routine_asked(item)
            return self.skills.escalate(item.goal)
        return self.skills.unverified(item.text)

    def _routine_asked(self, item: Automate) -> int:
        """The brain asked for a routine on a task that was stepped with no triage call: triage decides now, as it
        would have at the start. "routine" goes the same way as then (a setup first when what it acts on is not on
        screen); anything else is told to carry on step by step, as after a "steps" triage at the start."""
        kind = self.skills.triage(why="the brain asked for a routine")
        if not self.task_active:
            return 0  # triage ended it: a request to wait for something later
        if kind != "routine":
            return self.skills.escalate(item.goal)  # refused: not a task that needs a routine
        if self.skills.ready_for_routine():
            return self.skills.after_ready()
        return 1 if self.task_active else 0

    def _read_app(self, full: bool = False, many_texts: bool = False) -> Observation:
        """The target app's elements. full: without leaving out a browser's own toolbar, bookmarks and menus.
        many_texts: far more of the page's static text (for a question; the usual read keeps the first 60 lines)."""
        self._windows_appeared()  # a window its last action opened is read, not the one it came from
        fresh, self._fresh_read = self._fresh_read, None
        self._read_reused = False
        if (fresh is not None and not full and not many_texts and fresh[0].pid == self.target_pid
                and self.clock() - fresh[1] <= FRESH_READ_S):
            self._read_reused = True  # older than the look's print: never the mask of a cloud picture
            return fresh[0]
        trims = full and getattr(self.observer, "browser_trim", False)
        if trims:
            self.observer.browser_trim = False
        try:
            read_all = getattr(self.observer, "read_all", None) if many_texts else None
            if read_all is not None:
                return read_all(self.target_pid, max_text=ANSWER_READ_TEXT)
            return self.observer.observe(vision=False, pid=self.target_pid)
        finally:
            if trims:
                self.observer.browser_trim = True

    def _note_if_nothing_changed(self, obs: Observation, seen=None) -> bool | None:
        """Compare the app's state (every element's role, label and value) and the window's pixels with what the
        last actions ran against. Pixel cells that were already changing before the actions (a video, a spinner)
        do not count. If nothing changed, tell the brain, or it assumes the actions worked; an action that keeps
        changing nothing is refused after SAME_ACTIONS tries (_futile). Returns whether it changed (None when no
        actions ran since the last look)."""
        sig = tuple((e.role, e.label, e.value) for e in obs.elements)
        acted_on = self._acted_on_sig
        pixels = change.changed(self._print_acted, seen, self._busy) if acted_on is not None else None
        same = acted_on is not None and sig == acted_on and pixels is not True
        if same and self.recent and "NOTHING changed" not in self.recent[-1]:
            self.recent[-1] += NO_CHANGE + " in the app: disabled, already done, or the wrong target)"
        if acted_on is not None:
            self.record_event({"event": "effect", "elements_changed": sig != acted_on, "pixels_changed": pixels})
            if same:
                for key in dict.fromkeys(self._acted_keys):
                    self._futile[key] = self._futile.get(key, 0) + 1
            else:
                self._futile.clear()
        self._acted_on_sig = self._print_acted = self._busy = None
        self._current_sig = sig
        return None if acted_on is None else not same
