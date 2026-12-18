"""The live session with skills: fast path, skill and automate lines, routines verified before they are saved,
escalation to a routine, macros learned from runs that worked, lessons, scores, and interruptions."""

import json

from fakes import TIC_TAC_TOE_ROUTINE, FakeApp, FakeModel, TicTacToe, live_session, run_until_idle
from wingman.memory import Memory
from wingman.skills import Skill, SkillStore

COMPLETE = {"check": "the request is done", "complete": True}
NOT_YET = {"check": "not done yet", "complete": False}


def counter_app():
    app = FakeApp(name="Counter")
    count = {"n": 0}

    def bump(a, action):
        count["n"] += 1
        a.elements[1].label = f"Count {count['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app, count


def note_app():
    app = FakeApp(name="Notes")

    def new_note(a, action):
        a.elements[1:] = []
        a.add("AXTextField", "Title")

    app.add("AXButton", "New Note", handler=new_note)
    return app


def count_to(n):
    return f'''```python
def run(w):
    while not w.has_text("Count {n}"):
        w.click(w.find(role="Button", label="Add")[0])
        w.wait_change()
    w.done("the screen shows Count {n}")
```'''


NOTE_MACRO = Skill(name="make_note", kind="macro", description="Create a note with a title", app="Notes",
                   request="make a note titled groceries", params={"title": "groceries"},
                   steps=[{"action": {"kind": "click"},
                           "target": {"role": "AXButton", "label": "New Note", "index": 0}},
                          {"action": {"kind": "type", "text": "{title}"},
                           "target": {"role": "AXTextField", "label": "Title", "index": 0}}])


def scores(tmp_path):
    return Memory(tmp_path).scores()


def test_without_skills_or_models_the_prompt_is_unchanged(tmp_path):
    app, _ = counter_app()
    sess, brain, _ = live_session(tmp_path, [[{"action": "done", "summary": "ok"}]], app, store=False, memory=False)
    sess.submit_text("hi")
    run_until_idle(sess)
    assert "More actions" not in brain.calls[0]["system"] and "SKILLS YOU KNOW" not in brain.calls[0]["prompt"]
    assert not (tmp_path / "scores.jsonl").exists()


def test_changing_the_careful_brain_and_coder_mid_session_applies_them_stoppable(tmp_path):
    """Settings' Careful brain / Coder change (app.apply_roles) once raised ImportError and changed nothing."""
    from wingman import author

    app, _ = counter_app()
    sess, _, _ = live_session(tmp_path, [], app, store=False, memory=False, deliberate=FakeModel([], "old"))
    careful = FakeModel([], "sol")
    sess.skills.set_roles(careful, None, None, None)
    k = sess.skills
    assert isinstance(k.deliberate, author.Interruptible) and k.deliberate.inner is careful  # Stop still ends it
    assert k.coder is k.verifier is k.triager is k.deliberate  # the missing roles fall back to it
    coder = FakeModel([], "coder")
    k.set_roles(careful, coder, None, None)
    assert k.coder.inner is coder and k.triager is k.deliberate


def test_fast_path_runs_a_known_skill_without_asking_the_brain_for_the_actions(tmp_path):
    app = note_app()
    SkillStore(tmp_path).save(NOTE_MACRO)
    sess, brain, logs = live_session(tmp_path, [[COMPLETE]], app)
    sess.submit_text("make a note titled Weekend")
    run_until_idle(sess)
    assert app.log == [("click", "New Note", None), ("type", "Title", "Weekend")]
    assert len(brain.calls) == 1  # only to verify
    assert "ran skill make_note -> finished" in brain.calls[0]["prompt"]
    assert any(l.startswith("✅") for l in logs) and not sess.task_active
    s = SkillStore(tmp_path).get("make_note")
    assert (s.runs, s.successes) == (1, 1)
    [score] = scores(tmp_path)
    assert score["method"] == "macro" and score["skill"] == "make_note" and score["success"] is True
    assert score["models"]["reactive"] == "reactive" and score["passes"] == 1


