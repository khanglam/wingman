"""Spoken replies, and the one plain line a "tell me when ..." request gets (watching is not supported)."""

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman.live.instant import WATCH_UNSUPPORTED, asks_to_watch
from wingman.live.speech import Speaker, speakable


def counter_app():
    app = FakeApp(name="Counter")
    app.add("AXButton", "Add", handler=lambda a, action: setattr(a.elements[1], "label", "Count 3"))
    app.add("AXStaticText", "Count 0")
    return app


# ---------------------------------------------------------------- "tell me when ..."


def test_a_tell_me_when_request_gets_one_plain_line_and_no_model_call(tmp_path):
    sess, brain, logs = live_session(tmp_path, [], counter_app(), coder=FakeModel([]))
    sess.submit_text("Tell me when it says Count 3")
    run_until_idle(sess)
    assert brain.calls == [] and not sess.task_active and f"💬 {WATCH_UNSUPPORTED}" in logs


def test_only_requests_that_ask_to_be_told_later_are_refused():
    for text in ("tell me when the download finishes", "Please let me know when the build is green.",
                 "notify me when a new email arrives", "when the build is green, open the report",
                 "keep an eye on the price", "whenever a new message arrives, reply ok"):
        assert asks_to_watch(text), text
    for text in ("watch me", "fill in the form and let me know if anything fails", "when you are done, close it",
                 "open Notes", "tell me what this error says"):
        assert not asks_to_watch(text), text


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
    for cmd in (["live", "--say"], ["run", "x", "--say"], ["chat", "--say"]):
        assert build_parser().parse_args(cmd).say is True


