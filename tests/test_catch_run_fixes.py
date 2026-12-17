"""Fixes from a real `wingman run` of the catch request: a watcher only when the user asked for one, no stepping
through a real-time task, repairs that see a game still running, misuse of the routine API explained, a run log for
every run, and the step prompt's line about keys and canvases. Fakes only."""

from fakes import FakeApp, FakeModel, FakeScreen, ScriptedBrain, live_session, run_until_idle
from wingman import author
from wingman.watchers import WatcherStore

FAIL = [{"action": "done", "summary": "could not", "success": False}]


def counter_app():
    app = FakeApp(name="Counter")

    def bump(a, action):
        n = int(a.elements[1].label.split()[-1]) + 1
        a.elements[1].label = f"Count {n}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app


# ---------------------------------------------------------------- 1. a watch only when asked


def test_triage_knows_watch_requests():
    def says(text):
        return FakeModel(lambda s, t: text)

    assert author.triage(says('{"kind": "watch", "reason": "tell me when"}'), "x") == ("watch", "tell me when")
    assert author.triage(says("watch"), "x")[0] == "watch"
    assert '"watch"' in author.TRIAGE_SYSTEM and "Doing something now is never" in author.TRIAGE_SYSTEM


def test_a_watch_nobody_asked_for_is_refused_and_the_task_goes_on(tmp_path):
    app = counter_app()
    sess, brain, logs = live_session(tmp_path, [[{"action": "watch", "when": "it finishes", "then": "say done"}], FAIL],
                                     app, coder=FakeModel([]))
    sess.watchers = store = WatcherStore(tmp_path)
    sess.submit_text("count to nine")
    run_until_idle(sess)
    assert store.all() == [] and len(brain.calls) == 2
    assert "watch -> not done: the user did not ask to be told about something later" in brain.calls[1]["prompt"]
    assert sess.skills.last_score["success"] is False  # `wingman run` exits 1 on this


def test_a_watch_asked_for_in_a_correction_is_set_up_but_the_work_asked_for_now_still_has_to_be_done(tmp_path):
    from wingman.live import watching

    app = counter_app()
    created = []
    sess, brain, _ = live_session(tmp_path, [[{"action": "watch", "when": "it says Count 9"}], FAIL], app,
                                  coder=FakeModel([]))
    sess.watchers = WatcherStore(tmp_path)
    original = watching.create_in_background
    watching.create_in_background = lambda *a: created.append(a[3])
    try:
        sess.submit_text("count to nine")
        sess.submit_text("and tell me when it says Count 9")
        run_until_idle(sess)
    finally:
        watching.create_in_background = original
    assert created == ["it says Count 9"] and len(brain.calls) == 2
    assert "the rest of the request still has to be done now" in brain.calls[1]["prompt"]


def test_a_headless_run_that_ends_on_a_refused_watch_is_not_a_success(tmp_path):
    from wingman.config import Settings
    from wingman.control import Control
    from wingman.live.headless import HeadlessAgent

    app = counter_app()
    agent = HeadlessAgent(Settings(home=tmp_path), log=lambda _: None, observer=app, executor=app,
                          brain=ScriptedBrain([[{"action": "watch", "when": "it finishes", "then": "say done"}], FAIL]),
                          screen=FakeScreen(), control=Control(), clients=(None, FakeModel([])),
                          frontmost=lambda: ("Counter", 7), poll=0.005, watch=True)
    try:
        result = agent.run("play catch until the game is over", timeout=10)
    finally:
        agent.close()
    assert result["success"] is False and WatcherStore(tmp_path).all() == []
