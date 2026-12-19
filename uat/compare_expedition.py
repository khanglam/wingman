"""Compare two frozen targeting policies on five interrupted Meadow expeditions.

uv run --with playwright python -m uat.compare_expedition /tmp/expeditions --first 301
uv run python -m uat.compare_expedition /tmp/expeditions --first 301 --grade-only
"""

import argparse
import json
from pathlib import Path

from wingman.learning import decide_trials

from .grade_expedition import grade
from .play_expedition import run

SECONDS = 42
PAUSE = 14


def score(rows, seed):
    rows = sorted(rows, key=lambda r: r["seq"])
    result = grade(rows)
    if result["run"] != f"meadow-s{seed}" or any(r["seq"] != i for i, r in enumerate(rows)):
        raise ValueError("Missing events or wrong run")
    if not SECONDS - 1.5 <= result["seconds"] <= SECONDS + 0.5:
        raise ValueError("Incomplete or mismatched run duration")

    start = next(r["t"] for r in rows if r["type"] == "start")
    held = set()
    # Allow for frame capture and the Enter press around the scheduled cut.
    resumed = None
    last = None
    for row in rows:
        elapsed = row["t"] - start
        data = row["payload"]
        if row["type"] == "blur":
            held.clear()
        if row["type"] != "key":
            continue
        if elapsed > PAUSE * 1000 + 250:
            if elapsed < (PAUSE + 3) * 1000 - 100 or held:
                raise ValueError("Input or held key during interruption")
            resumed = elapsed
            break
        last = elapsed
        if data["action"] == "down":
            held.add(data["code"])
        else:
            held.discard(data["code"])
    ticks = [r for r in rows if r["type"] == "tick"]
    recovered = resumed is not None and any(
        r["type"] == "kill" and start + resumed < r["t"] <= ticks[-1]["t"] for r in rows
    )
    valid = (recovered and result["map_clears"] and result["runes_solved"]
             and not result["rune_mistakes"] and not result["deaths"]
             and not result["held_at_end"] and not result["movement"]["opposite_arrow_ms"])
    return dict(xp=result["total_xp"], clears=result["map_clears"], recovered=recovered,
                gap_ms=round(resumed - last) if resumed is not None and last is not None else None,
                score=result["total_xp"] if valid else None)


def compare(folder: Path, first, grade_only):
    trials = []
    if not grade_only:
        folder.mkdir(parents=True, exist_ok=False)
    for seed in range(first, first + 5):
        trial = {"seed": seed}
        for nearby in (bool(seed % 2), not bool(seed % 2)):
            path = folder / f"{seed}-{int(nearby)}.jsonl"
            if not grade_only:
                run(path, seed, SECONDS, nearby=nearby, pause_at=[PAUSE])
            with path.open() as stream:
                result = score(map(json.loads, stream), seed)
            label = "candidate" if nearby else "baseline"
            trial[label] = result["score"]
            trial[label + "_details"] = result
        trials.append(trial)
    keep, reason = decide_trials(trials)
    return dict(trials=trials, prefer_nearby=keep, reason=reason)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--first", type=int, default=301)
    parser.add_argument("--grade-only", action="store_true")
    print(json.dumps(compare(**vars(parser.parse_args())), indent=2))
