import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wingman.learning import practice

GRADER = """
def case(seed):
    return seed

def grade(seed, answer):
    return answer if answer > 0 else None
"""


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.task = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.task / "grade.py").write_text(GRADER)
        self.enterContext(patch("wingman.learning.secrets.randbits", side_effect=range(30)))

    def compare(self, expression, **kwargs):
        (self.task / "draft.py").write_text(f"import json,sys\nx=json.load(sys.stdin)\nprint({expression})")
        return practice(self.task, skill="draft", action="compare", file="draft.py", grader="grade.py", **kwargs)

    def test_pinned_case_does_not_count_as_a_win_and_survives_rejection(self):
        first = self.compare("1", regression_seeds=[0])
        self.assertEqual([t["seed"] for t in first["trials"]], [1, 2, 3, 4, 5])
        result = self.compare("2 if x else 0")
        self.assertEqual(result["scores"], [2] * 5)
        self.assertEqual(result["active"], first["active"])
        self.assertIn("regression", result["reason"])
        tied = self.compare("1 if x else 3")
        self.assertFalse(tied["success"])
        self.assertEqual(tied["regression_seeds"], [0])
        self.assertEqual(tied["regressions"][0]["candidate"], 3)

    def test_prior_failure_is_rechecked_before_promotion(self):
        self.assertFalse(self.compare("1 if x else 0")["success"])
        again = self.compare("2 if x else 0")
        self.assertFalse(again["success"])
        self.assertEqual([t["seed"] for t in again["regressions"]], [0])
        self.assertTrue(self.compare("2")["success"])

    def test_reject_invalid_pins(self):
        for pins in ([True], [-1], [2**52], "x", list(range(11))):
            with self.assertRaises(ValueError):
                self.compare("1", regression_seeds=pins)
