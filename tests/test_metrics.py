import unittest
from unittest.mock import patch

import httpx

from wingman import model
from wingman.metrics import Meter, current_meter, measure


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        meter = Meter(lambda kind, **event: self.events.append(event))
        token = current_meter.set(meter)
        self.addCleanup(current_meter.reset, token)
        self.enterContext(patch.object(model, "_key", "test"))

    def test_missing_price_and_retries_are_counted(self):
        replies = iter([httpx.Response(503), httpx.Response(200, json={
            "usage": {"prompt_tokens": 11, "completion_tokens": 3},
            "choices": [{"message": {"content": "hello"}}]})])
        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(lambda request: next(replies))))
        with patch.object(model, "_client", client):
            model.ask("test", [])
        self.assertEqual(self.events[-1]["calls"], 2)
        self.assertEqual(self.events[-1]["unpriced"], 2)
        self.assertEqual(self.events[-1]["input_tokens"], 11)

    def test_only_final_cumulative_totals_are_counted(self):
        data = ('data: {"choices":[{"delta":{"content":"hello"}}],"usage":{"prompt_tokens":7}}\n'
                'data: {"choices":[],"usage":{"cost":0.012,"completion_tokens":3,"prompt_tokens":7}}\n'
                'data: [DONE]\n')
        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=data))))
        with patch.object(model, "_client", client):
            list(model.stream("test", [], []))
        self.assertEqual(self.events, [dict(model="test", calls=1, input_tokens=7, output_tokens=3,
                                           cost_usd=0.012, unpriced=0)])

    def test_truncated_helper_answer_counts_once_and_is_not_returned(self):
        reply = {"usage": {"completion_tokens": 42}, "choices": [
            {"message": {"content": "half an answer"}, "finish_reason": "length"}]}
        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=reply))))
        with patch.object(model, "_client", client), self.assertRaises(model.OutputLimit):
            model.ask("test", [])
        self.assertEqual([event["output_tokens"] for event in self.events], [42])

    def test_snapshot_distinguishes_unfinished_stream_from_no_cost(self):
        meter = current_meter.get()
        with measure("test") as usage:
            self.assertEqual(meter.snapshot()["pending"], 1)
            usage.update(cost=.12, prompt_tokens=123)
        self.assertEqual(meter.snapshot(timeout=.1)["pending"], 0)
        self.assertEqual(meter.snapshot()["cost_usd"], .12)


class TerminalUsageTests(unittest.TestCase):
    def test_batch_waits_for_usage_and_discloses_timeout(self):
        from wingman import __main__

        with patch.object(__main__, "Loop") as factory, patch("sys.argv", ["wingman", "test"]), patch("builtins.print") as output:
            session = factory.return_value
            session.run.return_value = "done"
            session.halt.is_set.return_value = False
            session.meter.snapshot.return_value = {"pending": 1}
            __main__.main()
            session.meter.snapshot.assert_called_once_with(timeout=3)
            session.log.emit.assert_called_once_with("usage_incomplete", pending=1)
            output.assert_called_once_with("done")

    def test_batch_stop_skips_usage_wait(self):
        from wingman import __main__

        with patch.object(__main__, "Loop") as factory, patch("sys.argv", ["wingman", "test"]), patch("builtins.print"):
            session = factory.return_value
            session.halt.is_set.return_value = True
            session.meter.snapshot.return_value = {"pending": 0}
            __main__.main()
            session.meter.snapshot.assert_called_once_with(timeout=0)
            session.log.emit.assert_not_called()
