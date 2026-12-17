"""The World skills run against: finding elements, re-finding them later, waiting for change, budgets, safety."""

import threading

import pytest

from fakes import FakeApp, FakeClock, make_world
from wingman.actions import Action
from wingman.world import Budget, Halt, Locator


def board_app():
    app = FakeApp(name="Google Chrome")
    for i in range(3):
        app.add("AXButton", "", x=100 + 60 * i, y=100)
    app.add("AXStaticText", "Your turn", x=100, y=200)
    app.add("AXTextField", "Name", value="", x=100, y=250)
    return app


def test_find_filters():
    w = make_world(board_app())
    assert len(w.find(role="Button")) == 3
    assert len(w.find(role="AXButton", value="")) == 3
    assert [e.label for e in w.find(label="your")] == ["Your turn"]
    assert w.find(role="TextField")[0].text == "Name"
    assert w.has_text("YOUR TURN") and not w.has_text("won")
    assert w.app() == "Google Chrome"
    assert '[1] Button text="" x=110 y=110' in w.describe()
    assert len(w.find(text="")) == 3 and [e.text for e in w.find(text="TURN")] == ["Your turn"]


def test_a_stale_element_is_found_again_by_role_label_and_position():
    app = board_app()
    w = make_world(app)
    third = w.find(role="Button")[2]
    target = app.elements[2]
    app.elements[0].label = "O"  # an empty twin before it filled in: order among the empty ones shifted
    app.elements.insert(0, app.elements.pop(4))  # and ids moved
    assert w.click(third)
    assert app.log == [("click", "", None)]
    assert app.targets == [target]  # the third square, not the second empty one


def test_an_element_that_is_gone_is_not_clicked():
    app = board_app()
    w = make_world(app)
    field = w.find(role="TextField")[0]
    app.elements.pop()
    assert w.click(field) is False and app.log == []
    assert "not on screen any more" in w.trace[-1]


def test_wait_change_sees_a_change_and_waits_for_it_to_settle():
    app = board_app()
    clock = FakeClock()
    w = make_world(app, clock=clock)
    w.look()
    reads = {"n": 0}

    def opponent(a):
        reads["n"] += 1
        if reads["n"] == 3:
            a.elements[0].label = "X"   # our move shows up
        if reads["n"] == 5:
            a.elements[1].label = "O"   # the opponent answers a moment later

    app.on_observe = opponent
    assert w.wait_change() is True
    assert [e.label for e in w.find(role="Button")] == ["X", "O", ""]


def test_wait_change_compares_with_the_screen_before_the_last_action():
    app = board_app()
    app.handlers[""] = lambda a, action: setattr(a.elements[0], "label", "X")
    w = make_world(app)
    w.click(w.find(role="Button")[0])  # the change already happened by the time we wait
    assert w.wait_change(timeout=1) is True
    assert w.wait_change(timeout=1) is False  # nothing new since


def test_wait_change_times_out():
    clock = FakeClock()
    w = make_world(board_app(), clock=clock)
    assert w.wait_change(timeout=2) is False
    assert 2 <= clock.now < 2.5


def test_wait_is_interrupted_by_cancel():
    cancel = threading.Event()
    clock = FakeClock()
    w = make_world(board_app(), clock=clock, cancel=cancel)
    real_sleep = clock.sleep
    clock.sleep = lambda s: (real_sleep(s), clock.now > 1 and cancel.set())
    w._sleep = clock.sleep
    with pytest.raises(Halt, match="interrupted"):
        w.wait(30)
    assert clock.now < 1.5


def test_budgets():
    app = board_app()
    w = make_world(app, budget=Budget(max_actions=2))
    w.key("tab")
    w.key("tab")
    with pytest.raises(Halt, match="2 actions"):
        w.key("tab")
    clock = FakeClock()
    w = make_world(app, clock=clock, budget=Budget(max_seconds=10))
    clock.now = 11
    with pytest.raises(Halt, match="ran for 10s"):
        w.look()


def test_a_denied_action_halts():
    app = FakeApp()
    app.add("AXButton", "Send message")
    w = make_world(app, confirm=False)
    with pytest.raises(Halt, match="denied"):
        w.click(w.find(label="Send")[0])
    assert app.log == []


def test_run_action_waits_for_a_late_target_and_keeps_the_recorded_step():
    app = FakeApp()
    reads = {"n": 0}

    def late(a):
        reads["n"] += 1
        if reads["n"] == 4 and not a.elements:
            a.add("AXButton", "New Note")

    app.on_observe = late
    w = make_world(app)
    step = Action("click")
    assert w.run_action(step, Locator("AXButton", "New Note")) == "ok"
    assert step.element is None and app.log == [("click", "New Note", None)]
    assert w.run_action(Action("click"), Locator("AXButton", "Missing"), appear_timeout=0.5).startswith("not done")


def test_open_app_moves_the_target():
    app = FakeApp()
    w = make_world(app)
    w._on_retarget = lambda action: 99
    w.open_app("Notes")
    assert w.pid == 99


def test_say_and_note():
    logs, said = [], []
    w = make_world(FakeApp(), logs=logs)
    w._say = said.append
    w.say("hi")
    w.note("thinking")
    assert said == ["hi"] and logs == ["💬 hi", "   · thinking"] and w.trace == ["note: thinking"]
