"""A saved routine that fails is repaired, not only counted; and in a browser the brain sees the page and the basic
controls, not your bookmarks and extensions. Fakes only."""

import json

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import author
from wingman.actions import Action
from wingman.live.protocol import Look, live_system_prompt, parse_line
from wingman.perception import Element, Geometry, Observation, trim_browser_chrome
from wingman.runner import ActionRunner
from wingman.skills import Skill, SkillStore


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
    return app, count


GIVES_UP = 'def run(w):\n    w.click(w.find(text="Add")[0])\n    w.fail("our clicks stopped registering")\n'
COUNT_TO_3 = 'def run(w):\n    while not w.has_text("Count 3"):\n        w.click(w.find(text="Add")[0])\n' \
             '        w.wait_change(timeout=1)\n    w.done("Count 3")\n'


def save_counter_skill(tmp_path, code=GIVES_UP):
    SkillStore(tmp_path).save(Skill(name="count_three", kind="routine", app="Counter", request="count to three",
                                    description="click Add until it shows Count 3", code=code))


def judge(verdicts):
    verdicts = list(verdicts)

    def reply(system, text):
        if system == author.VERIFY_SYSTEM:
            ok, evidence, missing = verdicts.pop(0) if verdicts else (True, "done", "")
            return json.dumps({"complete": ok, "evidence": evidence, "missing": missing})
        return '{"lessons": []}'

    return FakeModel(reply, name="deliberate")


# ---------------------------------------------------------------- repairing saved routines


def test_a_saved_routine_that_gives_up_is_repaired_verified_and_saved_as_a_new_version(tmp_path):
    app, count = counter_app()
    save_counter_skill(tmp_path)
    coder = FakeModel([fence(COUNT_TO_3)])
    deliberate = judge([(False, "", 'it shows "Count 1"'), (True, 'the counter shows "Count 3"', "")])
    sess, brain, logs = live_session(tmp_path, [], app, coder=coder, deliberate=deliberate)
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert count["n"] == 3 and brain.calls == [] and any(l.startswith('✅ the counter shows "Count 3"') for l in logs)
    repair = coder.prompts[0][1]
    assert "YOUR PROGRAM:\n  1| def run(w):" in repair and 'fail("our clicks stopped registering")' in repair
    assert "PROBLEM: your program gave up at line 3 with: our clicks stopped registering" in repair
    skill = SkillStore(tmp_path).get("count_three")
    assert skill.code == COUNT_TO_3 and skill.version == 2 and skill.fail_streak == 0
    assert skill.history[0]["code"] == GIVES_UP and (skill.runs, skill.successes) == (1, 1)


def test_if_the_task_is_done_anyway_it_ends_now_and_the_repair_happens_in_the_background(tmp_path):
    app, count = counter_app()
    save_counter_skill(tmp_path)
    coder = FakeModel([fence(COUNT_TO_3)])
    deliberate = judge([(True, 'the counter shows "Count 1", which is all that was asked', "")])
    sess, brain, logs = live_session(tmp_path, [], app, coder=coder, deliberate=deliberate)
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert count["n"] == 1 and not sess.task_active  # the repair was not run against the app
    skill = SkillStore(tmp_path).get("count_three")
    assert skill.code == COUNT_TO_3 and skill.version == 2 and skill.fail_streak == 0 and skill.runs == 1
    assert any("repaired skill count_three in the background" in l for l in logs)


def test_a_failed_repair_counts_and_the_skill_is_disabled_only_when_repairs_fail_too(tmp_path):
    app, count = counter_app()
    save_counter_skill(tmp_path)
    still_bad = fence('def run(w):\n    w.fail("still stuck")')
    coder = FakeModel([still_bad, fence('def run(w):\n    w.fail("no")'), fence('def run(w):\n    w.fail("nope")')] * 3)
    give_up = [{"action": "done", "summary": "could not", "success": False}]
    sess, brain, logs = live_session(tmp_path, [give_up] * 3, app, coder=coder)
    for _ in range(3):
        sess.submit_text("count to three")
        run_until_idle(sess)
    skill = SkillStore(tmp_path).get("count_three")
    assert not skill.enabled and skill.fail_streak == 3 and skill.code == GIVES_UP
    assert any("repaired skill count_three -> did not work either" in r for r in sess.recent)


def test_no_repair_when_you_stopped_it_or_there_is_no_coder(tmp_path):
    app, count = counter_app()
    save_counter_skill(tmp_path, 'def run(w):\n    while True:\n        w.click(w.find(text="Add")[0])\n')
    coder = FakeModel([fence(COUNT_TO_3)])
    sess, brain, logs = live_session(tmp_path, [], app, coder=coder)
    app.on_observe = lambda a: count["n"] == 2 and sess.stop_task()
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert coder.prompts == []
    app2, _ = counter_app()
    save_counter_skill(tmp_path / "b")
    sess2, brain2, logs2 = live_session(tmp_path / "b", [[{"action": "done", "summary": "x", "success": False}]], app2)
    sess2.submit_text("count to three")
    run_until_idle(sess2)
    assert SkillStore(tmp_path / "b").get("count_three").fail_streak == 1


def test_without_a_deliberate_model_the_repair_is_saved_once_the_brain_confirms(tmp_path):
    app, count = counter_app()
    save_counter_skill(tmp_path)
    sess, brain, logs = live_session(tmp_path, [[{"check": "the counter shows Count 3", "complete": True}]], app,
                                     coder=FakeModel([fence(COUNT_TO_3)]))
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert count["n"] == 3 and "repaired skill count_three -> finished: Count 3" in brain.calls[0]["prompt"]
    skill = SkillStore(tmp_path).get("count_three")
    assert skill.version == 2 and skill.code == COUNT_TO_3 and any("repaired skill count_three (v2" in l for l in logs)


