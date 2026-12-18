"""The decision point (wingman/decide.py): the table and the gate with no model, parsing, hand back, and (marker
realmodel, not in the default run) the measured set against local qwen4."""

import json
import re
from pathlib import Path

import pytest

from wingman import author, decide
from wingman.decide import Decision, asks_question, gate, hand_back, hand_back_kind, parse, table

CASES = json.loads((Path(__file__).parent / "data" / "decide_cases.json").read_text())


class FakeClient:
    def __init__(self, reply='{"kind": "act"}'):
        self.reply, self.calls = reply, []

    def complete(self, system, text, *a, **k):
        self.calls.append((system, text))
        return self.reply


# ------------------------------------------------------------------------------------------------------- the table

@pytest.mark.parametrize("text,task,control", [
    ("stop", "Clear my inbox", "stop"), ("Stop.", "", "stop"), ("please pause", "x", "pause"),
    ("hold on", "x", "pause"), ("resume", "x", "resume"), ("keep going", "x", "resume")])
def test_control_words_are_control_with_no_call(text, task, control):
    d = decide.decide(text, FakeClient(), task=task)
    assert (d.kind, d.control, d.called) == ("control", control, False)


def test_resume_with_no_task_is_not_control():
    assert table("resume", "") is None


@pytest.mark.parametrize("text", ["stop doing that and open Notes", "pause the video", "cancel my 3pm meeting"])
def test_control_words_inside_a_request_are_not_control(text):
    assert table(text, "Clear my inbox") is None


@pytest.mark.parametrize("text", ["watch me", "let me show you", "Okay, watch me do it.", "watch how I do it"])
def test_watch_me_as_the_whole_message_is_teach(text):
    d = table(text, "Play the game")
    assert d.kind == "teach" and d.shown


def test_remember_is_teach_with_the_lesson():
    d = table("remember that the login is at the bottom", "")
    assert d.kind == "teach" and d.lesson == "The login is at the bottom."
    assert table("from now on use the search box", "x").kind == "teach"


def test_watch_me_mid_sentence_is_not_teach_from_the_table():
    assert table("watch me play and tell me who wins", "") is None
    assert not decide.WORDS.teach.search("watch me play and tell me who wins")


@pytest.mark.parametrize("text", ["ok", "Thanks!", "good job", "yep", "perfect."])
def test_a_bare_acknowledgement_during_a_task_is_a_noop(text):
    d = table(text, "Clear my inbox")
    assert (d.kind, d.noop) == ("act", True)


def test_an_acknowledgement_with_no_task_is_not_a_noop():
    assert table("thanks", "") is None


@pytest.mark.parametrize("text", ["scroll down", "please scroll up a bit", "go back", "open amazon.com.",
                                  "click Save", "open Safari", "new tab"])
def test_instant_requests_are_act_with_no_call(text):
    client = FakeClient('{"kind": "answer"}')
    d = decide.decide(text, client)
    assert d.kind == "act" and not d.called and "instant" in d.why and not client.calls


def test_a_long_or_tasky_click_is_not_instant():
    assert table("click the blue one and then fill in the form", "") is None
    assert table("open the settings and turn on dark mode", "") is None


# -------------------------------------------------------------------------------------------------------- the gate

def test_a_running_task_always_calls():
    client = FakeClient('{"kind": "teach"}')
    d = decide.decide("use the search box instead", client, task="Find a flight", last=["click a", "type b"])
    assert d.kind == "teach" and d.called and d.why == "a task is running"
    assert "TASK RUNNING: Find a flight" in client.calls[0][1] and "- type b" in client.calls[0][1]


def test_no_task_and_no_gate_is_act_with_no_call():
    client = FakeClient('{"kind": "answer"}')
    d = decide.decide("Play a game of chess against the computer on this page", client)
    assert (d.kind, d.called, d.why) == ("act", False, "no call needed") and not client.calls


