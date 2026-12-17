"""Wingman's benchmark suite: local task pages that report ground truth, scoring per task, and a harness.

    from wingman.bench import run_suite
    run_suite(["tictactoe", "reaction"], run_request=my_agent_runner, label="qwen3-vl-fast")

See tasks.py for the task list and scoring rules, pages/ for the pages, harness.py for running and reporting.
"""

from wingman.bench.harness import (BenchResult, compare, default_results_path, load_results,
                                   open_in_new_chrome_window, render_table, run_suite, run_task)
from wingman.bench.server import TaskServer
from wingman.bench.tasks import TASKS, Task, get_task

__all__ = ["BenchResult", "TASKS", "Task", "TaskServer", "compare", "default_results_path", "get_task",
           "load_results", "open_in_new_chrome_window", "render_table", "run_suite", "run_task"]
