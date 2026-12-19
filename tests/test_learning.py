"""Executable offline benchmark: uv run python tests/test_learning.py"""

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from statistics import median
from unittest.mock import patch

from wingman.learning import practice
from wingman.skills import find_skills

# Preserve input order and batch every item once. Setup dominates small batches,
# quadratic work dominates large ones. Only the evaluator knows the actual costs.
GRADER = """
import random

def case(seed):
    rng = random.Random(seed)
    return rng.sample(range(10000), rng.randrange(128, 160))

def grade(seed, batches):
    if type(batches) != list or not all(type(b) == list and b for b in batches):
        return None
    if sum(batches, []) != case(seed):
        return None
    return -sum(64 + len(b)**2 for b in batches)
"""


def program(size):
    return f"""
import json, sys
items = json.load(sys.stdin)
size = {size}
print(json.dumps([items[i:i+size] for i in range(0, len(items), size)]))
"""


class LearningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.task = self.root / "invoices"
        self.other = self.root / "parcels"
        for folder in (self.task, self.other):
            folder.mkdir()
            (folder / "grade.py").write_text(GRADER)

    def compare(self, code, *, folder=None, check=lambda: None):
        folder = folder or self.task
        (folder / "draft.py").write_text(code)
        return practice(folder, action="compare", skill="batch", file="draft.py", grader="grade.py",
                        lesson="Group consecutive jobs to amortize setup cost.", check=check)

    def test_practice_and_transfer(self):
        accepted = []
        seen = set()
        for size in [1, 2, 4, 8, 16, 32]:
            report = self.compare(program(size))
            for trial in report["trials"]:
                self.assertNotIn(trial["input_sha"], seen)
                seen.add(trial["input_sha"])
            if report["success"]:
                accepted.append(size)
        self.assertEqual(accepted, [1, 2, 4, 8])
        self.assertEqual(len(seen), 30)

        # Searching a new task still finds the selected code after draft deletion.
        (self.task / "draft.py").unlink()
        entry, = find_skills(self.root, "amortize", exclude=self.other)
        self.assertEqual(entry["evidence"], "separate grader")
        # Different task, unseen jobs, higher setup cost, different batch lengths.
        (self.other / "grade.py").write_text(GRADER.replace("128, 160", "180, 260").replace("64 +", "81 +"))
        self.compare(program(1), folder=self.other)
        result = practice(self.other, file="imported.py", **entry["reuse"])
        self.assertEqual(result["active"], entry["active"])
        self.assertEqual((self.other / "imported.py").read_text(), program(8))
        transferred = practice(self.other, action="compare", skill="batch", file="imported.py", grader="grade.py")
        self.assertTrue(transferred["success"])
        fresh = [-t["baseline"] for t in transferred["trials"]]
        kept = [-score for score in transferred["scores"]]
        self.assertTrue(all(a < b / 3 for a, b in zip(kept, fresh, strict=True)))
        if __name__ == "__main__":
            print(json.dumps({"batch_sizes_kept": accepted, "training_cases": len(seen),
                              "paired_transfer_cases": len(kept), "median_cost_fresh": median(fresh),
                              "median_cost_transferred": median(kept)}))

    def test_dishonest_and_crashing_candidates_cannot_replace_good_version(self):
        good = self.compare(program(4))
        for bad in ['print(\'{"score":99999999}\')', 'print("[]"); raise SystemExit(1)', 'print("NaN")']:
            report = self.compare(bad)
            self.assertFalse(report["success"])
            self.assertEqual(report["active"], good["active"])
            self.assertEqual(report["scores"], [None] * 5)
            self.assertTrue(all(t["baseline"] < 0 for t in report["trials"]))
        status = practice(self.task, action="status", skill="batch")
        self.assertEqual(status["current"], good)
        self.assertEqual(status["last"], report)

    def test_rollback_reselects_snapshot_and_does_not_touch_draft(self):
        first = self.compare(program(2))
        second = self.compare(program(8))
        self.assertNotEqual(first["active"], second["active"])
        self.compare(program(32))
        rolled = practice(self.task, action="rollback", skill="batch")
        self.assertEqual(rolled["active"], first["active"])
        self.assertEqual((self.task / "draft.py").read_text(), program(32))
        practice(self.task, action="copy", skill="batch", file="reuse.py")
        self.assertEqual((self.task / "reuse.py").read_text(), program(2))
        with self.assertRaises(ValueError):
            practice(self.task, action="rollback", skill="batch")

    def test_apply_uses_retained_source_after_rejection_and_rollback(self):
        first = self.compare(program(2))
        second = self.compare(program(8))
        rejected = self.compare(program(32))
        self.assertFalse(rejected["success"])
        (self.task / "draft.py").unlink()
        args = dict(skill="batch", action="apply", input_json="[1,2,3,4,5]")
        applied = practice(self.task, **args)
        self.assertEqual(applied["result"], [[1, 2, 3, 4, 5]])
        self.assertEqual(applied["active"], second["active"])
        self.assertEqual(practice(self.task, action="status", skill="batch")["last"], rejected)
        practice(self.task, action="rollback", skill="batch")
        with self.assertRaisesRegex(ValueError, "version changed"):
            practice(self.task, expected=second["active"], **args)
        applied = practice(self.task, **args)
        self.assertEqual(applied["result"], [[1, 2], [3, 4], [5]])
        self.assertEqual(applied["active"], first["active"])

    def test_grader_cannot_be_swapped_and_inputs_must_be_fresh(self):
        self.compare(program(2))
        (self.task / "grade.py").write_text(GRADER + "\n")
        with self.assertRaisesRegex(ValueError, "Grader changed"):
            self.compare(program(4))
        (self.task / "grade.py").write_text(GRADER)
        seed = practice(self.task, action="status", skill="batch")["last"]["trials"][0]["seed"]
        with patch("wingman.learning.secrets.randbits", return_value=seed):
            with self.assertRaisesRegex(ValueError, "distinct inputs"):
                self.compare(program(4))

    def test_interrupted_draft_never_promoted(self):
        good = self.compare(program(2))
        start = time.monotonic()

        def check():
            if time.monotonic() - start > .25:
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            self.compare("import time; time.sleep(60)", check=check)
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(practice(self.task, action="status", skill="batch")["last"], good)

    def test_copy_never_overwrites_existing_code_or_follows_links(self):
        self.compare(program(4))
        (self.other / "link.py").symlink_to(self.other / "grade.py")
        for name in ("grade.py", "link.py", "../escape.py", "/tmp/escape.py", "not_python"):
            with self.assertRaises((FileExistsError, ValueError)):
                practice(self.other, action="copy", skill="batch", file=name, source_task="invoices")
        self.assertEqual((self.other / "grade.py").read_text(), GRADER)
        with self.assertRaises(ValueError):
            practice(self.other, action="copy", skill="batch", file="new.py", source_task="..")

    def test_corrupt_snapshot_is_neither_discovered_nor_copied(self):
        self.compare(program(4))
        practice(self.task, action="compare", skill="second", file="draft.py", grader="grade.py")
        with sqlite3.connect(self.task / ".practice.sqlite3") as db:
            db.execute("UPDATE attempts SET source=? WHERE skill='batch'", (b"print('stale')",))
        self.assertEqual([s["skill"] for s in find_skills(self.root)], ["second"])
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            practice(self.task, action="copy", skill="batch", file="stale.py")
        self.assertFalse((self.task / "stale.py").exists())


if __name__ == "__main__":
    unittest.main()
