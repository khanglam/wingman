"""Spoken replies, and the one plain line a request to wait for something later gets (not supported yet): only when the
triage model says it is one, never from the wording alone."""

import json

import pytest

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import author
from wingman.live.speech import Speaker, speakable


def counter_app():
    app = FakeApp(name="Counter")
    app.add("AXButton", "Add", handler=lambda a, action: setattr(a.elements[1], "label", "Count 3"))
    app.add("AXStaticText", "Count 0")
    return app


def triage_says(kind):
    def reply(system, text):
        if system == author.TRIAGE_SYSTEM:
            return json.dumps({"kind": kind, "reason": "fake"})
        if system == author.VERIFY_SYSTEM:
            return '{"complete": true, "evidence": "done", "missing": ""}'
        return '{"lessons": []}'
    return FakeModel(reply)


# ---------------------------------------------------------------- waiting for something later


def test_a_request_triage_calls_wait_gets_one_plain_line_and_no_step(tmp_path):
    triage = triage_says("wait")
    sess, brain, logs = live_session(tmp_path, [], counter_app(), deliberate=triage, coder=FakeModel([]))
    sess.submit_text("Tell me when it says Count 3")
    run_until_idle(sess)
    assert [s for s, _ in triage.prompts] == [author.TRIAGE_SYSTEM]  # the wording only asked for the triage call
    assert brain.calls == [] and not sess.task_active and f"💬 {author.WAIT_UNSUPPORTED}" in logs


# Each of these was refused by the old no-model wording check; each is something to do now, or a question.
SWALLOWED = ["tell me when my next meeting is", "let me know when the store opens", "remind me to buy milk tomorrow",
             "Watch out for the popup and close it", "whenever you are ready open Notes", "monitor brightness to 50%",
             "ping me on Teams", "notify me in Slack settings"]


@pytest.mark.parametrize("text", SWALLOWED)
def test_wording_alone_never_refuses_a_request(tmp_path, text):
    triage = triage_says("steps")
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "ok"}]], counter_app(),
                                     deliberate=triage, coder=FakeModel([]))
    sess.submit_text(text)
    run_until_idle(sess)
    assert author.triage_hint(text) == "something to wait for"  # a gate for the triage call, not a decision
    assert len(brain.calls) == 1 and not any(author.WAIT_UNSUPPORTED in l for l in logs)


# ---------------------------------------------------------------- spoken replies


def test_only_short_clean_text_is_spoken():
    assert speakable("✅ Sent the form 📨") == "Sent the form"
    long = "The download finished and the file is in your Downloads folder, ready to open. " * 2 + "word " * 80
    assert speakable(long) == "The download finished and the file is in your Downloads folder, ready to open. " \
                              "The download finished and the file is in your Downloads folder, ready to open."
    assert len(speakable("x" * 50 + " " + "y " * 200)) <= 200
    spoken = []
    speaker = Speaker(False, voice=spoken.append)
    speaker("not now")
    speaker.enabled = True
    speaker("🛑 I'm stuck: the page did not load.")
    assert spoken == ["I'm stuck: the page did not load."]


def test_done_and_questions_are_spoken_logs_are_not(tmp_path):
    app = counter_app()
    spoken = []
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}],
                                                [{"check": "it says Count 3", "complete": True}]], app)
    sess.say = Speaker(True, voice=spoken.append)
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert spoken == ["it says Count 3"]  # the action lines and other log lines were not read aloud
    sess2, *_ = live_session(tmp_path / "b", [[{"action": "say", "text": "Which counter do you mean?"}]], app)
    sess2.say = Speaker(True, voice=spoken.append)
    sess2.submit_text("count")
    run_until_idle(sess2)
    assert spoken[-1] == "Which counter do you mean?"


def test_speak_setting_flag_and_prefs(tmp_path):
    from wingman.cli import build_parser
    from wingman.config import Settings
    from wingman.prefs import Prefs

    assert Settings().speak is False
    p = Prefs(speak_replies=True)
    p.save(tmp_path)
    assert Prefs.load(tmp_path).speak_replies is True
    for cmd in (["live", "--say"], ["run", "x", "--say"]):
        assert build_parser().parse_args(cmd).say is True


