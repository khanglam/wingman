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


def watching() -> Control:
    """An input watcher whose event tap is running (start() succeeded), as on a Mac with Input Monitoring."""
    c = Control()
    c.tap_ok = True
    return c


def cursor_engine(**kw):
    clicks = []
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(real_cursor=True), control=kw.pop("control", watching()),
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


# --- gap 2: one authority for "he is active"


def _real_lane_engine():
    """The engine on the real executor and driver (lanes.Driver, MacExecutor) over a fake backend, with the
    etiquette's policy as its on_foreground hook, as live/app.py wires it."""
    from test_lanes import FakeBackend, button

    from wingman.etiquette import ForegroundPolicy
    from wingman.executor import MacExecutor

    class PressingBackend(FakeBackend):
        """MacBackend.hid_click's order: before_press() just before the mouse-down, then the press."""

        def hid_click(self, point, button, count, before_press=None):
            if before_press is not None:
                before_press()
            super().hid_click(point, button, count)

    e, st, frame, clicks, logs, records = cursor_engine()
    policy = ForegroundPolicy(e.control)  # the real 5 s wait-then-go-anyway, unless the engine decides
    policy.attach(logs.append, lambda state, detail: None)
    fb = PressingBackend(button())
    e.runner.executor = MacExecutor(backend=fb, on_foreground=policy.before_foreground)
    e.runner.mode = "drive"
    e.foreground = policy
    return e, st, frame, fb, logs, records


def test_his_input_while_the_app_is_brought_forward_calls_the_click_off_before_the_press():
    """The slow part (raise, activate, move) lies between the etiquette's hook and the mouse-down: input there
    still stops the press, also for an engine that was given no etiquette policy at all."""
    from contextlib import contextmanager

    for with_policy in (True, False):
        e, st, frame, fb, logs, records = _real_lane_engine()
        if not with_policy:
            e.foreground = None
        foreground = fb.foreground

        @contextmanager
        def slow_activation(t, foreground=foreground, e=e):
            with foreground(t):
                e.control.last_user_input = time.monotonic()  # he moves while the app comes forward
                yield

        fb.foreground = slow_activation
        out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Google Chrome", [], pid=42), frame)
        assert out.startswith("not done") and "did not click" in out
        assert not any(c[0] == "hid_click" for c in fb.calls)
        assert e.runner.executor.driver.last_moment is None  # the guard is for that one click only


def test_his_input_between_the_engines_check_and_the_click_calls_it_off_at_once_and_gives_the_cursor_back():
    e, st, frame, fb, logs, records = _real_lane_engine()
    inspect = fb.inspect

    def moves_meanwhile(pid, ref, point, front=True):  # he moves the mouse after the engine's check
        e.control.last_user_input = time.monotonic()
        return inspect(pid, ref, point, front)

    fb.inspect = moves_meanwhile
    started = time.monotonic()
    out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Google Chrome", [], pid=42), frame)
    assert time.monotonic() - started < 1.0  # no wait for a quiet moment
    assert out.startswith("not done") and "did not click" in out
    assert not any(c[0] == "hid_click" for c in fb.calls) and not any("anyway" in line for line in logs)
    assert e._stop_reason(st, lambda: "") == "cursor" and e.cursor_revoked  # given back: only "resume" returns it
    fb.inspect = inspect
    e.control.last_user_input = time.monotonic() - 10
    out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Google Chrome", [], pid=42), frame)
    assert "say resume" in out and not any(c[0] == "hid_click" for c in fb.calls)


def test_with_him_quiet_the_click_goes_through_the_real_lane_and_any_input_after_the_check_gives_it_back():
    e, st, frame, fb, logs, records = _real_lane_engine()
    out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Google Chrome", [], pid=42), frame)
    assert out.startswith("ok") and any(c[0] == "hid_click" for c in fb.calls)
    assert e._stop_reason(st, lambda: "") == ""
    e.control.last_user_input = st.cursor_at + 0.001  # he moved during the click: after the check, so it is his
    assert e._stop_reason(st, lambda: "") == "cursor"


def test_a_wingman_window_appearing_under_the_point_after_the_check_calls_the_click_off():
    e, st, frame, fb, logs, records = _real_lane_engine()
    calls = []

    def appears(point):  # free at the engine's check, the panel there at click time
        calls.append(point)
        return "" if len(calls) == 1 else "Wingman"

    e.own_window_at = appears
    out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Google Chrome", [], pid=42), frame)
    assert out.startswith("not done") and "Wingman's own window" in out and len(calls) == 2
    assert not any(c[0] == "hid_click" for c in fb.calls)


