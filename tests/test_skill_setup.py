"""A saved skill replays only on its subject. Before it runs, what it looks for (recorded when it was learned, else
read off its program) is searched for on the window in front, with no model call: found, or the window it was
learned in, and it replays at once; none of it there, and the setup it was learned with (else triage's) runs first in
a new tab, is verified, the task re-targets, and only then does the skill replay. A setup that fails stops with no
replay and no coder call. Skill files from before these fields load and behave the same way. Fakes only."""

import json

from fakes import FakeModel, run_until_idle
from test_setup_first import REQUEST, SETUP, USER_PAGE, Browser, events, judge, session
from wingman import author, grounding
from wingman.skills import Skill, SkillStore

CODE = ('def run(w):\n    while not w.has_text("Count 3"):\n'
        '        w.click(w.find(role="Button", text="Add")[0])\n        w.wait_change(timeout=1)\n'
        '    w.done("Count 3")\n')
NEEDS = [{"text": "Add", "role": "Button"}]
OPEN_COUNTER = [[{"action": "open_url", "url": "https://example.com/counter"}],
                [{"check": "the counter is open", "complete": True}]]


def saved(tmp_path, **fields):
    skill = Skill(name="count_to_3", kind="routine", description=REQUEST, app="Google Chrome", request=REQUEST,
                  code=CODE, **{"site": "", **fields})  # learned on a page with no address to read: all of Chrome
    return SkillStore(tmp_path).save(skill)


def systems(model):
    """The calls made for the task (the lessons written after it ends are left out)."""
    return [s for s, _ in model.prompts if s != author.PHRASE_SYSTEM]


