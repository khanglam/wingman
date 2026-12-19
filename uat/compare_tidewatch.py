"""Regrade five paired trials from their key histories, including failed deliveries.

uv run python -m uat.compare_tidewatch /tmp/wingman-ore --first 201 --source 17 --contract ore
"""

import argparse
import json
import subprocess
from pathlib import Path
from statistics import median

from wingman.learning import decide_trials


def grade(record):
    return json.loads(subprocess.check_output(
        ["node", Path(__file__).parent / "tidewatch" / "grade.js"], input=json.dumps(record), text=True
    ))


def assess(folder, seed, contract, source):
    result = json.loads((folder / "result.json").read_text())
    record = json.loads((folder / "keys.json").read_text())
    if record["seed"] != seed or result["seed"] != seed or source == seed:
        raise ValueError("Mismatched or reused seed")
    calls = result["usage"]["calls"]
    if not calls or result["contract"] != contract or result["source_seed"] != source:
        raise ValueError("Run does not match comparison conditions")
    if result["memory_checks"] != [source is not None] * calls:
        raise ValueError("Missing confirmation of the model context")
    outcome = grade(record)
    deliveries = [t for t, item in zip(outcome["deliveries"], outcome["items"], strict=True) if item == contract]
    turns = deliveries[0] if deliveries and not outcome["deaths"] else None
    return dict(turns=turns, deaths=outcome["deaths"], blocked=outcome["blocked"], model=result["model"],
                seconds=result["seconds"], **result["usage"])


def compare(prefix, first, source, contract):
    pairs = []
    totals = {}
    models = set()
    for seed in range(first, first + 5):
        trial = {"seed": seed}
        for arm, label in (("fresh", "baseline"), ("learned", "candidate")):
            data = assess(Path(f"{prefix}-{seed}-{arm}"), seed, contract, source if arm == "learned" else None)
            models.add(data["model"])
            trial[arm] = data
            trial[label] = -data["turns"] if data["turns"] is not None else None
        pairs.append(trial)
    if len(models) != 1:
        raise ValueError("Model changed during comparison")
    for arm in ("fresh", "learned"):
        runs = [trial[arm] for trial in pairs]
        turns = [run["turns"] for run in runs if run["turns"] is not None]
        totals[arm] = {key: sum(run[key] for run in runs)
                       for key in ("calls", "input_tokens", "output_tokens", "cost_usd", "unpriced", "pending")}
        totals[arm].update(delivered=len(turns), median_turns=median(turns) if turns else None,
                           median_seconds=median(run["seconds"] for run in runs))
    prefer_lesson, reason = decide_trials(pairs)
    return dict(contract=contract, source=source, prefer_lesson=prefer_lesson, reason=reason,
                totals=totals, pairs=pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prefix")
    parser.add_argument("--first", type=int, required=True)
    parser.add_argument("--source", type=int, required=True)
    parser.add_argument("--contract", choices=["fish", "ore"], required=True)
    print(json.dumps(compare(**vars(parser.parse_args())), indent=2))