def test_a_fast_path_skill_that_did_not_finish_the_job_lets_the_brain_carry_on(tmp_path):
    app = note_app()
    SkillStore(tmp_path).save(NOTE_MACRO)
    sess, brain, logs = live_session(tmp_path, [[NOT_YET, {"action": "key", "keys": "cmd+s"}], [COMPLETE]], app)
    sess.submit_text("make a note titled groceries")
    run_until_idle(sess)
    assert app.log[-1] == ("key", None, "cmd+s") and len(brain.calls) == 2
    [score] = scores(tmp_path)
    assert score["method"] == "step" and score["success"] is True and score["skill"] == "make_note"


def test_the_brain_can_call_a_skill(tmp_path):
    app = note_app()
    SkillStore(tmp_path).save(NOTE_MACRO)
    sess, brain, logs = live_session(tmp_path, [
        [NOT_YET, {"action": "skill", "name": "make_note", "args": {"title": "Ideas"}}, {"action": "key", "keys": "tab"}],
        [COMPLETE]], app)
    sess.submit_text("jot down a note called Ideas")
    run_until_idle(sess)
    assert "SKILLS YOU KNOW:\n- make_note(title): Create a note with a title [macro, new]" in brain.calls[0]["prompt"]
    assert '"action": "skill"' in brain.calls[0]["system"]
    assert app.log == [("click", "New Note", None), ("type", "Title", "Ideas")]  # the skill ended the batch
    assert "ran skill make_note -> finished" in brain.calls[1]["prompt"]
    assert SkillStore(tmp_path).get("make_note").successes == 1


def test_an_unknown_skill_is_reported_to_the_brain(tmp_path):
    app, _ = counter_app()
    sess, brain, _ = live_session(tmp_path, [[{"action": "skill", "name": "nope"}],
                                             [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("do it")
    run_until_idle(sess)
    assert "skill nope -> not done: there is no skill with that name" in brain.calls[1]["prompt"]


def test_automate_success_is_verified_then_saved(tmp_path):
    app, count = counter_app()
    coder = FakeModel([count_to(3)], name="coder")
    sess, brain, logs = live_session(tmp_path, [[NOT_YET, {"action": "automate", "goal": "click Add until Count 3"}],
                                                [COMPLETE]], app, coder=coder, triage="routine")
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert count["n"] == 3 and '"action": "automate"' in brain.calls[0]["system"]
    assert "REQUEST: count to three" in coder.prompts[0][1]  # triage said routine: written for the request
    assert "ran a routine -> finished: the screen shows Count 3" in brain.calls[1]["prompt"]
    [skill] = SkillStore(tmp_path).all()
    assert skill.kind == "routine" and skill.name == "count_three" and "Count 3" in skill.code
    assert (skill.runs, skill.successes) == (1, 1)
    [score] = scores(tmp_path)
    assert score["method"] == "routine" and score["success"] and score["models"]["coder"] == "coder"


def test_a_routine_that_raises_is_repaired_and_the_fixed_one_saved(tmp_path):
    app, count = counter_app()
    broken = "```python\ndef run(w):\n    buttons = w.find(role='Button')\n    w.click(buttons[3])\n```"
    coder = FakeModel([broken, count_to(2)])
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count to 2"}], [COMPLETE]], app,
                                     coder=coder, triage="routine")
    sess.submit_text("count to 2")
    run_until_idle(sess)
    assert len(coder.prompts) == 2
    repair = coder.prompts[1][1]
    assert "PROBLEM: IndexError: list index out of range (line 3 of the routine)" in repair
    assert "  2|     buttons = w.find(role='Button')" in repair and 'text="Count 0"' in repair
    assert SkillStore(tmp_path).all()[0].code.count("Count 2") == 2


def test_a_routine_that_claims_success_falsely_gets_one_more_repair(tmp_path):
    app, count = counter_app()
    liar = "```python\ndef run(w):\n    w.click(w.find(text='Add')[0])\n    w.done('all done')\n```"
    coder = FakeModel([liar, count_to(2)])
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count to 2"}],
                                                [{"check": "the count is still 0", "complete": False},
                                                 {"action": "click", "element": 1}],
                                                [COMPLETE]], app, coder=coder, triage="routine")
    sess.submit_text("count to 2")
    run_until_idle(sess)
    assert "reported success but the request is not complete: the count is still 0" in coder.prompts[1][1]
    assert count["n"] == 2  # the brain's click after its check was not run; the repaired routine did the work
    assert "Count 2" in SkillStore(tmp_path).all()[0].code


