"""Routines: model-written code runs at machine speed, but only through the World, and can always be stopped."""

import os
import threading

import pytest

from fakes import TIC_TAC_TOE_ROUTINE, FakeApp, TicTacToe, make_world
from wingman.control import Control
from wingman.routines import RoutineError, extract_code, run_routine, validate
from wingman.world import Budget


def app_with_counter():
    app = FakeApp()
    count = {"n": 0}

    def bump(a, action):
        count["n"] += 1
        a.elements[1].label = f"Count {count['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app, count


def test_a_valid_routine_reads_acts_and_finishes():
    app, count = app_with_counter()
    code = '''
def run(w):
    while not w.has_text("Count 3"):
        w.click(w.find(role="Button", label="add")[0])
    w.done("counted to 3")
'''
    r = run_routine(code, make_world(app))
    assert r.success and r.summary == "counted to 3" and count["n"] == 3 and r.actions == 3


def test_fail_and_returning_without_done():
    app, _ = app_with_counter()
    r = run_routine("def run(w):\n    w.fail('no Add button')\n", make_world(app))
    assert not r.success and r.summary == "no Add button" and not r.halted
    r = run_routine("def run(w):\n    return 1\n", make_world(app))
    assert not r.success and "without calling w.done()" in r.error


ESCAPES = {
    "import": "import os\ndef run(w): pass",
    "dunder import": "def run(w): __import__('os')",
    "class walk": "def run(w): ().__class__.__bases__[0].__subclasses__()",
    "getattr": "def run(w): getattr(w, '_world')",
    "format walk": "def run(w): '{0.__class__}'.format(w)",
    "format via str": "def run(w): str.format('{0._world}', w)",
    "format_map": "def run(w): '{x}'.format_map({'x': 1})",
    "frame walk": "def run(w):\n    g = (x for x in [1])\n    g.gi_frame.f_back",
    "traceback": "def run(w):\n    try:\n        1/0\n    except Exception as e:\n        e.__traceback__",
    "mro": "def run(w): int.mro()",
    "bare except": "def run(w):\n    try:\n        pass\n    except:\n        pass",
    "except BaseException": "def run(w):\n    try:\n        pass\n    except BaseException:\n        pass",
    "except expression": "def run(w):\n    try:\n        pass\n    except (Exception, nope):\n        pass",
    "rebind Exception": "Exception = 1\ndef run(w): pass",
    "shadow by parameter": "def run(w, Exception=None): pass",
    "finally swallows": "def run(w):\n    while True:\n        try:\n            w.look()\n        finally:\n            continue",
    "with": "def run(w):\n    with w:\n        pass",
    "__del__": "class A:\n    def __del__(self): pass\ndef run(w): pass",
    "metaclass": "class A(metaclass=list): pass\ndef run(w): pass",
    "eval": "def run(w): eval('1')",
    "open": "def run(w): open('/etc/passwd')",
    "builtins": "def run(w): __builtins__",
    "fullwidth getattr": "def run(w): ｇetattr(w, 'x')",
    "AttributeError.obj": "def run(w):\n    try:\n        w.nope\n    except AttributeError as e:\n        e.obj",
    "no run": "def go(w): pass",
}


@pytest.mark.parametrize("name", sorted(ESCAPES))
def test_escape_attempts_are_rejected(name):
    with pytest.raises(RoutineError):
        validate(ESCAPES[name])
    r = run_routine(ESCAPES[name], make_world(FakeApp()))
    assert not r.success and r.error.startswith("invalid routine")


def test_w_exposes_only_the_skill_api():
    app, _ = app_with_counter()
    for attr in ("runner", "observer", "cancel", "control", "budget", "check", "trace", "clock"):
        r = run_routine(f"def run(w):\n    w.{attr}\n", make_world(app))
        assert "AttributeError" in r.error, attr
    r = run_routine("def run(w):\n    w.look = None\n", make_world(app))
    assert "AttributeError" in r.error


def test_names_that_are_not_provided_do_not_exist():
    for code in ("def run(w): os.getcwd()", "def run(w): sys.exit()", "def run(w): Halt",
                 "def run(w): math.factorial(10)", "def run(w): itertools.count()"):
        r = run_routine(code, make_world(FakeApp()))
        assert "Error" in r.error and not r.success, code


def test_errors_from_inside_wingman_carry_no_references():
    r = run_routine('''
def run(w):
    try:
        w.click("not an element")
    except Exception as e:
        w.fail(str(e.args))
''', make_world(FakeApp()))
    assert r.summary.startswith("('TypeError: expected an element")


