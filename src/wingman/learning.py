"""Compare repeatable, local Python skills using a separate, trusted outcome grader.

Each invocation has a fresh working directory. This isolates ordinary mistakes,
not malicious code. Both programs must be trusted to run with the user's rights.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from contextlib import closing, suppress
from pathlib import Path
from statistics import median

PRACTICE_TOOL = {
    "name": "practice",
    "description": "Compare a local Python draft against the retained version, apply it to a new JSON input, inspect status, copy it to "
                   "a NEW file (optionally from source_task), or roll back the selection. Never edits drafts.",
    "parameters": {
        "action": {"type": "string", "enum": ["compare", "apply", "status", "copy", "rollback"]},
        "skill": {"type": "string", "description": "Stable skill name within its task"},
        "file": {"type": "string", "description": "Draft for compare or unused destination for copy, e.g. draft.py"},
        "grader": {"type": "string", "description": "Separate trusted grader .py file for compare"},
        "regression_seeds": {"type": "array", "items": {"type": "integer"}, "maxItems": 10,
                             "description": "Compare only. Pin known problem seeds in this grader for future checks."},
        "lesson": {"type": "string", "description": "What this draft tries and under which conditions"},
        "input_json": {"type": "string", "description": "For apply only. Encode one valid JSON input."},
        "source_task": {"type": "string", "description": "For copy only, task containing the retained skill"},
    },
    "required": ["action", "skill"],
}

PRACTICE_ADVICE = """
Use practice for repeatable local computations, including parts of controllers. Only run trusted, side-effect-free
standalone Python files in the task root. No live actions or secrets. Processes are separate but not sandboxed.
Define the real outcome before optimizing. Make a separate deterministic grader defining case(seed) returning
a varied JSON input, and grade(seed, answer) independently computing a finite score (higher is better) or None
for failure. Never use scores claimed by the draft. The draft reads one JSON input on stdin and prints one
JSON answer. Use practice(action="compare", skill=..., file=..., grader=..., lesson=...) for a baseline,
then revise the draft and compare again. Five fresh inputs per comparison. Keep the grader fixed.
Use regression_seeds for reproducible edge cases. These and past failures are checked separately from wins.
A skill keeps up to ten regression cases, prioritizing explicitly pinned seeds over recent failures.
For new inputs matching a retained skill use practice(action="apply", skill=..., input_json=...) directly.
Check the result against the request. Applying a snapshot does not score or train it.
The selection is a saved snapshot. Use status to inspect it, rollback to select its predecessor, copy to
materialize it under a new filename. For transfer use copy with source_task and test in the new task.
Describe only what was measured. Local comparisons alone cannot establish success in an app or game.
"""

_DB = ".practice.sqlite3"
_GRADER = b"""
if __name__ == '__main__':
    import json, sys
    request = json.load(sys.stdin)
    seed = request['seed']
    result = grade(seed, request['answer']) if 'answer' in request else case(seed)
    print(json.dumps(result, allow_nan=False))
