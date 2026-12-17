"""Persist until done or stopped: stall detection instead of caps, the escalation ladder (automate, rethink, stop),
long routines that stay observable and keep their memory, and the harder sims. Fakes only."""

import pytest

from fakes import FakeApp, FakeModel, live_session, make_world, run_until_idle
from wingman.develop import develop
from wingman.routines import run_routine
from wingman.runner import ActionRunner
from wingman.sims import SIM_TASKS, SimClock, TicTacToe, Whack
from wingman.skills import Skill, SkillStore
from wingman.world import Budget, Halt, World, fmt_duration

COMPLETE = {"check": "the request is done", "complete": True}


def fence(code: str) -> str:
    return f"```python\n{code}\n```"


def counter_app():
    app = FakeApp(name="Counter")
    count = {"n": 0}

    def bump(a, action):
        count["n"] += 1
        a.elements[1].label = f"Count {count['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    app.add("AXButton", "Nothing")
    return app, count


# ---------------------------------------------------------------- stall watchdog


def test_actions_that_change_nothing_stall_a_routine_and_count_as_its_fault():
    app, _ = counter_app()
    w = make_world(app, budget=Budget(stall_actions=5))
    r = run_routine("def run(w):\n    while True:\n        w.click(w.find(text='Nothing')[0])\n", w)
    assert not r.halted and r.error == "stalled: nothing on screen changed for 5 actions" and r.actions == 5


def test_actions_that_change_the_app_or_declared_progress_keep_it_going():
    app, count = counter_app()
    r = run_routine('''
def run(w):
    for i in range(40):
        w.click(w.find(text="Add")[0])
    for i in range(40):
        w.click(w.find(text="Nothing")[0])
        w.progress("the counter lives on another screen")
    w.done("ok")
''', make_world(app, budget=Budget(stall_actions=5)))
    assert r.success and count["n"] == 40 and r.actions == 80


def test_an_unchanged_screen_for_too_long_stalls_even_without_actions():
    app, _ = counter_app()
    clock = SimClock()
    r = run_routine("def run(w):\n    while not w.has_text('Count 9'):\n        w.wait_change(timeout=5)\n",
                    make_world(app, clock=clock, budget=Budget(stall_seconds=60)))
    assert not r.halted and r.error.startswith("stalled: you were waiting for the screen to change; the screen "
                                               "has not changed for 1m0")
    assert r.error.endswith("(last line executed: 3)") and 60 <= clock.now < 67


def test_budgets_are_safety_valves_and_zero_means_unlimited():
    app, _ = counter_app()
    w = make_world(app, budget=Budget(max_actions=0, max_seconds=0, stall_actions=0, stall_seconds=0))
    for _ in range(500):
        w.click(w.find(text="Nothing")[0])
    assert w.actions == 500
    assert Budget().max_actions == 100_000 and Budget().max_seconds == 8 * 3600
    w2 = make_world(app, budget=Budget(max_actions=1))
    w2.key("tab")
    with pytest.raises(Halt, match="1 actions used") as e:
        w2.key("tab")
    assert e.value.by_user is False and Halt("x").by_user is True
    assert [fmt_duration(s) for s in (5, 190, 7300)] == ["5s", "3m10s", "2h01m"]


def test_a_stalled_routine_is_repaired_with_the_reason():
    app, count = counter_app()
    stuck = fence("def run(w):\n    while True:\n        w.click(w.find(text='Nothing')[0])")
    good = fence("def run(w):\n    while not w.has_text('Count 2'):\n        w.click(w.find(text='Add')[0])\n"
                 "    w.done('Count 2')")
    coder = FakeModel([stuck, good])
    clock = SimClock()
    dev = develop(coder, "count to 2", lambda m: make_world(app, clock=clock, memory=m), 3)
    assert dev.success and "PROBLEM: stalled: nothing on screen changed for 8 actions" in coder.prompts[1][1]


def test_a_routine_that_keeps_using_the_screen_is_not_stopped_by_the_line_budget():
    app, _ = counter_app()
    r = run_routine('''
def run(w):
    for i in range(3000):
        x = 0
        for j in range(20):
            x += j
        w.progress()
    w.done("long but busy")
''', make_world(app), compute_seconds=0.5)
    assert r.success


# ---------------------------------------------------------------- the ladder


def circling(n):
    return [[{"check": "the count is not 9 yet", "complete": False}, {"action": "click", "element": 3}]] * n


