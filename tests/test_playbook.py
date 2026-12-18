"""Playbooks (playbook.py): a won run in a place saves what worked (steps, real-time phases, what it saw), the next run
there for the same kind of request gets it in the Planner's prompt and runs the saved phase instruction as it is,
the supervisor keeps it while it makes progress, and runs that fail while following it retire it.
Fakes only: no screen, no window, no model, no cursor."""

import time
from dataclasses import dataclass

from fakes import FakeApp, FakeScreen
from test_engine import OneWindow
from test_handoff import COMPLETE, GOING, KeyBrain, Planner, made  # noqa: F401 - made is a fixture
from test_learn_mid_task import SITE, act, driver
from test_supervise import StartFrames
from wingman import playbook
from wingman.config import Settings
from wingman.control import Control
from wingman.lessons import PLAYBOOK, RETIRED, LessonStore
from wingman.live.headless import HeadlessAgent
from wingman.perception import Observation

PLACE = "127.0.0.1/pages/vale.html"
REQUEST = "Play this game: talk to Tamsin, accept her quest, complete it and hand it in"
FIGHT = "Face the nearest beetle and tap a when close"


@dataclass
class PageApp(FakeApp):
    """Chrome showing a page served from this Mac on `port`; every read differs a little, so each key changes it."""

    port: int = 8123
    reads: int = 0

    def observe(self, vision, pid=None):
        self.reads += 1
        obs = super().observe(vision, pid)
        obs.elements[0].value = f"127.0.0.1:{self.port}/pages/vale.html?seed=1"
        obs.elements[1].label = f"frame {self.reads}"
        return Observation(obs.app, obs.elements, pid=obs.pid, page=True)


def page_agent(tmp_path, planner, port, check_s=30.0, idle=30.0):
    app = PageApp(name="Google Chrome", pid=42, port=port)
    app.add("AXTextField", "Address and search bar", "")
    app.add("AXStaticText", "frame")
    logs, events = [], []
    a = HeadlessAgent(Settings(home=tmp_path), log=logs.append, brain=planner, observer=app, executor=app,
                      screen=FakeScreen(), control=Control(), clients=(None, None),
                      frontmost=lambda: ("Google Chrome", 42), poll=0.005, windows=OneWindow())
    e = a.session.engine
    e._grab_window = lambda pid: None
    e._pid_for_app = lambda name: app.pid
    e.frames_for = lambda pid, title, fps: StartFrames(app, start=False)
    e.key_window = lambda pid: "Reaction - Google Chrome"
    e.k.fps = e.k.max_hz = 100
    e.k.check_s, e.k.idle_s = check_s, idle
    inner = e.record_event
    e.record_event = lambda r: (events.append(r), inner(r))[1]
    return a, app, e, logs, events


def react(instruction, seconds=1.0, until="no beetles are left"):
    return {"action": "react", "instruction": instruction, "keys": ["left", "right", "a"], "until": until,
            "seconds": seconds}


def run(a, timeout=15):
    try:
        return a.run(REQUEST, timeout=timeout, app="Google Chrome")
    finally:
        a.close()


def won_run(tmp_path, made, port=8123):
    made(KeyBrain(["right", "a"]))
    planner = Planner([[GOING, {"action": "key", "keys": "right"}], [GOING, {"action": "key", "keys": "e"}],
                       [GOING, react(FIGHT, seconds=30)]], looks=[{"met": "Beetle Trouble: 5 of 5 beetles defeated"}])
    a, app, e, logs, events = page_agent(tmp_path, planner, port, check_s=0.2)
    result = run(a)
    assert result["success"] and not result["timed_out"], logs
    a.session.skills.learner.drain(2.0)
    return [l for l in LessonStore(tmp_path).all() if l.tier == PLAYBOOK]


