"""Run benchmark tasks through any agent and keep the numbers, so models and designs can be compared over time.

The harness does not know how the agent is built: `run_request(request, timeout) -> dict` runs one request
through it (returning timings, passes, model names...) and `open_url(url)` shows a page. Per task it starts a
fresh run id, opens the page, waits for the page's "ready" report, hands over the request, waits for the task's
final report (or the timeout, or a quiet page once the agent has returned), scores from the reports and appends
one JSON line to the results file. Pages open in the user's Chrome through chrome.py, which closes exactly the
tabs it opened; at the end of a suite every tab left under the task server's own address is swept.
"""

from __future__ import annotations

import json
import statistics
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from wingman.bench.chrome import ChromePages, run_marker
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
    kept: str = ""  # where the run's artifacts were kept (run_request's info["kept"])
    setup: str = ""           # native tasks: what set-up did
    teardown: str = ""        # native tasks: what tear-down did
    teardown_error: str = ""  # native tasks: what tear-down could not remove (the result itself stands)
    timed_out: bool = False   # the agent hit the time limit (run_request's info["timed_out"])


NOT_ACTING = "the agent did not act on this request"
ABORT_AFTER_NOT_ACTING = 2


def agent_did_not_act(info: dict, page_events: int | None = None) -> bool:
    """The agent's own counters say it never took up the request: no pass, no action, no saved skill, and (for a
    page task) the page saw nothing either. Conservative on purpose: time alone never counts (a saved skill can
    finish in a second), and an agent that reports no counters at all is not judged."""
    if "passes" not in info or "actions" not in info:
        return False
    used_skill = info.get("used_saved_skill") or info.get("used_skills") or info.get("fast_path")
    return info["passes"] == 0 and info["actions"] == 0 and not used_skill and not page_events


