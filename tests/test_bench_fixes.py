"""Fixes from the full real benchmark: role-aware pre-run grounding (the catch routine's "Ready"), one page per
browser window, one reading of the screen per reply, replace-by-default typing, macros only from clean runs, and
plain-text advice that knows why the routines failed. Fakes only."""

import json
from pathlib import Path

from fakes import FakeApp, FakeModel, make_world, run_until_idle, live_session
from wingman import author, grounding
from wingman.actions import parse_action
from wingman.develop import develop
from wingman.memory import Memory
from wingman.perception import Element, main_page
from wingman.sims import SimClock
from wingman.skills import SkillStore

CATCH_ROUTINE = (Path(__file__).parent / "data" / "catch_ready_routine.py").read_text()  # kept from the real run


def catch_page():
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXHeading", "Catch")
    app.add("AXStaticText", "Press Start to begin: 30 s, medium.")
    app.add("AXButton", "Start")
    app.add("AXImage", "Catch playfield")
    app.add("AXLink", "Already signed in")  # "ready" on screen, but not on a StaticText
    return app


# ---------------------------------------------------------------- item 2: the "Ready" filter


def test_the_kept_catch_routine_is_sent_back_before_running():
    w = make_world(catch_page())
    w.look()
    problems = grounding.precheck(CATCH_ROUTINE, w.seen_labels, w.seen_values, "press Start ...", w.seen_roles)
    assert problems == ['line 16: w.find(role="StaticText", text="Ready") matches nothing on the screen now',
                        'line 52: w.find(role="StaticText", text="Ready") matches nothing on the screen now']
    # what ran it before: without the role, "ready" was found in another element's text
    assert grounding.precheck(CATCH_ROUTINE, w.seen_labels, w.seen_values, "press Start ...") == []
    coder = FakeModel([f"```python\n{CATCH_ROUTINE}```", "```python\ndef run(w):\n    w.fail('x')\n```"])
    dev = develop(coder, "press Start, then catch", lambda m: make_world(catch_page(), clock=SimClock(), memory=m), 2)
    assert dev.attempts[0].result is None and 'role="StaticText", text="Ready") matches nothing' in coder.prompts[1][1]


def test_a_role_filter_is_matched_against_that_role_only():
    roles = {"statictext": ({"Score 0": None}, {}), "button": ({"Start": None}, {})}
    code = 'def run(w):\n    w.find(role="AXButton", text="start")\n    w.find("StaticText", "Score")\n'
    assert grounding.precheck(code, {"Score 0": None, "Start": None}, {}, "", roles) == []
    code = 'def run(w):\n    w.find(role="Button", text="Score")\n'
    assert grounding.precheck(code, {"Score 0": None}, {}, "", roles) == \
        ['line 2: w.find(role="Button", text="Score") matches nothing on the screen now']


def test_a_browser_window_reads_one_page_and_leaves_side_panels_out():
    page = [Element(0, "AXButton", "Start", "", 0, 0, 10, 10)]
    panel = [Element(0, "AXStaticText", "Managed by example.io", "", 0, 0, 10, 10),
             Element(0, "AXButton", "Customize Chrome", "", 0, 0, 10, 10)]
    main, rest = main_page([(300 * 200, panel), (1200 * 800, page)])
    assert main == page and rest == panel
    assert main_page([]) == ([], [])


# ---------------------------------------------------------------- item 3: one reply, one reading


def form_app():
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXTextArea", "Message", value="")
    app.add("AXButton", "Submit")
    return app