def test_without_a_triage_verdict_no_routine_is_written_however_many_passes(tmp_path):
    from wingman import author

    app, count = counter_app()
    coder = FakeModel([count_to(4)])

    def judge(system, text):
        if system == author.TRIAGE_SYSTEM:
            raise RuntimeError("triage model down")
        if system == author.VERIFY_SYSTEM:
            return '{"complete": %s, "missing": "the count is not 4"}' % ("true" if count["n"] >= 4 else "false")
        return '{"lessons": []}'

    click = [{"action": "click", "element": 1}]
    sess, brain, logs = live_session(tmp_path, [click, [{"action": "key", "keys": "tab"}], click, click, click,
                                                [COMPLETE]], app, coder=coder, deliberate=FakeModel(judge),
                                     automate_after=2, triage_always=True)
    sess.submit_text("count to four")
    run_until_idle(sess)
    assert count["n"] == 4 and coder.prompts == [] and not any("asking for a routine" in l for l in logs)
    assert scores(tmp_path)[0]["success"] and scores(tmp_path)[0]["method"] == "step"


def test_a_steps_task_going_in_circles_gets_advice_not_a_routine_then_stops_saying_what_it_tried(tmp_path):
    from wingman import author

    app, count = counter_app()
    coder = FakeModel([count_to(5)])

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            return '{"complete": false, "missing": "the count is not 5"}'
        if system == author.RETHINK_SYSTEM:
            return "Press Add once more, then check the count."
        return '{"lessons": []}'

    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}]] * 12, app, coder=coder,
                                     deliberate=FakeModel(judge), rethinks=1)
    sess.submit_text("count to five")
    run_until_idle(sess)
    assert coder.prompts == [] and not any("job for a routine" in l for l in logs)
    assert any("asking for a second opinion" in l for l in logs)
    end = [l for l in logs if l.startswith("🛑")][-1]
    assert "I'm stuck:" in end and "Last tries:" in end and "Also tried: a second opinion." in end
    assert not sess.task_active and scores(tmp_path)[0]["success"] is False


def test_finds_and_looks_that_change_nothing_get_one_second_opinion_then_stop(tmp_path):
    """A run once looped for 41 minutes on thoughts, finds (same text, case changing) and looks, never acting."""
    from wingman import author
    from wingman.live.engine_looks import IDLE_PASSES

    app, count = counter_app()
    asked = []

    def judge(system, text):
        if system == author.RETHINK_SYSTEM:
            asked.append(1)
            return "Click Add."
        return '{"lessons": []}'

    idle = [[NOT_YET, {"action": "find", "text": "Count" if i % 4 else "count"}] if i % 2 else
            [NOT_YET, {"action": "look"}] for i in range(40)]
    sess, brain, logs = live_session(tmp_path, idle, app, deliberate=FakeModel(judge), rethinks=1)
    sess.submit_text("count to five")
    run_until_idle(sess, limit=100)
    assert not sess.task_active and count["n"] == 0 and len(asked) == 1
    assert len(brain.calls) <= 2 * IDLE_PASSES + 1
    end = [l for l in logs if l.startswith("🛑")][-1]
    assert "I'm stuck:" in end and "without an action that changed anything" in end


def test_three_minutes_without_a_successful_action_ends_the_task_but_acting_does_not(tmp_path):
    from wingman.live.engine_looks import IDLE_SECONDS

    app, count = counter_app()
    passes = [[NOT_YET, {"action": "click", "element": 1}], [NOT_YET, {"action": "wait", "seconds": 1}],
              [NOT_YET, {"action": "look"}]]
    sess, brain, logs = live_session(tmp_path, passes, app)
    ticks = iter([0, IDLE_SECONDS - 1, IDLE_SECONDS + 1])
    brain.on_pass = lambda n: sess.clock.sleep(next(ticks, 0))
    sess.submit_text("count to five")
    run_until_idle(sess)
    assert count["n"] == 1 and not sess.task_active
    end = [l for l in logs if l.startswith("🛑")][-1]
    assert "I'm stuck:" in end and len(brain.calls) == 3


