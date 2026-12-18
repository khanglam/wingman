"""The model list Settings edits (model_list.py) and how Settings labels and filters it (settings_model.py). Fakes
only: no network, no real Keychain, no AppKit."""

import json

import httpx
import pytest

from wingman import model_list as ml
from wingman import secrets
from wingman import settings_model as sm
from wingman.config import BUILTIN_MODELS, ModelProfile, Settings, is_cloud_tag
from wingman.models import make_client
from wingman.prefs import Prefs


@pytest.fixture
def keychain(monkeypatch):
    for p in secrets.PROVIDERS.values():
        monkeypatch.delenv(p.env, raising=False)
    fake = secrets.FakeKeychain()
    secrets.use_backend(fake)
    yield fake
    secrets.use_backend(None)


def settings():
    s = Settings()
    s.models = {n: ModelProfile(name=n, **spec) for n, spec in BUILTIN_MODELS.items()}
    return s


LOCAL_TAGS = {"models": [  # the shape of a real local Ollama 0.40 /api/tags
    {"name": "qwen4:35b-a3b-q4_K_M", "size": 36_981_025_364, "capabilities": ["completion", "vision", "thinking"]},
    {"name": "qwen3-vl:30b-a3b-instruct-q4_K_M", "size": 19_644_343_930, "capabilities": ["completion", "vision"]},
    {"name": "qwen3-coder:480b-cloud", "size": 382, "remote_host": "https://ollama.com:443",
     "capabilities": ["completion", "tools"]},
    {"name": "deepseek-v3.1:671b-cloud", "size": 405, "remote_host": "https://ollama.com:443",
     "capabilities": ["completion", "tools", "thinking"]},
    {"name": "nomic-embed-text", "size": 274_000_000, "capabilities": ["embedding"]},
]}


def retired_show(url, model):
    assert url == "http://localhost:11434/api/show"
    if model == "deepseek-v3.1:671b-cloud":
        return {"error": "deepseek-v3.1:671b was retired on July 15, 2026. Try glm-5.3-flash:cloud. (ref: abc)"}
    return {"capabilities": ["completion"]}


def local():
    found, problem = ml.available("ollama", get=lambda url, headers, timeout: LOCAL_TAGS, show=retired_show,
                                  cloud_lookups=True)
    assert problem == ""
    return found


def test_reading_the_local_list_asks_ollama_nothing_it_relays_to_ollama_com():
    """Opening Settings reads the local Ollama's tags; the per-cloud-tag /api/show (relayed to ollama.com) is only done
    when he presses List models."""
    def no_show(url, model):
        raise AssertionError("/api/show relays a cloud tag to ollama.com")
    found, problem = ml.available("ollama", get=lambda url, headers, timeout: LOCAL_TAGS, show=no_show)
    assert problem == "" and any(m.cloud for m in found) and not any(m.retired for m in found)


def test_hidden_providers_are_left_out_of_the_sheet_and_the_advisor_menu():
    from wingman import settings_model as sm
    from wingman.prefs import Prefs

    prefs = Prefs(hidden_providers=["openrouter", "ollama-cloud"])
    assert [k.id for k in ml.offered(prefs)] == ["ollama", "anthropic", "openai"]
    values = [o.value for o in sm.advisor_options(Settings(), prefs, "", defaults={"openrouter": "a/b"})]
    assert not any(v.startswith(("openrouter", "ollama-cloud")) for v in values) and "anthropic" in values
    assert "openrouter:a/b" in [o.value for o in sm.advisor_options(Settings(), prefs, "openrouter:a/b",
                                                                   defaults={})]  # the current choice still shows


# ---------------------------------------------------------------- where a model runs


def test_a_cloud_tag_in_the_local_ollama_is_cloud_not_local():
    assert is_cloud_tag("qwen3-coder:480b-cloud") and is_cloud_tag("glm-4.6:cloud")
    assert not is_cloud_tag("qwen4:35b-a3b-q4_K_M") and not is_cloud_tag("cloudy")
    tag = ModelProfile(name="t", provider="ollama", model="deepseek-v3.1:671b-cloud")
    assert not tag.local and tag.key_provider is None  # the Ollama app is signed in; no key of ours
    assert ModelProfile(name="q", provider="ollama", model="qwen4:35b-a3b-q4_K_M").local
    assert not ModelProfile(name="c", provider="ollama-cloud", model="gemma4:31b").local
    assert ModelProfile(name="l", provider="openai", base_url="http://127.0.0.1:8080/v1", model="x").local
    assert ModelProfile(name="a", provider="anthropic", model="claude-opus-5-5").key_provider == "anthropic"


