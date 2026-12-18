"""`wingman doctor` with fake probes: one line per check with its fix, a verdict, and JSON for scripts."""

import json
from argparse import Namespace

from wingman.config import ModelProfile, Settings, load_settings
from wingman.doctor import as_json, report, run_checks, verdict
from wingman.skills import Skill, SkillStore

GB = 1_000_000_000


class FakeProbes:
    def __init__(self, **kw):
        self.values = {"accessibility": True, "screen_recording": True, "first_frame": "", "input_monitoring": True,
                       "microphone": None, "chrome_automation": None, "ram": 64 * GB,
                       "ollama": ("0.40.21", {"qwen4:35b-a3b-q4_K_M": 24 * GB,
                                              "qwen3-vl:32b-instruct-q4_K_M": 21 * GB}),
                       "keys": True, "saved": (), "inspected": {}, "whisper": None}
        self.values.update(kw)
        self.handshakes = []

    def accessibility(self): return self.values["accessibility"]
    def screen_recording(self): return self.values["screen_recording"]
    def first_frame(self): return self.values["first_frame"]
    def input_monitoring(self): return self.values["input_monitoring"]
    def microphone(self): return self.values["microphone"]
    def chrome_automation(self): return self.values["chrome_automation"]

    def asked_for(self): return self.values.get("asked_for", "")
    def browser_automation(self, ask=False):
        self.asked = ask
        return self.values.get("browsers", [("Google Chrome", "allowed")])
    def ollama(self, base_url): return self.values["ollama"]
    def key_set(self, profile): return self.values["keys"]
    def ram_bytes(self): return self.values["ram"]
    def key_saved(self, provider): return provider in self.values["saved"]
    def whisper(self, model): return self.values["whisper"]

    def inspection(self, host):
        from wingman.net import Inspection

        self.handshakes.append(host)
        return Inspection(host, self.values["inspected"].get(host, False))


def settings(tmp_path, **roles):
    s = Settings(home=tmp_path / "home")
    s.models = {"qwen4": ModelProfile(name="qwen4", provider="ollama", model="qwen4:35b-a3b-q4_K_M"),
                "qwen4-think": ModelProfile(name="qwen4-think", provider="ollama", model="qwen4:35b-a3b-q4_K_M",
                                            think="low"),
                "qwen4-code": ModelProfile(name="qwen4-code", provider="ollama", model="qwen4:35b-a3b-q4_K_M",
                                           think=False, temperature=0.7),
                "qwen3-vl": ModelProfile(name="qwen3-vl", provider="ollama", model="qwen3-vl:32b-instruct-q4_K_M"),
                "claude": ModelProfile(name="claude", provider="anthropic", model="claude-opus-5-5",
                                       api_key_env="ANTHROPIC_API_KEY")}
    for k, v in roles.items():
        setattr(s, k, v)
    return s


def by_name(checks, name):
    return [c for c in checks if c.name == name]


def test_everything_ready(tmp_path):
    checks = run_checks(settings(tmp_path), tmp_path / "missing.toml", FakeProbes())
    assert verdict(checks) == "ready"
    text = report(checks)
    assert "✅ Accessibility: read apps' elements, press, type" in text and "✅ Screen capture: a frame arrived" in text
    assert "✅ role reactive: qwen4 (qwen4:35b-a3b-q4_K_M): pulled" in text
    assert "✅ role coder (repairs): qwen4-code (qwen4:35b-a3b-q4_K_M): pulled" in text
    assert "✅ role coder (first programs): qwen4-think (qwen4:35b-a3b-q4_K_M): pulled" in text
    assert "✅ Ollama: version 0.40.21 at http://localhost:11434" in text
    assert "• Microphone: needed for voice only; status cannot be read without asking" in text
    assert "Automation → your terminal app → Google Chrome" in text and "Memory" not in text  # one set of weights
    assert "missing.toml does not exist: built-in defaults are used" in text
    assert text.endswith("\nready")


