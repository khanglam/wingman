"""The kit's provider layer with fake transports only: no request leaves this machine, and no TLS handshake is made
(every Chat gets a fake tls_check). OpenRouter in particular is exercised only here."""

import json

import httpx
import pytest

from eval.kit import providers as P
from eval.kit.common import Ledger, SpendCapReached
from wingman import secrets

PNG = b"\x89PNG\r\n\x1a\nfake"
OR_KEY = "sk-" + "or-v1-" + "a" * 40
OAI_KEY = "sk-" + "proj-" + "b" * 40


@pytest.fixture(autouse=True)
def keychain(monkeypatch):
    for env in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_KEY", "GEMINI_API_KEY",
                "GOOGLE_API_KEY", "WINGMAN_EVAL_BLOCKED_HOSTS"):
        monkeypatch.delenv(env, raising=False)
    secrets.use_backend(secrets.FakeKeychain({("wingman", "openrouter"): OR_KEY, ("wingman", "openai"): OAI_KEY,
                                              ("wingman", "anthropic"): "sk-" + "ant-" + "c" * 30}))
    yield
    secrets.use_backend(None)


def never_called(host):
    raise AssertionError(f"TLS check must not run for {host}")


def sse(*events, done=True):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + ("data: [DONE]\n\n" if done else "")
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


class Recorder:
    def __init__(self, respond):
        self.respond, self.requests = respond, []

    def __call__(self, request: httpx.Request):
        self.requests.append(request)
        return self.respond(request)

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))


OR_STREAM = [
    {"choices": [{"delta": {"content": "cli"}}]},
    {"choices": [{"delta": {"content": "ck"}, "finish_reason": "stop"}]},
    {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 2, "cost": 0.0}},
]


def test_openrouter_request_shape_and_stream():
    rec = Recorder(lambda r: sse(*OR_STREAM))
    net = {}
    chat = P.Chat("openrouter", "nvidia/nemotron-3.5-super-vl:free", http=rec.client(), tls_check=lambda h: False,
                  network=net, ledger=Ledger(0.25))
    r = chat.call([{"text": "Reply with exactly `click` if the box is green, otherwise `wait`."}, P.image_part(PNG, origin="synthetic")],
                  2, {"temperature": 0}, watch="click")
    req = rec.requests[0]
    assert str(req.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {OR_KEY}"
    assert req.headers["x-openrouter-title"] == "Wingman"
    body = json.loads(req.content)
    assert body["model"] == "nvidia/nemotron-3.5-super-vl:free"
    assert body["max_tokens"] == 2 and "max_completion_tokens" not in body
    assert body["stream"] is True and body["usage"] == {"include": True}
    img = body["messages"][0]["content"][1]["image_url"]["url"]
    assert img.startswith("data:image/png;base64,")
    assert r["text"] == "click" and r["tin"] == 120 and r["tout"] == 2
    assert r["cost"] == 0.0 and "t_click" in r and r["t_click"] >= r["ttft"]
    assert net == {"openrouter.ai": "public roots verify (not inspected)"}


def test_openrouter_paid_model_needs_a_price_and_is_charged_by_the_owners_ledger():
    from wingman.live import spend

    stream = OR_STREAM[:2] + [{"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 3,
                                                        "cost": 0.00042}}]
    rec = Recorder(lambda r: sse(*stream))
    with pytest.raises(P.Refused, match="--price"):  # the ledger cannot reserve a call it cannot price
        P.Chat("openrouter", "google/gemini-flash-lite", http=rec.client(), tls_check=lambda h: False)
    ledger = Ledger(0.25)
    chat = P.Chat("openrouter", "google/gemini-flash-lite", price=(0.1, 0.4), http=rec.client(),
                  tls_check=lambda h: False, ledger=ledger)
    r = chat.call([{"text": "x"}], 2)
    want = 900 * 0.1 / 1e6 + 3 * 0.4 / 1e6
    assert r["cost"] == pytest.approx(want) and r["provider_cost"] == pytest.approx(0.00042)
    assert ledger.spent == pytest.approx(want)
    assert spend.ledger().today() == pytest.approx(want) and spend.ledger().calls == 1
    assert spend.ledger().task_spend()["by"][0]["role"] == "evaluation"


def test_blocked_host_is_refused_before_any_connection(monkeypatch):
    monkeypatch.setenv("WINGMAN_EVAL_BLOCKED_HOSTS", "openrouter.ai, example.org")
    rec = Recorder(lambda r: pytest.fail("no request may be sent"))
    net = {}
    with pytest.raises(P.Refused, match="WINGMAN_EVAL_BLOCKED_HOSTS"):
        P.Chat("openrouter", "google/gemma-4-31b-it:free", http=rec.client(), tls_check=never_called, network=net)
    assert "refused" in net["openrouter.ai"] and rec.requests == []


