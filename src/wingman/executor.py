"""Turns actions into real mouse and keyboard input with CGEvent.

Every event we post carries WINGMAN_TAG in its user-data field, so the input watcher (control.py) can tell
the agent's input from yours and only pauses on yours.
"""

from __future__ import annotations

import subprocess
import time

from wingman.actions import Action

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


class MacExecutor:
    def __init__(self, on_acting=None):
        self._on_acting = on_acting or (lambda seconds: None)

    def execute(self, action: Action, point: tuple[float, float] | None) -> None:
        k = action.kind
        if k in ("click", "double_click", "right_click"):
            self.click(*point, button="right" if k == "right_click" else "left", count=2 if k == "double_click" else 1)
        elif k == "type":
            if point is not None:
                self.click(*point)
                time.sleep(0.15)
            self.type_text(action.text or "")
        elif k == "key":
            self.key(action.keys or "")
        elif k == "scroll":
            if point is not None:
                self.move(*point)
            self.scroll(action.dy or 0)
        elif k == "open_app":
            subprocess.run(["open", "-a", action.app], check=True, capture_output=True)
        elif k == "open_url":
            subprocess.run(["open", action.url], check=True, capture_output=True)
        elif k == "wait":
            time.sleep(action.seconds or 1)

    def press_element(self, ref) -> bool:
        """Accessibility 'press' doesn't move the pointer and doesn't depend on coordinates. True if it worked."""
        from ApplicationServices import AXUIElementPerformAction

        return AXUIElementPerformAction(ref, "AXPress") == 0

    # --- raw input ---

    def _post(self, event) -> None:
        import Quartz

        Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, WINGMAN_TAG)
        self._on_acting(0.25)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def move(self, x: float, y: float) -> None:
        import Quartz

        self._post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), Quartz.kCGMouseButtonLeft))

    def click(self, x: float, y: float, button: str = "left", count: int = 1) -> None:
        import Quartz

        if button == "right":
            down, up, btn = Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight
        else:
            down, up, btn = Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft
        self.move(x, y)
        time.sleep(0.05)
        for n in range(1, count + 1):
            for kind in (down, up):
                ev = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), btn)
                Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n)
                self._post(ev)
                time.sleep(0.02)

    def scroll(self, dy: int) -> None:
        import Quartz

        self._post(Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, int(dy)))

    def key(self, combo: str) -> None:
        import Quartz

        code, mods = parse_keys(combo)
        flags = 0
        for m in mods:
            flags |= getattr(Quartz, f"kCGEventFlagMask{m}")
        for down in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(ev, flags)
            self._post(ev)
            time.sleep(0.02)

    def type_text(self, text: str) -> None:
        import Quartz

        lines = text.split("\n")
        for i, line in enumerate(lines):
            for chunk in _chunks(line, 16):
                n = len(chunk.encode("utf-16-le")) // 2
                for down in (True, False):
                    ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                    Quartz.CGEventKeyboardSetUnicodeString(ev, n, chunk)
                    self._post(ev)
                time.sleep(0.012)
            if i < len(lines) - 1:
                self.key("return")


def _chunks(s: str, n: int):
    for i in range(0, len(s), n):
        yield s[i : i + n]


class DryRunExecutor:
    """Prints instead of acting. For trying a new model safely."""

    def __init__(self, log=print):
        self.log = log

    def execute(self, action: Action, point) -> None:
        where = f" at ({point[0]:.0f}, {point[1]:.0f}) pt" if point else ""
        self.log(f"   (dry run) would {action.describe()}{where}")

    def press_element(self, ref) -> bool:
        return False
