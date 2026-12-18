"""One spend authority and what a hosted call may carry, with fake transports only (nothing leaves this machine).

Every hosted call of the kit goes through Wingman's own spend ledger (wingman.live.spend), so the owner's hourly and
daily caps stop an evaluation run too, and the run's own --max-spend / --max-calls is a tighter limit on top."""

import json

import httpx
import pytest

from eval.kit import privacy
from eval.kit import providers as P
from eval.kit.common import Ledger, SpendCapReached
from wingman import secrets
from wingman.live import spend

PNG = b"\x89PNG\r\n\x1a\nfake"
USAGE_40C = {"choices": [], "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0}}  # $0.40 at gpt-4.1-mini


@pytest.fixture(autouse=True)
def keychain(monkeypatch):
    for env in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "WINGMAN_EVAL_BLOCKED_HOSTS"):
        monkeypatch.delenv(env, raising=False)
    secrets.use_backend(secrets.FakeKeychain({("wingman", "openai"): "sk-" + "proj-" + "k" * 40}))
    yield
    secrets.use_backend(None)


class Counting:
    def __init__(self, body=USAGE_40C):
        self.body, self.sent = body, 0

    def __call__(self, request):
        self.sent += 1
        events = [{"choices": [{"delta": {"content": "wait"}, "finish_reason": "stop"}]}, self.body]
        data = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, content=data.encode(), headers={"content-type": "text/event-stream"})

    def chat(self, ledger=None, model="gpt-4.1-mini"):
        return P.Chat("openai", model, ledger=ledger, tls_check=lambda h: False,
                      http=httpx.Client(transport=httpx.MockTransport(self)))


def test_a_kit_run_stops_at_its_own_limit_before_sending():
    t = Counting()
    ledger = Ledger(1.00)
    chat = t.chat(ledger)
    chat.call([{"text": "x"}], 2)
    chat.call([{"text": "x"}], 2)
    with pytest.raises(SpendCapReached, match="--max-spend") as got:
        chat.call([{"text": "x"}], 2)  # 0.80 spent + the dearest call so far (0.40) > 1.00
    assert got.value.cap == "run" and t.sent == 2
    assert ledger.spent == pytest.approx(0.80) and spend.ledger().today() == pytest.approx(0.80)


def test_a_kit_run_stops_at_its_own_call_limit():
    t = Counting({"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 1}})
    chat = t.chat(Ledger(5.0, max_calls=1))
    chat.call([{"text": "x"}], 2)
    with pytest.raises(SpendCapReached, match="max-calls 1"):
        chat.call([{"text": "x"}], 2)
    assert t.sent == 1


def test_a_kit_run_stops_at_the_owners_hourly_cap_even_under_its_own_limit():
    t = Counting()
    spend.ledger().set_caps(hourly=0.50, soft=0.25, daily=10.0)
    ledger = Ledger(100.0)  # the run's own limit is far away
    chat = t.chat(ledger)
    chat.call([{"text": "x"}], 2)  # $0.40: the hour now holds 0.40 of 0.50
    with pytest.raises(SpendCapReached, match="hourly cap") as got:
        chat.call([{"text": "y" * 2_000_000}], 2)  # its reservation (~$0.23) could pass the hourly cap
    assert got.value.cap == "hourly" and t.sent == 1
    assert ledger.sent == 1 and ledger.pending == pytest.approx(0.0)  # the refused call holds nothing


def test_a_kit_run_stops_at_the_owners_daily_cap():
    t = Counting()
    spend.ledger().set_caps(hourly=5.0, soft=5.0, daily=0.30)
    chat = t.chat(Ledger(None))
    chat.call([{"text": "x"}], 2)  # $0.40: past today's $0.30
    with pytest.raises(SpendCapReached, match="today's cap") as got:
        chat.call([{"text": "x"}], 2)
    assert got.value.cap == "daily" and t.sent == 1


def test_a_chat_with_no_run_limit_still_goes_through_the_owners_ledger():
    t = Counting()
    t.chat().call([{"text": "x"}], 2)
    assert spend.ledger().calls == 1 and spend.ledger().today() == pytest.approx(0.40)


def test_the_day_total_includes_kit_spend(tmp_path):
    """The kit's charge lands in <home>/spend.json, so the app (another process reading the same record) counts it."""
    record = tmp_path / "spend.json"
    spend.use(spend.Spend(path=record))
    t = Counting({"choices": [], "usage": {"prompt_tokens": 10_000, "completion_tokens": 100}})
    ledger = Ledger(0.25)
    t.chat(ledger).call([{"text": "x"}], 200)
    want = 10_000 * 0.40 / 1e6 + 100 * 1.60 / 1e6
    assert ledger.spent == pytest.approx(want)
    app = spend.Spend(path=record)  # what a Wingman process started now reads
    assert app.today() == pytest.approx(want) and app.last_hour() == pytest.approx(want)
    assert ledger.record()["owner_day_usd"] == pytest.approx(want, abs=1e-4)


def test_a_server_refusal_bills_nothing_and_frees_the_reservation():
    chat = P.Chat("openai", "gpt-4.1-mini", ledger=Ledger(0.25), tls_check=lambda h: False,
                  http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500, content=b"down"))))
    r = chat.call([{"text": "x"}], 2)
    assert r["cost"] == 0.0 and spend.ledger().calls == 0 and spend.ledger().reserved() == 0.0
    assert chat.ledger.pending == pytest.approx(0.0)


