import json
import threading
import time

import httpx
import pytest

from wingman.config import BUILTIN_MODELS, ModelProfile
from wingman.models import (ANTHROPIC_FALLBACK_BETA, ModelError, Usage, check_reachable, cost_usd, make_client,
                            was_cut_off)


class Gated(httpx.SyncByteStream):
    """A response body that hands out its chunks one at a time: each chunk after the first waits for `step`."""

    def __init__(self, chunks: list[bytes], endless: bytes | None = None):
        self.chunks = chunks
        self.endless = endless
        self.sent = 0
        self.step = threading.Semaphore(0)
        self.closed = threading.Event()

    def __iter__(self):
        for i, chunk in enumerate(self.chunks):
            if i and not self.step.acquire(timeout=5):
                return
            self.sent += 1
            yield chunk
        while self.endless is not None and not self.closed.is_set():
            time.sleep(0.01)
            yield self.endless

    def close(self):
        self.closed.set()


def ndjson(*objs) -> list[bytes]:
    return [(json.dumps(o) + "\n").encode() for o in objs]


def sse(*objs, done: bool = False) -> list[bytes]:
    chunks = [f"data: {json.dumps(o)}\n\n".encode() for o in objs]
    return chunks + ([b"data: [DONE]\n\n"] if done else [])


def anthropic_sse(*events) -> list[bytes]:
    return [f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events]


def transport(*responses):
    seen = []
    queue = list(responses)

    def handler(request: httpx.Request):
        seen.append((str(request.url), dict(request.headers), json.loads(request.content)))
        r = queue.pop(0)
        return r() if callable(r) else r

    return seen, httpx.MockTransport(handler)


def streamed(body: Gated, ctype: str) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": ctype}, stream=body)


OLLAMA = ModelProfile(name="q", provider="ollama", model="m", json_mode=False)
OPENAI = ModelProfile(name="o", provider="openai", model="m", base_url="http://x/v1", json_mode=False)
CLAUDE = ModelProfile(name="c", provider="anthropic", model="claude-opus-5-5", api_key_env="ANTHROPIC_API_KEY",
                      effort="low", fallbacks="default", input_usd_per_mtok=4.0, output_usd_per_mtok=20.0)


def text_delta(text):
    return {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}


def claude_events(*texts, stop="end_turn", stop_details=None, output_tokens=7):
    return anthropic_sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 100, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        *[text_delta(t) for t in texts],
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_details": stop_details},
         "usage": {"output_tokens": output_tokens}},
        {"type": "message_stop"},
    )


CASES = {
    "ollama": (OLLAMA, "application/x-ndjson", lambda texts: ndjson(
        *[{"message": {"content": t}, "done": False} for t in texts],
        {"message": {"content": ""}, "done": True, "prompt_eval_count": 100, "eval_count": 7})),
    "openai": (OPENAI, "text/event-stream", lambda texts: sse(
        *[{"choices": [{"index": 0, "delta": {"content": t}}]} for t in texts],
        {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 7}}, done=True)),
    "anthropic": (CLAUDE, "text/event-stream", lambda texts: claude_events(*texts)),
}


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr("wingman.models.RETRY_WAIT", 0.0)


@pytest.mark.parametrize("provider", CASES)
def test_deltas_arrive_one_by_one_in_order_and_usage_is_recorded(provider):
    profile, ctype, chunks = CASES[provider]
    parts = chunks(["a", "b", "c"])
    first = parts.index(next(c for c in parts if b'"a"' in c)) + 1
    body = Gated([b"".join(parts[:first]), parts[first], b"".join(parts[first + 1:])])  # one chunk per delta
    _, t = transport(streamed(body, ctype))
    client = make_client(profile, t)
    got = []
    for delta in client.stream("s", "u"):
        got.append(delta)
        assert body.sent == len(got)  # each delta is handed on before the next chunk is even sent
        body.step.release()
    assert got == ["a", "b", "c"]
    u = client.last_usage
    assert (u.input_tokens, u.output_tokens) == (100, 7)
    assert 0 <= u.first_text_s <= u.total_s


ONE_DELTA = {
    "ollama": lambda t: ndjson({"message": {"content": t}, "done": False})[0],
    "openai": lambda t: sse({"choices": [{"index": 0, "delta": {"content": t}}]})[0],
    "anthropic": lambda t: anthropic_sse(text_delta(t))[0],
}


@pytest.mark.parametrize("provider", CASES)
def test_cancel_stops_mid_stream_and_closes_the_response(provider):
    profile, ctype, _ = CASES[provider]
    one = ONE_DELTA[provider]
    body = Gated([one("x"), one("y")], endless=one("more"))  # a model that never stops
    body.step.release()
    _, t = transport(streamed(body, ctype))
    cancel = threading.Event()
    it = make_client(profile, t).stream("s", "u", cancel=cancel)
    assert [next(it), next(it)] == ["x", "y"]
    cancel.set()
    started = time.monotonic()
    for _ in it:
        pass
    assert time.monotonic() - started < 0.5
    assert body.closed.wait(1.0)


