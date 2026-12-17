"""API keys (wingman.secrets, with the fake Keychain) and the Settings window's view-model (settings_model). No real
Keychain, no network, no AppKit."""

import pytest

from wingman import secrets
from wingman import settings_model as sm
from wingman.prefs import Prefs


@pytest.fixture
def keychain(monkeypatch):
    for p in secrets.PROVIDERS.values():
        monkeypatch.delenv(p.env, raising=False)
    fake = secrets.FakeKeychain()
    secrets.use_backend(fake)
    yield fake
    secrets.use_backend(None)


# ---------------------------------------------------------------- secrets


def test_keys_go_to_the_keychain_under_wingman_and_the_provider_id(keychain):
    assert secrets.get("anthropic") is None and not secrets.has("anthropic")
    secrets.set("anthropic", "  sk-ant-api03-abcdefghijklmnop  ")
    assert keychain.items == {("wingman", "anthropic"): "sk-ant-api03-abcdefghijklmnop"}
    assert secrets.get("anthropic") == "sk-ant-api03-abcdefghijklmnop"
    assert secrets.has("anthropic") and secrets.source("anthropic") == "keychain"
    assert secrets.delete("anthropic") is True and secrets.delete("anthropic") is False
    assert secrets.get("anthropic") is None
    with pytest.raises(ValueError):
        secrets.set("openai", "   ")
    with pytest.raises(KeyError):
        secrets.set("gemini", "x")


