"""A folder for every run, so a failure can be read afterwards: <home>/runs/<date-time>-<request>/.

Each holds run.jsonl (every pass, routine attempt with its code, verifier verdict, triage and ladder step),
agent.log (the lines it printed) and routines/attempt-NN.py (each routine attempt as a readable file). Only the
newest `keep` folders stay.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path


def run_dir(root: Path, request: str, keep: int = 50, now: float | None = None) -> Path:
    """A new, empty folder for one run, named by when it started and what it was asked; older folders beyond the
    newest `keep` are deleted."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    slug = "-".join(re.findall(r"[a-z0-9]+", request.lower()))[:40].strip("-") or "run"
    base = root / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{slug}"
    folder, n = base, 1
    while folder.exists():
        n += 1
        folder = base.with_name(f"{base.name}-{n}")
    folder.mkdir()
    prune(root, keep)
    return folder


def prune(root: Path, keep: int) -> None:
    folders = sorted((p for p in Path(root).iterdir() if p.is_dir()), key=lambda p: p.name)
    for old in folders[:max(0, len(folders) - max(keep, 1))]:
        shutil.rmtree(old, ignore_errors=True)


def write_attempts(keep: Path) -> None:
    """Each routine attempt in the run log, as a readable file: its code, then how it ended and why."""
    path = Path(keep) / "run.jsonl"
    if not path.exists():
        return
    attempts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("event") == "routine_attempt":
            attempts.append(record)
    if not attempts:
        return
    folder = Path(keep) / "routines"
    folder.mkdir(exist_ok=True)
    for i, a in enumerate(attempts, start=1):
        header = [f"# goal: {a.get('goal', '')}", f"# ended: {a.get('ended', '')}"]
        header += [f"# problem: {line}" for line in str(a.get("problem") or "").splitlines()]
        header += [f"# {line}" for line in str(a.get("facts") or "").splitlines()]
        if a.get("coder"):
            header += [f"# coder: {a['coder']}" + (f" ({a['coder_model']})" if a.get("coder_model") else "")]
        header += [f"# actions: {a.get('actions', 0)}, seconds: {a.get('seconds', 0)}, "
                   f"model seconds: {a.get('model_seconds', 0)}"]
        if a.get("finish") is not None or a.get("output_tokens") is not None:
            header += [f"# coder call: finish {a.get('finish')}, tokens in {a.get('input_tokens')} / out "
                       f"{a.get('output_tokens')}, {a.get('call_seconds')} s"]
        (folder / f"attempt-{i:02d}.py").write_text("\n".join(header) + "\n\n" + (a.get("code") or "") + "\n")
