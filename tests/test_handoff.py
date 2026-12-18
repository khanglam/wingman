"""A real-time phase inside a step task (live/handoff.py): the Planner's `react` hands the working window to the
Reactive model and takes it back. Fakes only: no screen, no window, no model, no cursor."""

import json
import time

import pytest

from fakes import FakeApp, FakeScreen
from test_engine import OneWindow
from test_supervise import StartFrames
from wingman.config import ModelProfile, Settings
from wingman.control import Control
from wingman.live import reactive, supervise
from wingman.live.brains import RequestBrain
from wingman.live.headless import HeadlessAgent
from wingman.live.protocol import React, live_system_prompt, parse_line

COMPLETE = {"check": "the request is done", "complete": True}
GOING = {"check": "in the meadow with beetles", "complete": False, "next": "fight them"}


class Planner:
    """The Planner's model: step passes from `steps` (then COMPLETE), supervisor looks from `looks` (last repeats)."""

    def __init__(self, steps, looks=({},)):
        self.profile = ModelProfile(name="planner", provider="ollama", model="m", vision=False)
        self.steps, self.looks = list(steps), list(looks)
        self.step_prompts, self.look_prompts = [], []

    def stream(self, system, prompt, image, cancel, *, stable=""):
        if system == supervise.SYSTEM:
            self.look_prompts.append(prompt)
            reply = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
            if reply:
                yield json.dumps(reply)
            return
        self.step_prompts.append(f"{stable}\n\n{prompt}" if stable else prompt)
        for line in (self.steps.pop(0) if self.steps else [COMPLETE]):
            yield json.dumps(line) + "\n"


