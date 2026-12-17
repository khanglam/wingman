"""Run one live-mode request end to end against the real desktop, without the panel, and record it.

    uv run python scripts/run_task.py --model qwen3-vl-fast --max-passes 40 "request..."

Saves a screenshot of the main display after every pass to --out, prints every log line with timestamps.
Esc Esc stops it, as in the app. Risky actions are denied automatically (nobody is there to answer).
"""

from __future__ import annotations

import argparse
import threading
import time
from pathlib import Path

from wingman.author import role_clients
from wingman.config import load_settings
from wingman.control import Control
from wingman.executor import MacExecutor
from wingman.live.brains import make_brain
from wingman.live.screen_stream import ScreenStream, grab_main_display
from wingman.live.session import LiveSession
from wingman.memory import Memory, RunLog
from wingman.perception import MacObserver, host_app_pid
from wingman.runner import ActionRunner
from wingman.skills import SkillStore


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("request")
    ap.add_argument("--model", default=None)
    ap.add_argument("--max-passes", type=int, default=40)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--out", type=Path, default=Path("/tmp/wingman-run"))
    args = ap.parse_args()

    s = load_settings()
    s.live_max_steps = args.max_passes
    profile = s.profile(args.model or s.live_model)
    brain = make_brain(profile)
    if hasattr(brain, "load"):
        brain.load()
    args.out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    def log(line: str) -> None:
        print(f"[{time.monotonic() - t0:6.1f}s] {line}", flush=True)

    control = Control(moves_pause=False, takeover_pauses=False)
    control.start()
    runner = ActionRunner(MacExecutor(on_acting=control.mark_acting), lambda d, r: False, "risky", host_app_pid(), log)
    screen = ScreenStream(fps=4).start()
    screen.wait_first_frame()
    run_log = RunLog(args.out / "passes.jsonl")
    shots = {"n": 0}

    def on_status(state: str, detail: str) -> None:
        if state in ("watching", "done", "stopped", "idle"):
            shots["n"] += 1
            img, _, _ = grab_main_display()
            img.resize((img.width // 2, img.height // 2)).save(args.out / f"{shots['n']:03d}-{state}.jpg", quality=70)

    deliberate, coder = role_clients(s, log)
    session = LiveSession(s, brain, screen, MacObserver(s.live_screenshot_width, s.max_elements), runner, control,
                          log=log, run_log=run_log, on_status=on_status, skills=SkillStore(s.home),
                          memory=Memory(s.home), deliberate=deliberate, coder=coder)
    log(f"brain: {profile.name} ({profile.model})")
    session.submit_text(args.request)
    stop = threading.Event()
    threading.Thread(target=session.run_forever, args=(stop,), daemon=True).start()
    time.sleep(0.5)
    while time.monotonic() - t0 < args.timeout:
        time.sleep(0.5)
        if not session.task_active and session.events.empty() and not session._want_full:
            break
    stop.set()
    session.wait_for_learning(timeout=120)  # let it name a new skill and write lessons before exiting
    log(f"finished in {time.monotonic() - t0:.0f}s · screenshots in {args.out}")


if __name__ == "__main__":
    main()
