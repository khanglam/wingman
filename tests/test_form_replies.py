"""The bench form, as its real tree reads (keep16/05-form-seed2): captions and their fields share a text, so a label
resolves by what the action can act on; any action that is not carried out drops the rest of its reply (a Submit
included); and a say line that reports the work done is a completion claim, checked like one. Fakes only."""

import pytest

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import author
from wingman.lanes import BACKGROUND, Outcome
from wingman.perception import Element


class Form(FakeApp):
    """The contact form: caption StaticTexts above their controls, a Plan pop-up, a newsletter checkbox, Submit."""

    def __init__(self, captioned_only: bool = False):
        super().__init__(name="Google Chrome", pid=42)
        self.submitted = []
        y = 100
        for caption, role in (("Full name", "AXTextField"), ("Email", "AXTextField"), ("Plan", "AXPopUpButton"),
                              ("Message", "AXTextArea")):
            self.elements.append(Element(0, "AXStaticText", caption, "", 100, y, 80, 20, interactive=False))
            value = "Choose a plan" if role == "AXPopUpButton" else ""
            self.elements.append(Element(0, role, "" if captioned_only else caption, value, 100, y + 22, 240, 24))
            y += 60
        self.elements.append(Element(0, "AXMenuItem", "Choose a plan", "", 100, 400, 100, 20))
        self.elements.append(Element(0, "AXCheckBox", "Subscribe to the newsletter", "", 100, 430, 200, 20))
        self.elements.append(Element(0, "AXButton", "Submit", "", 100, 470, 80, 24))
        self.handlers["Submit"] = lambda a, action: a.submitted.append({e.label or "?": e.value for e in a.elements})

    def field(self, caption):
        i = next(i for i, e in enumerate(self.elements) if e.label == caption and e.role == "AXStaticText")
        return self.elements[i + 1]

    def select_option(self, ref, option, pid=None):
        if option not in ("Basic", "Standard", "Premium"):
            return Outcome(False, "select", detail=f"no option {option!r}")
        ref.value = option
        self.log.append(("select", ref.label, option))
        return Outcome(True, "select", "ax_value", BACKGROUND)

    def observe(self, vision, pid=None):
        obs = super().observe(vision, pid)
        for shown, real in zip(obs.elements, self.elements):  # keep positions and roles' interactivity
            shown.interactive = real.interactive
        return obs


REQUEST = ('In the Chrome window titled "Wingman bench: Contact form", fill in the form: full name "Ada Mehta", '
           'email "ada.mehta@example.com", plan "Standard", tick the newsletter box, message "Can I move my start '
           'date to next month?". Then press Submit.')
FILL = [{"action": "type", "label": "Full name", "text": "Ada Mehta"},
        {"action": "type", "label": "Email", "text": "ada.mehta@example.com"},
        {"action": "select", "label": "Plan", "text": "Standard"},
        {"action": "click", "label": "Subscribe to the newsletter"},
        {"action": "type", "label": "Message", "text": "Can I move my start date to next month?"}]
SUBMIT = {"action": "click", "label": "Submit", "risky": True}
STOP = [{"action": "done", "summary": "x", "success": False}]


def test_labels_on_the_real_form_tree_resolve_to_the_controls_not_their_captions(tmp_path):
    app = Form()
    sess, brain, _ = live_session(tmp_path, [FILL + [SUBMIT], STOP], app)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert "not done" not in brain.calls[1]["prompt"]
    assert app.submitted and app.submitted[0]["Plan"] == "Standard" and app.field("Full name").value == "Ada Mehta"


def test_a_field_with_no_label_of_its_own_is_found_through_its_caption(tmp_path):
    app = Form(captioned_only=True)
    sess, _, _ = live_session(tmp_path, [FILL[:3], STOP], app)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert app.field("Full name").value == "Ada Mehta" and app.field("Email").value == "ada.mehta@example.com"
    assert app.field("Plan").value == "Standard"


@pytest.mark.parametrize("failing, said", [
    ({"action": "click", "label": "Subscribe to the mailing list"}, 'no element shows "Subscribe to the mailing list"'),
    ({"action": "type", "element": 99, "text": "x"}, "element [99] is not on screen now"),
    ({"action": "select", "label": "Plan", "text": "Gold"}, "could not select: no option 'Gold'"),
    ({"action": "key"}, "key needs"),
])
def test_an_action_that_is_not_carried_out_drops_the_rest_of_the_reply_submit_included(tmp_path, failing, said):
    app = Form()
    sess, brain, logs = live_session(tmp_path, [[FILL[0], failing, FILL[1], SUBMIT], STOP], app)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert app.submitted == [] and app.field("Email").value == ""  # nothing after the failure ran
    assert app.field("Full name").value == "Ada Mehta"  # what came before it did
    prompt = brain.calls[1]["prompt"]
    assert said in prompt and "(not run) dropped 2 later actions: they were planned on that one working" in prompt
    assert any("dropped 2 later actions" in line for line in logs)


def judge_form(app):
    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            if app.submitted and app.submitted[-1]["Plan"] == "Standard":
                return '{"complete": true, "evidence": "sent with plan Standard"}'
            return '{"complete": false, "missing": "the plan still shows Choose a plan"}'
        return '{"kind": "steps", "reason": "a form"}' if system == author.TRIAGE_SYSTEM else '{"lessons": []}'
    return judge


def test_a_say_that_reports_the_work_done_is_checked_and_a_false_one_keeps_the_task_going(tmp_path):
    app = Form()
    skipped_plan = [FILL[0], FILL[1], FILL[3], FILL[4], SUBMIT]
    passes = [skipped_plan,
              [{"action": "say", "text": "The form has been filled out and submitted successfully."}],
              [FILL[2], SUBMIT],
              [{"check": "sent with the plan set", "complete": True}]]
    sess, brain, logs = live_session(tmp_path, passes, app, deliberate=FakeModel(judge_form(app)))
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert "Not done yet: the plan still shows Choose a plan" in brain.calls[2]["prompt"]  # the claim was rejected
    assert not any("waiting for your answer" in line for line in logs)
    assert app.submitted[-1]["Plan"] == "Standard" and sess.skills.last_score["success"]


def test_a_say_that_asks_still_waits_for_you(tmp_path):
    app = Form()
    sess, _, logs = live_session(tmp_path, [[{"action": "say", "text": "Which plan do you want?"}]], app,
                                 deliberate=FakeModel(judge_form(app)))
    sess.submit_text("fill in the contact form")
    run_until_idle(sess)
    assert any("waiting for your answer" in line for line in logs)
