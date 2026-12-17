"""Watchers wired into the session ("tell me when ..."), the `wingman watch` command, and spoken replies."""

import time

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman.live.protocol import Watch, live_system_prompt, parse_line
from wingman.live.speech import Speaker, speakable
from wingman.live.watching import start_watching, world_for
from wingman.watchers import Watcher, WatcherStore

CHECK = '```python\ndef check(w):\n    return w.has_text("Count 3")\n```'


def counter_app():
    app = FakeApp(name="Counter")
    app.add("AXButton", "Add", handler=lambda a, action: setattr(a.elements[1], "label", "Count 3"))
    app.add("AXStaticText", "Count 0")
    return app


def test_the_watch_line_is_parsed_and_offered_only_when_watching_is_set_up():
    assert parse_line('{"action": "watch", "when": "it says Count 3", "then": "click Add"}') == \
        Watch("it says Count 3", "click Add")
    assert parse_line('{"action": "watch", "when": "x"}') == Watch("x", None)
    assert parse_line('{"action": "watch"}') is None
    assert '"action": "watch"' in live_system_prompt(False, False, 0, 3, watch=True)
    assert '"action": "watch"' not in live_system_prompt(False, False, 0, 3)


def test_a_watch_request_sets_up_a_watcher_in_the_background_and_says_so(tmp_path):
    app = counter_app()
    store = WatcherStore(tmp_path)
    said = []
    sess, brain, logs = live_session(tmp_path, [[{"action": "watch", "when": "it says Count 3"}]], app,
                                     coder=FakeModel([CHECK]))
    sess.watchers = store
    sess.say = said.append
    sess.submit_text("tell me when it says Count 3")
    run_until_idle(sess)
    assert '"action": "watch"' in brain.calls[0]["system"]
    assert said == ["I'll keep an eye out for: it says Count 3"] and not sess.task_active
    [w] = store.all()
    assert w.description == "it says Count 3" and w.app == "Counter" and w.enabled
    assert any(l.startswith("👀 watching: ") for l in logs)


def test_without_a_coder_a_watch_cannot_be_set_up(tmp_path):
    app = counter_app()
    sess, brain, logs = live_session(tmp_path, [[{"action": "watch", "when": "x"}],
                                                [{"action": "done", "summary": "n", "success": False}]], app)
    sess.watchers = WatcherStore(tmp_path)
    sess.submit_text("tell me when x")
    run_until_idle(sess)
    assert "watch -> not done: watching is not set up here" in brain.calls[1]["prompt"]


def test_world_for_reads_the_right_app_and_never_acts(tmp_path):
    app = counter_app()
    sess, *_ = live_session(tmp_path, [], app)
    sess.target_pid = 7
    look = world_for(sess)
    assert look("").pid == 7 and look("123").pid == 123 and look("Counter").pid == 7
    sess._pid_for_app = lambda name: None
    assert look("Mail") is None
    w = look("")
    assert w.find(text="Add") and w.click(w.find(text="Add")[0]) is False and app.log == []


def test_the_runner_uses_the_session_hooks(tmp_path):
    from wingman.watchers import make_notifier

    app = counter_app()
    store = WatcherStore(tmp_path)
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "ok"}]], app)
    spoken, posted = [], []
    sess.task_active = True  # the agent is acting: no check may run
    runner = start_watching(sess, store, notify=make_notifier(post=lambda t, x: posted.append(x),
                                                              speak=spoken.append))
    try:
        store.add(Watcher(id="", description="it says Count 0", app="",
                          code="def check(w):\n    return 'it does'\n", on_trigger="click Add", interval=1))
        time.sleep(0.8)
        assert runner.busy() and posted == []
        sess.task_active = False
        deadline = time.monotonic() + 3
        while not posted and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        runner.stop(timeout=1.0)
    assert posted == ["it does"] and spoken == ["it does"]
    assert ("text", "click Add") in list(sess.events.queue)  # "then do Y" goes to the agent, as if typed


def test_headless_agent_runs_and_stops_the_watchers(tmp_path):
    from fakes import FakeScreen, ScriptedBrain
    from wingman.config import Settings
    from wingman.control import Control
    from wingman.live.headless import HeadlessAgent

    app = counter_app()
    agent = HeadlessAgent(Settings(home=tmp_path), log=lambda *_: None, brain=ScriptedBrain([]), observer=app,
                          executor=app, screen=FakeScreen(), control=Control(), clients=(None, None),
                          frontmost=lambda: ("Counter", 7), poll=0.005)
    assert agent.watching is not None and agent.watching._thread.is_alive()
    agent.close()
    assert agent.watching._thread is None
    quiet = HeadlessAgent(Settings(home=tmp_path), log=lambda *_: None, brain=ScriptedBrain([]), observer=app,
                          executor=app, screen=FakeScreen(), control=Control(), clients=(None, None), watch=False)
    assert quiet.watching is None and quiet.session.watchers is None
    quiet.close()


def test_wingman_watch_lists_switches_and_removes(tmp_path, capsys):
    from wingman.cli import main

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    assert main(["watch", "--config", str(config)]) == 0 and "no watchers" in capsys.readouterr().out
    w = WatcherStore(tmp_path).add(Watcher(id="", description="the build finishes", app="Terminal",
                                           code="def check(w):\n    return False\n"))
    assert main(["watch", "off", w.id, "--config", str(config)]) == 0
    assert main(["watch", "--config", str(config)]) == 0
    assert "when the build finishes [Terminal, every 5s, off (by you)]" in capsys.readouterr().out
    assert main(["watch", "on", w.id, "--config", str(config)]) == 0 and WatcherStore(tmp_path).get(w.id).enabled
    assert main(["watch", "rm", w.id, "--config", str(config)]) == 0 and WatcherStore(tmp_path).all() == []
    assert main(["watch", "rm", "nope", "--config", str(config)]) == 1
    assert main(["watch", "rm", "--config", str(config)]) == 2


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


def test_routines_internals_have_public_names_and_the_old_ones_still_work():
    from wingman import routines

    assert routines._problem is routines.node_problem and routines._namespace is routines.restricted_namespace
