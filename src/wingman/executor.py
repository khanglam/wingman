"""Turns actions into input for the target app, staying out of your way as much as macOS allows.

Two lanes (see lanes.py for the decisions and the measurements behind them):

- background: Accessibility actions (press, set value, show menu, increment, menu items) and keystrokes posted
  straight to the target app's process. No pointer movement, no focus change: you can keep working.
- foreground: real clicks, wheel and keys through the HID tap, with the target app brought to the front. Only
  when the background lane has no way to do it (a click at a point on a canvas, a double click, a drag, a
  shortcut that only a menu key equivalent handles). Your pointer and the app you were in are put back
  straight afterwards, and `on_foreground` is called first so the agent can announce it.

execute() returns a lanes.Outcome naming the method and lane used. Every event we post carries WINGMAN_TAG in
its user-data field, so the input watcher (control.py) can tell the agent's input from yours.
"""

from __future__ import annotations

import os
import subprocess
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass

from wingman.actions import Action
from wingman.lanes import BACKGROUND, TEXT_ROLES, Capability, Driver, Outcome, Refused, Target

WINGMAN_TAG = 0x57494E47  # "WING"

KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
    "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
    "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34,
    "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
    ".": 47, "`": 50,
    "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "escape": 53,
    "esc": 53, "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
    "f10": 109, "f11": 103, "f12": 111,
}
MODIFIERS = {"cmd": "Command", "command": "Command", "shift": "Shift", "alt": "Alternate", "option": "Alternate",
             "opt": "Alternate", "ctrl": "Control", "control": "Control", "fn": "SecondaryFn"}
MODIFIER_FLAGS = {"Command": 0x100000, "Shift": 0x20000, "Alternate": 0x80000, "Control": 0x40000,
                  "SecondaryFn": 0x800000}  # kCGEventFlagMask*
AX_MENU_MODIFIERS = {"Shift": 1, "Alternate": 2, "Control": 4}  # kAXMenuItemModifier*; cmd is implied
CHAR_KEYCODES = {" ": 49, "\t": 48}
FOREGROUND_ACTING_S = 0.1
PUT_SLACK_PT = 1.0  # the pointer within this of where Wingman moved it has not been moved by you since
# A key posted to a window made main for it, before the previous main window is put back: a margin (Chrome took the
# key 6 / 6 with no pause too; docs/experiments.md, "Return after typing into the address bar").
KEY_LANDS_S = 0.05
WHEEL_PX_PER_LINE = 120


def parse_keys(combo: str) -> tuple[int, list[str]]:
    """'cmd+shift+t' -> (keycode of t, ['Command', 'Shift'])."""
    parts = [p.strip() for p in combo.lower().replace(" ", "").split("+") if p.strip()]
    if combo.strip().endswith("++"):
        parts.append("=")  # "cmd++" means cmd and the plus/equals key
    if not parts:
        raise ValueError("empty key combo")
    *mods, key = parts
    unknown = [m for m in mods if m not in MODIFIERS]
    if unknown:
        raise ValueError(f"unknown modifier(s) {unknown} in {combo!r}")
    if key not in KEYCODES:
        raise ValueError(f"unknown key {key!r} in {combo!r}")
    return KEYCODES[key], [MODIFIERS[m] for m in mods]


def char_key(ch: str) -> tuple[int, int]:
    """The physical key and flags that best match a character, so pages see a sensible KeyboardEvent.key/code
    (a unicode event on keycode 0 is reported as the 'a' key). Accented letters map to their base letter."""
    if ch in CHAR_KEYCODES:
        return CHAR_KEYCODES[ch], 0
    base = unicodedata.normalize("NFD", ch)[:1] or ch
    code = KEYCODES.get(base.lower(), 0)
    return code, MODIFIER_FLAGS["Shift"] if base.isupper() else 0


