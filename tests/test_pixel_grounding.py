"""Colours by name, the pixel equivalent of text grounding (what each search found, what was really there, and a
"finished" run that never saw what it searched for is not a success), the verifier told what a program actually
did, and macros that bake in values replayed only for their own request. Fakes only."""

import time

import numpy as np
import pytest

from fakes import FakeApp, FakeModel, live_session, make_world, run_until_idle
from wingman import author
from wingman.develop import develop
from wingman.pixels import WindowFrame
from wingman.routines import API_DOC, run_routine
from wingman.sims import Catch, SimClock
from wingman.world import PixelGrid


def grid():
    """A dark 480x360 pt canvas at 2x: red as the built-in display used to show it, green the same way."""
    rgb = np.full((720, 960, 3), (20, 20, 30), dtype=np.uint8)
    rgb[100:140, 200:240] = (234, 51, 35)    # (100..120, 50..70) pt
    rgb[680:700, 380:580] = (117, 251, 76)   # paddle (190..290, 340..350) pt
    return PixelGrid(0.0, 0.0, 2.0, rgb, scale=2.0)


# ---------------------------------------------------------------- 1. colours by name


def test_colours_by_name_find_off_primary_shades():
    g = grid()
    assert g.box("red") == (100.0, 50.0, 20.0, 20.0)
    assert g.centroid("green") == (240.0, 345.0)
    assert g.box("blue") is None and g.count("black") > 0 and g.count("Gray") == 0
    assert g.box(["green", (234, 51, 35)]) == (100.0, 50.0, 190.0, 300.0)  # a name and an exact colour in one scan
    assert g.box((255, 0, 0), tol=10) is None  # exact colours stay exact
    with pytest.raises(ValueError, match="unknown colour 'teal'"):
        g.box("teal")
    assert 'grid.box("red")' in API_DOC and "any shade counts" in API_DOC


def test_a_named_search_takes_milliseconds():
    g = grid()
    g.box("red")  # the colour table is made once per process
    started = time.perf_counter()
    for _ in range(10):
        grid().box("green")
    assert (time.perf_counter() - started) / 10 < 0.02


# ---------------------------------------------------------------- 2. pixel grounding


class Canvas:
    """A pixel source showing the grid above as a window."""

    def window(self, pid):
        return (0.0, 0.0, 480.0, 360.0)

    def grab(self, pid, region=None):
        return WindowFrame(grid()._rgb, 0.0, 0.0, 480.0, 360.0, 0.0)


def canvas_world(clock=None):
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXImage", "Catch playfield")
    w = make_world(app, clock=clock or SimClock())
    w._pixels = Canvas()
    return w


LOOKS_FOR_BLUE = ('```python\ndef run(w):\n    w.click(w.find(text="Catch playfield")[0])\n'
                  '    for i in range(30):\n        g = w.pixels(0, 0, 480, 360)\n'
                  '        g.centroid("blue")\n        g.box("red")\n        w.wait(0.03)\n'
                  '    w.done("played")\n```')


def test_the_world_reports_what_each_search_found_and_what_was_there():
    w = canvas_world()
    run_routine(author.extract_code(LOOKS_FOR_BLUE), w)
    report = w.pixel_report()
    # what WAS there leads, then what each search found
    assert report.startswith("YOUR PIXEL SEARCHES: the regions you captured showed black 9")
    assert report.endswith('; "blue" matched 0 of 30 times; "red" matched 30 of 30 times') and "red " in report
    assert w.blind_searches(20) == ['"blue"']


def test_a_finished_run_that_never_saw_its_colour_is_repaired_before_the_verifier_is_asked():
    asked = []
    clock = SimClock()
    coder = FakeModel([LOOKS_FOR_BLUE, '```python\ndef run(w):\n    w.fail("x")\n```'])
    dev = develop(coder, "play catch", lambda memory: canvas_world(clock), 2, verify=lambda: asked.append(1))
    assert asked == [] and not dev.success
    repair = coder.prompts[1][1]
    assert 'your program reported success, but it never saw "blue" (30 searches): it could not have been steering' \
        in repair
    assert 'YOUR PIXEL SEARCHES: the regions you captured showed ' in repair
    assert '"blue" matched 0 of 30 times' in repair


