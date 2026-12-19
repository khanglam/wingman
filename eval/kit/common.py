"""Shared pieces of the evaluation kit: the machine record, the dated result file, percentiles, the run's call limit.

Every test writes one JSON file under eval/results/<date>/ with the same top-level keys (see `Result`), so runs from
different machines can be laid side by side. Nothing here records the host name, the user name or a home path.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import platform
import re
import subprocess
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RESULTS = REPO / "eval" / "results"
SCHEMA = 1


def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def machine() -> dict:
    """Chip, memory, OS and load: what a number depends on. No host name, no serial, no user."""
    chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]) or platform.processor()
    mem = _run(["sysctl", "-n", "hw.memsize"])
    gpu = ""
    sp = _run(["system_profiler", "SPDisplaysDataType"])
    m = re.search(r"Total Number of Cores:\s*(\d+)", sp)
    if m:
        gpu = f"{m.group(1)}-core GPU"
    cores = _run(["sysctl", "-n", "hw.perflevel0.physicalcpu"]), _run(["sysctl", "-n", "hw.perflevel1.physicalcpu"])
    load = _run(["uptime"]).split("averages:")[-1].strip()
    return {
        "chip": chip,
        "cpu_cores": {"performance": cores[0], "efficiency": cores[1]},
        "gpu": gpu,
        "ram_gb": round(int(mem) / 2**30) if mem.isdigit() else None,
        "macos": platform.mac_ver()[0] or platform.platform(),
        "python": platform.python_version(),
        "load_avg": load,
        "ollama": ollama_state(),
    }


def ollama_state() -> dict:
    """What Ollama has loaded (it competes for the GPU and memory). Empty when Ollama is not installed."""
    ver = _run(["ollama", "--version"])
    if not ver:
        return {}
    ps = _run(["ollama", "ps"]).splitlines()[1:]
    return {"version": ver.split()[-1], "loaded": [" ".join(l.split()[:4]) for l in ps]}


def machine_tag(m: dict) -> str:
    chip = re.sub(r"[^a-z0-9]+", "", m.get("chip", "").lower().replace("apple", ""))
    return f"{chip or 'unknown'}-{m.get('ram_gb') or '?'}gb"


def package_versions(*names: str) -> dict:
    from importlib import metadata

    out = {}
    for n in names:
        try:
            out[n] = metadata.version(n)
        except metadata.PackageNotFoundError:
            pass
    return out


def git_commit() -> str:
    return _run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"])


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def pct(xs, p):
    """Linear-interpolated percentile (the evidence scripts' definition)."""
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


class Result:
    """One test run: a dated JSON file with machine, network, models, settings, numbers and raw rows.

    Keys: schema, test, started, finished, commit, machine, network, models, settings, summary, rows, calls, notes.
    Written on `save()` (and again on every `checkpoint()`, so an interrupted run keeps what it measured)."""

    def __init__(self, test: str, settings: dict, out: Path | None = None, tag: str | None = None):
        now = _dt.datetime.now()
        self.started = now
        m = machine()
        self.data = {
            "schema": SCHEMA, "test": test, "started": now.isoformat(timespec="seconds"), "finished": None,
            "commit": git_commit(), "machine": m, "network": {}, "models": [], "settings": settings,
            "summary": {}, "rows": [], "calls": {"requests_sent": 0, "max_calls": None}, "notes": [],
        }
        name = f"{test}-{now:%H%M%S}-{tag or machine_tag(m)}.json"
        self.path = Path(out) if out else RESULTS / f"{now:%Y-%m-%d}" / name
        self._lock = threading.Lock()

    def model(self, provider: str, model: str, **info) -> None:
        rec = {"provider": provider, "model": model, **info}
        if rec not in self.data["models"]:
            self.data["models"].append(rec)

    def row(self, r: dict) -> None:
        with self._lock:
            self.data["rows"].append(r)

    def note(self, text: str) -> None:
        self.data["notes"].append(text)

    def checkpoint(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1, default=str))
            os.replace(tmp, self.path)

    def save(self, limit: "CallLimit | None" = None) -> Path:
        if limit is not None:
            self.data["calls"] = limit.record()
        self.data["finished"] = _dt.datetime.now().isoformat(timespec="seconds")
        self.checkpoint()
        print(f"result: {self.path.relative_to(REPO) if self.path.is_relative_to(REPO) else self.path}")
        return self.path


class CallLimitReached(RuntimeError):
    """A hosted call was not sent: this run's `--max-calls` is reached."""


class CallLimit:
    """This run's own limit on hosted requests (`--max-calls`; none by default), and the count of what was sent."""

    def __init__(self, max_calls: int | None = None):
        self.max_calls = max_calls
        self.sent = 0
        self._lock = threading.Lock()

    def allow(self) -> None:
        """Before a request is sent; raises CallLimitReached and sends nothing at the limit."""
        with self._lock:
            if self.max_calls is not None and self.sent >= self.max_calls:
                raise CallLimitReached(f"call cap: {self.sent} requests sent (--max-calls {self.max_calls})")
            self.sent += 1

    def record(self) -> dict:
        return {"requests_sent": self.sent, "max_calls": self.max_calls}
