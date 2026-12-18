"""D4: whatever the request said, the first change to a window of his that he did not point at is confirmed first,
for every action kind and every caller (all go through ActionRunner.run); a no withholds it and asks where."""

import pytest

from test_working_window import Windows, run, session  # noqa: F401
from wingman.actions import Action

QUESTION = "I'm about to type into your open document in TextEdit. OK?"


def _front_doc(tmp_path, passes=(), answer=True, request="click the blue button"):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Secret plan.txt", page=[("AXTextArea", "", "the plan"), ("AXButton", "Save", ""),
                                           ("AXLink", "Next", ""), ("AXButton", "blue", "")], kind="document")
    sess, brain, logs = session(tmp_path, list(passes), app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or answer
    run(sess, request)
    return sess, brain, logs, app, asked


CHANGES = [
    (Action("type", element=1, text="hi"), "type into"),
    (Action("select", element=1, text="Bold"), "change a setting in"),
    (Action("adjust", element=1, dy=3), "change a setting in"),
    (Action("key", keys="cmd+v"), "paste into"),
    (Action("key", keys="cmd+s"), "save"),
    (Action("key", keys="return"), "press return in"),
    (Action("key", keys="cmd+backspace"), "press cmd+backspace in"),
    (Action("key_down", keys="a"), "press a in"),
    (Action("click", element=2), "press “Save” in"),
    (Action("click", x=30, y=30), "click in"),
    (Action("click_at", x=700, y=500), "click in"),
    (Action("double_click", element=2), "press “Save” in"),
]


@pytest.mark.parametrize("action, verb", CHANGES, ids=[f"{a.kind}-{v}" for a, v in CHANGES])
def test_every_kind_of_change_to_a_window_he_did_not_point_at_is_confirmed_once(tmp_path, action, verb):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    sess.task_active = True
    sess.skills._task()
    from wingman.perception import Geometry

    obs = app.observe(False, app.pid, window=1)
    obs.geometry = Geometry(800, 600, 800.0, 600.0, 0.0, 0.0)
    out = sess.runner.run(action, obs)
    assert asked[:1] == [f"I'm about to {verb} your open document in TextEdit. OK?"], out
    assert not out.startswith("not done: he said no")  # yes: it went on (to the executor and its other checks)
    asked[1:] = []  # a risky key is also asked about as before (cmd+backspace)
    sess.runner.run(Action("type", element=1, text="more"), app.observe(False, app.pid, window=1))
    assert len(asked) == 1  # once per window


@pytest.mark.parametrize("action", [Action("scroll", dy=-3), Action("key", keys="down"), Action("key", keys="cmd+f"),
                                    Action("key", keys="cmd+c"), Action("click", element=3),  # a link
                                    Action("click", element=1), Action("key_up", keys="a"), Action("wait", seconds=0)])
def test_what_changes_nothing_is_not_asked_about(tmp_path, action):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    sess.task_active = True
    sess.skills._task()
    sess.runner.run(action, app.observe(False, app.pid, window=1))
    assert asked == []


def test_no_withholds_his_window_and_asks_where_instead(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, answer=False)
    sess.task_active = True
    sess.skills._task()
    out = sess.runner.run(Action("type", element=1, text="hi"), app.observe(False, app.pid, window=1))
    assert out.startswith("not done: he said no") and asked == [QUESTION]
    assert app.wins[1]["els"][0].value == "the plan" and sess.working.withheld and sess.control.paused.is_set()
    assert any(line.startswith("🪟 Where should I do this?") for line in logs)


def test_the_text_brain_and_the_instant_table_are_held_to_it(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]],
                                               request="press the button that says blue")
    assert asked == [QUESTION] and app.wins[1]["els"][0].value == "hi"
    sess, brain, logs, app, asked = _front_doc(tmp_path / "instant", request="click Save")
    assert asked == ["I'm about to press “Save” in your open document in TextEdit. OK?"]


@pytest.mark.parametrize("request_", ["add a line to this document", 'in the "Secret plan" window, add a line',
                                      "type here: hi"])
def test_a_window_he_pointed_at_or_named_is_changed_without_asking(tmp_path, request_):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]],
                                               request=request_)
    assert asked == [] and app.wins[1]["els"][0].value == "hi"


def test_a_window_the_task_made_or_a_tool_window_is_changed_without_asking(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]],
                                               request="Open TextEdit and write hi")
    assert asked == [] and sess.working.number == 2 and app.wins[2]["els"][0].value == "hi"
    calc = Windows(name="Calculator", pid=11, browser=False)
    calc.window(1, "Calculator", page=[("AXButton", "2", "")], kind="")
    sess, brain, logs = session(tmp_path / "calc", [[{"action": "key", "keys": "2"}]], calc)
    seen = []
    sess.runner.confirm = lambda d, r: seen.append(d) or True
    run(sess, "In Calculator, work out 2 plus 2")  # its main window, adopted, not pointed at: a tool's
    assert seen == [] and ("key", None, "2") in calc.log


def test_choosing_the_window_in_front_when_asked_is_pointing(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]],
                                               request="write a poem")
    run(sess, "2")
    assert asked == [] and app.wins[1]["els"][0].value == "hi"


def test_a_dry_run_asks_nothing(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    sess.task_active = True
    sess.skills._task()
    sess.runner.mode = "dry_run"
    sess.runner.run(Action("type", element=1, text="hi"), app.observe(False, app.pid, window=1))
    assert asked == []


def test_every_action_in_live_mode_goes_through_the_runner():
    """The gate is in ActionRunner.run: no live code hands an action to the executor any other way."""
    import pathlib

    root = pathlib.Path(__file__).parent.parent / "src" / "wingman"
    offenders = [str(p) for p in (root / "live").glob("*.py") if ".execute(" in p.read_text()]
    assert offenders == []
