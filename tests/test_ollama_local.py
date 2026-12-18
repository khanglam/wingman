"""Editing built-in models, model pages, the model list's rows, and the local Ollama's disk: delete plans, deleting,
the registry check and pulling. Fakes only: no real model is pulled or deleted, no network."""

import json
import threading

import pytest

from wingman import model_list as ml
from wingman import ollama_local as ol
from wingman import settings_model as sm
from wingman.config import BUILTIN_MODELS, ModelProfile, Settings
from wingman.prefs import Prefs

GB = 1_000_000_000


def settings():
    s = Settings()
    s.models = {n: ModelProfile(name=n, **spec) for n, spec in BUILTIN_MODELS.items()}
    return s


def write_manifest(root, top, host, ns, model, tag, blobs):
    path = root / top / host / ns / model / tag
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"config": {"digest": "sha256:cfg-" + model, "size": 1},
                                "layers": [{"digest": d, "size": n} for d, n in blobs.items()]}))
    return path


# ---------------------------------------------------------------- editing a built-in model


def test_a_built_in_model_is_edited_by_an_override_and_reset_restores_it(tmp_path):
    s, prefs = settings(), Prefs()
    before = s.models["qwen4"]
    assert ml.source(s, prefs, "qwen4") == "built in"
    values = {**ml.editable(before), "think": "low", "max_tokens": 2000}
    assert ml.edit(s, prefs, "qwen4", values) == ""
    assert prefs.model_overrides == {"qwen4": {"think": "low", "max_tokens": 2000}}  # only what changed
    assert s.models["qwen4"].think == "low" and s.models["qwen4"].model == before.model
    assert ml.source(s, prefs, "qwen4") == "built in, edited"
    prefs.save(tmp_path)
    saved = json.loads((tmp_path / "prefs.json").read_text())
    assert saved["model_overrides"] == {"qwen4": {"think": "low", "max_tokens": 2000}} and "bases" not in saved
    fresh, again = settings(), Prefs.load(tmp_path)
    ml.apply(fresh, again)
    assert fresh.models["qwen4"] == s.models["qwen4"]
    ml.reset(fresh, again, "qwen4")
    assert fresh.models["qwen4"] == before and again.model_overrides == {}
    assert ml.source(fresh, again, "qwen4") == "built in"
    assert ml.edit(s, prefs, "qwen4", {**values, "model": ""}) == "Pick or type a model id."
    assert ml.edit(s, prefs, "qwen4", ml.editable(before)) == "" and prefs.model_overrides == {}  # no change: none


def test_rows_all_offer_the_same_controls_and_list_what_is_pulled_but_not_in_the_list():
    s = settings()
    s.models["vl"] = ModelProfile(name="vl", provider="ollama", model="qwen3-vl:30b-a3b-instruct-q4_K_M")  # config
    prefs = Prefs(models={"gemma": ml.entry("ollama-cloud", "gemma4:31b", True)}, hidden_models=["vl"])
    ml.apply(s, prefs)
    local = [ml.Available("qwen4:35b-a3b-q4_K_M", True, size=37 * GB),
             ml.Available("llama3.2:3b", False, size=2 * GB),
             ml.Available("glm-5.3-flash:cloud", True, size=400, cloud=True),
             ml.Available("all-minilm:latest", False, size=46_000_000, answers=False)]
    rows = {r.name: r for r in sm.list_rows(s, prefs, local)}
    assert rows["qwen4"].tag == "qwen4:35b-a3b-q4_K_M" and rows["qwen4"].size == 37 * GB
    assert [a for _, a in sm.row_actions(rows["qwen4"])] == ["page", "finder", "remove", "delete"]
    assert [a for _, a in sm.row_actions(rows["gemma"])] == ["page", "remove"]
    assert [a for _, a in sm.row_actions(rows["claude"])] == ["page", "remove"]  # built in: removable too
    assert [a for _, a in sm.row_actions(rows["vl"])] == ["page", "pull", "show"]  # removed, not pulled
    assert not rows["llama3.2:3b"].listed and rows["llama3.2:3b"].tag == "llama3.2:3b"
    assert [a for _, a in sm.row_actions(rows["llama3.2:3b"])] == ["page", "finder", "delete"]
    cloud = rows["glm-5.3-flash:cloud"]  # a cloud tag's small entry is on disk too, and can be deleted
    assert cloud.tag == "glm-5.3-flash:cloud" and "delete" in [a for _, a in sm.row_actions(cloud)]
    assert list(rows)[-3:] == ["llama3.2:3b", "glm-5.3-flash:cloud", "all-minilm:latest"]  # the group comes last
    assert rows["all-minilm:latest"].unusable and "delete" in [a for _, a in sm.row_actions(rows["all-minilm:latest"])]
    assert rows["llama3.2:3b"].unusable == ""
    assert sm.list_rows(s, prefs, [])[0].pullable is False  # Ollama not answering: nothing offered to pull


