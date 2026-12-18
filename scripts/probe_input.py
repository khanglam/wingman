"""Re-measure what the background input lane can do on this Mac, and print a results table.

    uv run python scripts/probe_input.py [--trials 20] [--foreground] [--skip-native]

Run it after a macOS update, or point it at a new kind of target, before trusting lanes.py's choices. It never
touches your windows: it starts its own Chrome (separate profile, so its pid only owns the test page), a new
TextEdit document, and Calculator only if Calculator is not already running; it closes exactly those
afterwards, discarding the document. The app you are in stays in front (it is put back after each launch).

--foreground also runs the few foreground-lane rows: they bring the test Chrome window to the front for about
a second, move the pointer and put it back.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import Quartz
from AppKit import NSDate, NSRunLoop, NSRunningApplication, NSWorkspace
from ApplicationServices import (AXUIElementCopyAttributeValue, AXUIElementCreateApplication, AXUIElementPerformAction,
                                 AXUIElementSetAttributeValue, AXValueCreate, AXValueGetValue, kAXValueCFRangeType,
                                 kAXValueCGPointType, kAXValueCGSizeType)

from wingman.actions import Action
from wingman.executor import WINGMAN_TAG, MacExecutor
from wingman.perception import MacObserver
from wingman.pixels import WindowPixels, close

PAGE = Path(__file__).with_name("probe_page.html")
NEW_DOC = 'tell application "TextEdit" to get name of (make new document)'


@dataclass
class Row:
    capability: str
    works: str  # yes / no / partly / n/a
    cursor_moved: str = "no"
    focus_changed: str = "no"
    latency: list[float] = field(default_factory=list)
    notes: str = ""

    def median(self) -> str:
        return f"{statistics.median(self.latency):.1f} ms" if self.latency else "-"


# --- small helpers ---

def pump(s: float = 0.01) -> None:
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(s))


def front() -> int:
    pump()
    return int(NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier())


def cursor() -> tuple[float, float]:
    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return round(p.x, 1), round(p.y, 1)


def ax(el, attr):
    err, v = AXUIElementCopyAttributeValue(el, attr, None)
    return v if err == 0 else None


def find(el, pred, depth=40):
    if pred(el):
        return el
    if depth <= 0:
        return None
    for c in ax(el, "AXChildren") or []:
        if (r := find(c, pred, depth - 1)) is not None:
            return r
    return None


def frame(el) -> tuple[float, float, float, float]:
    _, p = AXValueGetValue(ax(el, "AXPosition"), kAXValueCGPointType, None)
    _, s = AXValueGetValue(ax(el, "AXSize"), kAXValueCGSizeType, None)
    return p.x, p.y, s.width, s.height


def activate(pid: int) -> None:
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is not None:
        app.activateWithOptions_(0)
        for _ in range(50):
            if front() == pid:
                return
            time.sleep(0.02)


def pids(bundle: str) -> set[int]:
    pump()
    return {int(a.processIdentifier()) for a in NSWorkspace.sharedWorkspace().runningApplications()
            if str(a.bundleIdentifier() or "") == bundle}


def wait_new(bundle: str, before: set[int], timeout: float = 10) -> int:
    end = time.time() + timeout
    while time.time() < end:
        if new := pids(bundle) - before:
            return new.pop()
        time.sleep(0.1)
    raise RuntimeError(f"{bundle} did not start")


def post_key(pid: int | None, code: int, down: bool, flags: int = 0, text: str | None = None) -> None:
    e = Quartz.CGEventCreateKeyboardEvent(None, code, down)
    Quartz.CGEventSetFlags(e, flags)
    if text is not None:
        Quartz.CGEventKeyboardSetUnicodeString(e, len(text.encode("utf-16-le")) // 2, text)
    Quartz.CGEventSetIntegerValueField(e, Quartz.kCGEventSourceUserData, WINGMAN_TAG)
    if pid is None:
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, e)
    else:
        Quartz.CGEventPostToPid(pid, e)


def post_mouse_click(pid: int, point, wid: int | None) -> None:
    for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        e = Quartz.CGEventCreateMouseEvent(None, kind, point, Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(e, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventSetIntegerValueField(e, Quartz.kCGEventSourceUserData, WINGMAN_TAG)
        if wid is not None:
            Quartz.CGEventSetIntegerValueField(e, Quartz.kCGMouseEventWindowUnderMousePointer, wid)
            Quartz.CGEventSetIntegerValueField(
                e, Quartz.kCGMouseEventWindowUnderMousePointerThatCanHandleThisEvent, wid)
        Quartz.CGEventPostToPid(pid, e)
        time.sleep(0.02)


def focus(ex: MacExecutor, pid: int, el) -> bool:
    """Focus `el` in its window, made main for it (in the probe's own app, so nothing of yours is put back)."""
    with ex.backend.key_target(ex.backend.inspect(pid, el, None)) as ok:
        return ok


def wait_until(pred, timeout: float = 2.0, step: float = 0.003):
    end = time.time() + timeout
    while time.time() < end:
        if (v := pred()) not in (None, False):
            return v
        time.sleep(step)
    return None


def moved(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return abs(a[0] - b[0]) > 1.5 or abs(a[1] - b[1]) > 1.5  # warping back lands on a whole pixel


class Watch:
    """Records cursor and frontmost app around an action."""

    def __enter__(self):
        self.c0, self.f0 = cursor(), front()
        return self

    def __exit__(self, *exc):
        self.cursor_moved = moved(self.c0, cursor())
        self.focus_changed = front() != self.f0

    def fill(self, row: Row) -> Row:
        row.cursor_moved = "YES" if self.cursor_moved else "no"
        row.focus_changed = "YES" if self.focus_changed else "no"
        return row


# --- the test Chrome ---

class ChromePage:
    def __init__(self, tmp: Path):
        self.profile = tmp / "chrome-profile"
        before = pids("com.google.Chrome")
        user_front = front()
        subprocess.run(["open", "-na", "Google Chrome", "--args", f"--user-data-dir={self.profile}", "--no-first-run",
                        "--no-default-browser-check", "--force-renderer-accessibility", "--new-window",
                        "--window-position=200,200", "--window-size=760,520", PAGE.as_uri()], check=True)
        self.pid = wait_new("com.google.Chrome", before)
        self.app = AXUIElementCreateApplication(self.pid)
        self.win = wait_until(self._find_window, 15, 0.1)
        if self.win is None or wait_until(lambda: self.el("range"), 10, 0.1) is None:
            raise RuntimeError("test page did not load (or its Accessibility tree was not built)")
        activate(user_front)
        time.sleep(0.3)

    def _find_window(self):
        return next((w for w in ax(self.app, "AXWindows") or [] if str(ax(w, "AXTitle") or "").startswith("WTP")), None)

    def el(self, dom_id: str):
        return find(self.win, lambda e: ax(e, "AXDOMIdentifier") == dom_id)

    def state(self) -> dict:
        t = str(ax(self.win, "AXTitle") or "")
        try:
            return json.loads(t[4:].rsplit(" - ", 1)[0])
        except ValueError:
            return {}

    def window_id(self) -> int | None:
        found = WindowPixels(self.pid, "WTP").window()
        return found[0] if found else None

    def close(self) -> None:
        import os
        import signal

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(self.pid)
        if app is not None:
            app.terminate()
        if wait_until(lambda: app is None or app.isTerminated(), 3, 0.1) is None:
            os.kill(self.pid, signal.SIGTERM)  # terminate was ignored once (frontmost, after a foreground run)
            time.sleep(1.0)
        shutil.rmtree(self.profile, ignore_errors=True)


def chrome_rows(page: ChromePage, ex: MacExecutor, trials: int, foreground: bool) -> list[Row]:
    rows: list[Row] = []
    pid = page.pid
    covered = WindowPixels(pid, "WTP")
    found = covered.window()
    is_covered = bool(found and covered.fully_covered(*found))
    where = "test window fully covered" if is_covered else "test window visible (app in background)"
    print(f"Chrome pid {pid}: {where}")

    def page_changed(key, before):
        return lambda: page.state().get(key) != before or None

    # mouse and wheel posted to the pid
    cx, cy, cw, ch = frame(page.el("cv"))
    wid = page.window_id()
    for label, w in (("mouse click posted to pid (canvas)", None),
                     ("mouse click to pid + window-under-pointer fields", wid)):
        arrived = 0
        with Watch() as watch:
            for i in range(3):
                n0 = page.state().get("n", 0)
                post_mouse_click(pid, (cx + 30 + i * 10, cy + 30), w)
                arrived += bool(wait_until(lambda: page.state().get("n", 0) > n0, 0.5))
        rows.append(watch.fill(Row(f"Chrome: {label}", "yes" if arrived == 3 else "no" if not arrived else "partly",
                                   notes=f"{arrived}/3 arrived")))
    sx, sy, sw, sh = frame(page.el("scroller"))
    w0 = page.state().get("ev", {}).get("wheel", 0)
    e = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, -3)
    Quartz.CGEventSetLocation(e, (sx + 50, sy + 40))
    Quartz.CGEventSetIntegerValueField(e, Quartz.kCGEventSourceUserData, WINGMAN_TAG)
    Quartz.CGEventPostToPid(pid, e)
    got = wait_until(lambda: page.state().get("ev", {}).get("wheel", 0) > w0, 0.5)
    rows.append(Row("Chrome: scroll wheel posted to pid", "yes" if got else "no"))

    # AXPress
    for dom_id, label in (("btn", "AXPress <button>"), ("divbtn", "AXPress <div onclick>")):
        lat = []
        with Watch() as watch:
            for _ in range(trials):
                before = page.state().get("v", {}).get("hitt")
                t0 = time.time() * 1000
                ex.press_element(page.el(dom_id))
                if wait_until(lambda: page.state().get("v", {}).get("hitt") != before):
                    lat.append(page.state()["v"]["hitt"] - t0)
        rows.append(watch.fill(Row(f"Chrome: {label}", "yes" if len(lat) == trials else "partly" if lat else "no",
                                   latency=lat, notes="page handler time - call time; click lands at element corner")))
    t = ex.backend.inspect(pid, None, (cx + 100, cy + 50))
    from wingman.lanes import plan

    rows.append(Row("Chrome: click at a point on <canvas>", "no", notes=f"canvas offers {list(t.actions)}; "
                    f"plan = {plan('click', t)} (foreground)"))
    s0 = page.state().get("ev", {}).get("contextmenu", 0)
    with Watch() as watch:
        ex.backend.perform(page.el("cv"), "AXShowMenu")
        got = wait_until(lambda: page.state().get("ev", {}).get("contextmenu", 0) > s0, 1)
    post_key(pid, 53, True); post_key(pid, 53, False)
    rows.append(watch.fill(Row("Chrome: right click as AXShowMenu", "yes" if got else "no",
                               notes="contextmenu event at the element, not a point")))

    # text
    lat, reacted = [], 0
    with Watch() as watch:
        for i in range(trials):
            AXUIElementSetAttributeValue(page.el("plain"), "AXValue", "")
            AXUIElementSetAttributeValue(page.el("react"), "AXValue", "")
            time.sleep(0.05)
            text = f"value {i} é"
            t0 = time.time() * 1000
            o = ex.execute(Action("type", text=text), None, pid=pid, ref=page.el("plain"))
            if wait_until(lambda: page.state().get("v", {}).get("plain") == text):
                lat.append(page.state()["v"]["inputt"] - t0)
            ex.execute(Action("type", text=text), None, pid=pid, ref=page.el("react"))
            reacted += bool(wait_until(lambda: page.state().get("v", {}).get("react_onchange") == text, 1))
    rows.append(watch.fill(Row("Chrome: type into empty field (AXValue)", "yes" if len(lat) == trials else "partly",
                               latency=lat, notes=f"method {o.method}; input event fired; React-style onChange "
                               f"{reacted}/{trials}")))
    lat = []
    with Watch() as watch:
        for i in range(max(3, trials // 4)):
            AXUIElementSetAttributeValue(page.el("plain"), "AXValue", "x")
            time.sleep(0.05)
            text = "typed text 0123456789 ü"
            t0 = time.time()
            o = ex.execute(Action("type", text=text), None, pid=pid, ref=page.el("plain"))
            if wait_until(lambda: text in page.state().get("v", {}).get("plain", ""), 3):
                lat.append((time.time() - t0) * 1000)
    rows.append(watch.fill(Row("Chrome: type into non-empty field (keys to pid, 1 char/event)",
                               "yes" if lat else "no", latency=lat,
                               notes=f"method {o.method}; {len(text)} chars, time until the page has all of them")))
    AXUIElementSetAttributeValue(page.el("plain"), "AXValue", "")
    with ex.backend.key_target(ex.backend.inspect(pid, page.el("plain"), None)):
        post_key(pid, 0, True, text="Hello"); post_key(pid, 0, False, text="Hello")
    time.sleep(0.4)
    got = page.state().get("v", {}).get("plain", "")
    rows.append(Row("Chrome: multi-character unicode key event", "partly" if got else "no",
                    notes=f"'Hello' in one event gave {got!r}"))
    AXUIElementSetAttributeValue(page.el("plain"), "AXValue", "old")
    time.sleep(0.05)
    with ex.backend.key_target(ex.backend.inspect(pid, page.el("plain"), None)):
        post_key(pid, 0, True, 0x100000); post_key(pid, 0, False, 0x100000)
        ex.backend.type_chars(pid, "Z")
    time.sleep(0.4)
    got = page.state().get("v", {}).get("plain", "")
    rows.append(Row("Chrome: cmd+a posted to pid", "yes" if got == "Z" else "no",
                    notes=f"field became {got!r}; keydown reaches JS, menu key equivalent does not run"))

    # keys
    focus(ex, pid, page.el("btn"))
    lat = []
    with Watch() as watch:
        for _ in range(trials):
            n0 = page.state().get("ev", {}).get("keydown", 0)
            t0 = time.time() * 1000
            ex.execute(Action("key", keys="x"), None, pid=pid)
            if wait_until(lambda: page.state().get("ev", {}).get("keydown", 0) > n0):
                lat.append(page.state()["lt"] - t0)
    rows.append(watch.fill(Row("Chrome: single key to pid", "yes" if len(lat) == trials else "partly", latency=lat,
                               notes="keydown timestamp - call time")))
    durations = []
    with Watch() as watch:
        for _ in range(3):
            o = ex.key_down("w", pid=pid)
            time.sleep(0.5)
            ex.key_up("w", pid=pid)
            time.sleep(0.2)
            durations.append(page.state().get("dur", {}).get("w"))
    reps = page.state().get("rep", {}).get("w", 0)
    rows.append(watch.fill(Row("Chrome: held key 500 ms (key_down/key_up)", "yes" if all(durations) else "no",
                               notes=f"page saw holds of {durations} ms, {reps} auto-repeats (none is normal: "
                               "the HID tap does not repeat synthetic keys either)")))
    ex.driver.held.max_hold = 0.3
    ex.key_down("j", pid=pid)
    time.sleep(0.8)
    ex.driver.held.max_hold = 5.0
    released = page.state().get("dur", {}).get("j")
    rows.append(Row("Chrome: auto-release of a forgotten held key", "yes" if released else "no",
                    notes=f"page saw a {released} ms hold (max_hold 300 ms, watcher polls every 50 ms)"))

    # scrolling
    y0 = frame(page.el("deep"))[1]
    with Watch() as watch:
        o = ex.execute(Action("scroll", dy=-5), (sx + 50, sy + 40), pid=pid)
        moved = wait_until(lambda: frame(page.el("deep"))[1] != y0 or None, 1.5)
    rows.append(watch.fill(Row("Chrome: scroll at a point (arrow keys to pid)", "yes" if moved else "no",
                               notes=f"method {o.method}; {where}" + ("" if moved else
                               "; keyboard scrolling of a fully covered window waits until it is visible again"))))
    y0 = frame(page.el("deep"))[1]
    with Watch() as watch:
        ok = ex.backend.perform(page.el("deep"), "AXScrollToVisible")
        moved = wait_until(lambda: frame(page.el("deep"))[1] != y0 or None, 1.0)
    rows.append(watch.fill(Row("Chrome: AXScrollToVisible (element inside a scrolled div)",
                               "yes" if moved else "no" if not ok else "partly", notes=f"element y {y0} -> "
                               f"{frame(page.el('deep'))[1]}")))

    # select, range
    lat = []
    with Watch() as watch:
        for word in ("Large", "Medium", "Small"):
            t0 = time.time() * 1000
            ex.select_option(page.el("sel"), word, pid=pid)
            if wait_until(lambda: page.state().get("sel") == word, 3):
                lat.append(page.state()["v"].get("chgt", t0) - t0)
    rows.append(watch.fill(Row("Chrome: choose <select> option (focus + type its name)",
                               "yes" if len(lat) == 3 else "partly" if lat else "no", latency=lat,
                               notes="AXValue on the select returns OK but does nothing; its options are not in the "
                               "AX tree while closed")))
    v0 = page.state().get("v", {}).get("range")
    with Watch() as watch:
        o = ex.adjust(page.el("range"), 2, pid=pid)
        got = wait_until(lambda: page.state().get("v", {}).get("range") not in (None, v0) or None, 1)
    rows.append(watch.fill(Row("Chrome: range input AXIncrement", "yes" if got else "no",
                               notes="setting AXValue on it returns OK but does nothing")))

    # seeing it
    wp = WindowPixels(pid, "WTP")
    for nominal in (False, True):
        wp.nominal = nominal
        lat = []
        for _ in range(trials):
            t0 = time.perf_counter()
            f = wp.grab()
            f.pixel(cx + 20, cy + 20)
            lat.append((time.perf_counter() - t0) * 1000)
        rows.append(Row(f"Chrome: capture window {'1x' if nominal else 'native'} + pixel read", "yes", latency=lat,
                        notes=f"{f.rgb.shape[1]}x{f.rgb.shape[0]} px; ~{1000 / statistics.median(lat):.0f} Hz max; "
                        f"stale_risk={f.stale_risk}"))
    wp.nominal = False
    lat = []
    for _ in range(trials):
        t0 = time.perf_counter()
        f = wp.grab((cx, cy, 60, 60))
        lat.append((time.perf_counter() - t0) * 1000)
    rows.append(Row("Chrome: capture 60x60 pt region of the window", "yes", latency=lat, notes=f"{f.rgb.shape[:2]} px"))
    focus(ex, pid, find(page.win, lambda e: ax(e, "AXRole") == "AXWebArea"))
    fresh = []
    for ch, rgb in (("g", (0, 255, 0)), ("b", (0, 0, 255)), ("r", (255, 0, 0))):
        t0 = time.time()
        post_key(pid, 0, True, text=ch); post_key(pid, 0, False, text=ch)
        ok = wait_until(lambda: close(wp.grab().pixel(cx + 20, cy + 20), rgb, 60), 1.5, 0.01)
        fresh.append(f"{ch}:{round((time.time() - t0) * 1000) if ok else 'stale'}")
    rows.append(Row("Chrome: captured pixels follow a canvas repaint", "yes" if "stale" not in str(fresh) else "no",
                    notes=f"key->pixel ms {fresh}; {where}"))
    obs = MacObserver()
    obs.observe(vision=False, pid=pid)
    lat = []
    for _ in range(trials):
        t0 = time.perf_counter()
        o = obs.observe(vision=False, pid=pid)
        lat.append((time.perf_counter() - t0) * 1000)
    rows.append(Row("Chrome: Accessibility read (MacObserver.observe, no vision)", "yes", latency=lat,
                    notes=f"{len(o.elements)} elements"))

    if foreground:
        rows += chrome_foreground_rows(page, ex)
    return rows


def chrome_foreground_rows(page: ChromePage, ex: MacExecutor) -> list[Row]:
    rows = []
    cx, cy, cw, ch = frame(page.el("cv"))
    c0, f0 = cursor(), front()
    t0 = time.time()
    o = ex.execute(Action("click", x=0, y=0), (cx + 77, cy + 33), pid=page.pid)
    dt = (time.time() - t0) * 1000
    got = wait_until(lambda: (page.state().get("cv") or [[None]])[-1][:2], 1)
    rows.append(Row("Chrome: click at canvas point (foreground lane)", "yes" if got else "no",
                    "moved, put back" if not moved(c0, cursor()) else "YES (not restored)",
                    "restored" if front() == f0 else "YES",
                    [dt], f"method {o.method}, lane {o.lane}; page got canvas offset {got} for (77, 33)"))
    return rows


# --- native apps ---

class TextEditDoc:
    def __init__(self):
        self.launched = not pids("com.apple.TextEdit")
        user_front = front()
        self.name = subprocess.run(["osascript", "-e", NEW_DOC], capture_output=True, text=True,
                                   check=True).stdout.strip()
        self.pid = next(iter(pids("com.apple.TextEdit")))
        self.app = AXUIElementCreateApplication(self.pid)
        self.win = wait_until(lambda: next((w for w in ax(self.app, "AXWindows") or []
                                            if ax(w, "AXTitle") == self.name), None), 5, 0.1)
        self.text = find(self.win, lambda e: ax(e, "AXRole") == "AXTextArea")
        if front() != user_front:
            activate(user_front)

    def value(self) -> str:
        return str(ax(self.text, "AXValue") or "")

    def close(self) -> None:
        subprocess.run(["osascript", "-e", f'tell application "TextEdit" to close (every document whose name is '
                        f'"{self.name}") saving no'], capture_output=True)
        for extra in getattr(self, "extra_docs", []):
            subprocess.run(["osascript", "-e", f'tell application "TextEdit" to close (every document whose name is '
                            f'"{extra}") saving no'], capture_output=True)
        if self.launched:
            subprocess.run(["osascript", "-e", 'tell application "TextEdit" to quit saving no'], capture_output=True)


def textedit_rows(doc: TextEditDoc, ex: MacExecutor, trials: int, user_front: int) -> list[Row]:
    rows, pid = [], doc.pid
    lat = []
    with Watch() as watch:
        for i in range(trials):
            AXUIElementSetAttributeValue(doc.text, "AXValue", "")
            t0 = time.time()
            o = ex.execute(Action("type", text=f"hello {i}"), None, pid=pid, ref=doc.text)
            if wait_until(lambda: doc.value() == f"hello {i}"):
                lat.append((time.time() - t0) * 1000)
    rows.append(watch.fill(Row("TextEdit: type into empty text view (AXValue)",
                               "yes" if len(lat) == trials else "partly",
                               latency=lat, notes=f"method {o.method}; until AX reads it back")))
    lat = []
    with Watch() as watch:
        for i in range(trials):
            AXUIElementSetAttributeValue(doc.text, "AXValue", "start")
            AXUIElementSetAttributeValue(doc.text, "AXSelectedTextRange", AXValueCreate(kAXValueCFRangeType, (5, 0)))
            t0 = time.time()
            o = ex.execute(Action("type", text=" more"), None, pid=pid, ref=doc.text)
            if wait_until(lambda: doc.value() == "start more"):
                lat.append((time.time() - t0) * 1000)
    rows.append(watch.fill(Row("TextEdit: insert at caret (AXSelectedText)", "yes" if len(lat) == trials else "partly",
                               latency=lat, notes=f"method {o.method}")))
    AXUIElementSetAttributeValue(doc.text, "AXValue", "")
    focus(ex, pid, doc.text)
    t0 = time.time()
    ex.backend.type_chars(pid, "keys wörld 123")
    ok = wait_until(lambda: doc.value() == "keys wörld 123")
    rows.append(Row("TextEdit: keys to pid, 1 char/event", "yes" if ok else "no",
                    latency=[(time.time() - t0) * 1000] if ok else []))
    AXUIElementSetAttributeValue(doc.text, "AXValue", "")
    post_key(pid, 0, True, text="Hello"); post_key(pid, 0, False, text="Hello")
    got = wait_until(lambda: doc.value() == "Hello", 1)
    rows.append(Row("TextEdit: multi-character unicode key event", "yes" if got else "no"))

    # keys follow AXMain, not AXFocused
    other = subprocess.run(["osascript", "-e", NEW_DOC], capture_output=True, text=True).stdout.strip()
    doc.extra_docs = [other]
    time.sleep(0.6)
    if front() != user_front:
        activate(user_front)
    other_win = wait_until(lambda: next((w for w in ax(doc.app, "AXWindows") or [] if ax(w, "AXTitle") == other), None))
    other_text = find(other_win, lambda e: ax(e, "AXRole") == "AXTextArea")
    AXUIElementSetAttributeValue(doc.text, "AXValue", "")
    AXUIElementSetAttributeValue(doc.text, "AXFocused", True)
    ex.backend.type_chars(pid, "a")
    time.sleep(0.3)
    went_other = str(ax(other_text, "AXValue") or "") == "a" and doc.value() == ""
    with Watch() as watch:
        with ex.backend.key_target(ex.backend.inspect(pid, doc.text, None)):
            ex.backend.type_chars(pid, "b")
            ok = wait_until(lambda: doc.value() == "b", 1)
    rows.append(watch.fill(Row("TextEdit: keys reach the window made AXMain (2 documents)", "yes" if ok else "no",
                               notes=f"AXFocused alone: key went to the other (main) window = {went_other}")))
    n0 = len(ax(doc.app, "AXWindows") or [])
    with Watch() as watch:
        o = ex.execute(Action("key", keys="cmd+n"), None, pid=pid)
        ok = wait_until(lambda: len(ax(doc.app, "AXWindows") or []) > n0, 2)
    if ok:
        names = subprocess.run(["osascript", "-e", 'tell application "TextEdit" to get name of every document'],
                               capture_output=True, text=True).stdout.strip().split(", ")
        doc.extra_docs += [n for n in names if n not in (doc.name, other)]
    rows.append(watch.fill(Row("TextEdit: cmd+n as the File > New menu item (AX)", "yes" if ok else "no",
                               notes=f"method {o.method}")))
    focus(ex, pid, doc.text)
    item = ex.backend.menu_item(pid, "A", [])
    rows.append(Row("TextEdit: cmd+a as menu item while app is in background", "no" if item is None else "yes",
                    notes="Select All is disabled while the app is inactive; key equivalent to pid does nothing too"))

    # scrolling via the scroll bar's arrow buttons
    AXUIElementSetAttributeValue(doc.text, "AXValue", "\n".join(f"line {i}" for i in range(400)))
    time.sleep(0.3)
    area = ax(doc.text, "AXParent")
    bar = ax(area, "AXVerticalScrollBar")
    v0 = ax(bar, "AXValue")
    with Watch() as watch:
        x, y, w, h = frame(doc.text)
        t0 = time.time()
        o = ex.execute(Action("scroll", dy=-10), (x + 40, y + 40), pid=pid, ref=doc.text)
        moved = wait_until(lambda: ax(bar, "AXValue") != v0 or None, 1)
    rows.append(watch.fill(Row("TextEdit: scroll (scroll bar arrow buttons)", "yes" if moved else "no",
                               latency=[(time.time() - t0) * 1000], notes=f"method {o.method}; value {v0} -> "
                               f"{ax(bar, 'AXValue')}")))
    AXUIElementSetAttributeValue(doc.text, "AXValue", "")

    pop = find(doc.win, lambda e: ax(e, "AXRole") == "AXPopUpButton" and ax(e, "AXDescription") == "style")
    if pop is not None:
        with Watch() as watch:
            t0 = time.time()
            o = ex.select_option(pop, "Bold", pid=pid)
            ok = wait_until(lambda: ax(pop, "AXValue") == "Bold", 1.5)
            dt = (time.time() - t0) * 1000
            ex.select_option(pop, "Regular", pid=pid)
            stuck = ex.backend.menu_open(pid)
        rows.append(watch.fill(Row("TextEdit: native pop-up button choose item", "yes" if ok else "no",
                                   latency=[dt] if ok else [], notes=f"method {o.method}; the menu shows on screen "
                                   f"for ~0.3 s; menu left open afterwards: {stuck}")))
    return rows


def calculator_rows(trials: int) -> list[Row]:
    if pids("com.apple.calculator"):
        return [Row("Calculator", "n/a", notes="already running (yours): skipped")]
    user_front = front()
    subprocess.run(["open", "-g", "-a", "Calculator"], check=True)
    pid = wait_new("com.apple.calculator", set())
    time.sleep(1.0)
    if front() != user_front:
        activate(user_front)
    app = AXUIElementCreateApplication(pid)
    rows = []
    try:
        win = wait_until(lambda: (ax(app, "AXWindows") or [None])[0], 5, 0.1)
        btn = lambda ident: find(win, lambda e: ax(e, "AXIdentifier") == ident)
        display = lambda: str(ax(find(win, lambda e: ax(e, "AXDescription") == "Edit field"), "AXValue"))

        def clear() -> None:  # the AllClear key turns into Clear once something is entered
            for _ in range(2):
                if (b := btn("AllClear") or btn("Clear")) is not None:
                    AXUIElementPerformAction(b, "AXPress")
            wait_until(lambda: display() == "0", 1)
        clear()
        x, y, w, h = frame(btn("Seven"))
        wid = WindowPixels(pid).window()[0]
        post_mouse_click(pid, (x + w / 2, y + h / 2), wid)
        time.sleep(0.4)
        rows.append(Row("Calculator: mouse click posted to pid", "yes" if display() == "7" else "no"))
        lat = []
        with Watch() as watch:
            for _ in range(trials):
                clear()
                t0 = time.time()
                AXUIElementPerformAction(btn("Eight"), "AXPress")
                if wait_until(lambda: display() == "8", 1):
                    lat.append((time.time() - t0) * 1000)
        rows.append(watch.fill(Row("Calculator: AXPress button", "yes" if len(lat) == trials else "partly",
                                   latency=lat, notes="until AX reads the display back")))
        clear()
        post_key(pid, 19, True); post_key(pid, 19, False)
        rows.append(Row("Calculator: key to pid", "yes" if wait_until(lambda: display() == "2", 1) else "no"))
        wp = WindowPixels(pid)
        before = wp.grab().rgb.astype(int)
        AXUIElementPerformAction(btn("Nine"), "AXPress")
        t0 = time.time()
        changed = wait_until(lambda: abs(wp.grab().rgb.astype(int) - before).mean() > 0.05, 1, 0.005)
        rows.append(Row("Calculator: covered-window capture shows the change", "yes" if changed else "no",
                        latency=[(time.time() - t0) * 1000] if changed else []))
        clear()
    finally:
        app_ = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app_ is not None:
            app_.terminate()
    return rows


def print_table(rows: list[Row]) -> None:
    head = ("capability", "background works?", "cursor moved?", "focus changed?", "median latency", "notes")
    data = [(r.capability, r.works, r.cursor_moved, r.focus_changed, r.median(), r.notes) for r in rows]
    widths = [max(len(str(x[i])) for x in [head, *data]) for i in range(5)]
    for line in [head, tuple("-" * w for w in widths) + ("-----",), *data]:
        print(" | ".join(str(c).ljust(widths[i]) if i < 5 else str(c) for i, c in enumerate(line)))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trials", type=int, default=20)
    ap.add_argument("--foreground", action="store_true", help="also run foreground-lane rows (takes the screen ~1 s)")
    ap.add_argument("--skip-native", action="store_true", help="only the Chrome rows")
    args = ap.parse_args()
    ex = MacExecutor()
    rows: list[Row] = []
    with tempfile.TemporaryDirectory(prefix="wingman-probe-") as tmp:
        page = ChromePage(Path(tmp))
        try:
            rows += chrome_rows(page, ex, args.trials, args.foreground)
        finally:
            ex.release_all_keys()
            page.close()
    if not args.skip_native:
        user_front = front()
        doc = TextEditDoc()
        try:
            rows += textedit_rows(doc, ex, args.trials, user_front)
        finally:
            doc.close()
        rows += calculator_rows(args.trials)
    print_table(rows)


if __name__ == "__main__":
    main()