def test_labels_say_where_it_runs_and_whether_it_sees_images():
    found = local()
    assert [m.id for m in found if m.answers] == ["deepseek-v3.1:671b-cloud", "qwen3-coder:480b-cloud",
                                                  "qwen3-vl:30b-a3b-instruct-q4_K_M", "qwen4:35b-a3b-q4_K_M"]
    embedder = next(m for m in found if m.id == "nomic-embed-text")  # kept, so the list shows what is on disk
    assert embedder.unusable.startswith("It does not answer prompts")
    tag = next(m for m in found if m.id == "qwen3-coder:480b-cloud")
    assert tag.cloud and tag.vision is False
    p = lambda **kw: ModelProfile(name="n", **kw)  # noqa: E731
    assert sm.option_label("coder", p(provider="ollama", model="qwen3-coder:480b-cloud", vision=False), found) \
        == "coder (cloud · Ollama, text only)"
    assert sm.option_label("vl", p(provider="ollama", model="qwen3-vl:30b-a3b-instruct-q4_K_M"), found) \
        == "vl (local, 19.6 GB, sees images)"
    assert sm.option_label("g", p(provider="ollama-cloud", model="gemma4:31b"), found) == "g (cloud · Ollama, sees images)"
    assert sm.option_label("c", p(provider="anthropic", model="claude-opus-5-5"), found) \
        == "c (cloud · Anthropic, sees images)"
    assert sm.option_label("x", p(provider="ollama", model="llama3.2:3b"), found) == "x (local, not pulled, sees images)"


def test_the_line_under_a_cloud_choice_says_what_is_sent_and_never_that_nothing_leaves(keychain):
    s = settings()
    s.models["tag"] = ModelProfile(name="tag", provider="ollama", model="kimi-k3:cloud")
    s.models["oc"] = ModelProfile(name="oc", provider="ollama-cloud", model="gemma4:31b")
    options = {o.value: o for o in sm.role_options(s, Prefs(), "reactive", [])}
    assert sm.role_note("reactive", options["qwen4"]) == "Runs on this Mac. Nothing leaves it."
    tag = sm.role_note("reactive", options["tag"])
    assert "Nothing leaves" not in tag and "a screenshot and the text of the screen it works on at every step" in tag
    assert "the same lessons, step history and check lines a model on this Mac would get" in tag
    assert "through the Ollama app" in tag
    oc = sm.role_note("reactive", options["oc"])
    assert oc.startswith("Runs at Ollama, which gets") and "Needs an API key from Ollama Cloud" in oc
    secrets.set("ollama-cloud", "test-key-O1")
    assert sm.role_note("reactive", options["oc"]).endswith("Uses your Ollama Cloud key.")
    careful = {o.value: o for o in sm.role_options(s, Prefs(), "deliberate", [])}
    assert "one screenshot, if it sees images, to find the numbers to track" in sm.role_note("deliberate",
                                                                                           careful["oc"])
    for role in ("coder", "verify", "triage"):
        options = {o.value: o for o in sm.role_options(s, Prefs(), role, [])}
        note = sm.role_note(role, options["oc"])
        assert "no screenshots" in note and "the same lessons, step history and check lines" in note


def test_a_cloud_model_renamed_in_the_local_ollama_still_counts_as_cloud():
    """`ollama cp glm-4.6:cloud myglm`: the name has no -cloud tag, but /api/tags gives it a remote_host."""
    s = settings()
    s.models["mine"] = ModelProfile(name="mine", provider="ollama", model="myglm")
    tags = sm.model_list._parse("ollama", {"models": [{"name": "myglm:latest", "size": 380,
                                                       "remote_host": "https://ollama.com:443"}]})
    p = s.models["mine"]
    assert p.local and sm.leaves_mac(p, tags) and not sm.leaves_mac(p, [])
    assert sm.where(p, tags) == "cloud · Ollama"
    options = {o.value: o for o in sm.role_options(s, Prefs(), "triage", tags)}
    assert sm.role_note("triage", options["mine"], local=tags).startswith("Runs at Ollama")
    s.triage_model = "mine"
    assert "Deciding (Ollama)" in sm.cloud_roles(s, tags) and "Deciding" not in sm.cloud_roles(s)


