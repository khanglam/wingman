"""wingman live | run "goal" | doctor | bench | memory"""

from __future__ import annotations

import argparse
import contextlib
import signal
import sys
import time
from pathlib import Path

from wingman.config import CONFIRM_MODES, MODEL_SETTINGS, Settings, load_settings


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-m", "--model", help="model profile to use (see: wingman doctor --models)")
    p.add_argument("--config", type=Path, help="TOML config file (default ~/.config/wingman/config.toml)")
    p.add_argument("--max-steps", type=int, help="passes per request (default: unlimited, it stops when stuck)")
    p.add_argument("--confirm", choices=CONFIRM_MODES, help="which actions need your OK (default: risky)")
    p.add_argument("--dry-run", action="store_true", help="decide but don't act: print what it would do")
    p.add_argument("--no-learn", action="store_true", help="don't read or write lessons")
    p.add_argument("--say", action="store_true", help="speak short replies aloud (questions, done, stuck)")
    p.add_argument("--brain", choices=("step", "fast"), help="step: look, think, act pass by pass (default); fast: a "
                                                              "brain that reacts to every frame (reaction tests)")
    p.add_argument("--reactive-model", help="the reactive model's model: openai (gpt-4.1-mini, cloud), holo or lfm (local)")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="wingman", description="A local, model-agnostic computer-use agent for macOS.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    live = sub.add_parser("live", help="the menu-bar panel: talk (or type) and it works while you watch; an "
                                       "unfinished long task is offered at start (say or type \"resume\")")
    _common(live)
    run = sub.add_parser("run", help="do one request and exit (type to correct it while it works)")
    run.add_argument("goal", nargs="+")
    _common(run)
    doc = sub.add_parser("doctor", help="is Wingman ready? permissions, models per role, memory, home, config")
    doc.add_argument("--config", type=Path)
    doc.add_argument("--json", action="store_true", help="print the checks as JSON")
    doc.add_argument("--get-reactive-model", metavar="NAME", help="download a local reactive model (holo or lfm) into the "
                                                              "Hugging Face cache, no token sent")
    doc.add_argument("--ask-automation", action="store_true", help="let macOS ask whether Wingman may send each "
                                                                  "running browser web addresses (open_url); run "
                                                                  "from a terminal, macOS asks for that terminal app")
    doc.add_argument("--models", action="store_true", help="also list every model profile and whether it is "
                                                         "reachable (reads each provider's model list, no tokens)")
    bench = sub.add_parser("bench", help="run benchmark tasks through the live engine and record the scores")
    bench.add_argument("tasks", nargs="*", help="task ids (default: every task the engine can do)")
    bench.add_argument("-m", "--model", help="reactive model profile for this run")
    bench.add_argument("--deliberate", help="deliberate model profile for this run")
    bench.add_argument("--coder", help="coder model profile for this run")
    bench.add_argument("--repeats", type=int, default=1, help="runs per task (seeds 1, 2, ...)")
    bench.add_argument("--label", help='name for these results (default "REACTIVE+CODER", plus " cold" with --fresh)')
    bench.add_argument("--fresh", action="store_true",
                       help="cold runs: each run starts from an empty home, nothing learned earlier is used")
    bench.add_argument("--timeout-scale", type=float, default=1.0, help="multiply each task's time limit")
    bench.add_argument("--table", action="store_true", help="print the results table and exit")
    bench.add_argument("--compare", nargs=2, metavar=("LABEL_A", "LABEL_B"), help="compare two labels and exit")
    bench.add_argument("--passes", nargs="?", const="", metavar="RUN", type=str,
                       help="print where each pass of a run went (read, first token, first action, model, actions, "
                            "settle; tokens in and out) and exit; RUN: a run folder or its run.jsonl (default: the "
                            "newest under ~/.wingman/runs)")
    bench.add_argument("--results", type=Path, help="results file (default ~/.wingman/bench/results.jsonl)")
    bench.add_argument("--keep", type=Path, help="folder for each run's log, run log and routine attempts "
                                                 "(default: ~/.wingman/bench/runs/<date-time>/, kept with --fresh too)")
    bench.add_argument("--config", type=Path)
    mem = sub.add_parser("memory", help="what it remembers, per app and site: lessons and notes (with ids), saved "
                                        "skills, input methods, strategy pages, an unfinished long task. "
                                        "`memory show SKILL`, `memory forget ID`, `memory forget --place APP [SITE]`, "
                                        "`memory remove SKILL`")
    mem.add_argument("op", nargs="?", choices=["show", "forget", "remove"], default="show")
    mem.add_argument("what", nargs="*", help="show / remove: a skill name; forget: a lesson or note id (or its "
                                             "start), or with --place an app and optionally its site")
    mem.add_argument("--place", action="store_true", help="forget everything about one app (and site)")
    mem.add_argument("--all", action="store_true", help="also show retired lessons and unverified ones it is not shown")
    mem.add_argument("--config", type=Path)
    return ap