def test_the_policy_never_waits_or_goes_ahead_anyway_when_its_caller_decides():
    import pytest

    from wingman.etiquette import ForegroundPolicy
    from wingman.lanes import Yielded

    control = Control()
    control.user_quiet_for = lambda: 0.0  # he never stops
    now = [0.0]
    policy = ForegroundPolicy(control, max_wait=5.0, clock=lambda: now[0],
                              sleep=lambda s: now.__setitem__(0, now[0] + s))
    with policy.only_if(lambda: "you are using the mouse"):
        with pytest.raises(Yielded):
            policy.before_foreground("click", "hid_click")
    with policy.only_if(lambda: ""):
        policy.before_foreground("click", "hid_click")  # the caller said it may: no wait of its own
    assert now[0] == 0.0
    policy.before_foreground("click", "hid_click")  # other callers keep the bounded wait (within the stretch: none)


# --- gap 3: every decision is checked against the window now, the first of a run too


def _first_decision_state(frames):
    from wingman.live.engine import FrameDiff

    st = _TaskState("g", 42, "Google Chrome", time.monotonic(), run=1, diff=FrameDiff(), title="Reaction - Google Chrome")
    for shot in frames:
        st.diff.update(shot)
    assert st.last_action is None  # no action yet: not a timed phase
    return st


def test_the_first_decision_of_a_run_about_go_is_dropped_when_the_window_went_back_to_wait():
    from test_engine import _reply

    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.45, 0)
    wait = Shot(page(RED, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _first_decision_state([go, wait])
    e._handle(st, _reply(st, go, 0.45), lambda w: False, False)
    assert app.log == [] and st.drops == {"changed": 1}  # the late press on red, reproduced in S1, is not made


def test_a_frame_difference_only_cancels_a_first_decision_never_makes_or_ages_one():
    from test_engine import _reply

    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 2.0, 0)
    st = _first_decision_state([go, Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)])
    e._handle(st, _reply(st, go, 1.5), lambda w: False, False)  # slow, but the window still shows what it saw
    assert app.log == [("key", None, "space")] and st.drops == {}
    st = _first_decision_state([go, Shot(page(RED, 200, 120), 0, 0, 200, 120, now - 0.1, 0)])
    wait = _reply(st, go, 0.1)
    wait.action = Action("wait")
    e._handle(st, wait, lambda w: False, False)
    assert app.log == [("key", None, "space")]  # a changed window never turns a wait into a press


# --- gap 4: drops are logged as they happen and counted for the bench


def test_a_dropped_press_is_written_as_it_happens_with_its_reason_and_counted():
    from test_engine import _reply

    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    details = []
    e.on_detail = details.append
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.45, 0)
    st = _first_decision_state([go, Shot(page(RED, 200, 120), 0, 0, 200, 120, now - 0.1, 0)])
    e._handle(st, _reply(st, go, 0.45), lambda w: False, False)
    [drop] = [r for r in records if r.get("event") == "reactive_drop"]
    assert (drop["reason"], drop["action"], drop["keys"], drop["age_ms"]) == ("changed", "key", "space", 450)
    assert any("not acted on" in line and "window changed" in line for line in details)
    assert st.dropped_presses == 1 and st.dropped_actions == {"changed": 1} and e.drop_counts == {"key": {"changed": 1}}
    wait = _reply(st, go, 0.45)
    wait.action = Action("wait")
    e._handle(st, wait, lambda w: False, False)  # a dropped wait changes nothing: counted, not written
    assert st.drops == {"changed": 2} and len([r for r in records if r.get("event") == "reactive_drop"]) == 1
    st.brain = e.reactive
    e._summary(st, "enough")
    end = [r for r in records if r.get("stage") == "end"][-1]
    assert end["dropped_presses"] == 1 and end["dropped_actions"] == {"changed": 1} and end["dropped"] == {"changed": 2}


def test_a_press_dropped_because_he_took_the_cursor_back_is_counted_too():
    from test_engine import _reply

    e, app, logs, records = engine(ColourBrain())
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _first_decision_state([go])
    st.cursor_gone = True
    e._handle(st, _reply(st, go, 0.05), lambda w: False, False)
    assert app.log == [] and st.drops == {"cursor": 1} and st.dropped_presses == 1


