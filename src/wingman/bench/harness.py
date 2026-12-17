"""Run benchmark tasks through any agent and keep the numbers, so models and designs can be compared over time.

The harness does not know how the agent is built: `run_request(request, timeout) -> dict` runs one request
through it (returning timings, passes, model names...) and `open_url(url)` shows a page. Per task it starts a
fresh run id, opens the page, waits for the page's "ready" report, hands over the request, waits for the task's
final report (or the timeout, or a quiet page once the agent has returned), scores from the reports and appends
one JSON line to the results file.
"""

from __future__ import annotations

import json
import statistics
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from wingman.bench.server import TaskServer
from wingman.bench.tasks import TASKS, Reports, Task, get_task, of_type

RunRequest = Callable[[str, float], dict]


@dataclass
class BenchResult:
    task: str
    label: str
    success: bool
    metrics: dict
    seconds: float
    timestamp: str
    run_id: str = ""
    seed: int | None = None
    request: str = ""
    info: dict = field(default_factory=dict)
    error: str = ""


def default_results_path(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".wingman" / "bench" / "results.jsonl"


def open_in_new_chrome_window(url: str) -> None:
    subprocess.run(["open", "-na", "Google Chrome", "--args", "--new-window", url], check=True)


def close_chrome_windows_with(text: str) -> None:
    """Close the Chrome windows whose active tab URL contains `text` (e.g. a run id). Optional `close_page` hook."""
    script = f'tell application "Google Chrome" to close (every window whose URL of active tab contains "{text}")'
    subprocess.run(["osascript", "-e", script], check=False, capture_output=True)


def _first_finished_wall(reports: Reports, finished: Callable[[Reports], bool]) -> float | None:
    for i in range(1, len(reports) + 1):
        if finished(reports[:i]):
            return float(reports[i - 1].get("wall") or 0) / 1000
    return None


def run_task(task: Task, run_request: RunRequest, open_url: Callable[[str], None], label: str, server: TaskServer,
             seed: int = 1, ready_timeout: float = 20.0, idle_grace: float = 5.0,
             close_page: Callable[[str], None] | None = None, log: Callable[[str], None] = lambda _: None,
             ) -> BenchResult:
    run_id = uuid.uuid4().hex[:12]
    params = {**task.params, "seed": str(seed)}
    expected = task.expected(seed) if task.expected else None
    if expected is not None and task.validate is not None:
        server.expect(run_id, lambda report: task.validate(expected, report))
    request = task.request_text(params, expected)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result = BenchResult(task.id, label, False, {}, 0.0, stamp, run_id, seed, request)
    url = server.url(task.page, run=run_id, task=task.id, **params)
    log(f"{task.id} [{run_id}] opening {url}")
    try:
        open_url(url)
        if not server.wait(run_id, lambda r: bool(of_type(r, "ready")), ready_timeout):
            result.error = f"page did not report ready within {ready_timeout:.0f}s"
            return result
        t0 = time.time()
        server.add(run_id, {"type": "request_start", "wall": t0 * 1000, "payload": {"request": request}})
        try:
            result.info = dict(run_request(request, task.timeout) or {})
        except Exception as e:  # noqa: BLE001 - a crashing agent is a failed run, not a crashed suite
            result.error = f"run_request raised {type(e).__name__}: {e}"
        t_req = time.time()
        server.wait(run_id, task.finished, timeout=task.timeout - (t_req - t0), idle=idle_grace)
        reports = server.reports(run_id)
        scored = task.score(reports)
        result.success, result.metrics = bool(scored["success"]), dict(scored["metrics"])
        done_at = _first_finished_wall(reports, task.finished)
        result.seconds = round((max(t_req, done_at) if done_at else t_req) - t0, 3)
        log(f"{task.id} [{run_id}] success={result.success} seconds={result.seconds} {result.metrics}")
        return result
    finally:
        if close_page is not None:
            close_page(run_id)


def run_suite(task_ids: Iterable[str], run_request: RunRequest,
              open_url: Callable[[str], None] = open_in_new_chrome_window, label: str = "", repeats: int = 1,
              results_path: Path | None = None, *, server: TaskServer | None = None, seed: int = 1,
              ready_timeout: float = 20.0, idle_grace: float = 5.0, close_page: Callable[[str], None] | None = None,
              home: Path | None = None, log: Callable[[str], None] = lambda _: None) -> list[BenchResult]:
    """Run each task `repeats` times (seeds seed, seed+1, ...) and append every result to results_path."""
    tasks = [get_task(t) for t in task_ids]
    path = results_path or default_results_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    own = server is None
    srv = (server or TaskServer()).start()
    results: list[BenchResult] = []
    try:
        for task in tasks:
            for r in range(repeats):
                res = run_task(task, run_request, open_url, label, srv, seed + r, ready_timeout, idle_grace,
                               close_page, log)
                results.append(res)
                with path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(asdict(res), default=str) + "\n")
    finally:
        if own:
            srv.stop()
    return results


