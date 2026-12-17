"""Practice: a saved routine is run through the engine, scored with w.score(), and replaced only by a candidate that
scores higher. The catch sim makes the difference real: a lean pixel loop catches far more than a slow one."""

import json
from types import SimpleNamespace

import pytest

from fakes import FakeModel, live_session, make_world
from wingman import author
from wingman.practice import Trial, beats, mean_score, practice
from wingman.routines import run_routine
from wingman.runner import ActionRunner
from wingman.sims import SIM_TASKS, Catch, SimClock
from wingman.skills import Skill, SkillStore, score_history
from wingman.world import Budget, World

HEAD = '''def run(w):
    start = w.find(role="Button", text="Start") or w.find(role="Button", text="Play again")
    w.click(start[0])
    pf = w.find(text="Catch playfield")[0]
    held = None
    for i in range(4000):
'''
LEAN_CHECK = '''        if i % 25 == 0 and w.has_text("Game over"):
            break
'''
SLOW_CHECK = '''        pf = w.find(text="Catch playfield")[0]
        if w.has_text("Game over"):
            break
'''
BODY = '''        g = w.pixels(pf.x - pf.w / 2, pf.y - pf.h / 2, pf.w, pf.h)
        ball = g.centroid((230, 40, 40))
        pad = g.centroid((40, 200, 60))
        want = None
        if ball and pad:
            if ball[0] < pad[0] - 6:
                want = "left"
            elif ball[0] > pad[0] + 6:
                want = "right"
        if want != held:
            if held:
                w.key_up(held)
            if want:
                w.key_down(want)
            held = want
        w.wait(WAIT)
    if held:
        w.key_up(held)
    over = [t for t in w.texts() if t.startswith("Game over")]
    if not over:
        w.fail("the game did not end")
    w.score(int(re.search(r"(\\d+) caught", over[0]).group(1)), "balls caught")
    w.done(over[0])
'''
LEAN = HEAD + LEAN_CHECK + BODY.replace("WAIT", "0.03")
SLOW = HEAD + SLOW_CHECK + BODY.replace("WAIT", "0.2")
SLOWER = HEAD + SLOW_CHECK + BODY.replace("WAIT", "0.4")


def sim_world(sim):
    runner = ActionRunner(sim, lambda d, r: True, "risky", None, log=lambda *_: None)
    return World(sim, runner, pid=sim.pid, budget=Budget(), clock=sim.clock, sleep=sim.clock.sleep,
                 log=lambda *_: None, pixels=sim)


def caught(code, seed=1, balls=10):
    w = sim_world(Catch(seed, SimClock(), balls=balls))
    r = run_routine(code, w)
    assert r.success, r.error or r.summary
    return w.scores[-1][0]


def test_in_the_catch_sim_a_lean_loop_catches_far_more_than_a_slow_one():
    lean = [caught(LEAN, seed) for seed in (1, 2, 3)]
    slow = [caught(SLOW, seed) for seed in (1, 2, 3)]
    assert lean == [10, 10, 10]
    assert sum(slow) <= 0.8 * sum(lean)
    assert "catch" in SIM_TASKS


def test_the_catch_sim_is_a_canvas_with_a_status_line_and_play_again():
    sim = Catch(1, SimClock(), balls=3)
    w = sim_world(sim)
    assert w.find(text="Catch playfield")[0].role == "Image"
    assert w.has_text("Press Start to begin: 3 balls.")
    run_routine(LEAN, w)
    assert w.has_text("Game over") and w.find(role="Button", text="Play again")
    run_routine(LEAN, w)  # it starts the next game itself
    assert sim.games == 2 and sim.solved()


# ---------------------------------------------------------------- w.score


def test_w_score_takes_a_number_and_refuses_anything_else():
    w = make_world(SimpleNamespace(name="X", pid=7, observe=lambda vision, pid=None: None))
    w.score(12, "catches")
    assert w.scores == [(12.0, "catches")] and "score: 12 catches" in w.trace
    for bad in ("12", True, float("nan"), None):
        with pytest.raises(ValueError):
            w.score(bad)
    assert 'w.score(12, "catches")' in author.WRITE_SYSTEM


