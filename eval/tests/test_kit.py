"""The kit's own pieces: frames, results, scoring kept faithful to the 2026-12-17 evidence.

The evidence folder keeps its scripts and summaries, not its raw results or sample frames, so the kit is checked
against the evidence scripts' own generators (run here, offline) and against the summaries kept in the results
folders, never against files that are gone."""

import importlib.util
import json
from pathlib import Path

import pytest

from eval.kit import frames as F
from eval.kit import hosted, pointing
from eval.kit.common import Ledger, Result, pct

EVAL = Path(__file__).resolve().parents[1]
EVIDENCE = EVAL / "evidence" / "2026-12-17"
M5 = EVAL / "results" / "2026-12-17-m5"


def evidence_module(rel: str, name: str):
    """An evidence script as a module (they only define things at import; nothing is run or sent)."""
    spec = importlib.util.spec_from_file_location(name, EVIDENCE / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_frames_are_deterministic_and_sized_as_measured():
    assert F.fingerprint() == F.fingerprint()
    from PIL import Image
    import io
    assert Image.open(io.BytesIO(F.hosted_frame("green", 128))).size == (128, 102)
    assert F.view(F.make_frame("red"), 256).size == (256, 160)
    assert F.view(F.make_frame("red"), "crop64").size == (64, 64)


def test_hosted_frames_are_byte_identical_to_the_evidence_generator():
    bench = evidence_module("hosted/benchlib.py", "evidence_benchlib")
    checked = 0
    for state in bench.STATES:
        for size in (512, 256, 128):
            assert F.hosted_frame(state, size) == bench.frame(state, size), (state, size)
            checked += 1
    assert checked == 12 and tuple(F.HOSTED_STATES) == tuple(bench.STATES)


def test_uniq_changes_bytes_not_content():
    import numpy as np
    a = F.view(F.make_frame("green"), 256)
    b = F.uniq(a)
    assert a.tobytes() != b.tobytes()
    assert np.abs(np.asarray(a, np.int16) - np.asarray(b, np.int16)).max() <= 1


def test_answer_parsing():
    assert hosted.answer_of("`Click`.") == "click"
    assert hosted.answer_of(" wait") == "wait"
    assert hosted.answer_of("green") == "green"


def _aim(i, d, busy, err, hit, ms, pred=(0, 0)):
    return {"task": "aim", "method": "raw", "size": "768", "i": i, "d": d, "busy": busy, "err": err, "hit": hit,
            "pred": None if err is None else list(pred), "calls": [{"done_ms": ms, "cost": 0.001, "tin": 100}]}


def test_pointing_summary_of_a_small_built_cell():
    recs = [_aim(0, 14, False, 2.0, True, 100), _aim(1, 30, True, 40.0, False, 200),
            _aim(2, 60, False, 4.0, True, 300), _aim(3, 90, True, None, False, 400)]
    row = pointing.summarize(recs)
    assert (row["n"], row["hit"], row["noanswer"]) == (4, 0.5, 1)
    assert row["err_p50"] == pytest.approx(22.0)          # 2, 4, 40 and a no-answer counted as 2000
    assert row["lat_p50"] == pytest.approx(250.0) and row["cost_mean"] == pytest.approx(0.001)
    assert row["hit_12-24"] == (1.0, 1) and row["hit_24-48"] == (0.0, 1) and row["hit_48-120"] == (0.5, 2)
    assert (row["hit_plain"], row["hit_busy"]) == (1.0, 0.0)


def test_pointing_report_reproduces_the_kept_m5_summaries():
    kept = {(r["task"], r["method"], r["size"]): r
            for r in json.loads((M5 / "pointing" / "results.json").read_text())["rows"]}
    files = sorted((M5 / "pointing" / "raw").glob("*.jsonl"))
    assert len(files) == 9
    for f in files:
        row = pointing.summarize([json.loads(line) for line in f.read_text().splitlines() if line.strip()])
        want = kept[(row["task"], row["method"], row["size"])]
        for k in ("n", "hit", "err_p50", "err_p90", "recall_exact", "lat_p50", "hit_12-24", "hit_busy"):
            if k in want:
                got = list(row[k]) if isinstance(row[k], tuple) else row[k]
                assert got == pytest.approx(want[k]), (f.name, k)


def test_pointing_scenes_are_the_evidence_generators_scenes():
    pe = evidence_module("pointing/pointeval.py", "evidence_pointeval")
    for task, i, size in (("aim", 0, "512"), ("aim", 3, "768"), ("chimp", 1, "1024"), ("aim", 1, "crop")):
        sc = pointing.GEN[task](i)
        assert sc == pe.GEN[task](i)
        ours = pointing.view_for(pointing.render(sc), size, sc).img.convert("RGB")
        theirs = pe.view_for(pe.render(sc), size, sc).img.convert("RGB")
        assert ours.size == theirs.size and ours.tobytes() == theirs.tobytes(), (task, i, size)


def test_result_file_carries_the_machine_and_no_home_path(tmp_path):
    r = Result("unit", {"x": 1}, out=tmp_path / "r.json")
    r.model("openai", "gpt-4.1-mini", quantisation="hosted")
    r.row({"a": 1})
    from types import SimpleNamespace

    from wingman.models import Usage
    ledger = Ledger(0.25)
    profile = SimpleNamespace(name="openai/gpt-4.1-mini (evaluation)", model="openai/gpt-4.1-mini",
                              input_usd_per_mtok=1.0, output_usd_per_mtok=0.0, cached_input_usd_per_mtok=None,
                              max_tokens=16)
    ledger.charge(ledger.allow(profile, 1000), Usage(input_tokens=1000, output_tokens=0))
    path = r.save(ledger)
    data = json.loads(path.read_text())
    for k in ("schema", "test", "started", "finished", "machine", "network", "models", "settings", "summary", "rows",
              "spend"):
        assert k in data
    assert {"chip", "ram_gb", "macos"} <= set(data["machine"])
    assert data["spend"]["usd"] == 0.001 and data["spend"]["cap_usd"] == 0.25
    assert data["spend"]["owner_day_usd"] == 0.001  # the owner's ledger counted the same call
    assert str(Path.home()) not in path.read_text()


def test_pct_is_the_evidence_definition():
    assert pct([1, 2, 3, 4], 0.5) == 2.5
    assert pct([10, 20], 0.9) == 19.0