def test_a_won_run_in_a_local_page_stores_a_playbook_with_steps_phases_and_facts(tmp_path, made):
    (pb,) = won_run(tmp_path, made)
    f = pb.fact
    assert pb.app == "Google Chrome" and pb.site == PLACE and pb.confirmed == 1 and f["complete"]
    assert f["steps"][:2] == ["press right", "press e"], f["steps"]
    assert f["steps"][2].startswith("real-time phase until no beetles are left (keys left, right, a): " + FIGHT)
    (phase,) = f["phases"]
    assert phase["instruction"] == FIGHT and phase["met"] and phase["actions"] > 0 and phase["seconds"] < 30
    assert sum(phase["presses"].values()) == phase["actions"] and phase["until"] == "no beetles are left"
    assert "Beetle Trouble: 5 of 5 beetles defeated" in f["facts"]
    assert len(str(pb.__dict__)) < 4000


def test_a_second_run_on_another_port_gets_the_playbook_and_its_first_react_runs_the_saved_instruction(
        tmp_path, made):
    won_run(tmp_path, made)
    brain = KeyBrain(["right", "a"])
    made(brain)
    planner = Planner([[GOING, react("Attack everything you see", seconds=1)]])
    a, app, e, logs, events = page_agent(tmp_path, planner, port=9555)
    result = run(a)
    assert result["success"], logs
    first = planner.step_prompts[0]
    assert "WHAT WORKED HERE BEFORE" in first and "1. press right" in first and f"“{FIGHT}”" in first
    assert brain.seen and brain.seen[0].goal == FIGHT  # the saved one, as it is, not the Planner's new wording
    assert "used as it is" in planner.step_prompts[1]
    shown = [r for r in events if r.get("event") == "playbook"]
    assert [r["stage"] for r in shown][:2] == ["shown", "phase"]
    end = next(r for r in shown if r["stage"] == "end")
    assert end["followed"] and end["phases_saved"] == 1
    (pb,) = [l for l in LessonStore(tmp_path).all() if l.tier == PLAYBOOK]
    assert pb.confirmed == 2


def test_the_supervisor_keeps_the_saved_instruction_while_it_makes_progress(tmp_path, made):
    won_run(tmp_path, made)
    brain = KeyBrain(["right", "a"])
    made(brain)
    planner = Planner([[GOING, react(FIGHT, seconds=1.5)]], looks=[{"instruction": "Only jump around"}])
    a, app, e, logs, events = page_agent(tmp_path, planner, port=9556, check_s=0.2, idle=30)
    run(a)
    assert planner.look_prompts  # it looked, and wrote another instruction
    assert {o.goal for o in brain.seen} == {FIGHT}
    assert any(r.get("kept") == FIGHT for r in events if r.get("event") == "supervise")


def test_the_supervisor_rewrites_the_saved_instruction_after_no_progress(tmp_path, made):
    won_run(tmp_path, made)
    brain = KeyBrain(["wait"])
    made(brain)
    planner = Planner([[GOING, react(FIGHT, seconds=2)]], looks=[{"instruction": "Walk right and press a"}])
    a, app, e, logs, events = page_agent(tmp_path, planner, port=9557, check_s=0.1, idle=0.3)
    run(a)
    goals = [o.goal for o in brain.seen]
    assert goals[0] == FIGHT and goals[-1] == "Walk right and press a", set(goals)


def seeded(tmp_path):
    store = LessonStore(tmp_path)
    playbook.record(store, "Game", SITE, "walk to the meadow portal", ["press right", "press e"],
                    [{"instruction": FIGHT, "keys": ["a"], "until": "the meadow", "seconds": 10, "actions": 9,
                      "met": True, "progress": True, "presses": {"Pressing a": 9}}], ["the portal is east"], 60,
                    "success")
    return store


def test_two_failed_runs_in_a_row_that_follow_it_retire_the_playbook(tmp_path):
    store = seeded(tmp_path)
    for n in (1, 2):
        sess, d = driver(tmp_path)
        d.task.place = SITE
        d._find_playbook(d.task, "Game", SITE)
        assert d.task.playbook is not None, n
        assert d.saved_phase("the meadow is shown")["instruction"] == FIGHT
        act(d, "key", "")
        d.task.phases_saved = 1  # it ran the saved phase
        d.finish(False, "🛑 stopped after 40 passes without finishing")
    (pb,) = [l for l in store.all() if l.tier == PLAYBOOK]
    assert pb.status == RETIRED and "2 runs in a row failed" in pb.retired_why
    assert playbook.find(store, "Game", SITE, "walk to the meadow portal") is None