def test_the_environment_variable_is_the_fallback(keychain, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-fromtheenvironment")
    assert secrets.get("openrouter") == "sk-or-v1-fromtheenvironment" and secrets.source("openrouter") == "env"
    secrets.set("openrouter", "sk-or-v1-fromthekeychain1")
    assert secrets.get("openrouter") == "sk-or-v1-fromthekeychain1"  # the Keychain first
    assert secrets.PROVIDERS["ollama-cloud"].env == "OLLAMA_API_KEY"


def test_redact_hides_every_known_key_and_key_shaped_text(keychain, monkeypatch):
    secrets.set("openai", "my-company-proxy-key-123")  # not key-shaped: hidden because it is known
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-zzzzzzzzzzzz")
    text = ("HTTP 401 for my-company-proxy-key-123; header x-api-key: abc123secretvalue; "
            "Authorization: Bearer sk-proj-ABCDEFGHIJKLMNOPQRSTUV; env sk-ant-api03-zzzzzzzzzzzz")
    out = secrets.redact(text)
    for secret in ("my-company-proxy-key-123", "abc123secretvalue", "sk-proj-ABCDEFGHIJKLMNOPQRSTUV",
                   "sk-ant-api03-zzzzzzzzzzzz"):
        assert secret not in out
    assert "HTTP 401" in out and out.count("[key hidden]") == 4
    secrets.delete("openai")
    assert "my-company-proxy-key-123" not in secrets.redact("again my-company-proxy-key-123")  # still scrubbed


# ---------------------------------------------------------------- models per role


def _settings():
    from wingman.config import BUILTIN_MODELS, ModelProfile, Settings

    s = Settings()
    s.models = {n: ModelProfile(name=n, **spec) for n, spec in BUILTIN_MODELS.items()}
    return s


def test_role_prefs_are_applied_with_the_models_added_in_settings():
    s = _settings()
    prefs = Prefs(models={"llama": {"provider": "ollama", "model": "llama3.2:3b", "vision": False}},
                  deliberate_model="llama", coder_model="gone-profile", verify_model="")
    notes = sm.apply_role_prefs(s, prefs)
    assert s.deliberate_model == "llama" and s.role_profile("deliberate").model == "llama3.2:3b"
    assert s.verify_model == "" and s.role_profile("verify").name == "llama"  # "Same as the Careful brain"
    assert s.coder_model == "qwen4-code" and len(notes) == 1 and "gone-profile" in notes[0]


def test_the_advisor_is_cloud_only_and_stored_as_provider_and_model():
    options = sm.advisor_options("", defaults={"anthropic": "claude-opus-5-5", "openrouter": "anthropic/claude-x"})
    assert options[0].value == "" and options[0].label == "None"
    by = {o.key_provider: o for o in options[1:]}
    assert set(by) == {"anthropic", "openai", "openrouter", "ollama-cloud"}
    assert by["anthropic"].value == "anthropic:claude-opus-5-5"
    assert by["openai"].value == "openai"  # no default known: the provider's own default
    custom = sm.advisor_options("ollama-cloud:gpt-oss:120b", defaults={})
    assert custom[-1].value == "ollama-cloud:gpt-oss:120b" and custom[-1].key_provider == "ollama-cloud"


def test_what_leaves_the_mac_is_said_plainly():
    claude = sm.ModelOption("anthropic:claude-opus-5-5", "Anthropic", "anthropic")
    text = sm.leaves_the_mac(True, "auto", "screen", claude)
    assert "whole screen" in text and "Anthropic" in text and "Password fields are blacked out" in text
    assert "text of the window" in text and "never sent" in text
    assert "only the window" in sm.leaves_the_mac(True, "ask", "window", claude)
    assert "asks you before" in sm.leaves_the_mac(True, "ask", "window", claude)
    assert sm.leaves_the_mac(False, "auto", "screen", claude).startswith("The advisor is off")
    assert sm.leaves_the_mac(True, "never", "screen", claude) == "The advisor is off. Nothing is sent anywhere."
    s = _settings()
    assert sm.cloud_roles(s) == ""
    s.live_model, s.verify_model = "claude", "claude"
    assert sm.cloud_roles(s) == "the Everyday brain (Anthropic), Deciding (Anthropic) and Checking (Anthropic)"
    off = sm.leaves_the_mac(False, "auto", "screen", claude, sm.cloud_roles(s))
    assert off.startswith("The advisor is off. Besides the advisor, the Everyday brain (Anthropic)")
    assert "Nothing is sent" not in off


def test_key_status_words(keychain, monkeypatch):
    assert sm.key_status("openai") == "Not set"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-x")
    assert sm.key_status("openai") == "From the OPENAI_API_KEY environment variable"
    secrets.set("openai", "sk-proj-abcdefghijklmnopqrstu")
    assert sm.key_status("openai") == "Saved in Keychain"


# ---------------------------------------------------------------- the Test button


class FakeClient:
    def __init__(self, reply="OK", error=None, clock=None):
        self.reply, self.error, self.calls = reply, error, []

    def stream(self, system, text, image_jpeg=None, cancel=None, **kw):
        self.calls.append((text, image_jpeg is not None))
        if self.error:
            raise self.error
        yield from self.reply.split(" ")


def test_the_test_button_makes_one_tiny_call_and_says_the_result_plainly(keychain):
    s = _settings()
    times = iter([10.0, 10.5, 11.25])
    text_only = s.models["qwen4"].__class__(name="t", provider="ollama", model="llama3.2:3b", vision=False)
    ok, msg = sm.test_model(text_only, make=lambda p: FakeClient("OK"), clock=lambda: next(times))
    assert ok and msg == "Works: first words after 0.5 s, done in 1.2 s."
    secrets.set("anthropic", "sk-ant-api03-verysecretvalue")
    err = RuntimeError("anthropic HTTP 401: invalid x-api-key sk-ant-api03-verysecretvalue")
    ok, msg = sm.test_model(s.models["claude"], make=lambda p: FakeClient(error=err))
    assert not ok and msg == "The key was not accepted. Check it under API keys." and "verysecret" not in msg
    ok, msg = sm.test_model(s.models["qwen4"], make=lambda p: FakeClient(error=OSError("Connection refused")))
    assert msg == "Could not reach it. Is it running, and are you online?"
    assert "verysecret" not in sm.plain_error("weird failure sk-ant-api03-verysecretvalue")


def test_a_model_said_to_see_images_is_shown_a_red_square(keychain):
    s = _settings()
    client = FakeClient("Red.")
    made = []
    ok, msg = sm.test_model(s.models["qwen4"], make=lambda p: made.append(p) or client)
    assert ok and msg.startswith("Works, and sees images") and client.calls[0][1]  # the picture went with it
    assert made[0].json_mode is False and made[0].max_tokens == 1000  # room for a thinking model's answer
    ok, msg = sm.test_model(s.models["qwen4"], make=lambda p: FakeClient("blue"))
    assert ok and "it may not see images" in msg and "“blue”" in msg


# ---------------------------------------------------------------- memory


def test_memory_lists_lessons_and_skills_and_forgets_one(tmp_path):
    from wingman.lessons import LessonStore
    from wingman.skills import Skill, SkillStore

    lesson, _ = LessonStore(tmp_path).tell("Google Chrome", "humanbenchmark.com", "Click the blue box to start",
                                           "click the box")
    SkillStore(tmp_path).save(Skill(name="open_notes", kind="macro", description="Open Notes"))
    mem = sm.memory_view(tmp_path)
    assert [(l["where"], l["text"], l["told"]) for l in mem.lessons] == [
        ("humanbenchmark.com", "Click the blue box to start", True)]
    assert mem.skills == [{"name": "open_notes", "description": "Open Notes"}]
    assert sm.forget_lesson(tmp_path, lesson.id) and sm.memory_view(tmp_path).lessons == []
    assert sm.forget_skill(tmp_path, "open_notes") and sm.memory_view(tmp_path).skills == []


# ---------------------------------------------------------------- the app side: changes are saved and applied


def test_settings_actions_save_and_apply_each_change(tmp_path):
    import json
    from types import SimpleNamespace

    from wingman.live.app import SettingsActions

    s = _settings()
    s.home = tmp_path
    prefs = Prefs()
    runner = SimpleNamespace(mode="drive", confirm_mode="risky")
    control = SimpleNamespace(talk_key=SimpleNamespace(label="Right ⌥"))
    log = []
    a = SettingsActions(s, prefs, runner, control, SimpleNamespace(enabled=False), SimpleNamespace(), False,
                        log.append)
    modes, roles, live = [], [], []
    a.on_mode = lambda: modes.append(prefs.mode)
    a.on_roles_changed = lambda: roles.append(s.deliberate_model)
    a.on_role_live = live.append
    a.set_pref("cursor", "never")
    a.set_pref("dry_run", True)
    a.set_pref("advisor_when", "ask")
    a.set_pref("advisor_view", "window")
    a.set_role("advisor", "openrouter:anthropic/claude-opus-5.5")
    assert a.add_model("llama", {"provider": "ollama", "model": "llama3.2:3b", "vision": False}) == ""
    a.set_role("deliberate", "llama")
    a.set_role("reactive", "qwen4")
    a.set_role("triage", "")
    a.set_role("deliberate", "not-a-model")  # ignored
    assert modes == ["background", "dry_run"]
    assert roles == ["llama", "llama"] and s.role_profile("deliberate").model == "llama3.2:3b"
    assert live == ["qwen4"]
    saved = json.loads((tmp_path / "prefs.json").read_text())
    assert (saved["cursor"], saved["dry_run"], saved["advisor_when"], saved["advisor_view"], saved["advisor_model"],
            saved["deliberate_model"], saved["triage_model"]) == (
        "never", True, "ask", "window", "openrouter:anthropic/claude-opus-5.5", "llama", "")
    assert saved["models"]["llama"]["model"] == "llama3.2:3b"
    assert "Careful brain" in a.remove_model("llama") and "llama" in s.models  # in use: kept
    a.set_role("deliberate", "qwen4-think")
    assert a.remove_model("llama") == "" and "llama" not in s.models
    assert "llama" not in json.loads((tmp_path / "prefs.json").read_text())["models"]
    locked = SettingsActions(s, Prefs(dry_run=True), runner, control, None, None, True, log.append)
    locked.on_mode = lambda: modes.append("changed")
    locked.set_pref("dry_run", False)  # started with --dry-run: stays on for this run
    assert locked.prefs.dry_run is True and modes == ["background", "dry_run"]
