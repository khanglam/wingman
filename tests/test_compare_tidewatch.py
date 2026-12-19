import json
import tempfile
import unittest
from pathlib import Path

from uat.compare_tidewatch import assess


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "keys.json").write_text(json.dumps(dict(seed=7, version=1, keys=["1"])))
        self.result = dict(seed=7, contract="fish", source_seed=3, memory_checks=[True],
                           model="test", seconds=1, usage={"calls": 1}, items=["fish"], deliveries=[1])

    def assess(self):
        (self.folder / "result.json").write_text(json.dumps(self.result))
        return assess(self.folder, 7, "fish", 3)

    def test_replay_overrules_claimed_delivery(self):
        self.assertIsNone(self.assess()["turns"])

    def test_each_request_requires_memory_in_the_correct_arm(self):
        for checks in ([], [True, False], [False]):
            self.result["memory_checks"] = checks
            with self.assertRaises(ValueError):
                self.assess()

    def test_cannot_substitute_a_different_contract(self):
        self.result["contract"] = "ore"
        with self.assertRaises(ValueError):
            self.assess()