@pytest.mark.parametrize("text,why", [
    ("Play this whack-a-mole game", "a timed task or a program"),
    ("click as soon as it turns green", "a timed task or a program"),
    ("write a script that fills the form", "a timed task or a program"),
    ("grind in this game until I stop you", "something that goes on"),
    ("practise typing for 20 minutes", "something that goes on"),
    ("tell me when the download finishes", "something to wait for"),
    ("what does this error say?", "a question"),
    ("can you check what time my flight is?", "a question"),
    ("do you remember what I asked you earlier?", "a question"),
    ("I want to show you how I file expenses", "teaching words"),
    ("are you in a loop?", "a question"),
    ("I think you're stuck", "about the assistant"),
])
def test_the_gate_fires(text, why):
    assert gate(text) == why


def test_a_follow_up_to_the_previous_request_fires():
    assert gate("do the same for Bob", previous="Email Alice the report") == "a follow-up to the previous request"
    assert gate("do the same for Bob") == ""


@pytest.mark.parametrize("text", ["Play a game of chess against the computer on this page",
                                  "Open Calculator and work out 37 times 12", "Do my taxes in TurboTax",
                                  "Book a table for two on OpenTable tonight"])
def test_ordinary_requests_do_not_fire(text):
    assert gate(text) == ""


def test_the_gate_and_table_match_the_measured_set():
    """Every case the measured run decided with no call, or with no gate, still is (the research's gate3)."""
    for c in CASES:
        t = table(c["text"], c["task"])
        if t is not None:
            assert t.kind in (c["kind"] if isinstance(c["kind"], list) else [c["kind"]]), c
        elif not gate(c["text"], c["task"], c["previous"]):
            assert c["kind"] == "act" or (isinstance(c["kind"], list) and "act" in c["kind"]), c
            assert not c["timed"] and not c["ongoing"] and not c["wait"], c


# ---------------------------------------------------------------------------------------------- asks_question fix

@pytest.mark.parametrize("text", ["Do my taxes in TurboTax", "do the reaction time test", "Do it again",
                                  "can you do the dishes?"])
def test_do_as_an_order_is_not_a_question(text):
    assert not asks_question(text) and not author.asks_question(text)


@pytest.mark.parametrize("text", ["do you remember my password?", "Do any of these work?", "did that fail?",
                                  "does the shop open at 9?", "what time is it", "can you tell me the score"])
def test_questions_are_still_questions(text):
    assert asks_question(text) and author.asks_question(text)


def test_author_uses_the_one_definition():
    assert author.ASKS is decide.ASKS
    assert author.triage_hint("Do my taxes in TurboTax") == ""


# ---------------------------------------------------------------------------------------------------- parsing

def test_attributes_are_kept_only_with_act():
    d = parse('{"kind": "answer", "timed": true, "wait": true}', "x")
    assert (d.kind, d.timed, d.ongoing, d.wait) == ("answer", False, False, False)
    d = parse('{"kind": "act", "timed": true, "wait": "true"}', "x")
    assert d.timed and d.wait and not d.ongoing


def test_ongoing_is_kept_only_when_the_message_goes_on():
    reply = '{"kind": "act", "ongoing": true}'
    assert parse(reply, "farm gold for 30 minutes").ongoing
    assert parse(reply, "keep doing this and get better at it").ongoing
    assert not parse(reply, "win one game of chess").ongoing


@pytest.mark.parametrize("reply", ["", "no idea", '{"kind": "dance"}', '["act"]', '{"kind": null}'])
def test_anything_unclear_is_act(reply):
    assert parse(reply, "x").kind == "act"


def test_thinking_and_spellings_are_read():
    assert parse('<think>{"kind": "teach"}</think>{"kind": "About-Agent"}', "x").kind == "about_agent"


def test_wait_is_reported():
    d = decide.decide("tell me when Sam replies", FakeClient('{"kind": "act", "wait": true}'))
    assert d.kind == "act" and d.wait and d.called


def test_no_client_takes_a_call_as_act():
    d = decide.decide("what does this error say?", None)
    assert d.kind == "act" and not d.called and "no model" in d.why


def test_user_text_shapes():
    assert decide.user_text("hi") == "TASK RUNNING: none\nTHE USER SAID: hi"
    assert decide.user_text("again", previous="open X") == "PREVIOUS REQUEST: open X\nTHE USER SAID: again"
    many = decide.user_text("x", task="t", last=[f"a{i}" for i in range(9)])
    assert "- a4" not in many and "- a5" in many and "- a8" in many


# ------------------------------------------------------------------------------------------------------ the prompt

