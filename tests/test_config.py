from pathlib import Path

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


def test_a_file_selects_the_smaller_local_planner_in_every_role(tmp_path):
    """A 32 GB Mac, where qwen4 does not fit, names qwen3-vl-fast per role; it points on a 0-1000 grid."""
    roles = ("default_model", "live_model", "deliberate_model", "coder_model", "coder_deep_model")
    s = load_settings_from(tmp_path, "".join(f'{r} = "qwen3-vl-fast"\n' for r in roles))
    for role in ("reactive", "deliberate", "coder", "triage", "verify"):
        assert s.role_profile(role).name == "qwen3-vl-fast", role
    p = s.deep_coder_profile()
    assert (p.provider, p.model, p.vision, p.coord_scale) == ("ollama", "qwen3-vl:30b-a3b-instruct-q4_K_M", True, 1000)


def test_file_overrides_and_adds_models(tmp_path):
    s = load_settings_from(tmp_path, """
default_model = "mine"
[models.mine]
provider = "openai"
base_url = "http://localhost:8080/v1"
model = "llava"
[models.qwen4]
model = "qwen4:35b-a3b-q8_0"
""")
    assert s.profile().model == "llava" and s.profile().base_url == "http://localhost:8080/v1"
    assert s.profile("qwen4").model == "qwen4:35b-a3b-q8_0"
    assert s.profile("qwen4").think is False  # merged with the built-in


@pytest.mark.parametrize("body, msg", [
    ('vision = "x"', "vision must be"),
    ('colour = "red"', "unknown settings"),
    ('[models.x]\nprovider = "acme"\nmodel = "m"', "provider must be"),
])
def test_bad_config_is_rejected(tmp_path, body, msg):
    with pytest.raises((KeyError, ValueError), match=msg):
        load_settings_from(tmp_path, body)


def test_a_role_naming_a_model_that_is_gone_falls_back_with_a_note(tmp_path):
    s = load_settings_from(tmp_path, 'default_model = "nope"\n')
    assert s.default_model == "qwen4" and "default_model = 'nope'" in s.load_notes[0]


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


def test_config_example_shows_the_settings_defaults():
    """Every setting in config.example.toml, set or commented out, shows the value Settings() really has."""
    import dataclasses
    import re
    import tomllib

    from wingman.config import BUILTIN_MODELS, Settings

    path = Path(__file__).resolve().parents[1] / "config.example.toml"
    defaults, names, seen = Settings(), {f.name for f in dataclasses.fields(Settings)}, []
    for line in path.read_text().splitlines():
        if re.match(r"^#?\s*\[", line):
            break  # the model profiles follow
        m = re.match(r"^#?\s*([a-z_]+)\s*=\s*(.+)$", line)
        if not m:
            continue
        key, rest = m.groups()
        assert key in names, f"config.example.toml names {key!r}, which is not a setting"
        value = tomllib.loads(f"v = {rest.split(' #')[0]}")["v"]
        assert value == getattr(defaults, key), (key, value, getattr(defaults, key))
        seen.append(key)
    assert len(seen) > 30
    example = tomllib.loads(path.read_text())
    for name, spec in example.get("models", {}).items():  # overrides of a built-in say what the built-in has
        if name in BUILTIN_MODELS:
            assert all(BUILTIN_MODELS[name].get(k) == v for k, v in spec.items()), name


def test_an_older_config_and_prefs_with_the_retired_price_and_cap_keys_load_without_a_word(tmp_path):
    from wingman.prefs import Prefs

    config = tmp_path / "config.toml"
    config.write_text('spend_hourly_cap = 5.0\nspend_soft_target = 0.5\nspend_daily_cap = 10.0\n'
                      f'home = "{tmp_path}"\n'
                      '[models.hosted]\nprovider = "openrouter"\nmodel = "m"\ninput_usd_per_mtok = 8.0\n'
                      'output_usd_per_mtok = 40.0\ncached_input_usd_per_mtok = 0.4\n')
    (tmp_path / "prefs.json").write_text('{"spend_hourly_cap": 5, "spend_soft_target": 0.5, "spend_daily_cap": 10}')
    s = load_settings(config)
    assert s.models["hosted"].model == "m" and s.load_notes == []
    prefs = Prefs.load(tmp_path)
    assert not prefs.unreadable and prefs.notes == []
    baseline = Path(__file__).parent.parent / "eval/results/2026-12-18-baseline/config.toml"
    assert load_settings(baseline).load_notes == []
