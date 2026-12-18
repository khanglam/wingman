"""A skill written from something kept local (a lesson from what you typed while showing it) is kept local: saved
with Skill.local, never shown, repaired or practised by a model off this Mac, and its program's own words stay out of
prompts that may leave it. Fakes only."""

import json

import pytest

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman.config import ModelProfile
from wingman.memory import Memory
from wingman.practice import practice
from wingman.skills import Skill, SkillRunResult, SkillStore
from wingman.live.skill_driver import said_by

COUNT_TO_2 = 'def run(w):\n    while not w.has_text("Count 2"):\n        w.click(w.find(text="Add")[0])\n' \
             '        w.wait_change(timeout=1)\n    w.done("Count 2")\n'
SECRET = "the order number is 4711"
COMPLETE = {"check": "it shows Count 2", "complete": True}


def off_this_mac(model):
    model.profile = ModelProfile(name=model.profile.name, provider="anthropic", model="claude-opus-5-5")
    return model


def counter_app():
    app = FakeApp(name="Counter")
    count = {"n": 0}

    def bump(a, action):
        count["n"] += 1
        a.elements[1].label = f"Count {count['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app


def told_locally(home):
    Memory(home).lesson_store.tell("Counter", "", f"In Counter, {SECRET}", "typed while showing", local=True)


def test_the_flag_is_kept_and_old_files_read_as_not_local(tmp_path):
    store = SkillStore(tmp_path)
    store.save(Skill(name="mine", kind="routine", code="def run(w):\n    pass\n", local=True))
    assert store.get("mine").local is True
    old = json.loads((tmp_path / "skills" / "mine.json").read_text())
    del old["local"]
    (tmp_path / "skills" / "old.json").write_text(json.dumps({**old, "name": "old"}))
    assert store.get("old").local is False
    store.rewrite("mine", "def run(w):\n    w.done('x')\n")  # a repair of a local skill stays local
    assert store.get("mine").local is True


def test_a_model_off_this_mac_is_never_offered_a_local_skill(tmp_path):
    store = SkillStore(tmp_path)
    store.save(Skill(name="send_form", kind="macro", app="Chrome", request="send the form", local=True))
    store.save(Skill(name="send_mail", kind="macro", app="Chrome", request="send the form by mail"))
    assert [l.split("(")[0] for l in store.for_prompt("send the form", "Chrome", off_machine=True)] == ["send_mail"]
    assert len(store.for_prompt("send the form", "Chrome", off_machine=False)) == 2


def test_a_routine_a_coder_on_this_mac_wrote_from_a_local_lesson_is_saved_local(tmp_path):
    told_locally(tmp_path)
    coder = FakeModel([f"```python\n{COUNT_TO_2}```"], name="coder")  # a local Ollama: on this Mac
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count to 2"}], [COMPLETE]],
                                     counter_app(), coder=coder, triage="routine")
    sess.submit_text("count to two")
    run_until_idle(sess)
    assert SECRET in coder.prompts[0][1]
    [skill] = SkillStore(tmp_path).all()
    assert skill.kind == "routine" and skill.local is True


def test_a_coder_off_this_mac_never_gets_the_local_lesson_so_its_routine_is_not_local(tmp_path):
    from wingman import author

    told_locally(tmp_path)
    coder = off_this_mac(FakeModel([f"```python\n{COUNT_TO_2}```"], name="coder"))
    verifier = FakeModel(lambda system, text: '{"complete": true, "evidence": "Count 2"}'
                         if system == author.VERIFY_SYSTEM else '{"lessons": []}', name="verifier")
    # straight to the routine and verified from the screen: no step pass, which would see the local lesson (and
    # anything a run's prompts were told that is kept local makes what it saves local too)
    sess, brain, logs = live_session(tmp_path, [], counter_app(), coder=coder, deliberate=verifier,
                                     triage="routine", triage_always=True)
    sess.submit_text("count to two")
    run_until_idle(sess)
    assert SECRET not in coder.prompts[0][1]
    [skill] = SkillStore(tmp_path).all()
    assert skill.local is False


def test_a_local_skill_that_fails_is_not_repaired_by_a_coder_off_this_mac_and_its_words_stay_out(tmp_path):
    gives_up = f'def run(w):\n    w.click(w.find(text="Add")[0])\n    w.fail("{SECRET}")\n'
    SkillStore(tmp_path).save(Skill(name="count_two", kind="routine", app="Counter", request="count to two",
                                    code=gives_up, local=True))
    coder = off_this_mac(FakeModel([f"```python\n{COUNT_TO_2}```"], name="coder"))
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "x", "success": False}]],
                                     counter_app(), coder=coder)
    sess.submit_text("count to two")  # its own request: replayed at once, a task that may repair it
    run_until_idle(sess)
    assert coder.prompts == []
    assert any("not repairing count_two: it is kept on this Mac, and the coder is not" in l for l in logs)
    assert "ran skill count_two -> failed (gave up)" in brain.calls[0]["prompt"]
    assert SECRET not in brain.calls[0]["prompt"]


def test_how_a_local_skill_ended_is_told_without_its_programs_words():
    failed = SkillRunResult(False, reason=f"your program gave up with: {SECRET}", ended="gave up")
    assert said_by(Skill(name="s", kind="routine", local=True), failed) == "failed (gave up)"
    assert SECRET in said_by(Skill(name="s", kind="routine"), failed)


def test_a_local_skill_is_not_practised_by_a_coder_off_this_mac(tmp_path):
    SkillStore(tmp_path).save(Skill(name="mine", kind="routine", code=COUNT_TO_2, local=True))
    with pytest.raises(ValueError, match="kept on this Mac, and the coder is not"):
        practice(SkillStore(tmp_path), "mine", lambda s: None, off_this_mac(FakeModel([])), log=lambda *_: None)


def test_a_macro_from_a_local_run_is_kept_local_and_its_steps_never_reach_a_deliberate_model_off_this_mac(tmp_path):
    deliberate = off_this_mac(FakeModel([], name="deliberate"))
    sess, brain, logs = live_session(tmp_path, [], counter_app(), deliberate=deliberate)
    steps = [{"action": {"kind": "type", "text": SECRET}, "target": {"role": "AXTextField", "label": "Order"}}]
    sess.skills.save_macro("enter the order", "Counter", steps, "Counter", "", local=True)
    assert deliberate.prompts == []
    [skill] = SkillStore(tmp_path).all()
    assert skill.kind == "macro" and skill.local is True


def test_a_step_brain_off_this_mac_is_not_told_a_local_skill_and_no_local_failure(tmp_path):
    SkillStore(tmp_path).save(Skill(name="count_up", kind="routine", app="Counter", request="count up with add",
                                    description="Clicks Add", code=COUNT_TO_2, local=True))
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "x", "success": False}]],
                                     counter_app())
    brain.profile = ModelProfile(name="cloud brain", provider="anthropic", model="claude-opus-5-5")
    sess.submit_text("count up by pressing add")
    run_until_idle(sess)
    assert "count_up" not in brain.calls[0]["prompt"]
    task = sess.skills._task()
    task.local, task.routine_problem = True, f"your program gave up with: {SECRET}"
    assert sess.skills._problem_for(brain) == "" and SECRET in sess.skills._problem_for(FakeModel([]))