def test_without_a_coder_going_in_circles_still_stops(tmp_path):
    app, count = counter_app()
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}]] * 5, app)
    sess.submit_text("count")
    run_until_idle(sess)
    assert count["n"] == 3 and any("repeating the same action" in l for l in logs)
    assert scores(tmp_path)[0]["success"] is False and scores(tmp_path)[0]["method"] == "step"


def test_a_run_that_worked_is_saved_as_a_macro_and_replayed_next_time(tmp_path):
    app = note_app()

    def deliberate_reply(system, text):
        if "really finished" in system:
            return '{"complete": true, "evidence": "the editor shows \\"Untitled draft\\"", "missing": ""}'
        if "reusable skill" in system:
            return '{"reusable": true, "name": "make_note", "description": "Create a note", "params": {"title": "groceries"}}'
        return '{"lessons": [{"fact": 1, "text": "In Notes, “Untitled draft” shows once a note is made"}]}'

    deliberate = FakeModel(deliberate_reply, name="deliberate")
    sess, brain, logs = live_session(tmp_path, [
        [{"action": "click", "element": 1}],
        [{"action": "key", "keys": "left"}, {"action": "type", "text": "groceries", "element": 2}],
        [COMPLETE],
        [COMPLETE]], app, deliberate=deliberate)
    app.handlers["Title"] = None
    sess.submit_text("make a note titled groceries")
    run_until_idle(sess)
    skill = SkillStore(tmp_path).get("make_note")
    assert skill is not None and skill.kind == "macro" and skill.params == {"title": "groceries"}
    assert [s["action"] for s in skill.steps] == [{"kind": "click"}, {"kind": "key", "keys": "left"},
                                                  {"kind": "type", "text": "{title}"}]
    assert skill.steps[2]["target"] == {"role": "AXTextField", "label": "Title", "index": 0}
    # it went straight through: the skill is saved, and no lesson restates what the screen showed
    assert Memory(tmp_path).lesson_store.for_prompt("Notes") == [], logs
    assert any("saved skill make_note(title)" in l for l in logs) and "📝 learned for Notes:" not in logs

    app.log.clear()
    sess.submit_text("make a note titled todo")
    run_until_idle(sess)
    assert len(brain.calls) == 3  # the second time: replayed and confirmed from the screen, no pass at all
    assert app.log == [("click", "New Note", None), ("key", None, "left"), ("type", "Title", "todo")]
    assert any(l.startswith('✅ the editor shows "Untitled draft"') for l in logs)
    assert SkillStore(tmp_path).get("make_note").successes == 1


def test_a_run_with_an_action_that_failed_along_the_way_is_not_saved_as_a_skill(tmp_path):
    app = note_app()

    def broken(a, action):
        raise RuntimeError("the button is broken")

    app.add("AXButton", "Help", handler=broken)

    def deliberate_reply(system, text):
        if "really finished" in system:
            return '{"complete": true, "evidence": "the editor shows the title", "missing": ""}'
        if "reusable skill" in system:
            return '{"reusable": true, "name": "make_note", "description": "Create a note", "params": {"title": "x"}}'
        return '{"lessons": []}'

    sess, brain, logs = live_session(tmp_path, [
        [{"action": "click", "label": "Help"}],
        [{"action": "click", "label": "New Note"}],
        [{"action": "type", "text": "x", "label": "Title"}],
        [COMPLETE]], app, deliberate=FakeModel(deliberate_reply, name="deliberate"))
    sess.submit_text("make a note called x")
    run_until_idle(sess)
    assert app.log[0][:2] == ("click", "Help") and scores(tmp_path)[0]["success"] is True
    assert SkillStore(tmp_path).all() == [] and not any("saved skill" in l for l in logs)


