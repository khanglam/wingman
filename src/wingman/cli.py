"""wingman run "goal" | chat | live | resume | skills | practice | apps | lessons | notebook | watch | bench | doctor |
models"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from wingman.config import CONFIRM_MODES, Settings, load_settings


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-m", "--model", help="model profile to use (see: wingman models)")
    p.add_argument("--config", type=Path, help="TOML config file (default ~/.config/wingman/config.toml)")
    p.add_argument("--max-steps", type=int, help="passes per request (default: unlimited, it stops when stuck)")
    p.add_argument("--confirm", choices=CONFIRM_MODES, help="which actions need your OK (default: risky)")
    p.add_argument("--dry-run", action="store_true", help="decide but don't act: print what it would do")
    p.add_argument("--no-learn", action="store_true", help="don't read or write lessons")
    p.add_argument("--say", action="store_true", help="speak short replies aloud (questions, done, stuck, alerts)")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="wingman", description="A local, model-agnostic computer-use agent for macOS.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="do one request and exit (type to correct it while it works)")
    run.add_argument("goal", nargs="+")
    _common(run)
    chat = sub.add_parser("chat", help="type requests one after another; /model to switch the brain")
    _common(chat)
    live = sub.add_parser("live", help="Skydive-style live session: talk (or type) and it works while you watch")
    _common(live)
    live.add_argument("--terminal", action="store_true", help="no panel: type in this terminal, hold the talk key "
                                                              "(right ⌥) to speak")
    live.add_argument("--ui", choices=["popover", "pill"], help="the menu-bar popover (default) or the slim pill")
    doc = sub.add_parser("doctor", help="is Wingman ready? permissions, models per role, memory, home, config")
    doc.add_argument("--config", type=Path)
    doc.add_argument("--json", action="store_true", help="print the checks as JSON")
    mod = sub.add_parser("models", help="list model profiles and whether each is reachable")
    mod.add_argument("--config", type=Path)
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
    bench.add_argument("--results", type=Path, help="results file (default ~/.wingman/bench/results.jsonl)")
    bench.add_argument("--keep", type=Path, help="folder for each run's log, run log and routine attempts "
                                                 "(default: ~/.wingman/bench/runs/<date-time>/, kept with --fresh too)")
    bench.add_argument("--config", type=Path)
    watch = sub.add_parser("watch", help="your watchers ('tell me when ...'); `watch rm ID`, `watch on|off ID`")
    watch.add_argument("op", nargs="?", choices=["list", "rm", "on", "off"], default="list")
    watch.add_argument("id", nargs="?")
    watch.add_argument("--config", type=Path)
    les = sub.add_parser("lessons", help="what it has learned, by app and site: each lesson, how often confirmed, "
                                         "when last used; lessons you told it are marked")
    les.add_argument("--all", action="store_true", help="include retired lessons and unverified ones it is not shown")
    les.add_argument("--forget", metavar="ID", help="delete one lesson (its id, or the start of it)")
    les.add_argument("--path", action="store_true", help="print where lessons are stored")
    les.add_argument("--config", type=Path)
    nb = sub.add_parser("notebook", help="what it knows per place (lessons and notes), the strategy pages, and the "
                                         "numbers an unfinished long task tracks; --reset APP [SITE] forgets a place")
    nb.add_argument("--reset", nargs="+", metavar="APP_OR_SITE", help="forget one place: the app, and its site")
    nb.add_argument("--config", type=Path)
    res = sub.add_parser("resume", help="carry on with a long task that was interrupted (a crash, a restart, quitting)")
    _common(res)
    res.add_argument("--hours", type=float, default=12.0, help="stop after this long at most (default 12)")
    apps = sub.add_parser("apps", help="what Wingman knows per app: input methods that work, lessons, skills")
    apps.add_argument("--config", type=Path)
    sk = sub.add_parser("skills", help="list learned skills; `skills show NAME` prints one, `skills rm NAME` deletes "
                                       "it, `skills rollback NAME` undoes its last repair")
    sk.add_argument("op", nargs="?", choices=["list", "show", "rm", "rollback"], default="list")
    sk.add_argument("name", nargs="?")
    sk.add_argument("--config", type=Path)
    pr = sub.add_parser("practice", help="let a saved routine get better against its own score (w.score): each "
                                         "round the coder changes one thing, and a version is kept only if it "
                                         "scores higher")
    pr.add_argument("skill")
    pr.add_argument("--rounds", type=int, default=5, help="rounds at most (it stops after 2 without a better version)")
    pr.add_argument("--request", help="what each run is checked against (default: the request it was learned from)")
    pr.add_argument("--confirm-runs", type=int, help="runs of each version per round, compared on average (default: "
                                                    "the practice_confirm_runs setting, 2)")
    pr.add_argument("--margin", type=float, help="how much higher a new version must score (default: the "
                                                 "practice_margin setting, 0)")
    pr.add_argument("--timeout", type=float, default=900.0, help="seconds per run before it is stopped")
    pr.add_argument("--coder", help="coder model profile for this run")
    pr.add_argument("--config", type=Path)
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


def cmd_run(args) -> int:
    """One request; the exit code says whether it was done (confirmed from the screen when a verifier is set)."""
    from wingman.live.console import Console, read_lines

    s = _settings(args)
    agent = _engine(s, args)
    try:
        result = Console(agent, read_lines(lambda: input())).run_one(" ".join(args.goal))
    except KeyboardInterrupt:
        agent.session.stop_task()
        return 130
    finally:
        agent.close()
    folder = getattr(agent.session, "run_dir", None)
    if not result.get("success") and folder is not None:
        print(f"run log: {folder}")
    return 0 if result.get("success") else 1


def cmd_chat(args) -> int:
    from wingman.live.console import Console, read_lines

    s = _settings(args)
    agent = _engine(s, args)
    try:
        return Console(agent, read_lines(lambda: input("\nwingman> "))).chat()
    except KeyboardInterrupt:
        print()
        return 0
    finally:
        agent.close()


def cmd_live(args) -> int:
    import threading
    import time

    from wingman.author import checker_clients, deep_coder_client, role_clients
    from wingman.control import Control
    from wingman.etiquette import ForegroundPolicy, UncoverPolicy, mac_executor
    from wingman.executor import DryRunExecutor
    from wingman.live.brains import make_brain
    from wingman.live.headless import first_frame_problem
    from wingman.live.protocol import reactive_profile
    from wingman.live.ptt import PushToTalk
    from wingman.live.speech import Speaker
    from wingman.live.watching import start_watching
    from wingman.watchers import WatcherStore
    from wingman.live.screen_stream import ScreenStream
    from wingman.live.session import LiveSession
    from wingman.memory import CapabilityStore, Memory
    from wingman.perception import MacObserver, MacWindows, host_app_pid
    from wingman.runner import ActionRunner
    from wingman.safety import ask_dialog
    from wingman.skills import SkillStore
    from wingman.world import WindowPixelSource

    notes: list[str] = []
    s = _settings(args, notes if not args.terminal else None)
    if not args.terminal:
        from wingman.live.app import run_panel_app

        return run_panel_app(s, args.model, args.dry_run, args.confirm, say=args.say, ui_choice=args.ui,
                             notes=notes)
    profile = s.profile(args.model or s.live_model)
    brain = make_brain(reactive_profile(profile, s.live_max_tokens))
    if hasattr(brain, "load"):
        brain.load()

    control = Control(moves_pause=False)
    if not control.start():
        print("⚠️  Input watcher is off (grant Input Monitoring): double-Esc and takeover-pause won't work.")
    foreground = ForegroundPolicy(control)
    executor = DryRunExecutor() if args.dry_run else mac_executor(control, foreground)
    confirm = control.confirm_via(ask_dialog)
    runner = ActionRunner(executor, confirm, s.confirm, host_app_pid(), capabilities=CapabilityStore(s.home))
    uncover = UncoverPolicy(s.uncover_target, ask=confirm, foreground=foreground)
    screen = ScreenStream(fps=s.live_fps).start()
    problem = first_frame_problem(screen)
    if problem:
        print(f"wingman: {problem}", file=sys.stderr)
        return 2
    speaker = Speaker(args.say or s.speak)
    watch_store = WatcherStore(s.home)

    deliberate, coder = role_clients(s)
    triager, verifier = checker_clients(s)
    session = LiveSession(s, brain, screen, MacObserver(s.screenshot_width, s.max_elements), runner, control,
                          say=speaker, skills=SkillStore(s.home), memory=Memory(s.home),
                          deliberate=deliberate, coder=coder, coder_deep=deep_coder_client(s), foreground=foreground,
                          uncover=uncover, pixels=WindowPixelSource(), triager=triager, verifier=verifier,
                          watchers=watch_store, windows=MacWindows())
    watching = start_watching(session, watch_store, speak=speaker)
    if not brain.hears_audio:  # speech to text, as in the panel, so every brain can be talked to
        from wingman.live.ears import Ears

        session.ears = Ears(s.voice_model, print)
        session.ears.load_in_background()
    ptt = PushToTalk(session.on_speech_start, session.on_speech_partial, session.on_speech_end)
    control.on_talk_key = lambda down: ptt.press() if down else ptt.release()

    stop = threading.Event()

    def read_keyboard() -> None:
        while not stop.is_set():
            try:
                line = input()
            except EOFError:
                return  # no keyboard (e.g. stdin closed): keep running on voice; Ctrl+C still quits
            if line.strip() in ("/quit", "/q", "/exit"):
                stop.set()
            elif line.strip():
                session.submit_text(line.strip())
            else:
                session.resume()

    threading.Thread(target=read_keyboard, name="wingman-keyboard", daemon=True).start()
    hearing = "hold right ⌥ to talk, or type"
    print(f"Wingman live · brain: {profile.name} ({profile.model}) · {hearing} · Esc Esc stops a task · "
          f"move the mouse to take over, Enter to resume · /quit")
    try:
        session.run_forever(stop)
    except KeyboardInterrupt:
        print()
    finally:
        runner.release_keys()
        watching.stop(timeout=1.0)
        screen.stop()
        control.stop()
    return 0


def cmd_doctor(args, probes=None) -> int:
    import json

    from wingman.config import DEFAULT_CONFIG_PATH
    from wingman.doctor import as_json, report, run_checks

    path = args.config or DEFAULT_CONFIG_PATH
    checks = run_checks(_user_settings(args), path, probes)
    print(json.dumps(as_json(checks), indent=1) if args.json else report(checks))
    return 0 if all(c.ok is not False for c in checks) else 1


def cmd_models(args) -> int:
    from wingman.models import check_reachable

    s = _user_settings(args)
    for name, p in sorted(s.models.items()):
        mark = "*" if name == s.default_model else " "
        kind = "vision" if p.vision else "text-only"
        print(f"{mark} {name:<12} {p.provider:<9} {p.model:<22} {kind:<9}  {check_reachable(p)}")
    return 0


def cmd_skills(args) -> int:
    from wingman.author import describe_step
    from wingman.skills import SkillStore, score_history, version_history

    store = SkillStore(load_settings(args.config).home)
    if args.op in ("show", "rm", "rollback") and not args.name:
        print(f"wingman: skills {args.op} needs a skill name", file=sys.stderr)
        return 2
    if args.op == "rollback":
        skill = store.rollback(args.name)
        if skill is None:
            print(f"wingman: no earlier version of {args.name!r} to go back to", file=sys.stderr)
            return 1
        print(f"{skill.name} is back to its previous code (now v{skill.version}, {len(skill.history)} older kept)")
        return 0
    if args.op == "rm":
        if not store.delete(args.name):
            print(f"wingman: no skill named {args.name!r}", file=sys.stderr)
            return 1
        print(f"deleted {args.name}")
        return 0
    if args.op == "show":
        skill = store.get(args.name)
        if skill is None:
            print(f"wingman: no skill named {args.name!r}", file=sys.stderr)
            return 1
        print(f"{skill.signature()}  [{skill.kind}, {skill.app or 'any app'}, v{skill.version}, {skill.record()}"
              f"{'' if skill.enabled else ', disabled'}]")
        print(f"learned from: {skill.request}")
        if skill.description and skill.description != skill.request:
            print(f"does: {skill.description}")
        if skill.exact_only:
            print("replays only for that exact request (its values are fixed)")
        print(f"runs: {skill.runs}, worked: {skill.successes}, failures in a row: {skill.fail_streak}"
              + (f", ~{skill.total_seconds / skill.runs:.0f} s a run" if skill.runs else ""))
        if skill.kind == "routine":
            print("versions (newest first):")
            for line in version_history(skill):
                print(f"   {line}")
        for i, step in enumerate(skill.steps, start=1):
            print(f"{i:>3}. {describe_step(step)}")
        if skill.memory:
            print(f"memory: {skill.memory}")
        if skill.scores:
            print("scores (oldest first):")
            for line in score_history(skill):
                print(f"   {line}")
        if skill.kind == "routine":
            print(f"code (v{skill.version}):")
            print(skill.code.rstrip())
        if skill.history:
            print(f"`wingman skills rollback {skill.name}` goes back to v{skill.history[-1].get('version')}")
        return 0
    skills = store.all()
    if not skills:
        print("no skills yet: they are learned in `wingman live` from tasks that worked")
    for skill in skills:
        params = ", ".join(f"{k}={v!r}" for k, v in skill.params.items())
        state = ("" if skill.enabled else "  DISABLED") + ("  (this exact request only)" if skill.exact_only else "")
        print(f"{skill.name:<28} {skill.kind:<8} {skill.app or 'any app':<16} {skill.record():<20} {params}{state}")
    return 0


def cmd_practice(args, make_agent=None, log=print) -> int:
    from wingman.memory import RunLog
    from wingman.practice import practice
    from wingman.runs import run_dir
    from wingman.skills import SkillStore, score_history

    s = _user_settings(args)
    if args.coder:
        s.profile(args.coder)
        s.coder_model = args.coder
    s.validate()
    store = SkillStore(s.home)
    skill = store.get(args.skill)
    if skill is None:
        print(f"wingman: no skill named {args.skill!r}", file=sys.stderr)
        return 1
    if skill.kind != "routine":
        print(f"wingman: {skill.name} is a {skill.kind}; only routines can practise", file=sys.stderr)
        return 2
    confirm = None
    if make_agent is None:
        from wingman.live.headless import HeadlessAgent as make_agent
        from wingman.safety import ask_dialog as confirm
    agent = make_agent(s, confirm=confirm, log=log, watch=False)
    coder = agent.session.skills.coder
    if coder is None:
        agent.close()
        print("wingman: practice needs a coder model (coder_model or deliberate_model)", file=sys.stderr)
        return 2
    folder = run_dir(s.home / "runs", f"practice {skill.name}", max(s.keep_runs, 1))
    run_log = RunLog(folder / "run.jsonl")
    agent.session.run_log, agent.session.pinned_log = run_log, True  # the runs' verdicts go to the same log
    if skill.app:
        log(f"🏋️  practising {skill.name} in {skill.app}: bring it to the front with the page where it starts")
    try:
        result = practice(store, skill.name,
                          lambda version: agent.trial(version, args.request or "", args.timeout, skill.app or None),
                          coder, rounds=args.rounds, request=args.request or "",
                          confirm_runs=s.practice_confirm_runs if args.confirm_runs is None else args.confirm_runs,
                          margin=s.practice_margin if args.margin is None else args.margin, log=log,
                          deep=getattr(agent.session.skills, "coder_deep", None), deep_after=s.coder_deep_after,
                          record=run_log.write)
    except KeyboardInterrupt:
        agent.session.stop_task()
        return 130
    finally:
        agent.close()
    after = store.get(skill.name) or skill
    log(f"🏁 {result.ended}: {after.name} is at v{after.version} (it started at v{result.start_version})")
    for line in score_history(after):
        log(f"   {line}")
    log(f"candidates and their scores: {run_log.path}")
    return 0


# Tasks the engine cannot do yet; they run only when named.
BENCH_UNSUPPORTED: dict[str, str] = {}


def cmd_watch(args) -> int:
    from wingman.watchers import WatcherStore

    store = WatcherStore(load_settings(args.config).home)
    if args.op != "list":
        if not args.id:
            print(f"wingman: watch {args.op} needs a watcher id (see: wingman watch)", file=sys.stderr)
            return 2
        done = store.delete(args.id) if args.op == "rm" else store.set_enabled(args.id, args.op == "on")
        if not done:
            print(f"wingman: no watcher {args.id!r}", file=sys.stderr)
            return 1
        print({"rm": f"deleted {args.id}", "on": f"{args.id} is on", "off": f"{args.id} is off"}[args.op])
        return 0
    watchers = store.all()
    if not watchers:
        print("no watchers: ask in `wingman live`, e.g. \"tell me when the download finishes\"")
    for w in watchers:
        print(w.summary())
        if w.last_error:
            print(f"   last error: {w.last_error}")
        if w.last_fired:
            print(f"   fired {w.fire_count}× · last: {w.last_detail}")
    return 0


def cmd_lessons(args) -> int:
    from wingman.lessons import LessonStore, format_summary, summary

    s = load_settings(args.config)
    store = LessonStore(s.home)
    if args.path:
        print(store.path)
        return 0
    if args.forget:
        gone = store.forget(args.forget)
        if gone is None:
            print(f"wingman: no lesson with id {args.forget}", file=sys.stderr)
            return 1
        print(f"forgot {gone.id}: {gone.text}")
        return 0
    groups = summary(s.home, include_all=args.all)
    shown = sum(len(site["lessons"]) for g in groups for site in g["sites"])
    hidden = 0 if args.all else len(store.all()) - shown
    print(format_summary(groups, store.path, include_all=args.all, hidden=hidden))
    return 0


def cmd_notebook(args) -> int:
    from wingman.notebook import describe
    from wingman.settings_model import reset_place

    s = load_settings(args.config)
    if args.reset:
        app, site = args.reset[0], (args.reset[1] if len(args.reset) > 1 else "")
        print(f"forgot {reset_place(s.home, app, site)} entries for {app}" + (f" · {site}" if site else ""))
        return 0
    print(describe(s.home))
    return 0


def cmd_resume(args) -> int:
    """The long task saved in <home>/ongoing.json, carried on in this terminal until it ends or you stop it."""
    from wingman.live.ongoing import load_state

    s = _settings(args)
    state = load_state(s.home)
    if state is None:
        print("wingman: no unfinished long task to resume", file=sys.stderr)
        return 1
    agent = _engine(s, args)
    print(f"resuming: {state.get('goal')} ({float(state.get('active_s') or 0) / 60:.0f} min done so far)")
    try:
        result = agent.run("resume", timeout=args.hours * 3600)
    except KeyboardInterrupt:
        agent.session.stop_task()
        return 130
    finally:
        agent.close()
    return 0 if result.get("success") else 1


def cmd_apps(args) -> int:
    from wingman.memory import CapabilityStore, Memory
    from wingman.skills import SkillStore

    s = load_settings(args.config)
    caps = CapabilityStore(s.home).apps()
    lessons = Memory(s.home).lessons()
    skills = SkillStore(s.home).all()
    names = {entry.get("name") or bundle: bundle for bundle, entry in caps.items()}
    names.update({l.app: names.get(l.app, "") for l in lessons if l.app not in names and l.app != "*"})
    names.update({k.app: names.get(k.app, "") for k in skills if k.app and k.app not in names})
    if not names:
        print("nothing learned yet: it is learned in `wingman live` as it works in each app")
        return 0
    for name in sorted(names, key=str.lower):
        bundle = names[name]
        entry = caps.get(bundle, {})
        works = sorted({f"{c['kind']}: {c['method']}" for c in entry.get("capabilities", []) if c.get("ok")})
        fails = sorted({f"{c['kind']}: {c['method']}" for c in entry.get("capabilities", []) if not c.get("ok")})
        n_lessons = sum(1 for l in lessons if l.app.lower() == name.lower())
        n_skills = sum(1 for k in skills if k.app.lower() == name.lower())
        print(f"{name}" + (f"  ({bundle})" if bundle and bundle != name else ""))
        print(f"   works: {', '.join(works) or '-'}")
        if fails:
            print(f"   does nothing there: {', '.join(fails)}")
        print(f"   {n_lessons} lesson(s), {n_skills} skill(s)")
    return 0


def cmd_bench(args, make_agent=None, suite=None, log=print) -> int:
    import shutil
    import tempfile

    from wingman.bench.harness import (close_chrome_windows_with, compare, load_results, open_in_new_chrome_window,
                                       render_table, run_suite)
    from wingman.bench.tasks import TASKS, get_task

    # The config file alone, on purpose: a benchmark measures the configured models (and --model / --deliberate /
    # --coder), not whatever is chosen in Settings at the time, so results stay comparable between runs.
    s = load_settings(args.config)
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
    task_ids = args.tasks or [t for t in TASKS if t not in BENCH_UNSUPPORTED]
    for tid in task_ids:
        get_task(tid)
        if tid in BENCH_UNSUPPORTED:
            log(f"⚠️  {tid}: the engine cannot do this yet ({BENCH_UNSUPPORTED[tid]})")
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
    agent = make_agent(s, home=new_home() if args.fresh else None, confirm=lambda description, reason: True, log=log,
                       watch=False)  # your own watchers stay out of benchmark runs

    def run_request(request: str, timeout: float) -> dict:
        if args.fresh and agent.runs_done():
            agent.use_home(new_home())
        task_id, seed = runs_by_request.get(request, ("run", 0))
        keep = keep_root / f"{len(kept_runs) + 1:02d}-{task_id}-seed{seed}"
        kept_runs.append(keep)
        app = get_task(task_id).app if task_id in TASKS else "Google Chrome"  # Calculator, TextEdit, ...
        info = agent.run(request, timeout, app=app, keep=keep)  # the harness already scaled the timeout
        return {**info, "memory": "fresh" if args.fresh else "home", "kept": str(keep)}

    try:
        results = (suite or run_suite)(task_ids, run_request, open_url=open_in_new_chrome_window, label=label,
                                       repeats=args.repeats, results_path=results_path,
                                       close_page=close_chrome_windows_with, log=log, timeout_scale=args.timeout_scale)
    finally:
        agent.close()
        for home in cold_homes:
            shutil.rmtree(home, ignore_errors=True)
    print(render_table(results))
    print(f"runs kept in {keep_root}")
    return 0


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
        return {"run": cmd_run, "chat": cmd_chat, "live": cmd_live, "doctor": cmd_doctor,
                "models": cmd_models, "skills": cmd_skills, "apps": cmd_apps, "lessons": cmd_lessons,
                "notebook": cmd_notebook, "resume": cmd_resume,
                "watch": cmd_watch,
                "bench": cmd_bench, "practice": cmd_practice}[args.cmd](args)
    except (KeyError, ValueError, FileNotFoundError, RuntimeError) as e:
        print(f"wingman: {e}", file=sys.stderr)
        return 2