class MacBackend:
    """The Mac side of lanes.Backend: Accessibility calls and event posting."""

    def __init__(self, on_acting=None, restore_cursor: bool = True, restore_focus: bool = True):
        self._on_acting = on_acting or (lambda seconds, at=None: None)
        self.restore_cursor = restore_cursor
        self.restore_focus = restore_focus
        self._put: tuple[float, float] | None = None  # where Wingman last moved the pointer, in a foreground action

    # --- reading the target ---

    def inspect(self, pid: int | None, ref, point: tuple[float, float] | None, front: bool = True) -> Target:
        """front=False skips the frontmost-app check (a 10 ms run-loop pump), for held keys in a fast loop; the
        only cost is that a foreground fallback reports activated=True even if the app was already in front."""
        t = Target(pid=pid, ref=ref, point=point)
        if pid is None:
            return t
        from AppKit import NSRunningApplication
        from ApplicationServices import AXUIElementCreateApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        t.bundle = str(app.bundleIdentifier() or "") if app is not None else ""
        t.frontmost = _is_frontmost(pid) if front else False
        if ref is None and point is not None:
            t.ref = element_at(AXUIElementCreateApplication(pid), point)
        if t.ref is None:
            return t
        _timeout(t.ref)
        t.role = _ax(t.ref, "AXRole") or ""
        t.actions = tuple(str(a) for a in _actions(t.ref))
        t.size = _size(t.ref)
        value = _ax(t.ref, "AXValue")
        t.value = value if isinstance(value, str) else None
        t.web = _page_of(t.ref) is not None or _ancestor(t.ref, lambda e: _ax(e, "AXRole") == "AXWebArea") is not None
        enabled = _ax(t.ref, "AXEnabled")
        t.enabled = enabled if isinstance(enabled, bool) else None
        if t.role in TEXT_ROLES:
            from ApplicationServices import AXUIElementIsAttributeSettable

            err, settable = AXUIElementIsAttributeSettable(t.ref, "AXValue", None)
            t.value_settable = bool(settable) if err == 0 else None
        window = _ax(t.ref, "AXWindow")
        sheets = [c for c in (_ax(window, "AXChildren") or []) if _ax(c, "AXRole") == "AXSheet"] if window else []
        t.under_sheet = bool(sheets) and _ancestor(t.ref, lambda e: any(e == s for s in sheets)) is None
        return t

    # --- Accessibility ---

    def perform(self, ref, action: str) -> bool:
        from ApplicationServices import AXUIElementPerformAction

        _timeout(ref)
        return AXUIElementPerformAction(ref, action) == 0

    def value(self, ref) -> str | None:
        v = _ax(ref, "AXValue")
        return str(v) if isinstance(v, str) else None

    def set_attr(self, ref, attr: str, value) -> bool:
        from ApplicationServices import AXUIElementSetAttributeValue

        _timeout(ref)
        return AXUIElementSetAttributeValue(ref, attr, value) == 0

    @contextmanager
    def key_target(self, t: Target):
        """Keys posted to a pid go to the app's main window: make the target's window main, then focus the element
        in it, and yield whether that worked. Neither activates the app. Setting AXMain alone is sometimes accepted
        but ignored; raising the window within the app first makes it stick (it stays below the app you are in).
        Afterwards the window that was main before is put back: you may be working in another window of the same
        app, and the agent's must not stay over yours (docs/experiments.md, "Return after typing into the address
        bar"). The element stays focused in its own window."""
        window = _ax(t.ref, "AXWindow")
        with self._main_kept(t.pid, window):
            if window is not None and not _is_main(window):
                self.set_attr(window, "AXMain", True)
                if not _is_main(window):
                    self.perform(window, "AXRaise")
                    self.set_attr(window, "AXMain", True)
            ok = self.set_attr(t.ref, "AXFocused", True)
            time.sleep(0.03)
            # Some native fields accept the request and ignore it (a combo box's text): believe the read-back there.
            # Not in web pages, where Chrome honours it but its read-back lags or freezes while the window is covered.
            focused = None if t.web else _ax(t.ref, "AXFocused")
            yield ok and focused is not False and (window is None or _is_main(window))

    @contextmanager
    def _main_kept(self, pid: int | None, window):
        """For the time the agent's `window` is made main: afterwards, after a pause for keys posted meanwhile to land,
        put back the window that was main before, unless the main window is no longer the agent's (you chose another
        one meanwhile, and that one stays)."""
        before = _ax(AXApp(pid), "AXMainWindow") if pid is not None and window is not None else None
        try:
            yield
        finally:
            if before is not None and before != window:
                time.sleep(KEY_LANDS_S)
                if _ax(AXApp(pid), "AXMainWindow") == window:
                    self.perform(before, "AXRaise")
                    self.set_attr(before, "AXMain", True)

    def menu_item(self, pid: int, char: str, mods: list[str]):
        """The enabled menu item whose shortcut is cmd + `mods` + `char`, or None."""
        from ApplicationServices import AXUIElementCreateApplication

        if not char:
            return None
        wanted = sum(AX_MENU_MODIFIERS.get(m, 0) for m in mods)
        menubar = _ax(AXUIElementCreateApplication(pid), "AXMenuBar")

        def walk(el, depth: int):
            for child in _ax(el, "AXChildren") or []:
                if _ax(child, "AXRole") == "AXMenuItem" and str(_ax(child, "AXMenuItemCmdChar") or "").upper() == char \
                        and _ax(child, "AXMenuItemCmdModifiers") == wanted:
                    if _ax(child, "AXEnabled"):
                        return child
                    continue
                if depth < 4 and (found := walk(child, depth + 1)) is not None:
                    return found
            return None

        return walk(menubar, 0) if menubar is not None else None

    def scroll_arrows(self, t: Target):
        area = _ancestor(t.ref, lambda e: _ax(e, "AXRole") == "AXScrollArea") if t.ref is not None else None
        bar = _ax(area, "AXVerticalScrollBar") if area is not None else None
        parts = {_ax(c, "AXSubrole"): c for c in (_ax(bar, "AXChildren") or [])} if bar is not None else {}
        up, down = parts.get("AXDecrementArrow"), parts.get("AXIncrementArrow")
        return (up, down) if up is not None and down is not None else None

    def scroll_probe(self, t: Target):
        """A function returning a snapshot of the view's scroll state; it changes when the view scrolls. Uses the
        on-screen positions of a few elements hit-tested inside the view (off-screen elements keep stale positions
        in Chrome, so they are picked while visible), plus native scroll bar values and visible text ranges."""
        view = self._view(t)
        if view is None:
            return lambda: None
        refs = _visible_markers(view) if _frame(view) is not None else []
        area = _ancestor(view, lambda e: _ax(e, "AXRole") == "AXScrollArea")
        bar = _ax(area, "AXVerticalScrollBar") if area is not None else None
        kids = (_ax(area, "AXChildren") or []) if area is not None else []
        texts = [c for c in kids if _ax(c, "AXRole") == "AXTextArea"]
        pixels = None if refs or bar is not None or texts else self._pixel_digest(t, view)

        def snapshot():
            return (tuple(_position(r) for r in refs), _ax(bar, "AXValue") if bar is not None else None,
                    tuple(str(_ax(tx, "AXVisibleCharacterRange")) for tx in texts), pixels() if pixels else None)

        return snapshot

    def _pixel_digest(self, t: Target, view):
        """Last resort for a view with nothing to watch: a digest of a small 1x capture of its middle (a playing
        video would count as movement, hence only when no element can be watched)."""
        import hashlib

        import Quartz

        from wingman.pixels import CaptureError, window_image

        wid, f = self._window_id(t), _frame(view)
        if wid is None or f is None:
            return None
        region = (f[0] + f[2] * 0.25, f[1] + f[3] * 0.25, f[2] * 0.5, f[3] * 0.5)
        options = Quartz.kCGWindowImageBoundsIgnoreFraming | Quartz.kCGWindowImageNominalResolution

        def digest():
            try:
                raw = window_image(region, Quartz.kCGWindowListOptionIncludingWindow, wid, options, srgb=False)
            except CaptureError:
                return None
            return hashlib.md5(raw.data).hexdigest() if raw is not None else None

        return digest

    def _window_id(self, t: Target) -> int | None:
        import Quartz

        window = _ax(t.ref, "AXWindow") if t.ref is not None else None
        frame = _frame(window) if window is not None else None
        if t.pid is None or frame is None:
            return None
        infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        for info in infos or []:
            b = info.get("kCGWindowBounds") or {}
            if info.get("kCGWindowOwnerPID") == t.pid and info.get("kCGWindowLayer") == 0 and \
                    abs(b.get("X", 0) - frame[0]) < 2 and abs(b.get("Y", 0) - frame[1]) < 2:
                return int(info["kCGWindowNumber"])
        return None

    def covered(self, t: Target) -> bool:
        """Is the target's window fully covered by other windows (Chrome then defers scrolling and painting)?"""
        from wingman.pixels import WindowPixels

        wid = self._window_id(t)
        frame = _frame(_ax(t.ref, "AXWindow")) if wid is not None else None
        return frame is not None and WindowPixels(t.pid).fully_covered(wid, frame)

    def visible(self, t: Target) -> bool:
        """Is the element's frame inside the visible part of the view that scrolls it?"""
        f = _frame(t.ref)
        view = _view_of(t.ref)
        v = _frame(view) if view is not None else None
        if f is None or v is None or f[2] < 1 or f[3] < 1:
            return False
        return f[1] + f[3] > v[1] + 1 and f[1] < v[1] + v[3] - 1 and f[0] + f[2] > v[0] and f[0] < v[0] + v[2]

    def frame_center(self, ref):
        f = _frame(ref)
        return (f[0] + f[2] / 2, f[1] + f[3] / 2) if f is not None else None

    def _view(self, t: Target):
        """The element that scrolls for this target: its web page, or its scroll area; with no element, the web
        page of the app's main window."""
        if t.ref is None:
            if t.pid is None:
                return None
            window = _ax(AXApp(t.pid), "AXMainWindow") or _ax(AXApp(t.pid), "AXFocusedWindow")
            if window is None:
                return None
            t.ref = _find(window, lambda e: _ax(e, "AXRole") == "AXWebArea", 25)
            if t.ref is None:
                return None
            t.web, t.role = True, "AXWebArea"
        return _view_of(t.ref)

    def scroll_focus(self, t: Target):
        """In a web page: the element arrow keys should go to so they scroll the content under the target (the
        nearest focusable ancestor that does not use arrows itself, else the page)."""
        from ApplicationServices import AXUIElementIsAttributeSettable

        skip = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox", "AXPopUpButton", "AXSlider",
                "AXRadioButton", "AXIncrementor"}

        def focusable(e) -> bool:
            role = _ax(e, "AXRole")
            if role == "AXWebArea":
                return True
            err, ok = AXUIElementIsAttributeSettable(e, "AXFocused", None)
            return err == 0 and bool(ok) and role not in skip

        if t.ref is None:
            self._view(t)
        if t.ref is None:
            return None
        return _page_of(t.ref) or _ancestor(t.ref, focusable)

    def popup_items(self, ref, wait: float = 1.0) -> list[tuple[str, object]]:
        """Items of the menu a pop-up button has open (it takes a moment to appear after AXPress)."""
        deadline = time.monotonic() + wait
        while True:
            menu = next((c for c in (_ax(ref, "AXChildren") or []) if _ax(c, "AXRole") == "AXMenu"), None)
            if menu is not None and (items := _ax(menu, "AXChildren")):
                return [(str(_ax(i, "AXTitle") or ""), i) for i in items]
            if time.monotonic() >= deadline:
                return []
            time.sleep(0.03)

    def menu_open(self, pid: int | None) -> bool:
        """Is a menu of this app on screen (a pop-up or context menu window)?"""
        import Quartz

        if pid is None:
            return False
        infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        return any(i.get("kCGWindowOwnerPID") == pid and i.get("kCGWindowLayer") == Quartz.kCGPopUpMenuWindowLevel
                   for i in infos or [])

    # --- events ---

    def _post(self, event, pid: int | None, at: tuple[float, float] | None = None) -> None:
        """Every event carries WINGMAN_TAG, which is how the input watcher tells it from yours. Only real HID
        events also mark a short acting window (FOREGROUND_ACTING_S), for what they set off that is not tagged;
        events posted to a pid mark nothing, so a routine holding keys at 20 Hz never hides your own input. at:
        where a pointer event puts the pointer; in that window only an untagged event at that point that did not
        move the pointer is taken for Wingman's (control.Control.on_pointer), never your moves or clicks."""
        import Quartz

        Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, WINGMAN_TAG)
        if pid is not None:
            Quartz.CGEventPostToPid(pid, event)
        else:
            if at is None:
                self._on_acting(FOREGROUND_ACTING_S)
            else:
                self._on_acting(FOREGROUND_ACTING_S, at)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def key_event(self, pid: int | None, code: int, down: bool, flags: int) -> None:
        import Quartz

        ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
        Quartz.CGEventSetFlags(ev, flags)
        self._post(ev, pid)

    def type_chars(self, pid: int | None, text: str) -> None:
        """One character per event: Chrome inserts only the first character of a multi-character event."""
        import Quartz

        for ch in text:
            if ch == "\n":
                self.key_event(pid, KEYCODES["return"], True, 0)
                self.key_event(pid, KEYCODES["return"], False, 0)
                continue
            code, flags = char_key(ch)
            n = len(ch.encode("utf-16-le")) // 2
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
                Quartz.CGEventSetFlags(ev, flags)
                Quartz.CGEventKeyboardSetUnicodeString(ev, n, ch)
                self._post(ev, pid)
            time.sleep(0.002)

    def hid_click(self, point: tuple[float, float], button: str, count: int, check=None) -> None:
        """check(stage): called just before the pointer is moved ("move") and again just before each mouse-down is
        posted ("press"); it raises (lanes.Yielded) to call the click off: before the move, with his pointer left
        alone; before a press, with nothing (more) pressed (lanes.Driver: where the click lands, and the Reactive
        model's rule for your cursor)."""
        import Quartz

        from wingman.lanes import Yielded

        if button == "right":
            down, up, btn = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight
        else:
            down, up, btn = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft
        if check is not None:
            check("move")
        self.hid_move(point)
        time.sleep(0.05)
        for n in range(1, count + 1):
            if check is not None:
                try:
                    check("press")
                except Yielded as e:
                    e.pressed = n - 1  # a double click stopped after its first press says so
                    raise
            for kind in (down, up):
                ev = Quartz.CGEventCreateMouseEvent(None, kind, point, btn)
                Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n)
                self._post(ev, None, point)
                time.sleep(0.02)

    def hid_move(self, point: tuple[float, float]) -> None:
        import Quartz

        self._put = (float(point[0]), float(point[1]))
        self._post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, point, Quartz.kCGMouseButtonLeft),
                   None, point)

    def landing(self, point: tuple[float, float], t: Target, window: int | None = None) -> tuple[str, str]:
        """(why a real click at `point` would not land in the task's window, "" if it would; what was not checked).
        window: the task's window number (lanes.Driver.task_window), None when it is not known. The window of the
        app's element under the point (the one foreground() raises) must be that window: with two of the app's
        windows overlapping, the one in front at the point may be another (his) one. The rule for the window list is
        own_windows.landing; a window list that cannot be read refuses."""
        from wingman.live import own_windows
        from wingman.perception import window_number

        if window is not None and t.ref is not None:
            element_window = window_number(_ax(t.ref, "AXWindow"))
            if element_window is not None and element_window != int(window):
                return ("another window of the app is at that point, not the window I am working in, so I did not "
                        "click"), ""
        try:
            return own_windows.landing(point, window, t.pid)
        except Exception:  # noqa: BLE001 - cannot tell: no click
            return "I cannot read which window is on top at that point, so I did not click", ""

    def landing_before(self, point: tuple[float, float], t: Target, window: int | None = None) -> str:
        """Before the app is activated: why a real click at `point` will not land in the task's window however it is
        brought forward, "" if it may (the app's element there in another window than the task's; a window that the
        activation does not move: own_windows.unmoved_above). Cannot tell: "" (the check after activation decides)."""
        import Quartz

        from wingman.live import own_windows
        from wingman.perception import window_number

        if window is not None and t.ref is not None:
            element_window = window_number(_ax(t.ref, "AXWindow"))
            if element_window is not None and element_window != int(window):
                return ("another window of the app is at that point, not the window I am working in, so I did not "
                        "click")
        try:
            infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        except Exception:  # noqa: BLE001 - the check after activation decides
            return ""
        return own_windows.unmoved_above(infos, point, os.getpid(), t.pid, t.frontmost)

    def key_landing(self, t: Target, window: int | None = None) -> tuple[str, str]:
        """(why real keys posted now would not go to the task's window, "" if they would; what was not checked). They
        go to the frontmost app's focused window: that must be the target app, and its focused window the task's
        window (window: lanes.Driver.task_window). With the task's window not known, an app with more than one window
        is refused (which one has the keyboard cannot be matched to the task). Anything unreadable refuses."""
        from wingman.live import own_windows
        from wingman.perception import frontmost_app, window_number

        try:
            if t.pid is None or frontmost_app()[1] != t.pid:
                return "another app has the keyboard, not the one I am working in, so I did not press keys", ""
            if window is not None:
                focused = window_number(_ax(AXApp(t.pid), "AXFocusedWindow"))
                if focused is None:
                    return "I cannot tell which window has the keyboard, so I did not press keys", ""
                if focused != int(window):
                    return ("another window has the keyboard, not the window I am working in, so I did not press "
                            "keys"), ""
                return "", ""
            if own_windows.windows_of(t.pid) > 1:
                return (f"{own_windows.SEVERAL_WINDOWS_INSTEAD}: the app has more than one window and I do not know "
                        "which one I am working in, so I did not press keys"), ""
            return "", ("whether the keys go to the window the task works in was not checked (its number is not "
                        "known); the app has one window")
        except Exception:  # noqa: BLE001 - cannot tell: no keys
            return "I cannot tell which window has the keyboard, so I did not press keys", ""

    def pid_key_landing(self, t: Target, window: int) -> str:
        """Why keys posted to app t.pid with no element made main first would not reach the task's window `window`,
        "" if they would: they land in the app's main window (docs/experiments.md), and the focused one must agree
        (a sheet attached to the task's window, with its own number, counts as that window). Anything unreadable
        refuses."""
        from wingman.perception import window_number

        try:
            app = AXApp(t.pid)
            focused = _ax(app, "AXFocusedWindow")
            if focused is not None and _ax(focused, "AXRole") == "AXSheet":  # a sheet of a window is that window's
                focused = _ax(focused, "AXParent")
            numbers = {window_number(_ax(app, "AXMainWindow")), window_number(focused)}
        except Exception:  # noqa: BLE001 - cannot tell: no keys
            numbers = {None}
        if None in numbers:
            return ("Aim the keys at an element of the window I am working in: I cannot tell which of the app's "
                    "windows would get them, so I sent none")
        if numbers != {int(window)}:
            return ("Aim the keys at an element of my window, or wait until it is in front again: another window of "
                    "the app has the keyboard, not the window I am working in, so I sent no keys")
        return ""

    def hid_wheel(self, point: tuple[float, float] | None, dy: int) -> None:
        """A real scroll wheel event of dy lines (negative = down). Sent in pixels (WHEEL_PX_PER_LINE per line):
        line events are flipped by the "natural scrolling" setting, pixel events are not (measured: with it on,
        -10 lines scrolled a page up, -400 px scrolled it down)."""
        import Quartz

        if point is not None:
            self.hid_move(point)
            time.sleep(0.05)
        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, int(dy * WHEEL_PX_PER_LINE))
        self._post(ev, None, point)

    @contextmanager
    def foreground(self, t: Target):
        """Bring the target (and its window, when known) to the front for real input. Afterwards put the app's main
        window back, the pointer back and, if you were in another app and nothing has moved focus since, return to
        it; not when the action was called off because of your input (you may have brought the app forward
        yourself to take over)."""
        import Quartz

        from wingman.perception import frontmost_app

        from wingman.lanes import Yielded

        home = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        previous = frontmost_app()[1]
        activated = False
        his = False  # called off because of his input (or input that could not be seen): his front app stays
        self._put = None
        try:
            window = _ax(t.ref, "AXWindow") if t.ref is not None else None
            with self._main_kept(t.pid, window):  # your window of the same app comes back in front afterwards
                if window is not None:
                    self.perform(window, "AXRaise")  # the app may have other windows in front of the target's
                    self.set_attr(window, "AXMain", True)
                if t.pid is not None and previous != t.pid:
                    _activate(t.pid)
                    activated = True
                yield
        except Yielded as e:
            his = e.refused in ("active", "watcher")
            raise
        finally:
            if self.restore_cursor and self._still_where_put():
                self._on_acting(FOREGROUND_ACTING_S, (home.x, home.y))  # the pointer put back is not you moving it
                Quartz.CGWarpMouseCursorPosition((home.x, home.y))
                Quartz.CGAssociateMouseAndMouseCursorPosition(True)
            self._put = None
            if activated and self.restore_focus and previous is not None and not his and _is_frontmost(t.pid):
                time.sleep(0.1)
                _activate(previous, wait=0.0)

    def _still_where_put(self) -> bool:
        """The pointer is still where Wingman moved it in this foreground action: it may be put back. Not when Wingman
        never moved it (nothing to undo), nor when it is elsewhere now: you moved it, and it stays where you put it."""
        import Quartz

        if self._put is None:
            return False
        now = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return abs(now.x - self._put[0]) <= PUT_SLACK_PT and abs(now.y - self._put[1]) <= PUT_SLACK_PT