def test_halt_is_not_swallowed_by_except_exception():
    cancel = threading.Event()
    cancel.set()
    r = run_routine('''
def run(w):
    while True:
        try:
            w.look()
        except Exception:
            pass
''', make_world(FakeApp(), cancel=cancel))
    assert not r.success and r.halted and r.error == "interrupted"


def test_a_cpu_loop_is_stopped_by_the_line_budget():
    r = run_routine("def run(w):\n    while True:\n        pass\n", make_world(FakeApp()), compute_seconds=0.3)
    assert not r.success and not r.halted and "computed for 0.3 s without reading the screen" in r.error


def test_a_cpu_loop_at_the_top_level_is_stopped_too():
    r = run_routine("while True:\n    pass\ndef run(w): pass\n", make_world(FakeApp()), compute_seconds=0.3)
    assert "computed for 0.3 s without reading the screen" in r.error


def test_a_cpu_loop_that_swallows_errors_is_stopped_by_cancel():
    cancel = threading.Event()
    code = '''
def run(w):
    n = 0
    while True:
        try:
            n += 1
        except Exception:
            pass
'''
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    r = run_routine(code, make_world(FakeApp(), cancel=cancel))
    timer.cancel()
    assert r.halted and r.error == "interrupted"


def test_esc_esc_and_budgets_stop_a_routine():
    control = Control()
    control.killed.set()
    r = run_routine("def run(w):\n    w.look()\n", make_world(FakeApp(), control=control))
    assert r.halted and r.error == "stopped by you"
    app, _ = app_with_counter()
    r = run_routine("def run(w):\n    while True:\n        w.click(w.find(label='Add')[0])\n",
                    make_world(app, budget=Budget(max_actions=5)))
    assert not r.halted and "5 actions" in r.error and r.actions == 5


def test_exceptions_report_the_routine_line():
    r = run_routine("def run(w):\n    x = 1\n    y = [][x]\n", make_world(FakeApp()))
    assert r.error == "IndexError: list index out of range (line 3 of the routine)"
    r = run_routine("def run(w):\n    w.find(role=5)\n", make_world(FakeApp()))
    assert r.error.startswith("RuntimeError: AttributeError") and "line 2" in r.error


def test_a_function_left_behind_cannot_act_after_the_routine():
    app, count = app_with_counter()
    world = make_world(app)
    code = '''
def run(w):
    w.memory["later"] = lambda: w.click(w.find(label="Add")[0])
    w.done("ok")
'''
    assert run_routine(code, world).success
    with pytest.raises(BaseException, match="has ended"):
        world.memory["later"]()
    assert count["n"] == 0


def test_denied_action_halts():
    app, _ = app_with_counter()
    app.elements[0].label = "Delete all"
    r = run_routine("def run(w):\n    w.click(w.find(label='Delete')[0])\n", make_world(app, confirm=False))
    assert r.halted and "denied" in r.error


def test_memory_and_sandboxed_helpers():
    world = make_world(FakeApp(), memory={"runs": 1})
    code = '''
def run(w):
    w.memory["runs"] += 1
    c = collections.Counter("aab")
    w.note(f"{c['a']} {math.floor(2.5)} {re.sub('a', 'b', 'aa')} {sorted([3, 1])}")
    print("hello", 1)
    time.sleep(0.2)
    w.done("ok")
'''
    logs = []
    world.log = logs.append
    r = run_routine(code, world)
    assert r.success and world.memory["runs"] == 2
    assert "   · 2 2 bb [1, 3]" in logs and "   · hello 1" in logs


def test_extract_code_variants():
    assert extract_code("```python\ndef run(w):\n    pass\n```") == "def run(w):\n    pass\n"
    two = "```python\nx = 1\n```\nand\n```python\ndef run(w):\n    w.done()\n```"
    assert extract_code(two).startswith("def run(w)")
    assert extract_code("<think>```python\ndef run(w): 1\n```</think>```python\ndef run(w): 2\n```") == "def run(w): 2\n"
    assert extract_code("```py\ndef run(w):\n    w.done()") == "def run(w):\n    w.done()\n"  # cut off
    assert extract_code("def run(w):\n    pass") == "def run(w):\n    pass\n"


def test_reference_tic_tac_toe_routine_beats_the_bot():
    game = TicTacToe(seed=1)
    world = make_world(game, budget=Budget(max_actions=400))
    r = run_routine(TIC_TAC_TOE_ROUTINE, world)
    assert r.success, r.error
    assert game.x_wins == 1 and game.status == "X wins"
    assert os.getcwd()  # the routine did not touch the process
