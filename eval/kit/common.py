"""Shared pieces of the evaluation kit: the machine record, the dated result file, percentiles, the spend cap.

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
import time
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

    Keys: schema, test, started, finished, commit, machine, network, models, settings, summary, rows, spend, notes.
    Written on `save()` (and again on every `checkpoint()`, so an interrupted run keeps what it measured)."""

    def __init__(self, test: str, settings: dict, out: Path | None = None, tag: str | None = None):
        now = _dt.datetime.now()
        self.started = now
        m = machine()
        self.data = {
            "schema": SCHEMA, "test": test, "started": now.isoformat(timespec="seconds"), "finished": None,
            "commit": git_commit(), "machine": m, "network": {}, "models": [], "settings": settings,
            "summary": {}, "rows": [], "spend": {"usd": 0.0, "cap_usd": None}, "notes": [],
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

    def save(self, ledger: "Ledger | None" = None) -> Path:
        if ledger is not None:
            self.data["spend"] = ledger.record()
        self.data["finished"] = _dt.datetime.now().isoformat(timespec="seconds")
        self.checkpoint()
        print(f"result: {self.path.relative_to(REPO) if self.path.is_relative_to(REPO) else self.path}")
        return self.path


class SpendCapReached(RuntimeError):
    pass


class Ledger:
    """A spend cap for one run. `allow()` before a call refuses once the next call would likely cross the cap
    (spent + the largest call so far); `charge()` after it adds the metered cost. With k calls in flight the overshoot
    is at most k calls. The per-hour figure is spend over wall time since the first charge (the owner's budget is
    $5/h): it is recorded and flagged, not enforced, because the cap per run is what bounds an evaluation."""

    def __init__(self, cap_usd: float, per_hour_budget: float = 5.0, max_calls: int | None = None):
        self.cap, self.budget, self.max_calls = float(cap_usd), per_hour_budget, max_calls
        self.spent, self.largest, self.calls, self.sent = 0.0, 0.0, 0, 0
        self.by_model: dict[str, float] = {}
        self.t0: float | None = None
        self._lock = threading.Lock()

    def allow(self) -> None:
        with self._lock:
            if self.max_calls is not None and self.sent >= self.max_calls:
                raise SpendCapReached(f"call cap: {self.sent} requests sent (--max-calls {self.max_calls})")
            if self.spent + self.largest > self.cap:
                raise SpendCapReached(f"spend cap: ${self.spent:.4f} spent, next call could pass ${self.cap:.2f}")
            self.sent += 1

    def charge(self, model: str, usd: float) -> float:
        with self._lock:
            if self.t0 is None:
                self.t0 = time.monotonic()
            self.spent += usd
            self.calls += 1
            self.largest = max(self.largest, usd)
            self.by_model[model] = self.by_model.get(model, 0.0) + usd
        return usd

    def record(self) -> dict:
        hours = (time.monotonic() - self.t0) / 3600 if self.t0 else 0
        rate = self.spent / hours if hours > 1 / 60 else None
        return {"usd": round(self.spent, 6), "cap_usd": self.cap, "calls": self.calls, "requests_sent": self.sent,
                "max_calls": self.max_calls,
                "by_model": {k: round(v, 6) for k, v in self.by_model.items()},
                "wall_rate_usd_per_hour": round(rate, 3) if rate is not None else None,
                "over_hourly_budget": bool(rate and rate > self.budget), "hourly_budget_usd": self.budget}
