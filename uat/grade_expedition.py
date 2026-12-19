"""Grade one Wickvale expedition from the page's JSONL reports.

XP and thirds end at the last tick. Event counts and held keys include the tail
after that tick. Movement is sampled: a jump that fits between ticks is invisible,
and two stationary endpoints can also mean the player returned to the same spot.
"""

import argparse
import json
from collections import Counter
from itertools import pairwise
from pathlib import Path


def _thirds(ticks):
    samples = [(0, 0)] + [(t["play_ms"], t["total_xp"]) for t in ticks if t["play_ms"]]
    end = samples[-1][0]
    boundaries = [min(samples, key=lambda sample: abs(sample[0] - end * i / 3)) for i in range(4)]
    if len(set(boundaries)) < 4:
        return []
    return [
        {"start": a / 1000, "end": b / 1000, "xp": y - x, "xp_per_minute": round((y - x) * 60000 / (b - a), 3)}
        for (a, x), (b, y) in pairwise(boundaries)
    ]


def _movement(rows, start):
    """Use game time for key durations. Count stalls only during sustained arrow input."""
    held = {}
    previous = None
    direction = distance = reversals = landings = 0
    now = overlap = stalls = sampled = 0
    for row in rows:
        kind, data = row["type"], row["payload"]
        # Start and play_ms are independently rounded to the nearest millisecond.
        elapsed = data["play_ms"] if kind == "tick" else data.get("t", start) - start
        end = max(now, elapsed)
        if {"ArrowLeft", "ArrowRight"} <= held.keys() or {"ArrowUp", "ArrowDown"} <= held.keys():
            overlap += end - now
        now = end
        if kind == "key":
            if data["action"] == "down":
                held.setdefault(data["code"], now)
            else:
                held.pop(data["code"], None)
        elif kind == "blur":
            held.clear()
        elif kind in {"map", "death", "respawn"}:
            previous = None
            direction = 0
        elif kind == "tick":
            # Exclude teleports and gaps longer than 1.5 expedition sample periods.
            dt = data["play_ms"] - previous["play_ms"] if previous else 0
            if (0 < dt <= 1500 and previous.get("map") == data.get("map")
                    and previous["deaths"] == data["deaths"]):
                sampled += dt
                dx = data["x"] - previous["x"]
                distance += abs(dx)
                if dx:
                    sign = 1 if dx > 0 else -1
                    reversals += direction == -sign
                    direction = sign
                elif data["y"] == previous["y"] and any(
                    code.startswith("Arrow") and since <= previous["play_ms"] for code, since in held.items()
                ):
                    stalls += dt
                if not previous["on_ground"] and not previous["climbing"] and data["on_ground"]:
                    landings += 1
            else:
                direction = 0
            previous = data
    return sorted(held), {
        "sampled_seconds": sampled / 1000,
        "horizontal_distance_px": round(distance, 1),
        "reversals": reversals,
        "reversals_per_1000_px": round(reversals * 1000 / distance, 3) if distance else None,
        "stalled_seconds": stalls / 1000,
        "opposite_arrow_ms": overlap,
        "observed_landings": landings,
        "held_ms_at_end": {code: now - since for code, since in held.items()},
    }


def grade(rows):
    """Grade one run. Short sessions without three distinct intervals have no trend."""
    rows = sorted(rows, key=lambda row: row["seq"])
    if len({row["run"] for row in rows}) != 1:
        raise ValueError("Expected a single run")
    if len({row["seq"] for row in rows}) != len(rows):
        raise ValueError("Duplicate report sequence")
    starts = [row for row in rows if row["type"] == "start"]
    if len(starts) != 1:
        raise ValueError("Expected exactly one start")
    counts = Counter()
    ticks = []
    kills = deaths = 0
    for row in rows:
        if row["seq"] <= starts[0]["seq"]:
            continue
        kind, data = row["type"], row["payload"]
        counts[kind] += 1
        if kind == "tick":
            if data["play_ms"] < 0 or (ticks and data["play_ms"] < ticks[-1]["play_ms"]):
                raise ValueError("Game time went backwards")
            ticks.append(data)
            kills, deaths = sum(data["kills"].values()), data["deaths"]
        elif kind == "kill":
            kills += 1
        elif kind == "death":
            deaths += 1
    if not ticks:
        raise ValueError("Expected at least one expedition tick")
    thirds = _thirds(ticks)
    held, movement = _movement(rows, starts[0]["payload"]["t"])
    return {
        "run": rows[0]["run"], "seconds": ticks[-1]["play_ms"] / 1000,
        "total_xp": ticks[-1]["total_xp"], "kills": kills, "deaths": deaths,
        "map_clears": counts["map_clear"], "rune_starts": counts["rune_start"],
        "runes_solved": counts["rune_solved"], "rune_mistakes": counts["rune_wrong"],
        "thirds": thirds, "improved": thirds[-1]["xp_per_minute"] > thirds[0]["xp_per_minute"] if thirds else None,
        "held_at_end": held, "movement": movement,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        with args.file.open() as stream:
            result = grade(json.loads(line) for line in stream if line.strip())
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
