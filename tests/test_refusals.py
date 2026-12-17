"""The executor's refusals (a disabled control, a read-only field, an element under a sheet) reach the brain as "wait or
do something else", never count against an input method, and make the next pass wait for the screen to change.
Methods that take your cursor are never remembered per app. Fakes only."""

import json

from fakes import FakeApp, live_session, make_world, run_until_idle
from wingman.actions import Action
from wingman.lanes import BACKGROUND, FOREGROUND, Capability, Outcome, Refused
from wingman.memory import CapabilityStore
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner

DISABLED = "that button is disabled right now; wait until it is enabled, or do something else"


def refusal(kind="click", why="disabled", detail=DISABLED):
    return Outcome(False, kind, detail=detail, bundle="com.example", refused=why)


class Driver:
    def __init__(self):
        self.marked = []

    def mark_failed(self, bundle, kind, method):
        self.marked.append((bundle, kind, method))
        return Capability(bundle, kind, method, BACKGROUND, False)


class Executor:
    """Types with set_value (reported ok), refuses clicks on "Submit", refuses selects."""

    def __init__(self):
        self.driver = Driver()
        self.calls = []

    def execute(self, action, point, pid=None, ref=None):
        self.calls.append((action.kind, getattr(ref, "label", ref)))
        if action.kind == "click" and getattr(ref, "label", "") == "Submit":
            raise Refused(refusal())
        return Outcome(True, action.kind, "set_value", BACKGROUND, bundle="com.example", verified=True)

    def select_option(self, ref, option, pid=None):
        return refusal("select", "read-only", "that field is read-only; do something else")


def form():
    els = [Element(1, "AXTextField", "Name", "", 0, 0, 100, 20, ref=SimpleRef("Name")),
           Element(2, "AXButton", "Submit", "", 0, 30, 80, 20, ref=SimpleRef("Submit"), enabled=False),
           Element(3, "AXPopUpButton", "Size", "Small", 0, 60, 80, 20, ref=SimpleRef("Size"))]
    return Observation("Form", els, pid=9)


class SimpleRef:
    def __init__(self, label):
        self.label = label


def test_a_refusal_is_not_done_and_never_blames_the_previous_method():
    ex = Executor()
    runner = ActionRunner(ex, lambda d, r: True, "never", None, log=lambda *_: None)
    obs = form()
    assert runner.run(Action("type", element=1, text="Ada"), obs) == "ok"
    runner.effect(False)  # one strike for set_value
    assert runner.run(Action("click", element=2), obs) == f"not done: {DISABLED}"
    assert runner.refused == "disabled"
    runner.effect(False)  # judged on the refused click, which tried nothing: no second strike for set_value
    assert ex.driver.marked == []
    assert runner.run(Action("select", element=3, text="Large"), obs) == \
        "not done: that field is read-only; do something else"
    assert runner.refused == "read-only"


def test_a_disabled_click_ends_the_reply_and_the_next_look_waits_for_a_change(tmp_path):
    class App(FakeApp):
        def execute(self, action, point, pid=None, ref=None):
            if action.kind == "click" and getattr(ref, "label", "") == "Submit":
                self.log.append(("refused", "Submit", None))
                raise Refused(refusal())
            return super().execute(action, point, pid, ref)

    app = App()
    app.add("AXButton", "Submit")
    app.add("AXButton", "Cancel")
    sess, brain, _ = live_session(tmp_path, [[{"action": "click", "element": 1}, {"action": "click", "element": 2}],
                                                [{"action": "done", "summary": "x", "success": False}]], app)
    waited = []
    sess._wait_for_change = lambda timeout: waited.append(timeout) or False
    sess.submit_text("submit it")
    run_until_idle(sess)
    assert app.log == [("refused", "Submit", None)]  # Cancel, planned after it, was not pressed
    assert waited == [3.0]
    assert f"-> not done: {DISABLED}" in brain.calls[1]["prompt"]


def test_w_click_on_a_disabled_element_returns_false_and_says_why():
    class App(FakeApp):
        def execute(self, action, point, pid=None, ref=None):
            raise Refused(refusal())

    app = App()
    app.add("AXButton", "Start")
    w = make_world(app)
    assert w.click(w.find(text="Start")[0]) is False
    assert DISABLED in w.trace[-1]
    from wingman.routines import API_DOC

    assert "False when the element is disabled" in API_DOC


def test_methods_that_take_your_cursor_are_never_remembered_per_app(tmp_path):
    store = CapabilityStore(tmp_path)
    store.merge([Capability("com.google.Chrome", "click", "hid_click", FOREGROUND, True, 1.0),
                 Capability("com.google.Chrome", "click", "ax_press", BACKGROUND, True, 2.0)], {"com.google.Chrome":
                                                                                                "Google Chrome"})
    saved = json.loads((tmp_path / "capabilities.json").read_text())["com.google.Chrome"]["capabilities"]
    assert [c["method"] for c in saved] == ["ax_press"]
    old = {"com.google.Chrome": {"name": "Google Chrome", "capabilities": [
        {"kind": "click", "method": "hid_click", "lane": FOREGROUND, "ok": True, "at": 5.0},
        {"kind": "click", "method": "ax_press", "lane": BACKGROUND, "ok": True, "at": 1.0}]}}
    (tmp_path / "capabilities.json").write_text(json.dumps(old))
    assert [c.method for c in store.load()] == ["ax_press"]  # a file from before is read without it


def test_the_step_prompt_says_not_to_press_a_disabled_control():
    from wingman.live.protocol import live_system_prompt

    assert "never press a disabled one" in live_system_prompt(True, False, 1000, 3, True, True, True)