def test_stuck_stepping_gets_advice_twice_then_stops_saying_what_it_is_stuck_on(tmp_path):
    app, _ = counter_app()
    advice = iter(["Click Add, not Nothing.", "Use the Add button nine times."])
    deliberate = FakeModel(lambda system, text: next(advice) if "stuck" in system else '{"lessons": []}',
                           name="deliberate")
    said = []
    sess, brain, logs = live_session(tmp_path, circling(12), app, deliberate=deliberate)
    sess.say = said.append
    sess.submit_text("count to nine")
    run_until_idle(sess, limit=100)
    rethinks = [t for s, t in deliberate.prompts if "stuck" in s]
    # 4 passes per chance: two clicks that change nothing, then the same click refused twice (the brain is told after
    # the first); the guards start over after each piece of advice
    assert len(rethinks) == 2 and len(brain.calls) == 12
    assert "REQUEST: count to nine" in rethinks[0]
    assert "ITS OWN LAST LOOK AT THE SCREEN: the count is not 9" in rethinks[0]
    assert "Clicking “Nothing”" in rethinks[0] and '[3] Button text="Nothing"' in rethinks[0]
    assert "you did exactly this 2 times and nothing changed" in brain.calls[3]["prompt"]
    assert "ADVICE (you were stuck; follow this now):\n- Click Add, not Nothing." in brain.calls[4]["prompt"]
    assert "- Use the Add button nine times." in brain.calls[8]["prompt"]
    assert not sess.task_active and said and said[0].startswith("I'm stuck: the count is not 9 yet.")
    assert "Last tries:" in said[0] and "Clicking “Nothing”" in said[0]
    assert any(l.startswith("🛑 I'm stuck") for l in logs)


def test_without_a_deliberate_model_the_old_stop_stays(tmp_path):
    app, _ = counter_app()
    sess, brain, logs = live_session(tmp_path, circling(6), app)
    sess.submit_text("count to nine")
    run_until_idle(sess)
    assert len(brain.calls) == 4 and any("repeating the same action" in l for l in logs)


def test_automate_comes_first_and_a_routine_out_of_tries_leads_to_advice(tmp_path):
    app, count = counter_app()
    gives_up = fence("def run(w):\n    w.fail('I do not know what to do')")
    coder = FakeModel([gives_up, gives_up + "\n", gives_up, fence("def run(w):\n    w.fail('still no idea')")],
                      name="coder")  # the second attempt returns the same program twice
    deliberate = FakeModel(lambda s, t: "Press Add until the count says 9." if "stuck" in s else '{"lessons": []}')
    passes = circling(4) + [[{"action": "click", "element": 1}], [COMPLETE]]
    sess, brain, logs = live_session(tmp_path, passes, app, coder=coder, deliberate=deliberate, routine_attempts=3)
    sess.submit_text("count to nine")
    run_until_idle(sess)
    assert len(coder.prompts) == 4 and "ran a routine -> failed after 3 tries" in brain.calls[4]["prompt"]
    assert "ADVICE (you were stuck; follow this now):\n- Press Add until the count says 9." in brain.calls[4]["prompt"]
    assert not sess.task_active and count["n"] == 1


def test_passes_are_unlimited_by_default_and_a_set_limit_still_applies(tmp_path):
    app, count = counter_app()
    alternate = [[{"action": "click", "element": 1}], [{"action": "key", "keys": "tab"}]] * 25 + [[COMPLETE]]
    sess, brain, logs = live_session(tmp_path, alternate, app)
    assert sess.s.live_max_steps == 0
    sess.submit_text("keep counting")
    run_until_idle(sess, limit=200)
    assert len(brain.calls) == 51 and count["n"] == 25 and any(l.startswith("✅") for l in logs)
    sess, brain, logs = live_session(tmp_path, alternate, app, live_max_steps=4)
    sess.submit_text("keep counting")
    run_until_idle(sess)
    assert len(brain.calls) == 4 and any("after 4 passes" in l for l in logs)


# ---------------------------------------------------------------- long routines: observable, memory kept


def test_a_long_routine_reports_status_and_notes(tmp_path):
    app, count = counter_app()
    long_one = fence('''def run(w):
    for i in range(20):
        w.click(w.find(text="Add")[0])
        w.wait(1)
        if i % 10 == 0:
            w.note(f"counted {i + 1}")
    w.done("counted 20")''')
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count to 20"}], [COMPLETE]], app,
                                     coder=FakeModel([long_one]))
    statuses = []
    sess.on_status = lambda state, detail: statuses.append((state, detail))
    sess.submit_text("count to twenty")
    run_until_idle(sess)
    running = [d for s, d in statuses if d.startswith("Running the routine · ")]
    assert 4 <= len(running) <= 8 and any(" actions · " in d and d.endswith("s") for d in running)
    assert "   · counted 1" in logs and "   · counted 11" in logs and count["n"] == 20