class KeyBrain(RequestBrain):
    """A fake Reactive model answering the words of `script` in turn; counts its loads."""

    name, provider, cloud, profile, view, px = "fakekeys", "local", False, None, "window", 256
    clicks, key, keys = False, "space", ()
    tools = frozenset({"key"})

    def __init__(self, script, on_decide=None):
        super().__init__()
        self.script, self.on_decide = script, on_decide
        self.words = reactive.offered(False)
        self.seen, self.warmed = [], 0

    def warm(self):
        self.warmed += 1

    def decide(self, obs):
        self.seen.append(obs)
        if self.on_decide:
            self.on_decide(len(self.seen))
        time.sleep(0.005)
        word = self.script[len(self.seen) // 3 % len(self.script)]  # runs of three: a reply right after an action is stale
        ev = reactive.parse(word, obs, self.key, words=self.words)
        ev.first_token = time.monotonic()
        return ev


def react(seconds=1, until="no beetles are left"):
    return {"action": "react", "instruction": "Walk right toward beetles and attack them when close",
            "keys": ["left", "right", "a", "cmd+q", "escape"], "until": until, "seconds": seconds}


@pytest.fixture
def made(monkeypatch):
    calls = []

    def install(brain):
        monkeypatch.setattr(reactive, "make_reactive_model", lambda s: (calls.append(s), brain)[1])
        return calls
    return install


def agent(tmp_path, planner, check_s=30.0, idle=30.0):
    app = FakeApp(name="Google Chrome", pid=42)
    logs = []
    a = HeadlessAgent(Settings(home=tmp_path), log=logs.append, brain=planner, observer=app, executor=app,
                      screen=FakeScreen(), control=Control(), clients=(None, None),
                      frontmost=lambda: ("Google Chrome", 42), poll=0.005, windows=OneWindow())
    e = a.session.engine
    e._grab_window = lambda pid: None  # no window server in tests
    e._pid_for_app = lambda name: app.pid
    e.frames_for = lambda pid, title, fps: StartFrames(app, start=False)
    e.key_window = lambda pid: "Reaction - Google Chrome"
    e.k.fps = e.k.max_hz = 100
    e.k.check_s, e.k.idle_s = check_s, idle
    released = []
    inner = e.runner.release_keys
    e.runner.release_keys = lambda: (released.append(time.monotonic()), inner())
    return a, app, e, logs, released


def run(a, timeout=15):
    try:
        return a.run("Play the game and defeat the beetles", timeout=timeout, app="Google Chrome")
    finally:
        a.close()


def test_the_react_line_parses_capped_and_the_phase_keys_leave_out_modifiers_and_escape():
    item = parse_line(json.dumps(react(seconds=500)))
    assert isinstance(item, React) and item.seconds == 60 and item.until == "no beetles are left"
    assert isinstance(parse_line('{"action": "react", "instruction": "dodge"}'), React)
    assert parse_line('{"action": "react", "instruction": "dodge"}').seconds == 20
    assert reactive.phase_keys(item.keys) == ("left", "right", "a")
    words = reactive.instruction("Fight", "space", False, ("left", "a"))
    assert words.endswith("Reply with exactly one word: `left`, `a`, `wait`.") and "`press`" not in words
    assert '"action": "react"' in live_system_prompt(True, 1000, 3, True, True, True)
    assert '"action": "react"' not in live_system_prompt(True, 1000, 3, True, True)
    assert reactive.decided("right", ("left", "right")) and not reactive.decided("rig", ("left", "right"))


def test_react_runs_the_reactive_model_with_the_named_keys_until_the_cap_then_the_planner_reads_the_result(
        tmp_path, made):
    brain = KeyBrain(["right", "a", "wait", "space"])
    calls = made(brain)
    planner = Planner([[GOING, react(seconds=1)]])
    a, app, e, logs, released = agent(tmp_path, planner)
    began = time.monotonic()
    result = run(a)
    assert not result["timed_out"], logs
    assert len(calls) == 1 and brain.warmed == 1 and e.reactive is brain
    assert brain.seen and brain.seen[0].goal == "Walk right toward beetles and attack them when close"
    keys = [x[2] for x in app.log if x[0] == "key"]
    assert keys and set(keys) <= {"right", "a"} and {"right", "a"} <= set(keys), keys  # space is not offered
    assert released and released[0] - began >= 1.0
    after = planner.step_prompts[1]
    assert "real-time phase ended after 1 s: the 1 s cap was reached" in after
    assert e._phase_keys == () and brain.keys == () and "press" in brain.words  # the offer is back as it was


def test_until_met_at_a_supervisor_look_ends_the_phase_early(tmp_path, made):
    brain = KeyBrain(["right", "a"])
    made(brain)
    planner = Planner([[GOING, react(seconds=30)]], looks=[{"met": "the meadow shows no beetles"}])
    a, app, e, logs, released = agent(tmp_path, planner, check_s=0.2)
    began = time.monotonic()
    result = run(a)
    assert not result["timed_out"], logs
    assert len(planner.look_prompts) == 1 and "no beetles are left" in planner.look_prompts[0]
    assert "real-time phase" in planner.look_prompts[0]
    assert released and released[0] - began < 5
    assert "no beetles are left is reached: the meadow shows no beetles" in planner.step_prompts[1]


def test_esc_during_a_phase_ends_it_at_once_and_releases_the_keys(tmp_path, made):
    holder = {}

    def kill(n):
        if n == 5:
            holder["at"] = time.monotonic()
            holder["e"].control.killed.set()

    brain = KeyBrain(["right", "a"], on_decide=kill)
    made(brain)
    planner = Planner([[GOING, react(seconds=30)]])
    a, app, e, logs, released = agent(tmp_path, planner)
    holder["e"] = e
    result = run(a)
    assert not result["timed_out"], logs
    assert released and released[0] - holder["at"] < 1.0
    assert len(planner.step_prompts) == 1  # the task stopped: no more steps
    assert any("stopped" in line for line in logs)


def test_a_step_task_that_never_reacts_loads_no_reactive_model(tmp_path, made):
    calls = made(KeyBrain(["right"]))
    planner = Planner([[GOING, {"action": "key", "keys": "right"}]])
    a, app, e, logs, released = agent(tmp_path, planner)
    result = run(a)
    assert not result["timed_out"] and result["success"], logs
    assert calls == [] and e.reactive is None and planner.look_prompts == []
    assert [x[2] for x in app.log if x[0] == "key"] == ["right"]
    assert not any("real-time phase" in p for p in planner.step_prompts[1:])


class PageWindow(OneWindow):
    """A Chrome window pinned by its page title, as the bench pins it."""

    def titles(self, pid):
        return ["Wingman bench: Wickvale"] if pid == 42 else []


def test_page_key_leaves_out_the_app_name_before_a_browser_profile_name():
    from wingman.live.engine_parts import _page_key

    page = "Wingman bench: Wickvale"
    for title in (page, f"{page} - Google Chrome", f"{page} - Google Chrome - Person 1"):
        assert _page_key(title, "Google Chrome") == page, title
    assert _page_key(f"{page} - Other", "Google Chrome") != page  # anything else is another page


def test_a_phase_from_a_step_task_presses_keys_when_the_window_title_has_the_browser_suffix(tmp_path, made,
                                                                                           monkeypatch):
    """The real run: pinned "Page", the focused window read "Page - Google Chrome - <profile>": the same page."""
    from wingman import perception

    brain = KeyBrain(["right", "a"])
    made(brain)
    planner = Planner([[GOING, react(seconds=1)]])
    a, app, e, logs, released = agent(tmp_path, planner)
    a.session.windows = PageWindow()
    frames = StartFrames(app, start=False)
    frames.window_id = 7
    e.frames_for = lambda pid, title, fps: frames
    e.focused_window_id = lambda pid: 7
    e.key_window = lambda pid: "Wingman bench: Wickvale - Google Chrome - Person 1"
    monkeypatch.setattr(perception, "app_name_for", lambda pid: "Google Chrome")
    result = run(a)
    assert not result["timed_out"], logs
    assert not any("another page" in line for line in logs), logs
    assert {"right", "a"} <= {x[2] for x in app.log if x[0] == "key"}, (e.drop_counts, logs)
    assert "the 1 s cap was reached" in planner.step_prompts[1]


def test_a_canvas_look_whose_picture_was_withheld_tells_the_planner_why_and_not_to_ask_again(tmp_path):
    from wingman.live.protocol import NO_PICTURE_HINT

    planner = Planner([[GOING, {"action": "look"}]])
    planner.profile = ModelProfile(name="cloudplanner", provider="anthropic", model="m", vision=True)
    a, app, e, logs, released = agent(tmp_path, planner)
    e.picture_for = lambda profile, view="window", read=None, fp=None: e._withhold(
        profile.name, "the window changed while it was read, so a password field may be missed")
    run(a, timeout=5)
    assert planner.step_prompts, logs
    first = planner.step_prompts[0]
    assert NO_PICTURE_HINT.split(" (")[0] in first and "changed while it was read" in first
    assert "Asking for one does not help" in first


def test_triage_escalation_does_not_pick_a_routine_on_a_canvas_screen_when_react_is_offered(tmp_path):
    from fakes import FakeModel

    planner = Planner([])
    a, app, e, logs, released = agent(tmp_path, planner)
    try:
        sk = e.skills
        sk.coder = FakeModel(["x"], name="coder")
        task = sk._task()
        task.realtime, task.automate_tried, task.setup_state = True, False, ""
        e.task_active = True
        sk._canvas = False
        assert sk.can_escalate() and sk.next_rung() == "automate"  # a readable screen: as before
        sk._canvas = True
        assert not sk.can_escalate() and sk.next_rung() != "automate" and not sk.should_escalate(99)
        e.s.reactive_model = ""
        assert sk.can_escalate()  # no fast model to hand it to: a routine, as before
    finally:
        a.close()


class SeeingChecker:
    """The result check's model: it can see pictures, and records what it was given."""

    def __init__(self, reply='{"complete": true, "evidence": "the picture shows the quest handed in", "missing": ""}'):
        self.profile = ModelProfile(name="checker", provider="anthropic", model="m", vision=True)
        self.reply, self.calls = reply, []

    def complete(self, system, text, image_jpeg=None, **kw):
        self.calls.append((text, image_jpeg))
        return self.reply


def canvas_agent(tmp_path, checker, picture_for):
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXImage", "")  # a canvas game: one unlabeled image
    logs = []
    planner = Planner([[{"action": "key", "keys": "e"}],
                       [{"check": "Tamsin confirmed the hand-in", "complete": True}]])
    a = HeadlessAgent(Settings(home=tmp_path), log=logs.append, brain=planner, observer=app, executor=app,
                      screen=FakeScreen(), control=Control(), clients=(None, None), checkers=(None, checker),
                      frontmost=lambda: ("Google Chrome", 42), poll=0.005, windows=OneWindow())
    e = a.session.engine
    e._grab_window = lambda pid: None
    e._pid_for_app = lambda name: app.pid
    e.picture_for = lambda profile, view="window", read=None, fp=None: picture_for(e, profile)
    return a, planner, logs


def test_on_a_canvas_screen_the_result_check_is_given_the_picture_and_told_it_is_the_evidence(tmp_path):
    from types import SimpleNamespace

    from PIL import Image

    from wingman.author import PICTURE_IS_EVIDENCE

    checker = SeeingChecker()
    a, planner, logs = canvas_agent(tmp_path, checker, lambda e, profile: SimpleNamespace(
        image=Image.new("RGB", (400, 300), (30, 120, 40))))
    result = run(a, timeout=10)
    assert not result["timed_out"] and result["success"], logs
    assert checker.calls and checker.calls[-1][1] is not None and checker.calls[-1][1][:2] == b"\xff\xd8"  # a JPEG
    assert PICTURE_IS_EVIDENCE in checker.calls[-1][0]


def test_on_a_canvas_screen_whose_picture_may_not_be_sent_the_claim_ends_unverified_without_a_loop(tmp_path):
    checker = SeeingChecker()
    a, planner, logs = canvas_agent(tmp_path, checker, lambda e, profile: e._withhold(
        profile.name, "you have not allowed pictures of this app"))
    began = time.monotonic()
    result = run(a, timeout=10)
    assert not result["timed_out"] and time.monotonic() - began < 5, logs
    assert checker.calls == []  # nothing it could judge from
    assert any("I believe it is done but could not verify" in line and "may not be sent" in line for line in logs)
    assert len(planner.step_prompts) == 2  # the claim's pass was the last


def test_the_bench_ends_the_agents_task_when_the_page_reports_it_finished():
    from wingman.bench import harness
    from wingman.bench.tasks import Task

    reports = []

    class Server:
        def url(self, page, **kw):
            return "http://127.0.0.1/x"

        def wait(self, run_id, predicate, timeout, idle=None):
            end = time.monotonic() + min(timeout, 5)
            while time.monotonic() < end:
                if predicate(list(reports)):
                    return True
                time.sleep(0.01)
            return False

        def add(self, run_id, report):
            reports.append(report)

        def reports(self, run_id):
            return list(reports)

        def expect(self, *a):
            pass

    stopped = []

    def run_request(request, timeout):
        reports.append({"type": "ready"})
        reports.append({"type": "done", "wall": time.time() * 1000})  # the page: finished
        end = time.monotonic() + 5
        while not stopped and time.monotonic() < end:  # the agent goes on until it is stopped
            time.sleep(0.01)
        return {"passes": 1, "actions": 1}

    reports.append({"type": "ready"})
    task = Task("t", "t.html", "do it", 60, lambda r: {"success": bool(of_done(r)), "metrics": {}})
    began = time.monotonic()
    res = harness.run_task(task, run_request, lambda url: None, "x", Server(), stop=lambda: stopped.append(1))
    assert stopped and time.monotonic() - began < 3 and res.success


def of_done(reports):
    return [r for r in reports if r.get("type") == "done"]