# ---------------------------------------------------------------- menus per role


def test_the_everyday_brain_is_offered_only_models_that_see_images():
    s = settings()
    s.models["coder480"] = ModelProfile(name="coder480", provider="ollama", model="qwen3-coder:480b-cloud",
                                        vision=False)
    reactive = [o.value for o in sm.role_options(s, Prefs(), "reactive", [])]
    coder = [o.value for o in sm.role_options(s, Prefs(), "coder", [])]
    assert "coder480" not in reactive and "coder480" in coder
    s.live_model = "coder480"  # chosen in the config file anyway: still shown, so the menu is true
    assert "coder480" in [o.value for o in sm.role_options(s, Prefs(), "reactive", [])]


def test_hidden_models_leave_the_menus_and_deciding_and_checking_start_with_same_as():
    s = settings()
    prefs = Prefs(hidden_models=["claude"])
    triage = sm.role_options(s, prefs, "triage", [])
    assert triage[0].value == "" and triage[0].label == "Same as the Everyday brain"
    assert "claude" not in [o.value for o in triage]
    verify = sm.role_options(s, prefs, "verify", [])[0]
    assert verify.label == "Same as the Careful brain" and sm.role_note("verify", verify).startswith("Runs on this Mac")
    rows = {r.name: r for r in sm.list_rows(s, prefs, [])}
    assert rows["claude"].hidden and rows["qwen4"].source == "built in"


# ---------------------------------------------------------------- add, edit, remove, hide


def test_add_edit_and_remove_a_model_added_in_settings(tmp_path):
    s, prefs = settings(), Prefs()
    spec = ml.entry("ollama-cloud", "gemma4:31b", vision=True, think=False)
    assert spec == {"provider": "ollama-cloud", "model": "gemma4:31b", "vision": True, "think": False}
    assert ml.add(s, prefs, "gemma", spec) == ""
    assert s.models["gemma"].provider == "ollama-cloud" and s.models["gemma"].base_url == "https://ollama.com"
    assert ml.add(s, prefs, "qwen4", spec).startswith("“qwen4” is already a built in model")
    assert ml.add(s, prefs, "x", {**spec, "model": ""}) == "Pick or type a model id."
    assert ml.add(s, prefs, "gemma", {**spec, "max_tokens": 2000}) == ""  # edit: replaces its own entry
    assert s.models["gemma"].max_tokens == 2000
    prefs.save(tmp_path)
    again = Prefs.load(tmp_path)
    assert again.models == {"gemma": {**spec, "max_tokens": 2000}}
    fresh = settings()
    assert sm.apply_role_prefs(fresh, again) == [] and fresh.models["gemma"] == s.models["gemma"]
    assert ml.remove(s, prefs, "gemma") == "" and "gemma" not in s.models and prefs.models == {}


def test_a_model_in_use_cannot_be_removed_or_hidden():
    s, prefs = settings(), Prefs(advisor_model="claude")
    ml.add(s, prefs, "gemma", ml.entry("ollama-cloud", "gemma4:31b", vision=True))
    s.live_model = s.verify_model = "gemma"
    said = ml.remove(s, prefs, "gemma")
    assert said == "“gemma” is the Everyday brain and Checking. Pick another model there first, then remove it."
    assert "gemma" in s.models
    assert ml.remove(s, prefs, "claude").endswith("then remove it.") and "the Advisor" in ml.remove(s, prefs, "claude")
    assert "the Careful brain" in ml.remove(s, prefs, "qwen4-think")
    free = Prefs()
    assert ml.remove(s, free, "claude") == "" and free.hidden_models == ["claude"]
    assert "claude" in s.models  # a built-in is hidden, never deleted
    ml.unhide(free, "claude")
    assert free.hidden_models == []


