"""The engine: one loop that runs every task, whichever brain decides it.

    you (typed or said) ──► the engine: stop / pause / resume, "watch me", the instant table, a new task or a
                            correction ──► the target window (named in the request, else the app you were in)
    one loop per task:  observation ──► Brain ──► events ──► ActionRunner (every guard) ──► the next observation
      - the text brain (text_brain.py): a look of the app (its elements as text, a screenshot when that is not
        enough) after the last reply has settled; each action of its reply runs while it streams the next
      - a Reactive model (fast, reactive.py): frames of the working window (frames.py), what changed in them, a
        word per frame, on worker threads

The engine owns what is the same for both: the loop; stop, pause, take-over and resume; the target window (set when
a task starts, re-established after a take-over or resume, and never another window acted on); what you type or say
and where it goes; the instant-request table (instant.py); acting through the ActionRunner and recording it; the
check that a look that needed an action got one; the end of a task and what it says. The Planner side (today the
ladder, routines and skills of skill_driver.py) is called where it decides: before a look, after a reply, on a claim
of "done". Everything it does is published as typed events (events.py, docs/events.md) for the renderers.
"""

from __future__ import annotations

import contextlib
import functools
import os
import queue
import contextvars
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from wingman.actions import Action
from wingman.config import Settings
from wingman.control import Control
from wingman.live import engine_parts, instant
from wingman.live import events as ev
from wingman.live.brains import Brain, BrainEvent, Frame, Observation, RequestBrain  # noqa: F401 - the interface
from wingman.live.demonstration import Demonstration
from wingman.live.engine_frames import FramesLoop
from wingman.live.engine_inputs import Inputs
from wingman.live.engine_looks import LooksLoop
from wingman.live.engine_parts import (ERRORS_STOP, TRACE_KEEP, _Elements, _focused_frame,  # noqa: F401
                                       _focused_title, _going_in_circles, _TaskState)
from wingman.live.engine_task import TaskSession
from wingman.live.place import PlaceParts
from wingman.live.frames import FrameDiff, Shot, WindowFrames, pad, view_of  # noqa: F401 - re-exported
from wingman.live.keepawake import KeepAwake
from wingman.live.screen_stream import ScreenStream
from wingman.perception import Observation as Read
from wingman.live.skill_driver import SkillDriver
from wingman.live import spend as ledgers
from wingman.live.spend import CapReached, Spend  # noqa: F401 - Spend re-exported
from wingman.live.supervise import Supervisor
from wingman.live.text_brain import TextBrain
from wingman.live.working_window import PinnedObserver, WorkingWindow, WorkingWindowParts
from wingman.runner import ActionRunner
from wingman.world import Halt


SAID_FRESH_S = 60.0  # a cap's line said this recently is not said again when the task pauses on it


@dataclass
class Knobs:
    """A Reactive model's settings (config.Settings reactive_*)."""

    fps: float = 20.0
    max_hz: float = 8.0
    overlap: int = 1
    gating: bool = False
    results: int = 0
    key: str = "space"
    max_actions: int = 0
    real_cursor: bool = False
    max_age: float = 0.3      # s: the floor of a reply's age limit in a timed phase (see Engine.max_age)
    check_s: float = 5.0      # s: how often the Planner's progress check runs between frames (supervise.py)
    idle_s: float = 10.0      # s: no action, or actions with no change on screen, this long: the Planner looks
    tries: int = 3            # Planner looks in a row with no progress before the task ends "I'm stuck"

    @classmethod
    def of(cls, s) -> "Knobs":
        return cls(s.reactive_fps, s.reactive_max_hz, s.reactive_overlap, s.reactive_gating,
                   s.reactive_results, s.reactive_key, s.reactive_max_actions, s.reactive_real_cursor,
                   max_age=s.reactive_max_age, check_s=s.reactive_check_seconds,
                   idle_s=s.reactive_idle_seconds)


_OVERRIDES: contextvars.ContextVar[dict] = contextvars.ContextVar("metered_roles", default={})


class Metered:
    """A role's model client whose every call is published as an events.Call (role, model, where it ran, how long,
    the reply and any thinking). Signatures are the client's own (functools.wraps), so callers that look at them
    (author.Interruptible) see the same parameters."""

    def __init__(self, inner, role: str, engine: "Engine", family: object | None = None):
        object.__setattr__(self, "inner", inner)
        object.__setattr__(self, "_role", role)
        object.__setattr__(self, "_engine", engine)
        # as_role's override is kept in the caller's context (_OVERRIDES), not on the object: a learner call made on
        # its own thread during a read-back keeps its own role, and a call author.Interruptible runs on a thread of
        # its own carries the caller's context. `family`: this client and the copies rewrapped() makes.
        object.__setattr__(self, "_family", family if family is not None else object())
        if hasattr(inner, "complete"):
            object.__setattr__(self, "complete", _like(inner.complete, self._complete))
        if hasattr(inner, "stream"):
            object.__setattr__(self, "stream", _like(inner.stream, self._stream))

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def rewrapped(self, inner) -> "Metered":
        """The same wrapper around another client (author.plain_text)."""
        return Metered(inner, self._role, self._engine, self._family)

    @contextlib.contextmanager
    def as_role(self, role: str):
        """Calls this client (or a copy of it) starts in this context inside the block are reported under `role`
        ("read-back" for a demonstration's wording)."""
        token = _OVERRIDES.set({**_OVERRIDES.get(), id(self._family): role})
        try:
            yield self
        finally:
            _OVERRIDES.reset(token)

    @property
    def role(self) -> str:
        return _OVERRIDES.get().get(id(self._family)) or self._role

    def __setattr__(self, name, value):
        setattr(self.inner, name, value)

    def _complete(self, *args, **kwargs):
        call = self._engine.call_started(self.role, getattr(self.inner, "profile", None))
        text, error = "", ""
        try:
            text = self.inner.complete(*args, **kwargs)
            return text
        except Exception as e:
            error = str(e)
            raise
        finally:
            self._engine.call_ended(call, text if isinstance(text, str) else "", _thinking(self.inner), error=error)

    def _stream(self, *args, **kwargs):
        call = self._engine.call_started(self.role, getattr(self.inner, "profile", None))
        got, error = [], ""
        try:
            for chunk in self.inner.stream(*args, **kwargs):
                got.append(chunk)
                yield chunk
        except Exception as e:
            error = str(e)
            raise
        finally:
            self._engine.call_ended(call, "".join(c for c in got if isinstance(c, str)), _thinking(self.inner),
                                    error=error)


