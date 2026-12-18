"""Clicks and keys of a Reactive model with his real cursor (docs/handoff.md section 7): never on Wingman's own
windows, one authority for "he is active", every decision checked against the window now, drops counted and logged,
keys only to the watched window and only the configured key, his input seen around Wingman's own clicks. Fakes only:
no window server, no input events, no model."""

import time

from test_engine import GREEN, RED, ColourBrain, engine, page

from wingman.actions import Action
from wingman.control import Control
from wingman.live import own_windows
from wingman.live.engine import Frame, Knobs, Shot, _TaskState
from wingman.perception import Observation as Read


def cursor_engine(**kw):
    clicks = []
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(real_cursor=True), control=kw.pop("control", Control()),
                                   **kw)
    app.click_at = lambda point, pid, button="left", count=1: clicks.append(point)
    e.control.last_user_input = time.monotonic() - 10  # he has left the mouse alone
    st = _TaskState("g", 42, "Google Chrome", time.monotonic(), run=1)
    frame = Frame(1, page(GREEN, 10, 10), None, time.monotonic(), 0, True, False)
    return e, st, frame, clicks, logs, records


# --- gap 1: a click with his cursor never lands on a Wingman window


def test_a_click_on_wingmans_own_window_is_refused_with_one_plain_line():
    e, st, frame, clicks, logs, _ = cursor_engine()
    e.own_window_at = lambda point: "Wingman" if point[0] < 100 else ""
    read = Read("Google Chrome", [], pid=42)
    for _ in range(3):
        out = e._cursor_click(st, Action("click_at", x=50, y=50), read, frame)
        assert out.startswith("not done") and "Wingman's own window" in out
    assert clicks == [] and st.cursor_at is None  # never clicked, never took the cursor
    assert sum("Wingman's own window" in line for line in logs) == 1
    assert e._cursor_click(st, Action("click_at", x=150, y=50), read, frame) == "ok"
    assert clicks == [(150.0, 50.0)]


def test_a_window_list_that_cannot_be_read_refuses_the_click():
    e, st, frame, clicks, logs, _ = cursor_engine()

    def broken(point):
        raise RuntimeError("no window server")

    e.own_window_at = broken
    out = e._cursor_click(st, Action("click_at", x=50, y=50), Read("Google Chrome", [], pid=42), frame)
    assert out.startswith("not done") and "cannot tell" in out and clicks == []


def test_own_windows_are_this_process_visible_windows_under_the_point_and_not_click_through_ones():
    infos = [
        {"kCGWindowOwnerPID": 7, "kCGWindowNumber": 1, "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 50, "Height": 50}},
        {"kCGWindowOwnerPID": 9, "kCGWindowNumber": 2, "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 500, "Height": 500},
         "kCGWindowAlpha": 0},  # hidden
        {"kCGWindowOwnerPID": 9, "kCGWindowNumber": 3, "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 500, "Height": 500}},
        {"kCGWindowOwnerPID": 9, "kCGWindowNumber": 4, "kCGWindowName": "Settings",
         "kCGWindowBounds": {"X": 600, "Y": 0, "Width": 100, "Height": 100}},
    ]
    assert own_windows.own_window_in(infos, (10, 10), pid=9, passive={3}) == ""  # another app; hidden; passive
    assert own_windows.own_window_in(infos, (10, 10), pid=9) == "Wingman's panel"
    assert own_windows.own_window_in(infos, (650, 50), pid=9) == "Settings"
    assert own_windows.own_window_in(infos, (700, 50), pid=9) == ""  # the right edge is outside
