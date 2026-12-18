"""Prompts for the slow models carry what they need, and their sloppy replies are read correctly."""

import json
from dataclasses import replace

import pytest

from fakes import FakeModel
from wingman import author
from wingman.config import ModelProfile, Settings
from wingman.models import ModelError
from wingman.routines import API_DOC

STEPS = [{"action": {"kind": "click"}, "target": {"role": "AXButton", "label": "New Note", "index": 0}},
         {"action": {"kind": "type", "text": "groceries"}, "target": {"role": "AXTextField", "label": "Title", "index": 0}}]


def test_write_routine_prompt_has_api_rules_screen_request_and_history():
    model = FakeModel(["Sure!\n```python\ndef run(w):\n    w.done('ok')\n```\nHope it helps."])
    code = author.write_routine(model, "play tic tac toe until you win", '[1] Button (empty) x=10 y=10', "Google Chrome",
                                tried=["[Chrome] Clicking “X” -> ok"], lessons=["(Google Chrome) Reset starts a new game"])
    assert code == "def run(w):\n    w.done('ok')\n"
    system, text = model.prompts[0]
    assert API_DOC in system
    for rule in ("def run(w)", "after EVERY action", "Never assume", "ids change", "w.wait_change()", "w.fail(",
                 "Never loop forever", "ONE ```python block", "Finished"):
        assert rule in system, rule
    for part in ("REQUEST: play tic tac toe until you win", "APP: Google Chrome", "[1] Button (empty)",
                 "ALREADY TRIED", "Clicking “X”", "Reset starts a new game"):
        assert part in text, part


def test_repair_prompt_numbers_the_lines_and_shows_problem_trace_and_screen():
    model = FakeModel(["```python\ndef run(w):\n    w.done('fixed')\n```"])
    code = author.repair_routine(model, "count to 3", "def run(w):\n    x = [][1]\n",
                                 "IndexError: list index out of range (line 2 of the routine)",
                                 ["click [1] Button -> ok"], "[1] Button label=\"Add\"", "Notes")
    assert "fixed" in code
    system, text = model.prompts[0]
    assert "fixing a program" in system and API_DOC in system
    assert "  2|     x = [][1]" in text and "PROBLEM: IndexError" in text and "click [1] Button -> ok" in text
    assert 'label="Add"' in text


def test_a_reply_without_a_program_is_an_error():
    with pytest.raises(author.AuthorError):
        author.write_routine(FakeModel(["I cannot see the screen."]), "x", "", "")


@pytest.mark.parametrize("reply, reusable, params", [
    ('{"reusable": true, "name": "Make Note", "description": "Create a note", "params": {"title": "groceries"}}',
     True, {"title": "groceries"}),
    ('<think>hmm</think>```json\n{"reusable": "yes", "name": "make_note", "params": {"title": "groceries", '
     '"folder": "Work"}}\n```', True, {"title": "groceries"}),  # Work never appears in the steps
    ('It is a game, so "reusable": false.', False, {}),
    ("no idea", False, {}),
])
def test_generalize_reads_sloppy_replies(reply, reusable, params):
    model = FakeModel([reply])
    got = author.generalize(model, "make a note titled groceries", "Notes", STEPS)
    assert got["reusable"] is reusable and got["params"] == params
    assert got["name"] in ("make_note", "make_note_titled_groceries")
    text = model.prompts[0][1]
    assert 'type {"text": "groceries"} on TextField "Title"' in text and "REQUEST: make a note titled groceries" in text
    assert "a game" in model.prompts[0][0]


FACTS = [{"template": "On a.com, clicking “Start” works", "events": ["action 1: clicking “Start” -> ok"]},
         {"template": "On a.com, “Won!” is shown once it is done", "events": ["verifier: Won! shown"]}]