def test_a_second_check_line_ends_the_reply(tmp_path):
    app = form_app()
    sess, brain, logs = live_session(tmp_path, [
        [{"check": "the message field is empty", "complete": False},
         {"action": "type", "text": "Hello", "element": 1},
         {"check": "the message field is empty", "complete": False},  # no new look: re-evaluating
         {"action": "type", "text": "Hello", "element": 1},
         {"action": "click", "element": 2}],
        [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("send hello")
    run_until_idle(sess)
    assert app.log == [("type", "Message", "Hello")] and app.elements[0].value == "Hello"


def test_a_repeated_action_in_one_reply_is_dropped_and_unknown_actions_are_reported(tmp_path):
    app = form_app()
    sess, brain, logs = live_session(tmp_path, [
        [{"action": "triple_click", "element": 1}, {"action": "type", "text": "Hi", "element": 1},
         {"action": "type", "text": "Hi", "element": 1}],
        [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("say hi")
    run_until_idle(sess)
    assert app.log == [("type", "Message", "Hi")]
    assert "triple_click -> not done: that is not an action here" in brain.calls[1]["prompt"]
    assert any("dropped a repeat in the same reply" in l for l in logs)
    assert "a second check line ends the reply, and an action is never repeated" in brain.calls[0]["system"]


# ---------------------------------------------------------------- item 4: typing replaces


def test_type_replaces_by_default_and_append_is_carried():
    a = parse_action('{"action": "type", "text": "x", "element": 2, "append": true}')
    assert a.append and a.describe() == "append 'x' into element [2]"
    assert not parse_action('{"action": "type", "text": "x"}').append
    from wingman.live.protocol import live_system_prompt

    assert 'replaces what is in it; add "append": true to add' in live_system_prompt(False, False, 0, 3)
    seen = []

    class Ex:
        def execute(self, action, point, pid=None, ref=None):
            seen.append(action.append)

    from wingman.runner import ActionRunner
    from wingman.world import World

    app = form_app()
    w = World(app, ActionRunner(Ex(), lambda d, r: True, "risky", log=lambda *_: None), pid=42)
    w.type("a", w.find(text="Message")[0])
    w.type("b", w.find(text="Message")[0], append=True)
    assert seen == [False, True]


# ---------------------------------------------------------------- item 5: macros only from clean runs


def test_a_run_that_typed_a_field_twice_teaches_no_macro_and_says_why(tmp_path):
    app = form_app()
    app.handlers["Submit"] = lambda a, action: a.add("AXStaticText", "Thanks, your message was sent.")
    sess, brain, logs = live_session(tmp_path, [
        [{"action": "type", "text": "Hel", "element": 1}],
        [{"action": "type", "text": "Hello", "element": 1}],
        [{"action": "click", "element": 2}],
        [{"check": "sent", "complete": True}]], app)
    sess.submit_text("send hello")
    run_until_idle(sess)
    assert SkillStore(tmp_path).all() == []
    [score] = Memory(tmp_path).scores()
    assert score["success"] and score["no_macro"] == "it typed into the same field twice"


def test_a_run_that_reloaded_or_had_a_claim_rejected_teaches_no_macro(tmp_path):
    app = form_app()
    app.add("AXButton", "Reload")
    app.handlers["Submit"] = lambda a, action: a.add("AXStaticText", "Thanks")
    sess, brain, logs = live_session(tmp_path, [
        [{"action": "type", "text": "Hi", "element": 1}], [{"action": "click", "element": 3}],
        [{"action": "click", "element": 2}], [{"check": "sent", "complete": True}]], app)
    sess.submit_text("send hi")
    run_until_idle(sess)
    assert SkillStore(tmp_path).all() == []
    assert Memory(tmp_path).scores()[0]["no_macro"] == "it reloaded or started over after earlier steps"

    app = form_app()
    app.handlers["Submit"] = lambda a, action: a.add("AXStaticText", "Thanks")
    verdicts = iter([(False, "", "Submit was not pressed"), (True, "Thanks is shown", "")])

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            ok, ev, missing = next(verdicts)
            return json.dumps({"complete": ok, "evidence": ev, "missing": missing})
        return '{"lessons": ["Submit sends it"]}'

    home = tmp_path / "b"
    sess, brain, logs = live_session(home, [
        [{"action": "type", "text": "Hi", "element": 1}], [{"check": "done", "complete": True}],
        [{"action": "click", "element": 2}], [{"check": "sent", "complete": True}]], app,
        deliberate=FakeModel(judge))
    sess.submit_text("send hi")
    run_until_idle(sess)
    assert SkillStore(home).all() == []
    assert Memory(home).scores()[0]["no_macro"] == "a completion claim was rejected along the way"
    assert Memory(home).lessons_for(["Google Chrome"]) == ["(Google Chrome) Submit sends it"]  # lessons kept


# ---------------------------------------------------------------- item 6: plain advice with the real reason


def test_advice_is_plain_text_and_gets_why_the_programs_failed():
    model = FakeModel(lambda s, t: '{"error": "The routine never read the screen.", "hint": "Limit the depth."}')
    advice = author.rethink(model, "win", "", ["a"], "lost", "Chrome",
                            failures="stalled: your program computed for 30 s without reading the screen")
    assert advice == "The routine never read the screen."
    assert "WHY ITS PROGRAMS FAILED: stalled: your program computed for 30 s" in model.prompts[0][1]
    assert "no JSON" in author.RETHINK_SYSTEM
    long = author.rethink(FakeModel(lambda s, t: "A. " * 400), "r", "", [])
    assert len(long) <= 500
