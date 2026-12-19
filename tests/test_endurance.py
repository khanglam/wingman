import unittest

from uat.grade_endurance import grade


class EnduranceTests(unittest.TestCase):
    def test_does_not_count_input_as_progress(self):
        events = []

        def event(kind, **data):
            events.append(dict(type=kind, payload=data, run="one", seq=len(events)))

        event("start", t=1000)
        event("key", t=1100, code="ArrowRight", action="down")
        event("key", t=1200, code="ArrowRight", action="up")
        event("key", t=6400, code="KeyA", action="down")
        event("key", t=6600, code="KeyA", action="up")
        for seconds in (10, 20, 30):
            event("tick", play_ms=seconds*1000, total_xp=15, deaths=0, kills={"beetle": 2})
        result = grade(reversed(events), duration=30)
        self.assertFalse(result["improved"])
        self.assertEqual([section["xp_per_minute"] for section in result["thirds"]], [90, 0, 0])
        self.assertEqual(result["input_gaps"], [{"last_down": .1, "resumed": 5.4, "held": []}])
        self.assertEqual(result["held_at_end"], [])
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            grade(events)
        with self.assertRaisesRegex(ValueError, "Missing"):
            grade(events[:-2] + events[-1:], duration=30)
