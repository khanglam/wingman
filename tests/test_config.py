import pytest

from wingman.config import load_settings


def test_builtin_defaults_without_a_file(tmp_path):
    s = load_settings_from(tmp_path, "")
    assert s.default_model == "qwen4" and s.live_model == "qwen4"
    assert s.role_profile("deliberate").name == "qwen4-think" and s.role_profile("coder").name == "qwen4-code"
    assert s.deep_coder_profile().name == "qwen4-think" and s.coder_deep_after == 3 and s.coder_first == "deep"
    assert s.role_profile("triage").name == "qwen4" and s.role_profile("verify").name == "qwen4-think"
    assert set(s.models) == {"qwen4", "qwen4-think", "qwen4-code", "qwen3-vl-fast", "claude"}
    code = s.profile("qwen4-code")
    assert (code.think, code.temperature, code.top_p, code.presence_penalty, code.max_tokens) == (False, 0.7, 0.8,
                                                                                                  1.5, 4000)
    assert s.profile("qwen4-think").max_tokens == 12000 and s.profile("qwen4-think").temperature == 0.0
    s.coder_deep_model = ""
    assert s.deep_coder_profile() is None
    assert s.profile().provider == "ollama"
    assert s.profile().base_url == "http://localhost:11434"
    assert s.profile("claude").api_key_env == "ANTHROPIC_API_KEY"


def test_file_overrides_and_adds_models(tmp_path):
    s = load_settings_from(tmp_path, """
default_model = "mine"
speed = "fast"
[models.mine]
provider = "openai"
base_url = "http://localhost:8080/v1"
model = "llava"
[models.qwen3-vl-fast]
model = "qwen3-vl:30b-a3b-instruct-q8_0"
""")
    assert s.profile().model == "llava" and s.profile().base_url == "http://localhost:8080/v1"
    assert s.profile("qwen3-vl-fast").model == "qwen3-vl:30b-a3b-instruct-q8_0"
    assert s.profile("qwen3-vl-fast").coord_scale == 1000  # merged with the built-in
    assert s.settle_seconds == 0.2


@pytest.mark.parametrize("body, msg", [
    ('default_model = "nope"', "unknown model"),
    ('speed = "warp"', "speed must be"),
    ('colour = "red"', "unknown settings"),
    ('[models.x]\nprovider = "acme"\nmodel = "m"', "provider must be"),
])
def test_bad_config_is_rejected(tmp_path, body, msg):
    with pytest.raises((KeyError, ValueError), match=msg):
        load_settings_from(tmp_path, body)


def test_api_key_from_env(tmp_path, monkeypatch):
    s = load_settings_from(tmp_path, "")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        s.profile("claude").api_key()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert s.profile("claude").api_key() == "k"


def load_settings_from(tmp_path, body):
    p = tmp_path / "config.toml"
    p.write_text(body)
    return load_settings(p)
