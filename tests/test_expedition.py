import json
import unittest

import numpy as np

from uat.grade_expedition import grade
from uat.play_expedition import needs_healing


class ExpeditionTests(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.event("ready")
        self.event("start", t=5000)

    def event(self, kind, **payload):
        self.rows.append({"seq": len(self.rows), "type": kind, "payload": payload, "run": "trail"})

    def tick(self, seconds, xp=0, x=0, **changes):
        data = {"play_ms": seconds * 1000, "total_xp": xp, "map": "meadow", "kills": {}, "deaths": 0,
                "x": x, "y": 100, "on_ground": True, "climbing": False}
        self.event("tick", **(data | changes))

    def test_heal_below_threshold_despite_label_shadow(self):
        frame = np.zeros((540, 960, 3), dtype=np.uint8)
        for width in (0, 47, 85, 86, 180, 190):
            frame[495, 92:282] = (26, 29, 38)
            frame[495, 92:92 + width] = (217, 69, 69)
            frame[499, 179] = (0, 0, 0)
            self.assertEqual(needs_healing(frame), width <= 85)

    def test_reordered_reports_and_tail_events(self):
        self.event("kill", t=5200)
        self.tick(1, 10, kills={"beetle": 1})
        self.event("rune_start", t=6300)
        self.event("rune_wrong", t=6400)
        self.event("rune_solved", t=6650)
        self.tick(2, 8, kills={"beetle": 1}, deaths=1)
        self.event("map_clear", t=7200, map="meadow", wave=1)
        self.tick(3, 28, kills={"beetle": 1, "bat": 2}, deaths=1)
        self.event("kill", t=8100)
        self.event("death", t=8200)
        report = grade(reversed(self.rows))
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertEqual([part["xp_per_minute"] for part in report["thirds"]], [600, -120, 1200])
        self.assertTrue(report["improved"])
        self.assertEqual((report["kills"], report["deaths"], report["total_xp"]), (4, 2, 28))
        for key in ("map_clears", "rune_starts", "runes_solved", "rune_mistakes"):
            self.assertEqual(report[key], 1)

    def test_timestamped_keys_and_blur_before_last_tick(self):
        self.rows.insert(0, {"seq": -1, "run": "trail", "type": "key",
                             "payload": {"code": "ArrowLeft", "action": "down", "t": 4900}})
        self.event("key", code="ArrowRight", action="down", t=5100)
        self.event("key", code="ArrowUp", action="down", t=5200)
        self.event("key", code="ArrowDown", action="down", t=5300)
        self.event("key", code="ArrowRight", action="up", t=5400)
        self.event("blur", t=5700)
        self.event("key", code="Space", action="down", t=5800)
        self.tick(1)
        report = grade(self.rows)
        self.assertEqual(report["held_at_end"], ["Space"])
        self.assertEqual(report["movement"]["held_ms_at_end"], {"Space": 200})
        self.assertEqual(report["movement"]["opposite_arrow_ms"], 600)
        self.assertIsNone(report["improved"])
        self.assertIsNone(report["movement"]["reversals_per_1000_px"])

    def test_sampled_motion_excludes_teleports_stairs_and_gaps(self):
        self.event("key", code="ArrowLeft", action="down", t=5200)
        self.tick(1, x=10)
        self.tick(2, x=10)
        self.event("key", code="ArrowLeft", action="up", t=7600)
        self.tick(3, x=10)
        self.tick(4, x=60, on_ground=False)
        self.tick(5, x=10)
        self.tick(6, x=10, on_ground=False, climbing=True)
        self.tick(7, x=10)
        self.event("respawn", t=12200)
        self.tick(8, x=700)
        self.tick(9, x=10, map="village")
        self.tick(12, x=300, map="village")
        motion = grade(self.rows)["movement"]
        self.assertEqual(motion["sampled_seconds"], 6)
        self.assertEqual(motion["horizontal_distance_px"], 100)
        self.assertEqual(motion["reversals_per_1000_px"], 10)
        self.assertEqual(motion["observed_landings"], 1)
        self.assertEqual(motion["stalled_seconds"], 1)

    def test_incomplete_and_mixed_runs(self):
        with self.assertRaisesRegex(ValueError, "tick"):
            grade(self.rows)
        self.tick(2)
        self.tick(1)
        with self.assertRaisesRegex(ValueError, "backwards"):
            grade(self.rows)
        self.rows[-1]["run"] = "other"
        with self.assertRaisesRegex(ValueError, "single run"):
            grade(self.rows)