def _settings(args, notes: list[str] | None = None) -> Settings:
    """The config file with Settings' models and roles applied (prefs.user_settings), then this run's flags. What
    loading said goes into `notes`, or to stderr."""
    s = _user_settings(args, notes)
    if getattr(args, "confirm", None) is not None:
        s.confirm = args.confirm
    if getattr(args, "max_steps", None) is not None:
        s.live_max_steps = args.max_steps
    if getattr(args, "no_learn", False) or getattr(args, "dry_run", False):
        s.learn = False  # a dry run never changes the screen, so its "lessons" would be wrong
    if getattr(args, "brain", None):
        s.brain = args.brain
    if getattr(args, "reactive_model", None):
        s.reactive_model = args.reactive_model
    if getattr(args, "model", None):
        s.profile(args.model)
        s.default_model = s.live_model = args.model
    s.validate()
    return s


def _user_settings(args, notes: list[str] | None = None) -> Settings:
    from wingman.prefs import user_settings

    s, _, said = user_settings(args.config)
    if notes is not None:
        notes += said
    else:
        for note in said:
            print(f"wingman: {note}", file=sys.stderr)
    return s


def _engine(s: Settings, args):
    """The live engine without the panel, for typed requests in this terminal."""
    from wingman.executor import DryRunExecutor
    from wingman.live.headless import HeadlessAgent
    from wingman.safety import ask_dialog

    return HeadlessAgent(s, model=getattr(args, "model", None), confirm=ask_dialog, log=print,
                         executor=DryRunExecutor(print) if args.dry_run else None, speak=args.say)


@contextlib.contextmanager
def term_as_interrupt():
    """SIGTERM ends `wingman run` / `wingman bench` the way Ctrl-C does (KeyboardInterrupt), so closing the agent still
    keeps what the task confirmed (HeadlessAgent.close flushes its learning). The old handler is put back after."""
    def interrupt(signum, frame):
        raise KeyboardInterrupt

    try:
        old = signal.signal(signal.SIGTERM, interrupt)
    except ValueError:  # not the main thread
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, old)


RESUME_HOURS = 12.0  # `wingman run resume`: a long task carried on in a terminal stops after this long at most


def cmd_run(args) -> int:
    """One request; the exit code says whether it was done (confirmed from the screen when a verifier is set).
    `wingman run resume` carries on with an unfinished long task (at most RESUME_HOURS)."""
    from wingman.live import instant
    from wingman.live.console import Console, read_lines
    from wingman.live.ongoing import load_state

    s = _settings(args)
    request = " ".join(args.goal)
    resuming = instant.normalize(request).lower() == "resume"
    saved = load_state(s.home)
    if resuming and saved is None:
        print("wingman: no unfinished long task to resume", file=sys.stderr)
        return 1
    if saved is not None and not resuming:
        print(f"wingman: an unfinished long task is saved ({saved.get('goal')}); `wingman run resume` carries on "
              "with it")
    agent = _engine(s, args)
    with term_as_interrupt():
        try:
            console = Console(agent, read_lines(lambda: input()), interactive=sys.stdin.isatty(),
                              **({"timeout": RESUME_HOURS * 3600} if resuming else {}))
            result = console.run_one(request)
        except KeyboardInterrupt:
            agent.session.stop_task()
            return 130
        finally:
            agent.close()
    if result.get("spend"):
        from wingman.live.spend import task_line

        print(task_line(result["spend"]))
    folder = getattr(agent.session, "run_dir", None)
    if not result.get("success") and folder is not None:
        print(f"run log: {folder}")
    if getattr(agent.session, "unanswered", False) is True:
        return 2  # it ended on a question nobody could answer: not a failure of the task
    return 0 if result.get("success") else 1


def cmd_live(args) -> int:
    """The menu-bar popover: talk or type, and it works while you watch."""
    from wingman.live.app import run_panel_app

    notes: list[str] = []
    s = _settings(args, notes)
    return run_panel_app(s, args.model, args.dry_run, args.confirm, say=args.say, notes=notes)