def test_cancel_returns_while_the_server_is_still_reading_the_prompt():
    release = threading.Event()

    def slow():
        release.wait(5)  # like Ollama, no headers until the first token
        return httpx.Response(200, json={"message": {"content": "late"}, "done": True})

    _, t = transport(slow)
    cancel = threading.Event()
    threading.Timer(0.1, cancel.set).start()
    started = time.monotonic()
    assert list(make_client(OLLAMA, t).stream("s", "u", cancel=cancel)) == []
    assert time.monotonic() - started < 1.0
    release.set()


@pytest.mark.parametrize("provider", CASES)
def test_error_statuses_become_model_errors(provider):
    profile, _, _ = CASES[provider]
    seen, t = transport(httpx.Response(503, text="overloaded"), httpx.Response(503, text="overloaded"))
    with pytest.raises(ModelError, match="HTTP 503.*overloaded"):
        list(make_client(profile, t).stream("s", "u"))
    assert len(seen) == (1 if provider == "ollama" else 2)  # a cloud call is retried once; a local server's is not


def test_errors_inside_a_stream_become_model_errors():
    _, t = transport(streamed(Gated(ndjson({"error": "model crashed"})), "application/x-ndjson"))
    with pytest.raises(ModelError, match="model crashed"):
        make_client(OLLAMA, t).complete("s", "u")
    overloaded = anthropic_sse({"type": "error", "error": {"type": "overloaded_error", "message": "busy"}})
    _, t = transport(streamed(Gated(overloaded), "text/event-stream"))
    with pytest.raises(ModelError, match="overloaded_error: busy"):
        make_client(CLAUDE, t).complete("s", "u")


def test_complete_joins_the_stream():
    profile, ctype, chunks = CASES["openai"]
    body = Gated(chunks(["{", '"a": 1', "}"]))
    for _ in range(10):
        body.step.release()
    _, t = transport(streamed(body, ctype))
    assert make_client(profile, t).complete("s", "u") == '{"a": 1}'


def test_ollama_streams_without_json_format_when_json_mode_is_off():
    seen, t = transport(httpx.Response(200, json={"message": {"content": "{}"}, "done": True}))
    make_client(OLLAMA, t).complete("s", "u")
    body = seen[0][2]
    assert body["stream"] is True and "format" not in body and body["options"]["num_predict"] == 600


def test_openai_adapts_to_rejected_parameters_and_remembers():
    rejected_max = {"error": {"message": "Unsupported parameter: 'max_tokens' is not supported with this model. "
                                         "Use 'max_completion_tokens' instead.", "param": "max_tokens"}}
    rejected_temp = {"error": {"message": "Unsupported value: 'temperature' does not support 0.0 with this model.",
                               "param": "temperature"}}
    ok = lambda: streamed(Gated([b"".join(CASES["openai"][2](["hi"]))]), "text/event-stream")  # noqa: E731
    seen, t = transport(httpx.Response(400, json=rejected_max), httpx.Response(400, json=rejected_temp), ok, ok)
    client = make_client(OPENAI, t)
    assert client.complete("s", "u") == "hi"
    assert "max_tokens" in seen[0][2] and seen[1][2]["max_completion_tokens"] == 600 and "max_tokens" not in seen[1][2]
    assert "temperature" in seen[1][2] and "temperature" not in seen[2][2]
    assert client.complete("s", "u") == "hi"
    assert len(seen) == 4  # the second call went out already adapted
    assert "temperature" not in seen[3][2] and "max_completion_tokens" in seen[3][2]


def test_openai_does_not_retry_errors_it_cannot_fix():
    seen, t = transport(httpx.Response(400, json={"error": {"message": "model 'm' not found"}}))
    with pytest.raises(ModelError, match="not found"):
        make_client(OPENAI, t).complete("s", "u")
    assert len(seen) == 1


