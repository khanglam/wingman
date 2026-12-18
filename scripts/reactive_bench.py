"""The reactive model on the bench reaction page, end to end (`--brain fast`), through the background key lane.

    uv run python scripts/reactive_bench.py --brain holo|lfm|openai [--trials 20] [--overlap 1] [--gating]
        [--load35b]

It opens the page in a Chrome of its own (a separate --user-data-dir, never your Chrome or windows), launched in the
background and placed in a corner of a display so it keeps painting with little of it showing, runs one task in a
HeadlessAgent built with brain = "fast" (keys posted to that Chrome's process: your cursor is not touched), then
closes that Chrome (the process it started, checked by its profile folder) and prints one JSON line: the page's
own reaction times (p50/p90), false starts, misses, the time split, frames considered and answered, CPU and cost.
--load35b keeps the local Qwen4 35B generating meanwhile (reactive-model latency under GPU contention).

It shows a window on the real desktop (a corner of it stays on screen, above whatever is there): run it only when
the Mac's owner has agreed, ideally while he is away. It refuses to start while another test Chrome or bench run is
going, or while `wingman live` wrote to a run in the last two minutes (--force overrides).
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

PROFILE_MARK = "wingman-fast-bench-profile"
GOALS = {  # the wording each brain got right on captured frames of this page (docs/experiments.md)
    "g1": "Reaction test: press only when the big button is green (GO) or grey (Start); wait while it is red (Wait)",
    "g2": "Reaction test: press when the big button shows Start or GO; wait while it shows Wait",
}


def preflight() -> list[str]:
    """Other agents driving the desktop (test Chromes, bench servers) or a `wingman live` mid-task: reasons to wait."""
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    parents = dict(tuple(map(int, l.split())) for l in subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True,
                                                                       text=True).stdout.splitlines() if l.strip())
    mine, p = set(), os.getpid()
    while p > 1 and p not in mine:  # this run and the shells that started it
        mine.add(p)
        p = parents.get(p, 1)
    problems = []
    for line in out.splitlines():
        if "Google Chrome" in line and "--user-data-dir" in line and "--type=" not in line and "Glean" not in line:
            problems.append(f"another Chrome with its own profile is running: {line.strip()[:160]}")
        pid = line.split()[0] if line.split() else ""
        if ("wingman bench" in line or "reactive_bench" in line) and pid.isdigit() and int(pid) not in mine and "python" in line.split()[1]:
            problems.append(f"a bench run is going: {line.strip()[:120]}")
    runs = Path("~/.wingman/runs").expanduser()
    if any("wingman live" in l or "wingman.cli live" in l for l in out.splitlines()) and runs.is_dir():
        newest = max((p for p in runs.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, default=None)
        if newest is not None and time.time() - newest.stat().st_mtime < 120:
            problems.append(f"your wingman live wrote to a run {time.time() - newest.stat().st_mtime:.0f} s ago "
                            f"({newest.name}): it may be mid-task")
    return problems


def corner(width: int, height: int, show_w: int, show_h: int) -> tuple[int, int, str]:
    """Top-left for a window whose bottom-right `show_w` x `show_h` points stay on screen, in the bottom-right corner
    of the secondary display when there is one (else the main display)."""
    import Quartz

    ids = Quartz.CGGetActiveDisplayList(8, None, None)[1]
    main = Quartz.CGMainDisplayID()
    pick = next((d for d in ids if d != main), main)
    b = Quartz.CGDisplayBounds(pick)
    x = int(b.origin.x + b.size.width - show_w)
    y = int(b.origin.y + b.size.height - show_h)
    return x, y, "secondary" if pick != main else "main"


def chrome_pid(profile: Path, timeout: float = 15.0) -> int:
    deadline = time.time() + timeout
    while time.time() < deadline:
        out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
        for line in out.splitlines():
            if str(profile) in line and "--type=" not in line and "Google Chrome" in line:
                return int(line.split()[0])
        time.sleep(0.2)
    raise RuntimeError("the bench Chrome did not start")


def window_of(pid: int, title: str, timeout: float = 15.0):
    import Quartz

    deadline = time.time() + timeout
    while time.time() < deadline:
        for info in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or []:
            if info.get("kCGWindowOwnerPID") == pid and title in str(info.get("kCGWindowName") or ""):
                b = info["kCGWindowBounds"]
                return int(info["kCGWindowNumber"]), (b["X"], b["Y"], b["Width"], b["Height"])
        time.sleep(0.2)
    raise RuntimeError("the bench window did not appear")


def move_partly_off(pid: int, x: int, y: int) -> bool:
    """Move the bench window (Accessibility, no activation) so only its bottom-right corner stays on screen."""
    from ApplicationServices import (AXUIElementCopyAttributeValue, AXUIElementCreateApplication,
                                     AXUIElementSetAttributeValue, AXValueCreate, kAXValueCGPointType)
    import Quartz

    app = AXUIElementCreateApplication(pid)
    err, wins = AXUIElementCopyAttributeValue(app, "AXWindows", None)
    if err or not wins:
        return False
    point = AXValueCreate(kAXValueCGPointType, Quartz.CGPoint(x, y))
    return AXUIElementSetAttributeValue(wins[0], "AXPosition", point) == 0


def frontmost() -> tuple[str, int]:
    from AppKit import NSWorkspace

    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return str(app.localizedName()), int(app.processIdentifier())


def activate(pid: int) -> None:
    from AppKit import NSRunningApplication

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app is not None:
        app.activateWithOptions_(0)


class NoScreen:
    """The session's whole-screen stream is not used by the reactive model: nothing of the screen is captured."""

    last_change = 0.0

    def latest(self):
        return None

    def wait_settled(self, after, quiet=0.25, timeout=2.0):
        return True

    def stop(self):
        pass


