"""The tests folded in from the 2026-12-18 scripts (planner step, decide --profile, replay, pointing ground) and the
entry point, with fakes only: no model, no network, no run log is touched."""

import json
from argparse import Namespace

import httpx
import pytest

from eval.kit import __main__ as kit
from eval.kit import common, planner, providers, replay
from wingman import secrets
from wingman.live import spend

REPLY = '{"check": "form filled, results shown", "complete": false, "next": "pick the cheapest nonstop"}\n' \
        '{"action": "click", "label": "Select flight 1"}'


@pytest.fixture
def quiet(monkeypatch, tmp_path):
    monkeypatch.setattr(common, "machine", lambda: {"chip": "test", "ram_gb": 1})
    monkeypatch.setattr(common, "git_commit", lambda: "")
    secrets.use_backend(secrets.FakeKeychain({("wingman", "openai"): "sk-" + "proj-" + "q" * 40}))
    yield tmp_path
    secrets.use_backend(None)


def test_planner_step_sends_the_three_part_step_and_scores_it_through_the_owners_ledger(quiet, monkeypatch):
    sent = []

    def answer(request):
        sent.append(json.loads(request.content))
        events = [{"choices": [{"delta": {"content": REPLY}, "finish_reason": "stop"}]},
                  {"choices": [], "usage": {"prompt_tokens": 1500, "completion_tokens": 40,
                                            "prompt_tokens_details": {"cached_tokens": 1024}}}]
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    real = providers.Chat
    monkeypatch.setattr(providers, "Chat", lambda *a, **k: real(
        *a, **{**k, "http": httpx.Client(transport=httpx.MockTransport(answer)), "tls_check": lambda h: False}))
    out = quiet / "step.json"
    planner.cmd_step(Namespace(provider="openai", model="gpt-4.1-mini", variant="base", kinds="tail", n=2,
                               max_tokens=256, num_ctx=16384, keep_loaded=False, reasoning_effort=None, extra=None,
                               max_spend=0.25, max_calls=None, price=None, rpm=None, allow_inspected=[],
                               out=str(out), tag="t"))
    data = json.loads(out.read_text())
    s = data["summary"]["tail"]
    assert (s["n"], s["check_first"], s["usable"]) == (2, 2, 2) and s["cached_tokens_max"] == 1024
    assert len(sent) == 3  # one unrecorded warm-up, then the two trials
    roles = [m["role"] for m in sent[0]["messages"]]
    assert roles == ["system", "user", "user"] and "WHAT THE USER ASKED" in sent[0]["messages"][1]["content"]
    assert spend.ledger().calls == 3 and data["spend"]["calls"] == 3
    assert s["usd_per_step"] == pytest.approx(data["spend"]["usd"] / 3)


def test_planner_prefill_and_format_are_ollama_only():
    b = providers.body_ollama("m", [{"text": "volatile"}], 256, {"format": {"type": "object"}}, system="sys",
                              stable="stable", prefill='{"check":')
    assert [m["role"] for m in b["messages"]] == ["system", "user", "user", "assistant"]
    assert b["messages"][-1]["content"] == '{"check":' and b["format"] == {"type": "object"}
    with pytest.raises(SystemExit, match="needs Ollama"):
        planner.cmd_step(Namespace(provider="openai", variant="prefill"))


def test_planner_variants_come_from_the_measurement_script():
    cl = planner.scripts()
    m, fmt, pre = cl.build("w_line1", "tail", 0)
    assert 'Line 1, always: {"check"' in m[0]["content"] and fmt is None and pre is None
    assert cl.build("prefill", "newpage", 1)[2] == '{"check":'
    labels, best = cl.page_facts("tail", 0)
    assert "Select flight 1" in labels and best in range(1, 6)


def test_replay_keeps_recorded_prompts_out_of_the_repository_and_off_hosted_models(monkeypatch, tmp_path):
    from eval.kit import privacy

    with pytest.raises(SystemExit, match="inside the repository"):
        replay._check(Namespace(dir=str(common.REPO / "eval" / "scratch")))

    class Hosted:
        local = False

    class Settings:
        def profile(self, name):
            return Hosted()

    monkeypatch.setattr("wingman.config.load_settings", lambda *a, **k: Settings())
    with pytest.raises(SystemExit, match="local model only"):
        replay._check(Namespace(dir=str(tmp_path / "r")))
    assert privacy.touched() == []


def test_decide_profile_runs_local_profiles_only(quiet, monkeypatch):
    from eval.kit import decide_set

    class Hosted:
        local = False

    class Settings:
        def profile(self, name):
            return Hosted()

    monkeypatch.setattr("wingman.config.load_settings", lambda *a, **k: Settings())
    a = Namespace(realmodel=False, profile="some-hosted", provider=None, model=None, max_tokens=1000, max_spend=0.25,
                  max_calls=None, price=None, rpm=None, allow_inspected=[], out=str(quiet / "d.json"), tag="t")
    with pytest.raises(SystemExit, match="local profiles only"):
        decide_set.cmd_decide(a)


def test_the_entry_point_lists_tests_and_a_given_candidate(capsys):
    kit.main(["list", "--candidate", "ollama:some-local-model", "--candidate", "anthropic:some-model"])
    out = capsys.readouterr().out
    assert "planner step" in out and "pointing ground" in out and "replay" in out
    assert "planner step --provider ollama --model some-local-model" in out
    assert "decide --provider anthropic --model some-model --price IN,OUT" in out
    with pytest.raises(SystemExit):
        kit.main(["list", "--candidate", "nosuchprovider:x"])
