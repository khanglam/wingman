"""Clicks and keys of a Reactive model with his real cursor (docs/handoff.md section 7): never on Wingman's own
windows, one authority for "he is active", every decision checked against the window now, drops counted and logged,
keys only to the watched window and only the configured key, his input seen around Wingman's own clicks. Fakes only:
no window server, no input events, no model."""

import time
from types import SimpleNamespace

import numpy as np
from PIL import Image
from test_engine import GREEN, RED, ColourBrain, clicked, engine, page, real_lane

from wingman.actions import Action
from wingman.control import Control
from wingman.live import own_windows
from wingman.live.engine import Frame, Knobs, Shot, _TaskState
from wingman.perception import Observation as Read

REAL_LANDING = own_windows.landing  # the real lookup, kept before conftest replaces it in each test


def watching() -> Control:
    """An input watcher whose event tap is running (start() succeeded), as on a Mac with Input Monitoring."""
    c = Control()
    c.tap_ok = True
    return c


def cursor_engine(**kw):
    """The engine with the real-cursor switch on, on the real executor and driver over a fake backend (clicked(fb):
    the points clicked), the runner's lines in `logs` too."""
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(real_cursor=True), control=kw.pop("control", watching()),
                                   **kw)
    fb = real_lane(e)
    e.runner.log = logs.append
    e.control.last_user_input = time.monotonic() - 10  # he has left the mouse alone
    st = _TaskState("g", 42, "Google Chrome", time.monotonic(), run=1)
    frame = Frame(1, page(GREEN, 10, 10), None, time.monotonic(), 0, True, False)
    return e, st, frame, fb, logs, records


def win(n, pid, x=0, y=0, w=100, h=100, **kw):
    """One entry of CGWindowListCopyWindowInfo."""
    bounds = {"X": x, "Y": y, "Width": w, "Height": h}
    return {"kCGWindowOwnerPID": pid, "kCGWindowNumber": n, "kCGWindowBounds": bounds, **kw}


# --- gap 1: a click with his cursor lands only in the target window


def test_a_click_on_wingmans_own_window_is_refused_with_one_plain_line():
    e, st, frame, fb, logs, _ = cursor_engine()
    fb.landed = ("that point is on Wingman's own window (Wingman), so I did not click; move it off the app", "")
    read = Read("Google Chrome", [], pid=42)
    for _ in range(3):
        out = e._cursor_click(st, Action("click_at", x=50, y=50), read, frame)
        assert out.startswith("not done") and "Wingman's own window" in out
    assert clicked(fb) == []
    assert sum("Wingman's own window" in line for line in logs) == 1
    fb.landed = ("", "")
    e.runner.executor.driver.clock = lambda: time.monotonic() + 60  # after the back-off from those refusals
    assert e._cursor_click(st, Action("click_at", x=150, y=50), read, frame).startswith("ok")
    assert clicked(fb) == [(150.0, 50.0)]


def test_a_window_list_that_cannot_be_read_refuses_the_click(monkeypatch):
    import sys
    import types

    from wingman.executor import MacBackend
    from wingman.lanes import Target

    monkeypatch.setattr(own_windows, "landing", REAL_LANDING)
    fake = types.SimpleNamespace(kCGWindowListOptionOnScreenOnly=1, kCGWindowListOptionAll=0, kCGNullWindowID=0,
                                 CGWindowListCopyWindowInfo=lambda opt, rel: None)
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    why, _ = MacBackend().landing((50, 50), Target(pid=42), window=10)
    assert "cannot read" in why


def test_the_click_must_land_in_the_target_window_topmost_at_the_point():
    me, chrome = 9, 42
    banner = win(5, 77, 0, 0, 300, 60, kCGWindowOwnerName="Notification Center")
    panel = win(3, me, 0, 0, 500, 500, kCGWindowName="Wingman")
    target = win(10, chrome, 0, 0, 800, 600, kCGWindowOwnerName="Google Chrome", kCGWindowName="Reaction")
    other = win(11, chrome, 0, 0, 800, 600, kCGWindowOwnerName="Google Chrome", kCGWindowName="Mail")
    behind = win(4, me, 0, 0, 800, 600)  # a Wingman window under the target: not where the click lands
    assert own_windows.landing_in([target, behind], (10, 10), me, window=10, pid=chrome) == ("", "")
    why, _ = own_windows.landing_in([banner, target], (10, 10), me, window=10, pid=chrome)
    assert "another window" in why and "Notification Center" in why
    assert own_windows.landing_in([banner, target], (10, 100), me, window=10, pid=chrome) == ("", "")  # below it
    why, _ = own_windows.landing_in([other, target], (10, 10), me, window=10, pid=chrome)
    assert "another window" in why and "Mail" in why  # the same app's other window, by number
    why, _ = own_windows.landing_in([panel, target], (10, 10), me, window=10, pid=chrome)
    assert "Wingman's own window (Wingman)" in why
    assert own_windows.landing_in([panel, target], (10, 10), me, passive={3}, window=10, pid=chrome) == ("", "")
    hidden = win(6, me, 0, 0, 500, 500, kCGWindowAlpha=0)
    assert own_windows.landing_in([hidden, target], (10, 10), me, window=10, pid=chrome) == ("", "")
    why, _ = own_windows.landing_in([target], (800, 10), me, window=10, pid=chrome)
    assert "no window" in why  # the right edge is outside
    why, _ = own_windows.landing_in([win(7, 77, kCGWindowAlpha=0), target], (10, 10), me, window=10, pid=chrome)
    assert "another window" in why  # another app's transparent window may still take the click: refused


def test_with_the_target_window_unknown_the_app_and_wingmans_windows_are_checked_and_the_rest_is_said():
    me, chrome = 9, 42
    target = win(10, chrome, 0, 0, 800, 600)
    why, unchecked = own_windows.landing_in([target], (10, 10), me, pid=chrome)
    assert why == "" and "not checked" in unchecked
    why, _ = own_windows.landing_in([win(5, 77, kCGWindowOwnerName="Slack"), target], (10, 10), me, pid=chrome)
    assert "another app's window" in why and "Slack" in why
    why, _ = own_windows.landing_in([win(3, me), target], (10, 10), me, pid=chrome)
    assert "Wingman's own window" in why
    why, unchecked = own_windows.landing_in([target], (10, 10), me)
    assert why == "" and "only Wingman's own windows" in unchecked


# --- gap 2: one authority for "he is active"


def _real_lane_engine():
    """The engine on the real executor and driver (lanes.Driver, MacExecutor) over a fake backend, with the
    etiquette's policy as its on_foreground hook, as live/app.py wires it."""
    from wingman.etiquette import ForegroundPolicy
    from wingman.executor import MacExecutor

    e, st, frame, fb, logs, records = cursor_engine()
    policy = ForegroundPolicy(e.control)  # the real 5 s wait-then-go-anyway, unless the engine decides
    policy.attach(logs.append, lambda state, detail: None)
    e.runner.executor = MacExecutor(backend=fb, on_foreground=policy.before_foreground,
                                    watcher=e.control.unobserved)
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


def test_a_wingman_window_appearing_under_the_point_after_the_move_calls_the_press_off():
    e, st, frame, fb, logs, records = _real_lane_engine()
    stages = []

    def appears(point, t, window=None):  # free when the pointer is moved, the panel there at the press
        stages.append(window)
        return ("", "") if len(stages) == 1 else ("that point is on Wingman's own window (Wingman), so I did not "
                                                  "click; move it off the app", "")

    fb.landing = appears
    st.frames = SimpleNamespace(window_id=10, next=lambda after, timeout: None)
    out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Google Chrome", [], pid=42), frame)
    assert out.startswith("not done") and "Wingman's own window" in out
    assert stages == [10, 10]  # checked against the watched window, before the move and before the press
    assert not any(c[0] == "hid_click" for c in fb.calls)
    assert e.runner.executor.driver.task_window is None  # for that one click only: the engine's own is back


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


def test_the_headless_run_reports_the_presses_dropped_in_its_own_runs():
    from wingman.live.headless import drops_of_runs

    by_run = {1: {"key": {"changed": 2}}, 3: {"key": {"changed": 3, "old": 1}}, 5: {"click_at": {"stale": 1}}}
    assert drops_of_runs(by_run, after=2) == {"key": {"changed": 3, "old": 1}, "click_at": {"stale": 1}}
    assert drops_of_runs(by_run, after=5) == {}


def test_a_late_reply_to_an_earlier_run_counts_against_that_run_not_the_current_one():
    from test_engine import _reply

    e, app, logs, records = engine(ColourBrain())
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _first_decision_state([go])
    st.run = 3  # a later run (the next request) is running
    late = _reply(st, go, 0.05)  # a press decided for run 1
    e._handle(st, late, lambda w: False, False)
    assert app.log == [] and st.drops == {} and st.dropped_presses == 0 and st.dropped_actions == {}
    assert e.drops_by_run == {1: {"key": {"other run": 1}}}
    [drop] = [r for r in records if r.get("event") == "reactive_drop"]
    assert drop["run"] == 1 and drop["reason"] == "other run"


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