def test_the_headless_run_reports_the_presses_dropped_during_it():
    from wingman.live.headless import drops_since

    before = {"key": {"changed": 2}}
    now = {"key": {"changed": 5, "old": 1}, "click_at": {"stale": 1}}
    assert drops_since(before, now) == {"key": {"changed": 3, "old": 1}, "click_at": {"stale": 1}}
    assert drops_since(now, now) == {}


def test_the_bench_puts_dropped_presses_next_to_false_starts(tmp_path):
    from test_bench import FakePage

    from wingman.bench.harness import run_suite
    from wingman.bench.server import TaskServer
    from wingman.bench.tasks import TASKS

    assert "dropped_presses" in TASKS["reaction"].key_metrics
    server = TaskServer().start()
    try:
        [res] = run_suite(["reaction"], lambda r, t: {"dropped_presses": 3}, FakePage(server), "x",
                          results_path=tmp_path / "r.jsonl", server=server, idle_grace=0.1)
    finally:
        server.stop()
    assert res.metrics["dropped_presses"] == 3 and "false_starts" in res.metrics


# --- gap 5: keys go only to the watched window, matched by identity


def _key_state(e, window_id):
    from types import SimpleNamespace

    st = _TaskState("g", 42, "Google Chrome", time.monotonic(), run=1, title="Reaction - Google Chrome")
    st.frames = SimpleNamespace(window_id=window_id)
    return st


def test_a_key_is_refused_for_another_window_with_the_same_title():
    e, app, logs, records = engine(ColourBrain())
    e.key_window = lambda pid: "Reaction - Google Chrome"  # both windows show the same page
    e.focused_window_id = lambda pid: 11
    st = _key_state(e, 10)
    assert "another window" in e._not_key_window(st, 42)
    assert "another window" in e._not_key_window(st, 42)
    assert sum("not pressing" in line for line in logs) == 1
    e.focused_window_id = lambda pid: 10
    assert e._not_key_window(st, 42) == ""


def test_the_same_window_gets_the_key_even_when_its_title_changed():
    e, app, logs, records = engine(ColourBrain())
    e.key_window = lambda pid: "Results - Google Chrome"
    e.focused_window_id = lambda pid: 10
    assert e._not_key_window(_key_state(e, 10), 42) == ""


def test_with_either_number_unknown_the_title_decides_as_before():
    e, app, logs, records = engine(ColourBrain())
    e.key_window = lambda pid: "My mail - Google Chrome"
    e.focused_window_id = lambda pid: None  # Accessibility gave no number
    assert "My mail" in e._not_key_window(_key_state(e, 10), 42)
    e.key_window = lambda pid: "Reaction - Google Chrome"
    assert e._not_key_window(_key_state(e, 10), 42) == ""
    e.focused_window_id = lambda pid: 11
    assert e._not_key_window(_key_state(e, None), 42) == ""  # the captured window's number unknown: title


def test_a_press_for_a_same_titled_other_window_is_not_posted():
    from test_engine import _reply

    e, app, logs, records = engine(ColourBrain())
    e.focused_window_id = lambda pid: 11
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _first_decision_state([go])
    from types import SimpleNamespace

    st.frames = SimpleNamespace(window_id=10)
    e._handle(st, _reply(st, go, 0.05), lambda w: False, False)
    assert app.log == []
    st.frames = SimpleNamespace(window_id=11)
    e._handle(st, _reply(st, go, 0.06), lambda w: False, False)
    assert app.log == [("key", None, "space")]


# --- gap 6: the engine itself holds a task to its configured key


def test_another_key_from_a_model_is_dropped_and_logged_once_and_the_set_key_still_works():
    from test_engine import _reply

    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(key="space"))
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _first_decision_state([go])
    for i, keys in enumerate(("return", "cmd+q", "not a key")):
        reply = _reply(st, go, 0.05 + i / 1000)
        reply.action = Action("key", keys=keys)  # a future model that names its own key, past the parser
        e._handle(st, reply, lambda w: False, False)
    assert app.log == [] and st.drops == {"not the set key": 3} and st.dropped_presses == 3
    assert sum("not pressing return: this task's key is space" in line for line in logs) == 1
    assert [r["keys"] for r in records if r.get("event") == "reactive_drop"] == ["return", "cmd+q", "not a key"]
    reply = _reply(st, go, 0.1)
    reply.action = Action("key", keys="Space")  # the set key, however written
    e._handle(st, reply, lambda w: False, False)
    assert app.log == [("key", None, "Space")]