def test_scores_are_kept_per_version_and_shown(tmp_path, capsys):
    from wingman.cli import main

    store = SkillStore(tmp_path)
    store.save(Skill(name="play_catch", kind="routine", request="play catch", code=SLOW))
    store.record_score("play_catch", 6, "balls caught")
    store.rewrite("play_catch", LEAN, "practice: lean loop")
    store.record_score("play_catch", 10, "balls caught")
    skill = store.get("play_catch")
    assert [(s["version"], s["value"]) for s in skill.scores] == [(1, 6.0), (2, 10.0)]
    assert score_history(skill, dates=False) == ["v1: 6 balls caught", "v2: 10 balls caught"]
    (tmp_path / "c.toml").write_text(f'home = "{tmp_path}"\n')
    assert main(["skills", "show", "play_catch", "--config", str(tmp_path / "c.toml")]) == 0
    out = capsys.readouterr().out
    assert "scores (oldest first):" in out and "v1: 6 balls caught" in out and "v2: 10 balls caught" in out


# ---------------------------------------------------------------- practice through the engine


def engine(tmp_path, coder, balls=8, **settings):
    """A live session on the catch sim, with a verifier that checks the sim's own state."""
    sim = Catch(1, SimClock(), balls=balls)

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            if sim.over and sim.last_game:
                return '{"complete": true, "evidence": "Game over"}'
            return '{"complete": false, "missing": "the game is not over"}'
        if system == author.SCORE_SYSTEM:
            return json.dumps({"score": sim.last_game[0] if sim.last_game else None, "label": "balls caught"})
        raise AssertionError(system[:40])

    verifier = FakeModel(judge, name="verify")
    sess, _, logs = live_session(tmp_path, [], sim, coder=coder, deliberate=verifier, **settings)
    sim.clock = sess.clock
    sess.pixels = sim
    sess.aim()  # as HeadlessAgent.trial does: the app in front is the one it works in
    store = sess.skills.skills
    store.save(Skill(name="play_catch", kind="routine", app=sim.name, request=sim.request, code=SLOW))
    return sess, sim, store, logs


def candidate(change, code):
    return f"CHANGE: {change}\n```python\n{code}```"


def test_practice_keeps_a_better_candidate_rejects_a_worse_one_and_stops_when_flat(tmp_path):
    coder = FakeModel([candidate("read the playfield once, pixels every round", LEAN),
                       candidate("wait longer between rounds", SLOWER),
                       candidate("check the end text every round", SLOW)])
    sess, sim, store, _ = engine(tmp_path, coder)
    lines = []
    result = practice(store, "play_catch", lambda skill: sess.skills.trial(skill), coder, rounds=6, log=lines.append)

    first, second, third = result.rounds
    assert first.kept and first.candidate[0] > first.scores[0]
    assert not second.kept and not third.kept
    assert result.ended == "no better version for 2 rounds" and len(result.rounds) == 3
    skill = store.get("play_catch")
    assert skill.code.strip() == LEAN.strip() and skill.version == 2 and skill.history[-1]["code"] == SLOW
    assert skill.history[-1]["why"] == "practice: read the playfield once, pixels every round"
    versions = [s["version"] for s in skill.scores]
    assert versions == [1, 2, 2, 2]  # v1 once, the candidate's run, then v2 in rounds 2 and 3
    assert sim.games == 6  # every run started its own game ("Play again")
    assert any("🧪 candidate: wait longer between rounds" in l for l in lines)
    assert any(l.startswith("↩️  kept v2: the candidate scored") for l in lines)
    assert store.rollback("play_catch").code == SLOW  # practice went through the history

    system, first_prompt = coder.prompts[0]
    assert system == author.IMPROVE_SYSTEM and "Play again" in system and "Change ONE thing" in system
    assert "ITS SCORES (oldest first):\nv1:" in first_prompt and "LOOP RATE: your loop ran" in first_prompt
    assert "YOUR PROGRAM:" in first_prompt and "held keys:" in first_prompt
    assert "Change one thing and say what" in first_prompt
    assert "CHANGES ALREADY TRIED THAT DID NOT SCORE HIGHER:\n- wait longer between rounds" in coder.prompts[2][1]