def test_a_tab_change_in_the_watched_window_stops_the_keys_and_pauses_the_run():
    e, app, logs, records = engine(ColourBrain())
    e.focused_window_id = lambda pid: 10  # the same window
    e.key_window = lambda pid: "My mail (3) - Google Chrome"  # he selected another tab in it
    st = _key_state(e, 10)
    why = e._not_key_window(st, 42)
    assert "another page" in why and "My mail" in why
    assert e._stop_reason(st, lambda: "") == "window"
    e._after_run("window", e.reactive)
    assert e.control.paused.is_set()  # resume re-establishes the target, and the next run pins its title


def test_a_new_tab_in_the_watched_window_gets_no_key():
    e, app, logs, records = engine(ColourBrain())
    e.focused_window_id = lambda pid: 10
    e.key_window = lambda pid: "New Tab - Google Chrome"
    st = _key_state(e, 10)
    assert "another page" in e._not_key_window(st, 42) and st.window_moved


def test_an_unread_counter_in_the_title_is_the_same_page_and_nothing_else_is():
    e, app, logs, records = engine(ColourBrain())
    e.focused_window_id = lambda pid: 10
    st = _key_state(e, 10)
    for title in ("Reaction - Google Chrome", "(1) Reaction - Google Chrome", "Reaction  [12] - Google Chrome",
                  "Reaction (99+) - Google Chrome", "Reaction", "  Reaction (1,234) "):
        e.key_window = lambda pid, title=title: title
        assert e._not_key_window(st, 42) == "" and not st.window_moved, title
    for pinned, other in (("Game 1", "Game 2"), ("Untitled-1", "Untitled-2"), ("Report - Q1", "Report - Q2"),
                          ("Inbox - me@a", "Inbox - me@b"), ("2048", "4096"), ("खेल एक", "खेल दो"),
                          ("Reaction", "Reaction 2"), ("Reaction", "● Reaction"), ("Score 12", "Score 13")):
        st = _key_state(e, 10)
        st.key_title = f"{pinned} - Google Chrome"
        e.key_window = lambda pid, other=other: f"{other} - Google Chrome"
        assert "another page" in e._not_key_window(st, 42) and st.window_moved, (pinned, other)
    for unreadable in (None, ""):  # which page is shown cannot be told: no key, and the run pauses
        st = _key_state(e, 10)
        e.key_window = lambda pid, t=unreadable: t
        assert "cannot read which page" in e._not_key_window(st, 42) and st.window_moved


def test_matching_by_title_alone_is_said_once():
    e, app, logs, records = engine(ColourBrain())
    e.key_window = lambda pid: "Reaction - Google Chrome"
    e.focused_window_id = lambda pid: None  # Accessibility gave no number
    st = _key_state(e, 10)
    assert e._not_key_window(st, 42) == "" and e._not_key_window(st, 42) == ""
    assert sum("by its title only" in line for line in logs) == 1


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


def test_with_no_configured_key_only_the_key_the_model_was_offered_is_pressed_and_with_neither_none():
    from test_engine import _reply

    brain = ColourBrain()
    brain.key = "return"  # the key its prompt offers
    e, app, logs, records = engine(brain, knobs=Knobs(key=""))
    assert e._set_key("return") and not e._set_key("space") and not e._set_key("cmd+q")
    brain.key = ""
    assert not e._set_key("return") and not e._set_key("space")  # no key for the task: none at all
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _first_decision_state([go])
    st.brain = brain
    reply = _reply(st, go, 0.05)
    reply.action = Action("key", keys="")  # "press" with nothing to press
    e._handle(st, reply, lambda w: False, False)
    assert app.log == [] and st.drops == {"not the set key": 1}
    assert any("this task has no key set" in line for line in logs)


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
    pinned, loose = WindowPixels(42, title="Reaction", follow=True), WindowPixels(42, title="Reaction")
    assert pinned.window()[0] == 10 and loose.window()[0] == 10
    order.reverse()  # he brings the other window with the same title forward
    assert pinned.window()[0] == 10 and loose.window()[0] == 11
    order.pop()  # the watched window closed: none, not the other one
    assert pinned.window() is None


# --- the input watcher: without it, nothing could take the cursor back


def test_with_the_input_watcher_off_the_cursor_is_refused_with_one_line_and_the_task_pauses():
    c = Control()  # start() failed: no Input Monitoring
    e, st, frame, fb, logs, records = cursor_engine(control=c)
    read = Read("Google Chrome", [], pid=42)
    for _ in range(2):
        out = e._cursor_click(st, Action("click_at", x=50, y=50), read, frame)
        assert out.startswith("not done") and "input watcher is off" in out
    assert clicked(fb) == [] and st.cursor_at is None
    assert sum("input watcher is off" in line for line in logs) == 1
    assert e._stop_reason(st, lambda: "") == "watcher"
    e._after_run("watcher", e.reactive)
    assert c.paused.is_set()  # paused and asking, not spinning on refused clicks


def test_the_watcher_switched_off_by_macos_during_a_cursor_run_gives_the_cursor_back_and_says_so():
    e, st, frame, fb, logs, records = cursor_engine()
    read = Read("Google Chrome", [], pid=42)
    assert e._cursor_click(st, Action("click_at", x=50, y=50), read, frame).startswith("ok")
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


# --- one rule for where a real click lands, on every path, checked before the pointer moves and before each press


def _lane_runner(target):
    """An ActionRunner on the real MacExecutor and Driver over a fake backend: the text brain's and a skill's path."""
    from test_lanes import FakeBackend

    from wingman.executor import MacExecutor
    from wingman.runner import ActionRunner

    fb = FakeBackend(target)
    logs = []
    ex = MacExecutor(backend=fb, watcher=lambda since: "")  # his input is seen (the watcher runs)
    return ActionRunner(ex, lambda d, r: True, "risky", None, log=logs.append), fb, logs


def test_a_skills_click_at_and_the_text_brains_click_are_refused_where_the_click_would_not_land():
    from test_lanes import button

    from wingman.perception import Element

    canvas = button(role="AXGroup", actions=(), size=(800, 600))  # nothing to press: only a real click does it
    runner, fb, logs = _lane_runner(canvas)
    fb.landed = ("another window is on top at that point (Slack), so I did not click", "")
    obs = Read("Game", [Element(1, "AXGroup", "board", "", 0, 0, 800, 600, ref="btn")], pid=7)
    out = runner.run(Action("click_at", x=50, y=50), obs)  # a skill's or controller's click at a point
    assert out.startswith("not done") and "Slack" in out
    out = runner.run(Action("click", element=1), obs)  # the text brain's click on an element
    assert out.startswith("not done") and "Slack" in out
    assert not any(c[0] == "hid_click" for c in fb.calls)
    assert [c[0] for c in fb.calls].count("landing") == 2  # checked before the pointer moved, both times
    assert sum("Slack" in line for line in logs) == 1  # the same refusal is said once
    fb.landed = ("", "which of the app's windows is on top at the click point was not checked (the target "
                     "window's number is not known)")
    runner.executor.driver.clock = lambda: time.monotonic() + 60  # after the back-off from those refusals
    assert runner.run(Action("click_at", x=50, y=50), obs).startswith("ok")
    assert runner.run(Action("click_at", x=60, y=50), obs).startswith("ok")
    assert sum("was not checked" in line for line in logs) == 1  # what it could not check is said


def test_the_real_hid_click_checks_before_the_pointer_moves_and_before_each_press(monkeypatch):
    import sys
    import types

    import pytest

    from wingman.executor import MacBackend
    from wingman.lanes import Yielded

    posted = []
    fake = types.SimpleNamespace(
        kCGEventSourceUserData=42, kCGHIDEventTap=0, kCGEventMouseMoved=5, kCGMouseButtonLeft=0,
        kCGEventLeftMouseDown=1, kCGEventLeftMouseUp=2, kCGMouseEventClickState=1,
        CGEventCreateMouseEvent=lambda src, kind, point, btn: [kind],
        CGEventSetIntegerValueField=lambda ev, field, value: ev.append(value) if field == 1 else None,
        CGEventPost=lambda tap, e: posted.append(e[0]))
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    b = MacBackend()

    def refuse_at(when):
        def check(stage):
            if stage == when.pop(0):
                raise Yielded("no")
        return check

    with pytest.raises(Yielded):
        b.hid_click((30, 40), "left", 1, check=refuse_at(["move"]))
    assert posted == []  # his pointer was not moved
    with pytest.raises(Yielded) as e:
        b.hid_click((30, 40), "left", 2, check=lambda stage: (_ for _ in ()).throw(Yielded("no"))
                    if stage == "press" else None)
    assert posted == [5] and e.value.pressed == 0  # moved, nothing pressed
    posted.clear()
    stages = []

    def second_press_refused(stage):
        stages.append(stage)
        if stages.count("press") == 2:
            raise Yielded("he moved")

    with pytest.raises(Yielded) as e:
        b.hid_click((30, 40), "left", 2, check=second_press_refused)
    assert posted == [5, 1, 2] and e.value.pressed == 1 and stages == ["move", "press", "press"]


