"""Run one live-mode request end to end against the real desktop, without the panel, and record it.

    uv run python scripts/run_task.py --model qwen3-vl-fast --max-passes 40 "request..."

Saves a screenshot of the main display after every pass to --out, prints every log line with timestamps.
Esc Esc stops it, as in the app. Risky actions are denied automatically (nobody is there to answer).
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from wingman.config import load_settings
from wingman.live.headless import HeadlessAgent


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
    t0 = time.monotonic()

    def log(line: str) -> None:
        print(f"[{time.monotonic() - t0:6.1f}s] {line}", flush=True)

    agent = HeadlessAgent(s, model=args.model, log=log, shots_dir=args.out)
    try:
        result = agent.run(args.request, args.timeout)
    finally:
        agent.close()
    log(f"finished in {time.monotonic() - t0:.0f}s · screenshots in {args.out}")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
