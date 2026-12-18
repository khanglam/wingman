"""The Planner supervising a Reactive run (live/supervise.py), with fakes only: no screen, no window, no model."""

import json
import time

from fakes import FakeApp, FakeScreen
from test_engine import ColourBrain, OneWindow, page
from wingman.config import Settings
from wingman.control import Control
from wingman.live import supervise
from wingman.live.engine import Shot
from wingman.live.headless import HeadlessAgent

START, RED, GREEN = (60, 40, 220), (200, 30, 40), (40, 200, 60)


class StartFrames:
    """A reaction page: a start screen until the "Click to start" element is clicked (when `start` is set), then red,
    green `green_after` s later, red again after each press."""

    def __init__(self, app, start=True, green_after=0.03):
        self.app, self.started, self.green_after = app, not start, green_after
        self.green_at, self.presses = 0.0, 0
        self.visible, self.stale = True, False

    def colour(self):
        if not self.started:
            return START
        keys = sum(1 for x in self.app.log if x[0] == "key")
        if keys > self.presses or not self.green_at:
            self.presses, self.green_at = keys, time.monotonic() + self.green_after
        return GREEN if time.monotonic() >= self.green_at else RED

    def next(self, after, timeout):
        time.sleep(0.01)
        return Shot(page(self.colour()), 100, 50, 200, 120, time.monotonic(), time.time(), False)

    def stop(self):
        pass


class Planner:
    """The Planner's model: answers the supervisor's calls from `replies` (the last one repeats); nothing else."""

    def __init__(self, replies):
        from wingman.config import ModelProfile

        self.profile = ModelProfile(name="planner", provider="ollama", model="m", vision=False)
        self.replies, self.prompts = list(replies), []

    def stream(self, system, prompt, image, cancel, **kw):
        if system != supervise.SYSTEM:
            return
        self.prompts.append(prompt)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if reply:
            yield json.dumps(reply)


def agent(tmp_path, replies, start=True, max_actions=0, idle=0.3):
    app = FakeApp(name="Google Chrome", pid=42)
    frames = StartFrames(app, start)
    app.add("AXButton", "Click to start", handler=lambda a, action: setattr(frames, "started", True))
    planner, logs = Planner(replies), []
    s = Settings(home=tmp_path, brain="fast", reactive_max_actions=max_actions)
    a = HeadlessAgent(s, log=logs.append, brain=planner, observer=app, executor=app, screen=FakeScreen(),
                      control=Control(), clients=(None, None), frontmost=lambda: ("Google Chrome", 42), poll=0.005,
                      reactive=ColourBrain(delay=0.005), windows=OneWindow())
    e = a.session.engine
    e.frames_for = lambda pid, title, fps: frames
    e.key_window = lambda pid: "Reaction - Google Chrome"
    e.k.fps = e.k.max_hz = 100
    e.k.check_s, e.k.idle_s = 0.05, idle
    return a, app, planner, logs


def run(a, timeout=10):
    try:
        return a.run("Do the reaction test five times and tell me the average", timeout=timeout,
                     app="Google Chrome")
    finally:
        a.close()


def test_a_reactive_model_that_only_waits_on_a_start_screen_gets_the_planners_start_step(tmp_path):
    """No start step at first (the failed run): within the idle bound the Planner looks, clicks Start through the
    runner, and the Reactive model carries on pressing."""
    a, app, planner, logs = agent(tmp_path, [{}, {"instruction": "When the box turns green, answer press",
                                                  "step": {"action": "click", "element": 1}}, {}], max_actions=3)
    began = time.monotonic()
    result = run(a)
    assert not result["timed_out"]
    assert app.log and app.log[0][:2] == ("click", "Click to start"), (logs, planner.prompts)
    assert [x[0] for x in app.log[1:4]] == ["key"] * 3
    assert len(planner.prompts) == 2 and "only answered wait" in planner.prompts[1]
    assert "Click to start" in planner.prompts[0]  # the elements of the screen
    assert time.monotonic() - began < 5