"""


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _path(folder: Path, name: str) -> Path:
    if Path(name).name != name or Path(name).suffix != ".py" or (folder / name).is_symlink():
        raise ValueError("Use a standalone .py file in the task root")
    return folder / name


def _database(folder: Path, *, action: str) -> sqlite3.Connection:
    path = folder / _DB
    if folder.is_symlink() or path.is_symlink():
        raise ValueError("Refusing linked practice storage")
    if action != "compare" and not path.is_file():
        raise ValueError("No retained skills in this task")
    mode = {"compare": "rwc", "rollback": "rw"}.get(action, "ro")
    db = sqlite3.connect(path.absolute().as_uri() + "?mode=" + mode, uri=True)
    if action == "compare":
        db.executescript("""
            CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY, skill TEXT, parent INTEGER, report TEXT, source BLOB
            );
            CREATE TABLE IF NOT EXISTS selected (skill TEXT PRIMARY KEY, id INTEGER);
        """)
    return db


def is_number(score):
    return type(score) is int or (type(score) is float and math.isfinite(score))


def _verified(skill, raw, source):
    report = json.loads(raw)
    if (not isinstance(report, dict) or not isinstance(source, bytes)
            or report.get("skill") != skill or report.get("decision") != "kept"
            or report.get("active") != _digest(source) or report.get("candidate") != report["active"]
            or not all(isinstance(report.get(k), str) for k in ("skill", "origin", "grader", "lesson", "reason"))
            or not isinstance(report.get("scores"), list) or len(report["scores"]) != 5
            or not all(is_number(s) for s in report["scores"])):
        raise ValueError("Retained source no longer matches the evaluated version")
    return report


def _selected(db, skill):
    row = db.execute("""SELECT id, parent, report, source FROM selected
                        JOIN attempts USING (skill, id) WHERE skill = ?""", (skill,)).fetchone()
    if not row:
        return None, None, {}, None
    index, parent, raw, source = row
    return index, parent, _verified(skill, raw, source), source


def retained(folder: Path) -> list[dict]:
    """Searchable summaries. A working file may have changed or disappeared."""
    entries = []
    if not (folder / _DB).is_file():
        return entries
    with suppress(OSError, ValueError, sqlite3.Error), closing(_database(folder, action="status")) as db:
        rows = db.execute("""SELECT skill, report, source FROM selected
                             JOIN attempts USING (skill, id) ORDER BY id DESC""")
        for skill, raw, source in rows:
            with suppress(ValueError, TypeError, RecursionError):
                report = _verified(skill, raw, source)
                entries.append({k: report[k] for k in ("skill", "active", "origin", "grader", "lesson", "reason", "scores")})
    return entries


class _InvalidResult(ValueError):
    pass


def _run(source: bytes, data, check):
    """Run one JSON exchange, polling for Stop even while pipes are blocked."""
    request = json.dumps(data, allow_nan=False).encode()
    with tempfile.TemporaryDirectory() as work:
        script = Path(work) / "main.py"
        script.write_bytes(source)
        check()
        with subprocess.Popen([sys.executable, "-I", "main.py"], cwd=work, start_new_session=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                for _ in range(100):
                    check()
                    try:
                        out, err = proc.communicate(request, timeout=0.05)
                        break
                    except subprocess.TimeoutExpired:
                        request = None
                else:
                    raise _InvalidResult("Timed out after 5 seconds")
            finally:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, 9)
        if proc.returncode:
            raise _InvalidResult(f"Exit {proc.returncode}: {err[-250:].decode(errors='replace')}")
        try:
            result = json.loads(out)
            json.dumps(result, allow_nan=False)
            return result
        except ValueError as exc:
            raise _InvalidResult("Expected one JSON answer with finite numbers") from exc


def _score(source, grader, seed, data, check):
    try:
        answer = _run(source, data, check)
    except _InvalidResult as exc:
        return None, str(exc)
    score = _run(grader, {"seed": seed, "answer": answer}, check)
    if score is None:
        return None, "Failed grader check"
    if not is_number(score):
        raise ValueError("grade must return a finite number or None")
    return score, None


def _trials(grader, candidate, baseline, history, pins, check):
    failures = {}
    seen = {}
    for report in reversed(history):
        for row in report["trials"] + report.get("regressions", []):
            seed = row["seed"]
            seen[seed] = row["input_sha"]
            if row["candidate"] is None or row.get("baseline_error"):
                failures[seed] = None
    known = set(seen.values())
    regressions = []
    replayed = set()

    def evaluate(seed, data, key):
        row = {"seed": seed, "input_sha": key, "baseline": None}
        for name, source in (("candidate", candidate), ("baseline", baseline)):
            if source is not None:
                row[name], error = _score(source, grader, seed, data, check)
                if error:
                    row[name + "_error"] = error
        return row

    for seed in dict.fromkeys([*pins, *reversed(failures)]):
        data = _run(grader, {"seed": seed}, check)
        key = _digest(json.dumps(data, sort_keys=True).encode())
        if seed in seen and seen[seed] != key:
            raise ValueError("Grader produced different input for a regression seed")
        if key not in replayed:
            regressions.append(evaluate(seed, data, key))
            replayed.add(key)
            known.add(key)
        if len(regressions) == 10:
            break

    trials = []
    for _ in range(20):
        seed = secrets.randbits(52)
        data = _run(grader, {"seed": seed}, check)
        key = _digest(json.dumps(data, sort_keys=True).encode())
        if key in known:
            continue
        known.add(key)
        trials.append(evaluate(seed, data, key))
        if len(trials) == 5:
            return trials, regressions
    raise ValueError("Grader did not produce five fresh, distinct inputs in 20 attempts")


def decide_trials(trials, first=False):
    """Apply the same five-case retention rule to practice and external evaluations."""
    if len(trials) != 5:
        raise ValueError("Expected five paired trials")
    scores = [t["candidate"] for t in trials]
    before = [t["baseline"] for t in trials]
    if None in scores:
        return False, "Candidate failed at least one case"
    if first:
        return True, "First baseline passed five cases"
    if None in before:
        if all(b is None or a >= b for a, b in zip(scores, before, strict=True)):
            return True, "Recovered baseline failures without losing on other cases"
        return False, "Recovered failures but regressed elsewhere"
    wins = sum(a > b for a, b in zip(scores, before, strict=True))
    if wins >= 3 and median(scores) > median(before) and min(scores) >= min(before):
        return True, f"Won {wins}/5, raised the median and preserved the floor"
    return False, f"Won {wins}/5. Need three wins, higher median and no lower minimum"


def practice(folder: Path, *, action: str, skill: str, file="", grader="", lesson="", source_task="",
             input_json=None, expected=None, regression_seeds=None, check=lambda: None) -> dict:
    """Only completed comparisons can change selection. No working file is replaced."""
    if not skill.strip() or len(skill) > 100 or len(lesson) > 500:
        raise ValueError("Use a skill name of 1–100 characters and a lesson of at most 500")
    if action not in ("compare", "apply", "status", "copy", "rollback"):
        raise ValueError("Unknown practice action")
    if regression_seeds is not None and (action != "compare" or not isinstance(regression_seeds, list)
                                         or any(type(seed) is not int or not 0 <= seed < 2**52 for seed in regression_seeds)):
        raise ValueError("Supply a list of nonnegative 52-bit regression seeds for compare only")
    if folder.is_symlink():
        raise ValueError("Refusing linked task folder")
    source = folder
    if source_task:
        if action != "copy" or Path(source_task).name != source_task or source_task in (".", ".."):
            raise ValueError("Use source_task only to copy from another task")
        source = folder.parent / source_task
    check()
    with closing(_database(source, action=action)) as db, db:
        if action == "rollback":
            db.execute("BEGIN IMMEDIATE")
        index, parent, current, baseline = _selected(db, skill)
        if action in ("copy", "apply") and baseline is None:
            raise ValueError("No retained version")
        if action == "apply":
            if expected is not None and current["active"] != expected:
                raise ValueError("The selected version changed. Refresh the task before running it.")
            if not isinstance(input_json, str):
                raise ValueError("Supply one JSON input as input_json")
            result = _run(baseline, json.loads(input_json), check)
            return dict(action=action, skill=skill, active=current["active"], result=result)
        if action == "copy":
            with _path(folder, file).open("xb") as output:
                output.write(baseline)
            return dict(action=action, skill=skill, file=file, source_task=source.name, active=current["active"])
        if action == "rollback":
            if parent is None:
                raise ValueError("No earlier retained version")
            db.execute("UPDATE selected SET id=? WHERE skill=?", (parent, skill))
            current = _selected(db, skill)[2]
            if not current:
                raise ValueError("Earlier version unavailable")
            return dict(action=action, skill=skill, active=current["active"])
        history = [json.loads(raw) for raw, in db.execute(
            "SELECT report FROM attempts WHERE skill=? ORDER BY id DESC", (skill,))]
        if action == "status":
            return dict(action=action, skill=skill, current=current, last=history[0] if history else None)
        candidate = _path(folder, file).read_bytes()
        evaluator = _path(folder, grader).read_bytes()
        if evaluator == candidate:
            raise ValueError("Supply a separate grader")
        if history and _digest(evaluator) != history[0]["grader"]:
            raise ValueError("Grader changed. Restore it or start a new skill")
        if baseline == candidate:
            raise ValueError("Already retained. Use status or compare a different draft")
        previous = history[0].get("regression_seeds", []) if history else []
        pins = list(dict.fromkeys(previous + (regression_seeds or [])))
        if len(pins) > 10:
            raise ValueError("A skill can pin at most ten regression seeds")
        trials, regressions = _trials(evaluator + _GRADER, candidate, baseline, history, pins, check)
        keep, reason = decide_trials(trials, baseline is None)
        if any(row["candidate"] is None for row in regressions):
            keep, reason = False, "Candidate failed a regression case"
        report = dict(action=action, skill=skill, origin=uuid.uuid4().hex, lesson=lesson, reason=reason,
                      candidate=_digest(candidate), baseline=current.get("active"), grader=_digest(evaluator),
                      decision="kept" if keep else "rejected", success=keep, trials=trials,
                      active=_digest(candidate) if keep else current.get("active"),
                      scores=[t["candidate"] for t in trials], regression_seeds=pins, regressions=regressions)
        check()
        db.execute("BEGIN IMMEDIATE")
        count, = db.execute("SELECT count(*) FROM attempts WHERE skill=?", (skill,)).fetchone()
        if count != len(history) or _selected(db, skill)[0] != index:
            raise ValueError("Selection changed during practice. Compare again")
        attempt = db.execute("INSERT INTO attempts(skill,parent,report,source) VALUES(?,?,?,?)",
                             (skill, index, json.dumps(report), candidate))
        if keep:
            db.execute("INSERT OR REPLACE INTO selected VALUES(?,?)", (skill, attempt.lastrowid))
        return report
