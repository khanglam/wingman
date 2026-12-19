"""Grade one sustained Wickvale run from independent browser reports.

Usage: uv run python uat/grade_endurance.py /tmp/hour.jsonl
"""

import argparse
import json
from pathlib import Path


def grade(rows, duration=3600):
    """Use nearest ten-second telemetry samples, retaining actual segment lengths."""
    start = None
    ticks = []
    last_down = None
    gaps = []
    held = set()
    run = None
    for row in sorted(rows, key=lambda row: row["seq"]):
        if run is None:
            run = row["run"]
        if run != row["run"]:
            raise ValueError("Expected a single run")
        data = row["payload"]
        if row["type"] == "start":
            if start is not None:
                raise ValueError("Duplicate start")
            start = data["t"]
            ticks.append((0, 0, 0, 0))
        elif row["type"] == "tick" and start is not None:
            ticks.append((data["play_ms"] / 1000, data["total_xp"], data["deaths"], sum(data["kills"].values())))
        elif row["type"] == "key":
            if data["action"] == "up":
                held.discard(data["code"])
                continue
            if start is not None:
                now = (data["t"] - start) / 1000
                if last_down is not None and now - last_down >= 4.8:
                    gaps.append(dict(last_down=last_down, resumed=now, held=sorted(held)))
                last_down = now
            held.add(data["code"])
    if not ticks or ticks[-1][0] < duration:
        raise ValueError(f"Incomplete: {ticks[-1][0] if ticks else 0:g} of {duration} seconds")
    if any(not 0 < b[0] - a[0] <= 15 for a, b in zip(ticks, ticks[1:], strict=False)):
        raise ValueError("Missing or out-of-order game telemetry")
    boundaries = [min(ticks, key=lambda t: abs(t[0] - i * duration / 3)) for i in range(4)]
    thirds = []
    for a, b in zip(boundaries, boundaries[1:], strict=False):
        seconds = b[0] - a[0]
        if seconds <= 0:
            raise ValueError("Not enough distinct samples")
        thirds.append(dict(start=a[0], end=b[0], xp=b[1] - a[1], xp_per_minute=round((b[1] - a[1]) * 60 / seconds, 3),
                           deaths=b[2] - a[2], kills=b[3] - a[3]))
    return dict(run=run, seconds=ticks[-1][0], thirds=thirds, input_gaps=gaps,
                held_at_end=sorted(held), improved=thirds[-1]["xp_per_minute"] > thirds[0]["xp_per_minute"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--seconds", type=int, default=3600)
    args = parser.parse_args()
    with args.file.open() as stream:
        print(json.dumps(grade(map(json.loads, stream), args.seconds), indent=2))
