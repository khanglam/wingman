"""The agent loop end to end, with a scripted model, a fake screen and a recording executor."""

import json
import queue

import pytest

from wingman.agent import Agent
from wingman.config import ModelProfile, Settings
from wingman.control import Control
from wingman.memory import Memory
from wingman.perception import Element, Geometry, Observation


class ScriptedModel:
    def __init__(self, profile, replies):
        self.profile = profile
        self.replies = list(replies)
        self.prompts = []

    def complete(self, system, text, image_jpeg=None):
        self.prompts.append((system, text, image_jpeg))
        return self.replies.pop(0) if self.replies else '{"action": "done", "summary": "out of script"}'


class FakeObserver:
    def __init__(self):
        self.elements = [Element(1, "AXTextField", "Search", "", 100, 100, 200, 20),
                         Element(2, "AXButton", "Send", "", 400, 100, 60, 20)]

    def observe(self, vision):
        geo = Geometry(1000, 500, 2000, 1000) if vision else None
        return Observation("Notes", self.elements, geo, b"jpeg" if vision else None, pid=42)


class RecordingExecutor:
    def __init__(self, control=None, takeover_after=None):
        self.calls = []
        self.control = control
        self.takeover_after = takeover_after

    def execute(self, action, point, pid=None, ref=None):
        self.calls.append((action.kind, point))
        if self.takeover_after and len(self.calls) == self.takeover_after:
            self.control.paused.set()

    def press_element(self, ref):
        return False


def j(**kw):
    return json.dumps(kw)


