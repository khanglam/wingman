"""The stable part of a step's prompt (request, lessons, skills, advice) goes to the brain separately and stays
byte-identical from pass to pass while none of it changes, so a model can resume from it (qwen4: first text
5.3 s -> 2.1 s, measured). Each pass logs whether it changed. Fakes only."""

import json

from fakes import FakeApp, ScriptedBrain, live_session, run_until_idle
from wingman.memory import Memory, RunLog
from wingman.skills import Skill, SkillStore


def counter_app():
    app = FakeApp(name="Counter")
    app.add("AXButton", "Add", handler=lambda a, action: setattr(a.elements[1], "label",
                                                                f"Count {int(a.elements[1].label.split()[1]) + 1}"))
    app.add("AXStaticText", "Count 0")
    return app


CLICKS = [[{"action": "click", "element": 1}], [{"action": "key", "keys": "tab"}], [{"action": "click", "element": 1}],
          [{"check": "done", "complete": True}]]


def test_the_stable_part_goes_separately_and_does_not_change_within_a_task(tmp_path):
    app = counter_app()
    store = SkillStore(tmp_path)
    store.save(Skill(name="count_up", kind="macro", app="Counter", request="count up by clicking Add"))
    Memory(tmp_path).add_lessons("Counter", ["Add increases the count"], True)
    sess, brain, logs = live_session(tmp_path, CLICKS, app)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("count to two by clicking Add")

    def change_the_store(n):  # mid-task: a skill's record changes and a lesson arrives; the prompt must not
        if n == 2:
            store.record_run("count_up", True, 3.0)
            Memory(tmp_path).add_lessons("Counter", ["A new lesson"], True)

    brain.on_pass = change_the_store
    run_until_idle(sess)
    stables = [c["stable"] for c in brain.calls]
    assert len(set(stables)) == 1 and "WHAT THE USER ASKED (oldest first):\n- count to two" in stables[0]
    assert "LESSONS FROM EARLIER:\n- (Counter) Add increases the count" in stables[0]
    assert "SKILLS YOU KNOW:\n- count_up(): count up by clicking Add [macro, new]" in stables[0]
    assert "UI ELEMENTS" not in stables[0] and "RECENTLY DONE" not in stables[0]
    passes = [json.loads(l) for l in (tmp_path / "run.jsonl").read_text().splitlines() if '"pass"' in l]
    assert [p["stable_changed"] for p in passes] == [True, False, False, False]


def test_a_correction_changes_the_stable_part_once(tmp_path):
    app = counter_app()
    sess, brain, logs = live_session(tmp_path, CLICKS, app)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("count to two")
    sess.tick(0)
    sess.submit_text("no, count to three")
    run_until_idle(sess)
    passes = [json.loads(l) for l in (tmp_path / "run.jsonl").read_text().splitlines() if '"pass"' in l]
    assert [p["stable_changed"] for p in passes][:3] == [True, True, False]
    assert "- no, count to three" in brain.calls[1]["stable"]


def test_a_brain_without_the_parameter_gets_the_whole_text(tmp_path):
    class OldBrain(ScriptedBrain):
        def stream(self, system, prompt, image, audio, cancel):
            return super().stream(system, prompt, image, audio, cancel)

    app = counter_app()
    sess, _, logs = live_session(tmp_path, [], app)
    old = OldBrain([[{"action": "click", "element": 1}], [{"check": "done", "complete": True}]])
    sess.brain = old
    sess.submit_text("count to one")
    run_until_idle(sess)
    assert old.calls[0]["stable"] == "" and old.calls[0]["prompt"].startswith("WHAT THE USER ASKED")
    assert "UI ELEMENTS" in old.calls[0]["prompt"] and any(l.startswith("✅") for l in logs)