def load_35b(stop: threading.Event, log: list) -> None:
    """Keep the local Qwen4 35B generating (streamed, long answers) until stopped."""
    import httpx

    while not stop.is_set():
        t = time.time()
        try:
            with httpx.stream("POST", "http://localhost:11434/api/generate", timeout=120, json={
                    "model": "qwen4:35b-a3b-q4_K_M", "prompt": "Write a long story about a lighthouse.",
                    "think": False, "options": {"num_predict": 400}}) as r:
                n = 0
                for line in r.iter_lines():
                    n += 1
                    if stop.is_set():
                        break
            log.append({"seconds": round(time.time() - t, 1), "chunks": n})
        except Exception as e:  # noqa: BLE001
            log.append({"error": str(e)[:100]})
            time.sleep(1)


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brain", default="holo")
    ap.add_argument("--trials", type=int, default=20)
    ap.add_argument("--overlap", type=int, default=1)
    ap.add_argument("--gating", action="store_true")
    ap.add_argument("--px", type=int, default=0, help="the cloud brain's crop size (default 128)")
    ap.add_argument("--fps", type=float, default=20.0)
    ap.add_argument("--max-hz", type=float, help="the request-rate cap for this run (default: the setting's)")
    ap.add_argument("--goal", default="g1", choices=sorted(GOALS))
    ap.add_argument("--soft", type=float, help="the soft spend target ($/h) for this run (default: the setting's)")
    ap.add_argument("--load35b", action="store_true")
    ap.add_argument("--timeout", type=float, default=180.0)
    ap.add_argument("--frames-to", type=Path, help="save a few frames the brain was shown here (evidence)")
    ap.add_argument("--out", type=Path, help="append the result line to this file")
    ap.add_argument("--force", action="store_true", help="run despite the preflight's warnings")
    args = ap.parse_args()

    problems = preflight()
    if problems and not args.force:
        print("not running:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2

    from wingman.bench.server import TaskServer
    from wingman.config import load_settings
    from wingman.live.headless import HeadlessAgent

    s = load_settings()
    s.brain, s.reactive_model, s.reactive_overlap, s.reactive_gating = "fast", args.brain, args.overlap, args.gating
    s.reactive_fps = args.fps
    if args.max_hz is not None:
        s.reactive_max_hz = args.max_hz
    if args.soft is not None:
        s.reactive_soft_per_hour = args.soft
    s.home = Path(tempfile.mkdtemp(prefix="wingman-fast-bench-home-"))  # nothing of his memory is read or written
    s.validate()
    server = TaskServer().start()
    run_id = f"fb{int(time.time())}"
    url = f"{server.base_url}/reaction.html?run={run_id}&task=reaction&seed=1&trials={args.trials}"
    profile = Path(tempfile.mkdtemp(prefix=PROFILE_MARK + "-"))
    W, H, SHOW_W, SHOW_H = 560, 470, 140, 110  # (--force-device-scale-factor made the window capture black)
    x, y, display = corner(W, H, SHOW_W, SHOW_H)
    front_before = frontmost()
    subprocess.run(["open", "-g", "-n", "-a", "Google Chrome", "--args", f"--user-data-dir={profile}",
                    "--no-first-run", "--no-default-browser-check", "--disable-sync", "--new-window",
                    f"--window-position={x},{y}", f"--window-size={W},{H}", url], check=True)
    pid = chrome_pid(profile)
    result: dict = {"max_hz": s.reactive_max_hz, "soft": s.reactive_soft_per_hour, "goal": args.goal, "brain": args.brain, "trials_asked": args.trials, "overlap": args.overlap, "gating": args.gating,
                    "fps": args.fps, "display": display}
    cpu0 = resource.getrusage(resource.RUSAGE_SELF)
    load_log: list = []
    stop_load = threading.Event()
    agent = None
    try:
        wid, bounds = window_of(pid, "Wingman bench")
        if frontmost()[1] == pid:  # launched in the background, but if it came forward, give the front back
            activate(front_before[1])
        if move_partly_off(pid, x, y):  # Chrome keeps a new window on screen; Accessibility can push it past the edge
            time.sleep(1.0)
            wid, bounds = window_of(pid, "Wingman bench")
        result["window"] = {"bounds": bounds, "launched_while_front": front_before[0],
                            "front_after": frontmost()[0]}
        from wingman.pixels import WindowPixels

        result["window"]["covered_at_start"] = WindowPixels(pid).fully_covered(wid, bounds)
        time.sleep(1.0)  # the page loads its scripts
        brain = None
        if args.brain == "openai":
            from wingman.live.reactive import OpenAIReactive

            brain = OpenAIReactive(s.reactive_key, overlap=args.overlap)
            if args.px:
                brain.px = args.px
        agent = HeadlessAgent(s, log=lambda line: print(line, file=sys.stderr, flush=True), screen=NoScreen(),
                              reactive=brain)
        engine = agent.session.engine
        agent.session.pin_target = pid
        reports = lambda: server.reports(run_id) if hasattr(server, "reports") else []  # noqa: E731
        engine.stop_when = lambda: "page done" if any(r.get("type") == "done" for r in reports()) else ""
        shown: list = []
        if args.frames_to:
            args.frames_to.mkdir(parents=True, exist_ok=True)
            decide = engine.reactive.decide

            def keep(obs):
                event = decide(obs)
                said = event.raw or (event.action.kind if event.action else event.kind)
                if obs.frame is not None and (len(shown) < 40 or said.strip().lower().startswith("press")):
                    shown.append((obs.frame.id, said))
                    obs.frame.image.save(args.frames_to / f"{args.brain}-{obs.frame.id:04d}-{said.strip()[:8]}.png")
                return event
            engine.reactive.decide = keep
        if args.load35b:
            threading.Thread(target=load_35b, args=(stop_load, load_log), daemon=True).start()
            time.sleep(3.0)
        t0_wall, t0_mono = time.time(), time.monotonic()
        started = time.monotonic()
        out = agent.run(GOALS[args.goal], timeout=args.timeout)
        wall = time.monotonic() - started
        cpu1 = resource.getrusage(resource.RUSAGE_SELF)
        result["cpu_percent"] = round(100 * ((cpu1.ru_utime - cpu0.ru_utime) + (cpu1.ru_stime - cpu0.ru_stime)) / wall, 1)
        result["seconds"] = round(wall, 1)
        result["timed_out"] = out.get("timed_out")
        reps = reports()
        trials = [r["payload"] for r in reps if r.get("type") == "trial"]
        rts = [t["rt_ms"] for t in trials]
        result["via"] = sorted({t.get("via") for t in trials})
        result["trials"] = len(trials)
        result["p50_ms"], result["p90_ms"] = pct(rts, 0.5), pct(rts, 0.9)
        result["best_ms"], result["worst_ms"] = (min(rts), max(rts)) if rts else (None, None)
        result["false_starts"] = sum(1 for r in reps if r.get("type") == "false_start")
        result["misses_over_1500ms"] = sum(1 for v in rts if v > 1500)
        # the time split for each press that ended a trial: page GO -> capture -> request -> first token -> action
        off = t0_wall - t0_mono
        gos = [r for r in reps if r.get("type") == "go"]
        trial_reps = [r for r in reps if r.get("type") == "trial"]
        acts = [t for t in engine.trace if t.get("action") == "key" and t.get("acted") and not t.get("dropped")]
        split = []
        for go, tr in zip(gos, trial_reps):
            go_w, tr_w = go["wall"] / 1000, tr["wall"] / 1000
            act = next((a for a in acts if go_w <= a["acted"] + off <= tr_w + 0.05), None)
            if act is None:
                continue
            split.append({"go_to_capture": (act["captured"] + off - go_w) * 1000,
                          "capture_to_send": (act["sent"] - act["captured"]) * 1000,
                          "send_to_first_token": ((act["first_token"] or act["decided"]) - act["sent"]) * 1000,
                          "first_token_to_decided": (act["decided"] - (act["first_token"] or act["decided"])) * 1000,
                          "decided_to_key": (act.get("acting", act["acted"]) - act["decided"]) * 1000,
                          "key_to_page": (tr_w - act.get("acting", act["acted"]) - off) * 1000,
                          "page_rt": tr["payload"]["rt_ms"]})
        result["split_p50"] = {k: pct([d[k] for d in split], 0.5) for k in (split[0] if split else {})}
        end = next((r for r in reversed(engine_records(agent)) if r.get("stage") == "end"), {})
        for k in ("frames", "frames_changed", "asked", "answered", "frames_per_s", "answered_per_s", "dropped_stale", "dropped", "max_age",
                  "errors", "latency_p50", "latency_p90", "cost", "calls", "tokens_in", "tokens_out"):
            if k in end:
                result[k] = end[k]
        # presses (and clicks) decided but not made, by reason, over every run of the task: a dropped press next
        # to a false start says the press was decided early, not that the page was wrong
        result["dropped_actions"] = {k: dict(v) for k, v in engine.drop_counts.items()}
        result["dropped_presses"] = sum(engine.drop_counts.get("key", {}).values())
        lat = sorted(((t["decided"] - t["sent"]) * 1000) for t in engine.trace if t.get("decided") and t.get("sent"))
        result["decision_p50"], result["decision_p95"] = pct(lat, 0.5), pct(lat, 0.95)
        if args.brain == "openai":
            spent = engine.spend.total
            result["cost_total"] = round(spent, 5)
            result["cost_per_trial"] = round(spent / max(1, len(trials)), 6)
            result["cost_per_hour_at_this_rate"] = round(spent / wall * 3600, 3)
            result["warm_seconds"] = getattr(engine.reactive, "warm_seconds", None)
        if args.frames_to:
            result["frames_saved"] = len(shown)
            result["false_start_reports"] = [r.get("wall") for r in reps if r.get("type") == "false_start"]
            result["presses"] = [{"frame": t["frame"], "wall": round(t["acting"] + off, 3) if t.get("acting") else None,
                                  "captured_wall": t.get("wall")} for t in acts]
        if args.load35b:
            result["load35b"] = load_log[-3:]
    finally:
        stop_load.set()
        if agent is not None:
            agent.close()
        out = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
        if str(profile) in out:  # only the Chrome this script started, recognised by its own profile folder
            os.kill(pid, 15)
            for _ in range(50):
                if not subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode == 0:
                    break
                time.sleep(0.1)
        result["closed"] = subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode != 0
        server.stop()
        shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(s.home, ignore_errors=True)
    line = json.dumps(result)
    print(line)
    if args.out:
        with args.out.open("a") as f:
            f.write(line + "\n")
    return 0


def engine_records(agent) -> list:
    folder = getattr(agent.session, "run_dir", None)
    if folder is None or not (folder / "run.jsonl").exists():
        return []
    return [json.loads(l) for l in (folder / "run.jsonl").read_text().splitlines() if l.strip()]


if __name__ == "__main__":
    sys.exit(main())