def test_inspected_host_is_refused_unless_allowed():
    net = {}
    with pytest.raises(P.Refused, match="--allow-inspected openrouter.ai"):
        P.Chat("openrouter", "m:free", http=Recorder(lambda r: sse()).client(), tls_check=lambda h: True, network=net)
    assert net["openrouter.ai"].startswith("refused: HTTPS inspected")
    net = {}
    P.Chat("openrouter", "m:free", http=Recorder(lambda r: sse()).client(), tls_check=lambda h: True,
           allow_inspected=["openrouter.ai"], network=net)
    assert net["openrouter.ai"] == "inspected, allowed by --allow-inspected"


def test_allowing_another_host_does_not_allow_this_one():
    with pytest.raises(P.Refused):
        P.Chat("openai", "gpt-4.1-mini", http=Recorder(lambda r: sse()).client(), tls_check=lambda h: True,
               allow_inspected=["openrouter.ai"])


def test_local_providers_skip_the_guard_and_need_no_key():
    chat = P.Chat("ollama", "minicpm-v4.6", tls_check=never_called,
                  http=Recorder(lambda r: httpx.Response(200, content=b"")).client())
    assert chat.key == "" and chat.price == (0.0, 0.0)


def test_missing_key_is_refused(monkeypatch):
    secrets.use_backend(secrets.FakeKeychain({}))
    with pytest.raises(P.Refused, match="no key for openrouter"):
        P.Chat("openrouter", "m:free", http=Recorder(lambda r: sse()).client(), tls_check=lambda h: False)


def test_google_key_comes_from_the_environment_only(monkeypatch):
    with pytest.raises(P.Refused, match="GEMINI_API_KEY"):
        P.Chat("google", "gemini-flash-lite", price=(0.1, 0.4), http=Recorder(lambda r: sse()).client(),
               tls_check=lambda h: False)
    monkeypatch.setenv("GEMINI_API_KEY", "g" * 30)
    assert P.Chat("google", "gemini-flash-lite", price=(0.1, 0.4), http=Recorder(lambda r: sse()).client(),
                  tls_check=lambda h: False).key == "g" * 30


def test_unknown_price_is_refused_so_the_cap_can_work():
    with pytest.raises(P.Refused, match="--price"):
        P.Chat("anthropic", "claude-haiku-5-5", http=Recorder(lambda r: sse()).client(), tls_check=lambda h: False)


def test_openai_body_is_the_one_measured_on_2026_12_17():
    rec = Recorder(lambda r: sse({"choices": [{"delta": {"content": "wait"}, "finish_reason": "stop"}]},
                                 {"choices": [], "usage": {"prompt_tokens": 48, "completion_tokens": 1}}))
    chat = P.Chat("openai", "gpt-4.1-mini", http=rec.client(), tls_check=lambda h: False)
    r = chat.call([{"text": "p"}, P.image_part(PNG, origin="synthetic")], 2, {"temperature": 0})
    body = json.loads(rec.requests[0].content)
    assert body["max_completion_tokens"] == 2 and body["temperature"] == 0
    assert body["stream_options"] == {"include_usage": True} and "usage" not in body
    assert r["cost"] == pytest.approx(48 * 0.40 / 1e6 + 1 * 1.60 / 1e6)