NO_WATCHER = ("no input watcher is connected, so I would not see you take over: I do not use your cursor or "
              "keyboard")


@dataclass
class Opened(Outcome):
    """open_url's outcome: the process, and the new window or the window with the new tab, that the page appeared in
    (browsers.open_in): its title, its window number and the address it shows."""

    receiver: int | None = None
    window: str = ""
    number: int | None = None
    address: str = ""


class MacExecutor:
    def __init__(self, on_acting=None, restore_cursor: bool = True, on_foreground=None, restore_focus: bool = True,
                 backend: MacBackend | None = None, watcher=None, browsers=None, his_input=None):
        """on_foreground(kind, method) is called just before the foreground lane takes the real cursor/keyboard.
        watcher(since): why his input cannot be seen (control.Control.unobserved), asked before and during every use
        of the real cursor or keyboard; without one, none is made (NO_WATCHER)."""
        self.backend = backend or MacBackend(on_acting, restore_cursor, restore_focus)
        self.driver = Driver(self.backend, on_foreground)
        self.driver.watcher = watcher or (lambda since: NO_WATCHER)
        if browsers is None:
            from wingman.browsers import MacBrowsers

            browsers = MacBrowsers()
        self.browsers = browsers
        self.task_browser: int | None = None  # the browser process the task's pages went to (open_url)
        self.stopped = lambda: False  # a stop or Esc Esc: ends open_url's wait (the engine sets it)
        self.own_windows = lambda: set()  # numbers of the windows this task made itself (the engine sets it)
        self.his_input = his_input  # his_input(since): he used the keyboard or mouse since then; None: unknown
        self.request = lambda: ""  # what he asked for this task: open_url opens a non-web address only if named there
        self._late: dict = {}  # pages sent that showed no new tab in time (browsers.open_in)
        self.last_outcome: Outcome | None = None
        self._key_targets: dict[int, Target] = {}

    def forget_task(self) -> None:
        """The task ended: its browser and its pages are not the next task's."""
        self.task_browser = None
        self._late.clear()

    def set_foreground_hooks(self, enter, exit) -> None:
        """enter() / exit() around every action that uses the real cursor or keyboard (lanes.Driver)."""
        self.driver.set_foreground_hooks(enter, exit)

    def execute(self, action: Action, point: tuple[float, float] | None, pid: int | None = None, ref=None) -> Outcome:
        """Run `action`. Returns the Outcome (method and lane used); raises if no method could do it."""
        k = action.kind
        if k in ("click", "double_click", "right_click", "type", "key", "scroll"):
            t = self.backend.inspect(pid, ref, point)
            outcome = self.driver.run(k, t, text=action.text or "", keys=action.keys or "", dy=action.dy or 0,
                                      button="right" if k == "right_click" else "left",
                                      count=2 if k == "double_click" else 1,
                                      append=bool(getattr(action, "append", False)))
            self.last_outcome = outcome
            if outcome.refused:
                raise Refused(outcome)
            if not outcome.ok:
                raise RuntimeError(f"could not {k}: {outcome.detail}")
            return outcome
        behind = ["-g"] if self.driver.background_only else []  # Background mode: open it without bringing it forward
        if k == "open_app":
            subprocess.run(["open", *behind, "-a", action.app], check=True, capture_output=True)
        elif k == "open_url":  # in the task's browser process when it has one, and only where a window shows it
            from wingman.browsers import open_in

            # the task's browser: the app it works in, else the browser its earlier pages went to in this task
            browser = pid if pid is not None and self.browsers.is_browser(pid) else self.task_browser
            receiver, win, how = open_in(self.browsers, action.url or "", browser, self.driver.background_only,
                                         stopped=self.stopped, late=self._late, his_input=self.his_input,
                                         request=self.request(), own=self.own_windows)
            if receiver is not None and self.browsers.is_browser(receiver):
                self.task_browser = receiver
            self.last_outcome = Opened(True, k, how, BACKGROUND, receiver=receiver,
                                       window=win.title if win else "", number=win.number if win else None,
                                       address=win.address if win else "")
            return self.last_outcome
        elif k == "wait":
            time.sleep(action.seconds or 1)
        self.last_outcome = Outcome(True, k, "system", BACKGROUND)
        return self.last_outcome

    # --- background-lane extras ---

    def press_element(self, ref) -> bool:
        """Accessibility 'press': no pointer, no focus change, works with the app in the background. True if it
        worked. The timeout stops a press that opens a modal dialog from blocking us."""
        return self.backend.perform(ref, "AXPress")

    def key_down(self, keys: str, pid: int | None = None, ref=None) -> Outcome:
        """Hold a key (games). Released by key_up, release_all_keys, or automatically after lanes.MAX_HOLD_S."""
        return self.driver.key_down(self._key_target(pid, ref), keys)

    def key_up(self, keys: str, pid: int | None = None, ref=None) -> Outcome:
        return self.driver.key_up(self._key_target(pid, ref), keys)

    def _key_target(self, pid: int | None, ref) -> Target:
        """Held keys in a game loop: the bundle id is looked up once per pid, the frontmost check is skipped."""
        if ref is not None or pid is None:
            return self.backend.inspect(pid, ref, None, front=False)
        cached = self._key_targets.get(pid)
        if cached is None:
            cached = self._key_targets[pid] = self.backend.inspect(pid, None, None, front=False)
        return Target(pid=pid, bundle=cached.bundle)

    def release_all_keys(self) -> None:
        self.driver.release_all_keys()

    def select_option(self, ref, option: str, pid: int | None = None) -> Outcome:
        return self.driver.select_option(self.backend.inspect(pid, ref, None), option)

    def adjust(self, ref, steps: int, pid: int | None = None) -> Outcome:
        return self.driver.adjust(self.backend.inspect(pid, ref, None), steps)

    def set_text(self, ref, text: str, pid: int | None = None, append: bool = False) -> Outcome:
        """Set a text field's content to `text` (append=True: add to it, as keystrokes). Outcome.verified says
        whether it read back equal (None: could not tell)."""
        return self.driver.set_text(self.backend.inspect(pid, ref, None), text, append)

    def click_at(self, point: tuple[float, float], pid: int, button: str = "left", count: int = 1) -> Outcome:
        """A real click at a screen point (points, like el.x/el.y and w.window()) inside app `pid`'s window: for
        canvases and game boards, which have no background form. Always the foreground lane, with the guard:
        on_foreground first, then the window raised and the app activated, then your pointer and app put back.
        Refuses a point outside the app's windows, where the click would land in another app."""
        return self.driver.click_at(self.backend.inspect(pid, None, point), button, count)

    def scroll_to(self, ref, pid: int | None = None) -> Outcome:
        """Scroll until the element is visible; Outcome.verified says whether it is."""
        return self.driver.scroll_to(self.backend.inspect(pid, ref, None))

    def capabilities(self) -> list[Capability]:
        return self.driver.learned()

    def load_capabilities(self, caps: list[Capability]) -> None:
        self.driver.load(caps)


