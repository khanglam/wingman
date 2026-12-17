"""The engine on native apps (Calculator, TextEdit): the right app is targeted, its window is read without any
browser handling, its controls are listed in full, and what a text area holds is shown line by line. Fakes only."""

import pytest

from fakes import FakeScreen, ScriptedBrain
from wingman.config import Settings
from wingman.control import Control
from wingman.live.headless import HeadlessAgent, HeadlessError
from wingman.live.protocol import step_elements
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner


class Calculator:
    """Calculator's tree: a grid of AXButtons ("7", "Multiply", "Equals", "All Clear"), the display as AXStaticText
    "Edit field", "Last Expression", and the menu bar last."""

    name, pid = "Calculator", 4242

    def __init__(self):
        self.display, self.expr, self.pending = "0", "", None
        self.pressed = []
        names = [str(d) for d in range(10)] + ["Multiply", "Add", "Subtract", "Divide", "Equals", "All Clear"]
        self.buttons = names

    def observe(self, vision, pid=None):
        els = [Element(1, "AXStaticText", "Edit field", self.display, 20, 20, 200, 40, interactive=False),
               Element(2, "AXStaticText", "Last Expression", self.expr, 20, 0, 200, 20, interactive=False)]
        for i, name in enumerate(self.buttons):
            els.append(Element(len(els) + 1, "AXButton", name, "", 20 + 50 * (i % 4), 80 + 50 * (i // 4), 45, 45,
                               ref=name))
        first = len(els) + 1
        els += [Element(first + i, "AXMenuBarItem", n, "", 40 * i, 0, 40, 20) for i, n in
                enumerate(("Apple", "Calculator", "File", "Edit", "View", "Convert", "Window", "Help"))]
        return Observation(self.name, els, pid=self.pid, content=2 + len(self.buttons))

    def execute(self, action, point, pid=None, ref=None):
        assert pid == self.pid, "acted on another app"
        self.pressed.append(ref)
        if ref is None:
            return
        if ref.isdigit():
            self.display = ref if self.display in ("0", "") or self.pending == "fresh" else self.display + ref
            self.pending = None if self.pending == "fresh" else self.pending
        elif ref == "Multiply":
            self.expr, self.pending = f"{self.display}×", "fresh"
        elif ref == "Equals" and self.expr.endswith("×"):
            a = int(self.expr[:-1])
            self.expr, self.display = f"{a}×{self.display}", str(a * int(self.display))
        elif ref == "All Clear":
            self.display, self.expr, self.pending = "0", "", None


def calculator_agent(tmp_path, passes, front=("Calculator", 4242)):
    app = Calculator()
    agent = HeadlessAgent(Settings(home=tmp_path), log=lambda *_: None, brain=ScriptedBrain(passes), observer=app,
                          executor=app, screen=FakeScreen(), control=Control(), clients=(None, None),
                          frontmost=lambda: front, poll=0.005, watch=False)
    agent.session._grab_window = lambda pid: None
    return agent, app


def test_a_calculator_task_runs_end_to_end_on_the_calculators_window(tmp_path):
    ids = {name: i for i, name in enumerate(Calculator().buttons, start=3)}
    passes = [[{"action": "click", "element": ids["6"]}], [{"action": "click", "element": ids["Multiply"]}],
              [{"action": "click", "element": ids["7"]}], [{"action": "click", "element": ids["Equals"]}],
              [{"check": "the display shows 42", "complete": True}]]
    agent, app = calculator_agent(tmp_path, passes)
    try:
        result = agent.run("In Calculator, work out 6 times 7", timeout=10, app="Calculator")
    finally:
        agent.close()
    assert result["success"] and app.display == "42" and app.pressed == ["6", "Multiply", "7", "Equals"]
    assert agent.session.target_pid == 4242
    prompt = agent.session.brain.calls[0]["prompt"]
    assert 'StaticText label="Edit field" value="0"' in prompt and '[17] Button text="Equals"' in prompt
    assert "FRONTMOST APP: Calculator" in prompt and " x=" not in prompt.split("UI ELEMENTS:")[1]


def test_the_agent_waits_for_the_tasks_app_by_name(tmp_path, monkeypatch):
    from wingman.live import headless

    monkeypatch.setattr(headless, "FRONT_TIMEOUT", 0.05)
    agent, app = calculator_agent(tmp_path, [], front=("Google Chrome", 42))
    try:
        with pytest.raises(HeadlessError, match="Calculator did not come to the front"):
            agent.run("work out 6 times 7", timeout=5, app="Calculator")
    finally:
        agent.close()


def test_a_native_window_lists_every_control_and_puts_the_menu_bar_last():
    obs = Calculator().observe(False)
    lines = step_elements(obs, with_image=False)
    assert sum("Button" in l for l in lines) == 16 and lines[-1] == '[26] MenuBarItem text="Help"'
    assert lines[0] == '[1] StaticText label="Edit field" value="0"'


def test_console_blocking_only_stops_input_to_wingmans_own_terminal():
    app = Calculator()
    runner = ActionRunner(app, lambda d, r: True, "risky", host_pid=777, log=lambda *_: None)
    from wingman.actions import Action

    assert runner.run(Action("click", element=3), app.observe(False)) == "ok"  # Calculator is not the host
    blocked = ActionRunner(app, lambda d, r: True, "risky", host_pid=4242, log=lambda *_: None)
    assert "Wingman's own console" in blocked.run(Action("click", element=3), app.observe(False))


def test_a_textedit_document_shows_its_lines():
    from wingman.world import World

    doc = Element(1, "AXTextArea", "", "Dear team,\nthe build is green.", 100, 100, 600, 400)
    toolbar = [Element(2, "AXPopUpButton", "Paragraph style", "Body", 100, 60, 80, 20),
               Element(3, "AXCheckBox", "Bold", "0", 190, 60, 20, 20)]
    menus = [Element(4, "AXMenuBarItem", "File", "", 40, 0, 40, 20), Element(5, "AXMenuBarItem", "Format", "", 80, 0,
                                                                            50, 20)]
    obs = Observation("TextEdit", [doc] + toolbar + menus, pid=55, content=3)
    lines = step_elements(obs, with_image=False)
    assert lines[0] == '[1] TextArea label="" value="Dear team,\\nthe build is green."'

    class Doc:
        def observe(self, vision, pid=None):
            return obs

    w = World(Doc(), ActionRunner(None, lambda d, r: True, "risky", log=lambda *_: None), pid=55)
    assert 'value="Dear team,\\nthe build is green."' in w.describe()


def test_bench_runs_each_task_in_its_own_app(tmp_path):
    from argparse import Namespace

    from wingman.bench.harness import BenchResult
    from wingman.bench.tasks import TASKS, get_task
    from wingman.cli import BENCH_UNSUPPORTED, cmd_bench

    assert "calc" in TASKS and "textedit" in TASKS and not ({"calc", "textedit"} & set(BENCH_UNSUPPORTED))
    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    apps = []

    class Agent:
        def __init__(self, *a, **k):
            pass

        def runs_done(self):
            return len(apps)

        def run(self, request, timeout, app=None, keep=None):
            apps.append(app)
            return {"success": True}

        def close(self):
            pass

    def suite(task_ids, run_request, open_url, label, repeats, results_path, close_page, log, timeout_scale=1.0):
        out = []
        for tid in ("calc", "textedit", "form"):
            task = get_task(tid)
            expected = task.expected(1) if task.expected else None
            info = run_request(task.request_text({**task.params, "seed": "1"}, expected), 100)
            out.append(BenchResult(tid, label, True, {}, 1.0, "now", info=info))
        return out

    args = Namespace(tasks=["calc", "textedit", "form"], model=None, deliberate=None, coder=None, repeats=1, label=None,
                     fresh=False, timeout_scale=1.0, table=False, compare=None, results=None, config=config, keep=None)
    cmd_bench(args, make_agent=Agent, suite=suite, log=lambda *_: None)
    assert apps == ["Calculator", "TextEdit", "Google Chrome"]