def test_a_replayed_skill_the_result_check_finds_not_done_is_not_offered_again(tmp_path):
    app = note_app()
    SkillStore(tmp_path).save(NOTE_MACRO)

    def deliberate_reply(system, text):
        if "really finished" in system:
            return '{"complete": false, "evidence": "", "missing": "the note has one line, not two"}'
        return '{"lessons": []}'

    sess, brain, logs = live_session(tmp_path, [], app, deliberate=FakeModel(deliberate_reply, name="deliberate"))
    sess.submit_text("make a note titled groceries")
    run_until_idle(sess)
    assert app.log[:2] == [("click", "New Note", None), ("type", "Title", "groceries")]  # replayed once
    store = SkillStore(tmp_path)
    assert not store.get("make_note").enabled and store.exact("make a note titled groceries") is None
    assert any("make_note did not do it" in l for l in logs)


def test_steps_that_changed_nothing_are_not_recorded(tmp_path):
    app = note_app()
    sess, brain, logs = live_session(tmp_path, [
        [{"action": "key", "keys": "tab"}],            # changes nothing: dropped
        [{"action": "click", "element": 1}],
        [{"action": "type", "text": "x", "element": 2}],
        [COMPLETE]], app)
    sess.submit_text("make a note called x")
    run_until_idle(sess)
    skill = SkillStore(tmp_path).all()[0]
    assert skill.name == "make_note_called_x" and [s["action"]["kind"] for s in skill.steps] == ["click", "type"]


def test_a_corrected_or_single_step_task_is_not_learned(tmp_path):
    app = note_app()
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}], [COMPLETE]], app)
    sess.submit_text("new note")
    run_until_idle(sess)
    assert SkillStore(tmp_path).all() == []


def test_a_skill_is_disabled_after_three_verified_failures(tmp_path):
    app = FakeApp(name="Notes")
    app.add("AXButton", "New Note")  # there, but it opens nothing: the macro's second step fails
    SkillStore(tmp_path).save(NOTE_MACRO)
    give_up = [{"action": "done", "summary": "could not", "success": False}]
    sess, brain, logs = live_session(tmp_path, [give_up] * 4, app)
    for _ in range(3):
        sess.submit_text("make a note titled groceries")
        run_until_idle(sess)
    s = SkillStore(tmp_path).get("make_note")
    assert (s.runs, s.fail_streak, s.enabled) == (3, 3, False)
    assert any("disabled" in l for l in logs)
    sess.submit_text("make a note titled groceries")
    run_until_idle(sess)
    assert sum(r.startswith("ran skill") for r in sess.recent) == 3  # not run a fourth time
    assert "SKILLS YOU KNOW" not in brain.calls[3]["prompt"]


def test_speaking_halts_a_running_routine_without_a_repair(tmp_path):
    app, count = counter_app()
    forever = "```python\ndef run(w):\n    while True:\n        w.click(w.find(label='Add')[0])\n        w.wait(0.2)\n```"
    coder = FakeModel([forever, count_to(1)])
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count forever"}]], app, coder=coder,
                                     triage="routine")

    def barge_in(a):
        if count["n"] == 5:
            sess.on_speech_start()

    app.on_observe = barge_in
    sess.submit_text("keep counting")
    sess.tick(0)
    assert count["n"] == 5 and len(coder.prompts) == 1
    assert sess.recent[-1] == "ran a routine -> stopped: interrupted"


def test_the_stop_button_ends_a_running_skill_and_the_task(tmp_path):
    app, count = counter_app()
    forever = "```python\ndef run(w):\n    while True:\n        w.click(w.find(label='Add')[0])\n```"
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count"}]], app,
                                     coder=FakeModel([forever]), triage="routine")
    app.on_observe = lambda a: count["n"] == 3 and sess.stop_task()
    sess.submit_text("count")
    run_until_idle(sess)
    sess.tick(0)  # the session loop sees Esc Esc / stop on its next turn
    assert count["n"] == 3 and not sess.task_active and any("you pressed Stop" in l for l in logs)
    assert scores(tmp_path)[0]["success"] is False


