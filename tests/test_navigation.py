import unittest
from pathlib import Path
from unittest.mock import patch

from uat.navigation import evaluator


class NavigationTests(unittest.TestCase):
    def setUp(self):
        keys = dict(U="ArrowUp", D="ArrowDown", L="ArrowLeft", R="ArrowRight", E="e")
        keys.update({"1": "1", "2": "2", ".": " "})
        referee = Path(__file__).resolve().parents[1] / "uat/tidewatch/grade.js"
        self.enterContext(patch.multiple(evaluator, CASES=[{"seed": 17}, {"seed": 120}],
                                         REFEREE=str(referee), KEYS=keys, CONTRACT="fish"))
        self.route = "1UUUUULLLLLUULE..ERDDRRRRRDDDDDE"

    def test_referee_scores_actual_deliveries_and_rejects_memorized_route_elsewhere(self):
        self.assertEqual(evaluator.grade(0, self.route), -len(self.route))
        self.assertIsNone(evaluator.grade(1, self.route))
        with patch.object(evaluator, "CONTRACT", "ore"):
            self.assertIsNone(evaluator.grade(0, self.route))

    def test_invalid_keys_and_incomplete_attempts(self):
        for value in (None, {}, "E" * 121, "teleport", "1", self.route[:-1]):
            self.assertIsNone(evaluator.grade(0, value))

    def test_even_success_with_a_blocked_move_is_rejected(self):
        # The next tile north of the fishing spot is water.
        self.assertIsNone(evaluator.grade(0, self.route.replace("E..E", "UE..E")))
