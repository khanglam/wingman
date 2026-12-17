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
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable

import numpy as np

from wingman.actions import Action
from wingman.config import Settings
from wingman.control import Control
from wingman.live.protocol import EARLY_SAFE_KINDS, SCREEN_REPLACING_KINDS, Heard, LiveContext, Say, lines, live_system_prompt, parse_line
from wingman.live.screen_stream import ScreenStream
from wingman.perception import Geometry, Observation, draw_marks, resize_to_width
from wingman.runner import ActionRunner

MAX_PENDING_AUDIO_S = 30.0


class LiveSession:
    def __init__(self, settings: Settings, brain, screen: ScreenStream, observer, runner: ActionRunner,
                 control: Control, log: Callable[[str], None] = print, say: Callable[[str], None] | None = None,
                 run_log=None, clock: Callable[[], float] = time.monotonic,
                 on_status: Callable[[str, str], None] | None = None):
        self.s = settings
        self.brain = brain
        self.screen = screen
        self.observer = observer
        self.runner = runner
        self.control = control
        self.log = log
        self.say = say or (lambda text: None)
        self.run_log = run_log
        self.clock = clock
        self.on_status = on_status or (lambda state, detail: None)

        self.events: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.requests: list[str] = []
        self.recent: list[str] = []
        self.pending_audio: list[np.ndarray] = []
        self.partial_audio: np.ndarray | None = None
        self.typed: list[str] = []
        self.task_active = False
        self.steps = 0
        self._want_full = False
        self._want_early = False
        self._paused_announced = False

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
        """The panel's stop button: same as Esc Esc."""
        self.cancel.set()
        self.control.killed.set()

    def resume(self) -> None:
        """Carry on with the current request after a takeover pause."""
        self.events.put(("resume", None))

    # ------------------------------------------------------------------ main loop (one thread)

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            self.tick(0.1)

    def tick(self, timeout: float = 0.1) -> None:
        self._take_events(timeout)
        if self.control.killed.is_set():
            self.control.reset()
            self._end_task("stopped: you pressed Esc twice")
            return
        if self.control.paused.is_set():
            if self.task_active and not self._paused_announced:
                self.log("⏸  paused: you took over. Talk or type to redirect, or press resume.")
                self._status("paused", "you took over")
                self._paused_announced = True
            return
        if self._want_full:
            self._want_full = self._want_early = False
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
                if not self.brain.hears_audio:
                    self.log(f"🙉 {self.brain.profile.name} can't hear; type instead, or use an audio brain")
                    continue
                self.pending_audio.append(payload)
                self._new_instruction()
            elif kind == "text":
                self.typed.append(payload)
                self.log(f"⌨️  {payload}")
                self._new_instruction()
            elif kind == "brain":
                self.brain = payload
                self.log(f"🔁 brain: {payload.profile.name}")
                self._status("idle", "")
            elif kind == "resume":
                self.control.reset()
                self._paused_announced = False
                if self.task_active:
                    self.log("▶️  resuming")
                    self._want_full = True

    def _new_instruction(self) -> None:
        self.control.reset()  # a new instruction resumes from a takeover pause
        self._paused_announced = False
        self.task_active = True
        self.steps = 0
        self._want_full = True

    # ------------------------------------------------------------------ one pass

    def _pass(self, early: bool) -> None:
        self.cancel.clear()
        self._status("thinking", "getting a head start while you talk" if early else "")
        frame = self.screen.latest()
        obs, image = self._observe(frame)
        audio = self._audio_for_pass(early)
        ctx = LiveContext(
            requests=list(self.requests), recent=list(self.recent), app=obs.app,
            elements=[e.line() for e in obs.elements[: self.s.max_elements]],
            new_speech_text="; ".join(self.typed) if self.typed else None,
            new_speech_audio=audio is not None,
            speech_in_progress=early,
            screen_size=(obs.geometry.image_w, obs.geometry.image_h) if obs.geometry else None,
        )
        profile = self.brain.profile
        system = live_system_prompt(image is not None, self.brain.hears_audio, profile.coord_scale,
                                    self.s.live_max_batch)

        started = self.clock()
        first_line_at = None
        executed, heard, done = 0, False, False
        last_action_at = started
        raw: list[str] = []
        try:
            for line in lines(self.brain.stream(system, ctx.render(), image, audio, self.cancel)):
                if first_line_at is None:
                    first_line_at = self.clock() - started
                raw.append(line)
                if self._interrupted():
                    self.log(f"⏹  stopped mid-thought: {self._interrupt_reason()}")
                    break
                item = parse_line(line)
                if isinstance(item, Heard):
                    heard = True
                    if not early and item.text:
                        self.requests.append(item.text)
                        self.log(f"🗣  {item.text}")
                elif isinstance(item, Say):
                    self.log(f"💬 {item.text}")
                    self.say(item.text)
                elif isinstance(item, Action):
                    if early and item.kind not in EARLY_SAFE_KINDS:
                        break  # wait for the user to finish before doing anything that matters
                    if item.kind == "done":
                        done = True
                        self._end_task(("✅ " if item.success else "🛑 ") + (item.summary or "done"))
                        break
                    if item.kind == "ask_user":
                        self.log(f"💬 {item.question}")
                        self.say(item.question or "")
                        break
                    if executed >= self.s.live_max_batch:
                        break
                    if not self.control.wait_user_idle():
                        self.control.paused.set()  # you kept moving the mouse: treat it as taking over
                        break
                    at = self.clock() - started
                    self._status("acting", item.describe())
                    self.control.executing.set()
                    try:
                        outcome = self.runner.run(item, obs, profile.coord_scale)
                    finally:
                        self.control.executing.clear()
                    executed += 1
                    last_action_at = self.clock()
                    self.recent.append(f"[{obs.app}] {item.describe()} -> {outcome}")
                    self.log(f"  ▶ {item.describe()}  ({at:.1f}s)" + ("" if outcome == "ok" else f"  → {outcome}"))
                    if item.kind in SCREEN_REPLACING_KINDS:
                        break  # the rest of the batch was planned against a screen that is now gone
        except Exception as e:  # noqa: BLE001 - a failed pass must not kill the session
            self.log(f"❌ brain error: {e}")
            self._status("error", str(e))
            self.task_active = False
            return
        finally:
            self._record(early, started, first_line_at, executed, heard, done, raw)

        self._consume_inputs(early, heard)
        if early:
            self._status("listening", "")
            return
        if done or self._interrupted():
            return
        self.steps += 1
        if executed == 0:
            self.task_active = False  # the brain had nothing to do: go idle until you speak again
            self._status("idle", "")
            return
        if self.steps >= self.s.live_max_steps:
            self._end_task(f"🛑 stopped after {self.steps} passes without finishing")
            return
        self._status("watching", "checking the result")
        self.screen.wait_settled(after=last_action_at, timeout=1.5)
        self._want_full = self.task_active

    def _observe(self, frame) -> tuple[Observation, object]:
        obs = self.observer.observe(vision=False)  # app, pid and UI elements; the frame comes from the stream
        if frame is None or not self.brain.profile.vision:
            return obs, None
        img = resize_to_width(frame.image, self.s.live_screenshot_width)
        obs.geometry = Geometry(img.width, img.height, frame.points_w, frame.points_h)
        return obs, draw_marks(img, obs.elements, obs.geometry)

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
        try:
            self.on_status(state, detail)
        except Exception:  # noqa: BLE001 - a UI hiccup must not stop the agent
            pass

    def _end_task(self, message: str) -> None:
        if self.task_active or message.startswith("stopped"):
            self.log(message)
            self._status("done" if message.startswith("✅") else "stopped", message.lstrip("✅🛑 "))
        self.task_active = False
        self._want_full = self._want_early = False
        self.pending_audio, self.partial_audio, self.typed = [], None, []

    def _interrupt_reason(self) -> str:
        if self.control.killed.is_set():
            return "Esc Esc"
        if self.control.paused.is_set():
            return "you clicked or typed (taking over)"
        return "you started speaking"

    def _record(self, early, started, first_line_at, executed, heard, done, raw) -> None:
        if self.run_log:
            self.run_log.write({"event": "pass", "early": early, "total_s": round(self.clock() - started, 3),
                                "first_line_s": None if first_line_at is None else round(first_line_at, 3),
                                "executed": executed, "heard": heard, "done": done, "raw": raw})