@pytest.mark.parametrize("reply, phrased", [
    ('{"lessons": [{"fact": 1, "text": "On a.com, “Start” begins the test"}, {"fact": 1, "text": "dup"}]}',
     {1: "On a.com, “Start” begins the test"}),
    ('<think>x</think>[{"fact": 2, "text": "On a.com, “Won!” means a win"}, {"fact": 9, "text": "out of range"}]',
     {2: "On a.com, “Won!” means a win"}),
    ('{"lessons": ["not an object", {"fact": "x", "text": "bad number"}]}', {}),
    ("nothing to learn", {}),
])
def test_phrase_lessons_reads_sloppy_replies(reply, phrased):
    model = FakeModel([reply])
    assert author.phrase_lessons(model, "win", "SUCCESS: won", FACTS) == phrased
    system, text = model.prompts[0]
    assert system == author.PHRASE_SYSTEM and "GOAL: win" in text
    assert "1. On a.com, clicking 'Start' works\n   seen: action 1: clicking 'Start' -> ok" in text


def test_same_meaning_reads_yes_or_no():
    assert author.same_meaning(FakeModel(["Yes."]), "a", "b") is True
    assert author.same_meaning(FakeModel(["<think>hm</think>no"]), "a", "b") is False
    assert author.same_meaning(FakeModel(['{"answer": "yes"}']), "a", "b") is True  # as qwen4-think replies


def test_role_clients_give_the_coder_room_and_plain_text():
    s = Settings()
    s.models = {"big": ModelProfile(name="big", provider="ollama", model="m", max_tokens=600),
                "omni": ModelProfile(name="omni", provider="ollama", model="o")}
    s.deliberate_model, s.coder_model = "big", ""
    made = []
    deliberate, coder = author.role_clients(s, log=lambda *_: None, factory=lambda p: made.append(p) or p)
    assert deliberate.json_mode is True and coder.json_mode is False and coder.max_tokens == 2048
    logs = []

    def factory(p):
        if p.name == "omni":  # a client that cannot be made
            raise ModelError("cannot be made")
        return p

    s.deliberate_model = "omni"
    s.coder_model = "big"
    deliberate, coder = author.role_clients(s, log=logs.append, factory=factory)
    assert deliberate is None and coder.name == "big" and "no deliberate model" in logs[0]
    assert replace(coder, max_tokens=600, json_mode=True) == s.models["big"]


def test_checker_clients_follow_the_triage_and_verify_settings():
    s = Settings()
    s.models = {"fast": ModelProfile(name="fast", provider="ollama", model="m"),
                "deep": ModelProfile(name="deep", provider="ollama", model="m", think="low"),
                "omni": ModelProfile(name="omni", provider="ollama", model="o")}
    s.live_model, s.deliberate_model = "fast", "deep"
    triage, verify = author.checker_clients(s, log=lambda *_: None, factory=lambda p: p)
    assert (triage.name, verify.name) == ("fast", "deep")  # defaults: reactive for triage, deliberate to verify
    s.verify_model = "fast"
    assert author.checker_clients(s, log=lambda *_: None, factory=lambda p: p)[1].name == "fast"
    s.live_model, logs = "omni", []

    def factory(p):
        if p.name == "omni":  # a client that cannot be made
            raise ModelError("cannot be made")
        return p

    triage, verify = author.checker_clients(s, log=logs.append, factory=factory)
    assert triage is None and verify.name == "fast" and "no separate triage model" in logs[0]


def test_the_session_verifies_with_the_verify_client_when_one_is_given(tmp_path):
    from fakes import FakeApp, live_session, run_until_idle

    app = FakeApp()
    app.add("AXButton", "Go")
    verifier = FakeModel([json.dumps({"complete": True, "evidence": "Go was pressed", "missing": ""})], name="v")
    deliberate = FakeModel(lambda s, t: '{"lessons": []}', name="d")
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}],
                                                [{"check": "done", "complete": True}]], app, deliberate=deliberate)
    sess.skills.verifier = verifier
    sess.submit_text("push go")  # "press go" names the one Go button: an instant click, with no pass to verify
    run_until_idle(sess)
    assert [s for s, _ in verifier.prompts] == [author.VERIFY_SYSTEM]
    assert all(s != author.VERIFY_SYSTEM for s, _ in deliberate.prompts)
    assert any(l.startswith("✅ Go was pressed") for l in logs)