def test_tic_tac_toe_end_to_end(tmp_path):
    game = TicTacToe(seed=7)
    request = "In Google Chrome I already have the game opened, play tic tac toe against the bot until you can beat it"
    # "X wins" is not on the screen before the first game: warned once, the coder insists with the same program
    coder = FakeModel([f"Here is the program:\n```python\n{TIC_TAC_TOE_ROUTINE}\n```"] * 2, name="coder")
    sess, brain, logs = live_session(tmp_path, [
        [{"check": "an empty board, my turn", "complete": False}, {"action": "automate", "goal": request}],
        [{"check": "the page says X wins", "complete": True}],
    ], game, coder=coder, triage="routine")
    sess.submit_text(request)
    run_until_idle(sess)
    assert game.x_wins == 1 and game.status == "X wins"
    assert any(l.startswith("✅") and "X wins" in l for l in logs) and not sess.task_active
    [skill] = SkillStore(tmp_path).all()
    assert skill.kind == "routine" and skill.app == "Google Chrome" and skill.successes == 1
    [score] = scores(tmp_path)
    assert score["method"] == "routine" and score["success"] and score["skill"] == skill.name
    assert json.loads((tmp_path / "scores.jsonl").read_text())["request"] == request


SIGN_IN = """```python
def run(w):
    w.click(w.find(role="CheckBox")[0])
    w.click(w.find(role="Button", label="Next")[0])
    w.done("signed in")
```"""


def _sign_in_session(tmp_path, kind, steps, app):
    from wingman.routines import extract_code

    SkillStore(tmp_path).save(Skill(name="sign_in", kind=kind, description="Sign in to the forum", app="Notes",
                                    request="sign in to the forum", steps=steps if kind == "macro" else [],
                                    code=extract_code(SIGN_IN) if kind == "routine" else ""))
    sess, brain, logs = live_session(tmp_path, [[COMPLETE]] * 3, app)
    ended = []
    finish = sess.skills.finish
    sess.skills.finish = lambda ok, message: ended.append(message) or finish(ok, message)
    return sess, brain, ended


def test_a_replayed_script_whose_step_meets_a_human_check_stops_there_and_the_task_ends_once(tmp_path):
    """The runner refuses the check and ends the task; the rest of the script must not run on an ended task, and
    nothing is counted against a new one."""
    app = FakeApp(name="Notes")
    app.add("AXCheckBox", "I'm not a robot")
    app.add("AXButton", "Next")
    sess, brain, ended = _sign_in_session(tmp_path, "routine", [], app)
    sess.submit_text("sign in to the forum")
    run_until_idle(sess)
    assert app.log == [] and brain.calls == [] and not sess.task_active
    assert len(ended) == 1 and "human-verification" in ended[0]
    assert sess.skills.task is None


def test_a_replayed_macro_stops_at_the_next_step_once_its_task_has_ended(tmp_path):
    """A macro's step that went through, during which the task ended (here the runner's human-check ending, as when
    a check is met): the World halts before the next step, so nothing more of it runs on the ended task. (A macro
    step the runner refuses stops the macro by itself, so it would not show this.)"""
    from wingman.runner import HUMAN_CHECK

    app = FakeApp(name="Notes")
    holder = {}
    app.add("AXButton", "Continue", handler=lambda a, action: holder["sess"].runner.stop(
        HUMAN_CHECK.format(what="a human-verification check")))
    app.add("AXButton", "Next")
    steps = [{"action": {"kind": "click"}, "target": {"role": "AXButton", "label": "Continue", "index": 0}},
             {"action": {"kind": "click"}, "target": {"role": "AXButton", "label": "Next", "index": 0}}]
    sess, brain, ended = _sign_in_session(tmp_path, "macro", steps, app)
    holder["sess"] = sess
    sess.submit_text("sign in to the forum")
    run_until_idle(sess)
    assert app.log == [("click", "Continue", None)] and brain.calls == [] and not sess.task_active
    assert len(ended) == 1 and "human-verification" in ended[0]
    assert sess.skills.task is None
