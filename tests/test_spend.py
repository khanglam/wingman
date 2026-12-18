"""The spend ledger (live/spend.py) and what it guards: every hosted call metered, the caps, the day record, cost per
task, hosted models' back-off, and letting go of models after a task. Fakes only: mock HTTP transports, no network,
no desktop."""

import ast
import json
import threading
import time
from pathlib import Path

import httpx
import pytest

from wingman import models, secrets
from wingman.config import ModelProfile, Settings, load_settings
from wingman.live import events as ev
from wingman.live import spend
from wingman.live.spend import CapReached, Spend
from wingman.models import ModelError, Usage, make_client

HOSTED = ModelProfile(name="hosted", provider="openai", model="gpt-x", base_url="http://api.example/v1",
                      json_mode=False, max_tokens=100, input_usd_per_mtok=1.0, output_usd_per_mtok=4.0)
UNPRICED = ModelProfile(name="free?", provider="openai", model="mystery", base_url="http://api.example/v1",
                        json_mode=False, max_tokens=100)
LOCAL = ModelProfile(name="local", provider="ollama", model="qwen-local", json_mode=False)


def sse(*objs) -> bytes:
    return b"".join(f"data: {json.dumps(o)}\n\n".encode() for o in objs) + b"data: [DONE]\n\n"


