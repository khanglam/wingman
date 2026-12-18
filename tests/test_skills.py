"""The skill store (one JSON file per skill, track record, disabling) and macro replay."""

import json

from fakes import FakeApp, make_world
from wingman.skills import Skill, SkillStore, parameterize, run_skill, slugify


def note_app():
    app = FakeApp(name="Notes")

    def new_note(a, action):
        a.elements[1:] = []
        a.add("AXTextField", "Title")

    app.add("AXButton", "New Note", handler=new_note)
    return app


def macro(**kw) -> Skill:
    base = dict(name="make_note", kind="macro", description="Create a note with a title", app="Notes",
                request="make a note titled groceries", params={"title": "groceries"},
                steps=[{"action": {"kind": "click"}, "target": {"role": "AXButton", "label": "New Note", "index": 0}},
                       {"action": {"kind": "type", "text": "{title}"},
                        "target": {"role": "AXTextField", "label": "Title", "index": 0}}])
    return Skill(**{**base, **kw})


def test_round_trip_and_atomic_files(tmp_path):
    store = SkillStore(tmp_path)
    saved = store.save(macro(memory={"n": 1, "f": object()}))
    assert saved.name == "make_note" and saved.version == 1 and saved.created
    got = store.get("make_note")
    assert got.steps == saved.steps and got.params == {"title": "groceries"} and got.memory["n"] == 1
    assert [p.name for p in (tmp_path / "skills").iterdir()] == ["make_note.json"]  # no temp files left
    assert store.delete("make_note") and store.get("make_note") is None and not store.delete("make_note")


def test_a_corrupt_file_is_skipped(tmp_path):
    store = SkillStore(tmp_path)
    store.save(macro())
    (tmp_path / "skills" / "broken.json").write_text("{not json")
    (tmp_path / "skills" / "other.json").write_text(json.dumps({"name": "x", "kind": "spell"}))
    assert [s.name for s in store.all()] == ["make_note"]
    assert store.get("broken") is None


def test_names_are_unique_unless_the_same_skill_is_relearned(tmp_path):
    store = SkillStore(tmp_path)
    store.save(macro())
    other = store.save(macro(request="make a note in the shared folder", params={}, app="Notes"))
    assert other.name == "make_note_2"
    again = store.save(macro(request="Make a note titled groceries!"))
    assert again.name == "make_note" and again.version == 2
    relearned = store.save(macro(request="make a note titled todo", params={"title": "todo"}))
    assert relearned.name == "make_note" and relearned.version == 3
    assert store.save(Skill(name="Play Tic Tac Toe!", kind="routine", request="x")).name == "play_tic_tac_toe"


def test_exact_matches_the_request_or_its_pattern(tmp_path):
    store = SkillStore(tmp_path)
    store.save(macro())
    skill, args = store.exact("Make a note titled groceries", "Notes")
    assert skill.name == "make_note" and args == {"title": "groceries"}
    skill, args = store.exact("make a note titled Weekend Plans", "Notes")
    assert args == {"title": "Weekend Plans"}
    assert store.exact("make a note titled groceries", "Safari") is None  # another app
    assert store.exact("delete a note titled groceries", "Notes") is None


def test_a_skill_that_opens_its_own_app_matches_from_anywhere(tmp_path):
    store = SkillStore(tmp_path)
    steps = [{"action": {"kind": "open_app", "app": "Notes"}, "target": None}] + macro().steps
    store.save(macro(steps=steps))
    assert store.exact("make a note titled groceries", "Terminal")[0].name == "make_note"


def test_candidates_rank_by_overlap_and_app(tmp_path):
    store = SkillStore(tmp_path)
    store.save(macro())
    store.save(Skill(name="search_web", kind="macro", description="Search the web", app="Safari",
                     request="search the web for cats"))
    store.save(Skill(name="note_safari", kind="macro", description="Save page as a note", app="Safari",
                     request="save this page as a note"))
    names = [s.name for s in store.candidates("make a new note", "Notes")]
    assert names == ["make_note", "note_safari"]
    assert store.candidates("open the calendar", "Calendar") == []
    assert store.for_prompt("note", "Notes", limit=1) == ["make_note(title): Create a note with a title [macro, new]"]


