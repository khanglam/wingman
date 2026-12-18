"""Stage 2 privacy: where a model runs (fails closed), the working window pinned by number, the guard on his pages
by identity, and the one function for every picture that may leave the Mac."""

import pytest

from fakes import FakeApp, live_session
from wingman.config import ModelProfile
from wingman.live import engine_parts
from wingman.model_list import Available

LOCAL = ModelProfile(name="vl", provider="ollama", model="qwen3-vl:30b-a3b-instruct-q4_K_M")


def _engine(tmp_path):
    sess, _, _ = live_session(tmp_path, [], FakeApp())
    return sess


def test_a_model_counts_as_local_only_when_the_local_ollama_lists_it_as_a_local_tag(tmp_path, monkeypatch):
    sess = _engine(tmp_path)
    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base, model: Available(model))
    assert sess.leaves_mac(LOCAL) is False
    sess._cloud_of = {}
    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base, model: Available(model, cloud=True))  # renamed
    assert sess.leaves_mac(LOCAL) is True                                       # cloud tag (ollama cp x:cloud y)
    sess._cloud_of = {}
    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base, model: None)
    assert sess.leaves_mac(LOCAL) is True  # not on disk: cannot be the local model it claims to be


def test_a_tag_list_that_cannot_be_read_means_the_model_leaves_the_mac(tmp_path, monkeypatch):
    sess = _engine(tmp_path)

    def unreadable(base, model):
        raise RuntimeError("Ollama is not running on this Mac")

    monkeypatch.setattr(engine_parts, "ollama_tag", unreadable)
    assert sess.leaves_mac(LOCAL) is True
    assert sess.leaves_mac(ModelProfile(name="c", provider="anthropic", model="x")) is True
    assert sess.leaves_mac(ModelProfile(name="mlx", provider="openai", model="m", base_url="http://localhost:8080/v1")) \
        is False  # another server on this Mac: its profile says local and there is no tag list to read


def test_where_a_model_runs_is_worked_out_again_for_every_task(tmp_path, monkeypatch):
    sess = _engine(tmp_path)
    cloud = {"now": False}
    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base, model: Available(model, cloud=cloud["now"]))
    sess.submit_text("first")
    sess.tick(0)
    assert sess.leaves_mac(LOCAL) is False
    cloud["now"] = True  # renamed during the session
    sess._end_task("🛑 stopped for the test")
    sess.submit_text("second")
    sess.tick(0)
    assert sess.leaves_mac(LOCAL) is True


def test_the_tag_list_is_read_from_the_local_ollama_and_kept_a_few_seconds(monkeypatch):
    from wingman import model_list

    monkeypatch.undo()  # the real reader, with model_list's own seam faked
    reads = []

    def available(kind, base):
        reads.append((kind, base))
        return [Available("a:latest"), Available("b", cloud=True)], ""

    monkeypatch.setattr(model_list, "available", available)
    engine_parts._TAGS.clear()
    assert engine_parts.ollama_tag("http://localhost:11434", "a").id == "a:latest"
    assert engine_parts.ollama_tag("http://localhost:11434", "b").cloud
    assert engine_parts.ollama_tag("http://localhost:11434", "c") is None
    assert reads == [("ollama", "http://localhost:11434")]
    monkeypatch.setattr(model_list, "available", lambda kind, base: ([], "Ollama is not running on this Mac"))
    engine_parts._TAGS.clear()
    with pytest.raises(RuntimeError):
        engine_parts.ollama_tag("http://localhost:11434", "a")
