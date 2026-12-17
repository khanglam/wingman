"""You stay in control: a system-wide input watcher.

- Press Esc twice within a second -> kill the run, wherever focus is.
- Move the mouse, click, scroll or type yourself -> pause the run, so you can take over or redirect it.
- Hold the talk key (right Option by default; any key, modifier or extra mouse button) -> push to talk.
  Its presses are swallowed so they don't also reach the app underneath.

Input the agent posts carries WINGMAN_TAG and is ignored. Needs Input Monitoring (or Accessibility) permission
for the terminal app; without it the watcher is off and Ctrl+C in the terminal is the only stop.
"""

from __future__ import annotations

import threading
import time

from wingman.executor import WINGMAN_TAG
from wingman.talkkey import MODIFIER_MASKS, PRESETS, TalkKey

ESC_KEYCODE = 53
DOUBLE_ESC_WINDOW = 1.0
TAKEOVER_PIXELS = 25


class Control:
    def __init__(self, moves_pause: bool = True, takeover_pauses: bool = True) -> None:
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
        self.talk_key: TalkKey = PRESETS["right_option"]
        self.on_talk_key = lambda down: None  # talk key pressed (True) / released (False)
        self._talk_key_down = False
        self._capture = None  # set by record_talk_key(): the next key / modifier / extra button becomes the talk key
        self.moves_pause = moves_pause
        # Live mode works on its own target app through Accessibility, so your typing and clicking elsewhere
        # don't need to stop it (takeover_pauses=False). Esc Esc and the stop button always do.
        self.takeover_pauses = takeover_pauses
        self.last_user_move = 0.0
        self.last_user_input = 0.0  # any input of yours: keys, clicks, mouse moves
        self._guard_until = 0.0  # while the agent uses your cursor/keyboard, your input pauses it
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

    def user_quiet_for(self) -> float:
        """Seconds since you last typed, clicked or moved the mouse."""
        return time.monotonic() - self.last_user_input

    def guard_foreground(self, seconds: float) -> None:
        """The agent is using (or about to use) the foreground lane: for `seconds`, your input counts as taking
        over and pauses it, even in live mode where your input elsewhere is otherwise ignored."""
        self._guard_until = max(self._guard_until, time.monotonic() + seconds)

    def guarding(self) -> bool:
        return time.monotonic() < self._guard_until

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

    def record_talk_key(self, done) -> None:
        """The next key, modifier or extra mouse button you press is passed to done(TalkKey). Esc cancels (None)."""
        self._capture = done

    def set_talk_key(self, key: TalkKey) -> None:
        if self._talk_key_down:
            self._talk_key_down = False
            self.on_talk_key(False)
        self.talk_key = key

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

        types = [Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp, Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown,
                 Quartz.kCGEventRightMouseDown, Quartz.kCGEventScrollWheel, Quartz.kCGEventLeftMouseDragged,
                 Quartz.kCGEventFlagsChanged, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp]
        mask = 0
        for t in types:
            mask |= 1 << t
        # An active tap can swallow the talk key; fall back to listening only if macOS refuses one.
        tap = None
        for option in (Quartz.kCGEventTapOptionDefault, Quartz.kCGEventTapOptionListenOnly):
            tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap, option, mask,
                                          self._callback, None)
            if tap:
                break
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
        swallow = False
        try:
            field = Quartz.CGEventGetIntegerValueField
            tagged = field(event, Quartz.kCGEventSourceUserData) == WINGMAN_TAG
            if etype == Quartz.kCGEventFlagsChanged:
                swallow = self.on_flags(field(event, Quartz.kCGKeyboardEventKeycode), Quartz.CGEventGetFlags(event),
                                        tagged)
            elif etype == Quartz.kCGEventKeyDown:
                swallow = self.on_key_down(field(event, Quartz.kCGKeyboardEventKeycode),
                                           bool(field(event, Quartz.kCGKeyboardEventAutorepeat)), tagged)
            elif etype == Quartz.kCGEventKeyUp:
                swallow = self.on_key_up(field(event, Quartz.kCGKeyboardEventKeycode), tagged)
            elif etype in (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp):
                loc = Quartz.CGEventGetLocation(event)
                swallow = self.on_mouse_button(field(event, Quartz.kCGMouseEventButtonNumber),
                                               etype == Quartz.kCGEventOtherMouseDown, (loc.x, loc.y), tagged)
            else:
                loc = Quartz.CGEventGetLocation(event)
                self.on_pointer(etype == Quartz.kCGEventMouseMoved, (loc.x, loc.y), tagged)
        except Exception:  # noqa: BLE001 - never let an exception kill the tap thread
            pass
        return None if swallow else event

    # decision logic, kept free of Quartz so it can be tested
    def _talk(self, down: bool) -> bool:
        if down != self._talk_key_down:
            self._talk_key_down = down
            self.on_talk_key(down)
        return True

    def _captured(self, key: TalkKey | None) -> bool:
        done, self._capture = self._capture, None
        done(key)
        return True

    def on_flags(self, keycode: int, flags: int, tagged: bool) -> bool:
        """Modifier pressed/released. Returns True to swallow the event."""
        mask = MODIFIER_MASKS.get(keycode)
        if tagged or mask is None:
            return False
        pressed = bool(flags & mask)
        if self._capture and pressed:
            return self._captured(TalkKey("modifier", keycode)) and False  # modifiers are never swallowed
        if self.talk_key.kind == "modifier" and keycode == self.talk_key.code:
            self._talk(pressed)
        return False

    def on_key_down(self, keycode: int, repeat: bool, tagged: bool) -> bool:
        if tagged:
            return False
        if self._capture:
            return self._captured(None if keycode == ESC_KEYCODE else TalkKey("key", keycode))
        if self.talk_key.kind == "key" and keycode == self.talk_key.code:
            return repeat or self._talk(True)
        self.on_key(keycode, tagged)
        return False

    def on_key_up(self, keycode: int, tagged: bool) -> bool:
        if not tagged and self.talk_key.kind == "key" and keycode == self.talk_key.code:
            return self._talk(False)
        return False

    def on_mouse_button(self, button: int, down: bool, pos: tuple[float, float], tagged: bool) -> bool:
        if tagged:
            return False
        if self._capture and down:
            return self._captured(TalkKey("mouse", button))
        if self.talk_key.kind == "mouse" and button == self.talk_key.code:
            return self._talk(down)
        if down:
            self.on_pointer(False, pos, tagged)
        return False

    def on_key(self, keycode: int, tagged: bool) -> None:
        if tagged or self.dialog_open.is_set():
            return
        now = time.monotonic()
        self.last_user_input = now
        if keycode == ESC_KEYCODE:
            if now - self._last_esc <= DOUBLE_ESC_WINDOW:
                self.killed.set()
            self._last_esc = now
            return
        if (self.takeover_pauses or self.guarding()) and now > self._acting_until and not self.ui_owns(None):
            self.paused.set()

    def on_pointer(self, is_move: bool, pos: tuple[float, float], tagged: bool) -> None:
        now = time.monotonic()
        if tagged or self.dialog_open.is_set() or now <= self._acting_until or self.ui_owns(pos):
            self._last_pos = pos
            return
        self.last_user_input = now
        guarding = self.guarding()
        if not self.takeover_pauses and not guarding:
            if is_move:
                self.last_user_move = now
            return
        if not is_move:
            self.paused.set()
            return
        self.last_user_move = now
        if not guarding and not self.moves_pause and not self.executing.is_set():
            self._last_pos = pos
            return
        if self._last_pos is not None:
            self._moved += abs(pos[0] - self._last_pos[0]) + abs(pos[1] - self._last_pos[1])
            if self._moved >= TAKEOVER_PIXELS:
                self.paused.set()
                self._moved = 0.0
        self._last_pos = pos
