"""The routine watchdog: no tracing, so compute-heavy programs run at full speed; a routine that must stop is
stopped from outside (asynchronously in its own code, by the World inside a World call). Real threads, real time."""

import sys
import threading
import time

from fakes import FakeApp, make_world
from wingman.routines import run_routine

MINIMAX = '''
LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def winner(b):
    for a, c, d in LINES:
        if b[a] and b[a] == b[c] == b[d]:
            return b[a]
    return ""


def score(b, turn):
    won = winner(b)
    if won == "X":
        return 1
    if won == "O":
        return -1
    if all(b):
        return 0
    best = None
    for i in range(9):
        if not b[i]:
            b[i] = turn
            v = score(b, "O" if turn == "X" else "X")
            b[i] = ""
            best = v if best is None else (max(best, v) if turn == "X" else min(best, v))
    return best


def run(w):
    w.look()
    w.done(str(score([""] * 9, "X")))
'''


def counter_world():
    app = FakeApp()
    app.add("AXButton", "Add")
    return make_world(app)


def test_a_full_minimax_from_an_empty_board_runs_at_full_speed_without_tracing(monkeypatch):
    plain = {}
    started = time.monotonic()
    exec(compile(MINIMAX.replace("def run(w):", "def _unused(w):"), "<plain>", "exec"), plain)
    plain["score"]([""] * 9, "X")
    plain_s = time.monotonic() - started

    def no_tracing(fn):
        raise AssertionError("a routine must not be traced")

    monkeypatch.setattr(sys, "settrace", no_tracing)
    started = time.monotonic()
    r = run_routine(MINIMAX, counter_world())
    watched_s = time.monotonic() - started
    assert r.success and r.summary == "0", r.error  # the old line counter killed this after ~1 s
    assert watched_s < plain_s * 2 + 0.3


def test_a_cpu_loop_is_stopped_by_the_compute_budget_soon_after_it_runs_out():
    started = time.monotonic()
    r = run_routine("def run(w):\n    w.look()\n    while True:\n        pass\n", counter_world(), compute_seconds=0.5)
    took = time.monotonic() - started
    assert 0.5 <= took < 0.75 and not r.halted
    assert r.error.startswith("stalled: your program computed for 0.5 s without reading the screen (last line: 3).")
    assert "limit the depth or remember results; if it is waiting, call w.wait()" in r.error and r.line == 3


def test_cancel_stops_a_cpu_loop_within_a_fraction_of_a_second_even_through_except_exception():
    cancel = threading.Event()
    app = FakeApp()
    world = make_world(app, cancel=cancel)
    threading.Timer(0.3, cancel.set).start()
    started = time.monotonic()
    r = run_routine("def run(w):\n    while True:\n        try:\n            x = 1\n        except Exception:\n"
                    "            pass\n", world, compute_seconds=0)
    assert r.halted and r.error == "interrupted" and time.monotonic() - started < 0.55


def test_a_routine_that_ends_leaves_nothing_pending_in_the_thread():
    for code in ("def run(w):\n    w.done('quick')\n", "def run(w):\n    while True:\n        pass\n"):
        r = run_routine(code, counter_world(), compute_seconds=0.2)
        assert r.summary == "quick" or r.error.startswith("stalled")
        busy_until = time.monotonic() + 0.4  # plain Python in the same thread afterwards: nothing lands here
        n = 0
        while time.monotonic() < busy_until:
            n += 1
    second = run_routine("def run(w):\n    w.done('second')\n", counter_world())
    assert second.summary == "second"


def test_halts_inside_a_world_call_come_from_the_world_itself():
    app = FakeApp()
    app.add("AXButton", "Add")
    cancel = threading.Event()
    world = make_world(app, cancel=cancel)
    app.on_observe = lambda a: cancel.set()
    r = run_routine("def run(w):\n    while True:\n        w.look()\n", world)
    assert r.halted and r.error == "interrupted"


def test_long_thinking_is_not_an_idle_screen():
    from wingman.sims import SimClock
    from wingman.world import Budget

    app = FakeApp()
    app.add("AXButton", "Add")
    clock = SimClock()
    world = make_world(app, clock=clock, budget=Budget(stall_seconds=20))
    code = ("def run(w):\n    w.look()\n    w.wait(15)\n    t = time.time() + 0.8\n    while time.time() < t:\n"
            "        pass\n    w.wait(4)\n    w.look()\n    w.done('thought')\n")
    world.clock = clock  # sim time passes in waits only; the 0.8 s of computing is credited back
    assert run_routine(code, world).success