def test_a_set_key_with_modifiers_matches_however_it_is_written_and_nothing_else():
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(key="shift+cmd+left"))
    assert e._set_key("cmd+shift+left") and e._set_key("SHIFT + CMD + LEFT")
    assert not e._set_key("left") and not e._set_key("cmd+left") and not e._set_key("shift+cmd+right")


# --- gap 7: his pointer input around a Wingman click still counts


def test_his_moves_clicks_and_scrolls_during_a_wingman_click_count_as_him():
    live = Control(moves_pause=False, takeover_pauses=False)  # live mode, as the panel app runs it
    live.last_user_input = 0.0
    live.on_pointer(True, (500, 500), tagged=True)  # Wingman moves the pointer to its click point
    live.mark_acting(0.1, at=(500, 500))            # ... and posts the click there
    live.on_pointer(True, (500, 500), tagged=False, delta=(0, 0))  # what that set off, untagged: not him
    assert live.last_user_input == 0.0
    live.on_pointer(True, (503, 500), tagged=False, delta=(3, 0))  # he moves, in the same 0.1 s: him
    assert live.last_user_input > 0.0
    for event in ((False, (500, 500)), (False, (520, 510))):  # his click (even at the same point), his scroll
        live.last_user_input = 0.0
        live.mark_acting(0.1, at=(500, 500))
        live.on_pointer(*event, tagged=False)
        assert live.last_user_input > 0.0
    live.last_user_input = 0.0
    live.mark_acting(0.1, at=(500, 500))
    live.on_pointer(True, (501, 500), tagged=False)  # a move with no delta field, away from every known point
    assert live.last_user_input > 0.0


def test_the_pointer_put_back_home_is_not_him_but_his_move_from_there_is():
    c = Control(moves_pause=False, takeover_pauses=False)
    c.last_user_input = 0.0
    c.on_pointer(True, (500, 500), tagged=True)
    c.mark_acting(0.1, at=(80, 90))  # the executor puts the pointer back where he left it
    c.on_pointer(True, (80, 90), tagged=False, delta=(0, 0))
    assert c.last_user_input == 0.0
    c.on_pointer(True, (82, 90), tagged=False, delta=(2, 0))
    assert c.last_user_input > 0.0


def test_after_the_acting_window_every_untagged_move_counts():
    c = Control(moves_pause=False, takeover_pauses=False)
    c.last_user_input = 0.0
    c.mark_acting(0.0, at=(500, 500))
    time.sleep(0.01)
    c.on_pointer(True, (500, 500), tagged=False, delta=(0, 0))
    assert c.last_user_input > 0.0


def test_trackpad_gestures_count_as_his_input_but_not_on_wingmans_panel_or_when_tagged():
    from wingman.control import GESTURE_TYPES

    assert {29, 30, 31, 18}.issubset(GESTURE_TYPES)  # gesture, magnify, swipe, rotate are in the tap's mask
    c = Control(moves_pause=False, takeover_pauses=False)
    c.last_user_input = 0.0
    c.on_gesture((10, 10), tagged=True)
    c.ui_owns = lambda pos=None: pos == (5, 5)
    c.on_gesture((5, 5), tagged=False)
    assert c.last_user_input == 0.0
    c.mark_acting(5, at=(10, 10))  # Wingman never makes a gesture: one during its click is his
    c.on_gesture((10, 10), tagged=False)
    assert c.last_user_input > 0.0 and not c.paused.is_set()


def test_the_executor_says_where_its_pointer_events_put_the_pointer(monkeypatch):
    import sys
    import types

    from wingman.executor import FOREGROUND_ACTING_S, MacBackend

    fake = types.SimpleNamespace(
        kCGEventSourceUserData=42, kCGHIDEventTap=0, kCGEventMouseMoved=5, kCGMouseButtonLeft=0,
        kCGEventLeftMouseDown=1, kCGEventLeftMouseUp=2, kCGMouseEventClickState=1,
        CGEventCreateMouseEvent=lambda src, kind, point, btn: (kind, point),
        CGEventSetIntegerValueField=lambda *a: None, CGEventPost=lambda tap, e: None)
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    marks = []
    MacBackend(on_acting=lambda seconds, at=None: marks.append((seconds, at))).hid_click((30, 40), "left", 1)
    assert marks == [(FOREGROUND_ACTING_S, (30, 40))] * 3  # the move, the press and the release