def element_at(app, point: tuple[float, float], budget_s: float = 0.4):
    """The app's element under a screen point, even when other apps' windows cover it. The system hit test
    sometimes answers with the menu bar or an element elsewhere (seen with a covered window on a second
    display), so its answer is checked, and otherwise found by descending the app's windows."""
    from ApplicationServices import AXUIElementCopyElementAtPosition

    err, hit = AXUIElementCopyElementAtPosition(app, point[0], point[1], None)
    if err == 0 and _ax(hit, "AXWindow") is not None and _contains(hit, point):
        return hit
    deadline = time.monotonic() + budget_s
    for window in _ax(app, "AXWindows") or []:
        if not _contains(window, point):
            continue
        el = window
        for _ in range(40):
            if time.monotonic() > deadline:
                break
            inside = [c for c in (_ax(el, "AXChildren") or []) if _contains(c, point)]
            if not inside:
                break
            el = inside[-1]  # later siblings are drawn on top
        return el
    return None


def _contains(el, point: tuple[float, float]) -> bool:
    from ApplicationServices import AXValueGetValue, kAXValueCGPointType

    pos, size = _ax(el, "AXPosition"), _size(el)
    if pos is None or size is None:
        return False
    ok, p = AXValueGetValue(pos, kAXValueCGPointType, None)
    return bool(ok) and p.x - 1 <= point[0] <= p.x + size[0] + 1 and p.y - 1 <= point[1] <= p.y + size[1] + 1


