"""`wingman run` / `wingman chat` on the live engine: typed corrections while a task runs, chat commands, flags."""

import queue
import threading
from types import SimpleNamespace

import pytest

from wingman.config import ModelProfile, Settings
from wingman.live.console import Console


class FakeSession:
    def __init__(self, done: threading.Event):
        self.done = done
        self.corrections, self.stopped = [], 0

    def submit_text(self, text):
        self.corrections.append(text)
        if text == "that's enough":
            self.done.set()

    def stop_task(self):
        self.stopped += 1
        self.done.set()


class FakeAgent:
    def __init__(self, tmp_path):
        self.done = threading.Event()
        self.session = FakeSession(self.done)
        self.s = Settings(home=tmp_path)
        self.s.models = {"qwen4": ModelProfile(name="qwen4", provider="ollama", model="m"),
                         "claude": ModelProfile(name="claude", provider="anthropic", model="c")}
        self.model_name = "qwen4"
        self.requests = []

    def run(self, request, timeout):
        self.requests.append(request)
        self.done.wait(5)
        self.done.clear()
        return {"success": self.session.stopped == 0}

    def set_model(self, name):
        self.s.profile(name)
        self.model_name = name


def feed(*lines):
    q = queue.Queue()
    for line in lines:
        q.put(line)
    return q


def test_typing_while_a_request_runs_corrects_it(tmp_path):
    agent = FakeAgent(tmp_path)
    result = Console(agent, feed("use the work account", "that's enough")).run_one("send the report")
    assert agent.requests == ["send the report"] and result == {"success": True}
    assert agent.session.corrections == ["use the work account", "that's enough"]


def test_end_of_input_during_a_request_does_not_stop_it(tmp_path):
    agent = FakeAgent(tmp_path)
    threading.Timer(0.3, agent.done.set).start()
    result = Console(agent, feed(None)).run_one("send the report")
    assert result == {"success": True} and agent.session.stopped == 0


def test_stop_ends_the_task(tmp_path):
    agent = FakeAgent(tmp_path)
    result = Console(agent, feed("/stop")).run_one("loop forever")
    assert agent.session.stopped == 1 and result == {"success": False}


def test_chat_commands_and_requests(tmp_path):
    agent = FakeAgent(tmp_path)
    out = []
    lines = feed("/models", "/model claude", "/model nope", "/skills", "/what", "open notes", "that's enough", "/quit")
    assert Console(agent, lines, out=out.append).chat() == 0
    assert out[0].startswith("Wingman chat · brain: qwen4")
    assert "claude, qwen4   (current: qwen4)" in out and "🔁 brain: claude" in out
    assert any("unknown model 'nope'" in o for o in out) and "no skills yet" in out
    assert any(o.startswith("unknown command") for o in out) and agent.requests == ["open notes"]


def test_end_of_input_ends_chat(tmp_path):
    assert Console(FakeAgent(tmp_path), feed(None)).chat() == 0


def test_flags_map_onto_the_engine_and_listen_is_gone(tmp_path):
    from wingman.cli import _settings, build_parser

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    args = build_parser().parse_args(["run", "do it", "--max-steps", "5", "--confirm", "all", "--no-learn",
                                      "--model", "qwen3-vl-fast", "--config", str(config)])
    s = _settings(args)
    assert (s.live_max_steps, s.confirm, s.learn, s.live_model) == (5, "all", False, "qwen3-vl-fast")
    with pytest.raises(SystemExit):
        build_parser().parse_args(["listen"])
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run", "x", "--speed", "fast"])


def test_run_exits_with_the_verified_result(tmp_path, monkeypatch):
    import wingman.cli as cli

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    outcomes = iter([{"success": True}, {"success": False}])
    closed = []

    class Engine:
        session = SimpleNamespace(stop_task=lambda: None)

        def close(self):
            closed.append(True)

    monkeypatch.setattr(cli, "_engine", lambda s, args: Engine())
    monkeypatch.setattr("wingman.live.console.Console.run_one", lambda self, request: next(outcomes))
    assert cli.main(["run", "open", "notes", "--config", str(config)]) == 0
    assert cli.main(["run", "open", "notes", "--config", str(config)]) == 1
    assert closed == [True, True]