def test_an_entry_that_clashes_with_the_config_file_or_cannot_be_read_is_skipped_with_a_note():
    s = settings()
    prefs = Prefs(models={"qwen4": {"provider": "ollama-cloud", "model": "x"},
                          "bad": {"provider": "gemini", "model": "y"},
                          "ok": {"provider": "anthropic", "model": "claude-opus-5-5"}})
    notes = ml.apply(s, prefs)
    assert s.models["qwen4"].provider == "ollama" and s.models["ok"].provider == "anthropic"
    assert "bad" not in s.models and len(notes) == 2
    assert ml.apply(s, prefs) == notes  # applying twice changes nothing


def test_old_ollama_choices_become_list_entries(tmp_path):
    (tmp_path / "prefs.json").write_text(json.dumps({"deliberate_model": "ollama:llama3.2:3b",
                                                     "live_model": "ollama:qwen3-vl:8b"}))
    prefs = Prefs.load(tmp_path)
    assert prefs.deliberate_model == "llama3.2:3b" and prefs.live_model == "qwen3-vl:8b"
    assert prefs.models["llama3.2:3b"] == {"provider": "ollama", "model": "llama3.2:3b", "vision": False}
    assert prefs.models["qwen3-vl:8b"]["vision"] is True
    assert len(prefs.notes) == 2 and "model list" in prefs.notes[0]
    s = settings()
    sm.apply_role_prefs(s, prefs)
    assert s.role_profile("deliberate").model == "llama3.2:3b"


# ---------------------------------------------------------------- what each provider lists


def test_each_provider_is_listed_from_its_own_api_with_the_saved_key(keychain):
    seen = []

    def get(url, headers, timeout):
        seen.append((url, headers))
        return {
            "https://ollama.com/api/tags": {"models": [
                {"name": "gemma4:31b", "capabilities": ["completion", "thinking", "vision"]},
                {"name": "gpt-oss:120b", "capabilities": ["completion", "thinking"]},
                {"name": "clef:27b", "capabilities": ["decision", "vision"]}]},
            "https://openrouter.ai/api/v1/models": {"data": [
                {"id": "a/vision", "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
                 "pricing": {"prompt": "0.000002", "completion": "0.00001"}, "supported_parameters": ["reasoning"]},
                {"id": "b/images-out", "architecture": {"input_modalities": ["text"], "output_modalities": ["image"]}}]},
            "https://api.openai.com/v1/models": {"data": [{"id": "gpt-6.3-astra"}, {"id": "text-embedding-4"}]},
            "https://api.anthropic.com/v1/models": {"data": [{"id": "claude-opus-5-5"}]},
        }[url]

    assert ml.available("ollama-cloud", get=get)[1].startswith("No Ollama Cloud key is saved")
    secrets.set("ollama-cloud", "test-key-O1")
    secrets.set("openai", "test-key-A1")
    secrets.set("anthropic", "test-key-C3")
    cloud, _ = ml.available("ollama-cloud", get=get)
    assert [(m.id, m.vision, m.thinks) for m in cloud if m.answers] == [("gemma4:31b", True, True),
                                                                        ("gpt-oss:120b", False, True)]
    assert seen[-1][1] == {"Authorization": "Bearer test-key-O1"}
    router, _ = ml.available("openrouter", get=get)
    assert [(m.id, m.vision, m.thinks, m.input_usd_per_mtok, m.output_usd_per_mtok) for m in router] == [
        ("a/vision", True, True, 2.0, 10.0)]
    openai, _ = ml.available("openai", get=get)
    assert [(m.id, m.vision) for m in openai] == [("gpt-6.3-astra", None)]  # the list does not say: the user does
    claude, _ = ml.available("anthropic", get=get)
    assert claude[0].vision is True and seen[-1][1]["x-api-key"] == "test-key-C3"


def test_listing_failures_are_said_plainly_without_the_key(keychain):
    secrets.set("ollama-cloud", "test-key-O1")
    request = httpx.Request("GET", "https://ollama.com/api/tags")

    def rejected(url, headers, timeout):
        raise httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))

    def down(url, headers, timeout):
        raise httpx.ConnectError("boom test-key-O1")
    assert ml.available("ollama-cloud", get=rejected)[1] == "The saved key was not accepted. Check it under API keys."
    said = ml.available("ollama-cloud", get=down)[1]
    assert "ollama.com" in said and "test-key-O1" not in said
    assert ml.available("ollama", get=down) == ([], "Ollama is not running on this Mac (nothing answers at "
                                                     "localhost:11434).")