def cmd_doctor(args, probes=None) -> int:
    import json

    from wingman.config import DEFAULT_CONFIG_PATH
    from wingman.doctor import as_json, report, run_checks

    if getattr(args, "get_reactive_model", None):
        from wingman.doctor import get_reactive_model

        try:
            get_reactive_model(args.get_reactive_model)
        except Exception as e:  # noqa: BLE001 - said plainly
            print(f"wingman: could not download {args.get_reactive_model}: {e}", file=sys.stderr)
            return 1
        return 0
    if getattr(args, "ask_automation", False):  # he asked to be asked: macOS's question for each running browser
        from wingman.doctor import Probes

        probes = probes or Probes()
        host = probes.asked_for()
        if host:  # run from a terminal: the question, and the switch in Settings, are that app's, not Wingman's
            print(f"Wingman runs inside {host}, so macOS asks whether {host} (not Wingman) may control each browser; "
                  f"click OK, and look for {host} under System Settings ▸ Privacy & Security ▸ Automation.")
        found = probes.browser_automation(ask=True)
        for name, status in found:
            print(f"{name}: {status}")
        if not found:
            print("no browser is running: start the one Wingman should use, then run this again")
        return 0 if found and all(status == "allowed" for _, status in found) else 1
    path = args.config or DEFAULT_CONFIG_PATH
    notes: list[str] = []
    s = _user_settings(args, notes)
    for note in notes:
        if note not in s.load_notes:  # the config file's own notes are in the report
            print(f"wingman: {note}", file=sys.stderr)
    checks = run_checks(s, path, probes)
    print(json.dumps(as_json(checks), indent=1) if args.json else report(checks))
    if getattr(args, "models", False):
        print(models_report(s))
    return 0 if all(c.ok is not False for c in checks) else 1


def models_report(s: Settings, reachable=None) -> str:
    """Every model profile (* the default), what it is, and whether its provider answers. A cloud provider is
    contacted only for a profile a role uses: a saved but unassigned cloud model is listed without a connection, so
    the report never reaches a host he has not chosen to use."""
    if reachable is None:
        from wingman.models import check_reachable as reachable
    in_use = {getattr(s, k) for k in MODEL_SETTINGS if getattr(s, k)}
    lines = ["", "models"]
    for name, p in sorted(s.models.items()):
        mark = "*" if name == s.default_model else " "
        kind = "vision" if p.vision else "text-only"
        status = reachable(p) if p.local or name in in_use else "not checked (cloud, not used by a role)"
        lines.append(f"{mark} {name:<12} {p.provider:<9} {p.model:<22} {kind:<9}  {status}")
    return "\n".join(lines)


def cmd_memory(args) -> int:
    """One view of what it remembers; `show` a saved skill's steps or program; `forget` a lesson or note, or a whole
    place; `remove` a saved skill."""
    from wingman.lessons import LessonStore

    home = load_settings(args.config).home
    if args.op == "show" and args.what:
        from wingman.skills import SkillStore, skill_text

        skill = SkillStore(home).get(" ".join(args.what))
        if skill is None:
            print(f"wingman: no skill named {' '.join(args.what)!r} (see: wingman memory)", file=sys.stderr)
            return 1
        print(skill_text(skill))
        return 0
    if args.op == "remove":
        from wingman.skills import SkillStore

        if len(args.what) != 1:
            print("wingman: memory remove needs one skill name", file=sys.stderr)
            return 2
        if not SkillStore(home).delete(args.what[0]):
            print(f"wingman: no skill named {args.what[0]!r}", file=sys.stderr)
            return 1
        print(f"removed skill {args.what[0]}")
        return 0
    if args.op == "forget":
        if args.place:
            if not 1 <= len(args.what) <= 2:
                print("wingman: memory forget --place needs an app, and optionally its site", file=sys.stderr)
                return 2
            from wingman.settings_model import reset_place

            app, site = args.what[0], (args.what[1] if len(args.what) > 1 else "")
            print(f"forgot {reset_place(home, app, site)} entries for {app}" + (f" · {site}" if site else ""))
            return 0
        if len(args.what) != 1:
            print("wingman: memory forget needs one lesson or note id (see: wingman memory)", file=sys.stderr)
            return 2
        gone = LessonStore(home).forget(args.what[0])
        if gone is None:
            print(f"wingman: nothing with id {args.what[0]}", file=sys.stderr)
            return 1
        print(f"forgot {gone.id}: {gone.text}")
        return 0
    print(memory_report(home, args.all))
    return 0


