"""A request triaged as steps is never handed to a routine, however many passes and whether or not they change
anything; before any hand-over (a task that needs a routine) the verifier is asked whether it is already done;
"element": [6] is element 6; an action line that cannot be carried out is reported back. The calc run that failed
this way, replayed. Fakes only."""

import pytest

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from test_native_apps import Calculator
from wingman import author
from wingman.actions import ActionParseError, parse_action
from wingman.live.protocol import Invalid, parse_line


def ids():
    return {name: i for i, name in enumerate(Calculator().buttons, start=3)}


def click(name, as_list=False):
    element = ids()[name]
    return [{"action": "click", "element": [element] if as_list else element}]


def judge_for(app, done):
    def judge(system, text):
        if system == author.TRIAGE_SYSTEM:
            return '{"kind": "steps", "reason": "a few clicks"}'
        if system == author.VERIFY_SYSTEM:
            if done(app):
                return '{"complete": true, "evidence": "the display shows 867"}'
            return '{"complete": false, "missing": "the display does not show 867 yet"}'
        return '{"lessons": []}'
    return judge


def test_the_calc_run_eight_single_click_passes_ends_verified_with_no_routine(tmp_path):
    app = Calculator()
    check = [{"check": "51 × 1 so far", "complete": False}]
    passes = [click("5"), check, click("1"), click("Multiply"), click("1"), click("7", as_list=True), check,
              click("Equals"), [{"check": "the display shows 867", "complete": True}]]
    coder = FakeModel([], name="coder")
    sess, brain, logs = live_session(tmp_path, passes, app, coder=coder,
                                     deliberate=FakeModel(judge_for(app, lambda a: a.display == "867")))
    assert sess.s.automate_after == 8
    sess.submit_text("In Calculator, work out 51 times 17")
    run_until_idle(sess, limit=100)
    assert app.display == "867" and app.pressed == ["5", "1", "Multiply", "1", "7", "Equals"]
    assert sess.skills.last_score["success"] and sess.skills.last_score["verified"]
    assert coder.prompts == [] and not any("asking for a routine" in line for line in logs)


def test_before_handing_over_to_a_routine_the_verifier_is_asked_if_it_is_already_done(tmp_path):
    app = FakeApp(name="Counter")
    app.add("AXStaticText", "Count 9")
    coder = FakeModel([], name="coder")
    sess, brain, logs = live_session(tmp_path, [], app, coder=coder,
                                     deliberate=FakeModel(judge_for(app, lambda a: True)))
    task = sess.skills._task()
    task.requests, task.realtime, task.actions = ["make the counter show 9"], True, 1
    assert sess.skills.escalate() == 0
    assert coder.prompts == []  # it was already done: nothing was written
    assert not sess.task_active


def test_a_steps_task_whose_passes_change_nothing_gets_advice_and_stops_with_no_routine(tmp_path):
    app = FakeApp(name="Counter")
    for label in ("A", "B", "C"):
        app.add("AXButton", label)  # none of them changes anything
    coder = FakeModel(['```python\ndef run(w):\n    w.fail("cannot")\n```'], name="coder")
    passes = [[{"action": "click", "element": i}] for i in (1, 2, 3)] * 4
    sess, _, logs = live_session(tmp_path, passes, app, coder=coder, rethinks=1,
                                 deliberate=FakeModel(judge_for(app, lambda a: False)))
    sess.submit_text("make it say ok")
    run_until_idle(sess, limit=100)
    assert coder.prompts == [] and not any("routine" in line for line in logs)
    assert not sess.task_active and sess.skills.last_score["success"] is False


def test_an_element_written_as_a_one_item_list_is_that_element():
    assert parse_action('{"action": "click", "element": [6]}').element == 6
    with pytest.raises(ActionParseError, match=r'"element" must be one number, got \[6, 7\]: one element per action'):
        parse_action('{"action": "click", "element": [6, 7]}')
    item = parse_line('{"action": "click", "element": [6, 7]}')
    assert isinstance(item, Invalid) and item.kind == "click"


def test_an_action_that_cannot_be_carried_out_is_reported_back(tmp_path):
    app = Calculator()
    sess, brain, _ = live_session(tmp_path, [[{"action": "click", "element": [6, 7]}],
                                             [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("work out 3")  # "press 3" names the one 3 key: an instant click, no pass
    run_until_idle(sess)
    assert 'click -> not done: "element" must be one number, got [6, 7]: one element per action' in \
        brain.calls[1]["prompt"]
