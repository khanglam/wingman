"""One engine loop for a brain that reacts frame by frame (`--brain fast`).

window -> frames (the in-process capture, cropped to the working window) -> FrameDiff (what changed in it) ->
Brain (observations in, events out, at any time) -> ActionRunner (every guard: confirmations, the guard on your
own pages, the lanes, the etiquette) -> the result goes back into the next observation -> next frame.

A brain sees a bounded context: the goal, one guidance line, the last few action results and the frame. It emits
events whenever it likes: an action (press, click, wait), something to say, or a proposal that the task is done.
It only proposes done; whoever runs the engine decides. The same interface takes a request/response brain
(RequestBrain: one fresh request per observation) and a brain that keeps a session open and is fed frames.

Spend (cloud brains): every call is metered from the usage it returns, at list price. Near the soft target it
lowers the overlap, then the request rate; at the hard cap it stops with one plain line, never silently.
"""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Protocol

import numpy as np
from PIL import Image

from wingman.actions import Action
from wingman.live import change
from wingman.perception import Element, Geometry
from wingman.perception import Observation as Read

TIMED_WINDOW_S = 6.0      # after an action, a timed phase: overlap above 1 applies only then
ROI_KEEP_S = 15.0         # a region that changed stays in the region of interest this long
ALWAYS_FRACTION = 0.5     # a cell that changed in this share of recent frames is masked (a video, a spinner)
ALWAYS_FRAMES = 40
IDLE_AFTER_S = 60.0       # nothing changed this long (gating off): at most one request a second
ELEMENTS_EVERY_S = 1.0    # the window is read for password fields this often while it runs
ELEMENTS_FRESH_S = 3.0    # a cloud brain is sent nothing without a read this recent
RATE_WINDOW_S = 60.0
GATING_HEARTBEAT_S = 1.0  # with gating on, an unchanged frame is asked about again after this long
SETTLE_S = 0.5            # after an action, frames are asked about once one differs from before it, or after this
CURSOR_QUIET_S = 1.5      # your cursor is taken only after you have left the mouse and keyboard alone this long


# ---------------------------------------------------------------------------------------------- the interface

@dataclass
class Frame:
    """What a brain is shown of the window: cropped, password fields masked, scaled."""

    id: int
    image: Image.Image
    geometry: Geometry      # image pixels -> screen points
    ts: float               # when it was captured (time.monotonic)
    wall: float             # ... (time.time), to compare with a page's own clock
    changed: bool           # it differs from the last frame a brain was shown
    region: bool            # a crop of what changed (else the whole window)


@dataclass
class Observation:
    goal: str
    guidance: str = ""
    guidance_version: int = 0
    results: list[str] = field(default_factory=list)   # last k action results, oldest first
    frame: Frame | None = None
    elements: list[Element] | None = None                # numbered elements, when the brain wants them
    said: str = ""                                       # what you said since the last observation
    sent: float = 0.0                                    # when it was handed to the brain (monotonic)
    run: int = 0                                         # the engine run it belongs to: replies to others are dropped
    fp: object = field(default=None, repr=False)         # the frame's print (change.py): never sent to the brain


@dataclass
class BrainEvent:
    """kind: "action" (action.kind is key / click / click_at / wait), "say" or "propose_done". Every observation a
    request/response brain answers ends in exactly one event; a "wait" action is an answer with nothing to do."""

    kind: str
    obs: Observation
    action: Action | None = None
    text: str = ""
    raw: str = ""
    first_token: float | None = None    # monotonic
    decided: float = 0.0                # monotonic
    usage: object = None                # models.Usage, for the spend meter
    error: str = ""
    invalid: str = ""                   # the answer named something its prompt did not offer: not acted on


class Brain(Protocol):
    name: str            # "gpt-4.1-mini", "Holo-3.1-4B"
    provider: str        # "OpenAI", "local"
    cloud: bool          # what it is sent leaves the Mac
    profile: object      # a config.ModelProfile with list prices (cloud), for the spend meter
    max_inflight: int    # observations it can work on at once
    view: str            # "region": the changed region, else "window"
    px: int              # the long edge of the image it is sent

    def open(self, emit: Callable[[BrainEvent], None]) -> None: ...   # load or connect (warm), events go to emit
    def observe(self, obs: Observation) -> None: ...                  # never blocks
    def inflight(self) -> int: ...
    def close(self) -> None: ...

    # Optional: watch(shot, changed) is called on the engine's thread for every new frame, before any request. A
    # brain that keeps its own session, or a later controller brain (docs/todos.md E6: reflexes it arms, checked at
    # frame rate, yielding to the fast or careful brain on anything it does not recognise), checks frames there and
    # emits actions on its own clock through `emit`. Every action still goes through the runner's guards.