def test_a_retired_cloud_stub_can_be_deleted_and_the_sheet_says_what_it_is():
    s, prefs = settings(), Prefs()
    plan = ol.plan_delete("deepseek-v3.1:671b-cloud", 405, s, prefs, {"deepseek-v3.1:671b-cloud": {"sha256:m": 405}})
    assert not plan.blocked
    title, words = sm.delete_words(plan)
    assert title == "Delete deepseek-v3.1:671b-cloud from disk?"
    assert words.startswith("It is only Ollama's 1 KB entry for a cloud model")
    s.models["ds"] = ModelProfile(name="ds", provider="ollama", model="deepseek-v3.1:671b-cloud", vision=False)
    s.coder_model = "ds"
    assert ol.plan_delete("deepseek-v3.1:671b-cloud", 405, s, prefs, {}).roles == ["the Coder (ds)"]


def test_each_model_has_its_page():
    p = lambda **kw: ModelProfile(name="n", **kw)  # noqa: E731
    assert ml.model_page(p(provider="ollama", model="qwen4:35b-a3b-q4_K_M")) == \
        "https://ollama.com/library/qwen4:35b-a3b-q4_K_M"
    assert ml.model_page(p(provider="ollama", model="kimi-k3:cloud")) == "https://ollama.com/library/kimi-k3"
    assert ml.model_page(p(provider="ollama", model="dhiltgen/qwen3-vl:x")) == "https://ollama.com/dhiltgen/qwen3-vl:x"
    assert ml.model_page(p(provider="ollama-cloud", model="gemma4:31b")) == "https://ollama.com/library/gemma4"
    assert ml.model_page(p(provider="openrouter", model="a/b")) == "https://openrouter.ai/a/b"
    assert "platform.claude.com" in ml.model_page(p(provider="anthropic", model="claude-opus-5-5"))
    assert ml.model_page(p(provider="openai", base_url="http://localhost:8080/v1", model="x")) == ""


# ---------------------------------------------------------------- on disk


def test_manifests_are_found_where_ollama_keeps_them(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path))
    v2 = write_manifest(tmp_path, "manifests-v2", "ollama.com", "library", "qwen4", "35b", {"sha256:a": 5})
    write_manifest(tmp_path, "manifests", "registry.ollama.ai", "library", "qwen4", "35b", {"sha256:a": 5})
    old = write_manifest(tmp_path, "manifests", "registry.ollama.ai", "me", "tiny", "latest", {"sha256:b": 2})
    assert ol.models_dir() == tmp_path
    assert ol.manifest_path("qwen4:35b") == v2 and ol.manifest_path("me/tiny") == old
    assert ol.manifest_path("gone:1") is None
    disk = ol.manifests()
    assert set(disk) == {"qwen4:35b", "me/tiny:latest"} and disk["qwen4:35b"]["sha256:a"] == 5
    assert ol.split_tag("hf.co/org/m:q4") == ("hf.co", "org", "m", "q4")


def test_a_delete_plan_says_what_is_freed_shared_and_who_uses_it():
    s, prefs = settings(), Prefs()
    disk = {"qwen4:35b-a3b-q4_K_M": {"sha256:w": 30 * GB, "sha256:proj": 1 * GB},
            "qwen4:35b-a3b-q4_K_M-copy": {"sha256:w": 30 * GB},
            "llama3.2:3b": {"sha256:l": 2 * GB}}
    plan = ol.plan_delete("qwen4:35b-a3b-q4_K_M", 31 * GB, s, prefs, disk)
    assert plan.blocked and plan.profiles == ["qwen4", "qwen4-code", "qwen4-think"]
    assert "the Everyday brain (qwen4)" in plan.roles and "the Coder (qwen4-code)" in plan.roles
    title, words = sm.delete_words(plan)
    assert title == "qwen4:35b-a3b-q4_K_M is in use" and "Pick another model there first" in words
    s.live_model = s.default_model = s.deliberate_model = s.coder_model = s.coder_deep_model = "claude"
    plan = ol.plan_delete("qwen4:35b-a3b-q4_K_M", 31 * GB, s, prefs, disk)
    assert not plan.blocked and plan.freed == 1 * GB and plan.shared_with == ["qwen4:35b-a3b-q4_K_M-copy"]
    title, words = sm.delete_words(plan)
    assert title == "Delete qwen4:35b-a3b-q4_K_M from disk?" and "It takes 31.0 GB" in words
    assert "30.0 GB of it is shared with qwen4:35b-a3b-q4_K_M-copy" in words and "frees 1.0 GB" in words
    assert "(qwen4, qwen4-code, qwen4-think) stay, shown as not pulled" in words
    alone = ol.plan_delete("llama3.2:3b", 2 * GB, s, prefs, disk)
    assert alone.freed == 2 * GB and alone.profiles == [] and "shared" not in sm.delete_words(alone)[1]


