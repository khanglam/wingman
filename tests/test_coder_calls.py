"""How develop() treats the coder's calls: a reply cut off at the token limit asks for a shorter program instead of
reporting a missing or broken one, a program returned unchanged is asked for once more at a higher temperature,
and each attempt's log entry carries the call's finish, tokens and seconds. Fakes only."""

from fakes import FakeApp, make_world
from wingman.develop import CUT_OFF, SAME_PROGRAM, develop
from wingman.live.headless import _write_attempts
from wingman.models import ModelError, Usage
from wingman.sims import SimClock


def fence(code: str) -> str:
    return f"```python\n{code}\n```"


GOOD = fence('def run(w):\n    while not w.has_text("Count 2"):\n        w.click(w.find(text="Add")[0])\n'
             '        w.wait_change(timeout=1)\n    w.done("Count 2")')
STUCK = fence('def run(w):\n    w.fail("stuck")\n')


class Coder:
    """A coder whose client reports usage and takes a temperature. Each reply: (text, finish) or an exception."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []  # (system, text, temperature)
        self.last_usage = None

    def complete(self, system, text, image_jpeg=None, *, stable="", temperature=None):
        self.calls.append((system, text, temperature))
        reply, finish = self.replies.pop(0)
        self.last_usage = Usage(input_tokens=900, output_tokens=4000 if finish == "length" else 300, finish=finish,
                                total_s=12.5)
        if isinstance(reply, Exception):
            raise reply
        return reply


def counter():
    app = FakeApp(name="Counter")
    state = {"n": 0}

    def bump(a, action):
        state["n"] += 1
        a.elements[1].label = f"Count {state['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app, state


def loop(app, coder, attempts=3, **kw):
    clock = SimClock()
    return develop(coder, "count to 2", lambda memory: make_world(app, clock=clock, memory=memory), attempts, **kw)


def test_a_cut_off_reply_asks_for_a_shorter_program_not_for_a_missing_one():
    app, state = counter()
    truncated = '```python\ndef run(w):\n    while not w.has_text("Count 2"):\n        w.click(w.find('
    records = []
    coder = Coder([(truncated, "length"), (GOOD, "stop")])
    dev = loop(app, coder, record=records.append)
    assert dev.success and state["n"] == 2
    assert dev.attempts[0].result is None and dev.attempts[0].problem == CUT_OFF  # the fragment was never run
    second = coder.calls[1][1]
    assert f"ABOUT YOUR LAST REPLY: {CUT_OFF}" in second and "no `def run(w):`" not in second
    assert "SyntaxError" not in second
    assert records[0]["ended"] == "cut off" and records[0]["finish"] == "length"
    assert records[0]["output_tokens"] == 4000 and records[0]["call_seconds"] == 12.5


def test_a_cut_off_repair_is_told_too_and_a_model_error_after_a_cut_is_retried():
    app, _ = counter()
    coder = Coder([(STUCK, "stop"), (ModelError("hit max_tokens before writing any text"), "length"),
                   (GOOD, "stop")])
    dev = loop(app, coder)
    assert dev.success and [a.problem for a in dev.attempts][1] == CUT_OFF
    assert f"PROBLEM: {CUT_OFF}" in coder.calls[2][1]  # repairing the last complete program
    other = Coder([(ModelError("connection refused"), "stop")])
    dev = loop(app, other)
    assert not dev.success and dev.problem == "the coder model did not answer (connection refused)"


def test_the_same_program_is_asked_for_once_more_at_the_retry_temperature():
    app, _ = counter()
    logs = []
    coder = Coder([(STUCK, "stop"), (STUCK, "stop"), (GOOD, "stop")])
    dev = loop(app, coder, log=logs.append)
    assert dev.success and len(dev.attempts) == 2  # the retry belongs to the second attempt
    assert [c[2] for c in coder.calls] == [None, None, 0.7]
    assert coder.calls[2][1].count(SAME_PROGRAM) == 1
    assert any("the same program again: asking once more" in line for line in logs)
    cold = Coder([(STUCK, "stop"), (STUCK, "stop"), (GOOD, "stop")])
    dev = loop(app, cold, retry_temperature=None)
    assert [c[2] for c in cold.calls] == [None, None, None] and dev.attempts[1].problem == (
        "the same program was returned again")


def test_kept_attempt_files_show_the_coder_calls_usage(tmp_path):
    import json

    record = {"event": "routine_attempt", "goal": "g", "ended": "cut off", "problem": CUT_OFF, "code": "",
              "finish": "length", "input_tokens": 900, "output_tokens": 4000, "call_seconds": 12.5}
    (tmp_path / "run.jsonl").write_text(json.dumps(record) + "\n")
    _write_attempts(tmp_path)
    text = (tmp_path / "routines" / "attempt-01.py").read_text()
    assert "# coder call: finish length, tokens in 900 / out 4000, 12.5 s" in text