def load_results(path: Path) -> list[BenchResult]:
    out: list[BenchResult] = []
    if not path.exists():
        return out
    names = set(BenchResult.__dataclass_fields__)
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            d = json.loads(line)
            out.append(BenchResult(**{k: v for k, v in d.items() if k in names}))
        except (ValueError, TypeError):
            continue
    return out


def _median(values: list) -> float | None:
    nums = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return round(statistics.median(nums), 3) if nums else None


def _fmt(v: object) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.0f}" if abs(v) >= 100 else f"{v:.2f}".rstrip("0").rstrip(".")
    return str(v)


def _groups(results: Iterable[BenchResult]) -> dict[tuple[str, str], list[BenchResult]]:
    groups: dict[tuple[str, str], list[BenchResult]] = {}
    for r in results:
        groups.setdefault((r.task, r.label), []).append(r)
    return groups


def _key_metrics(task_id: str, runs: list[BenchResult]) -> dict[str, float | None]:
    task = TASKS.get(task_id)
    keys = task.key_metrics if task else tuple(runs[0].metrics)[:3]
    return {k: _median([r.metrics.get(k) for r in runs]) for k in keys}


def render_table(results: Iterable[BenchResult]) -> str:
    """One row per (task, label): success count, median seconds, median of each key metric."""
    lines = ["| task | label | success | median s | key metrics (median) |", "|---|---|---|---|---|"]
    for (task, label), runs in sorted(_groups(results).items()):
        ok = sum(r.success for r in runs)
        metrics = ", ".join(f"{k} {_fmt(v)}" for k, v in _key_metrics(task, runs).items())
        lines.append(f"| {task} | {label or '-'} | {ok}/{len(runs)} | {_fmt(_median([r.seconds for r in runs]))} "
                     f"| {metrics} |")
    return "\n".join(lines)


def compare(results: Iterable[BenchResult], label_a: str, label_b: str) -> str:
    """Per task: success and median seconds for label A vs label B, and key metrics A -> B."""
    groups = _groups(results)
    tasks = sorted({t for t, lbl in groups if lbl in (label_a, label_b)})
    lines = [f"| task | success {label_a} | success {label_b} | median s {label_a} | median s {label_b} | "
             f"key metrics {label_a} -> {label_b} |", "|---|---|---|---|---|---|"]
    for task in tasks:
        a, b = groups.get((task, label_a), []), groups.get((task, label_b), [])
        rate = lambda runs: f"{sum(r.success for r in runs)}/{len(runs)}" if runs else "-"
        secs = lambda runs: _fmt(_median([r.seconds for r in runs])) if runs else "-"
        ka = _key_metrics(task, a) if a else {}
        kb = _key_metrics(task, b) if b else {}
        keys = list(dict.fromkeys([*ka, *kb]))
        metrics = ", ".join(f"{k} {_fmt(ka.get(k))} -> {_fmt(kb.get(k))}" for k in keys)
        lines.append(f"| {task} | {rate(a)} | {rate(b)} | {secs(a)} | {secs(b)} | {metrics} |")
    return "\n".join(lines)
