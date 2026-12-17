"""From a real run (2026-12-17 14:44, "In Chrome, can you try navigating to the same human benchmark test ...?"): a
polite request ending in "?" was taken for a question, and Return after typing into Chrome's address bar went to the
page instead of the bar. Fakes only."""

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import author
from wingman.actions import Action
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner

REQUEST = ("In Chrome, can you try navigating to the same human benchmark test and see if you can get under 500 "
           "milliseconds?")


def test_a_polite_request_is_not_a_question_and_a_real_question_still_is():
    for request in (REQUEST, "Can you try opening the settings?", "Could you open the Downloads folder?",
                    "Please scroll down?", "can you play tic tac toe until you win?"):
        assert not author.asks_question(request), request
    for request in ("What is the launch date shown on this page?", "Can you tell me what this error says?",
                    "how many errors are there", "Is the build green?"):
        assert author.asks_question(request), request


def _is_question_during_the_task(tmp_path, request, triage=None):
    seen = []
    sess, _, _ = live_session(tmp_path, [[]], FakeApp(name="Google Chrome"),
                              coder=FakeModel([], name="coder") if triage else None,
                              deliberate=FakeModel(lambda s, t: '{"kind": "%s", "reason": "r"}' % triage
                                                   if s == author.TRIAGE_SYSTEM else '{"lessons": []}')
                              if triage else None,
                              on_pass=lambda n: seen.append(sess.skills.is_question()))
    sess.submit_text(request)
    run_until_idle(sess)
    return seen[0]


def test_triages_verdict_decides_whether_a_request_is_a_question(tmp_path):
    assert _is_question_during_the_task(tmp_path, REQUEST, triage="steps") is False  # the run: triage said steps
    assert _is_question_during_the_task(tmp_path, "What is on the next page?", triage="steps") is False
    assert _is_question_during_the_task(tmp_path, "Tell me the headline", triage="answer") is True
    assert _is_question_during_the_task(tmp_path, "Can you add a note called groceries?") is False  # no triage: how it reads
    assert _is_question_during_the_task(tmp_path, "What does this error say?") is True


def test_a_done_claim_after_a_polite_request_is_checked_not_taken_as_an_answer(tmp_path):
    app = FakeApp(name="Notes")
    app.add("AXButton", "New note")
    sess, brain, logs = live_session(tmp_path, [[{"action": "say", "text": "The note has been added."}]], app)
    sess.submit_text("Can you add a note called groceries?")
    run_until_idle(sess)
    assert brain.calls and not any(line.startswith("✅ answered") for line in logs)
    assert sess.skills.last_score["outcome"] != "answered"


def test_what_it_sees_names_the_page_not_the_browser_toolbar(tmp_path):
    sess, _, _ = live_session(tmp_path, [], FakeApp(name="Google Chrome"))
    toolbar = [Element(i, "AXButton", t, "", 0, 0, 10, 10) for i, t in enumerate(("Back", "Forward", "Reload"), 2)]
    page = Observation("Google Chrome", [Element(1, "AXHeading", "404 Not found", "", 0, 0, 10, 10), *toolbar],
                       pid=7, content=1, page=True)
    assert 'it shows: "404 Not found"' in sess._what_it_sees(page)
    no_page = Observation("Google Chrome", toolbar, pid=7, content=3, page=False)
    assert sess._what_it_sees(no_page).endswith("it shows: nothing readable")


def _browser() -> tuple[FakeApp, Element]:
    app = FakeApp(name="Google Chrome")
    app.add("AXLink", "Docs")
    bar = app.add("AXTextField", "Address and search bar", "ollama.com/search", x=300, y=20)
    return app, bar


def test_return_after_typing_goes_to_the_field_typed_into(tmp_path):
    """The run: the URL was set into the address bar (AXValue, which does not focus it) and Return posted to the
    app reached the page, which had the focus. A key right after typing is aimed at that field."""
    app, bar = _browser()
    sess, _, _ = live_session(tmp_path, [[
        {"action": "type", "label": "Address and search bar", "text": "humanbenchmark.com/tests/reactiontime"},
        {"action": "key", "keys": "Return"},
    ]], app)
    sess.submit_text("go to humanbenchmark.com/tests/reactiontime")
    run_until_idle(sess)
    keys = [i for i, entry in enumerate(app.log) if entry[0] == "key"]
    assert keys and app.targets[keys[0]] is bar


def test_a_key_is_aimed_only_right_after_typing_in_the_same_app():
    app, bar = _browser()
    runner = ActionRunner(app, lambda d, r: True, "risky", None, log=lambda *_: None)
    obs = app.observe(False)
    field = next(e for e in obs.elements if e.role == "AXTextField")
    runner.run(Action("type", text="example.com", element=field.id), obs)
    runner.run(Action("wait", seconds=0.1), app.observe(False))  # a wait does not move the focus
    runner.run(Action("key", keys="Return"), app.observe(False))  # a new read: found again by role and label
    assert app.targets[-1] is bar
    runner.run(Action("key", keys="pagedown"), app.observe(False))  # the page after it: no longer the field's
    assert app.targets[-1] is None
    runner.run(Action("type", text="example.com", element=field.id), app.observe(False))
    runner.run(Action("key", keys="cmd+s"), app.observe(False))
    assert app.targets[-1] is None  # a shortcut is the app's, not the field's
    runner.run(Action("type", text="example.com", element=field.id), app.observe(False))
    runner.run(Action("click", element=1), app.observe(False))
    runner.run(Action("key", keys="Return"), app.observe(False))
    assert app.targets[-1] is None  # a click in between: the key goes where the focus is
    runner.run(Action("type", text="example.com", element=field.id), app.observe(False))
    app.pid = 8
    runner.run(Action("key", keys="Return"), app.observe(False))
    assert app.targets[-1] is None  # another app


def _flight(tmp_path, triage=None):
    def judge(system, text):
        if system == author.TRIAGE_SYSTEM:
            return '{"kind": "%s", "reason": "r"}' % triage
        if system == author.VERIFY_SYSTEM:
            return '{"complete": true, "evidence": "the itinerary shows UA 12 at 3:40 PM", "missing": ""}'
        return '{"lessons": []}'

    app = FakeApp(name="Mail")
    app.add("AXStaticText", "UA 12 departs 3:40 PM")
    sess, _, logs = live_session(tmp_path, [[{"action": "say", "text": "Your flight departs at 3:40 PM."}]], app,
                                 coder=FakeModel([], name="coder") if triage else None,
                                 deliberate=FakeModel(judge) if triage else None)
    sess.submit_text("Can you check what time my flight is?")
    run_until_idle(sess)
    return sess.skills.last_score, logs


def test_finding_something_out_ends_with_the_answer(tmp_path):
    assert author.asks_question("Can you check what time my flight is?")
    assert author.asks_question("could you see if the build passed")
    assert not author.asks_question("check the box") and not author.asks_question("find the settings and open them")
    for triage in (None, "answer"):  # read as a question with no triage call; triage's "answer"
        score, logs = _flight(tmp_path, triage)
        assert score["outcome"] == "answered" and score["success"], triage
        assert "✅ answered: Your flight departs at 3:40 PM." in logs, triage
    score, logs = _flight(tmp_path, "steps")  # triage said steps: the answer is a claim, and the verifier accepts it
    assert score["success"] and "💬 Your flight departs at 3:40 PM." in logs
    assert any(line.startswith("✅") and "3:40 PM" in line for line in logs)