def default_results_path(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".wingman" / "bench" / "results.jsonl"


CHROME = ChromePages()


def open_in_new_chrome_window(url: str) -> None:
    """A new window in the running Chrome (no second Chrome process, so no "Restore pages?"), else `open -a`."""
    CHROME.open(url)


def close_chrome_windows_with(run_id: str) -> None:
    """Close the Chrome tab(s) of one run: the tab opened for it, and any tab whose URL has `run=<run_id>`, in
    every window; a window only when that was its only tab. The `close_page` hook."""
    CHROME.close(run_id if "=" in run_id else run_marker(run_id))


def sweep_chrome_tabs(origin: str) -> None:
    """Close every Chrome tab whose URL starts with `origin` (the task server's http://127.0.0.1:<port>/)."""
    CHROME.sweep(origin)


def _first_finished_wall(reports: Reports, finished: Callable[[Reports], bool]) -> float | None:
    for i in range(1, len(reports) + 1):
        if finished(reports[:i]):
            return float(reports[i - 1].get("wall") or 0) / 1000
    return None


def run_task(task: Task, run_request: RunRequest, open_url: Callable[[str], None], label: str, server: TaskServer,
             seed: int = 1, ready_timeout: float = 20.0, idle_grace: float = 5.0,
             close_page: Callable[[str], None] | None = None, log: Callable[[str], None] = lambda _: None,
             timeout_scale: float = 1.0, stop: Callable[[], None] | None = None) -> BenchResult:
    """`timeout_scale` multiplies the task's time limit, for both the agent and the harness's own wait. `stop`: ends
    the agent's task, called once the page reports the task finished (the page's ground truth ends the run, whatever
    the agent's own result check thinks)."""
    timeout = task.timeout * timeout_scale
    if task.native:
        return _run_native(task, run_request, label, seed, timeout, log)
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
        try:
            open_url(url)
        except Exception as e:  # noqa: BLE001 - a page that cannot be shown is a failed run, not a crashed suite
            result.error = f"open_url raised {type(e).__name__}: {e}"
            return result
        if not server.wait(run_id, lambda r: bool(of_type(r, "ready")), ready_timeout):
            result.error = f"page did not report ready within {ready_timeout:.0f}s"
            return result
        t0 = time.time()
        server.add(run_id, {"type": "request_start", "wall": t0 * 1000, "payload": {"request": request}})
        returned = threading.Event()

        def watch() -> None:
            if server.wait(run_id, lambda r: returned.is_set() or task.finished(r), timeout) and not returned.is_set():
                log(f"{task.id} [{run_id}] the page reports it finished: ending the agent's task")
                stop()

        if stop is not None:
            threading.Thread(target=watch, name="bench-finished", daemon=True).start()
        try:
            result.info = dict(run_request(request, timeout) or {})
            result.kept = str(result.info.get("kept") or "")
            result.timed_out = bool(result.info.get("timed_out"))
        except Exception as e:  # noqa: BLE001 - a crashing agent is a failed run, not a crashed suite
            result.error = f"run_request raised {type(e).__name__}: {e}"
        returned.set()
        t_req = time.time()
        server.wait(run_id, task.finished, timeout=timeout - (t_req - t0), idle=idle_grace)
        reports = server.reports(run_id)
        page_events = sum(1 for r in reports if r.get("type") not in ("ready", "request_start"))
        if not result.error and agent_did_not_act(result.info, page_events):
            result.error = NOT_ACTING
            log(f"⚠️  {task.id} [{run_id}] {NOT_ACTING} (no passes, no actions, nothing on the page)")
        scored = task.score(reports)
        result.success, result.metrics = bool(scored["success"]), dict(scored["metrics"])
        if "dropped_presses" in result.info:  # presses the agent decided and did not make: can hide a false start
            result.metrics["dropped_presses"] = result.info["dropped_presses"]
        done_at = _first_finished_wall(reports, task.finished)
        result.seconds = round((max(t_req, done_at) if done_at else t_req) - t0, 3)
        log(f"{task.id} [{run_id}] success={result.success} seconds={result.seconds} {result.metrics}")
        return result
    finally:
        if close_page is not None:
            try:
                close_page(run_id)
            except Exception as e:  # noqa: BLE001 - the end-of-suite sweep tries again
                log(f"⚠️  {task.id} [{run_id}] could not close its page: {e}")


def _run_native(task: Task, run_request: RunRequest, label: str, seed: int, timeout: float,
                log: Callable[[str], None]) -> BenchResult:
    """A native-app task: set the app up, hand over the request, read the result from the app, clean up what
    set-up created (always, also after an error)."""
    expected = task.expected(seed) if task.expected else {}
    request = task.request_text({"seed": str(seed)}, expected)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    run_id = uuid.uuid4().hex[:12]
    result = BenchResult(task.id, label, False, {}, 0.0, stamp, run_id, seed, request)
    ctx: dict = {"seed": seed, "expected": expected}
    try:
        try:
            result.setup = str(task.setup(ctx) or "")
            log(f"{task.id} [{run_id}] set-up: {result.setup}")
        except Exception as e:  # noqa: BLE001 - a failed set-up is a failed run, not a crashed suite
            result.error = f"setup raised {type(e).__name__}: {e}"
            log(f"⚠️  {task.id} [{run_id}] set-up failed: {e}")
            return result
        t0 = time.time()
        try:
            result.info = dict(run_request(request, timeout) or {})
            result.kept = str(result.info.get("kept") or "")
            result.timed_out = bool(result.info.get("timed_out"))
        except Exception as e:  # noqa: BLE001
            result.error = f"run_request raised {type(e).__name__}: {e}"
        result.seconds = round(time.time() - t0, 3)
        try:
            scored = task.check(ctx)
            result.success, result.metrics = bool(scored["success"]), dict(scored["metrics"])
        except Exception as e:  # noqa: BLE001
            result.error = (result.error + "; " if result.error else "") + f"check raised {type(e).__name__}: {e}"
        if not result.error and not result.success and agent_did_not_act(result.info):  # the app's truth wins
            result.error = NOT_ACTING
            log(f"⚠️  {task.id} [{run_id}] {NOT_ACTING} (no passes, no actions)")
        log(f"{task.id} [{run_id}] success={result.success} seconds={result.seconds} {result.metrics}")
        return result
    finally:
        try:
            result.teardown = str(task.teardown(ctx) or "")
            log(f"{task.id} [{run_id}] tear-down: {result.teardown}")
        except Exception as e:  # noqa: BLE001 - reported; never hides the result
            result.teardown_error = f"{type(e).__name__}: {e}"
            log(f"⚠️  {task.id} [{run_id}] tear-down incomplete: {e}")


def run_suite(task_ids: Iterable[str], run_request: RunRequest,
              open_url: Callable[[str], None] = open_in_new_chrome_window, label: str = "", repeats: int = 1,
              results_path: Path | None = None, *, server: TaskServer | None = None, seed: int = 1,
              ready_timeout: float = 20.0, idle_grace: float = 5.0, close_page: Callable[[str], None] | None = None,
              home: Path | None = None, log: Callable[[str], None] = lambda _: None, timeout_scale: float = 1.0,
              sweep: Callable[[str], None] | None = None, stop: Callable[[], None] | None = None) -> list[BenchResult]:
    """Run each task `repeats` times (seeds seed, seed+1, ...) and append every result to results_path.
    Stops early, with a log line, after ABORT_AFTER_NOT_ACTING results in a row where the agent did not act. At
    the end, `sweep(origin)` closes whatever is still open under the server's own address; by default
    sweep_chrome_tabs when pages are closed at all (a close_page is given), else nothing."""
    sweep = sweep or (sweep_chrome_tabs if close_page is not None else None)
    tasks = [get_task(t) for t in task_ids]
    path = results_path or default_results_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    own = server is None
    srv = (server or TaskServer()).start()
    results: list[BenchResult] = []
    planned = [(task, r) for task in tasks for r in range(repeats)]
    idle_streak = 0
    try:
        for i, (task, r) in enumerate(planned):
            res = run_task(task, run_request, open_url, label, srv, seed + r, ready_timeout, idle_grace,
                           close_page, log, timeout_scale, stop)
            results.append(res)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(asdict(res), default=str) + "\n")
            idle_streak = idle_streak + 1 if res.error == NOT_ACTING else 0
            if idle_streak >= ABORT_AFTER_NOT_ACTING and i + 1 < len(planned):
                skipped = ", ".join(t.id for t, _ in planned[i + 1:])
                log(f"⛔ aborting the suite: the agent did not act on the last {idle_streak} requests "
                    f"({', '.join(x.task for x in results[-idle_streak:])}); not run: {skipped}")
                break
    finally:
        if sweep is not None:
            try:
                sweep(srv.base_url + "/")
            except Exception as e:  # noqa: BLE001 - reported, never hides the results
                log(f"⚠️  could not sweep the benchmark pages: {e}")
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
    """One row per (task, label): success count, runs that hit the time limit, median seconds, median of each key
    metric."""
    lines = ["| task | label | success | timed out | median s | key metrics (median) |", "|---|---|---|---|---|---|"]
    for (task, label), runs in sorted(_groups(results).items()):
        ok = sum(r.success for r in runs)
        late = sum(bool(r.timed_out) for r in runs)
        metrics = ", ".join(f"{k} {_fmt(v)}" for k, v in _key_metrics(task, runs).items())
        lines.append(f"| {task} | {label or '-'} | {ok}/{len(runs)} | {late}/{len(runs)} "
                     f"| {_fmt(_median([r.seconds for r in runs]))} | {metrics} |")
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