def answer(text="ok", usage=(1000, 10)) -> httpx.Response:
    chunks = [{"choices": [{"index": 0, "delta": {"content": text}}]}]
    if usage is not None:
        chunks.append({"choices": [], "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}})
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse(*chunks))


def mock(*responses):
    seen, queue = [], list(responses)

    def handler(request):
        seen.append(request)
        r = queue.pop(0) if len(queue) > 1 else queue[0]
        return r() if callable(r) else r

    return seen, httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def _no_retry_wait(monkeypatch):
    monkeypatch.setattr(models, "RETRY_WAIT", 0.0)


def fake_key(n: int) -> str:
    return "-".join(["fake", "key", str(n)])  # built at run time: no key-shaped literal in the source


# ---------------------------------------------------------------------------------------------- pricing


def test_a_hosted_call_is_charged_from_the_usage_it_returns():
    _, t = mock(answer(usage=(1000, 10)))
    assert "".join(make_client(HOSTED, t).stream("s", "u")) == "ok"
    ledger = spend.ledger()
    assert ledger.calls == 1 and ledger.estimated == 0
    assert ledger.total == pytest.approx((1000 * 1.0 + 10 * 4.0) / 1e6)


def test_a_call_with_no_usage_is_charged_an_estimate_never_zero():
    _, t = mock(answer(text="hello", usage=None))
    client = make_client(HOSTED, t)
    "".join(client.stream("system prompt", "x" * 3500))
    ledger = spend.ledger()
    assert ledger.calls == 1 and ledger.estimated == 1
    # the request's size (about 1000 tokens of text) in, the call's whole output cap (100) out
    assert ledger.total >= (1000 * 1.0 + 100 * 4.0) / 1e6
    assert client.last_usage.charged == pytest.approx(ledger.total)
    # a brain reporting its own call with no usage and no size is charged the start estimate, not 0
    assert Spend(HOSTED).charge(None) > 0


def test_a_model_with_no_prices_is_charged_a_high_default_and_said_once():
    _, t = mock(answer(usage=(100_000, 0)))
    client = make_client(UNPRICED, t)
    "".join(client.stream("s", "u"))
    "".join(client.stream("s", "u"))
    ledger = spend.ledger()
    assert ledger.total == pytest.approx(3.00)  # 2 x 100,000 tokens in at the $15 per million default: literal
    assert spend.DEFAULT_PRICES == (15.0, 75.0)
    assert ledger.estimate(0, 1_000_000, UNPRICED) == pytest.approx(75.00)
    said = [n for n in ledger.notices if "has no prices set" in n]
    assert len(said) == 1 and "free?" in said[0]


def test_a_refused_or_unreachable_request_bills_nothing_and_frees_its_reservation():
    _, t = mock(httpx.Response(400, json={"error": {"message": "bad"}}))
    with pytest.raises(ModelError):
        "".join(make_client(HOSTED, t).stream("s", "u"))

    def down(request):
        raise httpx.ConnectError("no route")

    with pytest.raises(ModelError):
        "".join(make_client(HOSTED, httpx.MockTransport(down)).stream("s", "u"))
    ledger = spend.ledger()
    assert ledger.total == 0 and ledger.reserved() == 0


def test_a_local_model_is_never_metered():
    body = b'{"message": {"content": "hi"}, "done": true, "prompt_eval_count": 5, "eval_count": 1}\n'
    _, t = mock(httpx.Response(200, headers={"content-type": "application/x-ndjson"}, content=body))
    "".join(make_client(LOCAL, t).stream("s", "u"))
    assert spend.ledger().calls == 0


# ---------------------------------------------------------------------------------------------- the caps


def test_at_the_cap_nothing_hosted_starts_and_the_line_is_plain():
    spend.ledger().set_caps(hourly=0.0001, soft=0.00005, daily=10)
    seen, t = mock(answer())
    with pytest.raises(CapReached) as got:
        "".join(make_client(HOSTED, t).stream("s", "u"))
    assert seen == []  # no request was sent
    line = str(got.value)
    assert got.value.cap == "hourly"
    assert line.startswith("⏸  Paused: hosted models reached the hourly cap ($0.0001")
    assert "raise the cap in Settings" in line and "local model" in line and "Wait" in line
    assert "Traceback" not in line and "{" not in line and "Error" not in line


def test_the_daily_cap_stops_hosted_calls_too():
    ledger = spend.ledger()
    ledger.set_caps(hourly=100, soft=50, daily=0.01)
    ledger.charge(Usage(input_tokens=10_000, output_tokens=0), profile=HOSTED)  # $0.01
    assert ledger.blocked().startswith("⏸  Paused: hosted models reached today's cap ($0.01")
    with pytest.raises(CapReached) as got:
        "".join(make_client(HOSTED, mock(answer())[1]).stream("s", "u"))
    assert got.value.cap == "daily" and "midnight" in str(got.value)


def test_admission_reserves_a_calls_own_output_cap_when_it_overrides_the_profiles():
    # the profile's 100 tokens out fit under the cap; the same call asking for 10,000 out (a reply cut off, given
    # more room) could pass it, so it is refused before anything is sent
    ledger = spend.ledger()
    ledger.set_caps(hourly=ledger.estimate(spend.request_tokens("s", "u"), 1000, HOSTED), soft=0.0001, daily=10)
    seen, t = mock(answer())
    client = make_client(HOSTED, t)
    assert "".join(client.stream("s", "u")) == "ok"
    with pytest.raises(CapReached):
        "".join(client.stream("s", "u", max_tokens=10_000))
    assert len(seen) == 1


def test_two_calls_in_flight_cannot_overshoot_the_cap():
    # one call reserves its whole output cap: 100 tokens out at $4/M plus its input; the cap fits one, not two
    ledger = spend.ledger()
    one = ledger.estimate(spend.request_tokens("s", "u"), 100, HOSTED)
    ledger.set_caps(hourly=one * 1.5, soft=one, daily=10)
    release, started = threading.Event(), threading.Event()
    seen = []

    def handler(request):
        seen.append(request)
        started.set()
        release.wait(5)
        return answer(usage=(2, 100))

    client = make_client(HOSTED, httpx.MockTransport(handler))
    first = threading.Thread(target=lambda: "".join(client.stream("s", "u")))
    first.start()
    assert started.wait(5)
    with pytest.raises(CapReached):
        "".join(client.stream("s", "u"))  # the first is still in flight: its reservation holds the room
    release.set()
    first.join(5)
    assert len(seen) == 1
    assert ledger.last_hour() <= ledger.hourly


def test_the_soft_target_throttles_and_the_advisor_waits_for_the_local_models(tmp_path):
    from wingman import advisor as adv

    ledger = spend.ledger()
    ledger.set_caps(hourly=5, soft=0.01, daily=10)
    secrets.set("anthropic", fake_key(1))
    a = adv.Advisor(Settings(home=tmp_path, advisor_model="anthropic"), has_key=lambda p: True)
    assert a.choice().profile is not None
    ledger.charge(Usage(input_tokens=10_000, output_tokens=0), profile=HOSTED)  # $0.01 this hour
    assert ledger.throttled() and ledger.state()["state"] == "throttled"
    choice = a.choice()
    assert choice.profile is None and "local models carry on" in choice.why_not
    ledger.set_caps(hourly=0.005, soft=0.001, daily=10)  # past the hard cap: the cap's own line
    assert a.choice().why_not.startswith("⏸  Paused: hosted models reached the hourly cap")


def test_the_hourly_cap_frees_up_as_calls_leave_the_hour():
    now = [1_000_000.0]
    ledger = Spend(clock=lambda: now[0], hourly=0.02, soft=0.01, daily=10)
    ledger.charge(Usage(input_tokens=20_000, output_tokens=0), profile=HOSTED)
    assert "about 60 min" in ledger.blocked()
    now[0] += 3601
    assert ledger.blocked() == "" and ledger.today() == pytest.approx(0.02)  # the day still counts it


# ---------------------------------------------------------------------------------------------- the day record


def ledger_at(path, when):
    clock = [when]
    return Spend(clock=lambda: clock[0], path=path), clock


def test_the_day_record_persists_across_restarts_and_a_new_day_starts_at_zero(tmp_path):
    path = tmp_path / "spend.json"
    noon = time.mktime((2026, 12, 18, 12, 0, 0, 0, 0, -1))
    a, _ = ledger_at(path, noon)
    a.charge(Usage(input_tokens=100_000, output_tokens=0), profile=HOSTED)  # $0.10
    b, _ = ledger_at(path, noon + 600)  # a restart ten minutes later
    assert b.today() == pytest.approx(0.10) and b.last_hour() == pytest.approx(0.10)
    c, clock = ledger_at(path, noon + 13 * 3600)  # past midnight
    assert c.today() == 0 and c.last_hour() == 0
    c.charge(Usage(input_tokens=10_000, output_tokens=0), profile=HOSTED)
    runs = json.loads(path.read_text())["runs"].values()
    assert sum(r["total"] for r in runs if r["day"] == "2026-12-19") == pytest.approx(0.01)
    assert ledger_at(path, noon + 13 * 3600 + 60)[0].today() == pytest.approx(0.01)


def test_the_record_stays_small_at_the_reactive_models_rate(tmp_path):
    path = tmp_path / "spend.json"
    ledger, clock = ledger_at(path, 1_000_000.0)
    for _ in range(3000):  # ~8 calls a second for six minutes
        clock[0] += 0.125
        ledger.charge(Usage(input_tokens=100, output_tokens=1), profile=HOSTED)
    (run,) = json.loads(path.read_text())["runs"].values()
    assert len(run["hour"]) <= 3000 * 0.125 / spend.BUCKET_S + 2
    assert ledger_at(path, clock[0])[0].last_hour() == pytest.approx(ledger.last_hour())


def test_two_wingman_processes_add_to_the_same_day(tmp_path):
    path = tmp_path / "spend.json"
    a, b = Spend(path=path), Spend(path=path)
    a.charge(Usage(input_tokens=100_000, output_tokens=0), profile=HOSTED)
    b.charge(Usage(input_tokens=200_000, output_tokens=0), profile=HOSTED)
    assert sum(r["total"] for r in json.loads(path.read_text())["runs"].values()) == pytest.approx(0.30)
    assert Spend(path=path).today() == pytest.approx(0.30)
    assert a.today() == pytest.approx(0.10)  # it learns of b's spend when it next writes or starts
    a.charge(Usage(input_tokens=1, output_tokens=0), profile=HOSTED)
    assert a.today() == pytest.approx(0.30, abs=1e-5) and a.last_hour() == pytest.approx(0.30, abs=1e-5)


def test_another_processs_spend_is_read_again_before_a_call_is_admitted(tmp_path):
    path = tmp_path / "spend.json"
    now = [1_000_000.0]
    a = Spend(clock=lambda: now[0], path=path, hourly=0.5, soft=0.4, daily=10)
    b = Spend(clock=lambda: now[0], path=path, hourly=0.5, soft=0.4, daily=10)
    b.charge(Usage(input_tokens=500_000, output_tokens=0), profile=HOSTED)  # $0.50: the hour is spent
    with pytest.raises(CapReached) as got:  # at once: the record changed, so it is read again before admitting
        a.admit(HOSTED, 10)
    assert got.value.cap == "hourly"


def test_another_processs_calls_in_flight_count_against_the_cap(tmp_path):
    path = tmp_path / "spend.json"
    now = [1_000_000.0]
    one = Spend(HOSTED).estimate(10, 100, HOSTED)  # what one call of HOSTED reserves
    a = Spend(clock=lambda: now[0], path=path, hourly=one * 1.5, soft=one, daily=10)
    b = Spend(clock=lambda: now[0], path=path, hourly=one * 1.5, soft=one, daily=10)
    ticket = a.admit(HOSTED, 10)  # in flight in process a
    assert json.loads(path.read_text())["runs"][a._run_id]["reserved"] == pytest.approx(one)
    with pytest.raises(CapReached):
        b.admit(HOSTED, 10)  # the two could pass the cap together
    a.settle(ticket, None, answered=False)
    b.admit(HOSTED, 10)  # the room is free again
    # a process that died with a call in flight stops counting once its entry is old
    c = Spend(clock=lambda: now[0], path=path, hourly=one * 1.5, soft=one, daily=10)
    now[0] += spend.RESERVED_S + 1
    c.admit(HOSTED, 10)


@pytest.mark.parametrize("content", [
    "not json", '["a list"]', '{"day": "2026-12-18", "total": 1}', '{"runs": {"a": {"day": "2026-12-18", "total": -1}}}',
    '{"runs": {"a": {"day": "2026-12-18", "total": "lots"}}}', '{"runs": {"a": {"total": 1}}}',
    '{"runs": {"a": {"day": "2026-12-18", "total": 1, "hour": [["x", 1]]}}}', b"\xff\xfe"])
def test_an_unreadable_record_fails_closed_with_a_line_saying_how_to_reset(tmp_path, content):
    path = tmp_path / "spend.json"
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    ledger = Spend(path=path)
    spend.use(ledger)
    seen, t = mock(answer())
    with pytest.raises(CapReached) as got:
        "".join(make_client(HOSTED, t).stream("s", "u"))
    assert seen == [] and got.value.cap == "ledger"
    assert "cannot be read" in str(got.value) and "spend.json.old" in str(got.value) and "say resume" in str(got.value)
    assert ledger.state()["state"] == "paused"
    assert json.loads(json.dumps(ledger.state()))  # the panel can carry it
    path.rename(tmp_path / "spend.json.old")  # what the line says to do: the next call goes again
    "".join(make_client(HOSTED, mock(answer())[1]).stream("s", "u"))
    assert ledger.calls == 1 and not ledger.broken


def test_a_record_that_cannot_be_written_is_said_once_and_spend_is_still_counted(tmp_path):
    folder = tmp_path / "ro"
    folder.mkdir()
    ledger = Spend(path=folder / "spend.json")
    folder.chmod(0o500)
    try:
        ledger.charge(Usage(input_tokens=1000, output_tokens=0), profile=HOSTED)
        ledger.charge(Usage(input_tokens=1000, output_tokens=0), profile=HOSTED)
    finally:
        folder.chmod(0o700)
    assert sum("cannot be written" in n for n in ledger.notices) == 1
    assert ledger.today() == pytest.approx(0.002)


# ---------------------------------------------------------------------------------------------- every hosted role


ALLOWED_HTTP = {  # modules that make HTTP requests outside the model clients, and why none of them spends tokens
    "net.py": "the client factory and the HTTPS inspection check",
    "model_list.py": "providers' free model lists",
    "doctor.py": "reachability of local servers",
    "ollama_local.py": "the Ollama on this Mac (pull, delete, list)",
}


def test_no_client_that_leaves_the_mac_is_built_outside_the_metered_one():
    """Every model client is a models._HttpClient (whose stream admits and charges every hosted call); nothing else in
    the package opens an HTTP client or sends a request, except the free reads listed above. This fails if a client
    that leaves the Mac is added un-metered."""
    root = Path(models.__file__).parent
    problems = []
    for path in root.rglob("*.py"):
        rel = path.relative_to(root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and rel != "models.py":
                for base in node.bases:
                    if isinstance(base, (ast.Name, ast.Attribute)) and \
                            (getattr(base, "id", "") or getattr(base, "attr", "")).endswith("Client") and \
                            (getattr(base, "id", "") or getattr(base, "attr", "")) != "ModelClient":
                        problems.append(f"{rel}: class {node.name} subclasses {ast.unparse(base)}")
            if isinstance(node, ast.Call):
                name = ast.unparse(node.func)
                if name in ("httpx.Client", "httpx.AsyncClient", "httpx.post", "httpx.get", "httpx.stream",
                            "http_client", "net.http_client", "urllib.request.urlopen", "requests.post",
                            "requests.get", "net.get"):
                    if rel in ALLOWED_HTTP or (rel == "models.py" and name == "http_client"):
                        continue
                    if rel == "live/engine_task.py" and name == "net.get":  # the local Ollama's /api/version
                        continue
                    problems.append(f"{rel}:{node.lineno}: {name}(...)")
            if isinstance(node, ast.ImportFrom) and node.module in ("anthropic", "openai", "requests"):
                problems.append(f"{rel}: imports {node.module}")
            if isinstance(node, ast.Import) and any(a.name in ("anthropic", "openai", "requests")
                                                    for a in node.names):
                problems.append(f"{rel}: imports a provider SDK")
    assert problems == []
    # and in models.py, the only HTTP client is the pool every _HttpClient builds, plus check_reachable's free reads
    src = (root / "models.py").read_text(encoding="utf-8")
    assert src.count("http_client(") == 3  # _HttpClient's pool, its fresh pool after release(), check_reachable


@pytest.mark.parametrize("provider", ["openai", "openrouter", "anthropic", "ollama-cloud"])
def test_every_hosted_provider_is_metered(provider, monkeypatch):
    for env in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_KEY"):
        monkeypatch.setenv(env, fake_key(2))
    profile = ModelProfile(name=provider, provider=provider, model="m", json_mode=False,
                           api_key_env="OPENAI_API_KEY" if provider == "openai" else None)
    if provider == "anthropic":
        body = (b'event: message_start\ndata: {"type": "message_start", "message": {"usage": {"input_tokens": 9}}}\n\n'
                b'event: message_delta\ndata: {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, '
                b'"usage": {"output_tokens": 2}}\n\n')
        reply = httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)
    elif provider == "ollama-cloud":
        reply = httpx.Response(200, headers={"content-type": "application/x-ndjson"},
                               content=b'{"message": {"content": "x"}, "done": true, "prompt_eval_count": 9, '
                                       b'"eval_count": 2}\n')
    else:
        reply = answer(usage=(9, 2))
    "".join(make_client(profile, mock(reply)[1]).stream("s", "u"))
    assert spend.ledger().calls == 1


def test_an_ollama_cloud_model_relayed_by_the_local_app_is_metered():
    relayed = ModelProfile(name="relayed", provider="ollama", model="kimi:cloud", json_mode=False)
    body = b'{"message": {"content": "x"}, "done": true, "prompt_eval_count": 9, "eval_count": 2}\n'
    "".join(make_client(relayed, mock(httpx.Response(200, headers={"content-type": "application/x-ndjson"},
                                                     content=body))[1]).stream("s", "u"))
    assert spend.ledger().calls == 1


def test_each_role_is_charged_under_its_own_name(tmp_path, monkeypatch):
    from wingman import advisor as adv
    from wingman.live import reactive
    from wingman.live.brains import make_brain
    from wingman.live.engine import metered

    monkeypatch.setenv("OPENAI_API_KEY", fake_key(3))
    _, t = mock(lambda: answer(usage=(10, 1)))
    real_make = models.make_client
    monkeypatch.setattr(models, "make_client", lambda p, transport=None: real_make(p, transport or t))

    brain = make_brain(HOSTED)  # the text brain
    "".join(brain.client.stream("s", "u"))
    fast = reactive.OpenAIReactive(client=None)
    fast._client = None
    client = fast.client()
    client._box["http"] = client._box["make"]()
    client._box["http"]._transport = t
    "".join(client.stream("s", "u"))
    a = adv.Advisor(Settings(home=tmp_path), has_key=lambda p: True)
    "".join(a.client(HOSTED).stream("s", "u"))

    class Eng:  # the engine's role hooks, as Metered uses them
        def call_started(self, role, profile):
            spend.push_role(role)
            return role

        def call_ended(self, call, *a, **k):
            spend.pop_role(call)

    checker = metered(real_make(HOSTED, t), "checking", Eng())
    checker.complete("s", "u")
    roles = {b["role"] for b in spend.ledger().task_spend()["by"]}
    assert roles == {"text brain", "reactive model", "advisor", "checking"}


def test_a_call_on_its_own_thread_is_charged_under_the_callers_role():
    from wingman.author import Interruptible

    client = Interruptible(make_client(HOSTED, mock(lambda: answer(usage=(10, 1)))[1]), lambda: (lambda: False))
    spend.push_role("coder")  # as the engine's Metered does on the caller's thread
    try:
        assert client.complete("s", "u") == "ok"  # streamed on a "wingman-model-call" thread
    finally:
        spend.pop_role("coder")
    assert [b["role"] for b in spend.ledger().task_spend()["by"]] == ["coder"]  # not the profile's name
    assert spend.role() == ""


def test_the_plain_text_twin_of_a_json_mode_client_is_still_metered_under_its_role():
    """author.plain_text (the second opinion's prose call) copies the client with JSON mode off, inside the same
    wrappers: the copy still goes through the ledger, filed under the wrapper's role."""
    from dataclasses import replace

    from wingman.author import Interruptible, plain_text
    from wingman.live.engine import Metered

    class Eng:  # the engine's role hooks, as Metered uses them
        def call_started(self, role, profile):
            spend.push_role(role)
            return role

        def call_ended(self, call, *a, **k):
            spend.pop_role(call)

    raw = make_client(replace(HOSTED, json_mode=True), mock(lambda: answer(usage=(10, 1)))[1])
    client = Interruptible(Metered(raw, "careful", Eng()), lambda: (lambda: False))
    twin = plain_text(client)
    assert twin is not client and twin.profile.json_mode is False and raw.profile.json_mode is True
    assert twin.complete("s", "u") == "ok"
    assert spend.ledger().calls == 1
    assert [b["role"] for b in spend.ledger().task_spend()["by"]] == ["careful"]


# ---------------------------------------------------------------------------------------------- hosted models' health


def test_a_failing_hosted_model_backs_off_then_pauses_with_one_line_until_resume(monkeypatch):
    waits = []
    monkeypatch.setattr(models, "health", models.Health(sleep=waits.append))
    seen, t = mock(httpx.Response(503, json={"error": "busy"}))
    client = make_client(HOSTED, t)
    for _ in range(models.HOSTED_FAILS_PAUSE):
        with pytest.raises(ModelError):
            "".join(client.stream("s", "u"))
    assert waits == list(models.HOSTED_BACKOFF[:models.HOSTED_FAILS_PAUSE - 1])  # 0.5, 1, 2 between calls
    sent = len(seen)
    assert sent == 2 * models.HOSTED_FAILS_PAUSE  # each call: one try and its one retry
    with pytest.raises(ModelError, match="stops calling it until you say resume"):
        "".join(client.stream("s", "u"))
    assert len(seen) == sent  # paused: no request
    said = [n for n in spend.ledger().notices if "failed 4 times in a row" in n]
    assert len(said) == 1
    models.health.resume()
    with pytest.raises(ModelError, match="HTTP 503"):
        "".join(client.stream("s", "u"))  # tried again
    assert len(seen) > sent


def test_a_refused_key_turns_a_hosted_model_off_for_the_session_until_the_key_changes():
    secrets.set("openrouter", fake_key(4))
    profile = ModelProfile(name="helper", provider="openrouter", model="m", json_mode=False)
    seen, t = mock(httpx.Response(401, json={"error": {"message": "bad key"}}), answer())
    client = make_client(profile, t)
    with pytest.raises(ModelError) as first:
        "".join(client.stream("s", "u"))
    assert first.value.status == 401
    with pytest.raises(ModelError, match="Off for this session") as again:
        "".join(client.stream("s", "u"))
    assert again.value.status == 401 and len(seen) == 1  # no request
    assert sum("Off for this session" in n for n in spend.ledger().notices) == 1
    secrets.set("openrouter", fake_key(5))  # a new key is tried
    assert "".join(client.stream("s", "u")) == "ok"


def test_the_text_brain_and_the_advisor_say_a_refused_key_in_their_own_words():
    secrets.set("openrouter", fake_key(6))
    profile = ModelProfile(name="brain", provider="openrouter", model="m", json_mode=False)
    client = make_client(profile, mock(httpx.Response(401, json={"error": {"message": "bad key"}}))[1])
    client.says_own_errors = True
    with pytest.raises(ModelError):
        "".join(client.stream("s", "u"))
    assert not any("Off for this session" in n for n in spend.ledger().notices)


def test_the_reactive_model_keeps_its_own_back_off():
    from wingman.live import reactive

    client = reactive.OpenAIReactive().client()
    assert client.own_backoff and client.role == "reactive model"


# ---------------------------------------------------------------------------------------------- closing models


def test_after_a_task_hosted_connections_are_let_go_and_a_model_loaded_for_it_is_unloaded():
    _, t = mock(answer())
    hosted = make_client(HOSTED, t)
    "".join(hosted.stream("s", "u"))
    pool = hosted._http
    unloads = []

    def ollama(request):
        if request.url.path == "/api/generate":
            unloads.append(json.loads(request.content))
            return httpx.Response(200, json={})
        return httpx.Response(200, headers={"content-type": "application/x-ndjson"},
                              content=b'{"message": {"content": "x"}, "done": true}\n')

    coder = make_client(ModelProfile(name="coder", provider="ollama", model="big-coder", json_mode=False),
                        httpx.MockTransport(ollama))
    brain = make_client(LOCAL, httpx.MockTransport(ollama))
    "".join(coder.stream("s", "u"))
    "".join(brain.stream("s", "u"))
    unloaded = models.release_after_task(keep={"qwen-local"})
    assert unloaded == ["big-coder"] and unloads == [{"model": "big-coder", "keep_alive": 0}]
    assert hosted._http is not pool and pool.is_closed  # a fresh connection next time
    assert models.release_after_task(keep=set()) == []  # nothing used since


def test_a_client_with_a_call_in_flight_lets_go_when_the_call_ends():
    release, started = threading.Event(), threading.Event()

    def slow(request):
        started.set()
        release.wait(5)
        return answer()

    client = make_client(HOSTED, httpx.MockTransport(slow))
    worker = threading.Thread(target=lambda: "".join(client.stream("s", "u")))
    worker.start()
    assert started.wait(5)
    pool = client._http
    client.release()
    assert client._http is pool and not pool.is_closed  # not under the call
    release.set()
    worker.join(5)
    assert client._http is not pool and pool.is_closed


# ---------------------------------------------------------------------------------------------- settings


def test_caps_default_to_five_an_hour_fifty_cents_soft_and_ten_a_day():
    s = Settings()
    assert (s.spend_hourly_cap, s.spend_soft_target, s.spend_daily_cap) == (5.0, 0.5, 10.0)


def test_a_negative_cap_is_refused_and_caps_out_of_order_are_kept_with_a_warning(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("spend_daily_cap = -1\n")
    with pytest.raises(ValueError, match="spend_daily_cap"):
        load_settings(path)
    path.write_text("spend_soft_target = 2.0\nspend_hourly_cap = 1.0\nspend_daily_cap = 0.5\n")
    s = load_settings(path)
    assert s.spend_hourly_cap == 1.0  # his choice stands
    assert any("soft target" in n for n in s.load_notes) and any("daily cap is reached first" in n
                                                                  for n in s.load_notes)
    path.write_text("reactive_budget_per_hour = 2.0\nreactive_soft_per_hour = 0.2\n")
    s = load_settings(path)
    assert (s.spend_hourly_cap, s.spend_soft_target) == (2.0, 0.2)
    assert any("is now spend_hourly_cap" in n for n in s.load_notes)


def test_caps_chosen_in_settings_win_and_a_bad_one_falls_back(tmp_path, monkeypatch):
    from wingman.prefs import Prefs, user_settings

    home = tmp_path / "home"
    config = tmp_path / "config.toml"
    config.write_text(f'home = "{home}"\nspend_daily_cap = 20.0\n')
    home.mkdir()
    (home / "prefs.json").write_text(json.dumps({"spend_hourly_cap": 1.5, "spend_daily_cap": -3}))
    s, prefs, notes = user_settings(config)
    assert s.spend_hourly_cap == 1.5 and s.spend_daily_cap == 20.0
    assert any("spend_daily_cap" in n for n in notes)
    assert Prefs.load(home).spend_daily_cap is None


def test_a_cap_changed_in_settings_is_used_at_once(tmp_path):
    from wingman.live.app import SettingsActions
    from wingman.prefs import Prefs

    s, logs = Settings(home=tmp_path), []
    actions = SettingsActions(s, Prefs(), None, None, None, None, False, logs.append)
    actions.set_pref("spend_hourly_cap", "1")
    assert spend.ledger().hourly == 1.0 and s.spend_hourly_cap == 1.0
    assert Prefs.load(tmp_path).spend_hourly_cap == 1.0
    actions.set_pref("spend_soft_target", "2")
    assert any("above the hourly cap" in line for line in logs)  # kept, with a warning


def test_the_settings_menus_offer_the_usual_amounts_and_the_current_one():
    from wingman import settings_model as sm

    options = sm.spend_options("spend_hourly_cap", 3.0)
    assert ("3", "$3.00") in options and ("5", "$5.00") in options
    assert options[0] == ("0", "$0 (no hosted model calls)")


# ---------------------------------------------------------------------------------------------- events and per task


def test_the_budget_event_and_the_task_end_spend_survive_run_jsonl():
    b = ev.Budget(hour=0.1, day=0.2, per_hour=0.3, hourly_cap=5, soft_target=0.5, daily_cap=10, state="ok")
    assert ev.from_record(json.loads(json.dumps(ev.to_record(b)))) == b
    end = ev.TaskEnd(outcome="done", result="r", cost=0.01, day_cost=0.5,
                     spend=({"role": "advisor", "model": "m", "cost": 0.01, "calls": 1, "estimated": 0},))
    assert ev.from_record(json.loads(json.dumps(ev.to_record(end)))) == end


def test_the_task_line_says_the_cost_by_role_and_model_and_the_day():
    assert spend.task_line({"cost": 0, "by": [], "day": 1.234}) == "hosted spend: $0 (local models only) · today $1.23"
    line = spend.task_line({"cost": 0.0123, "day": 2.5, "by": [
        {"role": "text brain", "model": "gpt-x", "cost": 0.01, "calls": 3, "estimated": 0},
        {"role": "careful", "model": "gpt-x", "cost": 0.001, "calls": 1, "estimated": 0},
        {"role": "advisor", "model": "claude", "cost": 0.0023, "calls": 1, "estimated": 1}]})
    # the panel's names for the roles, never the internal ids
    assert line == ("hosted spend: $0.012 (Planner Model (Slow) gpt-x $0.010 ×3, Planner Model (Slow), second look "
                    "gpt-x $0.0010, Advisor claude $0.0023 (estimated)) · today $2.50")


def test_a_soft_target_of_zero_says_so_without_an_hourly_amount():
    line = spend.soft_line(0.02, 0.5, 0.0)
    assert "$0.00 an hour" not in line and line.startswith("Slowing down: the spend target is $0")
    assert spend.soft_line(0.6, 0.5, 0.5).startswith("Slowing down: hosted models are at the spend target ($0.50 an "
                                                      "hour: $0.60 spent in the last hour)")


# ---------------------------------------------------------------------------------------------- calls cut short


class _Body(httpx.SyncByteStream):
    """A streamed body: the chunks, then (endless) the same delta again and again until the reader hangs up."""

    def __init__(self, chunks, endless=None):
        self.chunks, self.endless, self.closed = chunks, endless, threading.Event()

    def __iter__(self):
        yield from self.chunks
        while self.endless is not None and not self.closed.is_set():
            time.sleep(0.01)
            yield self.endless

    def close(self):
        self.closed.set()


def _anthropic_event(e) -> bytes:
    return f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode()


# per provider: (profile, content type, opening chunks, one delta, a mid-stream error, closing chunks)
CUT = {
    "anthropic": (
        ModelProfile(name="claude", provider="anthropic", model="c", max_tokens=1000, json_mode=False,
                     api_key_env="ANTHROPIC_API_KEY", input_usd_per_mtok=1.0, output_usd_per_mtok=4.0),
        "text/event-stream",
        [_anthropic_event({"type": "message_start", "message": {"usage": {"input_tokens": 100, "output_tokens": 1}}})],
        lambda t: _anthropic_event({"type": "content_block_delta", "index": 0,
                                    "delta": {"type": "text_delta", "text": t}}),
        _anthropic_event({"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}),
        [_anthropic_event({"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                           "usage": {"output_tokens": 7}})]),
    "openai": (
        ModelProfile(name="gpt", provider="openai", model="g", base_url="http://api.example/v1", max_tokens=1000,
                     json_mode=False, input_usd_per_mtok=1.0, output_usd_per_mtok=4.0),
        "text/event-stream", [],
        lambda t: f"data: {json.dumps({'choices': [{'index': 0, 'delta': {'content': t}}]})}\n\n".encode(),
        f"data: {json.dumps({'error': {'message': 'server error'}})}\n\n".encode(),
        [f"data: {json.dumps({'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})}\n\n".encode(),
         f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': 100, 'completion_tokens': 7}})}\n\n".encode(),
         b"data: [DONE]\n\n"]),
    "ollama relay": (
        ModelProfile(name="relayed", provider="ollama", model="kimi:cloud", max_tokens=1000, json_mode=False,
                     input_usd_per_mtok=1.0, output_usd_per_mtok=4.0),
        "application/x-ndjson", [],
        lambda t: (json.dumps({"message": {"content": t}, "done": False}) + "\n").encode(),
        (json.dumps({"error": "model runner stopped"}) + "\n").encode(),
        [(json.dumps({"message": {"content": ""}, "done": True, "prompt_eval_count": 100, "eval_count": 7})
          + "\n").encode()]),
}
CAP_OUT = 1000 * 4.0 / 1e6   # the whole output cap at $4 per million


@pytest.fixture
def _keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", fake_key(9))


@pytest.mark.parametrize("provider", CUT)
def test_a_call_that_ends_normally_is_charged_its_final_usage(provider, _keys):
    profile, ctype, opening, delta, _, closing = CUT[provider]
    body = _Body([*opening, delta("hello"), *closing])
    client = make_client(profile, mock(httpx.Response(200, headers={"content-type": ctype}, stream=body))[1])
    assert "".join(client.stream("s", "u")) == "hello"
    ledger = spend.ledger()
    assert ledger.estimated == 0 and client.last_usage.final is True
    assert ledger.total == pytest.approx((100 * 1.0 + 7 * 4.0) / 1e6)


@pytest.mark.parametrize("provider", CUT)
def test_a_call_cancelled_before_its_headers_is_charged_its_whole_output_cap(provider, _keys):
    profile = CUT[provider][0]
    release = threading.Event()

    def slow(request):
        release.wait(5)  # the provider is reading the prompt: no headers yet
        return answer()

    cancel = threading.Event()
    threading.Timer(0.1, cancel.set).start()
    try:
        assert list(make_client(profile, httpx.MockTransport(slow)).stream("s", "u", cancel=cancel)) == []
    finally:
        release.set()
    ledger = spend.ledger()
    assert ledger.calls == 1 and ledger.estimated == 1 and ledger.reserved() == 0
    assert ledger.total == pytest.approx((spend.request_tokens("s", "u") * 1.0) / 1e6 + CAP_OUT)


@pytest.mark.parametrize("provider", CUT)
def test_a_call_cancelled_mid_stream_is_charged_its_whole_output_cap_not_its_first_count(provider, _keys):
    profile, ctype, opening, delta, _, _ = CUT[provider]
    body = _Body([*opening, delta("x"), delta("y")], endless=delta("more"))
    client = make_client(profile, mock(httpx.Response(200, headers={"content-type": ctype}, stream=body))[1])
    cancel = threading.Event()
    it = client.stream("s", "u", cancel=cancel)
    assert [next(it), next(it)] == ["x", "y"]
    cancel.set()
    list(it)
    ledger = spend.ledger()
    assert ledger.calls == 1 and ledger.estimated == 1 and client.last_usage.final is False
    # Anthropic's message_start said 1 output token: provisional, not what the provider bills
    assert ledger.total >= CAP_OUT
    assert client.last_usage.charged == pytest.approx(ledger.total)


@pytest.mark.parametrize("provider", CUT)
def test_a_call_ended_by_an_error_mid_stream_is_charged_its_whole_output_cap(provider, _keys):
    profile, ctype, opening, delta, error, _ = CUT[provider]
    body = _Body([*opening, delta("x"), error])
    client = make_client(profile, mock(httpx.Response(200, headers={"content-type": ctype}, stream=body))[1])
    with pytest.raises(ModelError):
        list(client.stream("s", "u"))
    ledger = spend.ledger()
    assert ledger.calls == 1 and ledger.estimated == 1 and ledger.reserved() == 0
    assert ledger.total >= CAP_OUT


def test_a_call_cut_short_with_thinking_off_is_charged_the_text_it_sent_and_a_little_more():
    from dataclasses import replace

    profile, ctype, opening, delta, _, _ = CUT["ollama relay"]
    profile = replace(profile, think=False)
    body = _Body([delta("x" * 350)], endless=delta("more"))
    client = make_client(profile, mock(httpx.Response(200, headers={"content-type": ctype}, stream=body))[1])
    cancel = threading.Event()
    it = client.stream("s", "u", cancel=cancel)
    next(it)
    cancel.set()
    list(it)
    out = spend.ledger().tokens_out
    assert 100 + spend.START_OUTPUT_TOKENS <= out < 1000  # 350 characters received, not the output cap
    # and what was reported so far wins when it is larger
    usage = Usage(input_tokens=10, output_tokens=600, final=False, received_chars=35, may_think=False)
    assert Spend(profile).charge(usage) == pytest.approx((10 * 1.0 + 600 * 4.0) / 1e6)


def _fails_then(error, then):
    tries = []

    def handler(request):
        tries.append(request)
        if len(tries) == 1:
            raise error
        return then

    return tries, httpx.MockTransport(handler)


def test_a_retry_after_the_request_was_sent_charges_the_lost_attempt_too():
    # a read timeout after the request went out: the provider may have taken (and billed) it
    tries, t = _fails_then(httpx.ReadTimeout("no reply in time"), answer(usage=(1000, 10)))
    assert "".join(make_client(HOSTED, t).stream("s", "u")) == "ok"
    ledger = spend.ledger()
    assert len(tries) == 2 and ledger.calls == 2 and ledger.estimated == 1
    lost = (spend.request_tokens("s", "u") * 1.0 + 100 * 4.0) / 1e6  # its request and whole output cap
    assert ledger.total == pytest.approx((1000 * 1.0 + 10 * 4.0) / 1e6 + lost)
    assert ledger.reserved() == 0


def test_a_retry_after_the_connection_never_opened_charges_only_the_call_that_went_through():
    tries, t = _fails_then(httpx.ConnectError("no route"), answer(usage=(1000, 10)))
    assert "".join(make_client(HOSTED, t).stream("s", "u")) == "ok"
    ledger = spend.ledger()
    assert len(tries) == 2 and ledger.calls == 1 and ledger.estimated == 0
    assert ledger.total == pytest.approx((1000 * 1.0 + 10 * 4.0) / 1e6)


def test_both_attempts_lost_after_sending_are_both_charged():
    def handler(request):
        raise httpx.RemoteProtocolError("server disconnected without sending a response")

    with pytest.raises(ModelError):
        "".join(make_client(HOSTED, httpx.MockTransport(handler)).stream("s", "u"))
    ledger = spend.ledger()
    assert ledger.calls == 2 and ledger.reserved() == 0


# ---------------------------------------------------------------------------------------------- read-only, $0, clock


def test_a_read_only_home_with_a_valid_record_counts_in_memory_from_its_day_total(tmp_path):
    folder = tmp_path / "ro"
    folder.mkdir()
    path = folder / "spend.json"
    Spend(path=path).charge(Usage(input_tokens=300_000, output_tokens=0), profile=HOSTED)  # $0.30 recorded today
    (folder / "spend.json.lock").unlink()  # as on a home that was copied, or made read-only, without it
    folder.chmod(0o500)  # no lock file can be made beside it now
    try:
        ledger = Spend(path=path)
        assert not ledger.broken and ledger.state()["state"] == "ok"
        assert ledger.today() == pytest.approx(0.30)  # never from $0
        ledger.admit(HOSTED, 10)
        ledger.charge(Usage(input_tokens=100_000, output_tokens=0), profile=HOSTED)
        ledger.charge(Usage(input_tokens=100_000, output_tokens=0), profile=HOSTED)
        assert ledger.today() == pytest.approx(0.50)
    finally:
        folder.chmod(0o700)
    said = [n for n in ledger.notices if "can be read but not written" in n]
    assert len(said) == 1 and "$0.300" in said[0]
    assert not any("cannot be written" in n for n in ledger.notices)


def test_a_cap_of_zero_means_hosted_models_are_off_said_once_not_paused():
    ledger = Spend(hourly=0.0, soft=0.0, daily=10)
    seen = []
    ledger.listen(lambda kind, line: seen.append((kind, line)))
    first, again = ledger.state(), ledger.state()
    assert first["state"] == again["state"] == "off" and first["cap"] == "off"
    assert first["line"].startswith("Hosted models are off: the hourly cap is $0")
    assert [k for k, _ in seen] == ["notice"]  # said once
    with pytest.raises(CapReached) as got:
        ledger.admit(HOSTED, 10)  # still no hosted call
    assert got.value.cap == "off" and spend.cap_of(str(got.value)) == "off"
    assert Spend(hourly=5, soft=0.5, daily=0.0).state()["state"] == "off"
    from wingman.live.face import budget_words
    from wingman.live.log_text import lines_of

    b = ev.Budget(**first)
    assert budget_words(b) is None  # no pause banner on the card for local-only work
    assert lines_of(b) == ["$ " + first["line"]]


def test_a_clock_set_back_across_midnight_keeps_the_days_spend(tmp_path):
    path = tmp_path / "spend.json"
    after_midnight = time.mktime((2026, 12, 19, 0, 5, 0, 0, 0, -1))
    ledger, clock = ledger_at(path, after_midnight)
    ledger.charge(Usage(input_tokens=200_000, output_tokens=0), profile=HOSTED)  # $0.20 on the 19th
    clock[0] -= 600  # set back to 23:55 on the 18th
    assert ledger.today() == pytest.approx(0.20)
    ledger.charge(Usage(input_tokens=100_000, output_tokens=0), profile=HOSTED)
    clock[0] += 1200  # forward again, the 19th
    assert ledger.today() == pytest.approx(0.30)
    assert ledger_at(path, clock[0])[0].today() == pytest.approx(0.30)