def test_delete_goes_to_ollamas_api_and_says_a_failure_plainly(tmp_path):
    from types import SimpleNamespace

    from wingman.live.app import SettingsActions

    sent = []
    assert ol.delete("llama3.2:3b", send=lambda tag: sent.append(tag) or (200, "")) == "" and sent == ["llama3.2:3b"]
    said = ol.delete("x:1", send=lambda tag: (404, json.dumps({"error": "model 'x:1' not found"})))
    assert said == "Ollama could not delete x:1: model 'x:1' not found"
    s = settings()
    s.home = tmp_path
    a = SettingsActions(s, Prefs(), SimpleNamespace(), SimpleNamespace(), None, None, False, lambda _: None)
    assert "Pick another model there first" in a.delete_local("qwen4:35b-a3b-q4_K_M", 37 * GB)  # in use: refused


# ---------------------------------------------------------------- pulling


def test_the_registry_check_gives_the_size_or_says_the_tag_does_not_exist():
    manifest = {"config": {"size": 407}, "layers": [{"size": 45_960_000}, {"size": 589}]}
    urls = []
    assert ol.registry_size("all-minilm", get=lambda url: urls.append(url) or (200, manifest)) == (45_960_996, "")
    assert urls == ["https://registry.ollama.ai/v2/library/all-minilm/manifests/latest"]
    size, said = ol.registry_size("nosuch:1", get=lambda url: (404, {}))
    assert size is None and said.startswith("Ollama's library has no model “nosuch:1”")
    assert ol.registry_size("hf.co/a/b:q4", get=lambda url: pytest.fail("not checked")) == (None, "")
    assert ol.space_problem(10 * GB, free=100 * GB) == ""
    assert ol.space_problem(10 * GB, free=11 * GB) == "Not enough disk space: it needs 10.0 GB and 11.0 GB is free."


def test_a_pull_reports_progress_and_ends_done_failed_or_cancelled():
    lines = [{"status": "pulling manifest"},
             {"status": "pulling aaa", "digest": "sha256:a", "total": 100, "completed": 0},
             {"status": "pulling aaa", "digest": "sha256:a", "total": 100, "completed": 60},
             {"status": "pulling bbb", "digest": "sha256:b", "total": 50, "completed": 50},
             {"status": "verifying sha256 digest"}, {"status": "success"}]
    seen = []
    times = iter([0.0, 1.0, 2.0])
    done = ol.pull("tiny", lambda p: seen.append((p.status, p.completed, p.total, round(p.rate))),
                   threading.Event(), lines=lambda tag: (json.dumps(x) for x in lines), clock=lambda: next(times))
    assert done == "" and seen[0] == ("pulling manifest", 0, 0, 0)
    assert seen[2] == ("pulling aaa", 60, 100, 60) and seen[3][1:3] == (110, 150) and seen[-1][0] == "success"
    assert ol.Progress("x", 1_200_000_000, 19_600_000_000, 45_000_000).words() == "1.2 GB of 19.6 GB · 45 MB/s"
    assert ol.Progress("pulling manifest").words() == "Pulling manifest"
    failed = ol.pull("bad", lambda p: None, threading.Event(),
                     lines=lambda tag: iter([json.dumps({"error": "pull model manifest: file does not exist"})]))
    assert failed == "Ollama could not pull bad: pull model manifest: file does not exist"
    cancel = threading.Event()

    def stream(tag):
        yield json.dumps(lines[1])
        cancel.set()
        yield json.dumps(lines[2])
    assert ol.pull("tiny", lambda p: None, cancel, lines=stream) == "cancelled"
    cut = ol.pull("tiny", lambda p: None, threading.Event(), lines=lambda tag: iter([json.dumps(lines[1])]))
    assert cut == "The pull of tiny ended before Ollama said it was done."
