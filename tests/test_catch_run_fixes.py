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


# ---------------------------------------------------------------- 2. never step a real-time task


def realtime_session(tmp_path, coder, attempts=2, advice="Hold the arrow key with w.key_down until the paddle is "
                                                          "under the ball."):
    def deliberate(system, text):
        if system == author.TRIAGE_SYSTEM:
            return '{"kind": "routine", "reason": "a game"}'
        if system == author.RETHINK_SYSTEM:
            return advice
        return '{"lessons": []}'

    judge = FakeModel(deliberate, name="deliberate")
    sess, brain, logs = live_session(tmp_path, [[{"action": "key", "keys": "left"}]] * 5, counter_app(),
                                     coder=coder, deliberate=judge, routine_attempts=attempts)
    return sess, brain, logs, judge


def failing(n):
    return [f'```python\ndef run(w):\n    w.fail("bug number {i}")\n```' for i in range(n)]


def test_a_real_time_task_gets_advice_and_more_attempts_then_stops_without_stepping(tmp_path):
    coder = FakeModel(failing(4), name="coder")
    sess, brain, logs, judge = realtime_session(tmp_path, coder)
    sess.submit_text("play catch until the game is over")
    run_until_idle(sess)
    assert brain.calls == []  # not one step
    assert len(coder.prompts) == 4  # 2 attempts, advice, 2 more
    rethink = [t for s, t in judge.prompts if s == author.RETHINK_SYSTEM]
    assert len(rethink) == 1 and "w.key_down" in rethink[0] and "elements have no methods" in rethink[0]
    assert "ADVICE FROM A SECOND LOOK: Hold the arrow key with w.key_down" in coder.prompts[2][1]
    assert not sess.task_active and sess.skills.last_score["success"] is False
    assert any(line.startswith("🛑 no program for this worked after 4 tries; the last one: your program gave up")
               for line in logs)


def test_a_steps_task_still_falls_back_to_stepping(tmp_path):
    coder = FakeModel(failing(2), name="coder")
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count"}], FAIL], counter_app(),
                                     coder=coder, routine_attempts=2)
    sess.submit_text("count to nine")
    run_until_idle(sess)
    assert len(brain.calls) == 2  # after the routine failed, the brain stepped on


def test_routine_attempts_default_to_six():
    from wingman.config import Settings

    assert Settings().routine_attempts == 6


# ---------------------------------------------------------------- 3. an early "done" and things that run a while


def game_app():
    app = FakeApp(name="Google Chrome", pid=42)

    def start(a, action):
        a.elements[0].label = "Play again"
        a.elements[1].label = "Score 0 · Missed 0 · 29 s left"

    app.add("AXButton", "Start", handler=start)
    app.add("AXStaticText", "Press Start to begin")
    return app


def test_a_quick_unconfirmed_success_is_repaired_from_the_running_screen():
    from wingman.develop import TOO_EARLY, develop
    from wingman.sims import SimClock

    from fakes import make_world

    app = game_app()
    clock = SimClock()
    quits = '```python\ndef run(w):\n    w.click(w.find(text="Start")[0])\n    w.done("started")\n```'
    coder = FakeModel([quits, '```python\ndef run(w):\n    w.fail("x")\n```'])
    develop(coder, "play catch until the game is over", lambda memory: make_world(app, clock=clock, memory=memory),
            2, verify=lambda: "the game is still running")
    repair = coder.prompts[1][1]
    assert TOO_EARLY in repair and "29 s left" in repair.split("SCREEN NOW")[1]


def test_the_coder_is_told_up_front_when_a_request_runs_for_a_while():
    lasts = author.write_routine_prompt("play catch until the game is over", "[1] Button text=\"Start\"", "Chrome",
                                        [], [])
    once = author.write_routine_prompt("fill in the contact form", "[1] Button text=\"Submit\"", "Chrome", [], [])
    assert author.RUNS_A_WHILE in lasts and author.RUNS_A_WHILE not in once
    assert '"Play again"' in author.RUNS_A_WHILE and "never earlier" in author.RUNS_A_WHILE
    assert author.RUNS_A_WHILE in author.repair_routine_prompt("keep clicking until it says done", "def run(w): pass",
                                                               "x", [], "")
