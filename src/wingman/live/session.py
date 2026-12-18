"""The live session: a continuous loop over screen + voice, in the style of Skydive.

    you speak ──► mic ──► on_start: cancel whatever is running (barge-in)
                       ├► on_partial: early pass, only harmless actions (open an app) while you talk
                       └► on_end: full pass with your words as audio
    screen ──► latest frame + change signal (always fresh, ~4 fps)
    pass:  latest frame + UI elements + what you asked + what was done ──► brain (streams JSON lines)
           each line runs the moment it is complete; anything you say or do stops the stream
    after actions: wait for the screen to settle, then the next pass, until the brain writes "done"

Each pass sends the brain only the newest frame and a short text state, so a pass costs about the same at
minute ten as at second one.

With a skill store and slower models attached (live/skill_driver.py) it also gets faster with use: a request it
has done before replays a saved skill with no model call, the brain can call skills itself, a loop or a game
is handed to a routine a coder model writes, and runs that worked are saved as skills.
"""

from __future__ import annotations

import inspect
import os
import queue
import re
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Callable

import numpy as np

from wingman.actions import POINTER_KINDS, Action
from wingman.config import Settings
from wingman.control import Control
from wingman.live import change, instant
from wingman.live.demonstration import Demonstration
from wingman.live.protocol import (EARLY_SAFE_KINDS, SCREEN_REPLACING_KINDS, Automate, Check, Find,
                                   Heard, Invalid, LiveContext, Look, Say, SkillCall, Unknown, Watch, lines,
                                   live_system_prompt, parse_line, step_elements)
from wingman.live.keepawake import KeepAwake
from wingman.live.screen_stream import ScreenStream
from wingman.live.skill_driver import SkillDriver
from wingman.live.timeline import action_line, past, plain, stopped_note
from wingman.memory import RunLog
from wingman.perception import (CHOICE_ROLES, TEXT_INPUT_ROLES, Element, Geometry, Observation, draw_marks,
                                resize_to_width)
from wingman.runner import NO_SCREENSHOT, ActionRunner, resolve, succeeded
from wingman.runs import run_dir, write_attempts
from wingman.world import Halt

MAX_PENDING_AUDIO_S = 30.0
CONTROL_AUDIO_S = 3.0  # speech this short may be a control phrase ("stop", "watch me"): read before a brain hears it
RECENT_CAP, RECENT_KEEP = 400, 200  # the action history: past the cap the oldest lines go, down to the keep
REQUESTS_CAP = 50
# A failure that may pass: no connection, a local server restarting or loading the model, a dropped stream
PASSING_FAILURE = re.compile(r"cannot reach|connection|timed? ?out|refused|reset by peer|broken pipe|HTTP 50[0234]|"
                             r"loading|unreadable response|temporarily|try again", re.IGNORECASE)