def _foreground_backend(monkeypatch, pointer):
    import sys
    import types
    from contextlib import nullcontext

    from wingman import perception
    from wingman.executor import MacBackend

    warped = []
    fake = types.SimpleNamespace(
        kCGEventSourceUserData=42, kCGHIDEventTap=0, kCGEventMouseMoved=5, kCGMouseButtonLeft=0,
        kCGEventLeftMouseDown=1, kCGEventLeftMouseUp=2, kCGMouseEventClickState=1,
        CGEventCreate=lambda src: None,
        CGEventGetLocation=lambda ev: types.SimpleNamespace(x=pointer[0], y=pointer[1]),
        CGEventCreateMouseEvent=lambda src, kind, point, btn: [kind, point],
        CGEventSetIntegerValueField=lambda *a: None,
        CGEventPost=lambda tap, e: pointer.__setitem__(slice(0, 2), list(e[1])),
        CGWarpMouseCursorPosition=lambda p: warped.append(p), CGAssociateMouseAndMouseCursorPosition=lambda on: None)
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    monkeypatch.setattr(perception, "frontmost_app", lambda: ("Game", 7))
    b = MacBackend()
    monkeypatch.setattr(b, "_main_kept", lambda pid, window: nullcontext())
    return b, warped


def test_his_pointer_is_put_back_after_a_click_but_never_after_he_moved_it(monkeypatch):
    import pytest

    from wingman.lanes import Target, Yielded

    pointer = [80.0, 90.0]  # where he left it
    b, warped = _foreground_backend(monkeypatch, pointer)
    t = Target(pid=7, frontmost=True)
    with b.foreground(t):
        b.hid_move((300, 200))
    assert warped == [(80.0, 90.0)]  # a click done: his pointer goes back where he left it
    warped.clear()
    with pytest.raises(Yielded):
        with b.foreground(t):
            b.hid_move((300, 200))
            pointer[:] = [310.0, 260.0]  # he moves it during the click
            raise Yielded("you used the mouse or keyboard, so I did not click")
    assert warped == []  # it stays where he put it
    with pytest.raises(Yielded):
        with b.foreground(t):
            pointer[:] = [5.0, 5.0]  # he moved before the pointer was ever moved: refused at the move
            raise Yielded("you used the mouse or keyboard, so I did not click")
    assert warped == []


def test_a_late_click_is_called_off_when_the_window_changed_after_the_decision():
    from test_engine import _reply

    e, st, frame, fb, logs, records = cursor_engine()
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.2, 0)
    red = Shot(page(RED, 200, 120), 0, 0, 200, 120, now, 0)
    st = _first_decision_state([go])
    st.frames = SimpleNamespace(window_id=10, next=lambda after, timeout: red)  # red by the time it would move
    event = _reply(st, go, 0.05)
    event.action = Action("click_at", x=100, y=60)
    out = e._cursor_click(st, event.action, Read("Google Chrome", [], pid=42), event.obs.frame, event)
    assert out.startswith("not done") and "window changed" in out and clicked(fb) == []
    st.frames = SimpleNamespace(window_id=10, next=lambda after, timeout: Shot(page(GREEN, 200, 120), 0, 0, 200, 120,
                                                                                now, 0))
    assert e._cursor_click(st, event.action, Read("Google Chrome", [], pid=42), event.obs.frame, event).startswith("ok")
    assert clicked(fb) == [(100.0, 60.0)]


def test_the_real_window_lookup_skips_only_this_process_passive_windows_and_prunes_closed_ones(monkeypatch):
    import os
    import sys
    import types

    me, other = os.getpid(), os.getpid() + 1
    target = win(10, 42, 0, 0, 800, 600)
    on_screen = [win(3, other, kCGWindowOwnerName="Other"), target]
    every = [win(3, other), win(4, me), target]
    fake = types.SimpleNamespace(kCGWindowListOptionOnScreenOnly=1, kCGWindowListOptionAll=0, kCGNullWindowID=0,
                                 CGWindowListCopyWindowInfo=lambda opt, rel: list(on_screen if opt else every))
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    monkeypatch.setattr(own_windows, "PASSIVE", {3, 4, 99})
    why, _ = REAL_LANDING((10, 10), 10, 42)
    assert "Other" in why  # number 3 is passive for this process only: another app's window 3 still refuses
    assert own_windows.PASSIVE == {4}  # 3 and 99 are not windows of this process (closed): forgotten
    on_screen[0] = win(4, me, kCGWindowName="Wingman")
    assert REAL_LANDING((10, 10), 10, 42) == ("", "")  # this process's passive window: the click reaches the target
    own_windows.set_passive(4, False)  # it takes clicks again (the pill with its stop button)
    assert "Wingman's own window" in REAL_LANDING((10, 10), 10, 42)[0]


# --- the frame-change check: a cell of what the model was shown that was stable and then changed makes a decision
# stale, wherever it is; cells that kept changing before the decision (a clock, an animation) are ignored


def _timer_page(colour, tick, lamp=None, spinner=None):
    """The reaction page (its colour fills the window) with a 1 Hz timer in its top-left corner showing `tick`; lamp:
    a small status lamp's colour at the top right; spinner: a frame number for an animated square at the centre."""
    img = page(colour)
    shade = 40 + (tick % 5) * 40
    img.paste(Image.new("RGB", (30, 15), (shade, shade, shade)), (0, 0))
    if lamp is not None:
        img.paste(Image.new("RGB", (20, 15), lamp), (175, 0))
    if spinner is not None:
        img.paste(Image.new("RGB", (30, 20), ((spinner * 97) % 256, 30, 200)), (85, 50))
    return img