def test_no_progress_after_three_looks_ends_the_task_with_the_stuck_line(tmp_path):
    a, app, planner, logs = agent(tmp_path, [{"instruction": "Answer press when it is green"}])
    result = run(a)
    assert not result["timed_out"] and app.log == []
    assert len(planner.prompts) == 1 + 3
    assert any("I'm stuck" in line and "stepped in 3 times" in line for line in logs)


def test_a_reactive_model_acting_normally_is_left_alone_and_checks_are_not_per_frame(tmp_path):
    a, app, planner, logs = agent(tmp_path, [{"instruction": "Answer press when the box is green"}], start=False,
                                  max_actions=25, idle=1.5)
    result = run(a)
    e = a.session.engine
    assert not result["timed_out"] and sum(1 for x in app.log if x[0] == "key") >= 25
    assert len(planner.prompts) == 1  # the start only
    frames = len(e.reactive.seen)
    assert e._sup.checks < frames / 3  # one print per check_s, not one per frame
    assert e.reactive.seen[-1].goal == "Answer press when the box is green"


def test_the_count_reached_asks_the_planner_who_answers_through_the_result_check(tmp_path):
    a, app, planner, logs = agent(tmp_path, [
        {"instruction": "Answer press when the box is green", "count": 3, "finished": "the results page"},
        {"answer": "Your average is 250 ms"}], start=False)
    result = run(a)
    assert not result["timed_out"]
    assert 3 <= sum(1 for x in app.log if x[0] == "key") <= 4  # a reply in flight may still land
    assert len(planner.prompts) == 2 and "the count the request asks for" in planner.prompts[1]
    assert any("Your average is 250 ms" in line and "✅" in line for line in logs)


def test_an_answer_the_check_rejects_stops_the_reactive_model_and_counts_as_an_intervention(tmp_path):
    """Once the Planner answers, no Reactive action until it looks again (none while the check runs); every
    rejected answer is one more look, and the bound ends the task."""
    a, app, planner, logs = agent(tmp_path, [{"instruction": "Answer press when the box is green", "count": 3},
                                             {"answer": "Your average is 250 ms"}], start=False, idle=30)
    e = a.session.engine
    keys = lambda: sum(1 for x in app.log if x[0] == "key")  # noqa: E731
    checks = []

    def verify(claim, **kw):
        before = keys()
        time.sleep(0.2)  # the check takes a while: the Reactive model must not act meanwhile
        checks.append((before, keys(), len(planner.prompts)))
        return {"complete": False, "evidence": "", "missing": "five trials not seen"}

    e.skills.verify = verify
    result = run(a)
    assert not result["timed_out"]
    assert len(checks) == 4 and all(b == after for b, after, _ in checks)
    assert len({b for b, _, _ in checks}) == 1  # no action at all between the first answer and the end
    assert len(planner.prompts) == 2 + 3 and "did not accept your answer" in planner.prompts[2]
    assert any("I'm stuck" in line for line in logs)


def test_the_same_action_ten_times_with_no_change_calls_the_planner_at_once(tmp_path):
    a, app, planner, logs = agent(tmp_path, [{"instruction": "Answer press when the box is green"}, {}],
                                  start=False, idle=60)
    a.session.engine.frames_for = lambda pid, title, fps: StartFrames(app, start=False, green_after=0)
    seen = []
    planner.stream = (lambda inner: lambda *args, **kw: (seen.append(len(app.log)), (yield from inner(*args, **kw))))(
        planner.stream)
    result = run(a, timeout=20)
    assert not result["timed_out"]
    assert "repeated the same action 10 times" in planner.prompts[1]
    assert 10 <= seen[1] <= 12  # at the tenth press, not at a later check
    assert any("I'm stuck" in line for line in logs)