def test_a_failed_run_that_did_not_follow_it_does_not_count(tmp_path):
    store = seeded(tmp_path)
    sess, d = driver(tmp_path)
    d.task.place = SITE
    d._find_playbook(d.task, "Game", SITE)
    d.finish(False, "🛑 stopped")
    (pb,) = [l for l in store.all() if l.tier == PLAYBOOK]
    assert pb.misses == 0 and pb.status != RETIRED


def test_another_kind_of_request_or_place_gets_no_playbook(tmp_path):
    store = seeded(tmp_path)
    assert playbook.find(store, "Game", SITE, "walk to the meadow portal again") is not None
    assert playbook.find(store, "Game", SITE, "sell the potions at the shop") is None
    assert playbook.find(store, "Game", "window:cave", "walk to the meadow portal") is None


def test_wingman_memory_lists_the_playbook_in_plain_words_and_forget_removes_it(tmp_path):
    from wingman.cli import memory_report

    store = seeded(tmp_path)
    (pb,) = store.all()
    text = memory_report(tmp_path)
    assert f"{pb.id}  confirmed 1×" in text and "· playbook" in text
    assert "Playbook for “walk to the meadow portal”: 2 steps, 1 real-time phases (won 1×, best 60 s)" in text
    assert store.forget(pb.id) is not None and store.all() == []


def test_a_place_with_no_playbook_runs_the_planners_instruction_as_before(tmp_path, made):
    brain = KeyBrain(["right", "a"])
    made(brain)
    planner = Planner([[GOING, react("Attack everything you see", seconds=1)]])
    a, app, e, logs, events = page_agent(tmp_path, planner, port=9558)
    run(a)
    assert "WHAT WORKED HERE BEFORE" not in planner.step_prompts[0]
    assert brain.seen[0].goal == "Attack everything you see"
    assert not any(r.get("event") == "playbook" and r.get("stage") in ("shown", "phase") for r in events)


def test_the_page_reporting_finished_ends_the_task_as_a_confirmed_success_that_saves_the_playbook(tmp_path, made):
    holder = {}

    def finished(n):
        if n == 8:
            holder["a"].stop()  # what the bench does when the page reports the task finished

    made(KeyBrain(["right", "a"], on_decide=finished))
    planner = Planner([[GOING, react(FIGHT, seconds=30)]])
    a, app, e, logs, events = page_agent(tmp_path, planner, port=9559)
    holder["a"] = a
    began = time.monotonic()
    result = run(a)
    assert result["success"] and time.monotonic() - began < 10, logs
    a.session.skills.learner.drain(2.0)
    (pb,) = [l for l in LessonStore(tmp_path).all() if l.tier == PLAYBOOK]
    assert pb.confirmed == 1 and pb.fact["phases"][0]["instruction"] == FIGHT
    assert any(r.get("event") == "task_end" and r["success"] for r in events)


def test_a_confirmed_milestone_keeps_the_stretch_so_far_when_the_run_then_stops(tmp_path):
    sess, d = driver(tmp_path)
    d.task.place = SITE
    act(d, "key", "")
    d.commit_batch(True)
    d.phase_ended({"instruction": FIGHT, "keys": ["a"], "until": "the meadow", "seconds": 8.0, "actions": 12,
                   "met": True, "progress": True, "presses": {"Pressed a": 12}, "saved": False,
                   "seen": "the meadow portal is open"})
    d.milestone("a real-time phase reached its goal")
    d.finish(False, "stopped: you pressed Stop")
    (pb,) = [l for l in LessonStore(tmp_path).all() if l.tier == PLAYBOOK]
    assert not pb.fact.get("complete") and pb.confirmed == 0 and "so far" in pb.text
    assert pb.fact["phases"][0]["instruction"] == FIGHT and "the meadow portal is open" in pb.fact["facts"]