def test_free_openrouter_models_are_not_charged():
    secrets.use_backend(secrets.FakeKeychain({("wingman", "openrouter"): "sk-" + "or-v1-" + "z" * 40}))
    t = Counting({"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 1, "cost": 0}})
    chat = P.Chat("openrouter", "m:free", rpm=10_000, tls_check=lambda h: False,
                  http=httpx.Client(transport=httpx.MockTransport(t)))
    assert chat.call([{"text": "x"}], 2)["cost"] == 0.0 and spend.ledger().calls == 0


# ------------------------------------------------------------------------------------------------ privacy
def test_a_hosted_call_refuses_a_live_screen_capture_or_an_unlabelled_image():
    t = Counting()
    chat = t.chat(Ledger(1.0))
    for part in ({"image": PNG, "mime": "image/png", "origin": "screen"}, {"image": PNG, "mime": "image/png"}):
        with pytest.raises(privacy.PrivateInput):
            chat.call([{"text": "x"}, part], 2)
    assert t.sent == 0 and spend.ledger().calls == 0
    chat.call([{"text": "x"}, P.image_part(PNG, origin="synthetic")], 2)
    chat.call([{"text": "x"}, P.image_part(PNG, origin="recorded-for-eval")], 2)
    assert t.sent == 2


def test_reading_the_run_logs_bars_every_hosted_call_in_the_process(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    (runs / "20261218-000000").mkdir(parents=True)
    log = runs / "20261218-000000" / "log.jsonl"
    log.write_text('{"prompt": "what was on the screen"}\n')
    monkeypatch.setattr(privacy, "run_log_dirs", lambda: [runs.resolve()])
    elsewhere = tmp_path / "case.txt"
    elsewhere.write_text("a synthetic case")
    privacy.read_input(elsewhere)
    t = Counting()
    chat = t.chat(Ledger(1.0))
    chat.call([{"text": "x"}], 2)  # nothing private read yet
    text = privacy.read_input(log)
    with pytest.raises(privacy.PrivateInput, match="run logs"):
        chat.call([{"text": text}], 2)
    with pytest.raises(privacy.PrivateInput):
        chat.call([{"text": "an unrelated synthetic prompt"}], 2)
    assert t.sent == 1


def test_a_part_naming_the_run_logs_is_refused(tmp_path, monkeypatch):
    runs = (tmp_path / "runs").resolve()
    monkeypatch.setattr(privacy, "run_log_dirs", lambda: [runs])
    with pytest.raises(privacy.PrivateInput):
        privacy.check_hosted([{"text": "x", "path": str(runs / "a" / "log.jsonl")}])
    with pytest.raises(privacy.PrivateInput):
        privacy.check_hosted([{"text": f"see {runs}/a/log.jsonl"}])


def test_local_models_may_replay_recorded_prompts(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "p.txt").write_text("recorded prompt")
    monkeypatch.setattr(privacy, "run_log_dirs", lambda: [runs.resolve()])
    privacy.read_input(runs / "p.txt")
    lines = [{"message": {"content": "ok"}}, {"done": True, "prompt_eval_count": 3, "eval_count": 1}]
    resp = httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())
    chat = P.Chat("ollama", "local-model", http=httpx.Client(transport=httpx.MockTransport(lambda r: resp)))
    assert chat.call([{"text": "recorded prompt"}, {"image": PNG, "mime": "image/png", "origin": "screen"}], 2)[
        "text"] == "ok"


def test_the_page_test_never_runs_a_hosted_model(monkeypatch, tmp_path):
    from argparse import Namespace

    from eval.kit import common, wrappers

    monkeypatch.setattr(common, "machine", lambda: {"chip": "test", "ram_gb": 1})  # no sysctl, no git
    monkeypatch.setattr(common, "git_commit", lambda: "")
    monkeypatch.setattr(wrappers.subprocess, "run", lambda *a, **k: pytest.fail("no script may start"))
    a = Namespace(yes_window=True, trials=1, overlap=1, gating=False, goal="auto", load35b=False, models="openai",
                  out=str(tmp_path / "r.json"), tag="t")
    wrappers.cmd_page(a)
    notes = json.loads((tmp_path / "r.json").read_text())["notes"]
    assert any("live screen captures" in n for n in notes)


def _ollama_answer(request):
    lines = [{"message": {"content": "ok"}}, {"done": True, "prompt_eval_count": 1000, "eval_count": 10}]
    return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


@pytest.mark.parametrize("model,host", [("qwen3-vl:235b-cloud", "127.0.0.1:11434"), ("local-model", "10.0.0.7:11434")])
def test_an_ollama_model_that_leaves_the_mac_is_a_hosted_call(monkeypatch, model, host):
    monkeypatch.setenv("OLLAMA_HOST", host)
    http = httpx.Client(transport=httpx.MockTransport(_ollama_answer))
    with pytest.raises(P.Refused, match="--price"):
        P.Chat("ollama", model, http=http)
    chat = P.Chat("ollama", model, price=(1.0, 2.0), http=http, ledger=Ledger(1.0))
    with pytest.raises(privacy.PrivateInput):
        chat.call([{"text": "x"}, {"image": PNG, "mime": "image/png", "origin": "screen"}], 2)
    r = chat.call([{"text": "x"}], 16)
    assert r["cost"] == pytest.approx(1000 * 1.0 / 1e6 + 10 * 2.0 / 1e6) and spend.ledger().calls == 1


def test_a_call_interrupted_before_any_answer_still_releases_or_charges(monkeypatch):
    def boom(request):
        raise KeyboardInterrupt

    chat = P.Chat("openai", "gpt-4.1-mini", ledger=Ledger(1.0), tls_check=lambda h: False,
                  http=httpx.Client(transport=httpx.MockTransport(boom)))
    with pytest.raises(KeyboardInterrupt):
        chat.call([{"text": "x"}], 2)
    # as main's client: an interrupt (not an error) is charged its estimate; nothing stays reserved
    assert spend.ledger().reserved() == 0.0 and chat.ledger.pending == pytest.approx(0.0)
    assert spend.ledger().calls == 1


def test_a_client_error_status_is_charged_as_answered_only_below_400():
    for status, charged in ((302, 1), (429, 0)):
        spend.use(spend.Spend())
        chat = P.Chat("openai", "gpt-4.1-mini", ledger=Ledger(1.0), tls_check=lambda h: False,
                      http=httpx.Client(transport=httpx.MockTransport(lambda r, s=status: httpx.Response(s))))
        chat.call([{"text": "x"}], 2)
        assert spend.ledger().calls == charged and spend.ledger().reserved() == 0.0
