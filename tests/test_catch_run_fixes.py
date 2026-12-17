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

    assert author.triage(says('{"kind": "watch", "reason": "tell me when"}'), "x")[:2] == ("watch", "tell me when")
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
    assert "'Play again'" in author.RUNS_A_WHILE and "never earlier" in author.RUNS_A_WHILE
    assert "use the first that exists" in author.RUNS_A_WHILE and "Game over" not in author.RUNS_A_WHILE
    assert author.RUNS_A_WHILE in author.repair_routine_prompt("keep clicking until it says done", "def run(w): pass",
                                                               "x", [], "")


# ---------------------------------------------------------------- 4. API misuse explained


def misuse(body):
    from wingman.routines import run_routine
    from wingman.sims import SimClock

    from fakes import make_world

    app = counter_app()
    return run_routine("def run(w):\n" + body, make_world(app, clock=SimClock())).error


def test_misuse_of_elements_lists_and_w_gets_a_line_saying_how_to_use_them():
    assert "TypeError: 'El' object is not subscriptable" in (e := misuse('    w.find(text="Add")[0][0]\n'))
    assert "HOW TO FIX: an element is one object with no methods" in e and "index the list, not the element" in e
    assert "HOW TO FIX: an element is one object" in misuse('    w.find(text="Add")[0].click()\n')
    assert "HOW TO FIX: w.find(...) and w.look() return a list" in misuse('    w.find(text="Add").text\n')
    e = misuse('    w.type_keys("Left")\n')
    assert "HOW TO FIX: w has no type_keys; the nearest real methods:" in e and "w.type()" in e
    assert "HOW TO FIX" not in misuse('    1 / 0\n')
    from wingman.routines import API_DOC

    assert "Elements are plain data with no methods" in API_DOC
    from wingman.routines import misuse_hint

    assert "grid.centroid(c)" in misuse_hint(TypeError("'PixelGrid' object is not subscriptable"))


# ---------------------------------------------------------------- 5. a run log for every run


def test_every_task_gets_its_own_run_folder_with_passes_verdicts_attempts_and_log(tmp_path):
    import json

    coder = FakeModel(failing(2), name="coder")
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count"}], FAIL], counter_app(),
                                     coder=coder, routine_attempts=2, triage="routine")
    sess.submit_text("count to nine")
    run_until_idle(sess)
    [folder] = list((tmp_path / "runs").iterdir())
    assert folder.name.endswith("-count-to-nine") and sess.run_dir == folder
    events = [json.loads(line)["event"] for line in (folder / "run.jsonl").read_text().splitlines()]
    assert events[0] == "task_start" and "task_end" in events[-2:]  # the ending pass is recorded as it closes
    assert {"triage", "ladder", "routine_attempt", "pass"} <= set(events)
    assert 'w.fail("bug number 1")' in (folder / "routines" / "attempt-02.py").read_text()
    assert "⌨️  count to nine" in (folder / "agent.log").read_text()
    sess.submit_text("count to ten")
    run_until_idle(sess)
    assert len(list((tmp_path / "runs").iterdir())) == 2


def test_only_the_newest_runs_are_kept(tmp_path):
    from wingman.runs import run_dir

    made = [run_dir(tmp_path, f"task {i}", keep=3, now=1_700_000_000 + i) for i in range(5)]
    assert sorted(p.name for p in tmp_path.iterdir()) == [p.name for p in made[2:]]
    assert run_dir(tmp_path, "task 4", keep=3, now=1_700_000_004).name.endswith("-task-4-2")