def test_on_screen_it_replays_at_once_with_no_model_call_before_it(tmp_path):
    saved(tmp_path, needs=NEEDS, setup=SETUP)
    browser = Browser(counter_open=True)
    deliberate = judge({"kind": "routine"}, verdicts=[(True, "it says Count 3", "")])
    coder = FakeModel([])
    sess, brain, logs = session(tmp_path, browser, [], deliberate, coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert browser.count == 3 and brain.calls == [] and coder.prompts == []
    assert systems(deliberate) == [author.VERIFY_SYSTEM]  # only the check after it ran: no triage before it
    [ready] = [e for e in events(tmp_path) if e["event"] == "skill_ready"]
    assert ready["ready"] is True and ready["by"] == "what it looks for" and ready["found"] == ["Add"]
    assert "🧰 count_to_3: its subject is on screen (what it looks for: Add)" in logs
    assert not any(e["event"] == "setup" for e in events(tmp_path))


def test_the_window_it_was_learned_in_is_enough(tmp_path):
    saved(tmp_path, needs=[{"text": "Restart", "role": "Button"}], window="Counter - Google Chrome")
    browser = Browser(counter_open=True)
    deliberate = judge({"kind": "routine"}, verdicts=[(True, "it says Count 3", "")])
    sess, brain, logs = session(tmp_path, browser, [], deliberate, FakeModel([]))
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert browser.count == 3 and systems(deliberate) == [author.VERIFY_SYSTEM]
    [ready] = [e for e in events(tmp_path) if e["event"] == "skill_ready"]
    assert ready["by"] == "the window it was learned in"


def test_not_on_screen_it_sets_up_with_its_recorded_goal_then_retargets_and_replays(tmp_path):
    saved(tmp_path, needs=NEEDS, setup=SETUP, window="Counter - Google Chrome")
    browser = Browser()  # the user's Reddit tab is in front
    deliberate = judge({"kind": "routine"}, verdicts=[(True, "a counter page is open in a new tab", ""),
                                                      (True, "it says Count 3", "")])
    coder = FakeModel([])
    sess, brain, logs = session(tmp_path, browser, OPEN_COUNTER, deliberate, coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)

    assert author.TRIAGE_SYSTEM not in systems(deliberate)  # the recorded setup goal: no triage needed
    assert f"SET UP FIRST, only this: {SETUP}." in brain.calls[0]["prompt"]
    assert browser.count == 3 and coder.prompts == [] and not browser.on_user_page()
    assert browser.tabs[0][0] == USER_PAGE
    assert '🧰 count_to_3: its subject is not on screen (none of what it looks for is there; looked for "Add")' in logs
    assert any(l.startswith("✅ it says Count 3") for l in logs)
    kinds = [(e["event"], e.get("stage") or e.get("title")) for e in events(tmp_path)
             if e["event"] in ("skill_ready", "setup", "target", "routine_attempt")]
    counter = ("target", "Counter - Google Chrome")
    assert kinds == [("target", USER_PAGE), ("skill_ready", None), ("setup", "start"), counter, ("setup", "done"),
                     counter]
    [ready] = [e for e in events(tmp_path) if e["event"] == "skill_ready"]
    assert ready["ready"] is False and ready["setup"] == SETUP and ready["looked_for"] == ["Add"]
    s = SkillStore(tmp_path).get("count_to_3")
    assert (s.runs, s.successes) == (1, 1)


def test_without_a_recorded_setup_triage_gives_one(tmp_path):
    saved(tmp_path, needs=NEEDS)
    browser = Browser()
    deliberate = judge({"kind": "routine", "reason": "a loop", "ready": False, "setup": SETUP},
                       verdicts=[(True, "a counter page is open", ""), (True, "it says Count 3", "")])
    sess, brain, logs = session(tmp_path, browser, OPEN_COUNTER, deliberate, FakeModel([]))
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert systems(deliberate).count(author.TRIAGE_SYSTEM) == 1
    assert browser.count == 3 and not browser.on_user_page()
    s = SkillStore(tmp_path).get("count_to_3")
    assert s.setup == SETUP and s.window == "Counter - Google Chrome"  # kept for next time, after a verified run


def test_a_failed_setup_stops_with_no_replay_and_no_coder_call(tmp_path):
    saved(tmp_path, needs=NEEDS, setup=SETUP)
    browser = Browser()
    coder = FakeModel([])
    sess, brain, logs = session(tmp_path, browser, [[{"action": "done", "summary": "no such page", "success": False}]],
                                judge({"kind": "routine"}), coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert browser.count == 0 and coder.prompts == [] and not sess.task_active and not browser.on_user_page()
    assert not any(r.startswith("ran skill") for r in sess.recent)
    assert f"🧰 setup not done, so the skill count_to_3 was not run: {SETUP}" in logs
    [failed] = [e for e in events(tmp_path) if e["event"] == "setup" and e["stage"] == "failed"]
    assert failed["skill"] == "count_to_3"
    assert SkillStore(tmp_path).get("count_to_3").runs == 0  # not run, so not counted


def test_a_setup_the_verifier_keeps_rejecting_says_the_skill_was_not_run(tmp_path):
    saved(tmp_path, needs=NEEDS, setup=SETUP)
    browser = Browser()
    deliberate = judge({"kind": "routine"}, verdicts=[(False, "", "no counter page is open")] * 10)
    coder = FakeModel([])
    claim = [{"check": "it is open", "complete": True}]
    sess, brain, logs = session(tmp_path, browser, [claim] * 8, deliberate, coder, rethinks=1)
    sess.submit_text(REQUEST)
    run_until_idle(sess, limit=100)
    assert coder.prompts == [] and browser.count == 0 and not sess.task_active
    assert any(l.startswith(f"🛑 I could not get it on screen first ({SETUP}), so I did not run the skill count_to_3.")
               for l in logs)


def test_not_on_screen_and_no_setup_goal_stops_without_running_it(tmp_path):
    saved(tmp_path, needs=NEEDS)
    browser = Browser()
    deliberate = judge({"kind": "routine", "reason": "a loop", "ready": False, "setup": ""})
    sess, brain, logs = session(tmp_path, browser, [], deliberate, FakeModel([]))
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert brain.calls == [] and not browser.log and not sess.task_active
    assert any(l.startswith("🛑 What this request works on is not on screen") and
               l.endswith("so I did not run the skill count_to_3.") for l in logs)


def old_file(tmp_path):
    """A skill file written before needs / window / setup were recorded."""
    (tmp_path / "skills").mkdir(parents=True, exist_ok=True)
    data = {"name": "count_to_3", "kind": "routine", "description": REQUEST, "app": "Google Chrome",
            "request": REQUEST, "params": {}, "code": CODE, "steps": [], "memory": {}, "history": [], "scores": [],
            "exact_only": False, "runs": 2, "successes": 2, "fail_streak": 0, "total_seconds": 10.0, "version": 1,
            "created": 1.0, "updated": 1.0}
    (tmp_path / "skills" / "count_to_3.json").write_text(json.dumps(data))


def test_an_old_skill_file_loads_and_replays_at_once_from_what_its_program_looks_for(tmp_path):
    old_file(tmp_path)
    s = SkillStore(tmp_path).get("count_to_3")
    assert s.needs is None and s.window == "" and s.setup == "" and s.targets == NEEDS and s.site is None
    assert not s.fits("Google Chrome", "", True)  # no site recorded: kept off browser pages until it is known
    SkillStore(tmp_path).remember("count_to_3", site="")  # as backfill_sites or a verified run records it
    browser = Browser(counter_open=True)
    deliberate = judge({"kind": "routine"}, verdicts=[(True, "it says Count 3", "")])
    sess, brain, logs = session(tmp_path, browser, [], deliberate, FakeModel([]))
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert browser.count == 3 and systems(deliberate) == [author.VERIFY_SYSTEM]


def test_an_old_skill_file_off_its_page_is_set_up_first(tmp_path):
    old_file(tmp_path)
    SkillStore(tmp_path).remember("count_to_3", site="")
    browser = Browser()
    deliberate = judge({"kind": "routine", "reason": "a loop", "ready": False, "setup": SETUP},
                       verdicts=[(True, "a counter page is open", ""), (True, "it says Count 3", "")])
    sess, brain, logs = session(tmp_path, browser, OPEN_COUNTER, deliberate, FakeModel([]))
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert browser.count == 3 and not browser.on_user_page()


def test_a_skill_with_nothing_to_look_for_falls_back_to_triage(tmp_path):
    saved(tmp_path, needs=[])  # recorded, but its program looks for nothing by text
    browser = Browser(counter_open=True)
    deliberate = judge({"kind": "routine", "reason": "a loop", "ready": True, "setup": ""},
                       verdicts=[(True, "it says Count 3", "")])
    sess, brain, logs = session(tmp_path, browser, [], deliberate, FakeModel([]))
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert systems(deliberate) == [author.TRIAGE_SYSTEM, author.VERIFY_SYSTEM] and browser.count == 3
    [ready] = [e for e in events(tmp_path) if e["event"] == "skill_ready"]
    assert ready["by"] == "triage"


def test_a_routine_learned_after_a_setup_records_what_it_needs(tmp_path):
    browser = Browser()
    deliberate = judge({"kind": "routine", "reason": "a loop", "ready": False, "setup": SETUP},
                       verdicts=[(True, "a counter page is open in a new tab", ""), (True, "it says Count 3", "")])
    coder = FakeModel([f"```python\n{CODE}```"])
    sess, brain, logs = session(tmp_path, browser, OPEN_COUNTER, deliberate, coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    [skill] = SkillStore(tmp_path).all()
    assert skill.needs == NEEDS and skill.setup == SETUP and skill.window == "Counter - Google Chrome"


def test_what_it_looks_for_is_matched_as_whole_words_on_its_role():
    assert grounding.shows({"text": "X", "role": ""}, "AXButton", ["X"])
    assert not grounding.shows({"text": "X", "role": ""}, "AXStaticText", ["Next"])
    assert not grounding.shows({"text": "New game", "role": "Button"}, "AXStaticText", ["New game"])
    assert grounding.shows({"text": "new game", "role": "Button"}, "AXButton", ["New game!"])
    assert grounding.find_targets(CODE) == NEEDS


def test_a_macro_off_its_screen_with_no_setup_is_not_replayed_and_the_brain_steps(tmp_path):
    from fakes import FakeApp, live_session
    from test_live_skills import NOTE_MACRO

    SkillStore(tmp_path).save(NOTE_MACRO)
    app = FakeApp(name="Notes")
    app.add("AXButton", "Something else")
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "no notes here", "success": False}]],
                                     app)
    sess.submit_text("make a note titled groceries")
    run_until_idle(sess)
    assert app.log == [] and len(brain.calls) == 1  # not replayed blind: the brain looked instead
    assert not any(r.startswith("ran skill") for r in sess.recent)
    assert "   (not replaying make_note; working on it step by step)" in logs
