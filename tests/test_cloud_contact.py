"""Cloud contact only on his action: opening Add model… / Edit or Settings reads no provider's list and asks the
local Ollama nothing it relays to ollama.com; List models does. Built offscreen, never shown; the provider calls are
fakes that record what was asked."""

import threading

import pytest

AppKit = pytest.importorskip("AppKit")

from wingman import model_list  # noqa: E402
from wingman.config import ModelProfile, Settings  # noqa: E402
from wingman.prefs import Prefs  # noqa: E402


class Actions:
    def __init__(self, hidden=()):
        self.settings = Settings()
        self.settings.models["or-model"] = ModelProfile(name="or-model", provider="openrouter", model="a/b")
        self.prefs = Prefs(hidden_providers=list(hidden))
        self.ollama_base = "http://localhost:11434"

    def task_running(self):
        return False


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def available(kind, base_url="", get=None, key=None, show=None, cloud_lookups=False):
        calls.append((kind, cloud_lookups))
        return [], ""

    class Now(threading.Thread):  # run the background read at once, so what it asked is known when start returns
        def start(self):
            self.run()

    monkeypatch.setattr(model_list, "available", available)
    monkeypatch.setattr("wingman.live.add_model_sheet.threading.Thread", Now)
    monkeypatch.setattr("wingman.live.settings_window.threading.Thread", Now)
    AppKit.NSApplication.sharedApplication().setActivationPolicy_(2)
    return calls


def sheet(name=None, hidden=()):
    from wingman.live.add_model_sheet import AddModelSheet

    s = AddModelSheet.alloc().initWithActions_name_local_done_(Actions(hidden), name, None, lambda m: None)
    assert not s.window.isVisible()
    return s


def test_opening_add_model_or_edit_reads_no_cloud_list(asked):
    s = sheet()
    assert s.kind == "ollama-cloud" and asked == []
    assert "press List models" in str(s.list_note.stringValue())
    sheet("or-model")
    assert asked == []
    s.kindPicked_(s.kind_menu)  # picking a provider in the menu contacts nobody either
    assert asked == []


def test_list_models_reads_it_when_he_asks(asked):
    s = sheet()
    s.listModels_(None)
    assert asked == [("ollama-cloud", True)]


def test_settings_reads_only_this_macs_ollama_without_relayed_lookups(asked):
    from wingman.live.settings_window import SettingsWindow

    w = SettingsWindow.alloc().initWithActions_(Actions())
    w._read_local_models()
    assert asked == [("ollama", False)]


def test_hidden_providers_are_not_offered_but_a_model_being_edited_keeps_its_own(asked):
    s = sheet(hidden=["openrouter", "ollama-cloud"])
    ids = [k for k, _ in s.kind_options]
    assert "openrouter" not in ids and "ollama-cloud" not in ids and s.kind == "ollama"
    edit = sheet("or-model", hidden=["openrouter"])
    assert edit.kind == "openrouter" and [k for k, _ in edit.kind_options][0] == "openrouter"
