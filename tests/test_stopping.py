"""A stop ends whatever model call is in flight: the coder writing, the verifier checking, triage, the learner. The
session is idle again within a second and the next request runs normally; a request the session never took up is
an error, not a silent "finished". Fakes whose calls block until they are cancelled."""

import threading
import time

import pytest

from fakes import FakeApp, FakeModel, FakeScreen, ScriptedBrain, live_session, run_until_idle
from wingman import author
from wingman.config import Settings
from wingman.control import Control

DONE = [{"check": "the count shows 1", "complete": True}]


class Blocking(FakeModel):
    """Answers like FakeModel, except that a call whose system prompt is in `block` waits until released (or
    forever): a model thinking for minutes."""

    def __init__(self, replies, block=(), name="slow"):
        super().__init__(replies, name=name)
        self.block = set(block)
        self.entered = threading.Event()
        self.release = threading.Event()

    def complete(self, system, text, image_jpeg=None):
        if system in self.block:
            self.entered.set()
            self.release.wait(30)
            return "(too late)"
        return super().complete(system, text)


def counter_app():
    app = FakeApp(name="Counter")

    def bump(a, action):
        n = int(a.elements[1].label.split()[-1]) + 1
        a.elements[1].label = f"Count {n}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app


def answers(system, text):
    if system == author.TRIAGE_SYSTEM:
        task = text.split("\n")[0]  # the TASK line: a PREVIOUS REQUEST may follow it
        return '{"kind": "routine", "reason": "a loop"}' if "until" in task else '{"kind": "steps", "reason": "x"}'
    if system == author.VERIFY_SYSTEM:
        return '{"complete": true, "evidence": "Count 1"}'
    return '{"lessons": []}'


def stop_while(sess, model, request):
    """Submit `request`, wait until `model` is blocked in a call, stop, and return how long control took to come
    back to the session (it must be idle and ready again)."""
    worker = threading.Thread(target=run_until_idle, args=(sess, 200), daemon=True)
    sess.submit_text(request)
    worker.start()
    assert model.entered.wait(5), "the call never started"
    stopped_at = time.monotonic()
    sess.stop_task()
    worker.join(3)
    assert not worker.is_alive(), "the session stayed busy inside the model call"
    run_until_idle(sess)  # the stop itself (Esc Esc handling) ends the task
    took = time.monotonic() - stopped_at
    assert not sess.task_active
    return took


def next_request_works(sess, brain, app):
    brain.passes[:] = [[{"action": "click", "element": 1}], DONE]
    before = app.elements[1].label
    sess.submit_text("press Add once")
    run_until_idle(sess)
    assert app.elements[1].label != before and sess.skills.last_score["success"]


@pytest.mark.parametrize("kind", ["coder", "verifier", "triage"])
def test_a_stop_ends_the_model_call_in_flight_within_a_second(tmp_path, kind):
    app = counter_app()
    if kind == "coder":
        coder = Blocking([], block={author.WRITE_SYSTEM}, name="coder")
        deliberate, blocked, passes, request = FakeModel(answers), coder, [], "count until it says 9"
    elif kind == "verifier":
        coder = FakeModel([], name="coder")
        deliberate = blocked = Blocking(answers, block={author.VERIFY_SYSTEM})
        passes, request = [[{"action": "click", "element": 1}], DONE], "press Add once"
    else:
        coder = FakeModel([], name="coder")
        deliberate = blocked = Blocking(answers, block={author.TRIAGE_SYSTEM})
        passes, request = [], "press Add once"
    sess, brain, _ = live_session(tmp_path, passes, app, coder=coder, deliberate=deliberate,
                                  triage_always=kind != "verifier", triage="routine" if kind == "coder" else None)
    assert stop_while(sess, blocked, request) < 1.0
    blocked.block.clear()
    next_request_works(sess, brain, app)