def test_a_candidate_that_ties_or_misses_the_margin_is_not_kept(tmp_path):
    coder = FakeModel([candidate("same speed, other dead zone", SLOW.replace("- 6", "- 7").replace("+ 6", "+ 7"))])
    store = engine(tmp_path, coder)[2]
    runs = []

    def run(skill):
        runs.append(skill.code)
        return Trial(True, 7, "balls caught", "Game over")

    result = practice(store, "play_catch", run, coder, rounds=1, confirm_runs=2)
    assert len(runs) == 4 and not result.rounds[0].kept  # two runs each; 7 is not above 7
    assert store.get("play_catch").version == 1
    assert beats(8, 7) and not beats(8, 7, margin=1) and beats(8.5, 7, margin=1) and beats(1, None)
    assert mean_score([Trial(True, 6), Trial(True, 8)]) == 7
    assert mean_score([Trial(True, 9), Trial(False, 12)]) is None  # it must count every time


def test_a_candidate_not_confirmed_or_unchanged_is_never_kept(tmp_path):
    broken = LEAN.replace('w.done(over[0])', 'w.fail("gave up")')
    coder = FakeModel([candidate("stop early", broken), candidate("nothing", SLOW)])
    sess, _, store, _ = engine(tmp_path, coder)
    lines = []
    result = practice(store, "play_catch", lambda skill: sess.skills.trial(skill), coder, rounds=3,
                      log=lines.append)
    assert [r.kept for r in result.rounds] == [False, False]
    assert result.rounds[1].problem == "it returned the same program" and result.rounds[1].candidate == []
    assert any("did not count: your program gave up" in l or "did not count: gave up" in l for l in lines)
    assert store.get("play_catch").code == SLOW


def test_practice_only_works_on_routines(tmp_path):
    store = SkillStore(tmp_path)
    store.save(Skill(name="make_note", kind="macro", request="make a note", steps=[]))
    with pytest.raises(ValueError, match="only routines"):
        practice(store, "make_note", lambda s: Trial(True), FakeModel([]))
    with pytest.raises(ValueError, match="no skill"):
        practice(store, "nope", lambda s: Trial(True), FakeModel([]))


# ---------------------------------------------------------------- a score from the screen


def test_the_verifier_reads_a_score_only_when_the_setting_is_on_and_never_invents_one(tmp_path):
    silent = SLOW.replace('    w.score(int(re.search(r"(\\d+) caught", over[0]).group(1)), "balls caught")\n', "")
    sess, sim, _, _ = engine(tmp_path, FakeModel([]))
    assert sess.s.score_from_screen is False
    off = sess.skills.trial(Skill(name="x", kind="routine", request=sim.request, code=silent))
    assert off.verified and off.score is None and "no score reported" in off.describe()

    sess.s.score_from_screen = True
    on = sess.skills.trial(Skill(name="x", kind="routine", request=sim.request, code=silent))
    assert on.verified and on.score == sim.last_game[0] and on.label == "balls caught"

    screen = '[5] StaticText text="Game over: 6 caught, 2 missed" x=100 y=340'
    assert author.read_score(FakeModel(['{"score": 6, "label": "caught"}']), "play", screen) == (6.0, "caught")
    assert author.read_score(FakeModel(['{"score": 9}']), "play", screen) is None  # 9 is not on the screen
    assert author.read_score(FakeModel(['{"score": null}']), "play", screen) is None
    assert author.read_score(FakeModel(["no idea"]), "play", screen) is None


