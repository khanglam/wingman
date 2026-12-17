"""Routines with weaker coders: one text field, a literal screen, the grounding check, repairs that add facts, the
write/run/repair loop, the simulated apps and the coder probe. Fake models only."""

import importlib.util
from pathlib import Path

from fakes import TIC_TAC_TOE_ROUTINE, FakeApp, FakeModel, make_world
from wingman import author, grounding
from wingman.develop import SAME_PROGRAM, develop
from wingman.routines import API_DOC, run_routine
from wingman.runner import ActionRunner
from wingman.sims import SIM_TASKS, PaginatedList, SimClock, TicTacToe
from wingman.world import Budget, World

PAGINATION_ROUTINE = '''
def run(w):
    target = w.memory.get("target") or "{target}"
    for _ in range(20):
        rows = w.find(role="Link", text=target)
        if rows:
            w.click(rows[0])
            w.done(f"opened {{target}}")
        w.click(w.find(role="Button", text="Next")[0])
        w.wait_change(timeout=1)
    w.fail("never found it")
'''


def fence(code: str) -> str:
    return f"```python\n{code}\n```"


def sim_world(sim, clock, memory=None):
    runner = ActionRunner(sim, lambda d, r: True, "never", None, log=lambda *_: None)
    return World(sim, runner, pid=sim.pid, memory=memory, budget=Budget(400, 600), clock=clock, sleep=clock.sleep,
                 log=lambda *_: None)


# ---------------------------------------------------------------- one text field, literal screen


def test_text_is_the_one_field_and_describe_is_literal():
    app = FakeApp()
    app.add("AXButton", "X")
    app.add("AXButton", "")
    app.add("AXPopUpButton", "Plan", value="Basic")
    app.add("AXTextField", "", value="hello")
    w = make_world(app)
    assert w.describe().splitlines() == ['[1] Button text="X" x=10 y=10', '[2] Button text="" x=10 y=10',
                                         '[3] PopUpButton label="Plan" value="Basic" x=10 y=10',
                                         '[4] TextField label="" value="hello" x=10 y=10']
    assert [e.id for e in w.find(text="")] == [2]
    assert [e.id for e in w.find(text="BAS")] == [3] and [e.id for e in w.find(text="hell")] == [4]
    r = run_routine('def run(w):\n    w.done(str([e.text for e in w.find(role="Button")]))\n', w)
    assert r.summary == "['X', '']"


def test_api_doc_and_prompts_lead_with_text():
    assert API_DOC.startswith("Every element has el.text")
    assert 'text="" = shows no text' in API_DOC and "w.find(role=None, text=None)" in API_DOC
    assert author.SCREEN_HEADER in author.write_routine_prompt("r", "", "", [], [])
    for rule in ("under 80 lines", 'el.text == ""', "Never guess the wording", "w.note("):
        assert rule in author.WRITE_SYSTEM, rule


def test_a_routine_that_gives_up_reports_its_line():
    r = run_routine("def run(w):\n    x = 1\n    w.fail('no empty squares')\n", make_world(FakeApp()))
    assert r.gave_up and r.line == 3 and r.problem() == "your program gave up at line 3 with: no empty squares"


# ---------------------------------------------------------------- grounding


def test_screen_literals_finds_what_a_routine_looks_for():
    code = '''
def run(w):
    w.has_text("You win")
    w.wait_for(("Done", "Saved"))
    w.find(role="Button", text="Next")
    w.find("Link", "Invoice 12")
    w.find(label="Name", value="Basic")
    cells = [b for b in w.look() if b.label == "empty" or b.value in ("X", "O")]
    if "won" in w.look()[0].text.lower() or w.look()[0].text.startswith("Page"):
        pass
    if b.text == "":
        pass
'''
    got = {(l.text, l.kind, l.field, l.match) for l in grounding.screen_literals(code)}
    assert got == {("You win", "message", "text", "part"), ("Done", "message", "text", "part"),
                   ("Saved", "message", "text", "part"), ("Next", "filter", "text", "part"),
                   ("Invoice 12", "filter", "text", "part"), ("Name", "filter", "label", "part"),
                   ("Basic", "filter", "value", "equal"), ("empty", "compare", "label", "equal"),
                   ("X", "compare", "value", "equal"), ("O", "compare", "value", "equal"),
                   ("won", "compare", "text", "part"), ("Page", "compare", "text", "part")}
    assert grounding.screen_literals("def run(w:") == []