def test_the_runs_own_cap_stops_before_the_call_that_would_pass_it():
    usage = {"choices": [], "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0}}  # $0.40 a call
    ledger = Ledger(1.00)
    chat = P.Chat("openai", "gpt-4.1-mini", ledger=ledger, http=Recorder(lambda r: sse(usage)).client(),
                  tls_check=lambda h: False)
    chat.call([{"text": "x"}], 2)
    chat.call([{"text": "x"}], 2)
    with pytest.raises(SpendCapReached):
        chat.call([{"text": "x"}], 2)  # 0.80 spent + 0.40 largest > 1.00
    assert ledger.spent == pytest.approx(0.80) and ledger.calls == 2


def test_error_bodies_are_redacted():
    leak = httpx.Response(401, content=f'{{"error": "bad key {OR_KEY}"}}'.encode())
    chat = P.Chat("openrouter", "m:free", http=Recorder(lambda r: leak).client(), tls_check=lambda h: False)
    r = chat.call([{"text": "x"}], 2)
    assert OR_KEY not in r["error"] and "[key hidden]" in r["error"]


def test_anthropic_stream_and_system_slot():
    events = [{"type": "message_start", "message": {"usage": {"input_tokens": 300}}},
              {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "click"}},
              {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1}}]
    rec = Recorder(lambda r: sse(*events, done=False))
    chat = P.Chat("anthropic", "claude-haiku-5-5", price=(1.0, 5.0), http=rec.client(), tls_check=lambda h: False)
    r = chat.call([{"text": "p"}, P.image_part(PNG, origin="synthetic")], 4, system="be brief")
    body = json.loads(rec.requests[0].content)
    assert str(rec.requests[0].url) == "https://api.anthropic.com/v1/messages"
    assert body["system"] == "be brief" and body["messages"][0]["content"][1]["type"] == "image"
    assert r["text"] == "click" and (r["tin"], r["tout"]) == (300, 1)
    assert r["cost"] == pytest.approx(300 / 1e6 + 5 / 1e6)


def test_google_stream(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g" * 30)
    events = [{"candidates": [{"content": {"parts": [{"text": "wait"}]}, "finishReason": "STOP"}],
               "usageMetadata": {"promptTokenCount": 260, "candidatesTokenCount": 1}}]
    rec = Recorder(lambda r: sse(*events, done=False))
    chat = P.Chat("google", "gemini-flash-lite", price=(0.1, 0.4), http=rec.client(), tls_check=lambda h: False)
    r = chat.call([{"text": "p"}, P.image_part(PNG, origin="synthetic")], 4)
    assert ":streamGenerateContent?alt=sse" in str(rec.requests[0].url)
    assert rec.requests[0].headers["x-goog-api-key"] == "g" * 30
    assert r["text"] == "wait" and r["tin"] == 260


def test_ollama_cloud_and_local_ndjson():
    lines = [{"message": {"content": "cl"}}, {"message": {"content": "ick"}},
             {"done": True, "prompt_eval_count": 105, "eval_count": 2, "total_duration": 9_000_000}]
    resp = lambda r: httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())  # noqa: E731
    secrets.use_backend(secrets.FakeKeychain({("wingman", "ollama-cloud"): "o" * 30}))
    rec = Recorder(resp)
    chat = P.Chat("ollama-cloud", "qwen3-vl:235b-cloud", price=(0.0, 0.0), http=rec.client(),
                  tls_check=lambda h: False)
    r = chat.call([{"text": "p"}, P.image_part(PNG, origin="synthetic")], 3)
    assert str(rec.requests[0].url) == "https://ollama.com/api/chat"
    body = json.loads(rec.requests[0].content)
    assert body["messages"][0]["images"] and body["options"]["num_predict"] == 3 and body["think"] is False
    assert r["text"] == "click" and r["tin"] == 105 and r["server_ms"]["total_duration"] == 9.0


def test_openrouter_free_models_are_paced_at_the_free_tier_rate():
    chat = P.Chat("openrouter", "google/gemma-4-26b-a4b-it:free", http=Recorder(lambda r: sse(*OR_STREAM)).client(),
                  tls_check=lambda h: False)
    assert chat.min_interval == pytest.approx(60 / P.FREE_RPM)
    paid = P.Chat("openrouter", "google/gemini-flash-lite", price=(0.1, 0.4), http=Recorder(lambda r: sse()).client(),
                  tls_check=lambda h: False)
    assert paid.min_interval == 0


def test_pacing_spaces_the_sends(monkeypatch):
    clock = {"t": 100.0}
    slept = []
    monkeypatch.setattr(P.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(P.time, "sleep", lambda s: (slept.append(s), clock.__setitem__("t", clock["t"] + s)))
    chat = P.Chat("openrouter", "m:free", http=Recorder(lambda r: sse(*OR_STREAM)).client(), tls_check=lambda h: False)
    chat.call([{"text": "x"}], 2)
    chat.call([{"text": "x"}], 2)
    assert slept == [pytest.approx(3.0)]


def test_max_calls_stops_at_the_daily_quota():
    ledger = Ledger(1.0, max_calls=2)
    chat = P.Chat("openrouter", "m:free", ledger=ledger, rpm=10_000, http=Recorder(lambda r: sse(*OR_STREAM)).client(),
                  tls_check=lambda h: False)
    chat.call([{"text": "x"}], 2)
    chat.call([{"text": "x"}], 2)
    with pytest.raises(SpendCapReached, match="max-calls 2"):
        chat.call([{"text": "x"}], 2)