def test_openai_tolerates_server_quirks():
    chunks = [b": keep-alive\n\n", b"event: message\n", b'data:{"choices":[{"delta":{"role":"assistant"}}]}\n\n',
              b'data: {"choices":[{"delta":{"content":null,"reasoning_content":"hmm"}}]}\n\n',
              b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n', b"data: [DONE]\n\n"]
    _, t = transport(streamed(Gated([b"".join(chunks)]), "text/event-stream"))
    client = make_client(OPENAI, t)
    assert client.complete("s", "u") == "ok"
    assert client.last_usage.input_tokens is None  # this server reported no usage


def test_anthropic_request_sends_only_what_current_models_accept():
    seen, t = transport(streamed(Gated([b"".join(claude_events("ok"))]), "text/event-stream"))
    assert make_client(CLAUDE, t).complete("sys", "u", b"J") == "ok"
    url, headers, body = seen[0]
    assert url == "https://api.anthropic.com/v1/messages"
    assert headers["anthropic-version"] == "2026-10-21" and headers["anthropic-beta"] == ANTHROPIC_FALLBACK_BETA
    assert "temperature" not in body and "thinking" not in body
    assert body["output_config"] == {"effort": "low"} and body["fallbacks"] == "default"
    assert body["max_tokens"] == 16000 and body["stream"] is True


def test_anthropic_refusal_is_a_clear_model_error():
    events = claude_events(stop="refusal", stop_details={"type": "refusal", "category": "cyber"}, output_tokens=0)
    _, t = transport(streamed(Gated([b"".join(events)]), "text/event-stream"))
    with pytest.raises(ModelError, match=r"declined the request \(refusal, category cyber\)"):
        make_client(CLAUDE, t).complete("s", "u")


def test_anthropic_max_tokens_spent_thinking_is_a_clear_model_error():
    _, t = transport(streamed(Gated([b"".join(claude_events(stop="max_tokens"))]), "text/event-stream"))
    with pytest.raises(ModelError, match="max_tokens.*before writing any text"):
        make_client(CLAUDE, t).complete("s", "u")


def test_anthropic_drops_fallbacks_where_they_are_not_offered():
    error = {"type": "error",
             "error": {"type": "invalid_request_error", "message": "fallbacks: Extra inputs are not permitted"}}
    ok = lambda: streamed(Gated([b"".join(claude_events("ok"))]), "text/event-stream")  # noqa: E731
    seen, t = transport(httpx.Response(400, json=error), ok)
    assert make_client(CLAUDE, t).complete("s", "u") == "ok"
    assert "fallbacks" not in seen[1][2] and "anthropic-beta" not in seen[1][1]


def test_client_brain_yields_the_first_line_before_the_stream_ends():
    from wingman.live.brains import ClientBrain
    from wingman.live.protocol import lines

    body = Gated(ndjson({"message": {"content": '{"action": "wait"}\n{"act'}, "done": False},
                        {"message": {"content": 'ion": "done"}'}, "done": True}))
    _, t = transport(streamed(body, "application/x-ndjson"))
    brain = ClientBrain(make_client(ModelProfile(name="q", provider="ollama", model="m"), t))
    it = lines(brain.stream("s", "p", None, threading.Event()))
    assert next(it) == '{"action": "wait"}' and body.sent == 1
    body.step.release()
    assert list(it) == ['{"action": "done"}']


def test_cost_from_usage_and_profile():
    assert cost_usd(Usage(input_tokens=1_000_000, output_tokens=100_000), CLAUDE) == pytest.approx(6.0)
    assert cost_usd(Usage(input_tokens=5000, output_tokens=None), OLLAMA) == 0.0


def test_max_tokens_defaults_per_provider_and_builtin_claude_profile():
    assert ModelProfile(name="a", provider="anthropic", model="x").max_tokens == 16000
    assert ModelProfile(name="o", provider="ollama", model="x").max_tokens == 600
    assert ModelProfile(name="o", provider="ollama", model="x", max_tokens=99).max_tokens == 99
    claude = ModelProfile(name="claude", **BUILTIN_MODELS["claude"])
    assert claude.model == "claude-opus-5-5" and claude.effort == "low" and claude.fallbacks == "default"


def test_check_reachable_reads_model_lists_only(monkeypatch):
    def answer(status, body=None):
        return httpx.MockTransport(lambda r: httpx.Response(status, json=body or {}))

    assert check_reachable(CLAUDE, answer(200, {"id": "claude-opus-5-5"})).startswith("ready")
    assert check_reachable(CLAUDE, answer(404)) == "unknown model claude-opus-5-5"
    assert "rejected" in check_reachable(CLAUDE, answer(401))
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert "ANTHROPIC_API_KEY" in check_reachable(CLAUDE, answer(200))
    assert check_reachable(OPENAI, answer(200, {"data": [{"id": "m"}]})) == "ready"
    assert "not in its model list" in check_reachable(OPENAI, answer(200, {"data": [{"id": "other"}]}))
    assert "not pulled" in check_reachable(OLLAMA, answer(200, {"models": [{"name": "x"}]}))


def ollama_ok():
    return httpx.Response(200, json={"message": {"content": "ok"}, "done": True})


def test_ollama_sends_the_stable_text_as_its_own_message_before_the_image():
    seen, t = transport(ollama_ok(), ollama_ok())
    make_client(OLLAMA, t).complete("sys", "volatile", b"JPEG", stable="stable")
    messages = seen[1][2]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "user"]
    assert messages[1] == {"role": "user", "content": "stable"}
    assert messages[2]["content"] == "volatile" and len(messages[2]["images"]) == 1