class RequestBrain:
    """A request/response brain: each observation is one fresh request, on a worker thread (up to max_inflight).
    Subclasses implement decide(obs) -> BrainEvent. single_thread: every call on one thread (mlx)."""

    max_inflight = 1
    single_thread = False

    def __init__(self) -> None:
        self._emit: Callable[[BrainEvent], None] = lambda e: None
        self._busy = 0
        self._lock = threading.Lock()
        self._jobs: queue.Queue | None = None

    def open(self, emit: Callable[[BrainEvent], None]) -> None:
        self._emit = emit
        if self.single_thread and self._jobs is None:
            self._jobs = queue.Queue()
            ready = threading.Event()
            box: dict = {}

            def work() -> None:
                try:
                    self.warm()
                except Exception as e:  # noqa: BLE001 - handed to the caller of open()
                    box["error"] = e
                ready.set()
                while True:
                    job = self._jobs.get()
                    if job is None:
                        return
                    self._run(job)

            threading.Thread(target=work, name=f"brain-{self.name}", daemon=True).start()
            ready.wait()
            if "error" in box:
                self._jobs = None
                raise box["error"]
        elif not self.single_thread:
            self.warm()

    def warm(self) -> None:
        """Load the model, or open and warm the connection, before the first timed observation."""

    def observe(self, obs: Observation) -> None:
        with self._lock:
            self._busy += 1
        if self._jobs is not None:
            self._jobs.put(obs)
        else:
            threading.Thread(target=self._run, args=(obs,), name=f"brain-{self.name}", daemon=True).start()

    def _run(self, obs: Observation) -> None:
        try:
            event = self.decide(obs)
        except Exception as e:  # noqa: BLE001 - reported as an event, the engine decides what to do
            event = BrainEvent("say", obs, error=f"{type(e).__name__}: {e}", decided=time.monotonic())
        finally:
            with self._lock:
                self._busy -= 1
        self._emit(event)

    def inflight(self) -> int:
        with self._lock:
            return self._busy

    def cancel_pending(self) -> None:
        """Observations queued for the worker and not started yet are dropped (the run they belong to is over)."""
        if self._jobs is None:
            return
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            if job is None:
                self._jobs.put(None)
                return
            with self._lock:
                self._busy -= 1

    def decide(self, obs: Observation) -> BrainEvent:
        raise NotImplementedError

    def close(self) -> None:
        if self._jobs is not None:
            self._jobs.put(None)
            self._jobs = None


# ---------------------------------------------------------------------------------------------- frames

@dataclass
class Shot:
    """One capture of the working window, at 1 pixel per point."""

    image: Image.Image
    x: float
    y: float
    w: float
    h: float
    ts: float
    wall: float
    stale: bool = False   # a fully covered Chrome window: it stopped painting


class WindowFrames:
    """Frames of one window from the in-process capture (pixels.window_image, under the capture lock: never another
    process), on screen_stream's thread, at `fps`. Never the whole screen."""

    def __init__(self, pid: int, title: str | None = None, fps: float = 20.0, pixels=None, stream=None):
        from wingman.live.screen_stream import ScreenStream
        from wingman.pixels import WindowPixels

        self.pid = pid
        # The window's own name as Quartz has it: "Page - Google Chrome" in Accessibility is "Page" there.
        title = (title or "").rsplit(" - ", 1)[0] or None
        self.pixels = pixels or WindowPixels(pid, title=title, nominal=True)
        self._shot: Shot | None = None
        self._cond = threading.Condition()
        self._woken = False
        self.visible = True
        self.stream = stream or ScreenStream(fps=fps, grab=self._grab)

    def _grab(self):
        wf = self.pixels.grab()
        if wf is None:
            self.visible = False
            raise LookupError("the window is not on screen")
        self.visible = True
        shot = Shot(wf.image(), wf.x, wf.y, wf.w, wf.h, wf.ts, time.time(), wf.stale_risk)
        if shot.image.width != round(wf.w):  # a Retina capture despite nominal: scale to points
            shot.image = shot.image.resize((max(1, round(wf.w)), max(1, round(wf.h))), Image.BILINEAR)
        with self._cond:
            self._shot = shot
            self._cond.notify_all()
        return shot.image, wf.w, wf.h

    def wake(self) -> None:
        """An event came from the brain: the engine stops waiting for a frame and handles it now."""
        with self._cond:
            self._woken = True
            self._cond.notify_all()

    def start(self) -> "WindowFrames":
        self.stream.start()
        return self

    def stop(self) -> None:
        self.stream.stop()

    def next(self, after: float, timeout: float) -> Shot | None:
        """The newest frame taken after `after`, waiting up to `timeout` (or until wake()); None if none came."""
        with self._cond:
            self._woken = False
            self._cond.wait_for(lambda: self._woken or (self._shot is not None and self._shot.ts > after), timeout)
            shot = self._shot
        return shot if shot is not None and shot.ts > after else None


