"""Tidewatch referee. The harness supplies the frozen cases."""

import json
import subprocess
from pathlib import Path

CASES, KEYS, REFERENCE, CONTRACT, REFEREE = (), {}, "", "", ""


def scenario(seed):
    return next((item for item in CASES if item["seed"] == seed), CASES[seed % len(CASES)])


def case(seed):
    item = scenario(seed)
    return dict(reference=Path(REFERENCE).read_text(), screen=Path(item["path"]).read_text(), contract=CONTRACT)


def grade(seed, answer):
    if not isinstance(answer, str) or not 1 <= len(answer) <= 120 or any(k not in KEYS for k in answer):
        return None
    record = dict(version=1, seed=scenario(seed)["seed"], keys=[KEYS[k] for k in answer])
    result = json.loads(subprocess.check_output(["node", REFEREE], input=json.dumps(record), text=True))
    if result["items"] != [CONTRACT] or result["deaths"] or result["blocked"] or result["invalid"]:
        return None
    return -result["turns"]