def test_a_saved_skill_run_in_a_task_records_its_score(tmp_path):
    from wingman.live.skill_driver import Task

    sess, sim, store, _ = engine(tmp_path, FakeModel([]))
    driver = sess.skills
    driver.task = Task(started=0.0, recent_start=0, requests=[sim.request])
    driver.run_skill("play_catch", {})
    driver.task.verified = True
    driver.finish(True, "✅ Game over")
    skill = store.get("play_catch")
    assert len(skill.scores) == 1 and skill.scores[0]["version"] == 1 and skill.scores[0]["label"] == "balls caught"


# ---------------------------------------------------------------- the command


def test_wingman_practice_runs_rounds_through_the_agent(tmp_path, monkeypatch):
    from wingman.cli import build_parser, cmd_practice

    store = SkillStore(tmp_path)
    store.save(Skill(name="play_catch", kind="routine", app="Google Chrome", request="play catch", code=SLOW))
    (tmp_path / "c.toml").write_text(f'home = "{tmp_path}"\n')
    coder = FakeModel([candidate("lean loop", LEAN), candidate("slower", SLOWER), candidate("slow", SLOW)])
    calls = []

    class Agent:
        def __init__(self, s, confirm=None, log=print, watch=True):
            self.session = SimpleNamespace(skills=SimpleNamespace(coder=coder), stop_task=lambda: None)
            self.closed = False

        def trial(self, skill, request, timeout, app):
            lean = skill.code.strip() == LEAN.strip()
            calls.append((lean, request, timeout, app))
            return Trial(True, 10 if lean else 5, "balls caught", "Game over")

        def close(self):
            self.closed = True

    args = build_parser().parse_args(["practice", "play_catch", "--rounds", "4", "--request", "catch them all",
                                      "--config", str(tmp_path / "c.toml"), "--timeout", "60"])
    lines = []
    assert cmd_practice(args, make_agent=Agent, log=lines.append) == 0
    assert calls[0] == (False, "catch them all", 60.0, "Google Chrome")
    assert store.get("play_catch").code.strip() == LEAN.strip()
    assert any(l.startswith("🏁 no better version for 2 rounds: play_catch is at v2") for l in lines)
    folder = next((tmp_path / "runs").glob("*-practice-play-catch"))
    logged = [json.loads(l) for l in (folder / "run.jsonl").read_text().splitlines()]
    assert [r["kept"] for r in logged] == [True, False, False] and logged[0]["change"] == "lean loop"


def test_the_headless_agent_runs_a_trial_on_the_session_thread_and_stops_it_at_the_timeout(tmp_path):
    import threading

    from fakes import FakeApp, FakeScreen, ScriptedBrain
    from wingman.config import Settings
    from wingman.control import Control
    from wingman.live.headless import HeadlessAgent

    app = FakeApp(name="Google Chrome", pid=42)
    threads = []

    def bump(a, action):
        threads.append(threading.current_thread().name)
        a.elements[1].label = "Count 1"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    agent = HeadlessAgent(Settings(home=tmp_path), log=lambda _: None, brain=ScriptedBrain([]), observer=app,
                          executor=app, screen=FakeScreen(), control=Control(), clients=(None, FakeModel([])),
                          frontmost=lambda: ("Google Chrome", 42), poll=0.005, watch=False)
    try:
        counts = ('def run(w):\n    w.click(w.find(text="Add")[0])\n    w.wait_change(timeout=1, settle=0.02)\n'
                  '    w.score(1, "counted")\n    w.done("Count 1")\n')
        t = agent.trial(Skill(name="count", kind="routine", request="count", code=counts), app="Google Chrome")
        assert t.verified and t.score == 1 and t.label == "counted" and threads == ["wingman-session"]
        hangs = 'def run(w):\n    while True:\n        w.wait(0.05)\n        w.progress("waiting")\n'
        t = agent.trial(Skill(name="hang", kind="routine", request="wait", code=hangs), timeout=0.3)
        assert t.halted and not t.verified
    finally:
        agent.close()
