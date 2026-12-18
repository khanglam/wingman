"""UAT round 1 harness: `wingman run` as the CLI does it (same settings loading, same HeadlessAgent, typed lines as
corrections), with three differences the round's rules need, none of them in src/:

1. The runner is put in Background mode (cursor use "Never"). `wingman run` never applies prefs.cursor: its
   ActionRunner stays in its default "drive" mode, so the real cursor/keyboard fallback is on there.
2. The tester's confirm callback (confirm mode "all") approves every action except: open_url (macOS `open <url>`
   goes to the default Chrome instance, the owner's), open_app for a browser, and any action whose target is one of
   the owner's apps/windows that were open before the round. Each denial is logged with SAFETY-DENY or URL-DENY.
3. The chosen window is brought to the front first (the engine targets the frontmost app when a request arrives).
4. Unless --no-spin: the request runs on a worker thread while the main thread spins the AppKit main run loop, as
   the live panel's process does. Without it (as in `wingman run`), NSWorkspace.runningApplications never refreshes,
   so an app launched during the task is never found (perception.pid_for_app) and the target never moves to it.

usage: uv run python uat_run.py --front-pid PID [--inject SECS:TEXT ...] [--brain fast] REQUEST
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

OWNER_PIDS: set[int] = set()        # owner's apps that must never be a target (filled from --owner-pid)
GUARDED: dict[int, set[str]] = {}   # owner's app pid -> his window titles: actions only when another window is front


def front(pid: int) -> None:
    subprocess.run(["osascript", "-e", f'tell application "System Events" to set frontmost of (first process whose '
                    f'unix id is {pid}) to true'], capture_output=True, timeout=10)
    time.sleep(1.0)


def focused_title(pid: int) -> str:
    out = subprocess.run(["osascript", "-e", f'tell application "System Events" to get value of attribute "AXTitle" '
                          f'of (value of attribute "AXFocusedWindow" of (first process whose unix id is {pid}))'],
                         capture_output=True, text=True, timeout=10)
    return out.stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("request", nargs="+")
    ap.add_argument("--front-pid", type=int, required=True)
    ap.add_argument("--owner-pid", type=int, action="append", default=[])
    ap.add_argument("--guard", action="append", default=[], help="PID:TITLE of an owner's window to keep out of")
    ap.add_argument("--inject", action="append", default=[], help="SECONDS:TEXT typed as a correction")
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--brain", choices=("step", "fast"))
    ap.add_argument("--reactive-model")
    ap.add_argument("--no-spin", action="store_true")
    ap.add_argument("--after", help="typed after the task ends, in the same session (scenario 8's \"try again\")")
    a = ap.parse_args()
    OWNER_PIDS.update(a.owner_pid)
    for g in a.guard:
        pid, title = g.split(":", 1)
        GUARDED.setdefault(int(pid), set()).add(title)
    request = " ".join(a.request)

    from wingman import cli
    from wingman.live.headless import HeadlessAgent

    args = SimpleNamespace(config=None, confirm="all", max_steps=None, no_learn=False, dry_run=False, brain=a.brain,
                           reactive_model=a.reactive_model, model=None, say=False)
    s = cli._settings(args)
    box: dict = {}

    def confirm(description: str, reason: str) -> bool:
        sess = box.get("agent").session if box.get("agent") else None
        pid = getattr(sess, "target_pid", None)
        d = description.strip()
        if d.startswith("open ") and not d.startswith("open app "):
            print(f"URL-DENY: {d} (would go to the default Chrome instance, the owner's)", flush=True)
            return False
        if d.lower().startswith(("open app google chrome", "open app chrome", "open app safari")):
            print(f"URL-DENY: {d} (a browser app by name could be the owner's)", flush=True)
            return False
        if pid in OWNER_PIDS:
            print(f"SAFETY-DENY: {d} (target pid {pid} is an owner's app)", flush=True)
            return False
        if pid in GUARDED and not d.lower().startswith(("press cmd+n", "open app")):
            title = focused_title(pid)
            if title in GUARDED[pid] or not title:
                print(f"SAFETY-DENY: {d} (target pid {pid}, focused window {title!r} is the owner's)", flush=True)
                return False
        return True

    t0 = time.time()
    agent = HeadlessAgent(s, confirm=confirm, log=lambda line: print(line, flush=True))
    box["agent"] = agent
    agent.session.runner.mode = "background"
    print(f"UAT: runner mode {agent.session.runner.mode}; reactive_real_cursor {s.reactive_real_cursor}; "
          f"advisor {s.advisor_model!r}; brain {s.brain}; startup {time.time() - t0:.1f}s", flush=True)
    front(a.front_pid)
    submitted = time.time()
    print(f"UAT: submitted at {submitted:.3f}", flush=True)

    def injector(secs: float, text: str) -> None:
        time.sleep(secs)
        print(f"UAT: typing {text!r} at +{time.time() - submitted:.1f}s", flush=True)
        agent.session.submit_text(text)

    for spec in a.inject:
        secs, text = spec.split(":", 1)
        threading.Thread(target=injector, args=(float(secs), text), daemon=True).start()
    def body() -> dict:
        result = agent.run(request, a.timeout)
        if a.after:
            print("UAT-RESULT-1 " + json.dumps(result), flush=True)
            sess, driver = agent.session, agent.session.skills
            time.sleep(3.0)
            before = driver.finished
            print(f"UAT: typing {a.after!r} at +{time.time() - submitted:.1f}s", flush=True)
            sess.submit_text(a.after)
            deadline = time.time() + a.timeout
            while driver.finished <= before and time.time() < deadline:
                time.sleep(0.2)
            if driver.finished <= before:
                print("UAT: second part not finished in time; stopping", flush=True)
                sess.stop_task()
                time.sleep(5)
            result = {**(driver.last_score or {}), "second_timed_out": driver.finished <= before}
        return result

    try:
        if a.no_spin:
            result = body()
        else:
            from AppKit import NSDate, NSRunLoop
            out: dict = {}
            worker = threading.Thread(target=lambda: out.update(body()), daemon=True)
            worker.start()
            while worker.is_alive():
                NSRunLoop.mainRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.1))
            result = out
    finally:
        agent.close()
    result["wall_s"] = round(time.time() - submitted, 2)
    result["run_dir"] = str(getattr(agent.session, "run_dir", ""))
    print("UAT-RESULT " + json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