def saved_counter_skill(tmp_path, code):
    store = SkillStore(tmp_path)
    store.save(Skill(name="count_forever", kind="routine", app="Counter", request="count forever", code=code,
                     memory={"runs": 0}))
    return store


def test_a_skills_memory_is_saved_when_it_is_stopped(tmp_path):
    app, count = counter_app()
    store = saved_counter_skill(tmp_path, '''def run(w):
    w.memory["runs"] += 1
    while True:
        w.click(w.find(text="Add")[0])
        w.memory["count"] = w.memory.get("count", 0) + 1
''')
    sess, brain, logs = live_session(tmp_path, [], app)
    app.on_observe = lambda a: count["n"] == 7 and sess.stop_task()
    sess.submit_text("count forever")
    run_until_idle(sess)
    assert store.get("count_forever").memory == {"runs": 1, "count": 7}


def test_a_skills_memory_is_saved_when_it_fails_and_now_and_then_while_it_runs(tmp_path):
    app, count = counter_app()
    store = saved_counter_skill(tmp_path, '''def run(w):
    for i in range(100):
        w.memory["count"] = i
        w.wait(1)
    raise ValueError("oops")
''')
    seen_on_disk = []

    def peek(a):
        if sess.clock.now > 45 and not seen_on_disk:
            seen_on_disk.append(store.get("count_forever").memory.get("count"))

    # 100 s of waiting with nothing changing would be a stall; switched off to watch the memory being saved
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "x", "success": False}]], app,
                                     stall_seconds=0)
    app.on_observe = peek
    sess.submit_text("count forever")
    run_until_idle(sess)
    assert seen_on_disk and seen_on_disk[0] >= 25  # saved during the run, before it ended
    assert store.get("count_forever").memory["count"] == 99


# ---------------------------------------------------------------- harder sims


def sim_world(sim, clock):
    runner = ActionRunner(sim, lambda d, r: True, "never", None, log=lambda *_: None)
    return World(sim, runner, pid=sim.pid, budget=Budget(2000, 3600), clock=clock, sleep=clock.sleep,
                 log=lambda *_: None)


def test_medium_opponent_wins_or_blocks_when_it_can():
    game = TicTacToe(seed=1, difficulty="medium")
    game.board = ["X", "X", "", "O", "O", "", "", "", ""]
    game._opponent()
    assert game.board[5] == "O" and game.status == "O wins"
    game = TicTacToe(seed=1, difficulty="medium")
    game.board = ["X", "X", "", "O", "", "", "", "", ""]
    game._opponent()
    assert game.board[2] == "O"
    assert "Opponent: medium." in [e.label for e in game.observe(False).elements][1]


WHACK_FAST = '''
def run(w):
    w.click(w.find(role="Button", text="Start")[0])
    while not w.has_text("Game over"):
        targets = w.find(role="Button", text="TARGET")
        if targets:
            w.click(targets[0])
    w.done("the game is over")
'''


def test_whack_rewards_fast_play_and_punishes_slow_play():
    clock = SimClock()
    game = Whack(seed=2, clock=clock)
    assert run_routine(WHACK_FAST, sim_world(game, clock)).success
    assert game.solved() and game.hits >= game.total - 3 and game.wrong == 0
    clock = SimClock()
    slow = Whack(seed=2, clock=clock)
    run_routine(WHACK_FAST.replace("w.click(targets[0])", "w.wait(1.2)\n            w.click(targets[0])"),
                sim_world(slow, clock))
    assert slow.over and not slow.solved() and slow.misses > slow.total / 2


def test_whack_labels_follow_the_page_and_exact_text_tests_fail():
    clock = SimClock()
    game = Whack(seed=2, clock=clock)
    labels = [e.label for e in game.observe(False).elements if e.label.startswith("Square")]
    assert labels[0] == "Square 1: empty" and game.observe(False).elements[-1].label == "Press Start to begin: 35 targets over 7 levels."
    exact = WHACK_FAST.replace('w.find(role="Button", text="TARGET")',
                               '[b for b in w.find(role="Button") if b.text == "TARGET"]')
    run_routine(exact, sim_world(game, clock))
    assert game.hits == 0 and not game.solved() and "only 0 of 35" in game.unsolved()


def test_the_probe_has_the_harder_tasks():
    assert {"tictactoe-medium", "whack"} <= set(SIM_TASKS)
    game = SIM_TASKS["tictactoe-medium"].make(1, SimClock())
    assert game.difficulty == "medium" and game.delay == 0.3