def memory_report(home: Path, include_all: bool = False) -> str:
    """Lessons and notes by app and site, then saved skills, input methods per app, and the long-task notebook."""
    from wingman.lessons import LessonStore, format_summary, summary
    from wingman.memory import CapabilityStore
    from wingman.notebook import describe
    from wingman.skills import SkillStore

    store = LessonStore(home)
    groups = summary(home, include_all=include_all)
    shown = sum(len(site["lessons"]) for g in groups for site in g["sites"])
    hidden = 0 if include_all else len(store.all()) - shown
    parts = [format_summary(groups, store.path, include_all=include_all, hidden=hidden)]
    skills = SkillStore(home).all()
    lines = ["saved skills"] + [f"  {k.name:<28} {k.kind:<8} {k.app or 'any app':<16} {k.record()}"
                                + ("" if k.enabled else "  DISABLED")
                                + ("  (this exact request only)" if k.exact_only else "") for k in skills]
    if skills:
        lines.append("  (`wingman memory show NAME` prints a skill's steps or program)")
    parts.append("\n".join(lines) if skills else
                 "saved skills: none yet (learned in `wingman live` from tasks that worked)")
    caps = CapabilityStore(home).apps()
    lines = ["input methods, per app"]
    for bundle, entry in sorted(caps.items(), key=lambda kv: (kv[1].get("name") or kv[0]).lower()):
        works = sorted({f"{c['kind']}: {c['method']}" for c in entry.get("capabilities", []) if c.get("ok")})
        fails = sorted({f"{c['kind']}: {c['method']}" for c in entry.get("capabilities", []) if not c.get("ok")})
        said = entry.get("choices", {}) or {}
        told = [f"{what}: {'yes' if said[key] else 'no'}" for key, what in
                (("use_window", "may use its window"), ("cloud_view", "may send its windows to models off this Mac"))
                if isinstance(said.get(key), bool)]
        lines.append(f"  {entry.get('name') or bundle}: works: {', '.join(works) or '-'}"
                     + (f"; does nothing there: {', '.join(fails)}" if fails else "")
                     + (f"; you said: {', '.join(told)}" if told else ""))
    if caps:
        parts.append("\n".join(lines))
    notebook = describe(home)
    if notebook:
        parts.append(notebook)
    return "\n\n".join(parts)


def cmd_bench(args, make_agent=None, suite=None, log=print) -> int:
    import shutil
    import tempfile

    from wingman.bench.harness import (close_chrome_windows_with, compare, load_results, open_in_new_chrome_window,
                                       render_table, run_suite)
    from wingman.bench.tasks import TASKS, get_task

    # The config file alone, on purpose: a benchmark measures the configured models (and --model / --deliberate /
    # --coder), not whatever is chosen in Settings at the time, so results stay comparable between runs. Cursor use
    # "Never" from Settings still holds (load_settings reads it): it is a safety choice, not a model.
    s = load_settings(args.config)
    if getattr(args, "passes", None) is not None:
        print(pass_report(Path(args.passes) if args.passes else newest_run(s.home / "runs")))
        return 0
    results_path = args.results or s.home / "bench" / "results.jsonl"
    if args.table or args.compare:
        results = load_results(results_path)
        print(render_table(results) if args.table else compare(results, *args.compare))
        return 0
    for attr, role in (("model", "live_model"), ("deliberate", "deliberate_model"), ("coder", "coder_model")):
        if getattr(args, attr):
            s.profile(getattr(args, attr))
            setattr(s, role, getattr(args, attr))
    s.validate()
    task_ids = args.tasks or list(TASKS)
    for tid in task_ids:
        get_task(tid)
    label = args.label or f"{s.live_model}+{s.coder_model or s.deliberate_model}" + (" cold" if args.fresh else "")
    keep_root = Path(args.keep) if args.keep else s.home / "bench" / "runs" / time.strftime("%Y%m%d-%H%M%S")
    runs_by_request = _bench_runs(task_ids, args.repeats)
    kept_runs: list[Path] = []
    log("⚠️  bench: risky actions are allowed without asking (the task pages are local test pages)")

    cold_homes: list[Path] = []

    def new_home() -> Path:
        cold_homes.append(Path(tempfile.mkdtemp(prefix="wingman-cold-")))
        return cold_homes[-1]

    if make_agent is None:
        from wingman.live.headless import HeadlessAgent as make_agent
    agent = make_agent(s, home=new_home() if args.fresh else None, confirm=lambda description, reason: True, log=log)

    def run_request(request: str, timeout: float) -> dict:
        if args.fresh and agent.runs_done():
            agent.use_home(new_home())
        task_id, seed = runs_by_request.get(request, ("run", 0))
        keep = keep_root / f"{len(kept_runs) + 1:02d}-{task_id}-seed{seed}"
        kept_runs.append(keep)
        app = get_task(task_id).app if task_id in TASKS else "Google Chrome"  # Calculator, TextEdit, ...
        info = agent.run(request, timeout, app=app, keep=keep)  # the harness already scaled the timeout
        return {**info, "memory": "fresh" if args.fresh else "home", "kept": str(keep)}

    with term_as_interrupt():
        try:
            results = (suite or run_suite)(task_ids, run_request, open_url=open_in_new_chrome_window, label=label,
                                           repeats=args.repeats, results_path=results_path,
                                           close_page=close_chrome_windows_with, log=log,
                                           timeout_scale=args.timeout_scale,
                                           **({"stop": agent.stop} if hasattr(agent, "stop") else {}))
        finally:
            agent.close()  # a signal too: the task cut short keeps what it confirmed (HeadlessAgent.close)
            for home in cold_homes:
                shutil.rmtree(home, ignore_errors=True)
    print(render_table(results))
    print(f"runs kept in {keep_root}")
    return 0