def test_an_answered_dialog_still_shields_the_pointer_on_its_way_back():
    c = Control()
    assert c.confirm_via(lambda d, r: True)("click Send", "risky") is True
    c.on_pointer(False, (10, 10), tagged=False)
    assert not c.paused.is_set()


def test_the_watched_window_is_pinned_so_a_same_titled_window_brought_forward_never_becomes_it(monkeypatch):
    import sys
    import types

    from wingman.pixels import WindowPixels

    def info(n):
        return {"kCGWindowOwnerPID": 42, "kCGWindowLayer": 0, "kCGWindowNumber": n, "kCGWindowName": "Reaction",
                "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 300, "Height": 200}}

    order = [info(10), info(11)]
    fake = types.SimpleNamespace(kCGWindowListOptionOnScreenOnly=1, kCGWindowListExcludeDesktopElements=16,
                                 kCGNullWindowID=0, CGWindowListCopyWindowInfo=lambda opt, rel: list(order))
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    pinned, loose = WindowPixels(42, title="Reaction", pin=True), WindowPixels(42, title="Reaction")
    assert pinned.window()[0] == 10 and loose.window()[0] == 10
    order.reverse()  # he brings the other window with the same title forward
    assert pinned.window()[0] == 10 and loose.window()[0] == 11
    order.pop()  # the watched window closed: none, not the other one
    assert pinned.window() is None


# --- the input watcher: without it, nothing could take the cursor back


def test_with_the_input_watcher_off_the_cursor_is_refused_with_one_line_and_the_task_pauses():
    c = Control()  # start() failed: no Input Monitoring
    e, st, frame, clicks, logs, records = cursor_engine(control=c)
    read = Read("Google Chrome", [], pid=42)
    for _ in range(2):
        out = e._cursor_click(st, Action("click_at", x=50, y=50), read, frame)
        assert out.startswith("not done") and "input watcher is off" in out
    assert clicks == [] and st.cursor_at is None
    assert sum("input watcher is off" in line for line in logs) == 1
    assert e._stop_reason(st, lambda: "") == "watcher"
    e._after_run("watcher")
    assert c.paused.is_set()  # paused and asking, not spinning on refused clicks


def test_the_watcher_switched_off_by_macos_during_a_cursor_run_gives_the_cursor_back_and_says_so():
    e, st, frame, clicks, logs, records = cursor_engine()
    read = Read("Google Chrome", [], pid=42)
    assert e._cursor_click(st, Action("click_at", x=50, y=50), read, frame) == "ok"
    assert e._stop_reason(st, lambda: "") == ""
    e.control.tap_lost()  # kCGEventTapDisabledByTimeout: what he did meanwhile was not seen
    assert e._stop_reason(st, lambda: "") == "cursor" and e.cursor_revoked
    assert any("input watcher off" in line for line in logs)
    assert [r["stage"] for r in records if r.get("event") == "cursor"] == ["take", "give_back"]


def test_the_watcher_switched_off_between_the_check_and_the_press_calls_the_click_off():
    e, st, frame, fb, logs, records = _real_lane_engine()
    inspect = fb.inspect

    def lost_meanwhile(pid, ref, point, front=True):
        e.control.tap_lost()
        return inspect(pid, ref, point, front)

    fb.inspect = lost_meanwhile
    out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Google Chrome", [], pid=42), frame)
    assert out.startswith("not done") and "input watcher" in out
    assert not any(c[0] == "hid_click" for c in fb.calls)


def test_the_tap_callback_notes_a_lost_tap_and_a_tap_that_does_not_come_back(monkeypatch):
    import sys
    import types

    enabled = []
    state = {"on": True}
    fake = types.SimpleNamespace(kCGEventTapDisabledByTimeout=0xFFFFFFFE, kCGEventTapDisabledByUserInput=0xFFFFFFFF,
                                 CGEventTapEnable=lambda tap, on: enabled.append(on),
                                 CGEventTapIsEnabled=lambda tap: state["on"])
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    c = Control()
    c.tap_ok, c._tap = True, object()
    c._callback(None, fake.kCGEventTapDisabledByTimeout, "event", None)
    assert c.lost_at > 0 and enabled == [True] and c.tap_ok  # switched back on
    state["on"] = False
    c._callback(None, fake.kCGEventTapDisabledByUserInput, "event", None)
    assert not c.tap_ok  # it stayed off: no click with his cursor from now on
