"""Shared pieces of the evaluation kit: the machine record, the dated result file, percentiles, the run's limit
over Wingman's spend ledger.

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
    """A hosted call was not sent: this run's own limit (`cap`: "run" or "calls") or one of the owner's caps in
    Wingman's spend ledger ("hourly", "daily", or "ledger" when its record cannot be read) is reached."""

    def __init__(self, line: str, cap: str = "run"):
        super().__init__(line)
        self.cap = cap


ROLE = "evaluation"  # what the owner's ledger files the kit's calls under (task spend, the panel)


def owner_spend():
    """Wingman's own spend ledger with the owner's caps (wingman.live.spend, <home>/spend.json): the one spend
    authority. Kit runs count toward the same hourly and daily caps as the app, and the app sees what they spent."""
    from wingman.config import load_settings
    from wingman.live import spend

    return spend.configure(load_settings())


class Ledger:
    """This run's own limit (`--max-spend` dollars, `--max-calls` requests), a thin layer over Wingman's spend
    ledger. Every hosted call is admitted twice before it is sent, first here and then by the owner's ledger
    (which reserves the most the call can cost against the hourly and daily caps and refuses at a cap), and charged
    once, by the owner's ledger, from the usage the provider returned; this layer only adds up what that charge was
    for the run. So the tighter of the two limits always wins, and the day total in <home>/spend.json includes every
    evaluation call. A call is refused here when this run's spend, plus the calls in flight, plus this call's
    reservation could pass `cap_usd`. A call's reservation is the larger of its request size with its whole output
    cap at the model's price and the dearest call of that model so far in this run."""

    def __init__(self, cap_usd: float | None = None, max_calls: int | None = None, spend=None):
        self.cap = None if cap_usd is None else float(cap_usd)
        self.max_calls = max_calls
        self._spend = spend
        self.spent, self.calls, self.sent, self.pending = 0.0, 0, 0, 0.0
        self.by_model: dict[str, float] = {}
        self._reserved: dict[int, float] = {}  # ticket id -> this run's reservation
        self._largest: dict[str, float] = {}   # model -> its dearest call so far
        self._lock = threading.Lock()

    @property
    def spend(self):
        if self._spend is None:
            self._spend = owner_spend()
        return self._spend

    def allow(self, profile=None, input_tokens: int = 0):
        """Before a request is sent. Returns the owner's ledger ticket (None for a call that costs nothing: no
        profile, a local model, an OpenRouter :free model); raises SpendCapReached and sends nothing at a limit."""
        reserve = 0.0
        if profile is not None:
            reserve = max(self.spend.estimate(input_tokens, int(getattr(profile, "max_tokens", 0) or 16), profile),
                          self._largest.get(str(getattr(profile, "model", "")), 0.0))
        with self._lock:
            if self.max_calls is not None and self.sent >= self.max_calls:
                raise SpendCapReached(f"call cap: {self.sent} requests sent (--max-calls {self.max_calls})", "calls")
            if self.cap is not None and profile is not None and self.spent + self.pending + reserve > self.cap:
                raise SpendCapReached(f"spend cap: ${self.spent:.4f} spent, the next call could pass this run's "
                                      f"${self.cap:.2f} (--max-spend)", "run")
            self.sent += 1
            self.pending += reserve
        if profile is None:
            return None
        from wingman.live.spend import CapReached

        try:
            ticket = self.spend.admit(profile, input_tokens, ROLE)
        except CapReached as e:  # the owner's hourly or daily cap: nothing was sent
            with self._lock:
                self.sent -= 1
                self.pending -= reserve
            raise SpendCapReached(str(e), e.cap) from None
        with self._lock:
            self._reserved[ticket.id] = reserve
        return ticket

    def charge(self, ticket, usage=None, answered: bool = True) -> float:
        """After the call: the owner's ledger charges it (from `usage`, a wingman.models.Usage; an estimate, never
        $0, where the provider returned no token counts; nothing when the server refused it or was never reached)
        and this run adds the same amount to its own total. Returns what was charged."""
        if ticket is None:
            return 0.0
        cost = self.spend.settle(ticket, usage, answered=answered)
        model = str(getattr(ticket.profile, "model", "") or "?")
        with self._lock:
            self.pending -= self._reserved.pop(ticket.id, 0.0)
            if answered:
                self.spent += cost
                self.calls += 1
                self.by_model[model] = self.by_model.get(model, 0.0) + cost
                self._largest[model] = max(self._largest.get(model, 0.0), cost)
        return cost

    def record(self) -> dict:
        out = {"usd": round(self.spent, 6), "cap_usd": self.cap, "calls": self.calls, "requests_sent": self.sent,
               "max_calls": self.max_calls, "by_model": {k: round(v, 6) for k, v in self.by_model.items()},
               "authority": "wingman.live.spend (the owner's ledger): every hosted call admitted and charged there"}
        if self._spend is not None:
            st = self._spend.state()
            out.update(owner_hour_usd=st["hour"], owner_day_usd=st["day"], owner_hourly_cap=st["hourly_cap"],
                       owner_daily_cap=st["daily_cap"])
        return out