def test_wingman_run_prints_the_run_folder_when_it_did_not_succeed(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    import wingman.cli as cli

    (tmp_path / "c.toml").write_text(f'home = "{tmp_path}"\n')

    class Engine:
        session = SimpleNamespace(stop_task=lambda: None, run_dir=tmp_path / "runs" / "20261217-101500-play-catch")

        def close(self):
            pass

    monkeypatch.setattr(cli, "_engine", lambda s, args: Engine())
    monkeypatch.setattr("wingman.live.console.Console.run_one", lambda self, request: {"success": False})
    assert cli.main(["run", "play", "catch", "--config", str(tmp_path / "c.toml")]) == 1
    assert "run log: " in capsys.readouterr().out and "20261217-101500-play-catch" in Engine.session.run_dir.name


def test_the_pre_run_check_does_not_hold_the_guidances_own_button_names_against_a_program():
    from wingman.develop import develop
    from wingman.routines import validate
    from wingman.sims import SimClock, TicTacToe

    from fakes import make_world

    game = TicTacToe(seed=3)
    clock = SimClock()
    restart = ('```python\ndef run(w):\n    again = w.find(role="Button", text="Play again") or '
               'w.find(role="Button", text="New game")\n    w.done("ok")\n```')
    dev = develop(FakeModel([restart]), "play tic tac toe as X until you win a game",
                  lambda memory: make_world(game, clock=clock, memory=memory), 1)
    assert dev.attempts[0].result is not None  # it ran: "Play again" is a name the guidance itself offered
    pattern = author.RUNS_A_WHILE.split("exists:\n")[1]
    validate(f"def run(w):\n{pattern}\n    w.done('x')\n")  # the line the guidance shows is a valid routine line


# ---------------------------------------------------------------- 3. imports of what a routine already has


def test_imports_of_provided_modules_are_dropped_and_others_still_refused():
    from wingman.routines import drop_provided_imports, run_routine
    from wingman.sims import SimClock

    from fakes import make_world

    code = ('import random\nfrom collections import Counter, deque as dq\n\n\ndef run(w):\n    import math as m\n'
            '    from time import sleep\n    c = Counter("aab")\n    sleep(0.01)\n'
            '    w.done(f"{c[\'a\']} {m.floor(2.5)} {random.randint(1, 1)} {len(dq([1]))}")\n')
    fixed, dropped = drop_provided_imports(code)
    assert dropped == ["import random", "from collections import Counter, deque as dq", "import math as m",
                       "from time import sleep"]
    assert len(fixed.split("\n")) == len(code.split("\n"))  # line numbers in errors stay right
    w = make_world(counter_app(), clock=SimClock())
    r = run_routine(code, w)
    assert r.success and r.summary == "2 2 1 1" and "dropped 'import random': already available" in w.trace
    assert drop_provided_imports("import os\n\ndef run(w):\n    pass\n")[1] == []
    assert "import" in run_routine("import os\n\ndef run(w):\n    w.done('x')\n", make_world(counter_app())).error
    assert drop_provided_imports("import math, os\n\ndef run(w):\n    pass\n")[1] == []  # all or nothing


def test_develop_logs_the_dropped_import_and_runs_the_program():
    from wingman.develop import develop
    from wingman.sims import SimClock

    from fakes import make_world

    app, clock, records = counter_app(), SimClock(), []
    coder = FakeModel(['```python\nimport random\n\ndef run(w):\n    w.click(w.find(text="Add")[0])\n'
                       '    w.done("added")\n```'])
    dev = develop(coder, "add one", lambda memory: make_world(app, clock=clock, memory=memory), 1,
                  record=records.append)
    assert dev.success and records[0]["dropped_imports"] == ["import random"]


# ---------------------------------------------------------------- 4. waiting on a still screen is a stall


def test_sleeping_extends_the_still_screen_allowance_only_up_to_the_cap():
    from wingman.routines import run_routine
    from wingman.sims import SimClock
    from wingman.world import Budget

    from fakes import make_world

    clock = SimClock()
    r = run_routine('def run(w):\n    while True:\n        w.wait(30)\n', make_world(counter_app(), clock=clock,
                    budget=Budget(max_sleep_seconds=120)))
    assert r.error.startswith("stalled: nothing changed on screen") and 120 <= clock.now < 125


def test_a_guessed_text_that_the_program_insists_on_gets_a_short_wait():
    from wingman.develop import develop
    from wingman.sims import SimClock

    from fakes import make_world

    app, clock, worlds = counter_app(), SimClock(), []

    def world(memory):
        w = make_world(app, clock=clock, memory=memory)
        worlds.append(w)
        return w

    insists = ('```python\ndef run(w):\n    w.click(w.find(text="Add")[0])\n'
               '    if w.wait_for("Game over", timeout=300):\n        w.done("over")\n    w.fail("no end")\n```')
    develop(FakeModel([insists, insists]), "count", world, 2)
    ran = [w for w in worlds if any("Game over" in t for t in w.trace)][0]
    assert 'wait_for("Game over") shortened to 10 s: that text was never seen on screen' in ran.trace
    assert clock.now < 40  # not 300 s


# ---------------------------------------------------------------- 5. a review for a program that keeps going


HOPELESS = '''```python
def run(w):
    while True:
        if w.has_text("X wins"):
            w.done("won")
        if w.has_text("O wins") or w.has_text("Draw"):
            w.click(w.find(role="Button", text="New game")[0])
            w.wait_change()
            continue
        if not w.has_text("Your turn"):
            w.wait_change()
            continue
        empty = [b for b in w.find(role="Button") if b.text == ""]
        w.click(empty[-1])
        w.wait_change()
```'''


def test_a_routine_that_keeps_losing_is_reviewed_halted_and_replaced(tmp_path):
    import json

    from wingman.memory import RunLog
    from wingman.sims import TicTacToe

    game = TicTacToe(seed=3, delay=0.3, difficulty="medium")
    reviews = []

    def judge(system, text):
        if system == author.REVIEW_SYSTEM:
            reviews.append(text)
            if game.x_wins:
                return '{"progressing": true, "why": "it won"}'
            return json.dumps({"progressing": game.games < 2, "why": f"lost {game.games} of {game.games} games"})
        if system == author.TRIAGE_SYSTEM:
            return '{"kind": "routine", "reason": "a game"}'
        if system == author.VERIFY_SYSTEM:
            return '{"complete": false, "missing": "no win"}'
        return "keep trying"

    # "X wins" is a later-state text (the board is on screen): the hopeless program runs until the reviews stop it
    coder = FakeModel([HOPELESS, '```python\ndef run(w):\n    w.fail("second program")\n```'], name="coder")
    sess, _, logs = live_session(tmp_path, [], game, coder=coder, deliberate=FakeModel(judge), routine_attempts=3,
                                 review_seconds=5, skill_max_actions=5000, rethinks=0, triage_always=True)
    game.clock = sess.clock
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("play tic tac toe as X until you win a game")
    run_until_idle(sess)
    assert len(coder.prompts) == 3  # replaced, then the replacement repaired
    assert "PROBLEM: not getting anywhere: lost" in coder.prompts[1][1]
    assert game.games >= 2 and game.x_wins == 0
    events = [json.loads(line) for line in (tmp_path / "run.jsonl").read_text().splitlines()]
    logged = [e for e in events if e["event"] == "review"]
    assert [e["stopped"] for e in logged][-1] is True and all(e["progressing"] is False for e in logged[-2:])
    assert "WHAT THE PROGRAM DID: the program pressed 0 keys, clicked" in reviews[0] and "RUNNING FOR:" in reviews[0]
    assert any("💭 progress at" in line and "not getting anywhere" in line for line in logs)


def test_a_review_that_fails_or_says_nothing_lets_the_routine_carry_on():
    from wingman.routines import run_routine
    from wingman.sims import SimClock

    from fakes import make_world

    w = make_world(counter_app(), clock=SimClock())
    w.review_every = 1.0
    calls = []

    def broken(world, elapsed):
        calls.append(elapsed)
        raise RuntimeError("model down")

    w.reviewer = broken
    code = ('def run(w):\n    for i in range(40):\n        w.click(w.find(text="Add")[0])\n        w.wait(0.2)\n'
            '        w.progress("counting")\n    w.done("counted")\n')
    r = run_routine(code, w)
    assert r.success and w.stop_reason is None
    assert author.review_progress(FakeModel(["I think so"]), "x", 10, [], "", "", "") is None
    assert author.review_progress(FakeModel(['{"progressing": "false", "why": "lost every game"}']), "x", 10, [], "",
                                  "", "") == {"progressing": False, "why": "lost every game"}


# ---------------------------------------------------------------- repairs that start mid-task


def test_a_repair_is_told_the_previous_program_already_started_the_task():
    from wingman.develop import develop
    from wingman.sims import SimClock

    from fakes import make_world

    app, clock = game_app(), SimClock()
    starts = '```python\ndef run(w):\n    w.click(w.find(text="Start")[0])\n    w.fail("no score yet")\n```'
    coder = FakeModel([starts, '```python\ndef run(w):\n    w.fail("x")\n```'])
    develop(coder, "play catch until the game is over", lambda memory: make_world(app, clock=clock, memory=memory),
            2)
    repair = coder.prompts[1][1]
    assert 'THE PREVIOUS PROGRAM ALREADY STARTED THIS (1 actions); the screen now shows: "Play again", ' \
           '"Score 0 · Missed 0 · 29 s left". Carry on from there.' in repair
    assert "already under way or already finished: look at the screen first" in author.WRITE_SYSTEM
    idle = FakeModel(['```python\ndef run(w):\n    w.fail("looked only")\n```', '```python\ndef run(w):\n'
                      '    w.fail("y")\n```'])
    develop(idle, "play catch", lambda memory: make_world(game_app(), clock=SimClock(), memory=memory), 2)
    assert "ALREADY STARTED" not in idle.prompts[1][1]  # it did nothing: nothing is under way