class FrameDiff:
    """What changed in the window: a grid print of each frame (change.py), compared with the last frame a brain was
    shown. Cells that change in most frames on their own (a video, a spinner, a caret) are masked. The region of
    interest is what changed in the last ROI_KEEP_S seconds, in screen points."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._prev = None            # print of the previous frame
        self._shown = None           # print of the last frame a brain was shown
        self._history: deque = deque(maxlen=ALWAYS_FRAMES)  # changed-cell grids, frame to frame
        self._seen: np.ndarray | None = None                 # when each cell last changed (monotonic)
        self.last_change = 0.0
        self.frames = 0
        self.changes = 0

    def update(self, shot: Shot) -> bool:
        """Take a frame. True if it differs (outside the masked cells) from the last one a brain was shown."""
        fp = change.fingerprint(shot.image)
        self.frames += 1
        moved = change.moving(self._prev, fp)
        if moved is not None:
            self._history.append(moved)
        elif self._prev is not None:  # the window changed size: start over
            self._history.clear()
            self._seen = None
        self._prev = fp
        live = change.moving(self._shown, fp)
        if live is None:  # nothing shown yet (or a new size): new to the brain, but no region has changed
            return True
        live = live & ~self.always()
        changed = bool(live.any())
        if changed:
            now = self.clock()
            if self._seen is None or self._seen.shape != live.shape:
                self._seen = np.full(live.shape, -1e9)
            self._seen[live] = now
            self.last_change = now
            self.changes += 1
        return changed

    def shown(self) -> None:
        """The frame just taken was handed to a brain: later changes are measured against it."""
        self._shown = self._prev

    def always(self) -> np.ndarray:
        if len(self._history) < ALWAYS_FRAMES // 2:
            return np.zeros(self._prev.shape[:2], dtype=bool)
        return np.mean(np.stack(self._history), axis=0) > ALWAYS_FRACTION

    def region(self, shot: Shot) -> tuple[float, float, float, float] | None:
        """(x, y, w, h) in screen points of what changed recently, or None before anything has."""
        if self._seen is None:
            return None
        cells = (self.clock() - self._seen <= ROI_KEEP_S) & ~self.always()
        if not cells.any() or cells.all():
            return None
        rows, cols = np.nonzero(cells)
        ch, cw = shot.h / change.ROWS, shot.w / change.COLS
        x0, x1 = cols.min() * cw, (cols.max() + 1) * cw
        y0, y1 = rows.min() * ch, (rows.max() + 1) * ch
        return shot.x + x0, shot.y + y0, x1 - x0, y1 - y0


def view_of(shot: Shot, rect: tuple[float, float, float, float] | None, px: int,
            masked: list[Element] = ()) -> tuple[Image.Image, Geometry]:
    """The image a brain is shown: password fields blacked out at full size (as advisor.mask_secure does), then
    `rect` (screen points; None = the whole window) cropped and scaled to `px` on its long edge."""
    from wingman.advisor import mask_secure

    img = shot.image
    full = Geometry(img.width, img.height, shot.w, shot.h, shot.x, shot.y)
    if masked:
        img = img.copy()
        mask_secure(img, masked, full)
    if rect is not None:
        x0, y0 = full.to_image(rect[0], rect[1])
        x1, y1 = full.to_image(rect[0] + rect[2], rect[1] + rect[3])
        box = (max(0, int(x0)), max(0, int(y0)), min(img.width, int(x1 + 0.999)), min(img.height, int(y1 + 0.999)))
        img = img.crop(box)
        ox, oy = full.to_points(box[0], box[1])
        pw, ph = (box[2] - box[0]) * shot.w / full.image_w, (box[3] - box[1]) * shot.h / full.image_h
    else:
        ox, oy, pw, ph = shot.x, shot.y, shot.w, shot.h
    k = px / max(img.width, img.height)
    if k < 1:
        img = img.resize((max(1, round(img.width * k)), max(1, round(img.height * k))), Image.BILINEAR)
    return img, Geometry(img.width, img.height, pw, ph, ox, oy)


def pad(rect, by: float, shot: Shot) -> tuple[float, float, float, float]:
    x, y, w, h = rect
    x0, y0 = max(shot.x, x - by), max(shot.y, y - by)
    x1, y1 = min(shot.x + shot.w, x + w + by), min(shot.y + shot.h, y + h + by)
    return x0, y0, x1 - x0, y1 - y0


# ---------------------------------------------------------------------------------------------- spend

class Spend:
    """Every call's cost from the usage it returned, at the profile's list prices (models.cost_usd)."""

    def __init__(self, profile, clock: Callable[[], float] = time.monotonic):
        self.profile = profile
        self.clock = clock
        self.started = clock()
        self.total = 0.0
        self.calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self._log: deque = deque()   # (when, cost) for the last hour

    def charge(self, usage) -> float:
        from wingman.models import cost_usd

        if usage is None or self.profile is None:
            return 0.0
        cost = cost_usd(usage, self.profile)
        now = self.clock()
        self.total += cost
        self.calls += 1
        self.tokens_in += usage.input_tokens or 0
        self.tokens_out += usage.output_tokens or 0
        self._log.append((now, cost))
        while self._log and now - self._log[0][0] > 3600:
            self._log.popleft()
        return cost

    def last_hour(self) -> float:
        now = self.clock()
        return sum(c for t, c in self._log if now - t <= 3600)

    def per_hour(self) -> float:
        """The current rate: what the last minute cost, as dollars an hour (the whole run while it is shorter,
        counted as at least 20 s)."""
        now = self.clock()
        span = max(20.0, min(RATE_WINDOW_S, now - self.started))
        return sum(c for t, c in self._log if now - t <= span) * 3600 / span

    def mean_call(self) -> float:
        return self.total / self.calls if self.calls else 0.0


# ---------------------------------------------------------------------------------------------- the engine

@dataclass
class Knobs:
    fps: float = 20.0
    max_hz: float = 8.0
    overlap: int = 1
    gating: bool = False
    results: int = 0
    key: str = "space"
    max_actions: int = 0
    real_cursor: bool = False
    budget_per_hour: float = 5.0
    soft_per_hour: float = 0.5
    max_age: float = 0.3      # s: in a timed phase, a reply about a frame older than this is dropped

    @classmethod
    def of(cls, s) -> "Knobs":
        return cls(s.reactive_fps, s.reactive_max_hz, s.reactive_overlap, s.reactive_gating,
                   s.reactive_results, s.reactive_key, s.reactive_max_actions, s.reactive_real_cursor,
                   s.reactive_budget_per_hour, s.reactive_soft_per_hour, s.reactive_max_age)


class Engine:
    """Runs one task with a reactive model. Built per session; run() blocks until the task stops and says why."""

    def __init__(self, brain: Brain, runner, control, knobs: Knobs, log: Callable[[str], None] = print,
                 record: Callable[[dict], None] = lambda r: None, notify: Callable[[dict], None] = lambda r: None,
                 status: Callable[[str, str], None] = lambda s, d: None, read=None, frames_for=None,
                 clock: Callable[[], float] = time.monotonic, key_window=None):
        """read(pid) -> perception.Observation (the window's elements, for password fields and numbered elements);
        frames_for(pid, title, fps) -> a started WindowFrames-like source (tests pass fakes); key_window(pid) -> the
        title of the app's focused window (where a posted key goes), None if it cannot be read."""
        self.brain, self.runner, self.control, self.k = brain, runner, control, knobs
        self.log, self.record, self.notify, self.status = log, record, notify, status
        self.read = read
        self.frames_for = frames_for or (lambda pid, title, fps: WindowFrames(pid, title, fps).start())
        self.clock = clock
        self.spend = Spend(getattr(brain, "profile", None) if brain.cloud else None, clock)
        self.guidance, self.guidance_version = "", 0
        self._guidance_lock = threading.Lock()
        self._events: queue.Queue = queue.Queue()
        self._opened = False
        self._announced = False
        self.cursor_revoked = False   # you took the cursor back: no click with it until you say resume
        self._cursor_at: float | None = None
        self.trace: list[dict] = []   # every answered observation, for measurements (timings, answers)
        self.stop_when: Callable[[], str] = lambda: ""
        self._frames = None
        self._watch = getattr(brain, "watch", None)  # a brain's own check of every frame (see Brain)
        self.key_window = key_window or _focused_title
        self._run_no = 0
        self.decisions: deque = deque(maxlen=50)  # the brain's decision times (s), across runs: its max age

    # --- inputs from elsewhere (any thread)

    def guide(self, line: str) -> int:
        """Set the one guidance line (single writer: the supervisor). Picked up at the next frame boundary."""
        with self._guidance_lock:
            self.guidance, self.guidance_version = " ".join(line.split()), self.guidance_version + 1
            return self.guidance_version

    def _emit(self, event: BrainEvent) -> None:
        self._events.put(event)
        wake = getattr(self._frames, "wake", None)
        if wake is not None:
            wake()  # act now, not at the next frame

    def open(self) -> None:
        """Load the model or warm the connection (the cold first call is paid here, not in a timed phase)."""
        if not self._opened:
            self.brain.open(self._emit)
            self._opened = True
            for usage in getattr(self.brain, "warm_usage", []):  # warming the connection is paid for too
                self.spend.charge(usage)
        if self.brain.cloud and not self._announced:
            self._announced = True
            self.log(f"☁ Live mode: sending this window to {self.brain.provider} ({self.brain.name})")

    # --- one task

    def run(self, goal: str, pid: int, app: str = "", title: str = "", should_stop: Callable[[], str] = lambda: "",
            on_propose_done: Callable[[str], bool] = lambda why: False) -> str:
        """Work on `goal` in app `pid`'s window until a stop. Returns why it stopped: "stopped", "paused", "budget",
        "cursor", "done", "actions", "window" or what should_stop / stop_when said."""
        self.open()
        self._run_no += 1
        self._clear_events()  # anything still queued belongs to an earlier run
        frames = self._frames = self.frames_for(pid, title, self.k.fps)
        diff = FrameDiff(self.clock)
        elements = _Elements(self.read, pid, self.clock) if self.read is not None else None
        driver = getattr(self.runner.executor, "driver", None)
        before_bg = getattr(driver, "background_only", None)
        if driver is not None:
            driver.background_only = True  # ordinary actions stay on the background lane; the cursor is one switch
        st = _TaskState(goal=goal, pid=pid, app=app, started=self.clock(), run=self._run_no, title=title,
                        tools=getattr(self.brain, "tools", None), diff=diff)
        self.record({"event": "reactive", "stage": "start", "brain": self.brain.name, "provider": self.brain.provider,
                     "cloud": self.brain.cloud, "goal": goal, "view": self.brain.view, "px": self.brain.px,
                     "overlap": self.k.overlap, "gating": self.k.gating, "max_hz": self.k.max_hz})
        self._panel(st, force=True)
        self.status("acting", f"reactive model: {self.brain.name}")
        reason = ""
        try:
            while not reason:
                reason = self._stop_reason(st, should_stop)
                if reason:
                    break
                self._drain(st, pid, app, elements, on_propose_done)
                if st.done:
                    reason = "done"
                    break
                shot = frames.next(st.last_shot, 0.05)
                if shot is None:
                    if not getattr(frames, "visible", True):
                        self._idle(st, "the window is not on screen")
                    continue
                st.last_shot = shot.ts
                st.frames += 1
                if shot.stale:
                    self._idle(st, "the window is covered, and a covered Chrome window stops painting")
                    continue
                changed = diff.update(shot)
                st.changed_since_ask |= changed
                if self._watch is not None:
                    self._watch(shot, changed)
                if st.acted_at is not None and (shot.ts <= st.acted_at or st.settling):
                    # the app has not shown the action's result yet: a frame from before it is not asked about
                    if shot.ts <= st.acted_at or not (changed or self.clock() - st.acted_at > SETTLE_S):
                        continue
                    st.settling = False
                self._panel(st)
                if not self._may_ask(st, diff):
                    continue
                masked = elements.masked() if elements is not None else []
                if self.brain.cloud and not self._private_ok(st, elements):
                    continue
                obs = self._observation(st, shot, diff, masked, elements)
                diff.shown()
                st.changed_since_ask = False
                st.asked += 1
                st.last_ask = obs.sent
                self.brain.observe(obs)
        finally:
            self._drain(st, pid, app, elements, on_propose_done, final=True)
            frames.stop()
            cancel = getattr(self.brain, "cancel_pending", None)
            if cancel is not None:
                cancel()
            self._run_no += 1  # replies still on their way are from a run that is over
            self._clear_events()
            if elements is not None:
                elements.stop()
            if driver is not None and before_bg is not None:
                driver.background_only = before_bg
            self._summary(st, reason, diff)
        return reason

    # --- the loop's parts

    def _stop_reason(self, st: "_TaskState", should_stop) -> str:
        c = self.control
        if c.killed.is_set():
            return "stopped"
        if c.paused.is_set():
            if st.cursor_at is not None:  # your input while it used your cursor (etiquette paused it): given back
                self._give_back(st, "you moved the mouse or pressed a key")
                return "cursor"
            return "paused"
        if st.cursor_gone:
            return "cursor"
        why = should_stop() or self.stop_when()
        if why:
            return why
        if self.k.max_actions and st.actions >= self.k.max_actions:
            return "actions"
        if self.brain.cloud and self.spend.last_hour() + self.brain.inflight() * self.spend.mean_call() \
                >= self.k.budget_per_hour:
            return "budget"
        if self._cursor_back(st):
            return "cursor"
        return ""

    def _idle(self, st: "_TaskState", why: str) -> None:
        if st.idle != why:
            st.idle = why
            self.log(f"⏸  waiting: {why}")
            self.status("waiting", why)
        time.sleep(0.1)

    def overlap(self, st: "_TaskState") -> int:
        """Requests in flight allowed now: the setting only in a timed phase (an action in the last few seconds),
        and 1 when the spend nears the soft target."""
        if self.brain.max_inflight <= 1 or self.k.overlap <= 1:
            return 1
        if st.last_action is None or self.clock() - st.last_action > TIMED_WINDOW_S:
            return 1
        if self.brain.cloud and self.spend.per_hour() >= 0.8 * self.k.soft_per_hour:
            if not st.soft_said:
                st.soft_said = True
                self.log(f"💲 near the spend target (${self.k.soft_per_hour:.2f}/h): one request at a time")
            return 1
        return min(self.k.overlap, self.brain.max_inflight)

    def max_hz(self, st: "_TaskState", diff: FrameDiff) -> float:
        hz = self.k.max_hz
        if not self.k.gating and self.clock() - max(diff.last_change, st.started) > IDLE_AFTER_S:
            hz = min(hz, 1.0)
        if self.brain.cloud:
            rate = self.spend.per_hour()
            if rate >= self.k.soft_per_hour > 0:
                hz = min(hz, max(0.5, st.asked_rate() * self.k.soft_per_hour / rate))
                if not st.slow_said:
                    st.slow_said = True
                    self.log(f"💲 at the spend target (${self.k.soft_per_hour:.2f}/h): fewer requests")
        return hz

    def _may_ask(self, st: "_TaskState", diff: FrameDiff) -> bool:
        if st.idle:
            st.idle = ""
            self.status("acting", f"reactive model: {self.brain.name}")
        busy = self.brain.inflight()
        n = self.overlap(st)
        if busy >= n:
            return False
        now = self.clock()
        gap = 1.0 / max(self.max_hz(st, diff), 0.01)
        if busy and n > 1:
            gap = max(gap, st.latency() / n)  # stagger the requests in flight across one answer's time
        if now - st.last_ask < gap:
            return False
        if self.k.gating and not st.changed_since_ask and not st.new_result and now - st.last_ask < GATING_HEARTBEAT_S:
            return False  # nothing changed: asked again only now and then, so a wrong "wait" is not final
        return True

    def _private_ok(self, st: "_TaskState", elements) -> bool:
        """A cloud brain is sent a frame only with the window's password fields known: a fresh read of the window.
        (macOS's secure input is not a test: Terminal's Secure Keyboard Entry keeps it on with no password field in
        this window.)"""
        why = ""
        if elements is None or not elements.fresh():
            why = "cannot read the window to black out password fields"
        if why:
            if st.private != why:
                st.private = why
                self.log(f"🔒 not sending this window to {self.brain.provider}: {why}")
            time.sleep(0.05)
            return False
        st.private = ""
        return True

    def _observation(self, st, shot: Shot, diff: FrameDiff, masked, elements) -> Observation:
        rect = None
        if self.brain.view == "region":
            roi = diff.region(shot)
            rect = pad(roi, 12.0, shot) if roi is not None else None
        px = self.brain.px if rect is not None or self.brain.view != "region" else max(self.brain.px, 256)
        img, geo = view_of(shot, rect, px, masked)
        st.frame_no += 1
        frame = Frame(st.frame_no, img, geo, shot.ts, shot.wall, st.changed_since_ask, rect is not None)
        with self._guidance_lock:
            guidance, version = self.guidance, self.guidance_version
        st.new_result = False
        els = elements.latest() if elements is not None and getattr(self.brain, "wants_elements", False) else None
        return Observation(st.goal, guidance, version, list(st.results[-self.k.results:]) if self.k.results else [],
                           frame, els, sent=self.clock(), run=st.run, fp=diff._prev)

    def _drain(self, st, pid, app, elements, on_propose_done, final: bool = False) -> None:
        deadline = self.clock() + (2.0 if final else 0.0)
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                if final and self.brain.inflight() and self.clock() < deadline:
                    time.sleep(0.01)
                    continue
                return
            self._handle(st, event, pid, app, elements, on_propose_done, final)

    def _clear_events(self) -> None:
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                return
            if self.brain.cloud and event.usage is not None:
                self.spend.charge(event.usage)  # a call of an earlier run is still paid for

    def _handle(self, st, event: BrainEvent, pid, app, elements, on_propose_done, final: bool) -> None:
        cost = self.spend.charge(event.usage) if self.brain.cloud else 0.0
        frame = event.obs.frame
        if event.obs.run != st.run:  # a reply to an earlier (stopped, paused or replaced) run: never acted on
            st.dropped_run += 1
            st.drops["other run"] = st.drops.get("other run", 0) + 1
            return
        if event.kind == "usage":  # the metered end of a call whose answer came earlier
            mine = next((e for e in reversed(self.trace[-20:]) if e.get("sent") == event.obs.sent), None)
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
        if event.first_token is not None:
            st.latencies.append(event.decided - event.obs.sent)
            del st.latencies[:-200]
        if event.error:
            st.errors += 1
            if st.errors in (1, 10) or st.errors % 100 == 0:
                self.log(f"❌ {self.brain.provider} reactive model failed: {event.error[:160]}")
            return
        why = self._too_late(st, event) if not final else "stopping"
        if event.first_token is not None:  # measured after the check: a reply never stretches its own limit
            self.decisions.append(event.decided - event.obs.sent)
        if why:
            entry["dropped"] = why
            st.drops[why] = st.drops.get(why, 0) + 1
            st.dropped += why == "stale"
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
        if st.cursor_gone or self._cursor_back(st):  # input of yours since a click with your cursor: no more
            entry["dropped"] = "cursor"
            return
        self._act(st, a, event, entry, pid, app, elements)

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

    def _act(self, st, a: Action, event: BrainEvent, entry: dict, pid: int, app: str, elements) -> None:
        read = (elements.latest_read() if elements is not None else None) or Read(app=app, elements=[], pid=pid)
        frame = event.obs.frame
        kind = "click_at" if a.kind == "click" and a.element is None else a.kind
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
            acting = self.clock()
            outcome = self.runner.run(a, read)
            entry["acting"], entry["acted"] = acting, self.clock()
        if outcome.startswith("not done"):
            entry["outcome"] = outcome
            self.runner.detail(f"▶ {a.describe()} (reactive model, frame {frame.id if frame else '?'}) → {outcome}")
            self.record({"event": "action", "said": _said(a, self.k.key), "action": a.to_dict(), "outcome": outcome,
                         "brain": self.brain.name, "cloud": self.brain.cloud, "raw": event.raw})
            return
        entry.setdefault("acted", self.clock())
        entry["outcome"] = outcome
        st.acted_at = entry["acted"]
        st.settling = True
        st.last_action = st.acted_at
        st.actions += 1
        cloud = "☁ " if self.brain.cloud else ""
        said = _said(a, self.k.key)
        self.runner.detail(f"▶ {cloud}{a.describe()} (reactive model, frame {frame.id if frame else '?'}) → {outcome}")
        timing = _split(entry)
        self.record({"event": "action", "said": f"{cloud}{said}", "action": a.to_dict(), "outcome": outcome,
                     "brain": self.brain.name, "cloud": self.brain.cloud, "timing": timing, "raw": event.raw})
        self._result(st, f"{said}: {outcome}")

    def _result(self, st, line: str) -> None:
        st.results.append(line)
        del st.results[:-10]
        st.new_result = True

    def _not_key_window(self, st, pid: int) -> str:
        """A posted key goes to the app's focused window, which may not be the one being watched (two Chrome
        windows): why not to press it now, or "". Said once per run."""
        want = _window_name(st.title)
        if not want:  # an unknown target never gets keys
            why = "I do not know which window I am working in, so no key is sent"
            if st.key_refused != why:
                st.key_refused = why
                self.log(f"⌨️  not pressing: {why}")
            return why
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
        """A click with no element to press (a canvas, a game): only with the real-cursor switch on, said once, and
        given back the moment you move the mouse or press a key (it never takes it again until you say resume)."""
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
                self.status("waiting", "for you to stop using the mouse")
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
        self.notify({"event": "reactive", "stage": "running", **self.badge()})

    def badge(self) -> dict:
        b = {"brain": self.brain.name, "provider": self.brain.provider, "cloud": self.brain.cloud}
        if self.brain.cloud:
            b.update(cost=round(self.spend.total, 4), per_hour=round(self.spend.per_hour(), 3))
        return b

    def _summary(self, st, reason: str, diff: FrameDiff) -> None:
        elapsed = max(self.clock() - st.started, 1e-6)
        lat = sorted(st.latencies)
        rec = {"event": "reactive", "stage": "end", "reason": reason, "seconds": round(elapsed, 2),
               "frames": st.frames, "frames_changed": diff.changes, "asked": st.asked, "answered": st.answered,
               "actions": st.actions, "dropped_stale": st.dropped, "dropped": dict(st.drops),
               "dropped_other_run": st.dropped_run, "max_age": round(self.max_age(), 3),
               "invalid": st.invalid, "errors": st.errors,
               "frames_per_s": round(st.frames / elapsed, 2), "answered_per_s": round(st.answered / elapsed, 2),
               "latency_p50": _pct(lat, 0.5), "latency_p90": _pct(lat, 0.9), **self.badge()}
        if self.brain.cloud:
            rec.update(cost=round(self.spend.total, 6), calls=self.spend.calls, tokens_in=self.spend.tokens_in,
                       tokens_out=self.spend.tokens_out)
        self.record(rec)
        if reason == "budget":
            self.log(f"⏸  Paused: the reactive model reached its limit of ${self.k.budget_per_hour:.2f} an hour "
                     f"(${self.spend.last_hour():.2f} in the last hour). Say resume to carry on.")


@dataclass
class _TaskState:
    goal: str
    pid: int
    app: str
    started: float
    last_shot: float = 0.0
    last_ask: float = -1e9
    last_action: float | None = None
    acted_at: float | None = None
    frames: int = 0
    frame_no: int = 0
    asked: int = 0
    answered: int = 0
    actions: int = 0
    dropped: int = 0
    errors: int = 0
    changed_since_ask: bool = True
    new_result: bool = False
    results: list = field(default_factory=list)
    latencies: list = field(default_factory=list)
    idle: str = ""
    private: str = ""
    soft_said: bool = False
    slow_said: bool = False
    done: bool = False
    settling: bool = False
    cursor_at: float | None = None
    cursor_gone: bool = False
    cursor_waiting: bool = False
    panel_at: float = -1e9
    run: int = 0
    title: str = ""
    tools: frozenset | None = None   # the action kinds its prompt offered (None: not limited)
    handled_ts: float = -1e9         # capture time of the newest frame whose reply was handled
    drops: dict = field(default_factory=dict)   # replies not acted on, by reason
    dropped_run: int = 0
    diff: object = None
    invalid: int = 0
    key_refused: str = ""

    def latency(self) -> float:
        recent = self.latencies[-10:]
        return sorted(recent)[len(recent) // 2] if recent else 0.5

    def asked_rate(self) -> float:
        return 1.0 / max(self.latency(), 0.05)


class _Elements:
    """The window read now and then on a thread of its own: password fields to black out, numbered elements."""

    def __init__(self, read, pid: int, clock):
        self._read, self.pid, self.clock = read, pid, clock
        self._latest: Read | None = None
        self._at = -1e9
        self._stop = threading.Event()
        self._ready = threading.Event()
        threading.Thread(target=self._loop, name="reactive-read", daemon=True).start()
        self._ready.wait(1.5)  # the first frame a cloud brain is sent waits for the first read

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                obs = self._read(self.pid)
                self._latest, self._at = obs, self.clock()
            except Exception:  # noqa: BLE001 - no read: a cloud brain is sent nothing until one works
                pass
            self._ready.set()
            self._stop.wait(ELEMENTS_EVERY_S)

    def fresh(self) -> bool:
        return self._latest is not None and self.clock() - self._at <= ELEMENTS_FRESH_S

    def masked(self) -> list[Element]:
        return [e for e in (self._latest.elements if self._latest else []) if e.masked]

    def latest(self) -> list[Element] | None:
        return list(self._latest.elements) if self._latest else None

    def latest_read(self) -> Read | None:
        r = self._latest
        return None if r is None else Read(app=r.app, elements=list(r.elements), pid=r.pid, hidden=list(r.hidden))

    def stop(self) -> None:
        self._stop.set()


def _window_name(title: str | None) -> str:
    """A window's own name: "Page - Google Chrome" (Accessibility) and "Page" (Quartz) are the same window."""
    return (title or "").rsplit(" - ", 1)[0].strip()


def _focused_title(pid: int) -> str | None:
    """The title of the app's focused window (where a posted key goes), None if it has none or cannot be read."""
    from ApplicationServices import AXUIElementCreateApplication

    from wingman.perception import _ax

    window = _ax(AXUIElementCreateApplication(pid), "AXFocusedWindow")
    return None if window is None else str(_ax(window, "AXTitle") or "")


def _said(a: Action, key: str) -> str:
    if a.kind == "key":
        return f"Pressed {a.keys or key}"
    if a.kind == "click" and a.element is not None:
        return f"Clicked element {a.element}"
    if a.kind in ("click", "click_at") and a.x is not None:
        return f"Clicked at ({a.x:.0f}, {a.y:.0f})"
    return a.describe()


def _split(e: dict) -> dict:
    """Where one action's time went, in ms from the capture: request start, first token, decision, action."""
    t0 = e.get("captured")
    if t0 is None:
        return {}
    out = {}
    for k in ("sent", "first_token", "decided", "acting", "acted"):
        if e.get(k) is not None:
            out[f"{k}_ms"] = round((e[k] - t0) * 1000, 1)
    out["captured_wall"] = e.get("wall")
    return out


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    return round(xs[min(len(xs) - 1, int(p * len(xs)))] * 1000, 1)


# ---------------------------------------------------------------------------------------------- the session

def reactive_session_class():
    """LiveSession with its pass replaced by the engine (`--brain fast`). The session keeps everything around the
    pass: the panel, the run folder, the target window, stop / pause / resume, Esc Esc."""
    from wingman.live.session import LiveSession

    class ReactiveSession(LiveSession):
        engine: Engine | None = None
        pin_target: int | None = None   # a caller that knows the window's process (the bench) pins it
        _goal = ""

        def aim(self) -> None:
            if self.pin_target is not None:
                self.target_pid = self.pin_target
            else:
                super().aim()

        def _new_instruction(self, text: str) -> None:
            was_active = self.task_active
            super()._new_instruction(text)
            if self.pin_target is not None:
                self.target_pid = self.pin_target
            if not was_active:
                self._goal = text

        def _work(self) -> None:
            if self.demo.active or self.control.paused.is_set():
                return super()._work()
            if not (self._want_full and self.task_active):
                return
            self._want_full = False
            self.cancel.clear()
            if self._refusal:  # the request named a window that is not open: never act elsewhere
                said, self._refusal = self._refusal, ""
                self.log(f"💬 {said}")
                self._end_task(f"🛑 {said}", speak=False)
                return
            if self.engine is None or self.target_pid is None:
                self._end_task("🛑 " + ("no reactive model is set up" if self.engine is None else "no window to work in"))
                return
            from wingman.perception import app_name_for

            self.engine.cursor_revoked = False  # you said resume (or asked again): the cursor may be used again
            self.engine.status = self._status
            try:
                why = self.engine.run(self._goal, self.target_pid, app=app_name_for(self.target_pid) or "",
                                      title=self.target_title,
                                      should_stop=lambda: "new input" if self.cancel.is_set() else "")
            except Exception as e:  # noqa: BLE001 - a brain that cannot start ends the task with the reason
                self._end_task(f"🛑 the reactive model could not start: {e}")
                return
            self._after_engine(why)

        def _after_engine(self, why: str) -> None:
            if why in ("paused", "new input", "stopped"):
                return  # the session's own handling of the pause, the new instruction or Esc Esc follows
            if why in ("budget", "cursor"):
                self.control.paused.set()  # paused with one plain line (already logged); resume carries on
                self._paused_announced = True
                self._status("paused", "the reactive model's spend limit" if why == "budget" else "you took the cursor back")
                return
            if why == "done":
                self._end_task("✅ done (proposed by the reactive model)")
            else:
                self._end_task(f"🛑 stopped: {why}")

    return ReactiveSession


def attach_engine(session, settings, brain=None) -> Engine:
    """Give a ReactiveSession its engine: the reactive model Settings name, the session's runner (all its guards), its input
    watcher, log, run log and panel, and its window reader for password fields."""
    if brain is None:
        from wingman.live.reactive import make_reactive_model

        brain = make_reactive_model(settings)
    engine = Engine(brain, session.runner, session.control, Knobs.of(settings), log=session.log,
                    record=session.record_event, notify=session._notify, status=session._status,
                    read=lambda pid: session.observer.observe(vision=False, pid=pid))
    session.engine = engine
    session.log(f"⚡ Reactive model (fast): {brain.name} ({'cloud · ' + brain.provider if brain.cloud else 'local'})")
    return engine