def test_a_missing_permission_says_where_to_fix_it(tmp_path):
    checks = run_checks(settings(tmp_path), tmp_path / "c.toml", FakeProbes(input_monitoring=False))
    [c] = by_name(checks, "Input Monitoring")
    assert c.ok is False and "Privacy & Security → Input Monitoring → enable your terminal app" in c.line()
    assert verdict(checks) == "1 thing to fix"
    checks = run_checks(settings(tmp_path), tmp_path / "c.toml",
                        FakeProbes(first_frame="no screen frames after 10s: RuntimeError: x"))
    assert by_name(checks, "Screen capture")[0].ok is False
    checks = run_checks(settings(tmp_path), tmp_path / "c.toml", FakeProbes(screen_recording=False))
    assert not by_name(checks, "Screen capture") and verdict(checks) == "1 thing to fix"


def test_ollama_down_old_or_a_model_not_pulled(tmp_path):
    checks = run_checks(settings(tmp_path), tmp_path / "c.toml", FakeProbes(ollama=(None, {})))
    assert by_name(checks, "Ollama")[0].fix == "start it: `ollama serve` (or open the Ollama app)"
    assert "Ollama not answering" in by_name(checks, "role reactive")[0].detail
    assert verdict(checks) == "7 things to fix"  # Ollama itself and the six roles on it (the deep coder too)
    checks = run_checks(settings(tmp_path), tmp_path / "c.toml", FakeProbes(ollama=("0.39.0", {})))
    ollama = by_name(checks, "Ollama")[0]
    assert ollama.ok is None and "qwen4 was reported to need 0.40.21 or later" in ollama.detail
    assert by_name(checks, "role coder (repairs)")[0].fix == "ollama pull qwen4:35b-a3b-q4_K_M"


def test_two_sets_of_weights_are_flagged_with_their_memory(tmp_path):
    s = settings(tmp_path, coder_model="qwen3-vl")
    [mem] = by_name(run_checks(s, tmp_path / "c.toml", FakeProbes()), "Memory")
    assert mem.ok is None and "2 different models at once" in mem.detail and "45 GB of 64 GB RAM" in mem.detail
    [mem] = by_name(run_checks(s, tmp_path / "c.toml", FakeProbes(ram=48 * GB)), "Memory")
    assert mem.ok is False and "share weights" in mem.fix


def test_hosted_roles_are_checked_by_their_key_without_a_call(tmp_path):
    s = settings(tmp_path, verify_model="claude")
    [verify] = by_name(run_checks(s, tmp_path / "c.toml", FakeProbes(keys=False)), "role verify")
    assert verify.ok is False and "ANTHROPIC_API_KEY is not set" in verify.detail
    assert verify.fix == "save the key in Settings ▸ API keys, or export ANTHROPIC_API_KEY=..."
    [verify] = by_name(run_checks(s, tmp_path / "c.toml", FakeProbes()), "role verify")
    assert verify.ok and "API key set (not called)" in verify.detail


def test_home_counts_disabled_skills_and_stale_config(tmp_path):
    s = settings(tmp_path)
    store = SkillStore(s.home)
    store.save(Skill(name="good", kind="macro", request="a"))
    store.save(Skill(name="broken", kind="routine", request="b"))
    for _ in range(3):
        store.record_run("broken", False, 1.0)
    config = tmp_path / "config.toml"
    config.write_text('speed = "fast"\nmax_steps = 10\nconfirm = "risky"\n')
    s.load_notes = load_settings(config).load_notes
    checks = run_checks(s, config, FakeProbes())
    assert "2 skills, 0 lessons, 0 capability records" in by_name(checks, "Home")[0].detail
    assert by_name(checks, "Skills")[0].detail == "disabled after failing: broken"
    notes = [c for c in by_name(checks, "Config") if c.ok is None]
    assert notes and notes[0].detail.startswith("max_steps, speed in ") and "no longer do anything" in notes[0].detail
    assert verdict(checks) == "ready"  # notes, not errors
    config.write_text("speed = \n")
    assert by_name(run_checks(s, config, FakeProbes()), "Config")[0].ok is False


def test_cli_prints_json_and_exits_with_the_verdict(tmp_path, capsys):
    from wingman.cli import cmd_doctor

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path / "home"}"\n')
    args = Namespace(config=config, json=True)
    assert cmd_doctor(args, probes=FakeProbes()) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ready"] is True and data["verdict"] == "ready"
    assert {"name", "ok", "detail", "fix", "section"} <= set(data["checks"][0])
    assert cmd_doctor(Namespace(config=config, json=False), probes=FakeProbes(accessibility=False)) == 1
    assert capsys.readouterr().out.strip().endswith("1 thing to fix")
    assert as_json([])["ready"] is True