def test_ollama_reads_a_new_stable_prefix_on_its_own_once():
    seen, t = transport(*[ollama_ok() for _ in range(5)])
    client = make_client(ModelProfile(name="q", provider="ollama", model="m", think=False), t)
    client.complete("sys", "pass 1", b"A", stable="stable")
    client.complete("sys", "pass 2", b"B", stable="stable")
    client.complete("sys", "pass 3", b"C", stable="stable, changed")
    bodies = [b for _, _, b in seen]
    assert [len(b["messages"]) for b in bodies] == [2, 3, 3, 2, 3]  # a prefix read, then only when it changes
    prime, full = bodies[0], bodies[1]
    assert prime["messages"] == full["messages"][:2] and "images" not in prime["messages"][1]
    assert prime["options"]["num_predict"] == 1 and "format" not in prime
    assert {k: v for k, v in prime["options"].items() if k != "num_predict"} == \
        {k: v for k, v in full["options"].items() if k != "num_predict"}  # same num_ctx: no model reload
    assert prime["think"] is False and prime["model"] == full["model"]


def test_unsplit_prompts_keep_their_old_shape():
    seen, t = transport(httpx.Response(200, json={"message": {"content": "ok"}, "done": True}))
    make_client(OLLAMA, t).complete("sys", "all of it", b"JPEG")
    assert [m["role"] for m in seen[0][2]["messages"]] == ["system", "user"]


def test_openai_orders_stable_text_then_volatile_text_then_image():
    seen, t = transport(httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}))
    make_client(OPENAI, t).complete("sys", "volatile", b"JPEG", stable="stable")
    content = seen[0][2]["messages"][1]["content"]
    assert [c["type"] for c in content] == ["text", "text", "image_url"]
    assert [c.get("text") for c in content[:2]] == ["stable", "volatile"]


def test_anthropic_puts_one_cache_breakpoint_after_the_stable_text():
    seen, t = transport(streamed(Gated([b"".join(claude_events("ok"))]), "text/event-stream"))
    make_client(CLAUDE, t).complete("sys", "volatile", b"JPEG", stable="stable")
    body = seen[0][2]
    content = body["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "stable", "cache_control": {"type": "ephemeral"}}
    assert [c["type"] for c in content[1:]] == ["image", "text"] and "cache_control" not in content[2]
    assert body["system"] == [{"type": "text", "text": "sys"}]  # one breakpoint covers the system prompt too


def test_anthropic_cache_usage_and_cost():
    events = anthropic_sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 100, "cache_read_input_tokens": 2000,
                                                        "cache_creation_input_tokens": 0, "output_tokens": 1}}},
        text_delta("ok"),
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 50}})
    _, t = transport(streamed(Gated([b"".join(events)]), "text/event-stream"))
    client = make_client(ModelProfile(name="claude", **BUILTIN_MODELS["claude"]), t)
    client.complete("s", "u", stable="stable")
    u = client.last_usage
    assert (u.input_tokens, u.cache_read_tokens, u.cache_write_tokens) == (2100, 2000, 0)
    assert cost_usd(u, client.profile) == pytest.approx((100 * 4.0 + 2000 * 0.2 + 50 * 20.0) / 1e6)


def test_client_brain_passes_the_stable_part_through():
    from wingman.live.brains import ClientBrain

    seen, t = transport(ollama_ok(), ollama_ok())
    brain = ClientBrain(make_client(ModelProfile(name="q", provider="ollama", model="m"), t))
    assert list(brain.stream("sys", "volatile", None, threading.Event(), stable="stable")) == ["ok"]
    assert [m["content"] for m in seen[1][2]["messages"]] == ["sys", "stable", "volatile"]

    class OldClient:  # a client without stream() or the stable keyword still gets the whole prompt
        profile = ModelProfile(name="f", provider="ollama", model="m")

        def complete(self, system, text, image):
            return text

    assert list(ClientBrain(OldClient()).stream("s", "volatile", None, threading.Event(),
                                                stable="stable")) == ["stable\n\nvolatile"]


def test_a_cancel_while_reading_the_prefix_returns_at_once_and_reads_it_again_next_time():
    release = threading.Event()

    def slow():
        release.wait(5)
        return ollama_ok()

    seen, t = transport(slow, ollama_ok(), ollama_ok())
    client = make_client(OLLAMA, t)
    cancel = threading.Event()
    threading.Timer(0.1, cancel.set).start()
    started = time.monotonic()
    assert list(client.stream("sys", "v", None, cancel, stable="stable")) == []
    assert time.monotonic() - started < 1.0
    release.set()
    assert client.complete("sys", "v", stable="stable") == "ok"
    assert len(seen[1][2]["messages"]) == 2  # not marked as read: the prefix is read again