def test_practice_trials_get_the_pixel_facts_and_a_blind_run_does_not_count(tmp_path):
    from wingman.skills import Skill

    sim = Catch(1, SimClock(), balls=2)
    sess, _, _ = live_session(tmp_path, [], sim, coder=FakeModel([]))
    sim.clock = sess.clock
    sess.pixels = sim
    sess.aim()
    blind = ('def run(w):\n    w.click(w.find(text="Start")[0])\n    pf = w.find(text="Catch playfield")[0]\n'
             '    for i in range(40):\n        w.pixels(pf.x - pf.w / 2, pf.y - pf.h / 2, pf.w, pf.h).box("blue")\n'
             '        w.wait(0.05)\n    w.done("played")\n')
    t = sess.skills.trial(Skill(name="x", kind="routine", request=sim.request, code=blind))
    assert not t.verified and 'never saw "blue"' in t.summary
    assert 'YOUR PIXEL SEARCHES: the regions you captured showed ' in t.facts
    assert '"blue" matched 0 of 40 times' in t.facts and "LOOP RATE" in t.facts


# ---------------------------------------------------------------- 3. the verifier hears what the program did


def test_the_verifier_is_told_what_the_program_actually_did():
    app = FakeApp(name="Notes")
    app.add("AXButton", "Start")
    app.add("AXTextField", "Name")
    w = make_world(app)
    w.click(w.find(text="Start")[0])
    w.type("Ada", w.find(text="Name")[0])
    w.key("left")
    assert w.activity_line() == "the program pressed 1 keys, clicked 1 times and typed 3 characters"
    judge = FakeModel(['{"complete": false, "missing": "it never pressed a key"}'])
    author.verify_completion(judge, "play catch with the arrow keys", "[1] Button text=\"Play again\"", [],
                             "the game ended", "Chrome", "the program pressed 0 keys, clicked 1 times and typed 0 "
                                                         "characters")
    system, prompt = judge.prompts[0]
    assert "WHAT THE PROGRAM DID: the program pressed 0 keys" in prompt
    assert "pressing keys, clicking or" in system and "shows none of that, answer false" in system


def test_a_routine_written_in_a_task_is_verified_with_its_activity(tmp_path):
    seen = []

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            seen.append(text)
            return '{"complete": true, "evidence": "Count 1"}'
        return '{"lessons": []}'

    app = FakeApp(name="Counter")
    app.add("AXButton", "Add", handler=lambda a, action: setattr(a.elements[1], "label", "Count 1"))
    app.add("AXStaticText", "Count 0")
    coder = FakeModel(['```python\ndef run(w):\n    w.click(w.find(text="Add")[0])\n    w.done("Count 1")\n```'])
    sess, _, _ = live_session(tmp_path, [[{"action": "automate", "goal": "add one"}]], app, coder=coder,
                              deliberate=FakeModel(judge), triage="routine")
    sess.submit_text("add one")
    run_until_idle(sess)
    assert any("WHAT THE PROGRAM DID: the program pressed 0 keys, clicked 1 times and typed 0 characters" in t
               for t in seen)


# ---------------------------------------------------------------- 4. macros that bake in values


def test_a_calculator_macro_without_parameters_is_kept_for_its_own_request_only(tmp_path):
    from test_batch import clicks
    from test_native_apps import Calculator

    def deliberate(system, text):
        if system == author.GENERALIZE_SYSTEM:
            return '{"reusable": true, "name": "multiply_calculator", "description": "Multiply", "params": {}}'
        if system == author.VERIFY_SYSTEM:
            return '{"complete": true, "evidence": "the display shows 867"}'
        return '{"lessons": []}'

    app = Calculator()
    request = "In Calculator, work out 51 times 17"
    sess, _, logs = live_session(tmp_path, [clicks("5", "1", "Multiply", "1", "7", "Equals"),
                                            [{"check": "the display shows 867", "complete": True}]], app,
                                 deliberate=FakeModel(deliberate))
    sess.submit_text(request)
    run_until_idle(sess)
    store = sess.skills.skills
    [skill] = store.all()
    assert skill.exact_only and skill.name == "work_out_51_times_17" and len(skill.steps) == 6
    assert any("only for this exact request" in line for line in logs)
    assert store.exact(request, "Calculator")[0].name == skill.name  # the same request: instant on the fast path
    assert store.exact("In Calculator, work out 12 times 9", "Calculator") is None
    assert store.for_prompt("In Calculator, work out 12 times 9", "Calculator", off_machine=False) == []  # never offered elsewhere
    sess.skills.begin("In Calculator, work out 12 times 9", False)
    assert sess.skills.run_skill(skill.name, {}) == 1
    assert "it only repeats the exact request it was learned from" in sess.recent[-1]
