"""Whisper loads from the Hugging Face cache with HF_HUB_OFFLINE set once the model is there (mlx_whisper otherwise
asks huggingface.co at every start). A fake mlx_whisper module: no model, no network."""

import os
import sys
import types

from wingman.live.ears import Ears, whisper_cache

REPO = "mlx-community/whisper-large-v3-turbo"


def fake_whisper(monkeypatch):
    calls = []
    mod = types.ModuleType("mlx_whisper")
    mod.transcribe = lambda audio, path_or_hf_repo, language: calls.append(
        (path_or_hf_repo, os.environ.get("HF_HUB_OFFLINE"))) or {"text": "hello"}
    monkeypatch.setitem(sys.modules, "mlx_whisper", mod)
    return calls


def cache_with_model(tmp_path):
    repo = tmp_path / "hub" / ("models--" + REPO.replace("/", "--"))
    snap = repo / "snapshots" / "f00d"
    snap.mkdir(parents=True)
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text("f00d\n")
    (snap / "config.json").write_text("{}")
    (snap / "weights.safetensors").write_bytes(b"0")
    return tmp_path / "hub", snap


def test_a_cached_model_loads_by_path_offline_and_the_setting_is_put_back(tmp_path, monkeypatch):
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    calls = fake_whisper(monkeypatch)
    hub, snap = cache_with_model(tmp_path)
    ears = Ears(REPO, cache=hub)
    ears.load()
    assert calls == [(str(snap), "1")] and "HF_HUB_OFFLINE" not in os.environ
    assert ears.source.startswith("the Hugging Face cache (") and ears.transcribe(__import__("numpy").zeros(10)) == \
        "hello"
    assert calls[-1][0] == str(snap)


def test_not_cached_yet_downloads_once_by_repo_id(tmp_path, monkeypatch):
    calls = fake_whisper(monkeypatch)
    ears = Ears(REPO, cache=tmp_path / "empty")
    ears.load()
    assert calls == [(REPO, os.environ.get("HF_HUB_OFFLINE"))] and ears.source.startswith("huggingface.co")


def test_a_half_downloaded_model_is_not_taken_as_cached(tmp_path):
    hub, snap = cache_with_model(tmp_path)
    (snap / "weights.safetensors").unlink()
    assert whisper_cache(REPO, hub) is None