def test_what_the_add_sheet_fills_in_for_a_picked_model():
    vl = ml.Available("qwen3-vl:235b-cloud", vision=True, thinks=True)
    assert sm.suggested("ollama-cloud", vl) == {"vision": True, "think": False, "grid": True}
    assert sm.suggested("openai", ml.Available("gpt-6.3-astra")) == {"vision": False, "think": None, "grid": False}
    assert sm.suggested("anthropic", None)["vision"] is True
    assert sm.vision_note("openai", ml.Available("gpt-6.3-astra")).startswith("OpenAI's list does not say")
    assert sm.vision_note("ollama-cloud", vl) == "Ollama says it reads images."
    assert sm.sheet_note("ollama", ml.Available("qwen4", size=1), True).startswith("Runs on this Mac")
    assert "through the Ollama app" in sm.sheet_note("ollama", ml.Available("x:cloud", cloud=True), True)
    assert "cannot be the Everyday brain" in sm.sheet_note("ollama-cloud", ml.Available("gpt-oss:120b"), False)
    assert ml.default_name("gemma4:31b", "ollama-cloud", {"gemma4:31b": 1}) == "gemma4:31b · Ollama Cloud"


# ---------------------------------------------------------------- the client treats a relayed cloud model as cloud


def test_a_relayed_cloud_model_gets_a_cloud_retry_and_no_extra_prefix_call():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            return httpx.Response(503, json={"error": "upstream busy"})
        return httpx.Response(200, headers={"content-type": "application/x-ndjson"},
                              content=b'{"message":{"content":"ok"},"done":true}\n')
    p = ModelProfile(name="tag", provider="ollama", model="kimi-k3:cloud")
    client = make_client(p, httpx.MockTransport(handler))
    import wingman.models as models
    models.RETRY_WAIT, old = 0.0, models.RETRY_WAIT
    try:
        assert client.complete("sys", "hello", stable="the same long prefix") == "ok"
    finally:
        models.RETRY_WAIT = old
    assert len(calls) == 2 and all(c["messages"][-1]["content"] == "hello" for c in calls)  # retried, no prefix call


def test_a_relayed_cloud_model_rejected_by_ollama_says_to_sign_in():
    from wingman.models import ModelError

    p = ModelProfile(name="tag", provider="ollama", model="kimi-k3:cloud")
    client = make_client(p, httpx.MockTransport(lambda r: httpx.Response(401, json={"error": "unauthorized"})))
    with pytest.raises(ModelError, match="not signed in to ollama.com"):
        client.complete("s", "u")
    assert sm.test_model(p, make=lambda _: client)[1].startswith("The Ollama app on this Mac is not signed in")


def test_a_retired_cloud_model_is_said_plainly():
    from wingman.models import ModelError

    p = ModelProfile(name="tag", provider="ollama", model="qwen3-coder:480b-cloud")
    body = {"error": "qwen3-coder:480b was retired on July 15, 2026."}
    client = make_client(p, httpx.MockTransport(lambda r: httpx.Response(410, json=body)))
    with pytest.raises(ModelError, match="Ollama has retired the model 'qwen3-coder:480b-cloud'"):
        client.complete("s", "u")


def test_a_retired_cloud_tag_is_labelled_retired_and_left_out_of_the_menus():
    found = local()
    gone = next(m for m in found if m.id == "deepseek-v3.1:671b-cloud")
    assert gone.retired == "deepseek-v3.1:671b was retired on July 15, 2026. Try glm-5.3-flash:cloud."
    assert next(m for m in found if m.id == "qwen3-coder:480b-cloud").retired == ""
    s = settings()
    s.models["ds"] = ModelProfile(name="ds", provider="ollama", model="deepseek-v3.1:671b-cloud", vision=False)
    assert sm.option_label("ds", s.models["ds"], found) == "ds (retired by Ollama, text only)"
    assert "ds" not in [o.value for o in sm.role_options(s, Prefs(), "coder", found)]
    s.coder_model = "ds"  # still the Coder: shown as it is, so it can be changed
    assert "ds" in [o.value for o in sm.role_options(s, Prefs(), "coder", found)]


# ---------------------------------------------------------------- every entry point sees what Settings chose