def test_doctor_reports_retired_data_falls_back_and_never_exits(tmp_path, capsys):
    """His real prefs.json has show_transcript and ui; an old config may name a removed profile or provider."""
    import json

    from argparse import Namespace

    from wingman.cli import cmd_doctor

    home = tmp_path / "home"
    home.mkdir()
    (home / "prefs.json").write_text(json.dumps({"show_transcript": True, "ui": None, "cursor": "fallback"}))
    config = tmp_path / "config.toml"
    config.write_text(f'home = "{home}"\nlive_model = "gemma3-gone"\ndeliberate_model = "omni"\n'
                      '[models.omni]\nprovider = "mlx-omni"\nmodel = "mlx-community/Qwen3-Omni"\n')
    code = cmd_doctor(Namespace(config=config, json=True, models=False), probes=FakeProbes())
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    assert "'mlx-omni'" not in captured.err  # a config note is in the report once, not also on stderr
    details = [c["detail"] for c in out["checks"] if c["ok"] is None and c["name"] in ("Config", "Prefs")]
    assert any("'omni'" in d and "'mlx-omni'" in d and "left out" in d for d in details)
    assert any(d.startswith("live_model = 'gemma3-gone'") and "using 'qwen4'" in d for d in details)
    assert any(d.startswith("deliberate_model = 'omni'") and "using 'qwen4-think'" in d for d in details)
    assert any("'show_transcript'" in d for d in details) and any("'ui'" in d for d in details)
    assert code in (0, 1)  # judged on the checks, never a crash on the old data
    s = load_settings(config)
    assert (s.live_model, s.deliberate_model) == ("qwen4", "qwen4-think") and "omni" not in s.models


def test_models_report_contacts_only_local_models_and_models_a_role_uses():
    """A saved cloud model no role uses is listed without connecting to its provider."""
    from dataclasses import replace

    from wingman.cli import models_report
    from wingman.config import ModelProfile, Settings

    s = Settings()
    s.models = dict(s.models)
    s.models["idle-cloud"] = ModelProfile(name="idle-cloud", provider="openrouter", model="x/y", base_url="https://openrouter.ai/api/v1")
    s.models["used-cloud"] = ModelProfile(name="used-cloud", provider="openai", model="gpt", base_url="https://api.openai.com/v1")
    s = replace(s, advisor_model="", verify_model="used-cloud")
    asked = []
    out = models_report(s, reachable=lambda p: asked.append(p.model) or "ready")
    assert "x/y" not in asked and "gpt" in asked
    assert "not checked (cloud, not used by a role)" in out


def test_inspected_connections_are_said_per_provider_and_hidden_providers_are_skipped(tmp_path):
    from wingman.prefs import Prefs

    s = settings(tmp_path, verify_model="claude")
    Prefs(advisor_model="openrouter", hidden_providers=["ollama-cloud"]).save(s.home)
    probes = FakeProbes(saved=("openai", "ollama-cloud"), inspected={"openrouter.ai": True})
    checks = run_checks(s, tmp_path / "missing.toml", probes)
    text = report(checks)
    assert ("• Connection to openrouter.ai: Connections to openrouter.ai are inspected on this network: your key and "
            "what you send are visible to it.") in text
    assert "✅ Connection to api.openai.com: not inspected" in text
    assert "✅ Connection to api.anthropic.com: not inspected" in text  # the Checking role's model
    assert sorted(probes.handshakes) == ["api.anthropic.com", "api.openai.com", "openrouter.ai"]  # no ollama.com
    assert verdict(checks) == "ready"  # said, not counted as something to fix


def test_no_cloud_model_and_no_key_means_no_handshake(tmp_path):
    probes = FakeProbes()
    checks = run_checks(settings(tmp_path), tmp_path / "missing.toml", probes)
    assert probes.handshakes == [] and not [c for c in checks if c.section == "network"]