@pytest.mark.parametrize("provider, ending, finish", [
    ("ollama", {"message": {"content": "def run"}, "done": True, "done_reason": "length"}, "length"),
    ("ollama", {"message": {"content": "ok"}, "done": True, "done_reason": "stop"}, "stop"),
    ("openai", {"choices": [{"delta": {"content": "def run"}, "finish_reason": "length"}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 4000,
                          "completion_tokens_details": {"reasoning_tokens": 3000}}}, "length"),
    ("openai", {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}, "stop"),
])
def test_how_a_reply_ended_is_recorded(provider, ending, finish):
    profile, ctype, _ = CASES[provider]
    chunks = ndjson(ending) if provider == "ollama" else sse(ending, done=True)
    _, t = transport(streamed(Gated([b"".join(chunks)]), ctype))
    client = make_client(profile, t)
    client.complete("s", "u")
    assert client.last_usage.finish == finish and was_cut_off(client) == (finish == "length")
    if provider == "openai" and finish == "length":
        assert client.last_usage.thinking_tokens == 3000


def test_anthropic_stop_reasons_map_to_stop_and_length():
    for stop, finish in (("end_turn", "stop"), ("max_tokens", "length"), ("pause_turn", "pause_turn")):
        _, t = transport(streamed(Gated([b"".join(claude_events("ok", stop=stop))]), "text/event-stream"))
        client = make_client(CLAUDE, t)
        client.complete("s", "u")
        assert client.last_usage.finish == finish


def test_was_cut_off_is_false_before_any_call_and_for_fakes():
    assert not was_cut_off(make_client(OLLAMA))
    assert not was_cut_off(object())


def test_optional_sampling_settings_are_sent_only_when_set():
    seen, t = transport(ollama_ok(), ollama_ok())
    make_client(OLLAMA, t).complete("s", "u")
    assert set(seen[0][2]["options"]) == {"temperature", "num_ctx", "num_predict"}
    tuned = ModelProfile(name="q", provider="ollama", model="m", top_p=0.95, top_k=20, presence_penalty=1.5,
                         repeat_penalty=1.0)
    make_client(tuned, t).complete("s", "u")
    assert {k: seen[1][2]["options"][k] for k in ("top_p", "top_k", "presence_penalty", "repeat_penalty")} == \
        {"top_p": 0.95, "top_k": 20, "presence_penalty": 1.5, "repeat_penalty": 1.0}


def test_openai_sends_sampling_settings_and_drops_one_a_server_rejects():
    rejected = {"error": {"message": "Unrecognized request argument supplied: top_k", "param": None}}
    ok = lambda: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})  # noqa: E731
    seen, t = transport(httpx.Response(400, json=rejected), ok())
    p = ModelProfile(name="o", provider="openai", model="m", base_url="http://x/v1", json_mode=False, top_p=0.9,
                     top_k=20)
    assert make_client(p, t).complete("s", "u") == "ok"
    assert seen[0][2]["top_k"] == 20 and "top_k" not in seen[1][2] and seen[1][2]["top_p"] == 0.9


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_temperature_can_be_overridden_per_call(provider):
    profile, _, _ = CASES[provider]
    ok = ollama_ok if provider == "ollama" else (
        lambda: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}))
    seen, t = transport(ok(), ok(), ok())
    client = make_client(profile, t)
    client.complete("s", "u")
    client.complete("s", "u", temperature=0.7)
    list(client.stream("s", "u", temperature=0.3))
    temps = [b["options"]["temperature"] if provider == "ollama" else b["temperature"] for _, _, b in seen]
    assert temps == [0.0, 0.7, 0.3]


def test_anthropic_never_sends_a_temperature_even_when_asked():
    seen, t = transport(streamed(Gated([b"".join(claude_events("ok"))]), "text/event-stream"))
    make_client(CLAUDE, t).complete("s", "u", temperature=0.7)
    assert "temperature" not in seen[0][2]


def test_builtin_qwen4_think_has_room_to_think():
    assert BUILTIN_MODELS["qwen4-think"]["max_tokens"] == 12000  # the deep coder; judgment calls cap their own


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_client_brain_passes_temperature_and_max_tokens_for_one_pass(provider):
    from wingman.live.brains import ClientBrain

    profile, _, _ = CASES[provider]
    ok = ollama_ok if provider == "ollama" else (
        lambda: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}))
    seen, t = transport(ok(), ok())
    brain = ClientBrain(make_client(profile, t))
    list(brain.stream("s", "p", None, threading.Event(), temperature=0.7, max_tokens=1200))
    list(brain.stream("s", "p", None, threading.Event()))
    if provider == "ollama":
        sent = [(b["options"]["temperature"], b["options"]["num_predict"]) for _, _, b in seen]
    else:
        sent = [(b["temperature"], b["max_tokens"]) for _, _, b in seen]
    assert sent == [(0.7, 1200), (0.0, 600)]  # the next pass is back to the profile's values