def test_a_repair_can_be_rolled_back(tmp_path, capsys):
    from wingman.cli import main

    save_counter_skill(tmp_path)
    store = SkillStore(tmp_path)
    store.rewrite("count_three", COUNT_TO_3, "repaired")
    store.rewrite("count_three", "def run(w):\n    w.done('x')\n", "repaired again")
    assert len(store.get("count_three").history) == 2
    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    assert main(["skills", "rollback", "count_three", "--config", str(config)]) == 0
    skill = store.get("count_three")
    assert skill.code == COUNT_TO_3 and skill.version == 4 and len(skill.history) == 1
    assert "back to its previous code (now v4, 1 older kept)" in capsys.readouterr().out
    for _ in range(5):
        store.rewrite("count_three", f"def run(w):\n    w.done('{_}')\n")
    assert len(store.get("count_three").history) == 3  # only the last few are kept
    assert main(["skills", "rollback", "nope", "--config", str(config)]) == 1


# ---------------------------------------------------------------- keeping the brain on the page


def chrome_tree():
    """The shape of Chrome's tree: page elements under AXWebArea, then toolbar, extensions, profile, bookmarks, tab
    strip, menu bar."""
    page = [Element(0, "AXHeading", "Tic-tac-toe", "", 100, 200, 200, 30, interactive=False),
            Element(0, "AXButton", "", "", 100, 260, 50, 50), Element(0, "AXButton", "New game", "", 100, 400, 80, 24)]
    toolbar = [Element(0, "AXButton", "Back", "", 10, 80, 28, 28), Element(0, "AXButton", "Forward", "", 40, 80, 28, 28),
               Element(0, "AXButton", "Reload", "", 70, 80, 28, 28), Element(0, "AXButton", "Home", "", 100, 80, 28, 28),
               Element(0, "AXTextField", "Address and search bar", "localhost:8000/tictactoe.html", 140, 80, 600, 28),
               Element(0, "AXPopUpButton", "uBlock Origin", "", 760, 80, 28, 28),
               Element(0, "AXPopUpButton", "Extensions", "", 790, 80, 28, 28),
               Element(0, "AXButton", "Khang", "", 830, 80, 60, 28)]
    bookmarks = [Element(0, "AXButton", "Apps", "", 20, 120, 40, 22),
                 Element(0, "AXPopUpButton", "Work", "", 70, 120, 50, 22),
                 Element(0, "AXButton", "Home Depot", "", 130, 120, 80, 22)]
    tabs = [Element(0, "AXRadioButton", "Wingman bench: Tic-tac-toe", "1", 80, 40, 200, 30),
            Element(0, "AXButton", "Close", "", 260, 44, 16, 16),
            Element(0, "AXButton", "New Tab", "", 300, 40, 28, 28)]
    menus = [Element(0, "AXMenuBarItem", "Chrome", "", 0, 0, 60, 22), Element(0, "AXMenuBarItem", "File", "", 60, 0, 40, 22)]
    return page, toolbar + bookmarks + tabs, menus


def test_a_browser_lists_the_page_and_only_its_basic_controls():
    page, app_ui, menus = chrome_tree()
    kept, dropped = trim_browser_chrome(page, app_ui, menus)
    assert kept[:3] == page
    assert [e.label for e in kept[3:]] == ["Back", "Forward", "Reload", "Home", "Address and search bar",
                                           "Wingman bench: Tic-tac-toe", "Close", "New Tab"]
    assert [e.label for e in dropped] == ["uBlock Origin", "Extensions", "Khang", "Apps", "Work", "Home Depot",
                                          "Chrome", "File"]


def test_a_point_click_on_the_left_out_browser_chrome_is_refused():
    page, app_ui, menus = chrome_tree()
    kept, dropped = trim_browser_chrome(page, app_ui, menus)
    for i, e in enumerate(kept, 1):
        e.id = i
    obs = Observation("Google Chrome", kept, Geometry(1000, 500, 1000, 500), pid=42, hidden=dropped)
    clicks = []

    class Ex:
        def execute(self, action, point, pid=None, ref=None):
            clicks.append(point)

    runner = ActionRunner(Ex(), lambda d, r: True, "risky", None, log=lambda *_: None)
    out = runner.run(Action("click", x=38, y=129), obs)  # the "Apps" bookmark
    assert out.startswith("not done: that point is the browser's own Button \"Apps\", not the page") and clicks == []
    assert runner.run(Action("click", x=120, y=280), obs) == "ok"  # a square on the page
    assert runner.run(Action("click", element=1), obs) == "ok" and len(clicks) == 2


def test_the_brain_can_ask_for_the_full_browser_list_for_one_pass(tmp_path):
    assert parse_line('{"action": "look", "full": true}') == Look(True) and parse_line('{"action": "look"}') == Look()
    assert '"full": true' in live_system_prompt(False, False, 0, 3)
    app, _ = counter_app()
    seen = []
    app.browser_trim = True
    observe = app.observe

    def spy(vision, pid=None):
        seen.append(app.browser_trim)
        return observe(vision, pid)

    app.observe = spy
    sess, brain, logs = live_session(tmp_path, [[{"action": "look", "full": True}], [{"action": "key", "keys": "tab"}],
                                                [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("open chrome's settings")
    run_until_idle(sess)
    passes = [v for v in seen]
    assert False in passes and passes.count(False) == 1 and app.browser_trim is True
