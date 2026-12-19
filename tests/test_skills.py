import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from wingman.skills import find_skills


class FindSkillsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def task(self, name, notes="", program="play.py"):
        folder = self.root / name
        path = folder / program
        path.parent.mkdir(parents=True)
        (folder / "README.md").write_text(notes)
        path.write_text("print('controller')\n")
        return folder, hashlib.sha256(path.read_bytes()).hexdigest()[:12]

    def record(self, folder, sha, score, *, args=(), exit_code=0, program="play.py"):
        row = {"program": program, "sha": sha, "args": list(args), "started": 1,
               "exit": exit_code, "final": {"final": True, "score": score}}
        with (folder / "runs.jsonl").open("a") as records:
            records.write(json.dumps(row) + "\n")

    def test_reports_spread_and_clean_exits_for_each_argument_set(self):
        folder, sha = self.task("meadow", "Detect moving targets by color.", "src/play.py")
        for score in (2, 8, 3):
            self.record(folder, sha, score, args=("easy",), program="./src/play.py")
        self.record(folder, sha, 99, args=("easy",), exit_code=1, program="src/play.py")
        self.record(folder, sha, 12, args=("hard",), program="src/play.py")
        self.record(folder, "older", 100, args=("easy",), program="src/play.py")
        skill, = find_skills(self.root, "moving targets")
        self.assertEqual(skill["folder"], str(folder))
        self.assertEqual(skill["program"], "src/play.py")
        self.assertEqual(skill["current_version_runs"], 5)
        self.assertEqual(skill["different_version_runs"], 1)
        self.assertEqual(skill["evidence_by_args"], [
            {"args": ["easy"], "runs": 4, "clean_exits": 3, "scored_clean_exits": 3,
             "score": {"min": 2, "median": 3, "max": 8}},
            {"args": ["hard"], "runs": 1, "clean_exits": 1, "scored_clean_exits": 1,
             "score": {"min": 12, "median": 12, "max": 12}},
        ])

    def test_ranks_repeated_scores_ahead_of_one_high_score(self):
        one, sha = self.task("one")
        self.record(one, sha, 99)
        repeat, sha = self.task("repeat")
        for score in (2, 3, 4):
            self.record(repeat, sha, score)
        self.assertEqual([s["task"] for s in find_skills(self.root)], ["repeat", "one"])
        self.assertEqual([s["task"] for s in find_skills(self.root, limit=1)], ["repeat"])
        self.assertEqual([s["task"] for s in find_skills(self.root, exclude=repeat)], ["one"])
        self.assertEqual(find_skills(self.root, "unrelated"), [])

    def test_changed_program_has_no_evidence_from_old_bytes(self):
        folder, sha = self.task("meadow")
        self.record(folder, sha, 5)
        (folder / "play.py").write_text("print('under revision')\n")
        with (folder / "runs.jsonl").open("a") as records:
            records.write('{"incomplete":\n')
        skill, = find_skills(self.root)
        self.assertNotEqual(skill["sha"], sha)
        self.assertEqual(skill["current_version_runs"], 0)
        self.assertEqual(skill["evidence_by_args"], [])
        self.assertEqual(skill["different_version_runs"], 1)

    def test_deleted_and_outside_programs_are_ignored(self):
        folder, sha = self.task("first")
        other, _ = self.task("second")
        for program in ("missing.py", "../second/play.py", str(other / "play.py"), "link.py"):
            self.record(folder, sha, 5, program=program)
        (folder / "link.py").symlink_to(other / "play.py")
        self.assertEqual(find_skills(self.root), [])

    def test_corrupt_practice_database_does_not_hide_legacy_runs(self):
        task, sha = self.task("active")
        self.record(task, sha, 3)
        (task / ".practice.sqlite3").write_bytes(b"damaged")
        result, = find_skills(self.root)
        self.assertEqual(result["evidence"], "self-reported")
        self.assertEqual(result["current_version_runs"], 1)


if __name__ == "__main__":
    unittest.main()