def test_the_prompt_stays_within_its_budget():
    """Measured prompt: 2,328 chars. Budget: 2,500 (about 7% over). Past it, re-run the realmodel set."""
    assert len(decide.SYSTEM) <= decide.PROMPT_BUDGET == 2500


def test_the_prompt_never_shows_a_false_attribute():
    """The model copies the examples: an attribute shown as false comes back on every reply."""
    assert not re.search(r'"(?:timed|ongoing|wait)"\s*:\s*false', decide.SYSTEM)
    assert all(k in decide.SYSTEM for k in decide.KINDS)


# ---------------------------------------------------------------------------------------------------- hand back

def test_hand_back_kind_reads_the_step_reply():
    assert hand_back_kind('{"hand_back": "about_agent"}') == "about_agent"
    assert hand_back_kind({"hand_back": "Teach"}) == "teach"
    assert hand_back_kind('{"action": {"kind": "click"}}') == ""
    assert hand_back_kind('{"hand_back": "answer"}') == ""
    assert hand_back_kind("not json") == "" and hand_back_kind(None) == ""
    assert "hand_back" in decide.HAND_BACK_LINE


def test_hand_back_redoes_an_act():
    d = hand_back(Decision("act", timed=True, why="no call needed"), "about_agent")
    assert (d.kind, d.timed, d.handed_back) == ("about_agent", False, True) and "no call needed" in d.why


def test_hand_back_refuses_other_kinds():
    with pytest.raises(ValueError):
        hand_back(Decision("act"), "answer")
    with pytest.raises(ValueError):
        hand_back(Decision("control", control="stop"), "teach")


# ------------------------------------------------------------------------------- the measured set, real model

def _ok_kind(case, kind):
    return kind in case["kind"] if isinstance(case["kind"], list) else kind == case["kind"]


@pytest.mark.realmodel
def test_the_measured_set_on_qwen4():
    """The bar (research, 2026-12): kinds 106/106, the triage set 15/15 (kind, timed, wait), long tasks 23/24
    (ongoing), corrections 16/16 (teach or not), the owner's three sentences right. Local Ollama only."""
    from dataclasses import replace as dc_replace
    from statistics import median

    from wingman.config import load_settings
    from wingman.models import make_client

    profile = load_settings().profile("qwen4")
    assert profile.provider == "ollama" and profile.local  # never a cloud call
    client = make_client(dc_replace(profile, max_tokens=1000))
    client.complete(decide.SYSTEM, decide.user_text("open Safari"))  # warm the prefix
    got = {c["id"]: decide.decide(c["text"], client, c["task"], c["previous"], c["last"]) for c in CASES}
    by = lambda src: [c for c in CASES if c["src"] == src]  # noqa: E731
    attr_ok = lambda c, a: c[a] is None or getattr(got[c["id"]], a) == c[a]  # noqa: E731
    kinds = sum(_ok_kind(c, got[c["id"]].kind) for c in CASES)
    triage = sum(_ok_kind(c, got[c["id"]].kind) and attr_ok(c, "timed") and attr_ok(c, "wait") for c in by("triage15"))
    long = sum(got[c["id"]].kind == "act" and got[c["id"]].ongoing == c["ongoing"] for c in by("long24"))
    told = sum((got[c["id"]].kind == "teach") == (c["kind"] == "teach") for c in by("told16"))
    owner = sum(_ok_kind(c, got[c["id"]].kind) for c in by("khang"))
    seconds = [d.seconds for d in got.values() if d.called]
    misses = [f"#{c['id']} want {c['kind']} got {got[c['id']]}" for c in CASES if not _ok_kind(c, got[c["id"]].kind)]
    print(f"\nkinds {kinds}/{len(CASES)}  triage15 {triage}/15  long24 {long}/24  told16 {told}/16  owner {owner}/3  "
          f"calls {len(seconds)}  median {median(seconds):.2f}s  max {max(seconds):.2f}s")
    for c in by("long24"):
        if got[c["id"]].ongoing != c["ongoing"]:
            print(f"   ongoing miss #{c['id']}: {c['text']}")
    assert misses == [] and kinds == len(CASES)
    assert (triage, told, owner) == (15, 16, 3) and long >= 23
