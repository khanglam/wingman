"""Saved routines get a short provisional name at once, then a proper name and description from the deliberate
model, renamed in place without losing the request match, stats or history. Fakes only."""

import json

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import author
from wingman.skills import Skill, SkillStore, short_name

REQUEST = ('In the Chrome window titled "Wingman bench: Counter", click Add until it says Count 3')
COUNT_TO_3 = ('```python\ndef run(w):\n    while not w.has_text("Count 3"):\n        w.click(w.find(text="Add")[0])\n'
              '        w.wait_change(timeout=1)\n    w.done("Count 3")\n```')


def counter_app():
    app = FakeApp(name="Google Chrome", pid=42)
    count = {"n": 0}

    def bump(a, action):
        count["n"] += 1
        a.elements[1].label = f"Count {count['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app, count


def judge(name_reply):
    def reply(system, text):
        if system == author.VERIFY_SYSTEM:
            return json.dumps({"complete": True, "evidence": "it says Count 3", "missing": ""})
        if system == author.NAME_SYSTEM:
            return name_reply if not callable(name_reply) else name_reply(text)
        return '{"lessons": []}'
    return FakeModel(reply, name="deliberate")


def test_a_provisional_name_says_what_not_where():
    assert short_name(REQUEST) == "click_add_until_says_count"
    assert short_name("play tic tac toe against the computer until you win") == "play_tic_tac_toe_against"
    assert short_name("the") == "the"


def test_a_saved_routine_is_named_in_the_background_and_keeps_working(tmp_path):
    app, count = counter_app()
    deliberate = judge('{"name": "Count To Three", "description": "Clicks Add until the counter shows 3"}')
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": REQUEST}]], app,
                                     coder=FakeModel([COUNT_TO_3]), deliberate=deliberate, triage="routine")
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert "💾 saved skill click_add_until_says_count (routine)" in logs, logs
    assert any("skill click_add_until_says_count is now called count_to_three" in l for l in logs)
    [skill] = SkillStore(tmp_path).all()
    assert skill.name == "count_to_three" and skill.description == "Clicks Add until the counter shows 3"
    assert skill.request == REQUEST and (skill.runs, skill.successes) == (1, 1)  # the first run kept its stats
    naming = [t for s, t in deliberate.prompts if s == author.NAME_SYSTEM][0]
    assert naming.startswith(f"REQUEST: {REQUEST}\nPROGRAM (start):\ndef run(w):")
    app.elements[1].label, count["n"] = "Count 0", 0
    sess.submit_text(REQUEST)  # found again by the request, under its new name
    run_until_idle(sess)
    assert count["n"] == 3 and "⚡ I know this one: count_to_three()" in logs


def test_without_a_usable_name_the_provisional_one_stays(tmp_path):
    for deliberate in (judge("I would call it counting."), None):
        app, _ = counter_app()
        home = tmp_path / ("a" if deliberate else "b")
        sess, brain, logs = live_session(home, [[{"action": "automate", "goal": REQUEST}],
                                                [{"check": "it says Count 3", "complete": True}]], app,
                                         coder=FakeModel([COUNT_TO_3]), deliberate=deliberate, triage="routine")
        sess.submit_text(REQUEST)
        run_until_idle(sess)
        assert [s.name for s in SkillStore(home).all()] == ["click_add_until_says_count"]


def test_rename_keeps_everything_and_is_safe(tmp_path):
    store = SkillStore(tmp_path)
    store.save(Skill(name="old_name", kind="routine", request="count to three", code="def run(w):\n    w.done()\n",
                     memory={"best": 3}))
    store.record_run("old_name", True, 2.0)
    store.rewrite("old_name", "def run(w):\n    w.done('v2')\n", "repaired")
    renamed = store.rename("old_name", "count_to_three", "Counts to three")
    assert renamed.name == "count_to_three" and store.get("old_name") is None
    assert (renamed.runs, renamed.memory, renamed.version, len(renamed.history)) == (1, {"best": 3}, 2, 1)
    assert [p.name for p in (tmp_path / "skills").iterdir()] == ["count_to_three.json"]
    assert store.exact("count to three")[0].name == "count_to_three"
    store.save(Skill(name="taken", kind="macro", request="something else"))
    assert store.rename("count_to_three", "taken").name == "taken_2"  # another skill's name is not overwritten
    assert store.rename("gone", "anything") is None  # deleted meanwhile: nothing happens
    assert store.rename("taken_2", "taken_2", "Only a better description").description == "Only a better description"


def test_name_skill_parses_sloppy_replies():
    def says(text):
        return FakeModel(lambda system, prompt: text)

    assert author.name_skill(says('<think>x</think>```json\n{"name": "Play Tic Tac Toe!", "description": "Wins"}\n```'),
                             "r") == {"name": "play_tic_tac_toe", "description": "Wins"}
    assert author.name_skill(says('{"name": "count to three"}'), "r")["name"] == "count_to_three"
    assert author.name_skill(says("no idea"), "r") == {}
    long = author.name_skill(says('{"name": "a b c d e f g h i"}'), "r")["name"]
    assert long == "a_b_c_d_e_f"