def _visible_markers(view, want: int = 8, budget: int = 600) -> list:
    """Up to `want` elements whose top edge is inside the view now, for watching the view scroll. Chrome reports an
    element scrolled out of view as clamped to the view's edge with a height of 1, so only elements with a real
    height whose top lies inside the view count; big containers that span the view are searched inside. Several
    are kept because fixed and sticky elements (a page's sticky header) never move."""
    vx, vy, vw, vh = _frame(view)
    found, queue, reads = [], [view], 0
    while queue and len(found) < want and reads < budget:
        el = queue.pop(0)
        for child in _ax(el, "AXChildren") or []:
            reads += 1
            f = _frame(child)
            if f is None or f[3] <= 2 or f[1] + f[3] <= vy or f[1] >= vy + vh:
                continue  # off screen, or clamped to the edge
            if vy + 1 < f[1] < vy + vh - 2:
                found.append(child)
                if len(found) == want:
                    break
            else:
                queue.append(child)  # spans the top edge: look inside
            if reads >= budget:
                break
    return found


def AXApp(pid: int):
    from ApplicationServices import AXUIElementCreateApplication

    return AXUIElementCreateApplication(pid)


def _page_of(el):
    """The web page of a Chrome scroll area hit at its edge (an AXScrollArea whose child is the AXWebArea)."""
    if _ax(el, "AXRole") != "AXScrollArea":
        return None
    return next((c for c in (_ax(el, "AXChildren") or []) if _ax(c, "AXRole") == "AXWebArea"), None)


