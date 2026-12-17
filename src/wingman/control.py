"""You stay in control: a system-wide input watcher.

- Press Esc twice within a second -> kill the run, wherever focus is.
- Move the mouse, click, scroll or type yourself -> pause the run, so you can take over or redirect it.

Input the agent posts carries WINGMAN_TAG and is ignored. Needs Input Monitoring (or Accessibility) permission
for the terminal app; without it the watcher is off and Ctrl+C in the terminal is the only stop.
"""

from __future__ import annotations

import threading
import time

from wingman.executor import WINGMAN_TAG

ESC_KEYCODE = 53
RIGHT_OPTION_KEYCODE = 61  # hold to talk
NX_DEVICERALTKEYMASK = 0x40  # right Option specifically (the generic Option flag stays set if left is also held)
DOUBLE_ESC_WINDOW = 1.0
TAKEOVER_PIXELS = 25


class Control:
    def __init__(self, moves_pause: bool = True) -> None:
        """moves_pause=False (live mode): moving the mouse only pauses while actions are being executed
        (`executing` is set); otherwise it is just noted, and the session waits for the mouse to be still
        before acting. Clicks, scrolls and keypresses always pause."""
        self.killed = threading.Event()
        self.paused = threading.Event()
        self.executing = threading.Event()
        self.dialog_open = threading.Event()  # one of Wingman's own dialogs: clicking it is not a takeover
        # Set by the panel: True when the pointer is over Wingman's own panel or the panel has keyboard focus.
        # Input there is you using Wingman, not taking over the computer.
        self.ui_owns = lambda pos=None: False
        self.on_talk_key = lambda down: None  # right Option pressed (True) / released (False)
        self._talk_key_down = False
        self.moves_pause = moves_pause
        self.last_user_move = 0.0
        self.tap_ok = False
        self._acting_until = 0.0
        self._last_esc = 0.0
        self._moved = 0.0
        self._last_pos: tuple[float, float] | None = None
        self._loop = None
        self._ready = threading.Event()
        self._tap = None

    # agent side
    def user_idle_for(self) -> float:
        return time.monotonic() - self.last_user_move

    def wait_user_idle(self, quiet: float = 0.6, timeout: float = 3.0) -> bool:
        """Block until the user's mouse has been still for `quiet` seconds. False if it never was."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.user_idle_for() >= quiet:
                return True
            if self.killed.is_set() or self.paused.is_set():
                return False
            time.sleep(0.05)
        return False

    def confirm_via(self, ask):
        """Wrap a confirmation function so that answering its dialog does not count as taking over."""
        def confirm(description: str, reason: str) -> bool:
            self.dialog_open.set()
            try:
                return ask(description, reason)
            finally:
                self.mark_acting(0.3)
                self.dialog_open.clear()
        return confirm

    def mark_acting(self, seconds: float) -> None:
        self._acting_until = max(self._acting_until, time.monotonic() + seconds)

    def reset(self) -> None:
        self.killed.clear()
        self.paused.clear()
        self._moved = 0.0
        self._last_pos = None

    # watcher
    def start(self) -> bool:
        t = threading.Thread(target=self._run, name="wingman-input-watch", daemon=True)
        t.start()
        self._ready.wait(3)
        return self.tap_ok

    def stop(self) -> None:
        if self._loop is not None:
            import Quartz

            Quartz.CFRunLoopStop(self._loop)

    def _run(self) -> None:
        import Quartz

        types = [Quartz.kCGEventKeyDown, Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown,
                 Quartz.kCGEventRightMouseDown, Quartz.kCGEventScrollWheel, Quartz.kCGEventLeftMouseDragged,
                 Quartz.kCGEventFlagsChanged]
        mask = 0
        for t in types:
            mask |= 1 << t
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionListenOnly, mask, self._callback, None)
        if not tap:
            self.tap_ok = False
            self._ready.set()
            return
        self._tap = tap
        src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        self._loop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(self._loop, src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        self.tap_ok = True
        self._ready.set()
        Quartz.CFRunLoopRun()

    def _callback(self, proxy, etype, event, refcon):
        import Quartz

        if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            if self._tap is not None:
                Quartz.CGEventTapEnable(self._tap, True)
            return event
        try:
            tagged = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData) == WINGMAN_TAG
            if etype == Quartz.kCGEventFlagsChanged:
                code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                alt = bool(Quartz.CGEventGetFlags(event) & NX_DEVICERALTKEYMASK)
                self.on_flags(code, alt, tagged)
            elif etype == Quartz.kCGEventKeyDown:
                code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                self.on_key(code, tagged)
            else:
                loc = Quartz.CGEventGetLocation(event)
                self.on_pointer(etype == Quartz.kCGEventMouseMoved, (loc.x, loc.y), tagged)
        except Exception:  # noqa: BLE001 - never let an exception kill the tap thread
            pass
        return event

    # decision logic, kept free of Quartz so it can be tested
    def on_flags(self, keycode: int, alt_down: bool, tagged: bool) -> None:
        if tagged or keycode != RIGHT_OPTION_KEYCODE or alt_down == self._talk_key_down:
            return
        self._talk_key_down = alt_down
        self.on_talk_key(alt_down)

    def on_key(self, keycode: int, tagged: bool) -> None:
        if tagged or self.dialog_open.is_set():
            return
        now = time.monotonic()
        if keycode == ESC_KEYCODE:
            if now - self._last_esc <= DOUBLE_ESC_WINDOW:
                self.killed.set()
            self._last_esc = now
            return
        if now > self._acting_until and not self.ui_owns(None):
            self.paused.set()

    def on_pointer(self, is_move: bool, pos: tuple[float, float], tagged: bool) -> None:
        if tagged or self.dialog_open.is_set() or time.monotonic() <= self._acting_until or self.ui_owns(pos):
            self._last_pos = pos
            return
        if not is_move:
            self.paused.set()
            return
        self.last_user_move = time.monotonic()
        if not self.moves_pause and not self.executing.is_set():
            self._last_pos = pos
            return
        if self._last_pos is not None:
            self._moved += abs(pos[0] - self._last_pos[0]) + abs(pos[1] - self._last_pos[1])
            if self._moved >= TAKEOVER_PIXELS:
                self.paused.set()
                self._moved = 0.0
        self._last_pos = pos