def test_disabled_after_three_failures_and_enabled_again_by_a_rewrite(tmp_path):
    store = SkillStore(tmp_path)
    store.save(macro())
    store.record_run("make_note", True, 2.0)
    for _ in range(3):
        store.record_run("make_note", False, 1.0)
    s = store.get("make_note")
    assert (s.runs, s.successes, s.fail_streak, s.enabled) == (4, 1, 3, False)
    assert store.exact("make a note titled groceries", "Notes") is None
    assert store.candidates("make a note", "Notes") == []
    store.save(macro())  # rewritten
    s = store.get("make_note")
    assert s.enabled and s.version == 2 and s.runs == 4
    assert "worked 1/4, ~1s" in store.for_prompt("note", "Notes")[0]


def test_macro_replay_fills_params_and_waits_for_targets():
    app = note_app()
    r = run_skill(macro(), {"title": "Weekend"}, make_world(app))
    assert r.success and r.actions == 2
    assert app.log == [("click", "New Note", None), ("type", "Title", "Weekend")]
    assert app.elements[1].value == "Weekend"


def test_macro_replay_reports_a_missing_argument_and_a_missing_target():
    r = run_skill(macro(), {}, make_world(note_app()))
    assert not r.success and r.failed_step == 1 and "missing argument 'title'" in r.reason
    app = FakeApp(name="Notes")
    app.add("AXButton", "Something else")
    r = run_skill(macro(), {"title": "x"}, make_world(app))
    assert not r.success and r.failed_step == 0 and 'no Button "New Note"' in r.reason
    assert r.describe().startswith("failed at step 1: not done")


def test_literal_braces_that_are_not_params_stay():
    app = note_app()
    skill = macro(steps=macro().steps[:1] + [{"action": {"kind": "type", "text": "{x} {title}"},
                                              "target": {"role": "AXTextField", "label": "Title", "index": 0}}])
    assert run_skill(skill, {"title": "t"}, make_world(app)).success
    assert app.elements[1].value == "{x} t"


def test_parameterize_and_slugify():
    steps = [{"action": {"kind": "type", "text": "groceries list"}, "target": None},
             {"action": {"kind": "open_url", "url": "https://x.com/?q=groceries"}, "target": None}]
    out, used = parameterize(steps, {"title": "groceries", "missing": "zzz", "Bad Name": "list"})
    assert used == {"title": "groceries"}
    assert out[0]["action"]["text"] == "{title} list" and out[1]["action"]["url"] == "https://x.com/?q={title}"
    assert steps[0]["action"]["text"] == "groceries list"  # the recording is not changed
    assert slugify("Open the Notes app, please!") == "open_notes_app"
    assert slugify("2048") == "skill_2048"


def test_memory_lists_and_removes_skills(tmp_path, capsys):
    from wingman.cli import main

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    assert main(["memory", "--config", str(config)]) == 0
    assert "saved skills: none yet" in capsys.readouterr().out
    store = SkillStore(tmp_path)
    store.save(macro())
    store.save(Skill(name="count", kind="routine", request="count to 3", code="def run(w):\n    w.done()\n"))
    assert main(["memory", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert "saved skills\n" in out and "  make_note " in out and "macro" in out and "count" in out and "routine" in out
    assert main(["memory", "show", "make_note", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("make_note(title): macro, Notes, v1, new\n") and "steps:\n  1. " in out
    assert "  2. Type “{title}” into textfield “Title”" in out
    assert main(["memory", "show", "count", "--config", str(config)]) == 0
    assert "program:\n  def run(w):\n      w.done()" in capsys.readouterr().out
    assert main(["memory", "show", "nope", "--config", str(config)]) == 1
    from wingman import settings_model as sm

    assert "Type “{title}”" in sm.skill_words(tmp_path, "make_note") and "no skill" in sm.skill_words(tmp_path, "x")
    assert main(["memory", "remove", "count", "--config", str(config)]) == 0
    assert store.get("count") is None
    assert main(["memory", "remove", "count", "--config", str(config)]) == 1
    assert main(["memory", "remove", "--config", str(config)]) == 2