def test_anthropic_takes_a_per_call_max_tokens():
    seen, t = transport(streamed(Gated([b"".join(claude_events("ok"))]), "text/event-stream"))
    make_client(CLAUDE, t).complete("s", "u", max_tokens=32000)
    assert seen[0][2]["max_tokens"] == 32000


def test_client_brain_overrides_reach_a_client_that_only_has_complete():
    from wingman.live.brains import ClientBrain

    got = {}

    class CompleteOnly:
        profile = ModelProfile(name="f", provider="ollama", model="m")

        def complete(self, system, text, image, **kw):
            got.update(kw)
            return "ok"

    brain = ClientBrain(CompleteOnly())
    assert list(brain.stream("s", "p", None, threading.Event(), temperature=0.5)) == ["ok"]
    assert got == {"temperature": 0.5}
    got.clear()
    list(brain.stream("s", "p", None, threading.Event()))
    assert got == {}  # nothing extra for old-style clients when no override is given


def _live_brain(profile, t):
    from wingman.live.brains import ClientBrain
    from wingman.live.protocol import reactive_profile

    return ClientBrain(make_client(reactive_profile(profile, 300), t))


def _chunks(*texts, done=True):
    return ndjson(*[{"message": {"content": c}, "done": False} for c in texts],
                  *([{"message": {"content": ""}, "done": True, "done_reason": "stop"}] if done else []))


def test_qwen3_vl_fast_live_replies_start_from_a_prefilled_check_line_with_a_screenshot_and_a_stable_prime():
    """The live text brain on qwen3-vl-fast (its replies mostly skip the check line): the assistant turn is prefilled
    with '{"check":' after the screenshot's user message, the prime request is not prefilled, and the prefix comes
    back in front of the first streamed text, so the reply parses with its check line first."""
    from PIL import Image

    from wingman.live import protocol

    profile = ModelProfile(name="qwen3-vl-fast", **BUILTIN_MODELS["qwen3-vl-fast"])
    seen, t = transport(ollama_ok(), httpx.Response(200, stream=Gated(
        [b"".join(_chunks(' "page shown", "complete": false', ', "next": "click"}\n{"action": "wait"}'))])))
    brain = _live_brain(profile, t)
    got = list(brain.stream("sys", "volatile", Image.new("RGB", (8, 8)), threading.Event(), stable="stable"))
    prime, full = seen[0][2], seen[1][2]
    assert [m["role"] for m in prime["messages"]] == ["system", "user"]
    assert [m["role"] for m in full["messages"]] == ["system", "user", "user", "assistant"]
    assert len(full["messages"][2]["images"]) == 1
    assert full["messages"][3]["content"] == '{"check":'
    assert got[0].startswith('{"check": "page shown"')
    first = protocol.parse_line(next(protocol.lines(got)))
    assert isinstance(first, protocol.Check)
    assert brain.client.last_usage.first_text_s is not None


def test_other_profiles_and_other_calls_on_qwen3_vl_fast_are_not_prefilled():
    seen, t = transport(ollama_ok(), ollama_ok(), ollama_ok())
    _live_brain(ModelProfile(name="qwen4", **BUILTIN_MODELS["qwen4"]), t)
    list(_live_brain(ModelProfile(name="qwen4", **BUILTIN_MODELS["qwen4"]), t).stream(
        "sys", "p", None, threading.Event()))
    profile = ModelProfile(name="qwen3-vl-fast", **BUILTIN_MODELS["qwen3-vl-fast"])
    assert make_client(profile, t).complete("sys", "triage this") == "ok"  # a role call, not the live brain
    assert all(m["role"] != "assistant" for _, _, b in seen for m in b["messages"])
    assert all(not spec.get("live_prefill") for name, spec in BUILTIN_MODELS.items() if name != "qwen3-vl-fast")


def test_a_prefill_is_ignored_where_the_server_does_not_continue_an_assistant_turn():
    seen, t = transport(httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}))
    assert "".join(make_client(OPENAI, t).stream("sys", "p", prefill='{"check":')) == "ok"
    assert [m["role"] for m in seen[0][2]["messages"]] == ["system", "user"]


def _ollama_reply(*texts, eval_count=30):
    return httpx.Response(200, stream=Gated([b"".join(
        ndjson(*[{"message": {"content": c}, "done": False} for c in texts],
               {"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": eval_count,
                "prompt_eval_count": 900}))]))


