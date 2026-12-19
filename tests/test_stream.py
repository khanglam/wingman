import json
import unittest
from unittest.mock import patch

import httpx

from wingman import model


def chunk(**delta):
    return "data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n"


def tool(arguments, index=0):
    return chunk(tool_calls=[{"index": index, "id": str(index), "function": {"arguments": arguments}}])


class StreamTests(unittest.TestCase):
    def open_stream(self, lines):
        def serve(request):
            return httpx.Response(200, content=(line.encode() for line in lines))

        client = self.enterContext(httpx.Client(transport=httpx.MockTransport(serve)))
        self.enterContext(patch.object(model, "_client", client))
        self.enterContext(patch.object(model, "_key", "test"))
        return model.stream("test", [], [])

    def test_single_call_executes_before_stream_closes(self):
        consumed = []

        def lines():
            yield chunk(content="Checking")
            yield chunk(tool_calls=[{"index": 0, "function": {"name": "look"}}])
            yield tool('{"why":"a }')
            yield tool(' in a string"}')
            consumed.append("end")
            yield "data: [DONE]\n"

        events = self.open_stream(lines())
        self.assertEqual(next(events), ("preview", "Checking"))
        kind, call = next(events)
        self.assertEqual(kind, "call")
        self.assertEqual(call["function"]["name"], "look")
        self.assertEqual(consumed, [])
        self.assertEqual(next(events)[1]["tool_calls"], [call])

    def test_disconnect_after_dispatch_does_not_retry(self):
        events = self.open_stream([chunk(tool_calls=[{"index": 0, "function": {"name": "look"}}]), tool("{}")])
        self.assertEqual(next(events)[0], "call")
        with self.assertRaisesRegex(RuntimeError, "incomplete"):
            next(events)

    def test_done_marker_does_not_validate_truncated_text(self):
        events = self.open_stream([chunk(content="Only the start"),
                                   'data: {"choices":[{"finish_reason":"length"}]}\n', "data: [DONE]\n"])
        self.assertEqual(next(events), ("preview", "Only the start"))
        with self.assertRaises(model.OutputLimit):
            next(events)

    def test_finish_text_appears_before_complete_arguments(self):
        start = {"index": 0, "id": "reply", "function": {"name": "finish", "arguments": '{"summary":"First'}}
        events = self.open_stream([chunk(tool_calls=[start]), tool(' sentence."}'), "data: [DONE]\n"])
        self.assertEqual(next(events), ("preview", "First"))
        calls = [item for kind, item in events if kind == "call"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"summary": "First sentence."})
