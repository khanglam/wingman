"""Benchmark utilities that need no agent: try the pages by hand, and read the results file.

    uv run python -m wingman.bench serve [TASK ...]   # serve the pages, print a URL per task, echo every report
    uv run python -m wingman.bench table [--results PATH]
    uv run python -m wingman.bench compare LABEL_A LABEL_B [--results PATH]
"""

from __future__ import annotations

import argparse
import json
import time
import uuid
from pathlib import Path

from wingman.bench.harness import compare, default_results_path, load_results, render_table
from wingman.bench.server import TaskServer
from wingman.bench.tasks import TASKS, get_task


def _serve(task_ids: list[str], seed: int) -> None:
    server = TaskServer().start()
    runs = {}
    for tid in task_ids or list(TASKS):
        task = get_task(tid)
        run_id = f"manual-{uuid.uuid4().hex[:6]}"
        runs[run_id] = tid
        params = {**task.params, "seed": str(seed)}
        expected = task.expected(seed) if task.expected else None
        if expected is not None and task.validate is not None:
            server.expect(run_id, lambda report, t=task, e=expected: t.validate(e, report))
        print(f"{tid}: {server.url(task.page, run=run_id, task=tid, **params)}")
        print(f"    request: {task.request_text(params, expected)}")
    seen = {r: 0 for r in runs}
    try:
        while True:
            time.sleep(0.3)
            for run_id, tid in runs.items():
                reports = server.reports(run_id)
                for rep in reports[seen[run_id]:]:
                    print(f"[{tid}] {rep['type']} {json.dumps(rep.get('payload'))} {json.dumps(rep.get('check', ''))}")
                if len(reports) > seen[run_id]:
                    print(f"[{tid}] score: {TASKS[tid].score(reports)}")
                seen[run_id] = len(reports)
    except KeyboardInterrupt:
        server.stop()


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m wingman.bench")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("tasks", nargs="*")
    s.add_argument("--seed", type=int, default=1)
    t = sub.add_parser("table")
    t.add_argument("--results", type=Path, default=None)
    c = sub.add_parser("compare")
    c.add_argument("label_a")
    c.add_argument("label_b")
    c.add_argument("--results", type=Path, default=None)
    args = ap.parse_args()
    if args.cmd == "serve":
        _serve(args.tasks, args.seed)
        return
    results = load_results(args.results or default_results_path())
    print(render_table(results) if args.cmd == "table" else compare(results, args.label_a, args.label_b))


if __name__ == "__main__":
    main()
