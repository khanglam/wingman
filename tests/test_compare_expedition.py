import unittest

from uat.compare_expedition import score
from wingman.learning import decide_trials


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.event("start", 0)
        self.event("key", 13000, code="ArrowLeft", action="down")
        self.event("key", 14000, code="ArrowLeft", action="up")
        self.event("key", 17100, code="KeyA", action="down")
        self.event("key", 17105, code="KeyA", action="up")
        self.event("kill", 17500)
        self.event("map_clear", 17501)
        self.event("rune_start", 17502)
        self.event("rune_solved", 18000)
        self.event("tick", 41967, play_ms=41967, kills={"bat": 1}, deaths=0, total_xp=60)

    def event(self, kind, t, **payload):
        self.rows.append(dict(seq=len(self.rows), type=kind, t=t, run="meadow-s1", payload=dict(t=t, **payload)))

    def test_clean_recovery(self):
        self.assertEqual(score(reversed(self.rows), 1)["score"], 60)
        self.rows[5]["type"] = "idle"
        self.assertIsNone(score(self.rows, 1)["score"])

    def test_stuck_during_pause(self):
        self.rows[2]["type"] = "idle"
        with self.assertRaisesRegex(ValueError, "held key"):
            score(self.rows, 1)

    def test_wrong_seed_or_missing_events(self):
        with self.assertRaises(ValueError):
            score(self.rows, 2)
        with self.assertRaises(ValueError):
            score(self.rows[1:], 1)

    def test_no_partial_selection(self):
        with self.assertRaises(ValueError):
            decide_trials([dict(candidate=100, baseline=1)] * 4)