def test_check_names_invented_texts_wrong_fields_and_empty():
    code = '''
def run(w):
    if w.has_text("You win") or w.has_text("X wins"):
        pass
    free = [b for b in w.find(role="Button") if b.label == "empty"]
    marks = [b for b in w.find(role="Button") if b.value == "X"]
'''
    g = grounding.check(code, {"Your turn": None, "X": None, "New game": None, "X wins": None}, {})
    assert g.missing == ["You win"]
    assert any('"empty": an element that shows nothing has el.text == ""' in h for h in g.hints)
    assert any('reads "X" from el.value, but it appeared in el.label' in h for h in g.hints)
    report = g.report()
    assert 'NEVER APPEARED ON SCREEN:\n- "You win"' in report and 'TEXTS THAT DID APPEAR:\n"Your turn", "X"' in report
    assert grounding.check('def run(w):\n    w.has_text("X wins")\n', {"X wins": None}, {}).report() == ""


def test_precheck_holds_a_program_back_only_when_nothing_it_looks_for_is_known():
    code = 'def run(w):\n    w.find(text="Submit")\n    w.find(text="Invoice 4242")\n    w.has_text("Thanks")\n'
    # "Invoice 4242" is in the request: the rest are texts of later states, and it runs
    assert grounding.precheck(code, {"Next": None}, {}, request='open the row "Invoice 4242"') == []
    assert grounding.precheck(code, {"Next": None}, {}) == ['line 2: w.find(text="Submit")',
                                                           'line 3: w.find(text="Invoice 4242")', 'line 4: "Thanks"']
    # seen by an earlier run of the task, or by trying the first actions: known
    assert grounding.precheck(code, {"Next": None}, {}, seen=["Thanks for your order"]) == []
    assert grounding.precheck(code, {"Next": None}, {}, observed='1. click (carried out) -> added "Submit"') == []


def test_later_state_texts_run_when_anything_else_is_on_screen():
    code = ('def run(w):\n    w.click(w.find(text="Start")[0])\n    while True:\n'
            '        if w.find(text="Too soon"):\n            w.click(w.find(text="Click to start")[0])\n'
            '        w.wait_for("Click to keep going")\n')
    assert grounding.precheck(code, {"Start": None}, {}) == []


def test_the_humanbenchmark_program_refused_on_the_real_run_is_accepted():
    # Routine attempt 2 of the owner's run at 12:41 on 2026-12-17: refused unrun for w.find(text="Click to start"),
    # a text of a later state of the page. Its screen showed the last result; the scout had seen the rest.
    code = (Path(__file__).parent / "data" / "humanbenchmark_reaction_attempt2.py").read_text()
    labels = {t: None for t in ("HUMAN BENCHMARK", "DASHBOARD", "SIGN UP", "LOGIN", "Reaction Time", "9291 ms")}
    assert grounding.precheck(code, labels, {}, "get under 100 milliseconds on the reaction test") == []
    assert grounding.precheck(code, {}, {}, "", observed='before: texts "Click to keep going"') == []


# ---------------------------------------------------------------- the write/run/repair loop


def counter():
    app = FakeApp(name="Counter")
    state = {"n": 0}

    def bump(a, action):
        state["n"] += 1
        a.elements[1].label = f"Count {state['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app, state


def loop(app, coder, attempts=3, **kw):
    clock = SimClock()
    return develop(coder, "count to 2", lambda memory: make_world(app, clock=clock, memory=memory), attempts, **kw)


GOOD = fence('def run(w):\n    while not w.has_text("Count 2"):\n        w.click(w.find(text="Add")[0])\n'
             '        w.wait_change(timeout=1)\n    w.done("Count 2")')


def test_a_repair_gets_the_give_up_line_the_texts_that_never_appeared_notes_and_the_screen():
    app, state = counter()
    gives_up = fence('def run(w):\n    w.note("I see " + ", ".join(w.texts()))\n    if not w.has_text("Ready"):\n'
                     '        w.fail("the app is not ready")\n')
    coder = FakeModel([gives_up, gives_up, GOOD])  # "Ready" is not on screen: warned once, it insists
    dev = loop(app, coder)
    assert dev.success and state["n"] == 2 and len(dev.attempts) == 3
    assert ('WARNING, not run yet: nothing your program looks for is on the screen now, in the request or seen so '
            'far: line 3: "Ready"') in coder.prompts[1][1]
    repair = coder.prompts[2][1]
    assert "PROBLEM: your program gave up at line 4 with: the app is not ready" in repair
    assert 'NEVER APPEARED ON SCREEN:\n- "Ready"' in repair and '"Add", "Count 0"' in repair
    assert "ITS NOTES (last):\n- I see Add, Count 0" in repair
    assert 'SCREEN NOW (one element per line: [id] role text="..."' in repair and '[1] Button text="Add"' in repair


def test_the_same_program_returned_is_not_run_again():
    app, state = counter()
    bad = fence('def run(w):\n    w.fail("stuck")\n')
    coder = FakeModel([bad, bad.replace("    ", "  "), bad, GOOD])  # the same again even when asked once more
    dev = loop(app, coder)
    assert dev.success and len(dev.attempts) == 3
    assert dev.attempts[1].result is None and dev.attempts[1].problem == "the same program was returned again"
    assert coder.prompts[2][1].count(SAME_PROGRAM) == 1 and coder.prompts[3][1].count(SAME_PROGRAM) == 1