def test_a_reply_that_ends_after_its_check_line_is_continued_into_an_action_on_qwen3_vl_fast():
    """UAT round 1: 49 of 99 Planner passes were the prefilled check line and nothing else (the model ended its turn
    right after it; finish=stop, about 30 tokens). Such a reply is continued once from what it wrote plus '\\n{"action":'
    and only the new text goes on, so the session gets the check line and then the action."""
    from wingman.live import protocol

    profile = ModelProfile(name="qwen3-vl-fast", **BUILTIN_MODELS["qwen3-vl-fast"])
    check = ' "Calculator open", "complete": false, "next": "Click All Clear"}'
    seen, t = transport(_ollama_reply(check, eval_count=25), _ollama_reply(' "click", "label": "All Clear"}',
                                                                            eval_count=12))
    brain = _live_brain(profile, t)
    got = "".join(brain.stream("sys", "volatile", None, threading.Event()))
    items = [protocol.parse_line(line) for line in protocol.lines([got])]
    assert isinstance(items[0], protocol.Check) and not items[0].complete
    assert items[1] == protocol.parse_line('{"action": "click", "label": "All Clear"}') and len(items) == 2
    second = seen[1][2]["messages"]
    assert second[-1] == {"role": "assistant", "content": '{"check":' + check + '\n{"action":'}
    assert brain.continued and brain.client.last_usage.output_tokens == 37


def test_a_reply_that_acts_or_says_it_is_complete_is_not_continued():
    profile = ModelProfile(name="qwen3-vl-fast", **BUILTIN_MODELS["qwen3-vl-fast"])
    for text in (' "page", "complete": false, "next": "x"}\n{"action": "wait"}', ' "all done", "complete": true}'):
        seen, t = transport(_ollama_reply(text))
        brain = _live_brain(profile, t)
        assert "".join(brain.stream("sys", "volatile", None, threading.Event())) == '{"check":' + text
        assert len(seen) == 1 and not brain.continued
    seen, t = transport(_ollama_reply(' "page", "complete": false, "next": "x"}'))
    other = _live_brain(ModelProfile(name="qwen4", **BUILTIN_MODELS["qwen4"]), t)  # not set for other profiles
    list(other.stream("sys", "volatile", None, threading.Event()))
    assert len(seen) == 1 and not other.continued
    assert all(not spec.get("live_continue") for name, spec in BUILTIN_MODELS.items() if name != "qwen3-vl-fast")


class _Replies:
    """A streaming client with Ollama's prefill: each call gives the prefill back in front of its reply. replies:
    [(chunks, Usage)]. It keeps every stream it made, so only an explicit close closes one (not garbage collection),
    and `during(call, i)` runs before the i-th chunk of a call (to stop the reply there)."""

    continues_turn = True  # as models.OllamaClient

    def __init__(self, *replies, during=None):
        from wingman.models import Usage  # noqa: F401 - replies are built with it

        self.profile = ModelProfile(name="qwen3-vl-fast", **BUILTIN_MODELS["qwen3-vl-fast"])
        self.replies, self.during = list(replies), during or (lambda call, i: None)
        self.calls, self.made, self.closed, self.last_usage = [], [], [], None

    def stream(self, system, prompt, image, cancel, *, stable="", prefill="", **kw):
        n = len(self.calls)
        self.calls.append(prefill)
        chunks, usage, *fresh = self.replies[n]  # fresh: the server ignored the prefill (it is not given back)
        lead = "" if fresh else prefill

        def gen():
            try:
                self.last_usage = usage
                for i, chunk in enumerate(chunks):
                    self.during(n, i)  # a chunk already read is handed over even after a stop
                    yield (lead + chunk) if i == 0 else chunk
            finally:
                self.closed.append(n)

        g = gen()
        self.made.append(g)
        return g


CHECK_ONLY = ' "Calculator open", "complete": false, "next": "Click All Clear"}'


def _usage(**kw):
    from wingman.models import Usage

    return Usage(**{"finish": "stop", "input_tokens": 900, "output_tokens": 25, "total_s": 1.0, **kw})


def test_a_continuation_the_server_did_not_continue_is_dropped_closed_and_not_called_continued():
    from wingman.live.brains import ClientBrain

    client = _Replies(([CHECK_ONLY], _usage()), (['{"check": "a fresh reply that is longer than the reply so far was", "complete": false}',
                                         '\n{"action": "key", "keys": "escape"}', "\n"], _usage(), "fresh"))
    brain = ClientBrain(client)
    got = "".join(brain.stream("sys", "p", None, threading.Event()))
    assert got == '{"check":' + CHECK_ONLY and len(client.calls) == 2
    assert not brain.continued  # nothing of the second call was used
    assert client.closed == [0, 1]  # closed by the brain, not left to the garbage collector


