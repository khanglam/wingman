"""Changes after two failed real runs on a reaction-time page (docs/experiments.md, 2026-12-17 09:24 and
09:30): a deep write can never think for minutes without code; a follow-up ("try again") carries the previous request; and a repair that
repeats a search which found nothing is not run. Fakes only: no desktop, no model server."""

import json
import threading
import time

import httpx
import numpy as np
import pytest

from fakes import FakeApp, FakeModel, live_session, make_world, run_until_idle
from wingman import author, grounding
from wingman.config import ModelProfile, Settings
from wingman.develop import develop
from wingman.memory import RunLog
from wingman.models import Usage, make_client
from wingman.pixels import WindowFrame
from wingman.sims import SimClock
from wingman.skills import Skill, SkillStore

COLORS = {"blue": (43, 135, 209), "red": (206, 38, 54), "green": (75, 219, 106)}


class ReactionPage:
    """A reaction test as an app and a pixel source: a box that says "Click to start" (blue); a click turns it red
    ("Wait for green"), 3 s later green ("Click!"), and a click then shows the time (blue again)."""

    def __init__(self, clock):
        self.clock = clock
        self.color = "blue"
        self.red_at = None
        self.app = FakeApp(name="Google Chrome", pid=42, on_observe=self._tick)
        self.app.add("AXHeading", "Reaction Time Test")
        self.box = self.app.add("AXStaticText", "Click to start", handler=self._start)
        self.app.handlers["Click!"] = self._hit
        self.app.add("AXHeading", "Statistics")

    def _start(self, app, action):
        self.box.label, self.color, self.red_at = "Wait for green", "red", self.clock()

    def _hit(self, app, action):
        self.box.label, self.color = "312 ms", "blue"

    def _tick(self, app):
        if self.box.label == "Wait for green" and self.clock() - self.red_at >= 3.0:
            self.box.label, self.color = "Click!", "green"

    # pixel source
    def window(self, pid):
        return (0.0, 0.0, 100.0, 100.0)

    def grab(self, pid, region=None):
        rgb = np.full((100, 100, 3), (250, 250, 250), dtype=np.uint8)
        rgb[:70, :] = COLORS[self.color]  # the box fills 70 % of the window
        return WindowFrame(rgb, 0.0, 0.0, 100.0, 100.0, 0.0)


def triage_and_verify(kind="routine", verdicts=None, goals=None):
    """A deliberate model: triage says `kind` (ready), giving `goals[i]` as goal on the i-th triage that was shown a
    previous request; the verifier answers from `verdicts` (default: done)."""
    verdicts = list(verdicts or [])
    goals = list(goals or [])

    def reply(system, text):
        if system == author.TRIAGE_SYSTEM:
            out = {"kind": kind, "reason": "fake", "ready": True, "setup": ""}
            if "PREVIOUS REQUEST" in text and goals:
                out["goal"] = goals.pop(0)
            return json.dumps(out)
        if system == author.VERIFY_SYSTEM:
            ok = verdicts.pop(0) if verdicts else True
            return json.dumps({"complete": ok, "evidence": "it shows the result", "missing": "" if ok else "no"})
        return '{"lessons": []}'

    return FakeModel(reply, name="deliberate")