class LiveSession:
    def __init__(self, settings: Settings, brain, screen: ScreenStream, observer, runner: ActionRunner,
                 control: Control, log: Callable[[str], None] = print, say: Callable[[str], None] | None = None,
                 run_log=None, clock: Callable[[], float] = time.monotonic,
                 on_status: Callable[[str, str], None] | None = None, ears=None, skills=None, memory=None,
                 deliberate=None, coder=None, foreground=None, uncover=None, pixels=None, triager=None,
                 verifier=None, watchers=None, coder_deep=None, windows=None,
                 on_event: Callable[[dict], None] | None = None, advisor=None):
        """foreground / uncover: etiquette.ForegroundPolicy / UncoverPolicy (how it shares the cursor with you, and
        what it does about a covered Chrome window); pixels: a world.WindowPixelSource for skills that read
        pixels. on_event: every run-log record as it happens, plus a few for the panel's timeline only (a pass and
        its model call starting, the check line, the action about to run and where), whether or not there is a
        run log."""
        self.ears = ears  # speech-to-text for brains that cannot hear audio themselves
        # The app Wingman is working in. It keeps working there (reading it through Accessibility and capturing
        # its window) even if you switch to another app meanwhile.
        self.target_pid: int | None = None
        self.plan = ""  # the rest of the brain's plan, from its last check line ("then 7, then Equals")
        self.nudge = ""  # its last reply had a plan and no action: the next pass is told so, and sampled warmer
        self.found = ""  # what its find matched on the whole page, shown on the next pass
        self._dead_scrolls: set = set()  # scrolls that moved nothing in this task: not tried again as they were
        self._cut = False  # its last reply was cut off at the output cap: the next one gets more room
        self.s = settings
        self.brain = brain
        self.screen = screen
        self.observer = observer
        self.runner = runner
        self.control = control
        self._out = log
        self.log = self._log
        self.say = say or (lambda text: None)
        self._run_log = run_log
        self.pinned_log = run_log is not None  # a run log given by the caller: no folder per task
        self.run_dir: Path | None = None  # this task's folder under <home>/runs (runs.py)
        self.clock = clock
        self.sleep: Callable[[float], None] = time.sleep  # skills wait with this (a seam for tests)
        self.on_status = on_status or (lambda state, detail: None)
        self.on_event = on_event or (lambda record: None)
        self.on_detail: Callable[[str], None] = lambda line: None  # detail lines as they are written (tests)
        self._shot_next = False  # coordinates came on a pass without a screenshot: the next pass gets one

        self.events: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.requests: list[str] = []
        self.recent: list[str] = []
        self.pending_audio: list[np.ndarray] = []
        self.partial_audio: np.ndarray | None = None
        self.typed: list[str] = []
        self.task_active = False
        self.steps = 0
        self.stops = 0      # stops so far (stop button, Esc Esc, a timeout): a model call in flight ends on a change
        self.taken = 0      # instructions taken up so far: HeadlessAgent waits for its own to be counted
        self.doing = "idle"  # the latest status, for saying what a busy session is busy with
        self._want_full = False
        self._want_early = False
        self._paused_announced = False
        self._retried_after_heard = False
        self._task_actions = 0
        self._guard_from = 0  # the loop guard only looks at `recent` from here on (moved on after advice)
        self._look_next = False  # the brain asked for a screenshot
        self._full_next = False  # ... and for the browser's own UI too
        self._last_stable: str | None = None  # the stable part of the last prompt: a change means a new prefix read
        self._empty_passes = 0  # passes in a row in which the brain did nothing
        self._instant_text: str | None = None  # a new request, tried against the instant table before anything else
        self.apps: Callable[[], list[str]] = instant.installed_apps  # app names for "open <app>" (a seam for tests)
        self._tabs_opened: dict[int, int] = {}  # browser pid -> tabs Wingman opened there (cmd+t, cmd+n, open_url)
        self._own_titles: dict[int, set[str]] = {}  # ... the user's window titles before it opened the first
        self._tab_titles: dict[int, set[str]] = {}  # ... and the titles its own tab showed (it opened or acted there)
        self._in_own_tab = False  # the last action went to a tab Wingman opened: its next title is that tab's too
        # "Nothing visibly changed": a print of the window's pixels just before the reply's first action, and the
        # cells that were already changing on their own before it (change.py)
        self._print_acted = None
        self._busy = None
        self._acted_keys: list[tuple] = []  # what the last reply's actions were (kind, target, text)
        self._futile: dict[tuple, int] = {}  # an action -> times in a row it changed nothing
        self._refusals = 0  # passes in a row whose action was refused for that: two climb the ladder
        self._pass_no = 0
        self._timing: dict = {}  # where this pass's time goes (written with the pass record)
        self._fresh_read: tuple[Observation, float] | None = None  # a read just made for the instant check
        self.pixels = pixels
        self.uncover = uncover
        self.watchers = watchers  # a watchers.WatcherStore: "tell me when ..." requests
        self._last_app = ""
        if foreground is not None:  # "using your cursor": a suffix on the action's own line; the detail goes to agent.log
            foreground.attach(self.detail, self._status)
        if uncover is not None:
            uncover.attach(self.log, self._status)
        # Which window a task works in: windows (perception.MacWindows) lists app processes, their window titles,
        # and raises one; without it nothing can be checked and the app in front is used, as before.
        self.windows = windows
        self.foreground = foreground
        self.target_title = ""  # the target's focused window, as last announced
        self._refusal = ""  # the request named a window that is not there: say so instead of acting
        # (pid, window titles) of the user's own pages when a task had to set itself up: kept out of (_guard)
        self._user_pages: tuple[int, set[str]] | None = None
        if foreground is not None:
            foreground.where = self.current_title
        self.skills = SkillDriver(self, skills, memory, deliberate, coder, triager, verifier, coder_deep,
                                  advisor=advisor)  # advisor: the cloud advisor (advisor.py); None = from Settings
        self.demo = Demonstration(self)  # "watch me": you show it how, it stops acting and learns from what it saw
        # Surviving hours: the Mac stays awake while a task runs; failures are retried, then pause a long task
        self.keep_awake = KeepAwake(log=self.detail) if settings.keep_awake else None
        self._fail_streak = 0
        self._paused_at: float | None = None  # when a pause began (you took over, or a failure)
        self._resume_saved: dict | None = None  # a long task's saved state, being resumed (live/ongoing.py)
        if hasattr(runner, "check_typing_with"):
            runner.check_typing_with(lambda pid: self.observer.observe(vision=False, pid=pid))
        if hasattr(runner, "guard"):
            runner.guard = self._guard
        if hasattr(runner, "detail"):
            runner.detail = self.detail  # how an action was done (method, lane) goes to agent.log, not the transcript

    # ------------------------------------------------------------------ inputs (any thread)

    def on_speech_start(self) -> None:
        self.cancel.set()  # barge-in: stop the stream and any remaining actions now
        self.events.put(("speech_start", None))

    def on_speech_partial(self, audio: np.ndarray) -> None:
        self.events.put(("partial", audio))

    def on_speech_end(self, audio: np.ndarray) -> None:
        self.events.put(("speech", audio))

    def submit_text(self, text: str) -> None:
        self.cancel.set()
        self.events.put(("text", text))

    def set_brain(self, brain) -> None:
        """Swap the brain between passes (the panel's model menu)."""
        self.cancel.set()
        self.events.put(("brain", brain))

    def stop_task(self) -> None:
        """The panel's stop button: same as Esc Esc, except while it watches you show it how, when it throws away what
        it saw (Esc Esc keeps it: Esc is a common key in apps). A model call in flight ends within a tenth of a
        second."""
        self.stops += 1
        self.cancel.set()
        if self.demo.active:
            self.events.put(("discard", None))
        else:
            self.control.killed.set()

    def _plan_checked(self, item: Action, problem: str) -> None:
        """Record each time the bare-number safety net had a plan to compare with, and whether it stopped the action
        (its hit rate in real runs)."""
        self.record_event({"event": "plan_check", "element": item.element, "fired": bool(problem), "why": problem})
        if problem:
            self.log(f"   (plan check: {problem})")

    def interrupter(self) -> Callable[[], bool]:
        """The stop test for one model call (author.Interruptible): a stop or Esc Esc since the call began, and for
        calls made for the task, any new input. The background learner's calls end only on a stop: your next
        request must not cut off the lessons from the last one."""
        start = self.stops
        for_task = threading.current_thread().name != "wingman-learner"
        return lambda: (self.stops != start or self.control.killed.is_set()
                        or (for_task and self.cancel.is_set()))

    def new_conversation(self) -> None:
        """Forget earlier requests and what was done for them, so the next request starts on its own (between
        unrelated tasks, e.g. benchmark runs). Only between tasks."""
        if self.task_active:
            return
        self.requests, self.recent, self.typed = [], [], []
        self._acted_on_sig = self._print_acted = self._busy = None
        self._futile, self._acted_keys = {}, []
        self._guard_from = 0

    def reset_loop_guard(self) -> None:
        """Start the loop guard over: what was done before no longer counts as going in circles."""
        self._guard_from = len(self.recent)
        self._futile, self._refusals = {}, 0

    def wait_for_learning(self, timeout: float = 10.0) -> bool:
        """Block until skills and lessons from finished tasks are written (they are learned in the background)."""
        return self.skills.learner.drain(timeout)

    def resume(self) -> None:
        """Carry on with the current request after a takeover pause."""
        self.events.put(("resume", None))

    def _log(self, line: str) -> None:
        self._out(line)
        if self.run_dir is not None and not self.pinned_log:
            try:
                with (self.run_dir / "agent.log").open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def _open_run(self, request: str) -> None:
        """A folder for this task's run log, unless the caller keeps one (the benchmark) or keep_runs is 0."""
        if self.pinned_log or self.s.keep_runs <= 0 or self.s.home is None:
            return
        try:
            self.run_dir = run_dir(self.s.home / "runs", request, self.s.keep_runs)
        except OSError as e:
            self.run_dir, self._run_log = None, None
            self._out(f"⚠️  no run log for this task: {e}")
            return
        self._run_log = RunLog(self.run_dir / "run.jsonl")
        self.record_event({"event": "task_start", "request": request})
        self._notify({"event": "run_dir", "path": str(self.run_dir)})  # the panel's "Open log"

    @property
    def run_log(self):
        return self._run_log

    @run_log.setter
    def run_log(self, log) -> None:
        """A run log set by a caller is kept for every task (no folder of its own per task)."""
        self._run_log = log
        self.pinned_log = log is not None

    def call(self, fn: Callable[[], object]) -> Future:
        """Run fn on the session's own thread, between tasks (practice runs a skill version this way, so nothing
        else acts at the same time). Its result, or its exception, arrives in the Future."""
        future: Future = Future()
        self.events.put(("call", (fn, future)))
        return future

    def aim(self) -> None:
        """Work in the app you are looking at (not Wingman's own console)."""
        _, pid = self._frontmost()
        if pid is not None and pid not in (self.runner.host_pid, os.getpid()):
            self.target_pid = pid

    # ------------------------------------------------------------------ main loop (one thread)

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.tick(0.1)

    def tick(self, timeout: float = 0.1) -> None:
        self._take_events(timeout)
        if self.control.killed.is_set():
            self.stops += 1
            self.control.reset()
            if self.demo.active:  # Esc is common in apps: it ends watching, and what was shown is kept
                self.demo.finish("you pressed Esc twice", esc_end=True)
                return
            self._end_task("stopped: you pressed Esc twice")
            return
        try:
            self._work()
        except Halt as h:  # a model call was cut short by a stop or a new instruction: the next tick handles that
            self.log(f"⏹  stopped mid-thought: {h}")
            self._status("stopped", str(h))
        except Exception as e:  # noqa: BLE001 - a failed read or capture must not kill the session's thread
            self._failure("reading the screen", e)

    def _work(self) -> None:
        if self.demo.active:  # it is watching you: no pass, no action
            self.demo.tick()
            return
        if self.control.paused.is_set():
            if self.task_active and not self._paused_announced:
                self.log("⏸  paused: you took over. Talk or type to redirect, or press resume.")
                self._status("paused", "you took over")
                self._paused_announced = True
                self._pause_began()
            return
        ongoing = self.skills.task.ongoing if self.skills.task is not None and self.task_active else None
        if ongoing is not None and self._want_full:
            if ongoing.over():
                self._end_task(f"✅ {ongoing.minutes:.0f} minutes are up. {ongoing.summary or ''}".strip())
                return
            why = self.skills.checkpoint_due()
            if why:
                self.skills.checkpoint(why)
                if not self.task_active or self.control.killed.is_set():
                    return
        if self._want_full and self._refusal:  # the request named a window that is not open: never act elsewhere
            said, self._refusal = self._refusal, ""
            self.log(f"💬 {said}")
            self.say(said)
            self._end_task(f"🛑 {said}", speak=False)
            return
        if self._want_full:
            self._want_full = self._want_early = False
            self.cancel.clear()  # set by the input that asked for this pass; anything newer is still queued
            text, self._instant_text = self._instant_text, None
            if text and self._try_instant(text):  # needs no model: done, or refused, with no call at all
                return
            if self.skills.fast is not None:
                if self.skills.fast_ready():  # what it works on is on screen
                    self.skills.run_fast()  # a request it has done before: no model call for the actions
                    self._task_actions += 1
                    if self._interrupted() or not self.task_active:
                        return
                elif not self.task_active:
                    return  # it is not on screen and cannot be set up: stopped, the skill not run
                # else the setup runs through the passes below, and the skill replays after it
            elif (self.skills.should_triage() and self.skills.triage() == "routine") or self.skills.setup_verified:
                if self.skills.ready_for_routine():  # what it acts on is on screen: no slow passes first
                    self._task_actions += self.skills.after_ready()  # the saved skill that waited, else a routine
                    if self._interrupted() or not self.task_active:
                        return
                elif not self.task_active:
                    return  # it is not on screen and cannot be set up: stopped, nothing run or written
                # else the setup runs through the passes below
            self._pass(early=False)
        elif self._want_early:
            self._want_early = False
            self._pass(early=True)

    def _take_events(self, timeout: float) -> None:
        try:
            first = self.events.get(timeout=timeout)
        except queue.Empty:
            return
        batch = [first]
        while True:  # coalesce everything that queued up while we were busy
            try:
                batch.append(self.events.get_nowait())
            except queue.Empty:
                break
        for kind, payload in batch:
            if kind == "speech_start":
                self.partial_audio = None
            elif kind == "partial":
                if self.brain.hears_audio:
                    self.partial_audio = payload
                    self._want_early = True
            elif kind == "speech":
                self.partial_audio = None
                if self.brain.hears_audio and not self.demo.active:
                    if self._spoken_control(payload):
                        continue
                    self.pending_audio.append(payload)
                    self._new_instruction()
                    continue
                text = self._transcribe(payload)
                self._notify({"event": "heard", "text": text})  # the ask box swaps its live words for these
                if text and self._control(text):
                    continue
                if text:
                    self.typed.append(text)
                    self._new_instruction(text)  # first: a new task opens its run folder
                    self.log(f"🗣  {text}")
            elif kind == "text":
                if self._control(payload):
                    continue
                self.typed.append(payload)
                self._new_instruction(payload)  # first: a new task opens its run folder
                self.log(f"⌨️  {payload}")
            elif kind == "brain":
                self.brain = payload
                self.log(f"🔁 brain: {payload.profile.name}")
                self._status("idle", "")
            elif kind == "call":
                fn, future = payload
                if future.set_running_or_notify_cancel():
                    try:
                        future.set_result(fn())
                    except Exception as e:  # noqa: BLE001 - handed to whoever waits on it
                        future.set_exception(e)
            elif kind == "resume" and self.demo.active:
                self.demo.finish("you pressed resume")
            elif kind == "discard" and self.demo.active:
                self.demo.cancel("you pressed Stop")
                if self.task_active:
                    self._end_task("stopped: you pressed Stop")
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
                if self.task_active:
                    self.log("▶️  resuming" + self._took_over_note())
                    self._want_full = True

    def _spoken_control(self, audio) -> bool:
        """For a brain that hears audio itself: a short utterance is transcribed first (about 0.1 s with Whisper), so
        "stop", "watch me", "remember ..." said aloud are acted on as when typed. True if it was one of those."""
        if self.ears is None or len(audio) > CONTROL_AUDIO_S * 16000:
            return False
        try:
            text = self.ears.transcribe(audio)
        except Exception as e:  # noqa: BLE001 - the brain still hears the audio
            self.detail(f"(could not read a short utterance for control words: {e})")
            return False
        return bool(text) and self._control(text)

    def _transcribe(self, audio) -> str:
        if self.ears is None:
            self.log(f"🙉 {self.brain.profile.name} can't hear and speech-to-text is off; type instead")
            return ""
        self._status("thinking", "transcribing")
        try:
            text = self.ears.transcribe(audio)
        except Exception as e:  # noqa: BLE001 - a failed transcription should not end the session
            self.log(f"❌ speech-to-text failed: {e}")
            self._status("error", "speech-to-text failed")
            return ""
        if not text:
            self.log("💬 I didn't catch that. Hold the talk key a little longer and try again.")
            self._status("idle", "")
        return text

    def _new_instruction(self, text: str | None = None) -> None:
        was_active = self.task_active
        self.taken += 1
        self.aim()  # the app you were looking at when you asked
        self._task_actions = 0
        self._retried_after_heard = False
        self.plan = self.nudge = ""  # planned for what you said before
        if not was_active:
            self._dead_scrolls = set()
            self._user_pages = None
            self._futile, self._acted_keys, self._refusals = {}, [], 0
        self.control.reset()  # a new instruction resumes from a takeover pause
        self._paused_announced = False
        self.task_active = True
        self.steps = 0
        self._empty_passes = 0
        self._want_full = True
        self._instant_text = text if (text and not was_active) else None  # a correction is the brain's to read
        if not was_active:
            if self.keep_awake is not None:
                self.keep_awake.hold()
            self._fail_streak, self._paused_at = 0, None
            self._open_run(text or "speech")
            if self.run_log is None or self.pinned_log:  # no record of its own: the panel still hears of it
                self._notify({"event": "task_start", "request": text or "speech"})
            self._resolve_target(text or "")
            self._announce_target()
        if self.uncover is not None and not was_active:
            self.uncover.new_task()
        self.skills.begin(text, was_active)

    # ------------------------------------------------------------------ one pass

    def _pass(self, early: bool) -> None:
        """One look, one reply with its actions as they stream, and the wait for the screen to settle. Where the time
        went is recorded per pass (the pass record's "timing", one ⏱ line in agent.log) and per action (action
        events)."""
        self._pass_no += 1
        self._timing = {"pass": self._pass_no, "early": early}
        self._pass_at = self.clock()
        self._pass_record = None
        if not early:
            self._notify({"event": "pass_start", "pass": self._pass_no})
        try:
            self._one_pass(early, self._timing)
        finally:
            self._write_timing(self._timing)

    def _one_pass(self, early: bool, t: dict) -> None:
        self.cancel.clear()
        self._status("thinking", "getting a head start while you talk" if early else "")
        if not early:
            self.check_covered()
        frame = self.screen.latest()
        question = self.skills.task is not None and self.skills.is_question()
        obs = self._read_app(full=self._full_next, many_texts=question)
        t["read_s"] = self._since_pass()
        self._follow_own_tab(obs.pid)
        if not early:
            self.current_title()
        seen = None if early else self._print(obs)  # the window's pixels now: did the last actions change them?
        self._seen_print = seen
        self._bound_memory()
        self._last_app = obs.app
        changed = self._note_if_nothing_changed(obs, seen)
        image = self._screenshot(obs, frame) if self._wants_screenshot(obs, changed) else None
        if not early:
            self.skills.on_look(obs, _jpeg(image) if image is not None and self.skills.task is not None
                                and self.skills.task.ongoing is not None and not self.skills.task.ongoing.began
                                else None, obs.geometry)
        self.skills.commit_batch(changed)
        if changed is not None:
            self.runner.effect(changed)  # an input method that keeps doing nothing in this app is dropped
        audio = self._audio_for_pass(early)
        lessons, skills, advice = self.skills.context(obs.app, obs)
        extra = self.skills.extra_context(obs, obs.app) if not early else {}
        ctx = LiveContext(
            # the request is in the stable part from the first pass on, so the second pass does not re-read it
            requests=self.skills.shown_requests(list(self.requests) + ([] if early else list(self.typed))),
            recent=list(self.recent), app=obs.app,
            # a question is answered from the page's text: more of it, within about 2,000 tokens
            elements=step_elements(obs, image is not None, self.s.step_max_controls,
                                   self.s.answer_max_text if question else self.s.step_max_text,
                                   self.s.answer_text_chars if question else self.s.step_text_chars),
            new_speech_text="; ".join(self.typed) if self.typed else None,
            new_speech_audio=audio is not None,
            speech_in_progress=early,
            screen_size=(obs.geometry.image_w, obs.geometry.image_h) if obs.geometry else None,
            lessons=lessons, skills=skills, advice=advice, plan=self.plan, nudge="" if early else self.nudge,
            found="" if early else self.found,
            notes=extra.get("notes", []), strategy=extra.get("strategy", ""), ongoing=extra.get("ongoing", ""),
            tracked=extra.get("tracked", ""), shown=extra.get("shown", ""), canvas=image is not None and _poor(obs, self.s.vision_min_elements),
        )
        profile = self.brain.profile
        system = live_system_prompt(profile.vision, self.brain.hears_audio, profile.coord_scale,
                                    self.s.live_max_batch, self.skills.has_skills, self.skills.can_automate,
                                    self.watchers is not None and self.skills.coder is not None)

        started = self.clock()
        first_line_at = None
        executed, heard, done = 0, False, False
        pending = None  # a skill, a routine or a repair to run once the stream is closed
        look = asked = checked = False
        done_here: dict = {}  # actions already run in this reply -> the app's state before they ran
        plan_said = ""  # the plan this reply's check line wrote, for the bare-number safety net
        failed, dropped = "", 0  # why an action of this reply was not carried out; the later ones not run
        gave_up = ""  # a question that keeps needing your cursor stops and says what it sees
        said = ""  # what it said to you (a say line), as opposed to asking with ask_user
        last_check = None  # this reply's check line
        found_now = False  # it asked to find a text: the next pass shows what matched
        if not early:
            self.found = ""  # shown once, on this pass
        last_target = None  # the element the last action of this reply went to, as planned
        wait_enabled = False  # it pressed a disabled control: wait for the screen to change before looking again
        last_action_at = started
        raw: list[str] = []
        cut: list[str] = []  # a last line the output cap cut off: never run
        refused_repeat = False  # an action was refused for repeating one that changed nothing
        lenient = self._is_ongoing() or (image is not None and _poor(obs, self.s.vision_min_elements))
        stable = ctx.stable_text()
        stable_changed = stable != self._last_stable
        self._last_stable = stable
        self._acted_keys = []
        t["prompt_s"] = self._since_pass()  # the read, the screenshot (if any) and the prompt, before the model
        if not early:
            self._notify({"event": "model_start", "pass": self._pass_no, "screenshot": image is not None})
        try:
            prompt = ctx.render()
            for line in lines(self._timed(self._stream(system, ctx, image, audio), t), cut=self._reply_cut,
                              on_cut=cut.append):
                if first_line_at is None:
                    first_line_at = self.clock() - started
                raw.append(line)
                if self._interrupted():
                    self.log(f"⏹  stopped mid-thought: {self._interrupt_reason()}")
                    break
                item = parse_line(line)
                if failed:  # one action was not carried out: everything after it in this reply rested on it
                    dropped += isinstance(item, (Action, Invalid, Unknown, SkillCall, Automate, Watch))
                    continue
                if isinstance(item, Heard):
                    if not self.brain.hears_audio:
                        continue  # it was given your words as text; an echo adds nothing
                    heard = True
                    if not early and item.text:
                        self.requests.append(item.text)
                        self.skills.heard(item.text)
                        self.log(f"🗣  {item.text}")
                elif isinstance(item, Check):
                    if not early and (checked or executed):
                        break  # re-evaluating without a new look: the rest waits for the next pass
                    checked = True
                    t.setdefault("check_s", self._since_pass())
                    if not early:
                        self._notify({"event": "check", "text": item.text, "next": item.next,
                                      "complete": item.complete})
                        self.log(f"💭 {plain(item.text, 120)}" + (f" → next: {plain(item.next, 80)}"
                                                                  if item.next and not item.complete else ""))
                        self.skills.checked(item.text)
                        self.plan = item.next
                        plan_said = item.next or item.text  # what this reply itself says it will do next
                        last_check = item
                    nothing = not (self._task_actions or executed)
                    if item.complete and not early and self._no_finish():
                        break
                    if item.complete and not early and (not nothing or self.skills.verifier is not None):
                        if self._claim_complete(item.text, nothing_done=nothing):
                            done = True
                        else:
                            pending = REJECTED  # the rest was planned on a false "done"
                        break
                    if not early and self.skills.verifying:
                        pending = item  # a routine said it finished, the screen says otherwise: repair it
                        break
                elif isinstance(item, Invalid):
                    self.recent.append(f"{item.kind} -> not done: {item.error}")
                    failed = item.error
                elif isinstance(item, Unknown):
                    self.recent.append(f"{item.name} -> not done: that is not an action here (type into a field "
                                       "replaces what is in it)")
                    failed = f"{item.name} is not an action here"
                elif isinstance(item, Find):
                    if not early:
                        self.found, found_now = self._find_on_page(item.text), True
                        self.log(f"🔍 find \"{item.text}\"")
                    break
                elif isinstance(item, Look):
                    look = not early
                    self._full_next = look and item.full
                    break
                elif isinstance(item, (SkillCall, Automate, Watch)):
                    if not early:
                        pending = item
                    break
                elif isinstance(item, Say):
                    self.log(f"💬 {item.text}")
                    self.say(item.text)
                    asked = True
                    said = item.text
                elif isinstance(item, Action):
                    if early and item.kind not in EARLY_SAFE_KINDS:
                        break  # wait for the user to finish before doing anything that matters
                    if item.kind == "done" and self._no_finish():
                        if not item.success:
                            pending = RETHINK  # it gave up: the stuck ladder decides, not the end of a long task
                        break
                    if item.kind == "done":
                        if not item.success:
                            done = True
                            self._end_task("🛑 " + (item.summary or "could not do it"))
                        elif self._claim_complete(item.summary or "done"):
                            done = True
                        else:
                            pending = REJECTED
                        break
                    if item.kind == "ask_user":
                        self.log(f"💬 {item.question}")
                        self.say(item.question or "")
                        asked = True
                        break
                    if executed >= self.s.live_max_batch:
                        break
                    relabelled, why_not = _by_label(item, obs)
                    if item.kind == "scroll" and _scroll_key(item) in self._dead_scrolls:
                        why_not = f"that scroll already failed to move the page; {SCROLL_INSTEAD}"
                    if (not why_not and not executed and item.element is not None and not item.label
                            and PLAN_TARGET.search(plan_said)):
                        why_not = _plan_conflict(item, obs, plan_said)
                        self._plan_checked(item, why_not)
                    if why_not:
                        self.recent.append(f"{item.kind} -> not done: {why_not}")
                        self.log(f"   (not done: {why_not})")
                        failed = why_not
                        continue
                    checked_at = self.clock()
                    if executed:  # the rest of the reply was planned on `obs`: go on only while that still holds
                        why, view = _batch_broken(item, obs, self.observer.observe(vision=False, pid=self.target_pid),
                                                  last_target)
                        if why:
                            self._out(stopped_note(why))  # plain on screen; agent.log gets the detail only
                            self.detail(f"   (stopped the reply there: {why}; looking again)")
                            break
                    else:
                        view = obs
                        # the model took seconds: is its target still the element it read? (a cheap read of just it)
                        moved = self._target_moved(item, obs)
                        if moved:
                            self.recent.append(f"{friendly(item, obs)} -> not done: {moved}; look again")
                            self.log(f"   (not done: {moved})")
                            self.record_event({"event": "stale_target", "action": item.describe(), "why": moved})
                            failed = moved
                            continue
                    key = _action_key(item, resolve(item, obs)[0])
                    if self._futile.get(key, 0) >= SAME_ACTIONS:
                        why = (f"you did exactly this {self._futile[key]} times and nothing changed; do something "
                               "else, or say what is in the way")
                        self.recent.append(f"{friendly(item, obs)} -> not done: {why}")
                        self.log(f"   (not done: {why})")
                        self.record_event({"event": "same_actions", "action": item.describe(),
                                           "times": self._futile[key]})
                        refused_repeat = True
                        break  # the rest of this reply was written by the same plan
                    same = (item.kind, item.element, item.x, item.y, item.text, item.keys, item.app, item.url, item.dy)
                    if same in done_here and (item.kind in IDEMPOTENT_KINDS or done_here[same] == _state(view)):
                        self.log(f"   (dropped a repeat in the same reply: {item.describe()})")
                        continue
                    done_here[same] = _state(view)  # pressed again on purpose only once this has changed
                    last_target = resolve(item, obs)[0]
                    if self.control.takeover_pauses and not self.control.wait_user_idle():
                        self.control.paused.set()  # you kept moving the mouse: treat it as taking over
                        break
                    if not executed and not early:  # the pixels just before acting, and what changed on its own
                        before = self._print(obs)
                        self._busy, self._print_acted = change.moving(seen, before), before
                    tabs = self._titles_before_new_tab(item, obs)
                    self._in_own_tab = self._wingman_tab_in_front(obs.pid)
                    at = self.clock() - started
                    said = friendly(item, obs)
                    self._notify({"event": "acting", "said": said, "point": resolve(item, obs)[1]})
                    self._status("acting", said)
                    self.control.executing.set()
                    acting_at = self.clock()
                    t.setdefault("first_action_s", round(acting_at - self._pass_at, 3))
                    try:
                        outcome = self.runner.run(item, obs, profile.coord_scale)
                    finally:
                        self.control.executing.clear()
                    executed += 1
                    last_action_at = self.clock()
                    self._acted_keys.append(key)
                    self._note_new_tab(item, obs, tabs, outcome)
                    self._record_action(t, executed, item, raw[-1], checked_at, acting_at, last_action_at, outcome,
                                        said)
                    self._acted_on_sig = getattr(self, "_current_sig", None)
                    self._retarget(item)
                    took = getattr((getattr(self.runner, "last", None) or (None, None, None))[2], "took_over", False)
                    if took and self.skills.task is not None:
                        self.skills.task.foreground_actions += 1
                        if self.skills.is_question() and self.skills.task.foreground_actions >= QUESTION_FOREGROUND:
                            gave_up = self._what_it_sees(obs)  # reading should not need your cursor
                    if item.kind == "scroll" and not succeeded(outcome):  # the executor's reason goes to the log
                        self._dead_scrolls.add(_scroll_key(item))
                        self.log(f"   (scroll failed: {outcome})")
                        outcome = f"not done: scrolling did not move the page; {SCROLL_INSTEAD}"
                    self.recent.append(f"[{obs.app}] {said} -> {outcome}{relabelled}")
                    self.skills.record(item, obs, outcome)
                    refused = getattr(self.runner, "refused", "") if not succeeded(outcome) else ""
                    if _going_in_circles(self.recent[self._guard_from:], lenient=lenient):
                        rung = self.skills.next_rung()
                        if rung == "automate":
                            self.log("🤖 I keep repeating myself: this looks like a job for a routine")
                            pending = Automate("")
                        elif rung == "rethink":
                            pending = RETHINK
                        else:
                            self._give_up("I was repeating the same action without getting anywhere.")
                            done = True
                        break
                    self._out(action_line(said, outcome, acting_at - started if executed == 1 else None))
                    self.detail(f"▶ {item.describe()}  ({at:.1f}s)  → {outcome}")  # agent.log: one line per action
                    if outcome.startswith(f"not done: {NO_SCREENSHOT}"):
                        self._shot_next = self.brain.profile.vision and self.s.vision != "never"
                    if not succeeded(outcome):
                        wait_enabled = refused == "disabled"
                        failed = outcome
                        continue
                    if gave_up:
                        break
                    if item.kind in SCREEN_REPLACING_KINDS:
                        break  # the rest of the batch was planned against a screen that is now gone
        except Exception as e:  # noqa: BLE001 - a failed pass must not kill the session
            failed_with = e
        else:
            failed_with = None
            if raw or executed:
                self._fail_streak = 0
        finally:
            t["model_s"] = round(t.get("_last_chunk", self.clock()) - started, 3)
            t["executed"] = executed
            self._record(early, started, first_line_at, executed, heard, done, raw, locals().get("prompt"),
                         ctx.token_estimate(system), stable_changed)
        if failed_with is not None:
            self._failure("the model", failed_with)
            return

        if cut and not early:  # the output cap cut the last line short: it did not run, and the brain is told
            self.log(f"   (reply cut off at the output cap; its last line did not run: {_short_text(cut[0], 80)})")
            self.recent.append(f"(not run) your reply was cut off; its last line did not run: {_short_text(cut[0], 60)}")

        if gave_up and not early:
            self.log(f"💬 {gave_up}")
            self.say(gave_up)
            self._end_task(f"🛑 {gave_up}", speak=False)
            return
        if dropped:
            note = f"dropped {dropped} later action{'s' if dropped > 1 else ''}: they were planned on that one working"
            self.log(f"   ({note})")
            self.recent.append(f"(not run) {note}")
        self._consume_inputs(early, heard)
        if not early:
            self._after_reply(obs, last_check, executed or done or pending is not None or look or asked or found_now)
        self._look_next = look or self._shot_next
        self._shot_next = False
        self._full_next = self._full_next and look
        if early:
            self._status("listening", "")
            return
        if done or self._interrupted():
            return
        if executed and self.dry_run:
            self.end_dry_run(f"the next {'step' if executed == 1 else f'{executed} steps'} shown above")
            return
        if pending is not None:
            executed += self._run_pending(pending)
            if self._interrupted() or not self.task_active:
                return
        self.steps += 1
        if executed == 0:
            if heard and not self._retried_after_heard:
                # It only wrote down what it heard. Look again with the request as text before giving up.
                self._retried_after_heard = True
                self._want_full = True
                return
            self._retried_after_heard = False
            if look or found_now:
                self._want_full = True  # it asked to see the screen or find a text: that is not doing nothing
                return
            if refused_repeat:  # told to do something else: look again at once; told twice, the ladder decides
                self._refusals += 1
                if self._refusals < 2:
                    self._want_full = self.task_active
                    return
                self._refusals = 0
                rung = self.skills.next_rung()
                if rung == "stop":
                    self._give_up("I was repeating the same action without getting anywhere.")
                    return
                self._task_actions += self.skills.escalate() if rung == "automate" else self.skills.rethink()
                self._want_full = self.task_active and not self._interrupted()
                return
            if said and "?" not in said and self.skills.is_question():
                self.skills.answered()  # the request was to be told something: the answer is the result
                self._end_task(f"✅ answered: {said}", speak=False)  # it was said already
                return
            if said and "?" not in said:
                # "The form has been submitted": a completion claim, checked like one, not a turn handed to you
                if self._claim_complete(said, nothing_done=not self._task_actions):
                    return
                self._run_pending(REJECTED)
                self._want_full = self.task_active and not self._interrupted()
                return
            if asked:
                self._end_task("💬 waiting for your answer")
                return
            self._nothing_done()
            return
        self._retried_after_heard = False
        self._empty_passes = self._refusals = 0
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
        if wait_enabled:  # looking again at once would show the same disabled control
            self._status("watching", "waiting for it to be enabled")
            self._wait_for_change(3.0)
            t["settle_s"] = round(self.clock() - settle_at, 3)
            self._want_full = self.task_active
            return
        self._status("watching", "checking the result")
        self.screen.wait_settled(after=last_action_at, timeout=1.5)
        t["settle_s"] = round(self.clock() - settle_at, 3)
        self._want_full = self.task_active

    # ------------------------------------------------------------------ requests that need no model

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
        if not what or (what == "resume" and not self.task_active):
            return False
        self.log(f"⌨️  {text}")
        if not self.task_active:
            self.log(f"   (nothing to {what}: no task is running)")
            return True
        self.record_event({"event": "instant", "intent": what, "request": text})
        if what == "stop":
            self.stops += 1  # a model call in flight ends on this
            self._end_task("stopped: you said stop")
        elif what == "pause":
            self.control.paused.set()
            self._paused_announced = True
            self._pause_began()
            self.log("⏸  paused: say or type resume to carry on")
            self._status("paused", "you asked")
        else:
            self.control.reset()
            self._paused_announced = False
            self._fail_streak = 0
            self.log("▶️  resuming" + self._took_over_note())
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
            said = friendly(action, obs)
            self._notify({"event": "acting", "said": said, "point": resolve(action, obs)[1]})
            self._status("acting", said)
            self.control.executing.set()
            try:
                outcome = self.runner.run(action, obs)
            finally:
                self.control.executing.clear()
            self._retarget(action)
            self._note_new_tab(action, obs, tabs, outcome)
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

    # ------------------------------------------------------------------ per action: still there, and timing

    def _target_moved(self, item: Action, obs: Observation) -> str:
        """Why the element an action targets is no longer the one the brain read (gone, another role or text, moved
        more than STAYS_PUT), from a cheap read of just that element; "" if it is, or nothing can tell."""
        recheck = getattr(self.observer, "recheck", None)
        target = resolve(item, obs)[0] if item.element is not None else None
        if recheck is None or target is None:
            return ""
        try:
            now = recheck(target)
        except Exception:  # noqa: BLE001 - cannot read it: the runner resolves it as before
            return ""
        what = f'[{target.id}] {target.role.removeprefix("AX")} "{_short_text(_shows(target) or "", 30)}"'
        if now is None:
            return f"{what} is gone since you looked"
        if now.role != target.role or _shows(now) != _shows(target):
            return f'{what} changed since you looked (now {now.role.removeprefix("AX")} "{_short_text(_shows(now), 30)}")'
        (x0, y0), (x1, y1) = target.center, now.center
        if abs(x1 - x0) > STAYS_PUT or abs(y1 - y0) > STAYS_PUT:
            return f"{what} moved since you looked"
        return ""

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

    def _since_pass(self) -> float:
        return round(self.clock() - self._pass_at, 3)

    def _timed(self, chunks, t: dict):
        """The brain's stream, noting when its first text arrived and its last."""
        sent = self.clock()
        for chunk in chunks:
            now = self.clock()
            if chunk and "first_token_s" not in t:
                t["first_token_s"] = round(now - self._pass_at, 3)  # since the pass began
                t["model_wait_s"] = round(now - sent, 3)  # since the request went out: reading the prompt
            t["_last_chunk"] = now
            yield chunk

    def _reply_cut(self) -> bool:
        usage = getattr(getattr(self.brain, "client", None), "last_usage", None)
        return getattr(usage, "finish", None) == "length"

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

    def _write_timing(self, t: dict) -> None:
        """The pass record, written once the pass is over (settle included) with its timing in "timing", and one ⏱
        line in agent.log (not on screen)."""
        t.pop("_last_chunk", None)
        t["total_s"] = self._since_pass()
        record, self._pass_record = self._pass_record, None
        if record is not None and self.run_log:
            self.record_event({**record, "timing": t})
        elif not t.get("early"):
            self._notify({"event": "pass", "early": False, "executed": t.get("executed", 0), "timing": t})
        parts = [("read", "read_s"), ("first token", "first_token_s"), ("first action", "first_action_s"),
                 ("model", "model_s"), ("actions", "actions_s"), ("settle", "settle_s"), ("total", "total_s")]
        shown = " · ".join(f"{name} {t[key]:.2f}" for name, key in parts if t.get(key) is not None)
        self._log_file(f"⏱ pass {t['pass']}{' (early)' if t['early'] else ''}: {shown} s")

    def detail(self, line: str) -> None:
        """A line for agent.log only (ids, lanes, timings, whole texts): the transcript stays plain."""
        self._log_file(line)
        try:
            self.on_detail(line)
        except Exception:  # noqa: BLE001
            pass

    def current_title(self) -> str:
        """The target window's title as it is now (a tab that navigated has a new one), kept in target_title."""
        if self.windows is not None and self.target_pid is not None:
            try:
                titles = self.windows.titles(self.target_pid)[:1]
            except Exception:  # noqa: BLE001 - keep the last one known
                titles = []
            if titles:
                self.target_title = titles[0]
        return self.target_title

    def _log_file(self, line: str) -> None:
        """A line for agent.log only (timings): the panel and the terminal stay readable."""
        if self.run_dir is not None and not self.pinned_log:
            try:
                with (self.run_dir / "agent.log").open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def _watch(self, item: Watch) -> int:
        """Set up a watcher in the background, only when you asked to be told or to react to something later. It
        ends the task only when that is all you asked; something to do now still has to be done."""
        if self.watchers is None or self.skills.coder is None:
            self.recent.append("watch -> not done: watching is not set up here (it needs a coder model)")
            return 1
        asked, only = self.skills.watch_asked()
        if asked and self.dry_run:
            self.end_dry_run(f"it would keep an eye out for: {item.when}")
            return 0
        if not asked:
            self.log(f"   (no watcher: nobody asked to be told about {item.when!r})")
            self.recent.append("watch -> not done: the user did not ask to be told about something later; do what "
                               "they asked now")
            return 1
        from wingman.live.watching import create_in_background

        coder = getattr(self.skills.coder, "inner", self.skills.coder)  # outlives the task: your next words go on
        create_in_background(self, self.watchers, coder, item.when, item.then, self._last_app)
        said = f"I'll keep an eye out for: {item.when}" + (f", and then {item.then}" if item.then else "")
        if not only:
            self.log(f"👀 {said}")
            self.recent.append(f"watch -> set up ({item.when}); the rest of the request still has to be done now")
            return 1
        task = self.skills._task()
        task.method, task.learnable = "watch", False
        self._end_task(f"✅ {said}")  # spoken too, when spoken replies are on
        return 0

    def _claim_complete(self, claim: str, nothing_done: bool = False) -> bool:
        """The brain says the request is done. That is a claim: with a deliberate model it is checked from the
        screen first. True if the task ended as a success. With nothing done in the task yet, the verifier is told
        so (the screen may show an earlier run's result), and a confirmed claim ends as "already done", which is
        not work: it saves and credits nothing."""
        verdict = self.skills.verify(claim, nothing_done=nothing_done)
        if verdict["complete"] and self.skills.setup_running():
            if self._user_page_in_front():  # nothing was opened, and it is there: it was on the user's page already
                self._user_pages = None
            self.skills.setup_confirmed(verdict.get("evidence") or claim)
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
        return False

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
        rung = self.skills.next_rung()
        if rung == "stop":
            self._give_up("I didn't find anything to do for that. Try rephrasing, or pick a stronger model."
                          if self._task_actions == 0 else
                          "I found nothing more to do, but the request does not look complete.")
            return
        self._task_actions += self.skills.escalate() if rung == "automate" else self.skills.rethink()
        self._want_full = self.task_active and not self._interrupted()

    def _wait_for_change(self, timeout: float) -> bool:
        """Wait until the target app's state differs from what the last pass saw. True if it changed."""
        before = getattr(self, "_current_sig", None)
        seen = getattr(self, "_seen_print", None)
        deadline = self.clock() + timeout
        while self.clock() < deadline and not self._interrupted():
            self.sleep(0.2)
            obs = self.observer.observe(vision=False, pid=self.target_pid)
            if tuple((e.role, e.label, e.value) for e in obs.elements) != before:
                return True
            if seen is not None and change.changed(seen, self._print(obs)):  # a canvas: its pixels changed
                return True
        return False

    def record_event(self, record: dict) -> None:
        """One line in the run log (e.g. each routine attempt), for finding out later what happened. The panel hears
        of it too (on_event)."""
        self._notify(record)
        if self.run_log:
            try:
                self.run_log.write(record)
            except OSError as e:
                self.log(f"⚠️  could not write the run log: {e}")

    def _notify(self, record: dict) -> None:
        """A record for the panel only (on_event); a UI hiccup must not stop the agent."""
        try:
            self.on_event(dict(record))
        except Exception:  # noqa: BLE001
            pass

    @property
    def dry_run(self) -> bool:
        """Dry-run mode: actions are decided and reported, none is carried out (ActionRunner.mode)."""
        return getattr(self.runner, "mode", "drive") == "dry_run"

    @property
    def background_only(self) -> bool:
        """Background mode: nothing takes the real cursor, the keyboard or the front window."""
        return getattr(self.runner, "mode", "drive") == "background"

    def end_dry_run(self, what: str) -> None:
        """A dry run ends at its first decision: the screen never changes, so there is nothing more to decide."""
        self._end_task(f"🧪 dry run: {what}; nothing was carried out")

    def _run_pending(self, item) -> int:
        """Run what the brain's line asked for after its stream closed. Returns the actions taken."""
        if item is RETHINK:
            return self.skills.rethink()
        if isinstance(item, Watch):
            return self._watch(item)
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
        if isinstance(item, Automate):
            if item.asked and self.skills.triaged_by_hints():
                return self._routine_asked(item)
            return self.skills.escalate(item.goal)
        return self.skills.unverified(item.text)

    def _routine_asked(self, item: Automate) -> int:
        """The brain asked for a routine on a task that was stepped with no triage call: triage decides now, as it
        would have at the start. "routine" goes the same way as then (a setup first when what it acts on is not on
        screen); anything else is told to carry on step by step, as after a "steps" triage at the start."""
        if self.skills.triage(why="the brain asked for a routine") != "routine":
            return self.skills.escalate(item.goal)  # refused: not a task that needs a routine
        if self.skills.ready_for_routine():
            return self.skills.after_ready()
        return 1 if self.task_active else 0

    def check_covered(self) -> None:
        """Before working in the target app: a fully covered Chrome window shows stale pixels and builds no page
        tree, so bring it forward (once per task) or warn, as settings.uncover_target says."""
        if self.uncover is not None and self.target_pid is not None:
            self.uncover.check(self.target_pid, self._last_app, may_raise=not self.background_only)

    def _give_up(self, reason: str) -> None:
        """The last rung: stop, and say plainly what it is stuck on, why it stopped and what it tried."""
        message = self.skills.stuck_message(reason)
        self.say(message)
        self._end_task(f"🛑 {message}")

    def _read_app(self, full: bool = False, many_texts: bool = False) -> Observation:
        """The target app's elements. full: without leaving out a browser's own toolbar, bookmarks and menus.
        many_texts: far more of the page's static text (for a question; the usual read keeps the first 60 lines)."""
        fresh, self._fresh_read = self._fresh_read, None
        if (fresh is not None and not full and not many_texts and fresh[0].pid == self.target_pid
                and self.clock() - fresh[1] <= FRESH_READ_S):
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

    def _wants_screenshot(self, obs: Observation, changed: bool | None) -> bool:
        """Text first: the element list is enough for most passes, and an image costs ~800 tokens of reading. A
        screenshot goes along when the list is poor (a canvas, custom UI), the last actions changed nothing, or the
        brain asked to look; settings.vision can force it on or off."""
        mode = self.s.vision
        if getattr(self.brain, "always_looks", False):  # the advisor driving: it sees every pass
            return True
        if not self.brain.profile.vision or mode == "never":
            return False
        if mode == "always" or self._look_next or changed is False:
            return True
        content = obs.content if obs.content is not None else \
            sum(1 for e in obs.elements if e.role not in ("AXMenuBarItem", "AXMenuItem"))
        return content < self.s.vision_min_elements

    def _screenshot(self, obs: Observation, frame):
        """The target app's window (or the screen), with the element ids drawn on it; sets obs.geometry."""
        own = getattr(self.brain, "screenshot", None)
        if own is not None:  # the advisor driving: what Settings says it sees, password fields masked
            return own(obs)
        if obs.pid is not None and obs.pid != self._frontmost()[1]:
            shot = self._grab_window(obs.pid)  # working in the background: look at just that app's window
            if shot is not None:
                full, (wx, wy, ww, wh) = shot
                img = resize_to_width(full, self.s.live_screenshot_width)
                obs.geometry = Geometry(img.width, img.height, ww, wh, wx, wy)
                return draw_marks(img, obs.elements, obs.geometry)
        if frame is None:
            return None
        img = resize_to_width(frame.image, self.s.live_screenshot_width)
        obs.geometry = Geometry(img.width, img.height, frame.points_w, frame.points_h)
        return draw_marks(img, obs.elements, obs.geometry)

    def _note_if_nothing_changed(self, obs: Observation, seen=None) -> bool | None:
        """Compare the app's state (every element's role, label and value) and the window's pixels with what the
        last actions ran against. Pixel cells that were already changing before the actions (a video, a spinner)
        do not count. If nothing changed, tell the brain, or it assumes the actions worked; an action that keeps
        changing nothing is refused after SAME_ACTIONS tries (_futile). Returns whether it changed (None when no
        actions ran since the last look)."""
        sig = tuple((e.role, e.label, e.value) for e in obs.elements)
        acted_on = getattr(self, "_acted_on_sig", None)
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

    def _retarget(self, action: Action) -> None:
        """After opening an app or a URL, that app becomes the one Wingman works in (and it says so)."""
        before = self.target_pid
        if action.kind == "open_app" and action.app:
            pid = self._pid_for_app(action.app)
            if pid is not None:
                self.target_pid = pid
        elif action.kind == "open_url":
            time.sleep(0.4)
            name, pid = self._frontmost() if not self.background_only else ("", self._pid_for_url(action.url or ""))
            if pid is not None and pid not in (self.runner.host_pid, os.getpid()):
                self.target_pid = pid
        if action.kind in ("open_app", "open_url") and (self.target_pid != before or action.kind == "open_url"):
            self._announce_target()

    def _resolve_target(self, request: str) -> None:
        """Hold a task to the window its request names: a quoted window or page title is looked for among that
        app's windows in every process of that name (a second Chrome is common in tests), raised if it is not in
        front, and refused if it is nowhere. A named app is used even when another one is in front."""
        if self.windows is None:
            return
        running = [(n, p) for n, p in self.windows.running() if p not in (self.runner.host_pid, os.getpid())]
        app = _named_app(request, [n for n, _ in running])
        title = _quoted_title(request)
        same = [p for n, p in running if app and n.lower() == app.lower()]
        if not title:
            if same and self.target_pid not in same:
                self.target_pid = same[0]
            return
        candidates = [(n, p) for n, p in running if not app or n.lower() == app.lower()]
        seen, matches = 0, []
        for name, pid in candidates:
            titles = self.windows.titles(pid)
            seen += len(titles)
            hit = next((t for t in titles if title.lower() in t.lower()), None)
            if hit is not None:
                matches.append((pid, hit))
        if len(same) > 1:
            self.log(f"   ({len(same)} {app} processes are running; using the one with a window titled \"{title}\")")
        if not matches:
            if not seen:  # no window could be read at all: nothing to check against
                self.log(f'   (could not read any window titles; working in the app in front)')
                return
            front = self.windows.titles(self.target_pid)[:1] if self.target_pid else []
            self._refusal = (f'I cannot find a window titled "{title}"'
                             + (f'; the one in front is "{front[0]}"' if front else ""))
            return
        pid, hit = next((m for m in matches if m[0] == self.target_pid), matches[0])
        front_pid = self._frontmost()[1]
        self.target_pid = pid
        if front_pid != pid or self.windows.titles(pid)[:1] != [hit]:
            self.target_title = hit
            if self.background_only:  # it works in that window where it is, through the background lane
                self.log(f'   (Background mode: not bringing "{hit}" forward)')
                return
            if self.foreground is not None:
                self.foreground.before_foreground("raise", "window")
            self.windows.raise_window(pid, title)

    # ------------------------------------------------------------------ setup before a routine

    def protect_user_pages(self) -> None:
        """A task is setting itself up: remember the target app's windows as they are now (the user's own pages), so
        nothing it does lands on them (_guard)."""
        titles = set(self.windows.titles(self.target_pid)) if self.windows is not None and self.target_pid else set()
        self._user_pages = (self.target_pid, titles) if self.target_pid is not None else None

    def _user_page_in_front(self, pid: int | None = None) -> bool:
        """The target app's front window is still one of the user's own pages (as it was when the setup began)."""
        if self._user_pages is None or self.windows is None:
            return False
        own_pid, titles = self._user_pages
        pid = self.target_pid if pid is None else pid
        return pid == own_pid and bool(titles) and self.windows.titles(pid)[:1] in [[t] for t in titles]

    def after_setup(self) -> None:
        """The setup was confirmed: work where it left the screen. The app is the one its last open_app / open_url
        moved to (else the same one), the window that app's front window now (the new tab or window); say so."""
        self._announce_target()

    def _guard(self, action: Action, target: Element | None, obs: Observation) -> str:
        """Why an action must not run, or "": while a task that had to set itself up is under way, nothing goes to the
        user's own page in a browser. With that page in front only a new tab or window may be opened (open_url,
        open_app, cmd+t / cmd+n, the browser's own buttons); typing (the address bar too), clicks, scrolls and keys
        on it are refused. Switching to one of the user's other tabs is refused throughout."""
        if self._user_pages is None or self.skills.task is None or obs.page is None or obs.pid != self._user_pages[0]:
            return ""
        content = obs.content if obs.content is not None else len(obs.elements)
        index = next((i for i, e in enumerate(obs.elements) if target is not None and e.id == target.id), None)
        chrome = target if index is not None and index >= content else None  # the browser's own UI, not the page
        why = ""
        if chrome is not None and chrome.role in TAB_ROLES and action.kind in POINTER_KINDS:
            why = "that is one of your own tabs; work in the new tab"
        elif self._user_page_in_front(obs.pid):
            opens = action.kind in ("open_url", "open_app", "wait") or (
                action.kind == "key" and (action.keys or "").replace(" ", "").lower() in NEW_TAB_KEYS)
            browser_button = (chrome is not None and action.kind in POINTER_KINDS
                              and chrome.role not in TEXT_INPUT_ROLES)
            if not (opens or browser_button):
                bar = " (its address bar)" if chrome is not None and chrome.role in TEXT_INPUT_ROLES else ""
                # the instruction first: the brain's history shows only the start of a long line
                why = (f'open a new tab first (key "cmd+t", or open_url): that is the user\'s own page{bar}, '
                       f'"{_short_text(self.windows.titles(obs.pid)[0], 50)}"')
        if why:
            self.log(f"🛡  not done: {why}")
            self.record_event({"event": "refused", "action": action.describe(), "why": why})
        return why

    def _announce_target(self) -> None:
        """Say which app and window the task works in: the log, the status, the run log and the score."""
        name = ""
        if self.windows is not None:
            name = next((n for n, p in self.windows.running() if p == self.target_pid), "")
            titles = self.windows.titles(self.target_pid) if self.target_pid else []
            self.target_title = titles[0] if titles else ""
        name = name or self._frontmost()[0]
        where = f"{name}: {self.target_title}" if self.target_title else name
        self.log(f"🎯 working in {where}")
        self._status("watching", f"working in {where}")
        self.record_event({"event": "target", "app": name, "title": self.target_title, "pid": self.target_pid})
        self.skills.set_target(where, name)

    # ------------------------------------------------------------------ surviving hours

    def _failure(self, what: str, e: Exception) -> None:
        """A model call, a capture or a read failed. A failure that looks passing (no connection, a server that went
        away or is loading) is retried with backoff (1, 2, 4 s), after waiting for a local model server to come
        back; past settings.failure_retries a long task pauses with a plain message (resume carries on) and any
        other task ends as before."""
        self._fail_streak += 1
        self.detail(f"⚠️  {what} failed ({self._fail_streak}× in a row): {e}")
        if not self.task_active:
            self.log(f"❌ {what} failed: {plain(str(e), 160)}")
            return
        ongoing = self.skills.task.ongoing if self.skills.task is not None else None
        passing = bool(PASSING_FAILURE.search(str(e)))
        if (passing or ongoing is not None) and self._fail_streak <= self.s.failure_retries:
            if not (passing and self._wait_for_model_server()):
                self._sleep_unless_stopped(min(2.0 ** (self._fail_streak - 1), 8.0))
            self._want_full = self.task_active and not self.control.killed.is_set()
            return
        if ongoing is not None:
            said = (f"{what[:1].upper() + what[1:]} keeps failing ({plain(str(e), 120)}). Paused: press Resume, or "
                    "say resume, to carry on.")
            self.log(f"⏸  {said}")
            self._status("paused", f"{what} keeps failing")
            self.record_event({"event": "paused", "why": "failure", "what": what, "error": str(e)[:300]})
            self.control.paused.set()
            self._paused_announced = True
            self._pause_began("failure")
            self.save_shot("failure")
            ongoing.save(force=True)
            return
        self.log(f"❌ brain error: {e}" if what == "the model" else f"❌ {what} failed: {e}")
        self._status("error", str(e))
        self.task_active = False
        self.skills.finish(False, f"brain error: {e}")
        if self.keep_awake is not None:
            self.keep_awake.release()

    def _sleep_unless_stopped(self, seconds: float) -> None:
        deadline = self.clock() + seconds
        while self.clock() < deadline and not self.control.killed.is_set() and not self.cancel.is_set():
            self.sleep(min(0.2, max(deadline - self.clock(), 0.001)))

    def _wait_for_model_server(self) -> bool:
        """The local model server stopped answering (restarted, or still loading the model): wait until it answers
        again, up to settings.model_wait_seconds. True if it came back (False: not a local server, or it did not)."""
        profile = getattr(self.brain, "profile", None)
        base = getattr(profile, "base_url", "") or ""
        if getattr(profile, "provider", "") != "ollama" or not any(h in base for h in ("localhost", "127.0.0.1")):
            return False
        self.log(f"⏳ The local model server is not answering; waiting for it (up to {self.s.model_wait_seconds:.0f} s)")
        self._status("paused", "waiting for the local model server")
        deadline = self.clock() + self.s.model_wait_seconds
        while self.clock() < deadline and not self.control.killed.is_set():
            if self.model_server_up(base):
                self.log("▶️  The local model server answers again; carrying on")
                self.record_event({"event": "model_server", "back": True})
                return True
            self._sleep_unless_stopped(2.0)
        self.record_event({"event": "model_server", "back": False})
        return False

    def model_server_up(self, base: str) -> bool:
        """Ollama answers /api/version (a seam for tests)."""
        try:
            from wingman import net

            return net.get(base.rstrip("/") + "/api/version", timeout=2.0).status_code == 200
        except Exception:  # noqa: BLE001
            return False

    def _pause_began(self, why: str = "you") -> None:
        self._paused_at, self._pause_why = self.clock(), why
        ongoing = self.skills.task.ongoing if self.skills.task is not None else None
        if ongoing is not None:
            ongoing.paused()

    def _took_over_note(self) -> str:
        """" (you took over for 40 s)": how long the pause lasted, told to the brain and kept for the checkpoint."""
        if self._paused_at is None:
            return ""
        secs, self._paused_at = self.clock() - self._paused_at, None
        if secs < 1:
            return ""
        if getattr(self, "_pause_why", "you") != "you":
            return f" (after a pause of {secs:.0f} s)"
        note = f"you took over for {secs:.0f} s"
        self.recent.append(f"(the user took over for {secs:.0f} s; the screen may have changed: look before acting)")
        self.record_event({"event": "took_over", "seconds": round(secs, 1)})
        ongoing = self.skills.task.ongoing if self.skills.task is not None else None
        if ongoing is not None:
            ongoing.took_over += secs
        return f" ({note})"

    def _is_ongoing(self) -> bool:
        task = self.skills.task
        return task is not None and task.ongoing is not None

    def _no_finish(self) -> bool:
        """This task has no finish (live/ongoing.py): a "complete" or "done" is not the end, and the brain hears so."""
        task = self.skills.task
        if task is None or task.ongoing is None:
            return False
        note = "(this task has no finish: it goes on until the user stops it; keep going and get better at it)"
        if not self.recent or self.recent[-1] != note:
            self.recent.append(note)
        return True

    def resume_saved(self, state: dict) -> None:
        """Carry on with a long task saved before a crash or a restart (<home>/ongoing.json)."""
        goal = str(state.get("goal") or "")
        self._resume_saved = state
        self.log(f"▶️  resuming the long task: {goal}")
        self.typed.append(goal)
        self._new_instruction(goal)
        self._instant_text = None
        task = self.skills._task()
        task.triaged, task.triage_by = True, "resume"
        task.kinds[task.goal] = "steps"
        self.skills.start_ongoing(float(state.get("minutes") or 0.0), saved=state)
        app = state.get("app") or ""
        if app and self.windows is not None:
            pid = next((p for n, p in self.windows.running() if n == app), None)
            if pid is not None and pid != self.target_pid:
                self.target_pid = pid
                self._announce_target()
        self._resume_saved = None

    def compact_history(self, summary: str, keep: int) -> None:
        """The task's step history down to a summary line and its last `keep` lines (a long task's checkpoint), so
        the prompt and the session's memory do not grow with the length of the session."""
        task = self.skills.task
        start = task.recent_start if task is not None else 0
        body = self.recent[start:]
        if len(body) <= keep + 1:
            return
        removed = len(body) - keep - 1
        self.recent = self.recent[:start] + [summary] + body[-keep:]
        self._guard_from = max(start, self._guard_from - removed)
        if task is not None and task.setup_end > start:
            task.setup_end = max(start, task.setup_end - removed)

    def _bound_memory(self) -> None:
        """Caps on what the session keeps between passes: the action history, the requests, the futile-action and
        dead-scroll records."""
        if len(self.recent) > RECENT_CAP:
            drop = len(self.recent) - RECENT_KEEP
            self.recent = self.recent[drop:]
            self._guard_from = max(0, self._guard_from - drop)
            task = self.skills.task
            if task is not None:
                task.recent_start = max(0, task.recent_start - drop)
                task.setup_end = max(0, task.setup_end - drop)
        del self.requests[:-REQUESTS_CAP]
        if len(self._futile) > 200:
            self._futile = {}
        if len(self._dead_scrolls) > 100:
            self._dead_scrolls = set()

    def rotate_logs(self, segment: int) -> None:
        """A long task's run.jsonl and agent.log start afresh at each checkpoint; the first segment (the task's
        start) and the newest settings.keep_segments are kept."""
        if self.run_dir is None or self.pinned_log:
            return
        for name, stem, ext in (("run.jsonl", "run", ".jsonl"), ("agent.log", "agent", ".log")):
            cur = self.run_dir / name
            try:
                if cur.exists() and cur.stat().st_size > 0:
                    cur.rename(self.run_dir / f"{stem}.{segment:03d}{ext}")
                old = sorted(self.run_dir.glob(f"{stem}.[0-9][0-9][0-9]{ext}"))
                for path in old[1:max(1, len(old) - self.s.keep_segments)]:  # the first stays, and the newest
                    path.unlink()
            except OSError as e:
                self.detail(f"(could not rotate {name}: {e})")

    def save_shot(self, kind: str) -> None:
        """A screenshot of the window for a checkpoint or a failure, in the run folder (the newest keep_shots)."""
        if self.run_dir is None or self.target_pid is None or self.pinned_log:
            return
        try:
            shot = self._grab_window(self.target_pid)
            if shot is None:
                return
            folder = self.run_dir / "shots"
            folder.mkdir(exist_ok=True)
            img = resize_to_width(shot[0], 1024).convert("RGB")
            img.save(folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{kind}.jpg", quality=70)
            for old in sorted(folder.glob("*.jpg"))[:-max(self.s.keep_shots, 1)]:
                old.unlink()
        except Exception as e:  # noqa: BLE001 - a screenshot is best-effort
            self.detail(f"(no {kind} screenshot: {e})")

    # seams for tests
    def _frontmost(self) -> tuple[str, int | None]:
        from wingman.perception import frontmost_app

        return frontmost_app()

    def _pid_for_app(self, name: str) -> int | None:
        from wingman.perception import pid_for_app

        return pid_for_app(name)

    def _pid_for_url(self, url: str) -> int | None:
        """The running app that opens `url` (Background mode opens it behind, so it is not the app in front)."""
        from wingman.perception import pid_for_url

        return pid_for_url(url)

    def _grab_window(self, pid: int):
        from wingman.live.screen_stream import grab_app_window

        return grab_app_window(pid)

    def _audio_for_pass(self, early: bool) -> np.ndarray | None:
        if not self.brain.hears_audio:
            return None
        if early:
            return self.partial_audio
        if not self.pending_audio:
            return None
        audio = np.concatenate(self.pending_audio)
        return audio[-int(MAX_PENDING_AUDIO_S * 16000):]

    def _consume_inputs(self, early: bool, heard: bool) -> None:
        if early:
            return
        if self.typed:
            self.requests.extend(self.typed)
            self.typed = []
        if heard:
            self.pending_audio = []  # the brain wrote down what it heard; later passes use the text
        # Without a "heard" line the audio stays pending and is sent again, so the request is never lost.

    def _interrupted(self) -> bool:
        return self.cancel.is_set() or self.control.killed.is_set() or self.control.paused.is_set()

    def _status(self, state: str, detail: str) -> None:
        self.doing = f"{state}: {detail}" if detail else state
        try:
            self.on_status(state, detail)
        except Exception:  # noqa: BLE001 - a UI hiccup must not stop the agent
            pass

    def _end_task(self, message: str, speak: bool = True) -> None:
        if self.task_active or message.startswith("stopped"):
            head = next((m for m in ("✅ ", "🛑 ", "💬 ", "🧪 ") if message.startswith(m)), "")
            shown = head + plain(message[len(head):], 200)
            self.log(shown)  # plain words; the whole message (the checker's evidence) is in agent.log and run.jsonl
            if shown != message:
                self.detail(message)
            if speak and self.task_active and message.startswith("✅"):
                self.say(message.removeprefix("✅").strip())  # "done", in one line (a no-op unless speech is on)
            self._status("done" if message.startswith("✅") else "stopped", message.lstrip("✅🛑 "))
        if self.task_active or message.startswith("stopped"):
            self.record_event({"event": "task_end", "success": message.startswith("✅"), "message": message})
        self.task_active = False
        self._want_full = self._want_early = False
        self._user_pages = None
        self.plan = ""
        self.pending_audio, self.partial_audio, self.typed = [], None, []
        self.runner.release_keys()
        self.skills.finish(message.startswith("✅"), message)
        if self.keep_awake is not None:
            self.keep_awake.release()
        self._paused_at = None
        if self.run_dir is not None and not self.pinned_log:
            write_attempts(self.run_dir)

    def _interrupt_reason(self) -> str:
        if self.control.killed.is_set():
            return "Esc Esc"
        if self.control.paused.is_set():
            return "you clicked or typed (taking over)"
        return "you started speaking"

    def _what_it_sees(self, obs: Observation) -> str:
        """For a question it could not answer by reading: what the page is, in its own words (in a browser, the
        page's texts, not its toolbar's "Back"; "Forward")."""
        shown = obs.elements if obs.page is None else obs.elements[:obs.content] if obs.page and obs.content else []
        texts = [" ".join(t.split())[:60] for e in shown for t in (e.label, e.value) if t and t.strip()][:4]
        where = f' "{self.target_title}"' if self.target_title else ""
        shows = "; ".join(f'"{t}"' for t in texts) or "nothing readable"
        return (f"I could not find that by reading this page{where} and would have to keep using your cursor; "
                f"it shows: {shows}")

    def _find_on_page(self, text: str) -> str:
        """Every element on the page whose text contains `text`, from one read of the whole page (not the lines the
        element list shows), with the texts just before and after (a label and its value are often neighbours)."""
        read_all = getattr(self.observer, "read_all", None)
        obs = read_all(self.target_pid) if read_all is not None else self.observer.observe(vision=False,
                                                                                            pid=self.target_pid)
        els, want = obs.elements, text.lower()
        hits = [i for i, e in enumerate(els) if want in e.label.lower() or want in e.value.lower()]
        if not hits:
            return (f'FOUND ON THE PAGE for "{text}": nothing on the page contains it: if the page is not about '
                    "this, say so")

        def shown(e: Element, n: int) -> str:
            return _short_text(" ".join(t for t in (e.label, e.value) if t), n)

        lines = []
        for i in hits[:FIND_LIMIT]:
            line = f'- {els[i].role.removeprefix("AX")} "{shown(els[i], 100)}"'
            if i > 0 and shown(els[i - 1], 60):
                line += f' | before: "{shown(els[i - 1], 60)}"'
            if i + 1 < len(els) and shown(els[i + 1], 60):
                line += f' | after: "{shown(els[i + 1], 60)}"'
            lines.append(line)
        more = f" ({FIND_LIMIT} of {len(hits)} shown)" if len(hits) > FIND_LIMIT else ""
        return f'FOUND ON THE PAGE for "{text}"{more}:\n' + "\n".join(lines)

    def _after_reply(self, obs: Observation, check, acted: bool) -> None:
        """A reply with a plan and no action makes the next prompt say so (at temperature 0 the same prompt gets
        the same reply), naming the element when the plan names exactly one on screen."""
        usage = getattr(getattr(self.brain, "client", None), "last_usage", None)
        self._cut = getattr(usage, "finish", None) == "length"
        if acted or check is None or check.complete:
            self.nudge = ""
            return
        plan = check.next or check.text
        self.nudge = ("YOUR LAST REPLY HAD NO ACTION LINE. Write the action for your plan now (your plan: "
                      f'{_short_text(plan)}), or {{"action": "say", ...}} if you cannot.')
        target = _plan_element(obs, plan)
        if target is not None:
            self.nudge += (f' The element for it is [{target.id}] {target.role.removeprefix("AX")} '
                           f'"{(_texts_of(target) or [""])[0][:40]}".')

    def _stream(self, system: str, ctx, image, audio):
        """The brain's reply. The stable part of the prompt goes separately when the brain takes it, so it is read
        once and later passes resume from it (qwen4: first text 5.3 s -> 2.1 s, measured); else all as one text.
        After a reply with no action line the retry is sampled warmer (the reactive profile does not think, so
        retry_temperature is safe), and after a reply cut off at the output cap it gets twice the room: per call,
        for a brain that takes temperature / max_tokens."""
        kwargs = {}
        params = _params(self.brain.stream)
        if self.nudge and "temperature" in params and not self.brain.profile.think:
            kwargs["temperature"] = self.s.retry_temperature
        if self._cut and "max_tokens" in params:
            kwargs["max_tokens"] = max(self.brain.profile.max_tokens, 1) * 2
        stable = ctx.stable_text()
        if stable and _takes_stable(self.brain.stream):
            return self.brain.stream(system, ctx.volatile_text(), image, audio, self.cancel, stable=stable, **kwargs)
        return self.brain.stream(system, ctx.render(), image, audio, self.cancel, **kwargs)

    def _record(self, early, started, first_line_at, executed, heard, done, raw, prompt=None, tokens=None,
                stable_changed=None) -> None:
        """The pass's record, kept until the pass is over (_write_timing adds its timing and writes it)."""
        if self.run_log:
            usage = getattr(getattr(self.brain, "client", None), "last_usage", None)
            self._pass_record = {"event": "pass", "early": early, "total_s": round(self.clock() - started, 3),
                                 "first_line_s": None if first_line_at is None else round(first_line_at, 3),
                                 "executed": executed, "heard": heard, "done": done, "raw": raw, "prompt": prompt,
                                 "tokens_est": tokens, "input_tokens": getattr(usage, "input_tokens", None),
                                 "output_tokens": getattr(usage, "output_tokens", None),
                                 "finish": getattr(usage, "finish", None), "nudged": bool(self.nudge),
                                 "stable_changed": stable_changed}


def _params(fn) -> set[str]:
    try:
        return set(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        return set()


def _takes_stable(stream) -> bool:
    try:
        params = inspect.signature(stream).parameters
    except (TypeError, ValueError):
        return False
    return "stable" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def _done(said: str) -> str:
    """'Clicking “Go”' -> 'clicked “Go”': what an instant action did, as its result."""
    done = past(said)
    return done[:1].lower() + done[1:] if done != said else said


def friendly(action: Action, obs: Observation) -> str:
    """'click element [17]' -> 'Clicking “New Note”', for the panel's status line and captions."""
    el = obs.element(action.element) if action.element is not None else None
    if el is not None and (el.label or el.value):
        target = f"“{(el.label or el.value)[:40]}”"
    elif el is not None:
        target = f"the empty {el.role.removeprefix('AX').lower()} at {_where(el, obs)}"
    else:
        target = f"at {action.x:.0f}, {action.y:.0f}" if action.x is not None else ""
    k = action.kind
    if k in ("click", "double_click", "right_click"):
        verb = {"click": "Clicking", "double_click": "Double-clicking", "right_click": "Right-clicking"}[k]
        return f"{verb} {target}".strip()
    if k == "type":
        text = action.text or ""
        return f"Typing “{text[:40]}{'…' if len(text) > 40 else ''}”"
    if k == "key":
        return f"Holding {action.keys} for {action.seconds:g} s" if action.seconds else f"Pressing {action.keys}"
    if k == "scroll":
        return "Scrolling " + ("down" if (action.dy or 0) < 0 else "up")
    if k == "open_app":
        return f"Opening {action.app}"
    if k == "open_url":
        return f"Opening {action.url}"
    if k == "wait":
        return f"Waiting {action.seconds or 1:g} s"
    return action.describe()


NO_CHANGE = " (but NOTHING changed"
# A reply carries several actions while the screen they were planned on still holds: before each further action
# the app is read again (the cheap Accessibility read) and the reply stops when the last action changed the element
# it acted on (a square became "X"), when this action's target is gone or has moved, or when something dialog-like
# appeared. A dialog brings a title, a message and a button or two; a key press or a typed field adds none, so more
# than DIALOG_NEW_ELEMENTS elements appearing or going counts as a new screen.
DIALOG_ROLES = {"AXSheet", "AXDialog", "AXSystemDialog", "AXPopover"}
DIALOG_NEW_ELEMENTS = 3
STAYS_PUT = 4.0  # points: a target found again farther than this from where it was has moved
INPUT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXPopUpButton", "AXCheckBox",
               "AXRadioButton", "AXSlider"}
IDEMPOTENT_KINDS = {"type", "select"}  # doing these twice with the same text changes nothing: a repeat is dropped
FRESH_READ_S = 0.5  # a read this recent is still the screen (the instant check's read, reused by the first pass)
SAME_ACTIONS = 2  # the same action on the same target, changing nothing this many times in a row: the next is refused


def _action_key(item: Action, target: Element | None) -> tuple:
    """What makes two actions "the same": the kind, the target (its role, text and rough place, so a renumbered
    element is still the same one), and what was typed, pressed, scrolled or opened."""
    if target is not None:
        cx, cy = target.center
        where = (target.role, _shows(target), round(cx / (2 * STAYS_PUT)), round(cy / (2 * STAYS_PUT)))
    else:
        where = (item.element, item.x, item.y)
    return item.kind, where, item.text, item.keys, item.dy, item.app, item.url


def _texts_of(el: Element) -> list[str]:
    """The texts that name an element: an input's label (its caption; its value is what is in it), else its label
    or value."""
    texts = [el.label] if el.role in INPUT_ROLES else [el.label, el.value]
    return [" ".join(t.split()) for t in texts if t and t.strip()]


def _shows_text(el: Element, label: str) -> bool:
    want = " ".join(label.split()).lower()
    return any(t.lower() == want for t in _texts_of(el))


# What each kind of action can act on: a label resolves to those first, so a form's caption and its field, which
# share a text, resolve to the field without asking for a number.
ACTS_ON = {"type": TEXT_INPUT_ROLES, "select": CHOICE_ROLES | {"AXComboBox", "AXList", "AXMenuButton"},
           "adjust": {"AXSlider", "AXIncrementor"}}


def _matching(obs: Observation, label: str) -> list[Element]:
    """The elements whose text matches a label: exact first, then any case, then a text that starts with it."""
    want = " ".join(label.split())
    named = [(e, _texts_of(e)) for e in obs.elements]
    for match in (lambda t: t == want, lambda t: t.lower() == want.lower(),
                  lambda t: t.lower().startswith(want.lower())):
        hits = [e for e, texts in named if any(match(t) for t in texts)]
        if hits:
            return hits
    return []


def _captioned(obs: Observation, caption: Element, roles: set) -> Element | None:
    """The control a caption names when the control has no label of its own: on the same row to its right, or
    directly below it, nearest first."""
    cx, cy = caption.center
    best, best_d = None, None
    for e in obs.elements:
        if e.role not in roles or e.label.strip():
            continue
        ex, ey = e.center
        same_row = abs(ey - cy) <= max(caption.h, e.h) / 2 and e.x >= caption.x
        below = 0 <= e.y - (caption.y + caption.h) <= 60 and e.x < caption.x + caption.w and caption.x < e.x + e.w
        if same_row or below:
            d = (ex - cx) ** 2 + (ey - cy) ** 2
            if best_d is None or d < best_d:
                best, best_d = e, d
    return best


def _labelled(obs: Observation, label: str, kind: str = "click") -> list[Element]:
    """The elements a label names for this kind of action: those it can act on (fields for type, pop-ups for
    select, pressable elements for a click) before anything else; through a caption to an unlabelled control."""
    hits = _matching(obs, label)
    roles = ACTS_ON.get(kind)
    if roles is None:  # click and its kin: pressable before static text
        pressable = [e for e in hits if e.interactive]
        return pressable or hits
    fitting = [e for e in hits if e.role in roles]
    if fitting:
        return fitting
    through = [c for c in (_captioned(obs, h, roles) for h in hits) if c is not None]
    return list({c.id: c for c in through}.values()) or hits


def _by_label(item: Action, obs: Observation) -> tuple[str, str]:
    """Point at a target by its text ("label"), the number only where text cannot do it: small models confuse
    neighbouring numbers. Returns (a note for WHAT YOU DID when the number was overruled, why it was not done);
    the action's element is set to the element the label names."""
    if not item.label or item.kind not in POINTER_KINDS | {"type", "select", "adjust"}:
        return "", ""
    named = obs.element(item.element) if item.element is not None else None
    hits = _labelled(obs, item.label, item.kind)
    if named is not None and any(e.id == named.id for e in hits):
        return "", ""  # the number agrees with the label, or picks one of several that show it
    was = f'element {item.element} is "{(_texts_of(named) or [""])[0][:40]}"' if named is not None else ""
    if len(hits) == 1:
        number, item.element = item.element, hits[0].id
        return (f" (you wrote element {number}, which is \"{(_texts_of(named) or [''])[0][:40]}\")"
                if named is not None else ""), ""
    if not hits:
        return "", f'{was}, not "{item.label}"' if was else f'no element shows "{item.label}"'
    ids = ", ".join(f"[{e.id}]" for e in hits[:6])
    many = f'{len(hits)} elements show "{item.label}" ({ids}): add "element"'
    return "", f'{was}, not "{item.label}"; {many}' if was else many


# The narrow safety net for a bare number (no label): the reply's own plan names its next target ("Click 4, then
# Equals") and the number points at another element. Only a single short token (digits or one word) after
# click / press / tap / choose, only when exactly one element shows it, only for the reply's first action.
PLAN_TARGET = re.compile(r"\b(?:click|press|tap|choose)\s+(?:on\s+)?(?:the\s+)?[\"'“‘]?([A-Za-z0-9]+)[\"'”’]?"
                         r"(?=[\s,.;:!]|$)", re.IGNORECASE)


TAB_ROLES = {"AXRadioButton", "AXTab", "AXTabButton"}  # a browser's tabs (outside the page)
NEW_TAB_KEYS = {"cmd+t", "cmd+n"}
SCROLL_INSTEAD = 'use find, or page down with the key "pagedown"'
QUESTION_FOREGROUND = 2  # actions with your cursor or keyboard after which a question stops and says what it sees
FIND_LIMIT = 12  # matches a find shows
ANSWER_READ_TEXT = 300  # static-text lines read for a question (the prompt shows answer_max_text of them)


def _scroll_key(item: Action) -> tuple:
    return item.element, item.dy, item.x, item.y


TITLED = re.compile(r"(?:window|page|tab)\s+(?:titled|called|named)\s+[\"“']([^\"”']+)[\"”']"
                    r"|[\"“]([^\"”]+)[\"”]\s+(?:window|page|tab)\b", re.IGNORECASE)
APP_ALIASES = {"chrome": "Google Chrome"}


def _quoted_title(request: str) -> str:
    """The window or page title a request quotes ("the Chrome window titled \"Wingman bench: Catch\""), or ""."""
    m = TITLED.search(request)
    return (m.group(1) or m.group(2)).strip() if m else ""


def _named_app(request: str, names: list[str]) -> str:
    """The running app a request names ("In Calculator, ...", "the Chrome window"), longest name first, or ""."""
    for name in sorted(set(names), key=len, reverse=True):
        if name and re.search(rf"\b{re.escape(name)}\b", request, re.IGNORECASE):
            return name
    for alias, name in APP_ALIASES.items():
        if name in names and re.search(rf"\b{alias}\b", request, re.IGNORECASE):
            return name
    return ""


def _plan_element(obs: Observation, plan: str) -> Element | None:
    """The one element on screen that a plan's "click X" names, or None."""
    m = PLAN_TARGET.search(plan or "")
    if m is None:
        return None
    showing = [e for e in obs.elements if _shows_text(e, m.group(1))]
    return showing[0] if len(showing) == 1 else None


def _short_text(text: str, n: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _plan_conflict(item: Action, obs: Observation, plan: str) -> str:
    """Why a bare element number contradicts the plan the same reply just wrote, or ""."""
    if item.label or item.element is None or item.kind not in POINTER_KINDS or not plan:
        return ""
    m = PLAN_TARGET.search(plan)
    named = obs.element(item.element)
    if m is None or named is None:
        return ""
    token = m.group(1)
    showing = [e for e in obs.elements if _shows_text(e, token)]
    if len(showing) != 1 or showing[0].id == named.id or _shows_text(named, token):
        return ""
    return (f'you wrote element {item.element}, which is "{(_texts_of(named) or [""])[0][:40]}", but your plan says '
            f"{token}: give the label")


def _state(obs: Observation) -> tuple:
    return tuple((e.role, e.label, e.value) for e in obs.elements)


def _shows(el: Element) -> str:
    """What identifies an element by its text: its label, or its value where the value is not something the user
    sets (an input's value changes when it is typed into, a square's when it is played)."""
    return el.label or ("" if el.role in INPUT_ROLES else el.value)


def _found(view: Observation, el: Element) -> Element | None:
    """`el` (from the planning read) on a newer read: same role and text, at the same place. Twins without text
    (empty squares) shift order as they fill in, so place decides, not order or id."""
    cx, cy = el.center
    twins = [e for e in view.elements if e.role == el.role and _shows(e) == _shows(el)]
    near = min(twins, key=lambda e: (e.center[0] - cx) ** 2 + (e.center[1] - cy) ** 2, default=None)
    if near is None or abs(near.center[0] - cx) > STAYS_PUT or abs(near.center[1] - cy) > STAYS_PUT:
        return None
    return near


def _batch_broken(item: Action, planned: Observation, view: Observation, last_target: Element | None
                  ) -> tuple[str, Observation]:
    """Why the next action of a reply must wait for a fresh look ("" if it can go ahead), and the read it was
    judged on."""
    appeared = {e.role for e in view.elements} - {e.role for e in planned.elements}
    if appeared & DIALOG_ROLES or abs(len(view.elements) - len(planned.elements)) > DIALOG_NEW_ELEMENTS:
        return "something new appeared on screen", view
    if last_target is not None and _found(view, last_target) is None:
        return "the last action changed what it acted on", view
    if item.element is not None:
        target = planned.element(item.element)  # None: never on screen, which the runner reports as not done
        if target is not None and _found(view, target) is None:
            return f"[{item.element}] is no longer where it was", view
    return "", view


def _poor(obs: Observation, min_elements: int) -> bool:
    """(Almost) nothing readable inside the window or page: a canvas, a game."""
    content = obs.content if obs.content is not None else \
        sum(1 for e in obs.elements if e.role not in ("AXMenuBarItem", "AXMenuItem"))
    return content < min_elements


def _jpeg(image, quality: int = 80) -> bytes:
    import io

    buf = io.BytesIO()
    image.convert("RGB").save(buf, "JPEG", quality=quality)
    return buf.getvalue()


RETHINK = object()  # pending work after a pass: ask the deliberate model for advice
REJECTED = object()  # pending work after a pass: the brain's "done" was not confirmed


def _going_in_circles(recent: list[str], n: int = 3, futile: int = 4, lenient: bool = False) -> bool:
    """The same action n times in a row, or `futile` actions in a row (before this one) that changed nothing.
    lenient (a long task, or a screen with no readable elements: a game): the same action n times counts only if
    nothing changed after at least one of them, since pressing the same key that moves a character, or the same
    attack, each time with a visible effect is play, not a circle."""
    plain = [r.split(NO_CHANGE)[0] for r in recent]
    if (len(plain) >= n and len(set(plain[-n:])) == 1
            and (not lenient or any(NO_CHANGE in r for r in recent[-n:-1]))):
        return True
    return len(recent) > futile and all(NO_CHANGE in r for r in recent[-futile - 1:-1])


def _where(el, obs: Observation) -> str:
    if obs.geometry is None:
        return "its spot"
    x, y = obs.geometry.to_image(*el.center)
    return f"{x:.0f},{y:.0f}"