def _view_of(el):
    """The element whose frame is the visible part of what scrolls `el`: its web area, else its scroll area."""
    page = _page_of(el) or _ancestor(el, lambda e: _ax(e, "AXRole") == "AXWebArea")
    return page or _ancestor(el, lambda e: _ax(e, "AXRole") == "AXScrollArea")


def _frame(el) -> tuple[float, float, float, float] | None:
    pos, size = _position(el), _size(el) if el is not None else None
    return (pos[0], pos[1], size[0], size[1]) if pos is not None and size is not None else None


def _position(el) -> tuple[float, float] | None:
    from ApplicationServices import AXValueGetValue, kAXValueCGPointType

    v = _ax(el, "AXPosition") if el is not None else None
    if v is None:
        return None
    ok, p = AXValueGetValue(v, kAXValueCGPointType, None)
    return (round(p.x, 1), round(p.y, 1)) if ok else None


def _find(el, pred, depth: int):
    if pred(el):
        return el
    if depth <= 0:
        return None
    for c in _ax(el, "AXChildren") or []:
        if (r := _find(c, pred, depth - 1)) is not None:
            return r
    return None


def _is_main(window) -> bool:
    return bool(_ax(window, "AXMain"))


def _ax(el, attr: str):
    from ApplicationServices import AXUIElementCopyAttributeValue

    err, value = AXUIElementCopyAttributeValue(el, attr, None)
    return value if err == 0 else None