def settings_home(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    (tmp_path / "prefs.json").write_text(json.dumps({
        "models": {"gemma": ml.entry("ollama-cloud", "gemma4:31b", True, think=False)},
        "live_model": "gemma", "verify_model": "gemma", "deliberate_model": "ollama:llama3.2:3b"}))
    return config


def test_run_uses_the_models_and_roles_chosen_in_settings(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    import wingman.cli as cli

    config = settings_home(tmp_path)
    seen = []

    class Engine:
        session = SimpleNamespace(stop_task=lambda: None)

        def close(self):
            pass

    monkeypatch.setattr(cli, "_engine", lambda s, args: seen.append(s) or Engine())
    monkeypatch.setattr("wingman.live.console.Console.run_one", lambda self, request: {"success": True})
    assert cli.main(["run", "open", "notes", "--config", str(config)]) == 0
    for s in seen:
        assert s.role_profile("reactive").model == "gemma4:31b" and not s.role_profile("reactive").local
        assert s.role_profile("verify").name == "gemma" and s.role_profile("deliberate").model == "llama3.2:3b"
    assert "llama3.2:3b is now in the model list" in capsys.readouterr().err  # the migration, said once
    assert json.loads((tmp_path / "prefs.json").read_text())["deliberate_model"] == "llama3.2:3b"  # and saved
    assert cli.main(["run", "x", "--config", str(config), "--model", "qwen4"]) == 0
    assert seen[-1].live_model == "qwen4"  # a flag still wins for that run


def test_run_resume_says_when_there_is_nothing_to_resume_and_run_mentions_a_saved_task(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    import wingman.cli as cli
    from wingman.live import ongoing

    config = settings_home(tmp_path)
    engines, timeouts = [], []

    class Engine:
        session = SimpleNamespace(stop_task=lambda: None)

        def close(self):
            pass

    monkeypatch.setattr(cli, "_engine", lambda s, args: engines.append(1) or Engine())
    monkeypatch.setattr("wingman.live.console.Console.run_one",
                        lambda self, request: timeouts.append((request, self.timeout)) or {"success": True})
    assert cli.main(["run", "resume", "--config", str(config)]) == 1  # nothing saved: never sent to a model
    assert "no unfinished long task to resume" in capsys.readouterr().err and engines == []
    ongoing.atomic_write(ongoing.state_path(tmp_path), {"goal": "grind XP"})
    assert cli.main(["run", "open", "notes", "--config", str(config)]) == 0
    assert capsys.readouterr().out.count("an unfinished long task is saved (grind XP)") == 1
    assert cli.main(["run", "Resume.", "--config", str(config)]) == 0
    assert timeouts[-1] == ("Resume.", cli.RESUME_HOURS * 3600) and cli.RESUME_HOURS == 12


def test_doctor_checks_the_roles_chosen_in_settings_and_lists_the_models(tmp_path, monkeypatch, capsys):
    from argparse import Namespace

    from test_doctor import FakeProbes
    from wingman.cli import cmd_doctor

    config = settings_home(tmp_path)
    secrets.use_backend(secrets.FakeKeychain())
    try:
        cmd_doctor(Namespace(config=config, json=True, models=False), probes=FakeProbes())
        doctor = json.loads(capsys.readouterr().out)
        monkeypatch.setattr("wingman.models.check_reachable", lambda p: "ok")
        cmd_doctor(Namespace(config=config, json=False, models=True), probes=FakeProbes())
        listed = capsys.readouterr().out
    finally:
        secrets.use_backend(None)
    text = json.dumps(doctor)
    assert "gemma (ollama-cloud, gemma4:31b)" in text and "llama3.2:3b" in text
    assert "\nmodels\n" in listed and any(l.split()[:1] == ["gemma"] and l.endswith("ok") for l in listed.splitlines())


def test_the_benchmark_reads_the_config_file_alone(tmp_path):
    import wingman.cli as cli

    config = settings_home(tmp_path)
    seen = []

    class Agent:
        def __init__(self, s, **kw):
            seen.append(s)

        def close(self):
            pass

    cli.cmd_bench(cli.build_parser().parse_args(["bench", "--config", str(config), "--results",
                                                 str(tmp_path / "r.jsonl")]),
                  make_agent=Agent, suite=lambda *a, **k: [], log=lambda _: None)
    assert seen[0].live_model == "qwen4" and "gemma" not in seen[0].models