def test_doctor_says_where_the_voice_model_comes_from(tmp_path):
    cached = tmp_path / "hub" / "models--mlx-community--whisper-large-v3-turbo" / "snapshots" / "abc"
    text = report(run_checks(settings(tmp_path), tmp_path / "x.toml", FakeProbes(whisper=cached)))
    assert f"✅ Voice model: mlx-community/whisper-large-v3-turbo: cached at {cached}; loaded from there with " \
           "Hugging Face offline" in text
    text = report(run_checks(settings(tmp_path), tmp_path / "x.toml", FakeProbes()))
    assert "• Voice model: mlx-community/whisper-large-v3-turbo: not cached" in text


def test_get_reactive_model_checks_the_connection_first_sends_no_token_and_knows_only_its_models():
    import pytest

    from wingman.doctor import get_reactive_model
    from wingman.net import Inspection

    order, said = [], []

    def inspect(host):
        order.append(("check", host))
        return Inspection(host, True)

    def download(repo):
        order.append(("download", repo))
        return "/cache/holo"
    assert get_reactive_model("holo", said.append, inspect, download) == "/cache/holo"
    assert order == [("check", "huggingface.co"), ("download", "mlx-community/Holo-3.1-4B-4bit")]
    assert said[0].startswith("🔍 Connections to huggingface.co are inspected on this network")
    assert "no token" in said[0]
    get_reactive_model("LFM2.5-VL-450M-8bit", said.append, inspect, download)
    assert order[-1] == ("download", "mlx-community/LFM2.5-VL-450M-8bit")
    for bad in ("someone/evil-model", "mlx-community/Other-7B", ""):
        with pytest.raises(ValueError, match="not a known reactive model"):
            get_reactive_model(bad, said.append, inspect, download)
    assert len([o for o in order if o[0] == "download"]) == 2


def test_the_real_download_passes_no_token(monkeypatch):
    import sys
    import types

    from wingman.doctor import get_reactive_model
    from wingman.net import Inspection

    seen = {}
    hub = types.ModuleType("huggingface_hub")
    hub.snapshot_download = lambda repo, **kw: seen.update(repo=repo, **kw) or "/cache/x"
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    get_reactive_model("lfm", lambda line: None, lambda h: Inspection(h, False))
    assert seen == {"repo": "mlx-community/LFM2.5-VL-450M-8bit", "token": False}


def test_the_doctor_says_whether_wingman_may_open_pages_in_each_running_browser_without_asking(tmp_path):
    """open_url sends the task's browser an Apple Event. macOS's consent question is never raised mid-task: the doctor
    reads the state without asking and says how to be asked (UAT review, item 5)."""
    def line(browsers):
        checks = run_checks(settings(tmp_path), tmp_path / "c.toml", FakeProbes(browsers=browsers))
        [c] = by_name(checks, "Automation for opening pages")
        return c

    assert line([("Google Chrome", "allowed"), ("Safari", "allowed")]).ok is True
    c = line([("Google Chrome", "allowed"), ("Safari", "not asked")])
    assert c.ok is None and "Safari: not asked" in c.line() and "wingman doctor --ask-automation" in c.line()
    c = line([("Google Chrome", "not allowed")])
    assert c.ok is False and "Privacy & Security → Automation" in c.line()
    assert line([]).ok is None and "no browser is running" in line([]).detail
    probes = FakeProbes()
    run_checks(settings(tmp_path), tmp_path / "c.toml", probes)
    assert probes.asked is False  # the report never asks


def test_ask_automation_is_the_one_way_the_question_is_shown(tmp_path, capsys):
    from wingman.cli import cmd_doctor

    probes = FakeProbes(browsers=[("Google Chrome", "allowed"), ("Safari", "not allowed")])
    assert cmd_doctor(Namespace(config=None, json=False, ask_automation=True), probes=probes) == 1
    assert probes.asked is True and capsys.readouterr().out == "Google Chrome: allowed\nSafari: not allowed\n"


def test_ask_automation_from_a_terminal_says_macos_asks_for_the_terminal_not_wingman(capsys):
    from wingman.cli import cmd_doctor

    probes = FakeProbes(browsers=[("Google Chrome", "allowed")])
    probes.values["asked_for"] = "iTerm2"
    assert cmd_doctor(Namespace(config=None, json=False, ask_automation=True), probes=probes) == 0
    out = capsys.readouterr().out
    assert out.startswith("Wingman runs inside iTerm2, so macOS asks whether iTerm2 (not Wingman) may control")
    assert "Privacy & Security ▸ Automation" in out and out.endswith("Google Chrome: allowed\n")