def events(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def reaction_session(tmp_path, passes, coder, deliberate=None, **settings):
    clock = SimClock()
    page = ReactionPage(clock)
    sess, brain, logs = live_session(tmp_path, passes, page.app, coder=coder,
                                     deliberate=deliberate or triage_and_verify(), **settings)
    page.clock = sess.clock
    sess.pixels = page
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    return sess, brain, logs, page


CLICK_ONCE = '```python\ndef run(w):\n    w.click(w.find(text="Click")[0])\n    w.done("clicked")\n```'
CLICK_BOX = '```python\ndef run(w):\n    w.click(w.find(role="StaticText")[0])\n    w.done("clicked")\n```'
GIVES_UP = '```python\ndef run(w):\n    w.note("looking")\n    w.fail("not yet")\n```'
REQUEST = "Try the reaction time test on this page and get the best score you can"


# ---------------------------------------------------------------- 2. the deep coder cannot burn minutes


class Thinker:
    """A streaming client that thinks (and never writes code) until it is cancelled; each chunk moves a fake clock
    one second and counts one thinking token, when it reports them."""

    def __init__(self, clock, reports=True, code_after=None):
        self.profile = ModelProfile(name="deep", provider="ollama", model="m", think="low")
        self.clock, self.reports, self.code_after = clock, reports, code_after
        self.last_usage = None
        self.cancelled = threading.Event()

    def complete(self, system, text, image_jpeg=None):
        raise AssertionError("a streaming client is streamed")

    def stream(self, system, text, image_jpeg=None, cancel=None, *, stable="", temperature=None):
        self.last_usage = usage = Usage()
        n = 0
        while not cancel.is_set():
            n += 1
            self.clock.now += 1.0
            time.sleep(0.002)
            if self.code_after is not None and n >= self.code_after:
                yield "```python\ndef run(w):\n" if n == self.code_after else "    w.done('x')\n"
                if n > self.code_after + 80:
                    yield "```\n"
                    return
                continue
            if self.reports:
                usage.thinking_tokens = n
            yield ""
        self.cancelled.set()


def bounded(client, clock, tokens=0, seconds=0.0):
    return author.Interruptible(client, lambda: (lambda: False), author.CodeLimits(tokens, seconds, clock))


def test_a_deep_call_thinking_past_its_token_budget_is_aborted_at_once():
    clock = SimClock()
    thinker = Thinker(clock)
    started = time.monotonic()
    with pytest.raises(author.Overrun, match=r"thought for \d+ tokens without starting the program"):
        bounded(thinker, clock, tokens=50).complete("s", "t")
    assert time.monotonic() - started < 2.0 and 50 <= clock.now < 90
    assert thinker.cancelled.wait(1.0)  # the stream was cancelled: a local server stops generating


def test_without_thinking_counts_the_call_is_bounded_by_time():
    clock = SimClock()
    thinker = Thinker(clock, reports=False)
    started = time.monotonic()
    with pytest.raises(author.Overrun, match=r"no line of code after \d+ s"):
        bounded(thinker, clock, tokens=50, seconds=60).complete("s", "t")
    assert time.monotonic() - started < 2.0 and 60 <= clock.now < 100 and thinker.cancelled.wait(1.0)


def test_once_the_code_has_started_the_limits_no_longer_apply():
    clock = SimClock()
    reply = bounded(Thinker(clock, code_after=5), clock, seconds=20).complete("s", "t")
    assert reply.startswith("```python\ndef run(w):") and clock.now > 80


def test_an_aborted_deep_write_hands_over_to_the_fast_coder():
    clock = SimClock()
    app = FakeApp(name="Counter")
    app.add("AXButton", "Add")
    deep = bounded(Thinker(clock), clock, tokens=50)
    fast = FakeModel(['```python\ndef run(w):\n    w.click(w.find(role="Button", text="Add")[0])\n'
                      '    w.done("added")\n```'], name="fast")
    logs, records = [], []
    dev = develop(fast, "press Add", lambda memory: make_world(app), 4, deep=deep, coder_first="deep",
                  log=logs.append, record=records.append)
    assert dev.success and dev.deep_off
    assert [a.coder for a in dev.attempts] == ["deep", "fast"]
    assert dev.attempts[0].problem.startswith("stopped before any code: it thought for")
    assert fast.prompts[0][0] == author.WRITE_SYSTEM
    assert "ABOUT YOUR LAST REPLY" not in fast.prompts[0][1]  # the deep coder's overrun is not the fast one's fault
    assert any(l.startswith("⏱  the deep coder was stopped after") for l in logs)
    assert records[0]["ended"] == "aborted"


def test_the_session_gives_the_deep_coder_its_limits_from_the_settings(tmp_path):
    sess, _, _ = live_session(tmp_path, [], FakeApp(), coder=FakeModel([]), coder_think_tokens=1234,
                              coder_first_code_seconds=45)
    assert sess.skills.coder_deep is None  # none given
    from wingman.live.skill_driver import SkillDriver

    driver = SkillDriver(sess, coder=FakeModel([]), coder_deep=FakeModel([], name="deep"))
    assert (driver.coder_deep.limits.think_tokens, driver.coder_deep.limits.first_code_seconds) == (1234, 45)
    assert Settings().coder_think_tokens == 2500 and Settings().coder_first_code_seconds == 60


def test_ollama_counts_streamed_thinking_apart_from_the_answer():
    chunks = [{"message": {"role": "assistant", "content": "", "thinking": "Let"}},
              {"message": {"role": "assistant", "content": "", "thinking": " me"}},
              {"message": {"role": "assistant", "content": "", "thinking": " see"}},
              {"message": {"role": "assistant", "content": "ok"}},
              {"message": {"role": "assistant", "content": ""}, "done": True, "eval_count": 4,
               "prompt_eval_count": 9, "done_reason": "stop"}]
    body = "".join(json.dumps(c) + "\n" for c in chunks).encode()
    t = httpx.MockTransport(lambda r: httpx.Response(200, headers={"content-type": "application/x-ndjson"},
                                                     content=body))
    client = make_client(ModelProfile(name="q", provider="ollama", model="m", json_mode=False, think="low"), t)
    assert client.complete("s", "u") == "ok"
    assert client.last_usage.thinking_tokens == 3 and client.last_usage.output_tokens == 4


# ---------------------------------------------------------------- 3. follow-ups carry the conversation


COUNT_TO = ('```python\ndef run(w):\n    while not w.has_text("Count {n}"):\n'
            '        w.click(w.find(role="Button", text="Add")[0])\n        w.wait_change(timeout=1)\n'
            '    w.done("Count {n}")\n```')


def counter():
    app = FakeApp(name="Counter")

    def bump(a, action):
        a.elements[1].label = f"Count {int(a.elements[1].label.split()[-1]) + 1}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app


def test_a_follow_up_is_resolved_to_a_self_contained_goal_used_everywhere(tmp_path):
    first, follow, goal = ("keep clicking Add until it says Count 3", "Can you try again now, up to 6 this time?",
                           "keep clicking Add until it says Count 6")
    deliberate = triage_and_verify(goals=[goal])
    coder = FakeModel([COUNT_TO.format(n=3), COUNT_TO.format(n=6)])
    app = counter()
    sess, brain, logs = live_session(tmp_path, [], app, coder=coder, deliberate=deliberate, triage_always=True)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text(first)
    run_until_idle(sess)
    sess.submit_text(follow)
    run_until_idle(sess)

    triaged = [t for s, t in deliberate.prompts if s == author.TRIAGE_SYSTEM]
    assert "PREVIOUS REQUEST" not in triaged[0]
    assert triaged[1].startswith(f"TASK: {follow}\n\nPREVIOUS REQUEST (asked before this task): {first} (routine; it "
                                 "ended: it shows the result)")
    assert coder.prompts[1][1].startswith(f"REQUEST: {goal}\n")  # the coder works on the goal, not the sentence
    verified = [t for s, t in deliberate.prompts if s == author.VERIFY_SYSTEM]
    assert verified[-1].startswith(f"REQUEST: {goal}\n")
    assert app.elements[1].label == "Count 6" and f"💭 taken as: {goal}" in logs
    assert sess.skills.last_score["request"] == goal
    saved = sorted(s.request for s in SkillStore(tmp_path).all())
    assert saved == [first, goal]  # saved under the goal, never "Can you try again now ..."
    t = [e for e in events(tmp_path / "run.jsonl") if e["event"] == "triage"][-1]
    assert t["goal"] == goal and t["previous"].startswith(first)


def test_a_follow_up_that_restates_a_known_request_replays_its_skill(tmp_path):
    first = "keep clicking Add until it says Count 3"
    deliberate = triage_and_verify(goals=[first])
    coder = FakeModel([COUNT_TO.format(n=3)])
    app = counter()
    sess, brain, logs = live_session(tmp_path, [], app, coder=coder, deliberate=deliberate, triage_always=True)
    sess.submit_text(first)
    run_until_idle(sess)
    app.elements[1].label = "Count 0"  # the page was reset
    sess.submit_text("do that again please")
    run_until_idle(sess)
    assert len(coder.prompts) == 1 and any(l.startswith("⚡ I know this one:") for l in logs)
    assert app.elements[1].label == "Count 3"


def test_triage_reads_a_goal_only_after_a_previous_request():
    def says(reply):
        return FakeModel(lambda system, text: reply)

    restated = '{"kind": "routine", "reason": "r", "goal": "play the reaction test"}'
    assert author.triage(says(restated), "try again", "APP: Chrome", previous="play the reaction test").goal == \
        "play the reaction test"
    assert author.triage(says(restated), "try again", "APP: Chrome").goal == ""  # standalone: the user's words
    old = '{"kind": "routine", "reason": "r"}'  # a reply from before goals: as today
    assert author.triage(says(old), "try again", "APP: Chrome", previous="x") == author.Triage("routine", "r")
    same = '{"kind": "steps", "reason": "r", "goal": "Open  the menu"}'
    assert author.triage(says(same), "open the menu", previous="x").goal == ""  # equal to the request
    assert "PREVIOUS REQUEST" not in author.TRIAGE_SYSTEM and len(author.TRIAGE_PREVIOUS) < 300  # kept short


# ---------------------------------------------------------------- 4. a repair must use the evidence


NO_HEADING = ('```python\ndef run(w):\n    heads = w.find(role="Heading")\n    if not heads:\n'
              '        w.fail("no test box heading")\n    w.click(heads[0])\n    w.done("clicked")\n```')
NO_HEADING_AGAIN = ('```python\ndef run(w):\n    w.note("trying again")\n    heads = w.find(role="Heading")\n'
                    '    if not heads:\n        w.fail("still no heading")\n    w.click(heads[-1])\n'
                    '    w.done("clicked")\n```')
NO_HEADING_THIRD = NO_HEADING_AGAIN.replace("trying again", "third try")
USES_THE_BUTTON = ('```python\ndef run(w):\n    w.click(w.find(role="Button", text="Add")[0])\n'
                   '    w.done("added")\n```')


def test_a_repeated_search_that_found_nothing_is_refused_then_written_afresh_by_the_deep_coder():
    app = counter()
    runs = []

    def new_world(memory):
        if memory is not None:
            runs.append(1)
        return make_world(app)

    fast = FakeModel([NO_HEADING, NO_HEADING_AGAIN, NO_HEADING_THIRD], name="fast")
    deep = FakeModel([USES_THE_BUTTON], name="deep")
    logs = []
    dev = develop(fast, "press Add", new_world, 6, deep=deep, coder_first="fast", log=logs.append)
    assert dev.success and len(runs) == 2  # the first program and the fresh one ran; the two repeats did not
    ended = [a.problem.split(":")[0] if a.result is None else ("done" if a.result.success else "failed")
             for a in dev.attempts]
    assert ended == ["failed", "not run", "not run", "done"]
    refusal = dev.attempts[1].problem
    assert refusal.startswith('not run: it repeats the search that found nothing: line 3: w.find(role="Heading") '
                              "after the same actions found nothing in any of its 1 reads in the last run")
    repair = fast.prompts[2][1]  # the fast coder is told exactly that, once
    assert fast.prompts[2][0] == author.REPAIR_SYSTEM and "PROBLEM: not run: it repeats the search" in repair
    system, fresh = deep.prompts[0]
    assert system == author.WRITE_SYSTEM and "YOUR PROGRAM" not in fresh
    assert "ABOUT YOUR LAST REPLY: earlier programs for this failed" in fresh and "not run: it repeats" in fresh
    assert any(l.startswith("⚠️  the routine was not run: it repeats a search that found nothing") for l in logs)
    assert "   (it repeated it again: the next program is written afresh)" in logs


REGION = "cx - 50, cy - 50, 100, 100"
CLICK_AND_POLL = f"""def run(w):
    win = w.window()
    cx, cy = win[0] + win[2] // 2, win[1] + win[3] // 2
    w.click_at(cx, cy)
    for i in range(100):
        grid = w.pixels({REGION})
        if grid.count("green") > 100:
            w.click_at(cx, cy)
            w.done("clicked")
        w.wait(0.1)
    w.fail("never green")
"""


def test_the_comparison_matches_the_same_colour_in_the_same_region_literal_or_expression():
    tally = {'"green"': [100, 0], '"red"': [100, 0], '"blue"': [100, 100]}
    same = CLICK_AND_POLL.replace("w.wait(0.1)", "w.wait(0.05)")
    [problem] = grounding.repeated_empty_searches(same, CLICK_AND_POLL, tally, {})
    assert problem == (f'line 7: grid.count("green") on w.pixels({REGION}) after the same actions matched 0 of 100 '
                       "times in the last run")
    inline = CLICK_AND_POLL.replace('grid.count("green")', f'w.pixels({REGION}).count("green")')
    assert grounding.repeated_empty_searches(inline, CLICK_AND_POLL, tally, {})
    assert not grounding.repeated_empty_searches(CLICK_AND_POLL.replace(REGION, "cx - 100, cy - 100, 200, 200"),
                                                 CLICK_AND_POLL, tally, {})  # another region: not a repeat
    assert not grounding.repeated_empty_searches(CLICK_AND_POLL.replace('"green"', '"blue"'), CLICK_AND_POLL, tally,
                                                 {})  # a colour that was there
    literal = CLICK_AND_POLL.replace(REGION, "10, 20, 30, 40")
    assert grounding.repeated_empty_searches(literal.replace("w.wait(0.1)", "w.wait(0.2)"), literal, tally, {})


def test_the_failed_run_facts_lead_with_what_was_there():
    w = make_world(FakeApp())
    w._searched('"green"', False)
    w.pixel_colors.update({"blue": 92, "white": 5, "black": 3})
    assert w.pixel_report() == ('YOUR PIXEL SEARCHES: the regions you captured showed blue 92 %, white 5 %, black 3 %; '
                                '"green" matched 0 of 1 times')


# The rule refuses only a repair in which nothing that could change the search's outcome has changed. On the reaction
# page "green matched 0 times" because the click before the search never started the test: the right repair changes
# that click and keeps the green search.
TALLY = {'"green"': [100, 0], '"blue"': [100, 100]}


def test_a_same_search_after_the_same_actions_is_refused():
    repeat = CLICK_AND_POLL.replace("w.wait(0.1)", "w.wait(0.05)").replace('w.fail("never green")', 'w.fail("no")')
    assert grounding.repeated_empty_searches(repeat, CLICK_AND_POLL, TALLY, {})
    assert grounding.actions_before(CLICK_AND_POLL)[0] == (4, "click_at(cx, cy)")


def test_a_same_search_after_a_different_action_runs():
    moved = CLICK_AND_POLL.replace("    w.click_at(cx, cy)\n    for", "    w.click_at(cx, cy - 120)\n    for")
    assert moved != CLICK_AND_POLL and not grounding.repeated_empty_searches(moved, CLICK_AND_POLL, TALLY, {})
    added = CLICK_AND_POLL.replace("    for i", "    w.key(\"space\")\n    for i")
    assert not grounding.repeated_empty_searches(added, CLICK_AND_POLL, TALLY, {})  # one more action before it
    find_old = 'def run(w):\n    w.click_at(1, 2)\n    w.find(role="Heading")\n    w.fail("x")\n'
    find_new = 'def run(w):\n    w.click_at(5, 2)\n    w.find(role="Heading")\n    w.fail("x")\n'
    tally = {grounding.find_key(role="Heading"): [3, 0]}
    assert grounding.repeated_empty_searches(find_old.replace('"x"', '"y"'), find_old, {}, tally)
    assert not grounding.repeated_empty_searches(find_new, find_old, {}, tally)


def test_in_develop_a_repair_that_changes_the_action_before_the_search_is_run():
    app = counter()
    runs = []

    def new_world(memory):
        if memory is not None:
            runs.append(1)
        return make_world(app)

    fixed = ('```python\ndef run(w):\n    w.click(w.find(role="Button", text="Add")[0])\n'
             '    heads = w.find(role="Heading")\n    if not heads:\n        w.fail("still no heading")\n'
             '    w.done("x")\n```')
    fast = FakeModel([NO_HEADING, fixed], name="fast")
    dev = develop(fast, "press Add", new_world, 2)
    assert len(runs) == 2 and dev.attempts[1].result is not None  # it ran (and failed for its own reason)
    assert not dev.attempts[1].problem.startswith("not run")