def _like(original, impl):
    """`impl` with `original`'s name and signature (functools.wraps on a plain function: bound methods take none)."""
    @functools.wraps(original)
    def call(*args, **kwargs):
        return impl(*args, **kwargs)
    return call


def _thinking(client) -> str:
    from wingman.models import thinking_of

    try:
        return thinking_of(client)
    except Exception:  # noqa: BLE001
        return ""


def metered(client, role: str, engine: "Engine"):
    if client is None or isinstance(client, Metered):
        return client
    return Metered(client, role, engine)


@dataclass
class _Call:
    id: int
    role: str
    model: str
    cloud: bool
    started: float


class Engine(Inputs, FramesLoop, LooksLoop, TaskSession, WorkingWindowParts, PlaceParts):
    def __init__(self, settings: Settings, brain, screen: ScreenStream | None, observer, runner: ActionRunner,
                 control: Control, log: Callable[[str], None] = print, say: Callable[[str], None] | None = None,
                 run_log=None, clock: Callable[[], float] = time.monotonic,
                 on_status: Callable[[str, str], None] | None = None, ears=None, skills=None, memory=None,
                 deliberate=None, coder=None, foreground=None, uncover=None, pixels=None, triager=None,
                 verifier=None, coder_deep=None, windows=None,
                 on_event: Callable[[dict], None] | None = None, advisor=None, *, reactive=None, knobs=None,
                 read=None, frames_for=None, key_window=None, sink: ev.Sink | None = None, secure_input_pid=None,
                 window_frame=None, desktop=None):
        """brain: the text brain's model client (a brains.ClientBrain). reactive: a Reactive model (fast), used for
        every task when settings.brain is "fast". foreground / uncover: etiquette.ForegroundPolicy / UncoverPolicy
        (how it shares the cursor with you, and what it does about a covered Chrome window); pixels: a
        world.WindowPixelSource for skills that read pixels. on_event: every run-log record as it happens (the
        legacy timeline), plus a few for the panel only. sink: every typed event (events.py). read(pid): the
        window's elements for a Reactive model (default: the observer); frames_for(pid, title, fps): a started
        frame source; key_window(pid): the title of the app's focused window, where a posted key goes;
        window_frame(pid): that window's (x, y, w, h), to tell an untitled window the reader read from another;
        secure_input_pid(): the process holding secure keyboard input (default: the login session's). desktop: the
        app's windows by number (working_window.MacDesktop): with it each task pins its working window, and the
        observer and every capture of the target app are of that window; without it (tests with one fake window)
        the observer's own window and _grab_window are used as they are."""
        self.ears = ears  # speech-to-text (live/ears.py)
        # The app Wingman is working in. It keeps working there (reading it through Accessibility and capturing
        # its window) even if you switch to another app meanwhile.
        self.target_pid: int | None = None
        self.s = settings
        self._brain = brain
        self.screen = screen
        # The task's working window, pinned by number (working_window.py): reads and captures of the target app are
        # of that window, never whichever of its windows is focused
        self.working = WorkingWindow()
        self.desktop = desktop
        self._resolved_number: int | None = None  # the window _resolve_target chose, pinned when it is announced
        self._resolved_title: str | None = None
        self._pictures_said: dict = {}  # model -> why the last picture was withheld (said once)
        self._meant = None  # which window the task's request means (place.meant)
        self._front: tuple = (None, None)  # the app and window in front as he asked: what "this" points at
        self._window_asked = False  # it said it waits for a window: a resume now means the window in front
        self._read_reused = False  # the look's read was the instant table's (older than the look's print)
        self._before_open: dict | None = None  # the windows and tabs before an open_app / open_url (_retarget)
        self.observer = PinnedObserver(observer, self.working) if desktop is not None else observer
        self.runner = runner
        if runner.mode != "dry_run":  # cursor use, the same however the engine was started (panel, run, bench)
            runner.mode = "background" if settings.cursor == "never" else "drive"
        self.control = control
        self._out = log
        self.log = self._log
        self.say = say or (lambda text: None)
        self._run_log = run_log
        self.pinned_log = run_log is not None  # a run log given by the caller: no folder per task
        self.run_dir: Path | None = None  # this task's folder under <home>/runs (runs.py)
        self.writes_agent_log = True  # off once a renderer (log_text.LogFile) writes agent.log from the events
        self.clock = clock
        self.sleep: Callable[[float], None] = time.sleep  # skills wait with this (a seam for tests)
        self.on_status = on_status or (lambda state, detail: None)
        self.on_event = on_event or (lambda record: None)
        self.on_detail: Callable[[str], None] = lambda line: None  # detail lines as they are written (tests)
        self.events = ev.Stream(sink, write=self._write_event)  # the typed stream for renderers (docs/events.md)
        self._cloud_of: dict = {}  # where each model runs (leaves_mac), worked out again for every task

        self.inputs: queue.Queue = queue.Queue()  # what you typed or said, and the panel's buttons
        self.cancel = threading.Event()
        self.requests: list[str] = []
        self.recent: list[str] = []
        self.typed: list[str] = []
        self.task_active = False
        self.steps = 0
        self.stops = 0      # stops so far (stop button, Esc Esc, a timeout): a model call in flight ends on a change
        self.taken = 0      # instructions taken up so far: HeadlessAgent waits for its own to be counted
        self.doing = "idle"  # the latest status, for saying what a busy session is busy with
        self._want_full = False  # the text brain should be shown a look
        self._paused_announced = False
        self._task_actions = 0
        self._guard_from = 0  # the loop guard only looks at `recent` from here on (moved on after advice)
        self._empty_passes = 0  # looks in a row that needed an action and got none
        self._idle_passes = 0  # replies in a row with no successful action that changes anything (_stuck_guard)
        self._progressed = False  # this reply ran a successful action that changes something
        self._progress_at: float | None = None  # when the task last did (or the request came in)
        self._instant_text: str | None = None  # a new request, tried against the instant table before anything else
        self.apps: Callable[[], list[str]] = instant.installed_apps  # app names for "open <app>" (a seam for tests)
        self._said_count = self._said_seen = 0  # what he typed or said: queued, and taken by the instruction now
        self._settling_url = False  # a window of the task's own is being made for an open_url (_window_for_url)
        self._tabs_opened: dict[int, int] = {}  # browser pid -> tabs Wingman opened there (cmd+t, cmd+n, open_url)
        self._own_titles: dict[int, set[str]] = {}  # ... the user's window titles before it opened the first
        self._tab_titles: dict[int, set[str]] = {}  # ... and the titles its own tab showed (it opened or acted there)
        self._in_own_tab = False  # the last action went to a tab Wingman opened: its next title is that tab's too
        # "Nothing visibly changed": a print of the window's pixels just before the reply's first action, and the
        # cells that were already changing on their own before it (change.py)
        self._print_acted = None
        self._busy = None
        self._acted_on_sig = None
        self._current_sig = None
        self._seen_print = None
        self._look_print = None  # the print of the last look that asked for a screenshot and acted on nothing
        self._acted_keys: list[tuple] = []  # what the last reply's actions were (kind, target, text)
        self._futile: dict[tuple, int] = {}  # an action -> times in a row it changed nothing
        self._dead_scrolls: set = set()  # scrolls that moved nothing in this task: not tried again as they were
        self._refusals = 0  # replies in a row whose action was refused for that: two climb the ladder
        self._rejected_missing = ""  # what the check found missing in the last claim of "done" it rejected
        self._pass_no = 0
        self._pass_at = 0.0
        self._timing: dict = {}  # where this look's time goes (written with the pass record)
        self._timing_due = False  # a look began and its timing is not written yet
        self._pass_record: dict | None = None
        self._reply_executed = 0
        self._fresh_read: tuple[Read, float] | None = None  # a read just made for the instant check
        self.pixels = pixels
        if desktop is not None and hasattr(pixels, "pinned"):  # skills' pixels: the working window by number only
            pixels.pinned = lambda pid: None if self.working.withheld else self.working.number_for(pid)
        self.uncover = uncover
        self._last_app = ""
        self.task_no = 0
        self._working = False  # the loop's work for a task is under way (tick -> _work)
        self._ending: str | None = None  # a task ended during it: its end is published when the work unwinds
        self._then: list = []  # what waits for that end to be settled (a skill's repair, after its run is counted)
        if foreground is not None:  # "using your cursor": a suffix on the action's own line; the detail to agent.log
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
        # The Planner side (S3 replaces it with the Planner model): its role clients are metered (events.Call)
        self.skills = SkillDriver(self, skills, memory, metered(deliberate, "careful", self),
                                  metered(coder, "coder", self), metered(triager, "triage", self),
                                  metered(verifier, "checking", self), metered(coder_deep, "deep coder", self),
                                  advisor=advisor)  # advisor: the cloud advisor (advisor.py); None = from Settings
        self.demo = Demonstration(self)  # "watch me": you show it how, it stops acting and learns from what it saw
        # Surviving hours: the Mac stays awake while a task runs; failures are retried, then pause a long task
        self.keep_awake = KeepAwake(log=self.detail) if settings.keep_awake else None
        self._fail_streak = 0
        self._paused_at: float | None = None  # when a pause began (you took over, or a failure)
        self._pause_why = "you"
        self._resume_saved: dict | None = None  # a long task's saved state, being resumed (live/ongoing.py)
        if hasattr(runner, "check_typing_with"):
            runner.check_typing_with(lambda pid: self.observer.observe(vision=False, pid=pid))
        if hasattr(runner, "guard"):
            runner.guard = self._guard
            runner.write_gate = self._write_gate  # a change to a window of his he did not point at asks first
            runner.gate_question = lambda a, t, o: self._gate_question(a, t, o)[0] if self.task_active else ""
        if hasattr(runner, "detail"):
            runner.detail = self.detail  # how an action was done (method, lane) goes to agent.log, not the transcript
        if hasattr(runner, "stop"):
            runner.stop = self._human_check  # a human-verification check: the task ends and says why
        if hasattr(getattr(runner, "executor", None), "stopped"):
            runner.executor.stopped = self._interrupted  # a stop ends the wait for a page to show
            runner.executor.own_windows = lambda: set(self.working.made)
            runner.executor.request = lambda: self._goal or ""  # an address that is not a web page must be in it
        confirm = getattr(runner, "confirm", None)
        if callable(confirm):
            runner.confirm = self._confirm_with(confirm)

        # The brains
        self.text = TextBrain(self)
        self.reactive = None
        self.k = knobs or Knobs.of(settings)
        self.read = read or (lambda pid: self.observer.observe(vision=False, pid=pid))
        self.frames_for = frames_for or (lambda pid, title, fps: WindowFrames(
            pid, title, fps, number=self.working.number_for(pid)).start())
        self.key_window = key_window or _focused_title
        self.window_frame = window_frame or _focused_frame
        self.secure_input_pid: Callable[[], int | None] = secure_input_pid or engine_parts._secure_input_pid
        # The process's spend ledger (live/spend.py): every hosted call, whatever makes it, against the caps
        self.spend = ledgers.configure(settings)
        self.spend.listen(self._spend_changed)
        self._budget_at = 0.0          # when the last Budget event was published
        self._budget_checked = 0.0     # when a throttle or pause line was last looked at again (_budget_watch)
        self._budget_state = ""        # ... and the state it said
        self._budget_line = ""         # why a cloud Reactive model's run stopped at a cap
        self._capped_run = -1          # the run in which the ledger refused one of its calls
        self._said_lock = threading.Lock()
        self._spend_said: dict[str, float] = {}  # spend lines said (by cap) since the task began or a resume: when
        self.last_spend: dict = {"cost": 0.0, "by": [], "day": 0.0}  # the last ended task's hosted spend
        self.guidance, self.guidance_version = "", 0
        self._guidance_lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()  # events from brains on worker threads
        self._opened: set[int] = set()
        self._announced = False
        self.cursor_revoked = False   # you took the cursor back: no click with it until you say resume
        self.trace: deque = deque(maxlen=TRACE_KEEP)  # every answered observation, for measurements
        self.stop_when: Callable[[], str] = lambda: ""
        self._frames = None
        self._run_no = 0
        self.act_decisions: deque = deque(maxlen=50)  # ... of its action replies (a click is longer than "wait")
        self.decisions: deque = deque(maxlen=50)  # a Reactive model's decision times (s), across runs: its max age
        self.drop_counts: dict = {}  # a Reactive model's actions not acted on: {kind: {reason: n}}, across runs
        self.drops_by_run: dict = {}  # ... per run they answered: {run: {kind: {reason: n}}}
        # A Reactive run whose every decision is dropped for a sustained stretch (engine_frames._stall): the stall
        # record, for the Planner side to act on.
        self.on_stall: Callable[[dict], None] = lambda stall: None
        self.pin_target: int | None = None   # a caller that knows the window's process (the bench) pins it
        self._stopped_by = "you pressed Esc twice"  # what ended the task when it is killed (the panel's Stop says so)
        self._finished_by = ""  # the page reported the task finished (finish_task): it ends as a success
        self.can_ask = True       # someone can answer a question (`wingman run` piped: no; console.Console sets it)
        self.unanswered = False   # the task ended on a question nobody could answer (`wingman run` exits 2)
        self._goal = ""
        self._model_said: tuple | None = None
        self._sup = None  # the Planner supervising this task's Reactive runs (supervise.py)
        self._phase_keys: tuple = ()  # a real-time phase's named keys, the only keys it may press (handoff.py)
        if reactive is not None:
            self.attach_reactive(reactive)


    # ------------------------------------------------------------------ the brains

    @property
    def brain(self):
        """The text brain's model client (the panel's model menu, or the advisor while it drives)."""
        return self._brain

    @brain.setter
    def brain(self, client) -> None:
        was, self._brain = self._brain, client
        if self.task_active and client is not was and self.picked is self.text:
            from wingman.advisor import AdvisorBrain

            why = ("the advisor takes over" if isinstance(client, AdvisorBrain) else
                   "the advisor hands back" if isinstance(was, AdvisorBrain) else "you picked it")
            self._announce_model(why)

    @property
    def picked(self):
        """The brain for tasks: the Reactive model (fast) with `--brain fast`, else the text brain."""
        return self.reactive if self.reactive is not None and self.s.brain == "fast" else self.text

    @property
    def engine(self) -> "Engine":  # S1 callers reached the reactive loop as session.engine
        return self

    def attach_reactive(self, brain) -> None:
        self.reactive = brain
        self._announced = False

    def leaves_mac(self, profile) -> bool:
        """Whether what this model is sent leaves the Mac, once per profile and task. Fails closed: a model is local
        only when its profile says so (settings_model.leaves_mac) and, for a model on this Mac's Ollama, that Ollama's
        tag list shows the tag on disk and not as a cloud tag (`ollama cp glm-4.6:cloud myglm` keeps the cloud
        relay under a local-looking name). A list that cannot be read, a tag that is not there, or a profile that
        cannot say (none given): it leaves the Mac."""
        if profile is None:
            return True
        key = (getattr(profile, "name", ""), getattr(profile, "provider", ""), getattr(profile, "base_url", ""),
               getattr(profile, "model", ""))
        if key not in self._cloud_of:
            self._cloud_of[key] = self._leaves(profile)
        return self._cloud_of[key]

    @staticmethod
    def _leaves(profile) -> bool:
        try:
            from wingman.settings_model import leaves_mac

            if leaves_mac(profile):
                return True
            if profile.provider != "ollama":  # another server on a localhost URL may relay to a cloud API: local
                return not getattr(profile, "on_this_mac", False)  # only when its profile is marked so
            tag = engine_parts.ollama_tag(profile.base_url, profile.model)
        except Exception:  # noqa: BLE001 - cannot tell where it runs
            return True
        return tag is None or bool(tag.cloud)

    def set_roles(self, deliberate, coder, triager, verifier) -> None:
        """Settings changed the Careful brain, Coder or checkers: metered here, made stoppable by the skills side
        (SkillDriver.set_roles), used from their next call."""
        self.skills.set_roles(metered(deliberate, "careful", self), metered(coder, "coder", self),
                              metered(triager, "triage", self), metered(verifier, "checking", self))

    def call_started(self, role: str, profile) -> _Call:
        name = getattr(profile, "model", "") or getattr(profile, "name", "") or ""
        call = _Call(self.events.next_id(), role, name, self.leaves_mac(profile), self.clock())
        ledgers.push_role(role)  # a hosted call made on this thread until it ends is charged to this role
        self.events(ev.CallStart(id=call.id, role=role, model=name, cloud=call.cloud))
        return call

    def call_ended(self, call: _Call, conclusion: str, reasoning: str = "", error: str = "",
                   first_token_s: float | None = None) -> None:
        ledgers.pop_role(call.role)
        self.events(ev.Call(id=call.id, role=call.role, model=call.model, cloud=call.cloud,
                            seconds=round(self.clock() - call.started, 3), conclusion=conclusion,
                            reasoning=reasoning or None, first_token_s=first_token_s, error=error[:300]))

    # ------------------------------------------------------------------ spend (live/spend.py)

    def _spend_changed(self, kind: str, line: str) -> None:
        """The ledger changed (any thread): a plain line is said once (a cap reached, an unpriced model, a hosted
        model turned off); the panel hears where spend stands (events.Budget) on a change of state, else at most
        every 2 s."""
        if kind in ("notice", "cap") and line:
            self._say_spend(line)
        now = self.clock()
        state = self.spend.state()
        if state["state"] != self._budget_state or now - self._budget_at >= 2.0 or kind == "cap":
            self._publish_budget(state, now)

    def _budget_watch(self) -> None:
        """While a throttle or pause line shows, where spend stands is looked at again every 2 s: when the hour's
        spend falls back the line clears, though no call is charged and no task runs to say so."""
        now = self.clock()
        if self._budget_state not in ("throttled", "paused") or now - self._budget_checked < 2.0:
            return
        self._budget_checked = now
        state = self.spend.state()
        if state["state"] != self._budget_state:
            self._publish_budget(state, now)

    def _publish_budget(self, state: dict | None = None, now: float | None = None) -> None:
        state = state or self.spend.state()
        self._budget_at, self._budget_state = self.clock() if now is None else now, state["state"]
        self.events(ev.Budget(**state))

    def notice(self, what: str, line: str) -> None:
        """One of the engine's own lines that no other event carries: published as an events.Notice (the panel, the
        log) and said as before."""
        from wingman.live.words import unmarked

        self.events(ev.Notice(what=what, line=unmarked(line)))
        self.log(line)

    def _say_spend(self, line: str) -> None:
        key = ledgers.cap_of(line)  # a cap is said once, however its amounts move
        with self._said_lock:
            if key in self._spend_said:
                return
            self._spend_said[key] = self.clock()
        self.log(line)

    def _spend_pause(self, line: str) -> None:
        """A hard cap stopped the acting model's next call: the task pauses with that one line (said once); resume
        tries again (the cap is only ever raised by you, in Settings)."""
        if not self.control.paused.is_set():  # a new pause says its line, unless it was just said (a helper's
            key = ledgers.cap_of(line)          # refusal a minute or more ago does not count)
            with self._said_lock:
                if self.clock() - self._spend_said.get(key, self.clock()) > SAID_FRESH_S:
                    self._spend_said.pop(key, None)
        self._say_spend(line)
        self.skills.flush(why="a spend cap paused it")  # it may never be resumed: what it confirmed is kept now
        self.record_event({"event": "paused", "why": "spend cap", "line": line})
        self._status("paused", "a spend cap is reached")
        self.control.paused.set()
        self._paused_announced = True
        self._pause_began("spend")
        self._publish_budget()

    def _spend_resumed(self) -> None:
        """You said resume (or a new task began): a broken record is read again, paused hosted models are tried
        again, and a line still true may be said again once."""
        from wingman import models

        with self._said_lock:
            self._spend_said.clear()
        if self.spend.broken:
            self.spend.reload()
        models.health.resume()

    def _write_event(self, record: dict) -> None:
        """Every published event goes to run.jsonl (TaskSession); the ledger follows the task from its own events:
        TaskStart begins the task's share (and tries paused hosted models again), a Target re-established on resume
        clears the lines said (a broken record is read again)."""
        super()._write_event(record)
        kind = record.get("event")
        if kind == "e:task_start":
            self.spend.begin_task()
            self._spend_resumed()
        elif kind == "e:target" and "resume" in str(record.get("why", "")):
            self._spend_resumed()

    def _task_spend_ended(self) -> dict:
        """The ended task's hosted spend (live/spend.py task_spend), kept for `wingman run`."""
        self.last_spend = self.spend.task_spend()
        return self.last_spend

    def _release_models(self) -> None:
        """A task ended and its learning is done (this runs on the learner's thread, after it): hosted clients let go
        of their connections, and a local Ollama model this task loaded only for itself (the coder, the deep coder)
        is unloaded. Kept loaded: the models the next task needs at once (the text brain, triage, checking, careful:
        every task and its learning use them; a local Reactive model, in this process). A cloud Reactive model is
        warmed again before its next task (a fresh TLS connection, paid outside a timed phase)."""
        from wingman import models

        keep: set[str] = set()
        for profile in (getattr(self.brain, "profile", None),
                        *(self._role_profile(r) for r in ("reactive", "deliberate", "triage", "verify"))):
            if profile is not None:
                keep.add(getattr(profile, "model", ""))
        try:
            unloaded = models.release_after_task(keep)
        except Exception as e:  # noqa: BLE001 - letting go is best-effort
            self.detail(f"(could not release models: {e})")
            return
        if unloaded:
            self.detail(f"(unloaded {', '.join(unloaded)}: loaded only for the last task)")
        if self.reactive is not None and self.reactive.cloud:
            self._opened.discard(id(self.reactive))

    def _role_profile(self, role: str):
        try:
            return self.s.role_profile(role)
        except Exception:  # noqa: BLE001 - settings without that role
            return None

    def _announce_model(self, reason: str) -> None:
        brain = self.picked
        if brain is self.text:
            profile = self.brain.profile
            role, name, cloud = "text brain", getattr(profile, "model", "") or profile.name, self.leaves_mac(profile)
        else:
            role, name, cloud = "reactive model", brain.name, bool(brain.cloud)
        self.events(ev.Model(role=role, name=name, where="cloud" if cloud else "local", reason=reason))
        self._publish_budget()  # where spend stands, beside the model chip

    # ------------------------------------------------------------------ inputs (any thread)

    def on_speech_start(self) -> None:
        self.cancel.set()  # barge-in: stop the stream and any remaining actions now

    def on_speech_end(self, audio: np.ndarray) -> None:
        self._said_count += 1  # something he said: a wait of the engine's own stops for it (place._input_waiting)
        self.inputs.put(("speech", audio))

    def submit_text(self, text: str) -> None:
        self._said_count += 1
        self.cancel.set()
        self.inputs.put(("text", text))

    def set_brain(self, brain) -> None:
        """Swap the text brain's model between looks (the panel's model menu)."""
        self.cancel.set()
        self.inputs.put(("brain", brain))

    def stop_task(self) -> None:
        """The panel's stop button: same as Esc Esc, except while it watches you show it how, when it throws away what
        it saw (Esc Esc keeps it: Esc is a common key in apps). A model call in flight ends within a tenth of a
        second."""
        self.stops += 1
        self.cancel.set()
        if self.demo.active:
            self.inputs.put(("discard", None))
        else:
            self._stopped_by = "you pressed Stop"
            self.control.killed.set()

    def finish_task(self, report: str) -> None:
        """The page itself reported the task finished (the bench): the task ends as a success, with the report as its
        confirmation (SkillDriver.page_finished), so what worked is learned as from a passed result check."""
        self._finished_by = report
        self.stop_task()

    def end_unanswered(self) -> None:
        """Nobody can answer the question the task waits on (`wingman run` with no terminal): it ends at once, with
        the question as its ending."""
        self.inputs.put(("unanswered", None))

    def resume(self) -> None:
        """Carry on with the current request after a takeover pause."""
        self.inputs.put(("resume", None))

    def guide(self, line: str) -> int:
        """Set the one guidance line for a Reactive model (single writer: the supervisor). Picked up at the next
        frame boundary."""
        with self._guidance_lock:
            self.guidance, self.guidance_version = " ".join(line.split()), self.guidance_version + 1
        self.events(ev.Guidance(text=self.guidance, source="engine"))
        return self.guidance_version

    @property
    def plan(self) -> str:
        return self.text.plan

    @plan.setter
    def plan(self, value: str) -> None:
        self.text.plan = value

    @property
    def nudge(self) -> str:
        return self.text.nudge

    @nudge.setter
    def nudge(self, value: str) -> None:
        self.text.nudge = value

    @property
    def _shot_next(self) -> bool:
        return self.text.shot_next

    @_shot_next.setter
    def _shot_next(self, value: bool) -> None:
        self.text.shot_next = value

    def plan_checked(self, item: Action, problem: str) -> None:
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

    # ------------------------------------------------------------------ the main loop (one thread)

    def aim(self) -> None:
        """Work in the app you are looking at (not Wingman's own console)."""
        if self.pin_target is not None:
            self.target_pid = self.pin_target
            return
        _, pid = self._frontmost()
        if pid is not None and pid not in (self.runner.host_pid, os.getpid()):
            self.target_pid = pid

    def run_forever(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                self.tick(0.1)
        finally:
            self.close()

    def close(self) -> None:
        """Quit: every brain closes (a local model's memory, an HTTP client, a worker thread), and every hosted
        client lets go of its connections."""
        from wingman import models

        for brain in (self.reactive, self.text):
            try:
                if brain is not None:
                    brain.close()
            except Exception:  # noqa: BLE001
                pass
        self._opened.clear()
        try:
            models.release_after_task(keep={getattr(c.profile, "model", "") for c in list(models._CLIENTS)})
        except Exception:  # noqa: BLE001 - quitting goes on
            pass

    def tick(self, timeout: float = 0.1) -> None:
        self._take_inputs(timeout)
        self._budget_watch()
        if self.control.killed.is_set():
            self.stops += 1
            self.control.reset()
            if self.demo.active:  # Esc is common in apps: it ends watching, and what was shown is kept
                self.demo.finish("you pressed Esc twice", esc_end=True)
                return
            by, self._stopped_by = self._stopped_by, "you pressed Esc twice"
            finished, self._finished_by = self._finished_by, ""
            if finished and self.task_active:
                self.skills.page_finished(finished)
                self._end_task(f"✅ {finished}", speak=False)
                return
            self._end_task("💬 OK, I won't do that." if self._place_asked is not None else f"stopped: {by}")
            return
        try:
            self._working = True
            try:
                self._work()
            finally:
                self._working = False
                self._settle_end()  # a task that ended in it: TaskEnd after everything it published
        except Halt as h:  # a model call was cut short by a stop or a new instruction: the next tick handles that
            self.log(f"⏹  stopped mid-thought: {h}")
            self._status("stopped", str(h))
        except Exception as e:  # noqa: BLE001 - a failed read or capture must not kill the session's thread
            self._failure("reading the screen", e)

    def _work(self) -> None:
        if self.demo.active:  # it is watching you: no look, no action
            self.demo.tick()
            return
        if self.control.paused.is_set():
            if self.task_active and not self._paused_announced:
                self.log("⏸  paused: you took over. Talk or type to redirect, or press resume.")
                self._status("paused", "you took over")
                self._paused_announced = True
                self._pause_began()
            return
        if not (self._want_full and self.task_active):
            return
        if self._refusal:  # the request named a window that is not open: never act elsewhere
            said, self._refusal = self._refusal, ""
            self.log(f"💬 {said}")
            self.say(said)
            self.events(ev.Say(text=said))
            self._end_task(f"🛑 {said}", speak=False)
            return
        self.cancel.clear()  # set by the input that asked for this; anything newer is still queued
        brain = self.picked
        if brain is self.text:
            self._after_run(self.run(self._goal, self.target_pid, brain=brain), brain)
            return
        self._want_full = False
        if self.target_pid is None:
            self._end_task("🛑 no window to work in")
            return
        if self.desktop is not None and self.working.withheld:  # no window settled: no frames of any
            return
        from wingman.perception import app_name_for

        self.cursor_revoked = False  # you said resume (or asked again): the cursor may be used again
        try:
            why = self.run(self._goal, self.target_pid, app=app_name_for(self.target_pid) or "",
                           title=self.target_title, brain=brain)
        except CapReached as e:  # warming it at a spend cap: the task pauses with the cap's line
            self._spend_pause(str(e))
            return
        except Exception as e:  # noqa: BLE001 - a brain that cannot start ends the task with the reason
            self._end_task(f"🛑 the reactive model could not start: {e}")
            return
        self._after_run(why, brain)

    def _after_run(self, why: str, brain) -> None:
        """Why a task's run stopped, for either brain: what the session does about it. A stop word of should_stop /
        stop_when ends the task with it (left alone, the next tick would run again and stop at once, forever). "done"
        is the Reactive model's proposal; the text brain claims "done" in its looks, so from its run it is a stop
        word."""
        if why in ("idle", "paused", "new input", "stopped", "ended", "watching", "retarget"):
            return  # the next look, the pause, the new instruction or Esc Esc is handled by the next tick
        if why in ("budget", "cursor", "errors", "watcher", "window", "stalled"):
            self.control.paused.set()  # paused with one plain line (already logged); resume carries on
            self._paused_announced = True
            self._status("paused", {"budget": "a spend cap is reached", "cursor": "you took the cursor back",
                                    "errors": "the reactive model keeps failing",
                                    "watcher": "the input watcher is off: no clicks with your cursor",
                                    "window": "the watched window shows another page",
                                    "stalled": "the reactive model's decisions keep being dropped"}[why])
            return
        if why == "auth":
            self._end_task("🛑 the reactive model's provider did not accept the key: check it in Settings ▸ API keys")
        elif why == "done" and brain is not self.text:
            self._end_task("✅ done (proposed by the reactive model)")
        else:
            self._end_task(f"🛑 stopped: {why}")

    # ------------------------------------------------------------------ one task's loop, every brain

    def run(self, goal: str, pid: int | None, app: str = "", title: str = "",
            should_stop: Callable[[], str] = lambda: "", on_propose_done: Callable[[str], bool] = lambda why: False,
            brain=None) -> str:
        """The one loop: work on `goal` in app `pid`'s window until a stop, with `brain` (default: the brain for
        tasks). Each turn: why to stop, the brain's events, the next observation (a frame of the window for a
        Reactive model; a look of the app, once the last reply has settled, for the text brain), the brain asked.
        Returns why it stopped: "stopped", "paused", "new input", "ended", "idle", "watching", "budget", "cursor",
        "done", "actions", "errors", "auth", "watcher", "window", "stalled", "retarget" or what should_stop / stop_when said."""
        brain = brain if brain is not None else self.picked
        frames_brain = getattr(brain, "source", "frames") == "frames"
        self._open_brain(brain)
        self._run_no += 1
        self._clear_queue()  # anything still queued belongs to an earlier run
        st = _TaskState(goal=goal, pid=pid, app=app, started=self.clock(), run=self._run_no, title=title,
                        tools=getattr(brain, "tools", None), brain=brain, hosted=self.task_active)
        lane = getattr(self.runner, "reactive_lane", None)
        sup = None
        if frames_brain:
            st.frames = self._frames = self.frames_for(pid, title, self.k.fps)
            st.diff = FrameDiff(self.clock)
            st.elements = (_Elements(self.read, pid, self.clock, self.key_window, self.window_frame)
                           if self.read is not None else None)
            if lane is not None:
                lane(True)  # ordinary actions stay on the background lane; the cursor is a switch
            if st.hosted:
                self._protect_for_task(pid)
                if self._sup is None or self._sup.task_no != self.task_no:
                    self._sup = Supervisor(self, self.task_no)
                sup = self._sup
            self.record({"event": "reactive", "stage": "start", "brain": brain.name, "provider": brain.provider,
                         "cloud": brain.cloud, "goal": goal, "view": brain.view, "px": brain.px,
                         "overlap": self.k.overlap, "gating": self.k.gating, "max_hz": self.k.max_hz})
            self._panel(st, force=True)
            self._status("acting", f"reactive model: {brain.name}")
        reason = ""
        try:
            if sup is not None:
                sup.begin(st)  # the Planner writes the instruction for this screen (once a task)
            while not reason:
                reason = self._stop_reason(st, should_stop)
                if reason:
                    break
                self._drain(st, on_propose_done)
                if st.done:
                    reason = "done"
                    break
                if sup is not None:
                    sup.tick(st)  # between frames: counters, then one print every check_s; a look only if stuck
                    if not self.task_active:
                        continue
                obs = self._next_frame(st) if frames_brain else self._next_look(st)
                if obs is not None:
                    st.asked += 1
                    st.last_ask = obs.sent
                    brain.observe(obs)
                if not frames_brain:
                    # one look per turn of the session's loop (tick): what you typed or said, a pause, a resume
                    # or a model switch is taken between looks, as the step loop always did
                    reason = "idle"
        finally:
            if self._timing_due:  # the look ended early (a read failed): its timing is written all the same
                self._write_timing(self._timing)
            if frames_brain:
                self._drain(st, on_propose_done, final=True)
                st.frames.stop()
                cancel = getattr(brain, "cancel_pending", None)
                if cancel is not None:
                    cancel()
                if st.elements is not None:
                    st.elements.stop()
                if lane is not None:
                    lane(False)  # from the cursor setting as it is now (Never chosen mid-run stays Never)
                self._summary(st, reason)
            self._run_no += 1  # replies still on their way are from a run that is over
            self._clear_queue()
        return reason

    def _spend_blocked(self, brain) -> bool:
        """A cloud Reactive model may not be asked again: a hard cap is reached, or one more call could pass it on
        top of the calls in flight (those the ledger holds, and those handed to the brain, counted again)."""
        self._budget_line = self.spend.blocked(getattr(brain, "profile", None), more=brain.inflight())
        return bool(self._budget_line)

    def record(self, record: dict) -> None:  # S1's name
        self.record_event(record)

    def _open_brain(self, brain) -> None:
        """Load the model or warm the connection (the cold first call is paid here, not in a timed phase)."""
        if id(brain) not in self._opened:
            brain.open(self._answer if getattr(brain, "synchronous", False) else self._emit)
            self._opened.add(id(brain))
        if brain is self.reactive and brain.cloud and not self._announced:
            self._announced = True
            self.log(f"☁ Live mode: sending this window to {brain.provider} ({brain.name})")

    def _stop_reason(self, st: "_TaskState", should_stop) -> str:
        c = self.control
        if c.killed.is_set():
            return "stopped"
        if c.paused.is_set():
            if st.cursor_at is not None:  # your input while it used your cursor (etiquette paused it): given back
                self._give_back(st, "you moved the mouse or pressed a key")
                return "cursor"
            return "paused"
        if st.hosted:
            if self.cancel.is_set() or not self.inputs.empty():  # the next tick takes it
                return "new input"
            if self.demo.active:
                return "watching"
            if not self.task_active:
                return "ended"
            if st.brain is self.text and not self._want_full:
                return "idle"
        if st.cursor_gone:
            return "cursor"
        if st.watcher_off:
            return "watcher"
        if st.window_moved:
            return "window"
        if st.stall_paused:
            return "stalled"
        if self._watching_another_window(st):
            return "retarget"
        why = should_stop() or self.stop_when()
        if why:
            return why
        if st.brain is self.text:
            return ""
        if st.auth:
            return "auth"
        if st.errors_row >= ERRORS_STOP:
            return "errors"
        if self.k.max_actions and st.actions >= self.k.max_actions:
            return "actions"
        brain = st.brain or self.reactive
        if brain.cloud and (self._capped_run == st.run or self._spend_blocked(brain)):
            return "budget"
        if self._cursor_back(st):
            return "cursor"
        return ""


    def _watching_another_window(self, st: "_TaskState") -> bool:
        """The frames watch another window than the working window now (it moved to a dialog or window of the task's,
        back, or none is settled): the run stops, and the next one watches the working window (frames_for)."""
        watched = getattr(st.frames, "window_id", None) if st.frames is not None else None
        if self.desktop is None or watched is None:
            return False
        return self.working.withheld or self.working.number_for(st.pid) != watched


def attach_engine(engine: Engine, settings, brain=None) -> Engine:
    """Give the engine its Reactive model (fast): the one Settings name unless `brain` is given. With
    settings.brain "fast" every task runs on it; actions go through the engine's runner (all its guards), frames of
    the working window only, its window reader for password fields."""
    if brain is None:
        from wingman.live.reactive import make_reactive_model

        brain = make_reactive_model(settings)
    engine.attach_reactive(brain)
    engine.log(f"⚡ Reactive model (fast): {brain.name} ({'cloud · ' + brain.provider if brain.cloud else 'local'})")
    return engine
