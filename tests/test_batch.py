"""A reply carries several actions while their targets stay put: keypad digits and operators go in one reply, a key
pressed twice on purpose counts twice, and the reply stops when a target goes away, a dialog appears or the last
action changed what it acted on (a tic-tac-toe square became "X"). The check line's plan reaches the next pass."""

from fakes import FakeApp, live_session, run_until_idle
from test_native_apps import Calculator
from sims import TicTacToe

STOP = [{"action": "done", "summary": "x", "success": False}]


def calc_ids():
    return {name: i for i, name in enumerate(Calculator().buttons, start=3)}


def clicks(*names, ids=None):
    ids = ids or calc_ids()
    return [{"action": "click", "element": ids[n]} for n in names]


def test_calculator_digits_and_operators_go_in_one_reply(tmp_path):
    app = Calculator()
    sess, brain, _ = live_session(tmp_path, [[{"check": "the display shows 0", "complete": False}]
                                             + clicks("1", "7", "Multiply", "3", "Equals"), STOP], app)
    sess.submit_text("work out 17 times 3")
    run_until_idle(sess)
    assert app.pressed == ["1", "7", "Multiply", "3", "Equals"] and app.display == "51"
    assert len(brain.calls) == 2  # one reply did it all; the second pass only ended the task


def test_a_key_pressed_twice_on_purpose_counts_twice(tmp_path):
    app = Calculator()
    sess, _, _ = live_session(tmp_path, [clicks("1", "1", "Multiply", "2", "Equals"), STOP], app)
    sess.submit_text("work out 11 times 2")
    run_until_idle(sess)
    assert app.pressed == ["1", "1", "Multiply", "2", "Equals"] and app.display == "22"


def test_a_repeat_that_changed_nothing_is_dropped(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Refresh")
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}] * 2, STOP], app)
    sess.submit_text("refresh the list")  # "refresh" alone names the one Refresh button: an instant click
    run_until_idle(sess)
    assert [entry[1] for entry in app.log] == ["Refresh"]
    assert any("dropped a repeat in the same reply" in line for line in logs)
    assert "-> not done: a repeat in the same reply" in brain.calls[1]["prompt"]  # the next pass and the check see it


def test_the_reply_stops_when_its_next_target_is_gone(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Delete row 2", handler=lambda a, action: a.elements.pop(2))
    app.add("AXButton", "Row 1")
    app.add("AXButton", "Row 2")
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1},
                                                 {"action": "click", "element": 3}], STOP], app)
    sess.submit_text("delete row 2 then open it")
    run_until_idle(sess)
    assert [entry[1] for entry in app.log] == ["Delete row 2"]
    assert any("stopped the reply there: [3] is no longer where it was" in line for line in logs)
    assert len(brain.calls) == 2  # it looked again


def test_the_reply_stops_when_a_dialog_appears(tmp_path):
    def save(a, action):
        a.add("AXSheet", "Save changes?")
        a.add("AXButton", "Don't Save")
        a.add("AXButton", "Save")

    app = FakeApp()
    app.add("AXButton", "Close", handler=save)
    app.add("AXTextField", "Title")
    sess, _, logs = live_session(tmp_path, [[{"action": "click", "element": 1},
                                             {"action": "type", "element": 2, "text": "x"}], STOP], app)
    sess.submit_text("close it then type x")
    run_until_idle(sess)
    assert [entry[0] for entry in app.log] == ["click"]
    assert any("something new appeared on screen" in line for line in logs)


def test_tic_tac_toe_never_gets_two_x_moves_in_one_reply(tmp_path):
    game = TicTacToe(seed=3)
    sess, _, logs = live_session(tmp_path, [[{"action": "click", "element": 3}, {"action": "click", "element": 7},
                                             {"action": "click", "element": 11}], STOP], game)
    sess.submit_text("play tic tac toe")
    run_until_idle(sess)
    assert game.board.count("X") == 1
    assert any("the last action changed what it acted on" in line for line in logs)


def test_the_plan_from_a_check_line_reaches_the_next_pass_and_ends_with_a_correction(tmp_path):
    app = Calculator()
    sess, brain, _ = live_session(tmp_path, [
        [{"check": "the display shows 0", "complete": False, "next": "then 7, then Equals"}] + clicks("1"),
        [{"check": "the display shows 1", "complete": False}] + clicks("7"),
        STOP, STOP], app)
    sess.submit_text("work out 17 times 3")
    run_until_idle(sess)
    second = brain.calls[1]
    assert "YOUR PLAN FROM THE LAST LOOK: then 7, then Equals" in second["prompt"]
    assert "YOUR PLAN" not in second["stable"] and "WHAT YOU DID (most recent last):" in second["prompt"]
    assert "YOUR PLAN" not in brain.calls[2]["prompt"]  # the second check line had no plan: it was cleared
    sess.plan = "left over"
    sess.submit_text("never mind")
    run_until_idle(sess)
    assert "YOUR PLAN" not in brain.calls[-1]["prompt"]
