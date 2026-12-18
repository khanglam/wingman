"""How the agent shares the Mac with you: it must not fight you for the cursor and keyboard.

Most work goes through the background lane (lanes.py) and never touches your cursor or focus; for that, what you
do does not matter. Two policies cover the rest:

- ForegroundPolicy: before the agent takes the real cursor/keyboard (a click on a canvas, a double click), it
  waits for a quiet moment if you were just typing or moving the mouse (up to a few seconds, then it goes ahead
  and says so; not for a Reactive model's clicks, whose caller decides alone: only_if), announces it, and for a
  short while afterwards treats your input as taking over: you move the mouse, the skill pauses instead of
  wrestling with you. Background-lane work never arms this. All of this needs the input watcher: with it off, or
  switched off by macOS during the action, nothing uses the real cursor or keyboard at all (lanes.Driver.watcher,
  wired here by mac_executor), so it never goes ahead without seeing you.
- UncoverPolicy: Chrome stops painting a fully covered window and builds no page tree for pages loaded while
  covered (docs/experiments.md), so the agent would act on a stale picture. Before working in such a window it
  brings it forward once per task ("auto", the default: correctness beats non-interference), asks ("ask"), or
  only warns that results may be stale ("never").
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Callable

from wingman.lanes import Yielded

UNCOVER_MODES = ("auto", "ask", "never")


class ForegroundPolicy:
    def __init__(self, control, quiet: float = 1.5, max_wait: float = 5.0, guard: float = 3.0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        """quiet: how long you must have been idle; max_wait: the longest it waits for that; guard: how long after
        a foreground action your input pauses the agent."""
        self.control = control
        self.quiet, self.max_wait, self.guard = quiet, max_wait, guard
        self.clock, self.sleep = clock, sleep
        self.log: Callable[[str], None] = lambda line: None
        self.status: Callable[[str, str], None] = lambda state, detail: None
        self.where: Callable[[], str] = lambda: ""  # the window it is about to act in (set by the session)
        self._last_used = float("-inf")
        self._only_if: Callable[[], str] | None = None

    @contextmanager
    def only_if(self, blocked: Callable[[], str]):
        """While inside: the caller decides. Just before the cursor or keyboard is used, blocked() says why not
        ("" if it may) and a reason calls the action off (lanes.Yielded); nothing waits for a quiet moment and
        nothing goes ahead anyway. The Reactive model's clicks with your cursor (one authority: the engine's rule,
        live/engine_frames.py _cursor_click)."""
        before, self._only_if = self._only_if, blocked
        try:
            yield
        finally:
            self._only_if = before

    def attach(self, log: Callable[[str], None], status: Callable[[str, str], None]) -> None:
        self.log, self.status = log, status

    def wait_for_quiet(self) -> bool:
        """Wait until you have been idle for `quiet` seconds. False if you kept going for `max_wait` seconds. A moment
        the input watcher was switched off by macOS is not idle: what you did then was not seen."""
        deadline = self.clock() + self.max_wait
        while min(self.control.user_quiet_for(), time.monotonic() - getattr(self.control, "lost_at", 0.0)) < self.quiet:
            if self.control.killed.is_set() or self.control.paused.is_set():
                return True  # a stop is coming anyway; don't hold it up
            if self.clock() >= deadline:
                return False
            self.sleep(0.05)
        return True

    def before_foreground(self, kind: str, method: str) -> None:
        """The executor's on_foreground hook: called just before the real cursor or keyboard is used."""
        if self._only_if is not None and (why := self._only_if()):
            raise Yielded(why)
        stretch = self.clock() - self._last_used < self.guard  # already announced in this stretch
        if not stretch:
            where = self.where()
            place = f' in "{where}"' if where else ""
            if self._only_if is not None or self.wait_for_quiet():
                self.log(f"✋ using your cursor/keyboard for a moment{place} ({kind}: {method})")
            else:
                self.log(f"✋ you kept working; using your cursor/keyboard anyway for one {kind}{place} ({method})")
            self.status("acting", "using your cursor for a moment")
        self.control.mark_acting(0.1)  # the activation itself is not you taking over
        self.control.guard_foreground(self.guard)
        self._last_used = self.clock()


def mac_executor(control, foreground: ForegroundPolicy):
    """The real executor, wired to the input watcher (its events are not you) and to the foreground policy."""
    from wingman.executor import MacExecutor

    def his_input(since: float) -> bool | None:  # monotonic, as open_in's clock; unknown while the watcher is off
        return None if control.unobserved(since) else control.last_user_input > since

    return MacExecutor(on_acting=control.mark_acting, on_foreground=foreground.before_foreground,
                       watcher=control.unobserved, his_input=his_input)