def test_a_stop_before_or_during_the_continuation_ends_it_and_closes_its_stream():
    from wingman.live.brains import ClientBrain

    cancel = threading.Event()
    client = _Replies(([CHECK_ONLY], _usage()), ([' "click",', ' "label": "All Clear"}'], _usage()),
                      during=lambda call, i: cancel.set() if (call, i) == (0, 1) else None)
    client.replies[0] = ([CHECK_ONLY, ""], _usage())  # the stop comes as the first reply ends
    brain = ClientBrain(client)
    assert "".join(brain.stream("sys", "p", None, cancel)) == '{"check":' + CHECK_ONLY
    assert len(client.calls) == 1  # no second call after a stop

    cancel = threading.Event()
    client = _Replies(([CHECK_ONLY], _usage()), ([' "click",', ' "label": "All Clear"}', "\n"], _usage()),
                      during=lambda call, i: cancel.set() if (call, i) == (1, 1) else None)
    brain = ClientBrain(client)
    got = "".join(brain.stream("sys", "p", None, cancel))
    assert got == '{"check":' + CHECK_ONLY + '\n{"action": "click",' and client.closed == [0, 1]
    assert got.endswith("\"click\",")  # nothing after the stop


def test_a_reply_cut_at_its_output_cap_is_not_continued():
    from wingman.live.brains import ClientBrain

    client = _Replies(([CHECK_ONLY], _usage(finish="length")), ([' "click", "label": "x"}'], _usage()))
    brain = ClientBrain(client)
    list(brain.stream("sys", "p", None, threading.Event()))
    assert len(client.calls) == 1 and not brain.continued


def test_a_continued_pass_records_both_calls_tokens_and_says_continued(tmp_path):
    from fakes import FakeApp, live_session, run_until_idle
    from wingman.live.brains import ClientBrain

    app = FakeApp(name="Calculator")
    app.add("AXButton", "All Clear")
    sess, _, _ = live_session(tmp_path, [], app)
    client = _Replies(([CHECK_ONLY], _usage(input_tokens=900, output_tokens=25, cache_read_tokens=0)),
                      ([' "click", "label": "All Clear"}'], _usage(input_tokens=940, output_tokens=12,
                                                                   cache_read_tokens=930)),
                      ([' "cleared", "complete": true}'], _usage()))
    sess.brain = ClientBrain(client)
    sess.submit_text("clear the calculator")
    run_until_idle(sess)
    assert ("click", "All Clear", None) in app.log
    events = [json.loads(line) for line in (sess.run_dir / "run.jsonl").read_text().splitlines()]
    first = next(e for e in events if e["event"] == "pass")
    assert first["continued"] is True
    assert (first["input_tokens"], first["output_tokens"]) == (1840, 37)  # both calls, not only the second's
    second = [e for e in events if e["event"] == "pass"][1]
    assert second["continued"] is False


def test_live_continue_is_used_only_where_the_server_continues_an_assistant_turn(tmp_path):
    """Set by configuration on an Anthropic or OpenAI profile, it would send a whole second call whose reply is
    thrown away: it is ignored there, with one plain note at load, and the brain never continues without a server
    that can."""
    from dataclasses import replace

    from wingman.config import load_settings
    from wingman.live.brains import ClientBrain

    config = tmp_path / "config.toml"
    config.write_text('[models.cloud]\nprovider = "openai"\nmodel = "m"\nbase_url = "http://x/v1"\n'
                      'live_continue = "\\n{\\"action\\":"\n')
    s = load_settings(config)
    assert s.models["cloud"].live_continue == ""
    assert sum("live_continue on model 'cloud' is ignored" in n for n in s.load_notes) == 1
    assert s.models["qwen3-vl-fast"].live_continue  # Ollama keeps it

    client = _Replies(([CHECK_ONLY], _usage()), ([' "click", "label": "x"}'], _usage()))
    client.continues_turn = False  # e.g. an OpenAI-compatible client
    client.profile = replace(client.profile, provider="openai", base_url="http://x/v1")
    brain = ClientBrain(client)
    list(brain.stream("sys", "p", None, threading.Event()))
    assert len(client.calls) == 1 and not brain.continued


def test_a_continued_replys_charge_is_both_calls_cost():
    from wingman.live.brains import ClientBrain

    client = _Replies(([CHECK_ONLY], _usage(charged=0.003)), ([' "click", "label": "x"}', "\n"], _usage(charged=0.002)))
    brain = ClientBrain(client)
    list(brain.stream("sys", "p", None, threading.Event()))
    assert brain.continued and client.last_usage.charged == pytest.approx(0.005)