def _timer_decisions(e, region: bool, action, n=100, now=None, started_ago=0.0):
    """The reviewer's scenario: frames at 10 Hz, a timer ticking once a second in a corner, each decision 1 s late
    (the timer has ticked once since its frame). region: the model was shown the middle of the window, else all of
    it. now(page_args): the window's page args when the reply arrives (default: as decided, the timer one tick on).
    Frame times run ahead of the clock so no frame is ever older than the last action. Returns the task state and
    how many decisions _too_late let through."""
    from wingman.live import change
    from wingman.live.brains import BrainEvent, Observation
    from wingman.live.engine import FrameDiff
    from wingman.perception import Geometry

    st = _TaskState("g", 42, "Google Chrome", e.clock() - started_ago, run=1, diff=FrameDiff(),
                    title="Reaction - Google Chrome")
    base, i = time.monotonic() + 1.0, 0

    def args(j):
        return {"colour": GREEN, "tick": j // 10, "lamp": GREEN, "spinner": j}

    def feed():
        nonlocal i
        st.diff.update(Shot(_timer_page(**args(i)), 0, 0, 200, 120, base + i / 10, 0))
        i += 1

    for _ in range(40):  # 4 s of history: the timer and the spinner keep changing, the lamp does not
        feed()
    passed = 0
    geo = Geometry(100, 60, 100, 60, 50, 30) if region else Geometry(200, 120, 200, 120, 0, 0)
    for k in range(n):
        at = i - 1  # the decision's frame: the newest one
        ts = base + at / 10
        for _ in range(10):  # a second goes by before the reply
            feed()
        real = st.diff._prev
        if now is not None:  # what the window shows when the reply arrives, for this check only
            st.diff._prev = change.fingerprint(_timer_page(**now(args(i - 1))))
        frame = Frame(k + 1, _timer_page(**args(at)), geo, ts, 0, True, region)
        obs = Observation("g", frame=frame, run=1, fp=change.fingerprint(_timer_page(**args(at))), sent=ts,
                          box=(0, 0, 200, 120))
        event = BrainEvent("action", obs, Action(**action), decided=ts + 1.0, first_token=ts)
        passed += e._too_late(st, event) == ""
        e._handle(st, event, lambda w: False, False)
        st.diff._prev = real
    return st, passed


def test_a_corner_clock_does_not_cancel_late_decisions_even_with_the_whole_window_shown():
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    st, passed = _timer_decisions(e, region=False, action={"kind": "key", "keys": "space"})
    assert len(app.log) == 100 and st.drops == {}  # shown it all, clock included: the clock kept changing before
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    st, passed = _timer_decisions(e, region=True, action={"kind": "key", "keys": "space"})
    assert len(app.log) == 100 and st.drops == {}  # shown the middle only


def test_a_status_lamp_far_from_the_click_point_that_flips_cancels_the_decision():
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    st, passed = _timer_decisions(e, region=False, action={"kind": "click_at", "x": 20, "y": 110}, n=5,
                                  now=lambda a: {**a, "lamp": RED})  # bottom-left click, lamp at the top right
    assert passed == 0 and st.drops == {"changed": 5}
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    st, passed = _timer_decisions(e, region=False, action={"kind": "key", "keys": "space"}, n=5,
                                  now=lambda a: {**a, "colour": RED})
    assert app.log == [] and st.drops == {"changed": 5}  # the page went red: the late press is not made


def test_a_change_outside_what_the_model_was_shown_does_not_cancel_it():
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    st, passed = _timer_decisions(e, region=True, action={"kind": "key", "keys": "space"}, n=5,
                                  now=lambda a: {**a, "lamp": RED})  # the lamp is outside the middle it was shown
    assert len(app.log) == 5 and st.drops == {}


def test_a_constantly_animated_target_under_the_point_is_not_protected_by_the_check():
    """Said plainly in docs/real-cursor-checklist.md: a target that keeps changing on its own looks like a clock."""
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    st, passed = _timer_decisions(e, region=False, action={"kind": "click_at", "x": 100, "y": 60}, n=5)
    assert passed == 5  # the spinner under the point changed since each frame, and it is ignored


def test_one_change_before_the_decision_is_not_noise():
    """The change a decision answers (the lamp turning green just before its frame) does not make that cell noise:
    the lamp turning back afterwards still cancels the decision."""
    from wingman.live import change
    from wingman.live.engine import FrameDiff

    d = FrameDiff()
    t0 = time.monotonic()
    for j in range(30):
        d.update(Shot(_timer_page(GREEN, j // 10, lamp=RED if j < 25 else GREEN), 0, 0, 200, 120, t0 + j / 10, 0))
    before = change.fingerprint(_timer_page(GREEN, 2, lamp=GREEN))
    after = change.fingerprint(_timer_page(GREEN, 2, lamp=RED))
    noisy = d.noisy(t0 + 2.9, before.shape[:2])
    moved = change.moving(before, after)
    assert (moved & ~noisy).any()  # the lamp changed once before: not noise
    assert noisy[0, 0] and not noisy[0, -1]  # the timer cell changed twice in 3 s: noise

    d = FrameDiff()  # a lamp that blinked 10 s before the decision, or blinks after it: not noise at the decision
    lamps = [RED if j in (5, 7, 135, 137) else GREEN for j in range(140)]
    for j, lamp in enumerate(lamps):
        d.update(Shot(_timer_page(GREEN, 0, lamp=lamp), 0, 0, 200, 120, t0 + j / 10, 0))
    assert d.noisy(t0 + 2.0, before.shape[:2])[0, -1]  # just after the early blinks: noise then
    assert not d.noisy(t0 + 13.0, before.shape[:2])[0, -1]  # at the decision: stable for 3 s, later blinks unseen


def test_when_every_decision_is_dropped_for_a_sustained_stretch_a_stall_is_said_and_published():
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    stalls = []
    e.on_stall = stalls.append
    st, passed = _timer_decisions(e, region=False, action={"kind": "key", "keys": "space"}, n=30, started_ago=11,
                                  now=lambda a: {**a, "lamp": RED})
    assert app.log == [] and st.drops == {"changed": 30}  # the lamp went red after every decision: all dropped
    assert len(stalls) == 1 and stalls[0]["dropped"] == 10 and stalls[0]["reasons"] == {"changed": 10}
    assert [r for r in records if r.get("stage") == "stall"] == stalls
    assert sum("stalled" in line for line in logs) == 1
    assert not st.stall_paused  # a local model costs nothing: it carries on
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    e.on_stall = stalls.append
    _timer_decisions(e, region=False, action={"kind": "key", "keys": "space"}, n=30, started_ago=1,
                     now=lambda a: {**a, "lamp": RED})
    assert len(stalls) == 1  # a short stretch is not a stall


def test_a_stall_shows_as_the_status_and_pauses_a_cloud_models_spending_with_one_line():
    brain = ColourBrain()
    brain.cloud, brain.provider = True, "OpenAI"
    e, app, logs, records = engine(brain, knobs=Knobs(max_age=0.3))
    st, passed = _timer_decisions(e, region=False, action={"kind": "key", "keys": "space"}, n=12, started_ago=11,
                                  now=lambda a: {**a, "lamp": RED})
    assert st.stall_paused and e._stop_reason(st, lambda: "") == "stalled"
    assert sum("not spending more" in line and "Say resume" in line for line in logs) == 1
    assert e.doing.startswith("waiting: stalled")  # shown as the status (an events.Status)
    e._after_run("stalled", e.reactive)
    assert e.control.paused.is_set()


# --- checks that no test guarded before


def test_his_move_at_a_point_wingman_knows_still_counts_when_the_event_says_it_moved():
    c = Control(moves_pause=False, takeover_pauses=False)
    c.last_user_input = 0.0
    c.on_pointer(True, (500, 500), tagged=True)
    c.mark_acting(0.1, at=(500, 500))
    c.on_pointer(True, (500, 500), tagged=False, delta=(2.0, 0.0))  # at Wingman's point, but it moved
    assert c.last_user_input > 0.0
    c.last_user_input = 0.0
    c.on_pointer(True, (0, 300), tagged=True)  # the pointer at the screen's left edge
    c.mark_acting(0.1, at=(0, 300))
    c.on_pointer(True, (0, 300), tagged=False, delta=(-3.0, 0.0))  # he pushes against the edge: it cannot move
    assert c.last_user_input > 0.0


def test_a_trackpads_sub_point_move_is_read_as_a_double_and_counts_as_him(monkeypatch):
    import sys
    import types

    from wingman.executor import WINGMAN_TAG

    fake = types.SimpleNamespace(
        kCGEventTapDisabledByTimeout=-2, kCGEventTapDisabledByUserInput=-1, kCGEventFlagsChanged=12,
        kCGEventKeyDown=10, kCGEventKeyUp=11, kCGEventOtherMouseDown=25, kCGEventOtherMouseUp=26,
        kCGEventMouseMoved=5, kCGEventRightMouseDragged=7, kCGEventOtherMouseDragged=27, kCGEventRightMouseDown=3,
        kCGEventLeftMouseDown=1, kCGEventScrollWheel=22, kCGEventLeftMouseDragged=6,
        kCGEventSourceUserData=42, kCGMouseEventDeltaX=4, kCGMouseEventDeltaY=5,
        CGEventGetIntegerValueField=lambda ev, field: 0,  # a sub-point delta reads 0 as an integer; untagged
        CGEventGetDoubleValueField=lambda ev, field: 0.4 if field == 4 else 0.0,
        CGEventGetLocation=lambda ev: types.SimpleNamespace(x=500.0, y=500.0))
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    assert WINGMAN_TAG != 0
    c = Control(moves_pause=False, takeover_pauses=False)
    c.last_user_input = 0.0
    c.on_pointer(True, (500, 500), tagged=True)
    c.mark_acting(0.1, at=(500, 500))
    c._callback(None, fake.kCGEventMouseMoved, "event", None)
    assert c.last_user_input > 0.0  # 0.4 pt is a move of his, not an event Wingman set off


def test_the_caller_is_asked_before_the_app_is_brought_forward_and_nothing_is_done_when_it_says_no():
    from test_lanes import FakeBackend, button

    from wingman.lanes import Driver

    fb = FakeBackend(button(role="AXGroup", actions=(), size=(800, 600)))
    announced = []
    d = Driver(fb, on_foreground=lambda kind, method: announced.append(method))
    d.last_moment = lambda stage="": "you used the mouse or keyboard, so I did not click"
    out = d.click_at(fb.inspect(7, "btn", (10, 10)))
    assert out.refused == "active" and "did not click" in out.detail
    assert announced == [] and not any(c[0] in ("foreground", "hid_click", "landing") for c in fb.calls)


def test_a_double_click_stopped_between_its_presses_says_it_pressed_once(monkeypatch):
    from wingman.lanes import Driver, Target

    pointer = [80.0, 90.0]
    b, warped = _foreground_backend(monkeypatch, pointer)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    b.landing = lambda point, t, window=None: ("", "")
    d = Driver(b)
    presses = []

    def he_moves_after_the_first_press(stage=""):
        presses.append(stage)
        return "you used the mouse or keyboard, so I did not click" if presses.count("press") == 2 else ""

    d.last_moment = he_moves_after_the_first_press
    out = d.click_at(Target(pid=7, ref="canvas", point=(300, 200), frontmost=True), count=2)
    assert not out.ok and not out.refused  # something was done: not "nothing was tried"
    assert out.detail.startswith("pressed 1 of 2 times, then stopped") and out.method == "hid_click"


# --- the input watcher covers the whole foreground lane: every path, real cursor, real keys, real wheel


def _wired_runner(target, control):
    """The text brain's, a skill's and a controller's path as live/app.py wires it (etiquette.mac_executor: the
    etiquette's policy and the input watcher), over a fake backend. Returns (runner, backend, logs, policy)."""
    from test_lanes import FakeBackend

    from wingman.etiquette import ForegroundPolicy, mac_executor
    from wingman.runner import ActionRunner

    fb = FakeBackend(target)
    policy = ForegroundPolicy(control, max_wait=0.05)
    waited = []
    policy.wait_for_quiet = lambda: waited.append(1) or True
    ex = mac_executor(control, policy)
    ex.backend = ex.driver.b = fb
    logs = []
    runner = ActionRunner(ex, lambda d, r: True, "risky", None, log=logs.append)
    return runner, fb, logs, waited


def _foreground_used(fb) -> list:
    return [c for c in fb.calls if c[0] in ("foreground", "hid_click", "hid_wheel")
            or c[0] in ("key", "type") and c[1] is None]


def test_with_the_watcher_off_no_path_uses_the_real_cursor_keys_or_wheel_and_one_line_says_restart():
    from test_lanes import button

    from wingman.perception import Element

    canvas = button(role="AXGroup", actions=(), size=(800, 600))
    for action in (Action("click_at", x=50, y=50), Action("click", element=1), Action("double_click", element=1)):
        runner, fb, logs, waited = _wired_runner(canvas, Control())  # start() failed: no Input Monitoring
        obs = Read("Game", [Element(1, "AXGroup", "board", "", 0, 0, 800, 600, ref="btn")], pid=7)
        out = runner.run(action, obs)
        assert out.startswith("not done") and "input watcher is off" in out and "restart Wingman" in out
        assert _foreground_used(fb) == [] and waited == []  # not activated, no etiquette wait, nothing posted
        assert runner.refused == "watcher"
    from wingman.lanes import Target  # keys and the wheel through the executor's driver

    for kind, kw in (("key", {"keys": "space"}), ("type", {"text": "hi"}), ("scroll", {"dy": -3})):
        runner, fb, logs, waited = _wired_runner(Target(pid=7, point=(5, 5)), Control())
        fb.results["key_target"] = False
        fb.posted_keys_ignored = True
        d = runner.executor.driver
        out = d.run(kind, fb.inspect(7, None, (5, 5)), only=("hid_keys",), **kw) if kind != "scroll" else \
            d.scroll(fb.inspect(7, None, (5, 5)), kw["dy"])
        assert not out.ok and out.refused == "watcher" and "restart Wingman" in out.detail, kind
        assert _foreground_used(fb) == [], kind


def test_with_the_watcher_running_the_planners_click_still_waits_then_goes_ahead():
    """The etiquette's wait-then-go-ahead for Planner tasks (the owner's rule) is kept while his input is seen."""
    from test_lanes import button

    from wingman.perception import Element

    c = watching()
    runner, fb, logs, waited = _wired_runner(button(role="AXGroup", actions=(), size=(800, 600)), c)
    obs = Read("Game", [Element(1, "AXGroup", "board", "", 0, 0, 800, 600, ref="btn")], pid=7)
    assert runner.run(Action("click", element=1), obs).startswith("ok")
    assert waited == [1] and any(x[0] == "hid_click" for x in fb.calls)


def test_the_watcher_switched_off_during_a_planner_click_or_between_keys_calls_it_off_before_the_next_event():
    from test_lanes import button

    from wingman.perception import Element

    c = watching()
    runner, fb, logs, waited = _wired_runner(button(role="AXGroup", actions=(), size=(800, 600)), c)
    fb.landing = lambda point, t, window=None: (c.tap_lost(), ("", ""))[1]  # lost while the window is read
    obs = Read("Game", [Element(1, "AXGroup", "board", "", 0, 0, 800, 600, ref="btn")], pid=7)
    out = runner.run(Action("click", element=1), obs)
    assert out.startswith("not done") and "switched the input watcher off" in out
    assert not any(x[0] == "hid_click" for x in fb.calls)

    c = watching()
    field = button(role="AXTextField", value="old", web=True)
    runner, fb, logs, waited = _wired_runner(field, c)
    fb.results["AXValue"] = False  # only the real keyboard can replace it: cmd+a, then Delete
    key_event = fb.key_event

    def lost_after_the_first_key(pid, code, down, flags):
        key_event(pid, code, down, flags)
        if pid is None and not down:
            c.tap_lost()

    fb.key_event = lost_after_the_first_key
    out = runner.executor.driver.set_text(fb.inspect(None, "field", None), "")
    downs = [x for x in fb.calls if x[0] == "key" and x[1] is None and x[3]]
    assert out.refused == "watcher" and "switched the input watcher off" in out.detail
    assert len(downs) == 1  # cmd+a was pressed before the watcher went; Delete was never pressed

    from wingman.lanes import Target

    c = watching()
    runner, fb, logs, waited = _wired_runner(Target(pid=7, point=(5, 5)), c)
    fb.results["scroll_focus"] = None  # no background way to scroll it: the real wheel, three steps
    hid_wheel = fb.hid_wheel
    fb.hid_wheel = lambda point, dy: (hid_wheel(point, dy), c.tap_lost())
    out = runner.executor.driver.scroll(fb.inspect(7, None, (5, 5)), -3)
    assert out.refused == "watcher" and [x[0] for x in fb.calls].count("hid_wheel") == 1


def test_a_moment_the_watcher_was_off_is_not_a_quiet_moment():
    from wingman.etiquette import ForegroundPolicy

    c = watching()
    c.user_quiet_for = lambda: 60.0  # no input seen for a minute...
    c.lost_at = time.monotonic() - 0.2  # ...but the watcher was off 0.2 s ago: what he did then was not seen
    policy = ForegroundPolicy(c, quiet=1.5, max_wait=0.0, sleep=lambda s: None)
    assert not policy.wait_for_quiet()
    c.lost_at = time.monotonic() - 10
    assert policy.wait_for_quiet()


def test_the_reactive_models_pause_line_says_to_restart_wingman_not_to_say_resume():
    e, st, frame, fb, logs, records = cursor_engine(control=Control())
    e._cursor_click(st, Action("click_at", x=50, y=50), Read("Google Chrome", [], pid=42), frame)
    line = next(x for x in logs if "input watcher is off" in x)
    assert "restart Wingman" in line and "say resume" not in line


def test_an_executor_given_no_input_watcher_never_uses_the_real_cursor():
    from test_lanes import FakeBackend, button

    from wingman.executor import MacExecutor

    fb = FakeBackend(button(role="AXGroup", actions=(), size=(800, 600)))
    out = MacExecutor(backend=fb).click_at((10, 10), pid=7)
    assert out.refused == "watcher" and "no input watcher" in out.detail and _foreground_used(fb) == []


# --- the window a real click must land in comes from the task, not from the point


def _fake_ax(monkeypatch, windows, quartz_windows=None):
    """Accessibility and the window server for one app (pid 7), with fakes: `windows` are (number, x, y, w, h), front
    to back; the element under a point is the front window's group there (the system hit test). quartz_windows: the
    window list (CGWindowListCopyWindowInfo, front to back), None: reading it fails the test. Returns the list of
    window-list reads."""
    import sys
    import types

    from wingman import perception

    def element(n, x, y, w, h):
        win = {"AXRole": "AXWindow", "n": n, "AXPosition": types.SimpleNamespace(x=x, y=y), "AXSize": (w, h)}
        group = {"AXRole": "AXGroup", "AXWindow": win, "AXParent": win, "AXPosition": win["AXPosition"],
                 "AXSize": (w, h)}
        win["AXChildren"] = [group]
        return win, group

    els = [element(*w) for w in windows]
    app = {"AXRole": "AXApplication", "AXWindows": [w for w, _ in els]}

    def at(app_el, x, y, _):
        for w, g in els:
            p, (ww, hh) = w["AXPosition"], w["AXSize"]
            if p.x <= x <= p.x + ww and p.y <= y <= p.y + hh:
                return 0, g
        return -25200, None

    def value(v, kind, _):
        return True, (types.SimpleNamespace(width=v[0], height=v[1]) if isinstance(v, tuple) else v)

    ax = types.SimpleNamespace(
        AXUIElementCopyAttributeValue=lambda el, attr, _: (0, el.get(attr)) if isinstance(el, dict) else (-1, None),
        AXUIElementCopyActionNames=lambda el, _: (0, []), AXValueGetValue=value, kAXValueCGSizeType=2,
        kAXValueCGPointType=1, AXUIElementCreateApplication=lambda pid: app, AXUIElementCopyElementAtPosition=at,
        AXUIElementSetMessagingTimeout=lambda el, s: None, AXUIElementIsAttributeSettable=lambda el, a, _: (0, False))
    running = types.SimpleNamespace(bundleIdentifier=lambda: "com.google.Chrome")
    appkit = types.SimpleNamespace(NSRunningApplication=types.SimpleNamespace(
        runningApplicationWithProcessIdentifier_=lambda pid: running))
    reads = []

    def window_list(option, rel):
        assert quartz_windows is not None, "the window list was read"
        reads.append(option)
        return list(quartz_windows)

    quartz = types.SimpleNamespace(kCGWindowListOptionOnScreenOnly=1, kCGWindowListOptionAll=0, kCGNullWindowID=0,
                                   CGWindowListCopyWindowInfo=window_list)
    monkeypatch.setitem(sys.modules, "ApplicationServices", ax)
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    monkeypatch.setattr(perception, "frontmost_app", lambda: ("Terminal", 99))
    monkeypatch.setattr(perception, "window_number", lambda w: w.get("n") if isinstance(w, dict) else None)
    monkeypatch.setattr(own_windows, "landing", REAL_LANDING)
    return reads


def test_with_two_of_the_apps_windows_at_the_point_a_click_for_the_task_window_behind_is_refused(monkeypatch):
    """His window 11 of the same app is in front of the task's window 10 at the point: the element found there (the
    window foreground() would raise) is his, so the click is refused, whatever the window list says."""
    from wingman.executor import MacBackend

    reads = _fake_ax(monkeypatch, [(11, 0, 0, 400, 300), (10, 0, 0, 800, 600)])
    b = MacBackend()
    t = b.inspect(7, None, (50, 50))  # the real hit test and element lookup, over the fakes
    why, _ = b.landing((50, 50), t, window=10)
    assert "not the window I am working in" in why and reads == []


def test_with_the_task_window_unknown_two_of_the_apps_windows_at_the_point_refuse_the_click(monkeypatch):
    from wingman.executor import MacBackend

    listed = [win(11, 7, 0, 0, 400, 300, kCGWindowLayer=0), win(10, 7, 0, 0, 800, 600, kCGWindowLayer=0)]
    _fake_ax(monkeypatch, [(11, 0, 0, 400, 300), (10, 0, 0, 800, 600)], listed)
    b = MacBackend()
    why, _ = b.landing((50, 50), b.inspect(7, None, (50, 50)), window=None)
    assert "more than one window at that point" in why
    why, unchecked = b.landing((500, 500), b.inspect(7, None, (500, 500)), window=None)
    assert why == "" and "not checked" in unchecked  # only window 10 is there: the click goes, and that is said


class _Desk:
    """working_window.MacDesktop for the task window's tests: app 7's windows by number, one focused."""

    def __init__(self, numbers, focus):
        from wingman.live.working_window import WindowInfo

        self.info = lambda n: WindowInfo(n, f"W{n}", (0, 0, 800, 600), True)
        self.numbers, self.focus = list(numbers), focus

    def windows(self, pid):
        return [self.info(n) for n in self.numbers] if pid == 7 else []

    def focused(self, pid):
        return self.focus


def _task_window_engine(numbers=(10, 20), focus=20):
    """An engine with a desktop: app 7 with windows `numbers`, `focus` focused (his document when it is 20)."""
    from test_lanes import button

    e, st, frame, fb, logs, records = cursor_engine()
    fb.target = button(role="AXGroup", actions=(), size=(800, 600))
    e.desktop = _Desk(numbers, focus)
    e.focused_window_id = lambda pid: e.desktop.focus
    e.target_pid, e.task_active = 7, True
    return e, fb, logs


def test_the_engine_pins_the_task_window_on_the_driver_for_every_path_and_lets_go_at_the_end():
    from wingman.perception import Element

    e, fb, logs = _task_window_engine()
    e._resolved_number = 10  # the working window settled for the task (place.py), while his window 20 is focused
    e._announce_target()
    driver = e.runner.executor.driver
    assert e.working.number == 10 and driver.task_window == 10 and not driver.window_withheld
    obs = Read("Game", [Element(1, "AXGroup", "board", "", 0, 0, 800, 600, ref="btn")], pid=7)
    assert e.runner.run(Action("click_at", x=50, y=50), obs).startswith("ok")  # a skill's click_at
    assert e.runner.run(Action("click", element=1), obs).startswith("ok")  # the text brain's click
    assert {c[2] for c in fb.calls if c[0] == "landing"} == {10}  # checked against the working window, both
    e._end_task("✅ done")
    assert driver.task_window is None and not driver.window_withheld


def test_the_task_window_follows_the_working_window_into_a_window_the_task_opened_and_back():
    e, fb, logs = _task_window_engine(numbers=(10, 20), focus=20)
    e._resolved_number = 10
    e._announce_target()
    driver = e.runner.executor.driver
    e.desktop.numbers.append(11)  # a Save dialog of the task's, in front
    e.working.mine.add(11)
    e.working.came_from.append((10, "W10"))
    e._resolved_number = 11
    e._announce_target("a window it opened", opened=True)
    assert e.working.number == 11 and driver.task_window == 11  # real input into the task's own new window
    e.desktop.numbers.remove(11)  # it closed: back to the window it came from
    assert e._working_gone() == ""
    assert e.working.number == 10 and driver.task_window == 10


def test_his_focused_window_is_never_the_task_window_and_a_withheld_task_gets_no_real_input():
    from wingman.lanes import NO_WINDOW
    from wingman.perception import Element

    e, fb, logs = _task_window_engine(numbers=(10, 20), focus=20)  # his document 20 focused, nothing settled
    e._announce_target()
    driver = e.runner.executor.driver
    assert e.working.withheld and driver.window_withheld and driver.task_window is None
    obs = Read("Game", [Element(1, "AXGroup", "board", "", 0, 0, 800, 600, ref="btn")], pid=7)
    out = e.runner.run(Action("click_at", x=50, y=50), obs)
    assert out.startswith("not done") and NO_WINDOW.split(",")[0] in out
    assert not any(c[0] in ("hid_click", "landing", "landing_before") for c in fb.calls)


# --- real keys and the real wheel get the same check as a real click, just before each is posted


def _driver_over(target):
    from test_lanes import SEEN, FakeBackend

    from wingman.lanes import Driver

    fb = FakeBackend(target)
    d = Driver(fb)
    d.watcher = SEEN
    return d, fb


def _posted(fb) -> list:
    return [c for c in fb.calls if c[0] in ("hid_wheel", "hid_click") or c[0] in ("key", "type") and c[1] is None]


def test_real_keys_go_only_to_the_tasks_window_with_him_quiet():
    from wingman.lanes import Target

    d, fb = _driver_over(Target(pid=7))
    d.set_task_window(10)
    fb.keyed = ("another window has the keyboard, not the window I am working in, so I did not press keys", "")
    for kind, kw in (("key", {"keys": "space"}), ("type", {"text": "hi"}), ("key_down", {"keys": "w"})):
        out = d.run(kind, fb.inspect(7, None, None), only=("hid_keys",), **kw)
        assert out.refused == "covered" and "another window has the keyboard" in out.detail, kind
    assert _posted(fb) == [] and {c[2] for c in fb.calls if c[0] == "key_landing"} == {10}
    fb.keyed = ("", "")
    d.clock = lambda: time.monotonic() + 60  # after the back-off from those refusals
    d.last_moment = lambda stage="": "you used the mouse or keyboard, so I did not press keys" \
        if stage == "press" else ""
    out = d.run("key", fb.inspect(7, None, None), keys="space", only=("hid_keys",))
    assert out.refused == "active" and _posted(fb) == []  # he started typing after the lane was entered
    d.last_moment = None
    assert d.run("key", fb.inspect(7, None, None), keys="space", only=("hid_keys",)).ok
    assert [c[3] for c in _posted(fb)] == [True, False]


def test_the_real_wheel_scrolls_only_where_the_tasks_window_is_on_top_with_him_quiet():
    from wingman.lanes import Target

    d, fb = _driver_over(Target(pid=7, point=(5, 5)))
    fb.results["scroll_focus"] = None
    d.set_task_window(10)
    fb.landed = ("another window is on top at that point (Slack), so I did not click", "")
    out = d.scroll(fb.inspect(7, None, (5, 5)), -3)
    assert out.refused == "covered" and "Slack" in out.detail and "did not scroll" in out.detail
    assert _posted(fb) == [] and [c[2] for c in fb.calls if c[0] == "landing"] == [10]
    fb.landed = ("", "")
    d.last_moment = lambda stage="": "you used the mouse or keyboard" if stage == "press" else ""
    assert d.scroll(fb.inspect(7, None, (5, 5)), -3).refused == "active" and _posted(fb) == []
    d.last_moment = None
    assert d.scroll(fb.inspect(7, None, (5, 5)), -3).ok


def test_the_key_window_check_reads_the_front_app_and_its_focused_window(monkeypatch):
    from wingman import executor, perception
    from wingman.executor import MacBackend
    from wingman.lanes import Target

    focused = {"n": 11}
    monkeypatch.setattr(executor, "AXApp", lambda pid: "app")
    monkeypatch.setattr(executor, "_ax", lambda el, attr: "focused" if attr == "AXFocusedWindow" else None)
    monkeypatch.setattr(perception, "window_number", lambda w: focused["n"] if w == "focused" else None)
    monkeypatch.setattr(perception, "frontmost_app", lambda: ("Terminal", 99))
    b, t = MacBackend(), Target(pid=7)
    assert "another app has the keyboard" in b.key_landing(t, 10)[0]  # an app-only activation did not take
    monkeypatch.setattr(perception, "frontmost_app", lambda: ("Google Chrome", 7))
    assert "another window has the keyboard" in b.key_landing(t, 10)[0]  # the app's other window is key
    focused["n"] = None
    assert "cannot tell" in b.key_landing(t, 10)[0]
    focused["n"] = 10
    assert b.key_landing(t, 10) == ("", "")
    monkeypatch.setattr(own_windows, "windows_of", lambda pid: 2)
    assert "more than one window" in b.key_landing(t, None)[0]
    monkeypatch.setattr(own_windows, "windows_of", lambda pid: 1)
    why, unchecked = b.key_landing(t, None)
    assert why == "" and "not checked" in unchecked


# --- a called-off click leaves his front app alone; refusals do not thrash focus and count toward a stall


def test_a_click_called_off_for_his_input_never_switches_him_back_to_his_previous_app(monkeypatch):
    import pytest

    from wingman import executor, perception
    from wingman.lanes import Target, Yielded

    pointer = [80.0, 90.0]
    b, warped = _foreground_backend(monkeypatch, pointer)
    monkeypatch.setattr(perception, "frontmost_app", lambda: ("Terminal", 99))  # he was in the terminal
    activated = []
    monkeypatch.setattr(executor, "_activate", lambda pid, wait=0.25: activated.append(pid))
    monkeypatch.setattr(executor, "_is_frontmost", lambda pid: True)
    t = Target(pid=7)
    with b.foreground(t):
        pass
    assert activated == [7, 99]  # a click done: back to the terminal
    for refused in ("active", "watcher"):
        activated.clear()
        with pytest.raises(Yielded):
            with b.foreground(t):
                raise Yielded("you used the mouse or keyboard, so I did not click", refused)
        assert activated == [7], refused  # he may have brought the app forward himself: it stays in front
    activated.clear()
    with pytest.raises(Yielded):
        with b.foreground(t):
            raise Yielded("another window is on top at that point (Slack), so I did not click", "covered")
    assert activated == [7, 99]  # Wingman's own refusal: his app comes back


def test_what_an_activation_would_not_move_refuses_the_click_before_the_app_is_activated():
    from test_lanes import button

    me, chrome = 9, 42
    banner = win(5, 77, 0, 0, 300, 60, kCGWindowOwnerName="Notification Center", kCGWindowLayer=25)
    slack = win(6, 78, 0, 0, 400, 300, kCGWindowOwnerName="Slack", kCGWindowLayer=0)
    panel = win(3, me, 0, 0, 500, 500, kCGWindowName="Wingman", kCGWindowLayer=3)
    target = win(10, chrome, 0, 0, 800, 600, kCGWindowLayer=0)
    assert "Notification Center" in own_windows.unmoved_above([banner, target], (10, 10), me, chrome, False)
    assert own_windows.unmoved_above([slack, target], (10, 10), me, chrome, False) == ""  # moved behind it
    assert "Slack" in own_windows.unmoved_above([slack, target], (10, 10), me, chrome, True)  # no activation
    assert own_windows.unmoved_above([panel, target], (10, 10), me, chrome, False) == ""  # checked afterwards
    assert own_windows.unmoved_above([target, banner], (10, 10), me, chrome, False) == ""  # the banner behind

    d, fb = _driver_over(button(role="AXGroup", actions=(), size=(800, 600)))
    announced = []
    d.on_foreground = lambda kind, m: announced.append(m)
    fb.ahead = "another window is on top at that point (Notification Center) and stays there ..."
    out = d.click_at(fb.inspect(7, "btn", (10, 10)))
    assert out.refused == "covered" and "Notification Center" in out.detail
    assert announced == [] and not any(c[0] in ("foreground", "hid_click") for c in fb.calls)


def test_repeated_covered_refusals_back_off_instead_of_activating_the_app_each_time():
    from test_lanes import button

    d, fb = _driver_over(button(role="AXGroup", actions=(), size=(800, 600)))
    now = [100.0]
    d.clock = lambda: now[0]
    fb.landed = ("another window is on top at that point (Slack), so I did not click", "")
    for _ in range(2):  # refused after the activation (the window list after it): two activations
        assert d.click_at(fb.inspect(7, "btn", (10, 10))).refused == "covered"
    assert [c[0] for c in fb.calls].count("foreground") == 2
    for _ in range(5):  # within the back-off: refused with the same line, nothing activated or read
        out = d.click_at(fb.inspect(7, "btn", (10, 10)))
        assert out.refused == "covered" and "Slack" in out.detail
    assert [c[0] for c in fb.calls].count("foreground") == 2
    now[0] += 9.0  # past the longest back-off
    fb.landed = ("", "")
    assert d.click_at(fb.inspect(7, "btn", (10, 10))).ok
    fb.landed = ("another window is on top at that point (Slack), so I did not click", "")
    for _ in range(2):
        assert d.click_at(fb.inspect(7, "btn", (10, 10))).refused == "covered"
    assert [c[0] for c in fb.calls].count("foreground") == 5  # a click that went through ended the row


def _covered_run(e, fb, n, started_ago):
    from test_engine import _reply

    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now, 0)
    st = _first_decision_state([go])
    st.started = now - started_ago
    for _ in range(n):
        event = _reply(st, go, 0.05)
        event.action = Action("click_at", x=100, y=60)
        e._handle(st, event, lambda w: False, False)
    return st


def test_clicks_refused_as_covered_count_toward_the_stall_signal():
    e, st, frame, fb, logs, records = cursor_engine()
    fb.ahead = "another window is on top at that point (Notification Center) and stays there, so I did not click"
    stalls = []
    e.on_stall = stalls.append
    st = _covered_run(e, fb, 12, started_ago=11)
    assert clicked(fb) == [] and not any(c[0] == "foreground" for c in fb.calls)
    assert len(stalls) == 1 and stalls[0]["reasons"] == {"covered": 10}


def test_a_kept_decision_ends_the_stretch_of_dropped_ones():
    from test_engine import _reply

    e, st, frame, fb, logs, records = cursor_engine()
    stalls = []
    e.on_stall = stalls.append
    fb.ahead = "another window is on top at that point (Notification Center) and stays there, so I did not click"
    st = _covered_run(e, fb, 9, started_ago=11)
    fb.ahead = ""
    e.runner.executor.driver.clock = lambda: time.monotonic() + 60  # past the back-off
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, time.monotonic(), 0)
    event = _reply(st, go, 0.05)
    event.action = Action("click_at", x=100, y=60)
    e._handle(st, event, lambda w: False, False)
    assert clicked(fb) == [(100.0, 60.0)] and st.dropped_row == {}  # kept and acted on: the stretch ends
    fb.ahead = "another window is on top at that point (Notification Center) and stays there, so I did not click"
    for _ in range(9):
        later = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, time.monotonic() + 1, 0)
        event = _reply(st, later, 0.05)
        event.action = Action("click_at", x=100, y=60)
        e._handle(st, event, lambda w: False, False)
    assert stalls == [] and st.dropped_row == {"covered": 9}


# --- the real lookups behind a lane's click, exercised with fakes (not a landing that always says it lands)


def _real_lookups_executor(monkeypatch, windows, listed):
    """MacExecutor over the real MacBackend: its inspect (element_at), landing_before and landing (own_windows over
    the window list) run on fake Accessibility and window-server data; only the activation and the posting of the
    click are replaced. Returns (executor, clicks)."""
    from contextlib import contextmanager

    from wingman.executor import MacExecutor

    _fake_ax(monkeypatch, windows, listed)
    ex = MacExecutor(watcher=lambda since: "")
    clicks = []

    @contextmanager
    def foreground(t):
        yield

    def hid_click(point, button, count, check=None):
        check("move")
        check("press")
        clicks.append(point)

    monkeypatch.setattr(ex.backend, "foreground", foreground)
    monkeypatch.setattr(ex.backend, "hid_click", hid_click)
    return ex, clicks


def test_a_lane_click_checks_the_real_element_window_and_window_list(monkeypatch):
    listed = [win(11, 7, 0, 0, 400, 300, kCGWindowLayer=0), win(10, 7, 0, 0, 800, 600, kCGWindowLayer=0)]
    ex, clicks = _real_lookups_executor(monkeypatch, [(11, 0, 0, 400, 300), (10, 0, 0, 800, 600)], listed)
    ex.driver.set_task_window(10)
    out = ex.click_at((50, 50), pid=7)  # his window 11 of the same app is in front of the task's window there
    assert out.refused == "covered" and "not the window I am working in" in out.detail and clicks == []
    out = ex.click_at((500, 500), pid=7)  # only the task's window there, and on top
    assert out.ok and clicks == [(500, 500)]
    ex.driver.set_task_window(None)
    ex.driver.clock = lambda: time.monotonic() + 60
    out = ex.click_at((50, 50), pid=7)
    assert out.refused == "covered" and "more than one window" in out.detail and clicks == [(500, 500)]


def test_the_check_before_activation_reads_the_element_window_too(monkeypatch):
    from wingman.executor import MacBackend

    _fake_ax(monkeypatch, [(11, 0, 0, 400, 300), (10, 0, 0, 800, 600)], [])
    b = MacBackend()
    assert "not the window I am working in" in b.landing_before((50, 50), b.inspect(7, None, (50, 50)), window=10)
    assert b.landing_before((500, 500), b.inspect(7, None, (500, 500)), window=10) == ""


def test_typing_at_a_point_clicks_there_only_where_the_click_lands():
    from wingman.lanes import Target

    d, fb = _driver_over(Target(pid=7, point=(5, 5)))
    fb.landed = ("another window is on top at that point (Slack), so I did not click", "")
    out = d.run("type", fb.inspect(7, None, (5, 5)), text="hi")  # only a point: a real click focuses it first
    assert out.refused == "covered" and "Slack" in out.detail and _posted(fb) == []


# --- fix-soon items


def test_the_windows_at_the_click_point_are_read_last(monkeypatch):
    import os
    import sys
    import types

    reads = []
    target = win(10, 42, 0, 0, 800, 600)

    def window_list(option, rel):
        reads.append(option)
        return [target, win(4, os.getpid())]

    fake = types.SimpleNamespace(kCGWindowListOptionOnScreenOnly=1, kCGWindowListOptionAll=0, kCGNullWindowID=0,
                                 CGWindowListCopyWindowInfo=window_list)
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    monkeypatch.setattr(own_windows, "PASSIVE", {4})
    assert REAL_LANDING((10, 10), 10, 42) == ("", "")
    assert reads == [0, 1]  # every window (to prune the passive ones) first, the windows on screen last


def test_a_watcher_that_stays_off_after_a_cursor_click_says_so_and_to_restart():
    e, st, frame, fb, logs, records = cursor_engine()
    read = Read("Google Chrome", [], pid=42)
    assert e._cursor_click(st, Action("click_at", x=50, y=50), read, frame).startswith("ok")
    e.control.tap_ok = False  # macOS switched it off and it did not come back
    assert e._stop_reason(st, lambda: "") == "cursor"
    line = next(x for x in logs if "Gave your cursor back" in x)
    assert "did not come back" in line and "Restart Wingman" in line and "for a moment" not in line


def test_a_reactive_click_uses_the_working_window_and_frames_of_another_window_restart_the_run():
    e, fb, logs = _task_window_engine(numbers=(10, 11), focus=10)
    e._resolved_number = 10
    e._announce_target()
    st = _TaskState("g", 7, "Game", time.monotonic(), run=1)
    frame = Frame(1, page(GREEN, 10, 10), None, time.monotonic(), 0, True, False)
    st.frames = SimpleNamespace(window_id=10, next=lambda after, timeout: None)
    read = Read("Game", [], pid=7)
    assert e._cursor_click(st, Action("click_at", x=50, y=50), read, frame).startswith("ok")
    assert {c[2] for c in fb.calls if c[0] == "landing"} == {10}
    assert e._stop_reason(st, lambda: "") == ""
    e.desktop.numbers.append(12)  # the task's own dialog becomes the working window
    e.working.mine.add(12)
    e._resolved_number = 12
    e._announce_target("a window it opened", opened=True)
    fb.calls.clear()
    out = e._cursor_click(st, Action("click_at", x=50, y=50), read, frame)
    assert out.startswith("not done") and "not the window I am working in" in out and clicked(fb) == []
    assert e._stop_reason(st, lambda: "") == "retarget"  # the next run watches window 12
    assert e.runner.executor.driver.task_window == 12


def test_reactive_keys_agree_with_the_working_window_his_same_titled_tab_and_another_working_window_get_none():
    from wingman.live.working_window import Tab

    e, app, logs, records = engine(ColourBrain())
    mine, his = object(), object()
    selected = {"tab": mine}

    class Desk(_Desk):
        def tabs(self, pid, number):
            return [Tab(his, selected["tab"] is his, "Reaction"), Tab(mine, selected["tab"] is mine, "Reaction")]

    e.desktop = Desk((10,), 10)
    e.task_active = True
    e.working.pid, e.working.number, e.working.his_tabs = 42, 10, [(0, his)]
    e.focused_window_id = lambda pid: 10
    e.key_window = lambda pid: "Reaction - Google Chrome"  # his tab has the same title as the task's
    st = _key_state(e, 10)
    assert e._not_key_window(st, 42) == ""
    selected["tab"] = his
    why = e._not_key_window(_key_state(e, 10), 42)
    assert "one of your own tabs" in why
    selected["tab"] = mine
    e.working.number = 11  # the working window moved (a window of the task's): the watched one gets no key
    assert "not the window I am working in" in e._not_key_window(_key_state(e, 10), 42)


# --- refusals the model sees say what to do instead


def test_the_watcher_off_line_is_said_once_per_task_and_says_what_to_do_instead():
    from test_lanes import button

    from wingman.perception import Element

    canvas = button(role="AXGroup", actions=(), size=(800, 600))
    runner, fb, logs, waited = _wired_runner(canvas, Control())  # no Input Monitoring
    obs = Read("Game", [Element(1, "AXGroup", "board", "", 0, 0, 800, 600, ref="btn")], pid=7)
    first = runner.run(Action("click_at", x=50, y=50), obs)
    assert "restart Wingman" in first and "keys in the background" in first and "ask the user" in first
    again = runner.run(Action("click_at", x=60, y=50), obs)
    assert "said above" in again and "restart Wingman" not in again and "keys in the background" in again
    assert sum("restart Wingman" in line for line in logs) == 1
    runner.new_task()
    assert "restart Wingman" in runner.run(Action("click_at", x=50, y=50), obs)


def test_a_menu_of_the_target_app_over_the_point_refuses_with_what_to_do_instead():
    me, chrome = 9, 42
    menu = win(30, chrome, 0, 0, 300, 200, kCGWindowLayer=101)  # an open select's list, above the page
    target = win(10, chrome, 0, 0, 800, 600)
    for window in (10, None):
        why, _ = own_windows.landing_in([menu, target], (10, 10), me, window=window, pid=chrome)
        assert "menu, pop-up or suggestion list" in why and "keys in the background" in why, window
    assert own_windows.landing_in([menu, target], (10, 300), me, window=10, pid=chrome) == ("", "")


def test_several_windows_and_no_working_window_says_what_to_do_instead():
    me, chrome = 9, 42
    a, b = win(10, chrome, 0, 0, 800, 600), win(11, chrome, 0, 0, 800, 600)
    why, _ = own_windows.landing_in([a, b], (10, 10), me, pid=chrome)
    assert "more than one window" in why and "background" in why and "ask the user" in why


def test_the_startup_line_without_input_monitoring_says_real_cursor_and_keys_are_off(tmp_path, monkeypatch):
    from fakes import FakeApp, FakeScreen, ScriptedBrain

    from wingman.config import Settings
    from wingman.live.headless import HeadlessAgent

    monkeypatch.setattr(Control, "start", lambda self: False)
    app, logs = FakeApp(name="Google Chrome", pid=42), []
    a = HeadlessAgent(Settings(home=tmp_path), log=logs.append, brain=ScriptedBrain([]), observer=app, executor=app,
                      screen=FakeScreen(), clients=(None, None), frontmost=lambda: ("Google Chrome", 42))
    try:
        line = next(line for line in logs if "Input Monitoring is off" in line)
    finally:
        a.close()
    assert "real cursor and keys are not used" in line and "restart Wingman" in line


def test_a_clocks_small_ticks_below_the_change_tolerance_still_make_its_cell_noise():
    """A clock's digit at a cell's edge moves the cell by less than the change tolerance at most ticks and by more at
    some: the small ticks (a third of the tolerance and up) count toward noise, so the one big tick after the
    decision does not cancel it; below a third they do not, and a lamp that flipped once still cancels."""
    from wingman.live import change
    from wingman.live.engine import FrameDiff

    def frame(ts, clock=100.0, lamp=100.0):
        img = np.full((change.ROWS * 10, change.COLS * 10, 3), 100, dtype=np.uint8)
        img[0:10, 0:10] = clock  # the clock's cell, top left
        img[100:110, 200:210] = lamp  # a status lamp, far from it
        return Shot(Image.fromarray(img), 0, 0, 320, 200, ts, 0)

    for tick, noise in ((4.0, True), (1.0, False)):  # 4 is above a third of the tolerance (2) and below it (6)
        d = FrameDiff(lambda: 0.0)
        for i, ts in enumerate((1.0, 1.5, 2.0, 2.5)):
            d.update(frame(ts, clock=100.0 + tick * (i % 2)))
        noisy = d.noisy(2.5, (change.ROWS, change.COLS))
        assert bool(noisy[0, 0]) is noise, tick
        assert not noisy[10, 20]  # the lamp's cell is not noise


def test_the_covered_back_off_does_not_carry_over_into_the_next_task():
    e, st, frame, fb, logs, _ = cursor_engine()
    fb.landed = ("another window is on top at that point (Slack), so I did not click", "")
    read = Read("Google Chrome", [], pid=42)
    for _ in range(3):
        e._cursor_click(st, Action("click_at", x=50, y=50), read, frame)
    fb.landed = ("", "")
    assert e._cursor_click(st, Action("click_at", x=50, y=50), read, frame).startswith("not done")  # backing off
    e.runner.new_task()
    assert e._cursor_click(st, Action("click_at", x=50, y=50), read, frame).startswith("ok")


def test_the_executor_has_no_raw_input_around_the_drivers_checks():
    from wingman.executor import MacExecutor

    for name in ("click", "move", "scroll", "key", "type_text", "_post"):
        assert not hasattr(MacExecutor, name), name


def test_posted_keys_go_only_when_main_and_focused_window_are_both_the_task_window_a_sheet_counting_as_it(
        monkeypatch):
    """Surviving mutants E1 (main OR focused would do) and E2 (one unreadable would do); D8: a sheet attached to the
    task's window (its own number, now AXFocusedWindow) does not block keys meant for that window's task."""
    from wingman import executor, perception
    from wingman.executor import MacBackend
    from wingman.lanes import Target

    ax = {"AXMainWindow": "main", "AXFocusedWindow": "focused"}
    roles, parents = {}, {}
    numbers = {"main": 10, "focused": 10, "sheet": 55, "other": 11}

    def fake_ax(el, attr):
        if el == "app":
            return ax.get(attr)
        if attr == "AXRole":
            return roles.get(el)
        if attr == "AXParent":
            return parents.get(el)
        return None

    monkeypatch.setattr(executor, "AXApp", lambda pid: "app")
    monkeypatch.setattr(executor, "_ax", fake_ax)
    monkeypatch.setattr(perception, "window_number", lambda w: numbers.get(w))
    b, t = MacBackend(), Target(pid=7)
    assert b.pid_key_landing(t, 10) == ""
    ax["AXFocusedWindow"] = "other"  # main is the task's, focused is another: no keys (E1)
    assert "another window of the app has the keyboard" in b.pid_key_landing(t, 10)
    ax["AXFocusedWindow"], ax["AXMainWindow"] = "focused", "other"
    assert "another window of the app has the keyboard" in b.pid_key_landing(t, 10)
    ax["AXMainWindow"] = None  # one of them unreadable: no keys (E2)
    assert "cannot tell" in b.pid_key_landing(t, 10)
    ax["AXMainWindow"], ax["AXFocusedWindow"] = "main", "sheet"
    roles["sheet"], parents["sheet"] = "AXSheet", "main"  # a Save sheet on the task's window
    assert b.pid_key_landing(t, 10) == ""
    parents["sheet"] = "other"  # a sheet of another window is not the task's
    assert "another window of the app has the keyboard" in b.pid_key_landing(t, 10)
