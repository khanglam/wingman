"""Game input: held keys go straight to the executor (no tree read per key), w.click_at goes through every guard,
and a pixel read retries once when a capture comes back empty. Fakes only."""

import numpy as np

from fakes import FakeApp
from wingman.lanes import BACKGROUND, FOREGROUND, Outcome
from wingman.perception import Element
from wingman.pixels import WindowFrame
from wingman.routines import API_DOC, run_routine
from wingman.runner import ActionRunner
from sims import SimClock
from wingman.world import Budget, World


class KeyExecutor:
    def __init__(self):
        self.calls = []

    def key_down(self, keys, pid=None, ref=None):
        self.calls.append(("down", keys, pid))
        return Outcome(True, "key_down", "pid_keys", BACKGROUND)

    def key_up(self, keys, pid=None, ref=None):
        self.calls.append(("up", keys, pid))
        return Outcome(True, "key_up", "pid_keys", BACKGROUND)

    def click_at(self, point, pid, button="left", count=1):
        self.calls.append(("click_at", point, pid, button, count))
        return Outcome(True, "click_at", "hid_click", FOREGROUND)

    def execute(self, action, point, pid=None, ref=None):
        self.calls.append(("execute", action.kind))


class CountingApp(FakeApp):
    reads = 0

    def observe(self, vision, pid=None):
        self.reads += 1
        return super().observe(vision, pid)


def world(app=None, ex=None, host=None, budget=None, pixels=None, confirm=True):
    app = app or CountingApp(name="Google Chrome", pid=42)
    ex = ex or KeyExecutor()
    runner = ActionRunner(ex, lambda d, r: confirm, "risky", host, log=lambda *_: None)
    clock = SimClock()
    return World(app, runner, pid=app.pid, budget=budget or Budget(stall_actions=0), clock=clock, sleep=clock.sleep,
                 log=lambda *_: None, pixels=pixels), ex, app


def test_held_keys_skip_the_tree_read_and_the_runner():
    w, ex, app = world()
    r = run_routine('''
def run(w):
    for i in range(300):
        w.key_down("left")
        w.key_up("left")
    w.key_down("space")
    w.done("played")
''', w)
    assert r.success and app.reads == 0  # not one Accessibility read for 601 key events
    assert ex.calls[:2] == [("down", "left", 42), ("up", "left", 42)] and r.actions == 601
    assert w.trace == ["held keys: left down ×300, left up ×300, space down ×1"]  # one line, with counts
    assert ex.calls[-1] == ("up", "space", 42)  # released when the routine ended


def test_held_keys_never_go_to_wingmans_own_console_or_nowhere():
    w, ex, app = world(host=42)
    r = run_routine("def run(w):\n    w.done(str(w.key_down('left')))\n", w)
    assert r.summary == "False" and ex.calls == []
    assert "Wingman's own console" in w.trace[-1]
    w, ex, app = world()
    w.pid = None
    assert w.key_down("left") is False and ex.calls == []


def test_held_keys_that_change_nothing_still_stall():
    w, ex, app = world(budget=Budget(stall_actions=8))
    r = run_routine("def run(w):\n    while True:\n        w.key_down('left')\n        w.key_up('left')\n", w)
    assert r.error == "stalled: nothing on screen changed for 8 actions" and r.actions == 8


def test_click_at_goes_through_the_runner_and_its_guards():
    app = CountingApp(name="Google Chrome", pid=42)
    app.add("AXImage", "canvas", x=100, y=100)
    w, ex, _ = world(app)
    r = run_routine("def run(w):\n    w.click_at(110, 105, count=2)\n    w.done('clicked')\n", w)
    assert r.success and ex.calls == [("click_at", (110.0, 105.0), 42, "left", 2)]
    w, ex, _ = world(app, host=42)
    assert w.click_at(110, 105) is False and ex.calls == []  # Wingman's own console
    risky = CountingApp(name="Mail", pid=43)
    risky.elements.append(Element(0, "AXButton", "Send", "", 0, 0, 200, 200))
    w, ex, _ = world(risky, confirm=False)
    r = run_routine("def run(w):\n    w.click_at(50, 50)\n", w)
    assert r.halted and "denied" in r.error and ex.calls == []
    w, ex, _ = world(app, ex=type("NoClick", (), {"execute": lambda *a, **k: None})())
    assert w.click_at(1, 1) is False and "cannot click at a point" in w.trace[-1]


class FlakyPixels:
    def __init__(self, misses):
        self.misses = misses

    def window(self, pid):
        return (0.0, 0.0, 10.0, 10.0)

    def grab(self, pid, region=None):
        if self.misses:
            self.misses -= 1
            return None
        rgb = np.full((20, 20, 3), 200, dtype=np.uint8)
        return WindowFrame(rgb, 0, 0, 10, 10, 0.0) if region is None else WindowFrame(rgb[:2, :2], *region, 0.0)


def test_an_empty_capture_is_retried_once_then_explained():
    w, *_ = world(pixels=FlakyPixels(1))
    assert w.pixel(1, 1) == (200, 200, 200)
    w, *_ = world(pixels=FlakyPixels(2))
    r = run_routine("def run(w):\n    w.pixel(1, 1)\n", w)
    assert "no frame from the app's window this time; read again" in r.error


def test_api_doc_covers_click_at_and_loop_rate():
    assert "w.click_at(x, y)" in API_DOC and "uses your real cursor briefly; only for things with" in API_DOC
    assert "20-30 rounds a second: w.wait(0.03) to w.wait(0.05)" in API_DOC


def test_a_scripts_held_key_is_not_sent_while_another_window_of_the_app_has_the_keyboard():
    from test_lanes import SEEN, FakeBackend

    from wingman.executor import MacExecutor
    from wingman.lanes import Target

    fb = FakeBackend(Target(pid=42, bundle="com.google.Chrome"))
    ex = MacExecutor(backend=fb, watcher=SEEN)
    ex.driver.background_only = True
    ex.driver.set_task_window(10)
    fb.pid_keyed = "another window of the app has the keyboard, not the window I am working in, so I sent no keys"
    w, _, app = world(ex=ex)
    assert w.key_down("left") is False
    assert not any(c[0] == "key" for c in fb.calls) and "another window" in w.trace[-1]
    fb.pid_keyed = ""
    assert w.key_down("left") is True and any(c[0] == "key" and c[3] for c in fb.calls)
