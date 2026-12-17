"""A saved skill waits until the app's screen holds still before its first action (a page that has just opened has
no buttons yet), and an action may carry its target's text, checked against the element number so a neighbouring
number cannot press the wrong key. Fakes only."""

from fakes import FakeApp, live_session, make_world, run_until_idle
from test_native_apps import Calculator
from wingman.actions import parse_action
from wingman.perception import Observation
from wingman.sims import SimClock
from wingman.skills import Skill, run_skill

PRESS_START = ('def run(w):\n    start = w.find(role="Button", text="Start")\n    if not start:\n'
               '        w.fail("no start button")\n    w.click(start[0])\n    w.done("started")\n')


class LatePage(FakeApp):
    """A browser page that has just opened: no web area for the first few reads, then the page."""

    late = 3

    def __init__(self):
        super().__init__(name="Google Chrome", pid=42)
        self.reads = 0
        self.add("AXButton", "Start")

    def observe(self, vision, pid=None):
        self.reads += 1
        if self.reads <= self.late:
            return Observation(self.name, [], pid=self.pid, page=False)
        obs = super().observe(vision, pid)
        obs.page = True
        return obs


def test_a_saved_skill_waits_for_a_page_that_has_just_opened():
    app = LatePage()
    w = make_world(app, clock=SimClock())
    r = run_skill(Skill(name="start", kind="routine", code=PRESS_START), {}, w)
    assert r.success and ("click", "Start", None) in app.log and app.reads > LatePage.late


def test_settling_costs_one_extra_read_when_the_app_is_already_still():
    app = FakeApp()
    app.add("AXButton", "Start")
    w = make_world(app, clock=SimClock())
    r = run_skill(Skill(name="noop", kind="routine", code='def run(w):\n    w.done("nothing")\n'), {}, w)
    assert r.success and w.element_reads == 2


def test_a_screen_that_never_holds_still_delays_the_skill_at_most_three_seconds():
    app = FakeApp()
    app.add("AXStaticText", "0")
    app.on_observe = lambda a: setattr(a.elements[0], "label", str(int(a.elements[0].label) + 1))
    clock = SimClock()
    w = make_world(app, clock=clock)
    r = run_skill(Skill(name="noop", kind="routine", code='def run(w):\n    w.done("went ahead")\n'), {}, w)
    assert r.success and 3.0 <= clock.now < 3.6
    assert "the screen was still changing after 3s: started anyway" in w.trace


# ---------------------------------------------------------------- the label cross-check


def calc_ids():
    return {name: i for i, name in enumerate(Calculator().buttons, start=3)}


def test_the_calc_case_a_neighbouring_number_with_the_right_label_presses_the_right_key(tmp_path):
    ids = calc_ids()
    app = Calculator()
    reply = [{"action": "click", "element": ids[k], "label": k} for k in ("6", "2", "Multiply", "5")]
    reply.append({"action": "click", "element": ids["5"], "label": "4"})  # the slip from the real run
    sess, brain, _ = live_session(tmp_path, [reply, [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("In Calculator, work out 62 times 54")
    run_until_idle(sess)
    assert app.pressed == ["6", "2", "Multiply", "5", "4"]
    assert f'-> ok (you wrote element {ids["5"]}, which is "5")' in brain.calls[1]["prompt"]


def test_an_ambiguous_label_is_not_guessed_and_the_brain_hears_why(tmp_path):
    app = FakeApp(name="Mail")
    app.add("AXButton", "Reply")
    app.add("AXButton", "Reply")
    app.add("AXButton", "Archive")
    sess, brain, _ = live_session(tmp_path, [[{"action": "click", "element": 3, "label": "Reply"}],
                                             [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("reply to it")
    run_until_idle(sess)
    assert app.log == []
    assert ('click -> not done: element 3 is "Archive", not "Reply"; 2 elements show "Reply": give the number of '
            'the one you mean') in brain.calls[1]["prompt"]


def test_a_label_alone_works_when_one_element_shows_it_and_no_label_behaves_as_before(tmp_path):
    app = FakeApp(name="Mail")
    app.add("AXButton", "Reply")
    app.add("AXButton", "Archive")
    sess, _, _ = live_session(tmp_path, [[{"action": "click", "label": "archive"}, {"action": "click", "element": 1}],
                                         [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("archive it, then reply")
    run_until_idle(sess)
    assert [entry[1] for entry in app.log] == ["Archive", "Reply"]
    assert parse_action('{"action": "click", "element": 10, "label": 4}').label == "4"
    assert parse_action('{"action": "click", "label": "OK"}').element is None
