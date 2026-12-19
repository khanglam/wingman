"""Discover reusable programs from the task folders and their run records."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from statistics import median

from wingman.learning import is_number, retained


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


def _task_runs(folder: Path) -> dict[str, list[dict]]:
    programs = defaultdict(list)
    if (folder / "runs.jsonl").is_symlink():
        return programs
    try:
        with (folder / "runs.jsonl").open(encoding="utf-8", errors="replace") as records:
            for line in records:
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                program = row.get("program") if isinstance(row, dict) else None
                if isinstance(program, str) and Path(program).suffix == ".py":
                    programs[Path(program).as_posix()].append(row)
    except OSError:
        pass
    return programs


def _notes(folder: Path) -> str:
    if (folder / "README.md").is_symlink():
        return ""
    try:
        with (folder / "README.md").open(encoding="utf-8", errors="replace") as readme:
            return readme.read(6_000)
    except OSError:
        return ""


def _evidence(runs: list[dict]) -> list[dict]:
    by_args = defaultdict(list)
    for row in runs:
        args = row.get("args", [])
        if isinstance(args, list) and all(isinstance(arg, str) for arg in args):
            by_args[tuple(args)].append(row)

    groups = []
    for args, rows in by_args.items():
        clean = [row for row in rows if type(row.get("exit")) is int and row["exit"] == 0]
        scores = []
        for row in clean:
            final = row.get("final")
            score = final.get("score") if isinstance(final, dict) else None
            if is_number(score):
                scores.append(score)
        score_summary = {"min": min(scores), "median": median(scores), "max": max(scores)} if scores else None
        groups.append({"args": list(args), "runs": len(rows), "clean_exits": len(clean),
                       "scored_clean_exits": len(scores), "score": score_summary})

    return sorted(groups, key=lambda group: (group["scored_clean_exits"], group["clean_exits"], group["runs"]),
                  reverse=True)


def find_skills(tasks_root: Path, query: str = "", *, exclude: Path | None = None, limit: int = 8) -> list[dict]:
    """Find retained snapshots and distinguish them from self-reported runs."""
    if not tasks_root.is_dir() or limit <= 0:
        return []
    excluded = exclude.resolve() if exclude is not None else None
    keywords = _words(query)
    ranked = []
    for folder in sorted(tasks_root.iterdir()):
        if folder.is_symlink() or not folder.is_dir() or folder.resolve() == excluded:
            continue
        programs = _task_runs(folder)
        selected = retained(folder)
        if not programs and not selected:
            continue
        notes = _notes(folder)
        note_matches = len(keywords & _words(notes))
        for entry in selected:
            relevance = (3 * len(keywords & _words(f"{folder.name} {entry['skill']}"))
                         + len(keywords & _words(entry["lesson"])) + note_matches)
            if keywords and not relevance:
                continue
            rank = (relevance, 1, len(entry["scores"]), 0, 0)
            ranked.append((rank, {**entry, "task": folder.name, "folder": str(folder.absolute()),
                                  "evidence": "separate grader", "notes": notes.strip()[:800],
                                  "reuse": {"action": "copy", "source_task": folder.name, "skill": entry["skill"]}}))
        for program, rows in sorted(programs.items()):
            name_matches = len(keywords & _words(f"{folder.name} {program}"))
            relevance = 3 * name_matches + note_matches
            if keywords and not relevance:
                continue
            path = folder / program
            try:
                if Path(program).is_absolute() or not path.resolve().is_relative_to(folder.resolve()) or not path.is_file():
                    continue
                sha = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
            except (OSError, RuntimeError, ValueError):
                continue
            runs = [row for row in rows if row.get("sha") == sha]
            groups = _evidence(runs)
            latest = max((row["started"] for row in rows if is_number(row.get("started"))), default=0)
            strongest = groups[0] if groups else {"scored_clean_exits": 0, "clean_exits": 0}
            rank = (relevance, 0, strongest["scored_clean_exits"], strongest["clean_exits"], latest)
            ranked.append((rank, {"task": folder.name, "folder": str(folder.absolute()), "program": program,
                                  "evidence": "self-reported",
                                  "sha": sha, "notes": notes.strip()[:800], "current_version_runs": len(runs),
                                  "different_version_runs": len(rows) - len(runs), "evidence_by_args": groups[:4],
                                  "argument_sets": len(groups)}))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [skill for _, skill in ranked[:limit]]