def _actions(el) -> list:
    from ApplicationServices import AXUIElementCopyActionNames

    err, names = AXUIElementCopyActionNames(el, None)
    return list(names or []) if err == 0 else []


def _size(el) -> tuple[float, float] | None:
    from ApplicationServices import AXValueGetValue, kAXValueCGSizeType

    v = _ax(el, "AXSize")
    if v is None:
        return None
    ok, s = AXValueGetValue(v, kAXValueCGSizeType, None)
    return (s.width, s.height) if ok else None


def _ancestor(el, pred, depth: int = 30):
    while el is not None and depth > 0:
        if pred(el):
            return el
        el = _ax(el, "AXParent")
        depth -= 1
    return None


def _timeout(ref, seconds: float = 2.0) -> None:
    from ApplicationServices import AXUIElementSetMessagingTimeout

    AXUIElementSetMessagingTimeout(ref, seconds)


def _is_frontmost(pid: int | None) -> bool:
    from wingman.perception import frontmost_app

    return pid is not None and frontmost_app()[1] == pid


def _activate(pid: int, wait: float = 0.25) -> None:
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is not None and not app.isTerminated():
        app.activateWithOptions_(0)
        time.sleep(wait)


class DryRunExecutor:
    """Prints instead of acting. For trying a new model safely."""

    def __init__(self, log=print):
        self.log = log

    def execute(self, action: Action, point, pid=None, ref=None) -> Outcome:
        where = f" at ({point[0]:.0f}, {point[1]:.0f}) pt" if point else ""
        self.log(f"   (dry run) would {action.describe()}{where}")
        return Outcome(True, action.kind, "dry_run", "")

    def press_element(self, ref) -> bool:
        return False