def test_the_learner_is_stopped_too_but_not_by_your_next_request(tmp_path):
    app = counter_app()
    checks = []

    def quoting(system, text):  # evidence that quotes a text: a fact to phrase, so the learner calls the model
        if system == author.VERIFY_SYSTEM:  # (a first claim turned down: a run that went straight through teaches
            checks.append(text)              # nothing, so the learner would not be called)
            return ('{"complete": true, "evidence": "the page says \\"Added\\""}' if len(checks) > 1
                    else '{"complete": false, "missing": "x"}')
        return answers(system, text)

    deliberate = Blocking(quoting, block={author.PHRASE_SYSTEM})
    sess, brain, _ = live_session(tmp_path, [[{"action": "click", "element": 1}], DONE, DONE], app,
                                  coder=FakeModel([]),
                                  deliberate=deliberate)
    sess.submit_text("press Add once")
    for _ in range(20):
        sess.tick(0)
    assert deliberate.entered.wait(5)
    sess.submit_text("press Add again")  # new input does not cut off the lessons from the last task
    sess.tick(0)
    assert not sess.skills.learner.drain(0.3)
    started = time.monotonic()
    sess.stop_task()
    assert sess.skills.learner.drain(1.0) and time.monotonic() - started < 1.0


def test_a_streaming_client_is_called_with_a_cancel_event_that_a_stop_sets():
    seen = {}

    class Streaming:
        profile = FakeModel([]).profile
        last_usage = None

        def complete(self, system, text, image_jpeg=None):
            raise AssertionError("a client that streams is streamed")

        def stream(self, system, text, image_jpeg=None, cancel=None, *, stable="", temperature=None):
            seen["cancel"] = cancel
            while not cancel.is_set():
                time.sleep(0.01)
                yield ""

    stop = threading.Event()
    client = author.Interruptible(Streaming(), lambda: stop.is_set)
    threading.Timer(0.2, stop.set).start()
    started = time.monotonic()
    with pytest.raises(author.Interrupted):
        client.complete("s", "t")
    assert time.monotonic() - started < 0.5
    time.sleep(0.1)
    assert seen["cancel"].is_set()  # the connection is closed, so a local server stops generating


# ---------------------------------------------------------------- the headless hand-over


def agent(tmp_path, passes, coder, deliberate):
    from wingman.live.headless import HeadlessAgent

    app = counter_app()
    a = HeadlessAgent(Settings(home=tmp_path), log=lambda _: None, brain=ScriptedBrain(passes), observer=app,
                      executor=app, screen=FakeScreen(), control=Control(), clients=(deliberate, coder),
                      frontmost=lambda: ("Counter", 7), poll=0.005)
    a.session._grab_window = lambda pid: None  # no window capture in tests
    return a, app


def test_a_task_that_times_out_inside_a_model_call_is_stopped_and_the_next_request_runs(tmp_path):
    coder = Blocking([], block={author.WRITE_SYSTEM}, name="coder")
    a, app = agent(tmp_path, [], coder, FakeModel(answers))
    try:
        started = time.monotonic()
        first = a.run("count until it says 9", timeout=1.0)
        assert first["timed_out"] and first["stopped"] is True and not first["success"]
        assert time.monotonic() - started < 3.0
        a.session.brain.passes[:] = [[{"action": "click", "element": 1}], DONE]
        second = a.run("press Add once", timeout=10, app="Counter")  # the harness's window: pinned
        assert second["success"] and not second["timed_out"] and app.elements[1].label == "Count 1"
    finally:
        coder.release.set()
        a.close()


def test_a_request_the_session_never_takes_up_is_an_error_not_a_quiet_finish(tmp_path, monkeypatch):
    from wingman.live import headless

    monkeypatch.setattr(headless, "HANDOVER", 0.3)
    a, _ = agent(tmp_path, [], FakeModel([]), FakeModel(answers))
    busy = threading.Event()
    try:
        stuck = threading.Event()
        a.session.tick = lambda timeout: stuck.set() or busy.wait(10)  # the session thread is stuck in something
        assert stuck.wait(2)
        with pytest.raises(headless.HeadlessError, match="did not take up the request within 0s: the previous task"):
            a.run("press Add once", timeout=5)
    finally:
        busy.set()
        a.close()
