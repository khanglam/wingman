"""You stay in control: a system-wide input watcher.

- Press Esc twice within a second -> kill the run, wherever focus is.
- Move the mouse, click, scroll or type yourself -> pause the run, so you can take over or redirect it.
- Hold the talk key (right Option by default; any key, modifier or extra mouse button) -> push to talk.
  Its presses are swallowed so they don't also reach the app underneath.
- While you show Wingman how to do something (live/demonstration.py), your clicks, keys and scrolls outside its own
  panel are handed to `observe`; at any other time nothing you do is recorded.

Input the agent posts carries WINGMAN_TAG and is ignored; so is an untagged pointer event that Wingman's own input
set off (a mouse-moved at the very point where Wingman put the pointer, in the moment it acts). Anything else is
you, also during a Wingman click: your moves, clicks, scrolls and trackpad gestures. Needs Input Monitoring (or Accessibility) permission
for the terminal app; without it the watcher is off (tap_ok False): Esc Esc does nothing anywhere, Ctrl+C in the
terminal is the only stop, and nothing uses your real cursor or keyboard (unobserved; lanes.Driver.watcher). When macOS switches the watcher off for a
moment (lost_at), what you did then was not seen.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from wingman.executor import KEYCODES, MODIFIER_FLAGS, WINGMAN_TAG
from wingman.talkkey import MODIFIER_MASKS, PRESETS, TalkKey

ESC_KEYCODE = 53
DOUBLE_ESC_WINDOW = 1.0
TAKEOVER_PIXELS = 25
DRAG_PT = 6  # the mouse moved this far with its button held: a drag, not a click's jitter
SAME_POINT_PT = 0.5  # an untagged pointer event this close to where the pointer already was did not move it
ANSWERED_S = 0.3  # after you answer one of Wingman's dialogs, your pointer is still on its way back: not a takeover
# Trackpad gestures, as event types the tap sees (NSEventType numbers; Quartz names none of them): rotate, begin and
# end gesture, gesture (pinch, swipe and smart zoom arrive as this on recent macOS), magnify, swipe, smart magnify,
# pressure (Force Touch)
GESTURE_TYPES = (18, 19, 20, 29, 30, 31, 32, 34)
COMMAND, CONTROL = MODIFIER_FLAGS["Command"], MODIFIER_FLAGS["Control"]
FN_KEYCODE = 63  # kVK_Function: Fn, and Globe on keyboards that have it
FN_MASK = MODIFIER_FLAGS["SecondaryFn"]
DOUBLE_FN_WINDOW = 1.0  # Fn pressed twice this close, nothing between: macOS's default dictation shortcut
# Why a real-cursor or real-keyboard action is not done when his input cannot be seen (Control.unobserved). The tap
# is made once, when Wingman starts: allowing Input Monitoring later takes a restart.
WATCHER_OFF = ("the input watcher is off (Input Monitoring is not allowed for this app, or macOS switched the watcher off "
               "and it did not come back), so I would not see you take over and Esc Esc would not stop me: I do not use "
               "your cursor or keyboard. Allow Input Monitoring for this app in System Settings, Privacy & Security, "
               "then restart Wingman")
# Said once at start when the input watcher cannot start (no Input Monitoring for the app running Wingman).
INPUT_MONITORING_OFF = ("Input Monitoring is off: Esc Esc{also} won't work, and your real cursor and keys are not used at "
                        "all (only clicks and keys that need no cursor). Allow it for this app in System Settings, "
                        "Privacy & Security, then restart Wingman.")
WATCHER_LOST = ("macOS switched the input watcher off for a moment, so I could not see whether you used the mouse or "
                "keyboard, and I did not go on")
NON_PRINTING = {KEYCODES[k] for k in ("return", "tab", "delete", "escape", "forwarddelete", "home", "end", "pageup",
                                      "pagedown", "left", "right", "down", "up", *(f"f{i}" for i in range(1, 13)))}


_SECURE_INPUT = None


def secure_input() -> bool:
    """macOS's secure event input is on: a password field (native or web) has the keyboard focus."""
    global _SECURE_INPUT
    if _SECURE_INPUT is None:
        import ctypes

        try:
            fn = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon").IsSecureEventInputEnabled
            fn.restype = ctypes.c_bool
            _SECURE_INPUT = fn
        except (OSError, AttributeError):
            _SECURE_INPUT = lambda: False  # noqa: E731
    return bool(_SECURE_INPUT())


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
        self.observe: Callable[[dict], None] | None = None  # set only while you show it how: your input, as dicts
        self._dragged = False  # the mouse button held down has moved DRAG_PT since it went down
        self._down_at: tuple[float, float] | None = None
        self._fn_at: float | None = None  # when you last pressed Fn with nothing since, while it watches you
        self.last_typed: float | None = None  # when you last pressed a printable key (time.monotonic), not in Wingman
        self.listen_only = False  # macOS gave a tap that only listens: keys still reach apps it cannot hold back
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
        self.lost_at = 0.0  # when macOS last switched the tap off for a moment (time.monotonic): input then unseen
        self._acting_until = 0.0
        self._answered_until = 0.0  # just after you answered one of Wingman's dialogs (confirm_via)
        self._ours: list[tuple[float, tuple[float, float]]] = []  # (until, point): where Wingman just put the pointer
        self._pointer_at: tuple[float, float] | None = None  # the pointer's last place, from every event seen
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

    def unobserved(self, since: float) -> str:
        """Why his input cannot be seen for an action that began at `since` (time.monotonic), "" if it can: the tap
        is not running (WATCHER_OFF), or macOS switched it off for a moment since then (WATCHER_LOST). Every use of
        the real cursor or keyboard asks this before it starts and before each event it posts (lanes.Driver)."""
        if not self.tap_ok:
            return WATCHER_OFF
        if self.lost_at > since:
            return WATCHER_LOST
        return ""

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
        """Wrap a confirmation function so that answering its dialog does not count as taking over. Its answer is
        passed on as it is (None: no answer in time)."""
        def confirm(description: str, reason: str) -> bool | None:
            self.dialog_open.set()
            try:
                return ask(description, reason)
            finally:
                self.mark_acting(ANSWERED_S)
                self._answered_until = time.monotonic() + ANSWERED_S
                self.dialog_open.clear()
        confirm.asks_him = getattr(ask, "asks_him", False)
        return confirm

    def record_talk_key(self, done) -> None:
        """The next key, modifier or extra mouse button you press is passed to done(TalkKey). Esc cancels (None)."""
        self._capture = done

    def set_talk_key(self, key: TalkKey) -> None:
        if self._talk_key_down:
            self._talk_key_down = False
            self.on_talk_key(False)
        self.talk_key = key

    def mark_acting(self, seconds: float, at: tuple[float, float] | None = None) -> None:
        """Wingman is about to post input of its own (or just did) for `seconds`. at: the screen point where its
        event puts the pointer (a click, a move, the pointer put back). In this window your keys do not pause it;
        an untagged pointer event is ignored only if it did not move the pointer (at a point Wingman put it, or
        where it already was): your own moves, clicks, scrolls and gestures still count (on_pointer)."""
        now = time.monotonic()
        self._acting_until = max(self._acting_until, now + seconds)
        if at is not None:
            self._ours = [(u, p) for u, p in self._ours if u > now] + [(now + seconds, (float(at[0]), float(at[1])))]

    def _set_off_by_us(self, pos: tuple[float, float], delta: tuple[float, float] | None) -> bool:
        """An untagged mouse-moved that Wingman's own input set off: in an acting window, no movement in the event
        (when it says), at the pointer's last place or a point Wingman just put it at."""
        now = time.monotonic()
        if now > self._acting_until or (delta is not None and (delta[0] or delta[1])):
            return False
        known = [p for u, p in self._ours if u >= now] + ([self._pointer_at] if self._pointer_at else [])
        return any(abs(pos[0] - p[0]) <= SAME_POINT_PT and abs(pos[1] - p[1]) <= SAME_POINT_PT for p in known)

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
                 Quartz.kCGEventRightMouseDragged, Quartz.kCGEventOtherMouseDragged,
                 Quartz.kCGEventFlagsChanged, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp,
                 *GESTURE_TYPES]
        mask = 0
        for t in types:
            mask |= 1 << t
        # An active tap can swallow the talk key; fall back to listening only if macOS refuses one.
        tap = None
        for option in (Quartz.kCGEventTapOptionDefault, Quartz.kCGEventTapOptionListenOnly):
            tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap, option, mask,
                                          self._callback, None)
            if tap:
                self.listen_only = option == Quartz.kCGEventTapOptionListenOnly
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
            self.tap_lost()  # what you did meanwhile was not seen
            if self._tap is not None:
                Quartz.CGEventTapEnable(self._tap, True)
            if self._tap is None or not Quartz.CGEventTapIsEnabled(self._tap):
                self.tap_ok = False  # it did not come back: nothing you do is seen from now on
            return event
        swallow = False
        try:
            field = Quartz.CGEventGetIntegerValueField
            tagged = field(event, Quartz.kCGEventSourceUserData) == WINGMAN_TAG
            if etype == Quartz.kCGEventFlagsChanged:
                keycode = field(event, Quartz.kCGKeyboardEventKeycode)
                flags = Quartz.CGEventGetFlags(event)
                swallow = self.on_flags(keycode, flags, tagged)
                self.observed_flags(keycode, flags, tagged)
            elif etype == Quartz.kCGEventKeyDown:
                # Only what the event itself carries is read here (no Accessibility read: a slow app would hold up
                # every key and click on the Mac); what had the focus is read on the demonstration's own thread.
                secure = self.observe is not None and secure_input()  # a password field: its characters never read
                chars = "" if secure or self.observe is None else \
                    Quartz.CGEventKeyboardGetUnicodeString(event, 8, None, None)[1]
                swallow = self.key_event(field(event, Quartz.kCGKeyboardEventKeycode),
                                         bool(field(event, Quartz.kCGKeyboardEventAutorepeat)), chars or "",
                                         Quartz.CGEventGetFlags(event), tagged, secure)
            elif etype == Quartz.kCGEventKeyUp:
                swallow = self.on_key_up(field(event, Quartz.kCGKeyboardEventKeycode), tagged)
            elif etype in GESTURE_TYPES:
                loc = Quartz.CGEventGetLocation(event)
                self.on_gesture((loc.x, loc.y), tagged)
            elif etype in (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp):
                loc = Quartz.CGEventGetLocation(event)
                swallow = self.on_mouse_button(field(event, Quartz.kCGMouseEventButtonNumber),
                                               etype == Quartz.kCGEventOtherMouseDown, (loc.x, loc.y), tagged)
            else:
                loc = Quartz.CGEventGetLocation(event)
                moved = etype in (Quartz.kCGEventMouseMoved, Quartz.kCGEventRightMouseDragged,
                                  Quartz.kCGEventOtherMouseDragged)
                exact = Quartz.CGEventGetDoubleValueField  # a trackpad's sub-point moves are not rounded to 0
                delta = (exact(event, Quartz.kCGMouseEventDeltaX), exact(event, Quartz.kCGMouseEventDeltaY)) \
                    if moved else None
                self.on_pointer(moved, (loc.x, loc.y), tagged, delta)
                right = etype == Quartz.kCGEventRightMouseDown
                if self.observe is not None and etype == Quartz.kCGEventScrollWheel:
                    dy = field(event, Quartz.kCGScrollWheelEventDeltaAxis1)
                    self.observed_pointer({"kind": "scroll", "dy": dy}, (loc.x, loc.y), tagged)
                elif self.observe is not None and (right or etype == Quartz.kCGEventLeftMouseDown):
                    self._dragged, self._down_at = False, (loc.x, loc.y)
                    clicks = field(event, Quartz.kCGMouseEventClickState)
                    self.observed_pointer({"kind": "click", "right": right, "clicks": clicks}, (loc.x, loc.y), tagged)
                elif self.observe is not None and etype == Quartz.kCGEventLeftMouseDragged:
                    self.observed_drag((loc.x, loc.y), tagged)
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

    def tap_lost(self) -> None:
        """macOS switched the tap off for a moment (it was slow, or a secure prompt took the keyboard): what you did
        then was not seen. Noted in lost_at (a click with your cursor counts it as your input: it gives the cursor
        back), and a demonstration counts it as an entry."""
        self.lost_at = time.monotonic()
        if self.observe is not None:
            self.observe({"kind": "lost"})

    def key_event(self, keycode: int, repeat: bool, chars: str, flags: int, tagged: bool, secure: bool = False) -> bool:
        """A key pressed, as the tap hands it on: Esc Esc, the talk key, taking over, and while it watches you, the key
        for the demonstration. Returns True to swallow it."""
        if not tagged and keycode not in NON_PRINTING and not flags & (COMMAND | CONTROL) and not self.ui_owns(None):
            self.last_typed = time.monotonic()  # a demonstration starting soon does not trust the page now on screen
        swallow = self.on_key_down(keycode, repeat, tagged)
        if not swallow:
            self.observed_key(keycode, chars, flags, tagged, secure)
        return swallow

    def observed_flags(self, keycode: int, flags: int, tagged: bool) -> None:
        """A modifier pressed or let go while it watches you. Fn pressed twice within DOUBLE_FN_WINDOW with no other
        key, modifier or click between is handed on as dictation: macOS's default dictation shortcut. A lone Fn,
        Fn with another key, and Globe pressed once are not; Globe pressed twice is (it is the same key code)."""
        if self.observe is None or tagged:
            return
        if keycode != FN_KEYCODE:
            self._fn_at = None
        elif flags & FN_MASK:
            now = time.monotonic()
            if self._fn_at is not None and now - self._fn_at <= DOUBLE_FN_WINDOW:
                self._fn_at = None
                self.observe({"kind": "dictation"})
            else:
                self._fn_at = now

    def observed_key(self, keycode: int, chars: str, flags: int, tagged: bool, secure: bool = False) -> None:
        """A key you pressed while it watches you: handed on unless it went to Wingman's own panel. secure: macOS's
        secure input was on when it was pressed (a password field), and its character is not passed on."""
        self._fn_at = None
        observe = self.observe
        if observe is None or tagged or self.dialog_open.is_set() or self.ui_owns(None):
            return
        event = {"kind": "key", "keycode": keycode, "chars": "" if secure else chars, "flags": flags}
        observe({**event, "secure_input": True} if secure else event)

    def observed_drag(self, pos: tuple[float, float], tagged: bool) -> None:
        """The mouse moved with its button held: a drag once it has gone DRAG_PT from where the button went down (a
        click's own jitter is not one), handed on once per drag."""
        if self._dragged or self._down_at is None:
            return
        if abs(pos[0] - self._down_at[0]) + abs(pos[1] - self._down_at[1]) >= DRAG_PT:
            self._dragged = True
            self.observed_pointer({"kind": "drag"}, pos, tagged)

    def observed_pointer(self, event: dict, pos: tuple[float, float], tagged: bool) -> None:
        """A click or scroll of yours while it watches you: handed on unless it was on Wingman's own panel or marker."""
        self._fn_at = None
        observe = self.observe
        if observe is None or tagged or self.dialog_open.is_set() or self.ui_owns(pos):
            return
        observe({**event, "x": pos[0], "y": pos[1]})

    def on_gesture(self, pos: tuple[float, float], tagged: bool) -> None:
        """A trackpad gesture of yours (pinch, rotate, swipe, smart zoom, Force Touch pressure): you are using the
        computer. Wingman never makes one. It counts as input (last_user_input: a Reactive model gives your cursor
        back) but pauses nothing by itself."""
        if tagged or self.dialog_open.is_set() or self.ui_owns(pos):
            return
        self.last_user_input = time.monotonic()

    def on_pointer(self, is_move: bool, pos: tuple[float, float], tagged: bool,
                   delta: tuple[float, float] | None = None) -> None:
        """A mouse or trackpad pointer event. delta: the movement the event carries (moves only; None: unknown)."""
        now = time.monotonic()
        ours = tagged or (is_move and self._set_off_by_us(pos, delta))
        self._pointer_at = pos
        if ours or self.dialog_open.is_set() or now <= self._answered_until or self.ui_owns(pos):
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