def newest_run(runs: Path) -> Path:
    folders = sorted((p for p in runs.iterdir() if (p / "run.jsonl").is_file()), key=lambda p: p.name) \
        if runs.is_dir() else []
    if not folders:
        raise FileNotFoundError(f"no run logs in {runs}")
    return folders[-1]


PASS_COLUMNS = (("read", "read_s"), ("1st token", "first_token_s"), ("1st action", "first_action_s"),
                ("model", "model_s"), ("actions", "actions_s"), ("settle", "settle_s"), ("total", "total_s"))


def pass_report(run: Path) -> str:
    """Per pass of a run (its run.jsonl): where the seconds went and the tokens in and out, then the medians."""
    import json
    import statistics

    path = run / "run.jsonl" if run.is_dir() else run
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if '"event": "pass"' not in line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("event") == "pass":
            rows.append(record)
    head = "pass  " + "  ".join(f"{name:>10}" for name, _ in PASS_COLUMNS) + "   tokens in/out  actions"
    out = [str(path), head]
    for r in rows:
        t = r.get("timing") or {}
        cells = "  ".join(f"{t[key]:>10.2f}" if isinstance(t.get(key), (int, float)) else f"{'-':>10}"
                          for _, key in PASS_COLUMNS)
        tokens = f"{r.get('input_tokens') or '-':>6}/{r.get('output_tokens') or '-':<6}"
        out.append(f"{t.get('pass', '?'):>4}  {cells}   {tokens}  {r.get('executed', 0)}")
    if not rows:
        out.append("(no passes in this run)")
    else:
        med = []
        for _, key in PASS_COLUMNS:
            vals = [r["timing"][key] for r in rows if isinstance((r.get("timing") or {}).get(key), (int, float))]
            med.append(f"{statistics.median(vals):>10.2f}" if vals else f"{'-':>10}")
        out.append(f"{'med':>4}  " + "  ".join(med))
    return "\n".join(out)


def _bench_runs(task_ids: list[str], repeats: int, first_seed: int = 1) -> dict[str, tuple[str, int]]:
    """Request text -> (task id, seed), to name each run's folder (the harness hands over only the request)."""
    from wingman.bench.tasks import get_task

    out = {}
    for tid in task_ids:
        task = get_task(tid)
        for seed in range(first_seed, first_seed + repeats):
            params = {**task.params, "seed": str(seed)}
            expected = task.expected(seed) if task.expected else None
            out.setdefault(task.request_text(params, expected), (tid, seed))
    return out


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return {"live": cmd_live, "run": cmd_run, "doctor": cmd_doctor, "bench": cmd_bench,
                "memory": cmd_memory}[args.cmd](args)
    except (KeyError, ValueError, FileNotFoundError, RuntimeError) as e:
        print(f"wingman: {e}", file=sys.stderr)
        return 2