def make(tmp_path, replies, *, confirm=True, answers=(), vision=True, executor=None, control=None, settings=None,
         models=None):
    s = settings or Settings(speed="fast", home=tmp_path)
    s.models = models or {"fake": ModelProfile(name="fake", provider="ollama", model="m", vision=vision),
                          "other": ModelProfile(name="other", provider="ollama", model="m2", vision=vision)}
    s.default_model = "fake"
    s.speed = "fast"
    control = control or Control()
    answers = list(answers)
    clients = {}

    def factory(profile):
        clients[profile.name] = ScriptedModel(profile, replies if profile.name == "fake" else [])
        return clients[profile.name]

    asked = []

    def ask(prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else ""

    confirmations = []

    def conf(desc, reason):
        confirmations.append((desc, reason))
        return confirm

    agent = Agent(s, FakeObserver(), executor or RecordingExecutor(), control, Memory(tmp_path), conf, ask,
                  client_factory=factory, log=lambda *_: None)
    return agent, clients, asked, confirmations


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("wingman.agent.time.sleep", lambda s: None)


def test_happy_path_clicks_element_centre_and_coordinates_in_points(tmp_path):
    ex = RecordingExecutor()
    agent, clients, *_ = make(tmp_path, [
        j(action="type", element=1, text="milk"),
        j(action="click", x=500, y=250),
        j(action="done", summary="added"),
        j(lessons=["Notes search field is at the top"]),
    ], executor=ex)
    r = agent.run("add milk")
    assert r.success and r.summary == "added" and r.steps == 3
    assert ex.calls == [("type", (200.0, 110.0)), ("click", (1000.0, 500.0))]
    assert Memory(tmp_path).lessons_for(["Notes"]) == ["(Notes) Notes search field is at the top"]
    # the second prompt shows the first step in history
    assert "type 'milk' into element [1] -> ok" in clients["fake"].prompts[1][1]


def test_risky_click_denied_is_not_executed_and_model_is_told(tmp_path):
    ex = RecordingExecutor()
    agent, clients, _, confirmations = make(tmp_path, [
        j(action="click", element=2), j(action="done", summary="gave up", success=False),
    ], confirm=False, executor=ex)
    r = agent.run("send it")
    assert not r.success and ex.calls == []
    assert "Send" in confirmations[0][1]
    assert "DENIED" in clients["fake"].prompts[1][1]


def test_invalid_reply_is_retried_then_counted(tmp_path):
    agent, clients, *_ = make(tmp_path, ["garbage", "still garbage", "nope", "x", "y", "z"])
    r = agent.run("anything")
    assert not r.success and "invalid replies" in r.summary
    assert "Your previous reply was invalid" in clients["fake"].prompts[1][1]


def test_missing_element_and_text_only_coordinates_are_reported(tmp_path):
    ex = RecordingExecutor()
    agent, clients, *_ = make(tmp_path, [
        j(action="click", element=99), j(action="click", x=1, y=1), j(action="done", summary="ok"),
    ], vision=False, executor=ex)
    agent.run("x")
    assert ex.calls == []
    assert "element [99] is not on screen" in clients["fake"].prompts[1][1]
    assert "has no vision" in clients["fake"].prompts[2][1]
    assert clients["fake"].prompts[0][2] is None and "screenshot" not in clients["fake"].prompts[0][0].split("\n")[1]


def test_double_esc_stops_before_the_next_step(tmp_path):
    control = Control()
    agent, *_ = make(tmp_path, [j(action="wait", seconds=1)] * 5, control=control)
    agent.observer.observe = lambda vision, _o=agent.observer.observe: (control.killed.set(), _o(vision))[1]
    r = agent.run("x")
    assert not r.success and "Esc" in r.summary


def test_takeover_pauses_then_new_instruction_and_model_switch(tmp_path):
    control = Control()
    ex = RecordingExecutor(control, takeover_after=1)
    agent, clients, asked, _ = make(tmp_path, [j(action="key", keys="cmd+n")], control=control, executor=ex,
                                    answers=["/model other", "use the second window"])
    r = agent.run("x")
    assert agent.model_name == "other"
    assert len(asked) == 2
    assert "use the second window" in clients["other"].prompts[0][1]
    assert r.summary == "out of script"


def test_pause_stop_command(tmp_path):
    control = Control()
    control_ex = RecordingExecutor(control, takeover_after=1)
    agent, *_ = make(tmp_path, [j(action="key", keys="cmd+n")] * 3, control=control, executor=control_ex,
                     answers=["/stop"])
    assert agent.run("x").summary == "stopped by you"


def test_ask_user_answer_becomes_an_instruction(tmp_path):
    agent, clients, asked, _ = make(tmp_path, [j(action="ask_user", question="Which file?"), j(action="done", summary="ok")],
                                    answers=["report.pdf"])
    agent.run("open the file")
    assert "Which file?" in asked[0]
    assert "- report.pdf" in clients["fake"].prompts[1][1]


def test_voice_updates_are_injected(tmp_path):
    agent, clients, *_ = make(tmp_path, [j(action="done", summary="ok")])
    agent.updates.put("actually make it bold")
    agent.run("x")
    assert "actually make it bold" in clients["fake"].prompts[0][1]


def test_repeating_the_same_action_gets_a_nudge(tmp_path):
    agent, clients, *_ = make(tmp_path, [j(action="key", keys="tab")] * 4)
    agent.run("x")
    assert "repeated the same action 3 times" in clients["fake"].prompts[3][1]


def test_never_types_or_clicks_into_its_own_terminal(tmp_path):
    ex = RecordingExecutor()
    agent, clients, *_ = make(tmp_path, [
        j(action="type", element=1, text="12"), j(action="key", keys="return"),
        j(action="open_app", app="Calculator"), j(action="done", summary="ok"),
    ], executor=ex)
    agent.host_pid = 42  # the fake front app is the host terminal
    agent.run("compute")
    assert ex.calls == [("open_app", None)]  # only switching apps is allowed
    assert "Wingman's own console" in clients["fake"].prompts[1][1]


def test_grid_coordinates_are_converted_for_qwen_style_models(tmp_path):
    ex = RecordingExecutor()
    models = {"fake": ModelProfile(name="fake", provider="ollama", model="m", coord_scale=1000)}
    agent, clients, *_ = make(tmp_path, [j(action="click", x=500, y=500), j(action="done", summary="ok")],
                              executor=ex, models=models)
    agent.run("x")
    assert ex.calls == [("click", (1000.0, 500.0))]  # centre of a 2000x1000-point screen
    assert "0-1000 grid" in clients["fake"].prompts[0][0]


def test_step_limit(tmp_path):
    s = Settings(max_steps=2, home=tmp_path)
    agent, *_ = make(tmp_path, [j(action="key", keys="tab")] * 5, settings=s)
    r = agent.run("x")
    assert r.steps == 2 and "step limit" in r.summary
