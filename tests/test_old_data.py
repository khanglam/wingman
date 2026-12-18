"""Files written by an earlier version (lessons and skills with the `local` and `cloud` fields it had) still load, and
each is copied to a .backup-<date> folder before the first rewrite drops what this version does not know."""

import json
import time

from wingman.lessons import LessonStore
from wingman.skills import SkillStore

DAY = time.strftime("%Y%m%d")


def test_old_lessons_with_local_and_cloud_fields_load_and_are_backed_up_before_the_first_save(tmp_path):
    old = {"version": 3, "lessons": [
        {"id": "a1", "app": "Notes", "text": "In Notes, press 'cmd+N' for a new note", "source": "shown",
         "created": time.time(), "local": True, "cloud": "In Notes, press 'cmd+N'"},
        {"id": "b2", "app": "Notes", "text": "In Notes, “New Note” is at the top", "created": time.time(),
         "local": False, "cloud": ""}]}
    (tmp_path / "lessons.json").write_text(json.dumps(old))
    store = LessonStore(tmp_path)
    assert [l.id for l in store.all()] == ["a1", "b2"]
    assert {l.id for l in store.for_prompt("Notes")} == {"a1", "b2"}
    store.tell("Notes", "", "In Notes, the search box is at the top right", "remember the search box")
    backup = tmp_path / f".backup-{DAY}" / "lessons.json"
    assert json.loads(backup.read_text()) == old
    saved = json.loads((tmp_path / "lessons.json").read_text())["lessons"]
    assert len(saved) == 3 and not any("local" in d or "cloud" in d for d in saved)
    store.forget("b2")  # nothing unknown left: the backup stays as it was
    assert json.loads(backup.read_text()) == old


def test_a_current_lessons_file_is_not_backed_up(tmp_path):
    store = LessonStore(tmp_path)
    store.tell("Notes", "", "In Notes, the search box is at the top right", "x")
    store.tell("Notes", "", "In Notes, press 'cmd+N' for a new note", "y")
    assert not list(tmp_path.glob(".backup-*"))


def test_an_old_skill_with_a_local_field_loads_and_is_backed_up_before_it_is_rewritten(tmp_path):
    store = SkillStore(tmp_path)
    store.dir.mkdir(parents=True)
    old = {"name": "new_note", "kind": "macro", "app": "Notes", "request": "make a new note", "local": True,
           "steps": [{"action": {"kind": "key", "keys": "cmd+n"}}]}
    (store.dir / "new_note.json").write_text(json.dumps(old))
    skill = store.get("new_note")
    assert skill is not None and [s.name for s in store.all()] == ["new_note"]
    store.record_run("new_note", True, 1.0)
    assert json.loads((store.dir / f".backup-{DAY}" / "new_note.json").read_text()) == old
    assert "local" not in json.loads((store.dir / "new_note.json").read_text())