class UncoverPolicy:
    def __init__(self, mode: str = "auto", covered: Callable[[int], bool] | None = None,
                 bring_forward: Callable[[int], bool] | None = None, ask: Callable[[str, str], bool] | None = None,
                 foreground: ForegroundPolicy | None = None):
        if mode not in UNCOVER_MODES:
            raise ValueError(f"uncover_target must be one of {UNCOVER_MODES}, got {mode!r}")
        self.mode = mode
        self.covered = covered or covered_chromium_window
        self.bring_forward = bring_forward or bring_window_forward
        self.ask = ask or (lambda description, reason: False)
        self.foreground = foreground
        self.log: Callable[[str], None] = lambda line: None
        self.status: Callable[[str, str], None] = lambda state, detail: None
        self._handled = False  # once per task

    def attach(self, log: Callable[[str], None], status: Callable[[str, str], None]) -> None:
        self.log, self.status = log, status

    def new_task(self) -> None:
        self._handled = False

    def check(self, pid: int | None, app: str = "", may_raise: bool = True, window: int | None = None) -> bool:
        """Before a pass or a skill run. True if the window was brought forward. may_raise False (Background mode):
        only warn, as with "never". `window`: the number of the window the task works in; that window is the one
        checked and brought forward (not the app's front or focused window, which may be his own window of the same
        browser). None: the app's front window, as before."""
        if pid is None or self._handled:
            return False
        which = {} if window is None else {"window": window}
        try:
            if not self.covered(pid, **which):
                return False
        except Exception:  # noqa: BLE001 - cannot tell: carry on as if visible
            return False
        self._handled = True
        name = app or "the app"
        why = "it is covered, and a covered Chrome window stops updating"
        if may_raise and self.mode == "ask" and not self.ask(f"bring {name}'s window to the front", why):
            self.mode_never_message(name)
            return False
        if self.mode == "never" or not may_raise:
            self.mode_never_message(name)
            return False
        if self.foreground is not None:
            self.foreground.wait_for_quiet()
        self.log(f"🪟 bringing {name} forward: {why}")
        try:
            return bool(self.bring_forward(pid, **which))
        except Exception as e:  # noqa: BLE001 - work on, warned
            self.log(f"⚠️  could not bring {name} forward: {e}")
            return False

    def mode_never_message(self, name: str) -> None:
        self.log(f"⚠️  {name}'s window is covered: what I see there may be out of date")
        self.status("covered", f"{name}'s window is covered: results may be stale")


def covered_chromium_window(pid: int, window: int | None = None) -> bool:
    """True when `pid` is a Chromium browser whose window (number `window`, else its front one) is fully covered by
    another window."""
    from AppKit import NSRunningApplication

    from wingman.pixels import CHROMIUM_BUNDLES, WindowPixels

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None or str(app.bundleIdentifier() or "") not in CHROMIUM_BUNDLES:
        return False
    wp = WindowPixels(pid, follow=window is not None)
    wp._wid = window  # followed: that window and no other
    found = wp.window()
    return found is not None and wp.fully_covered(*found)


def raise_window(pid: int, title: str) -> bool:
    """Raise the window of `pid` whose title contains `title`, and make the app active. False if there is none."""
    from AppKit import NSRunningApplication
    from ApplicationServices import (AXUIElementCopyAttributeValue, AXUIElementCreateApplication,
                                     AXUIElementPerformAction)

    err, windows = AXUIElementCopyAttributeValue(AXUIElementCreateApplication(pid), "AXWindows", None)
    for window in (windows or []) if err == 0 else []:
        err, name = AXUIElementCopyAttributeValue(window, "AXTitle", None)
        if err == 0 and title.lower() in str(name or "").lower():
            AXUIElementPerformAction(window, "AXRaise")
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is not None and not app.isTerminated():
                app.activateWithOptions_(0)
                time.sleep(0.3)  # Chrome builds the page tree ~0.26 s after the window becomes visible
            return True
    return False


def bring_window_forward(pid: int, window: int | None = None) -> bool:
    """Raise the window numbered `window` (else the app's focused or main window) and make the app active. False,
    nothing raised, when that window is not among the app's windows (his own window is never raised instead)."""
    from AppKit import NSRunningApplication
    from ApplicationServices import (AXUIElementCopyAttributeValue, AXUIElementCreateApplication,
                                     AXUIElementPerformAction)

    from wingman.perception import window_number

    app_el = AXUIElementCreateApplication(pid)
    if window is not None:
        err, windows = AXUIElementCopyAttributeValue(app_el, "AXWindows", None)
        mine = next((w for w in (windows or []) if window_number(w) == window), None) if err == 0 else None
        if mine is None:
            return False
        AXUIElementPerformAction(mine, "AXRaise")
    for attr in () if window is not None else ("AXFocusedWindow", "AXMainWindow"):
        err, focused = AXUIElementCopyAttributeValue(app_el, attr, None)
        if err == 0 and focused is not None:
            AXUIElementPerformAction(focused, "AXRaise")
            break
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is None or app.isTerminated():
        return False
    app.activateWithOptions_(0)
    time.sleep(0.3)  # Chrome builds the page tree ~0.26 s after the window becomes visible
    return True
