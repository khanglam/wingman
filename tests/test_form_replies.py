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


# ---------------------------------------------------------------- el.enabled, questions, skills show


def test_a_routine_can_read_whether_an_element_is_enabled_and_el_disabled_gets_a_hint():
    from fakes import make_world
    from wingman.routines import API_DOC, run_routine

    app = FakeApp()
    app.add("AXButton", "Start").enabled = False
    w = make_world(app)
    assert run_routine('def run(w):\n    w.click(w.find(text="Start")[0])\n'
                       '    w.done(str(w.find(text="Start")[0].enabled))\n', w).summary == "False"
    r = run_routine('def run(w):\n    if w.find(text="Start")[0].disabled:\n        w.fail("x")\n', make_world(app))
    assert "HOW TO FIX: there is no el.disabled: read el.enabled" in r.error
    assert "el.enabled (False while it is greyed out" in API_DOC


def test_a_question_ends_with_its_answer_and_never_goes_to_a_routine(tmp_path):
    def judge(system, text):
        if system == author.TRIAGE_SYSTEM:
            return '{"kind": "answer", "reason": "a question"}'
        return '{"lessons": []}'

    app = FakeApp(name="Mail")
    app.add("AXStaticText", "3 unread")
    coder = FakeModel([], name="coder")
    sess, _, logs = live_session(tmp_path, [[{"action": "say", "text": "There are 3 unread messages."}]], app,
                                 coder=coder, deliberate=FakeModel(judge))
    sess.submit_text("Tell me the number of unread messages")  # not phrased as a question: triage decides
    run_until_idle(sess)
    score = sess.skills.last_score
    assert score["outcome"] == "answered" and score["success"] and score["actions"] == 0 and score["skill"] is None
    assert any(line == "✅ answered: There are 3 unread messages." for line in logs) and coder.prompts == []
    assert '"answer"' in author.TRIAGE_SYSTEM


def test_a_question_without_triage_is_answered_and_empty_passes_never_write_a_routine(tmp_path):
    app = FakeApp(name="Mail")
    app.add("AXStaticText", "Error: file not found")
    sess, _, logs = live_session(tmp_path, [[{"action": "say", "text": "It says: file not found."}]], app)
    sess.submit_text("What does this error say?")
    run_until_idle(sess)
    assert sess.skills.last_score["outcome"] == "answered"

    def judge(system, text):
        return '{"kind": "answer", "reason": "q"}' if system == author.TRIAGE_SYSTEM else '{"lessons": []}'

    coder = FakeModel([], name="coder")
    sess, _, logs = live_session(tmp_path, [[], [], [], []], app, coder=coder, deliberate=FakeModel(judge),
                                 rethinks=0)
    sess.submit_text("how many errors are there")
    run_until_idle(sess)
    assert coder.prompts == [] and not sess.task_active  # three empty passes ended it; no routine for a question


def test_skills_show_tells_the_story_of_a_repaired_routine(tmp_path, capsys):
    from wingman.cli import main
    from wingman.skills import Skill, SkillStore

    store = SkillStore(tmp_path)
    store.save(Skill(name="play", kind="routine", request="play tic tac toe until you win",
                     code='def run(w):\n    w.done("v1")\n'))
    store.record_run("play", True, 40)
    store.rewrite("play", 'def run(w):\n    w.done("v2")\n', "repaired: your program gave up with: no Start button")
    store.record_run("play", True, 30)
    store.rewrite("play", 'def run(w):\n    w.done("v3")\n', "practice: press New game first")
    store.record_score("play", 1, "games won")
    (tmp_path / "c.toml").write_text(f'home = "{tmp_path}"\n')
    assert main(["skills", "show", "play", "--config", str(tmp_path / "c.toml")]) == 0
    out = capsys.readouterr().out
    assert "runs: 2, worked: 2, failures in a row: 0, ~35 s a run" in out
    assert ("versions (newest first):\n   v3 (this one): practice: press New game first\n"
            "   v2: repaired: your program gave up with: no Start button\n   v1: learned") in out
    assert "v3: 1 games won" in out and 'code (v3):\ndef run(w):\n    w.done("v3")' in out