def test_a_program_looking_only_for_unknown_texts_is_warned_once_then_runs_if_it_insists():
    app, state = counter()
    guess = fence('def run(w):\n    w.click(w.find(text="Increment")[0])\n    w.done("ok")')
    coder = FakeModel([guess, GOOD])
    dev = loop(app, coder)
    assert dev.success and dev.attempts[0].result is None and app.log[:1] == [("click", "Add", None)]
    assert 'WARNING, not run yet: nothing your program looks for' in coder.prompts[1][1]
    assert 'line 2: w.find(text="Increment")' in coder.prompts[1][1]
    app, state = counter()
    coder = FakeModel([guess, guess])  # the same reply again: it runs (and fails on its own)
    dev = loop(app, coder, attempts=2)
    assert dev.attempts[0].result is None and dev.attempts[1].result is not None


def test_a_false_success_is_repaired_when_verify_says_so():
    app, state = counter()
    coder = FakeModel([fence('def run(w):\n    w.click(w.find(text="Add")[0])\n    w.done("all done")'), GOOD])
    dev = loop(app, coder, verify=lambda: None if state["n"] >= 2 else f"the count is {state['n']}")
    assert dev.success and "reported success but the request is not complete: the count is 1" in coder.prompts[1][1]


def test_out_of_attempts_and_model_errors():
    app, _ = counter()
    dev = loop(app, FakeModel([fence('def run(w):\n    w.fail("a")'), fence('def run(w):\n    w.fail("b")')]),
               attempts=2)
    assert not dev.success and len(dev.attempts) == 2 and dev.problem.endswith("with: b")
    dev = loop(app, FakeModel([]))
    assert not dev.success and dev.attempts == [] and "did not answer" in dev.problem
    dev = loop(app, FakeModel(["I can't", GOOD]))
    assert dev.success and dev.attempts[0].problem.startswith("the reply contained no")


# ---------------------------------------------------------------- sims and the probe


def test_the_reference_routines_solve_the_sims():
    clock = SimClock()
    game = TicTacToe(seed=2, clock=clock, delay=0.3)
    assert run_routine(TIC_TAC_TOE_ROUTINE, sim_world(game, clock)).success and game.solved()
    clock = SimClock()
    pages = PaginatedList(seed=5)
    r = run_routine(PAGINATION_ROUTINE.format(target=pages.target), sim_world(pages, clock))
    assert r.success and pages.solved() and pages.page >= 2


def test_sims_judge_from_their_own_state():
    pages = PaginatedList(seed=5)
    pages.press(("row", pages.rows[0]))
    assert not pages.solved() and "instead of" in pages.unsolved()
    game = TicTacToe(seed=1, clock=SimClock(), delay=0.3)
    game.press(("cell", 4))
    assert game.status == "Opponent is thinking" and game.board.count("O") == 0
    assert not game.solved() and "status line says 'Opponent is thinking'" in game.unsolved()


def load_probe():
    path = Path(__file__).resolve().parents[1] / "scripts" / "probe_coder.py"
    spec = importlib.util.spec_from_file_location("probe_coder", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_probe_reports_solved_from_the_sim_not_the_routine():
    probe = load_probe()
    target = PaginatedList(seed=1).target
    liar = fence('def run(w):\n    w.click(w.find(text="Next")[0])\n    w.done("found it")')
    r = probe.probe(FakeModel([liar, fence(PAGINATION_ROUTINE.format(target=target))]), "pagination", 1, 3)
    assert r["solved"] and r["attempts"] == 2 and r["lines"] == 10 and len(r["model_seconds"]) == 2
    r = probe.probe(FakeModel([liar] * 5), "pagination", 1, 3)  # attempts 2 and 3 each ask twice
    assert not r["solved"] and "no row was opened" in r["problem"]
    r = probe.probe(FakeModel([fence(TIC_TAC_TOE_ROUTINE)] * 2), "tictactoe-random", 4, 3)
    assert r["solved"] and r["attempts"] == 1  # "X wins" is a later-state text: the cells are on screen, so it runs


def test_probe_accepts_profiles_and_raw_ollama_tags():
    from wingman.config import Settings, ModelProfile

    probe = load_probe()
    s = Settings()
    s.models = {"big": ModelProfile(name="big", provider="anthropic", model="m", max_tokens=600)}
    assert probe.coder_profile(s, "big").provider == "anthropic" and probe.coder_profile(s, "big").max_tokens == 2048
    tag = probe.coder_profile(s, "qwen3-coder:30b")
    assert (tag.provider, tag.model, tag.json_mode, tag.vision) == ("ollama", "qwen3-coder:30b", False, False)
    assert set(SIM_TASKS) == {"pagination", "tictactoe-random", "tictactoe-medium", "whack", "catch"}
