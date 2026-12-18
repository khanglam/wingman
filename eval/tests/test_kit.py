"""The kit's own pieces: frames, results, scoring kept faithful to the 2026-12-17 evidence."""

import json
from pathlib import Path

from eval.kit import frames as F
from eval.kit import hosted, pointing
from eval.kit.common import Ledger, Result, pct

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence" / "2026-12-17"


def test_frames_are_deterministic_and_sized_as_measured():
    assert F.fingerprint() == F.fingerprint()
    from PIL import Image
    import io
    assert Image.open(io.BytesIO(F.hosted_frame("green", 128))).size == (128, 102)
    assert F.view(F.make_frame("red"), 256).size == (256, 160)
    assert F.view(F.make_frame("red"), "crop64").size == (64, 64)


def test_hosted_frames_match_the_evidence_bytes():
    for f in (EVIDENCE / "hosted" / "frames").glob("*.png"):
        state, size = f.stem.split("_")
        assert F.hosted_frame(state, int(size)) == f.read_bytes(), f.name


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


def test_pointing_report_reproduces_the_evidence_rows():
    recs = [json.loads(l) for l in open(EVIDENCE / "pointing" / "raw" / "aim__cvmarksXI__768.jsonl")]
    row = pointing.summarize(recs)
    assert (row["n"], round(row["hit"], 2), round(row["err_p50"]), round(row["err_p90"])) == (80, 0.90, 1, 34)
    assert row["hit_12-24"][1] == 26 and round(row["hit_12-24"][0], 2) == 0.81


def test_pointing_scenes_are_the_evidence_scenes():
    base = pointing.render(pointing.GEN["aim"](0))
    v = pointing.view_for(base, "512", pointing.GEN["aim"](0))
    import io
    b = io.BytesIO()
    v.img.save(b, "PNG")
    from PIL import Image
    ev = Image.open(EVIDENCE / "pointing" / "frames" / "aim0_512.png").convert("RGB")
    assert ev.tobytes() == v.img.convert("RGB").tobytes()


def test_result_file_carries_the_machine_and_no_home_path(tmp_path):
    r = Result("unit", {"x": 1}, out=tmp_path / "r.json")
    r.model("openai", "gpt-4.1-mini", quantisation="hosted")
    r.row({"a": 1})
    ledger = Ledger(0.25)
    ledger.charge("openai/gpt-4.1-mini", 0.001)
    path = r.save(ledger)
    data = json.loads(path.read_text())
    for k in ("schema", "test", "started", "finished", "machine", "network", "models", "settings", "summary", "rows",
              "spend"):
        assert k in data
    assert {"chip", "ram_gb", "macos"} <= set(data["machine"])
    assert data["spend"]["usd"] == 0.001 and data["spend"]["cap_usd"] == 0.25
    assert str(Path.home()) not in path.read_text()


def test_pct_is_the_evidence_definition():
    assert pct([1, 2, 3, 4], 0.5) == 2.5
    assert pct([10, 20], 0.9) == 19.0
