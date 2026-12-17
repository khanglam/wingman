"""Getting better over time, level 1: every run is logged, and after each run the model writes short lessons
that are fed back into later runs in the same app.

Runs are JSONL under ~/.wingman/runs/ (also the training data if you later fine-tune a model on its best runs).
Lessons live in ~/.wingman/lessons.json. Live mode appends one line per finished task to ~/.wingman/scores.jsonl
(how it was done, whether it worked, how long it took), which is how improvement is measured. Which input methods
work in which app (lanes.Capability) is kept in ~/.wingman/capabilities.json, so it is not relearned.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

MAX_LESSONS_PER_APP = 30


@dataclass
class Lesson:
    app: str
    text: str
    success: bool
    ts: float


class Memory:
    def __init__(self, home: Path):
        self.home = home
        self.runs_dir = home / "runs"
        self.lessons_path = home / "lessons.json"
        self.scores_path = home / "scores.jsonl"

    def start_run(self, goal: str, model: str) -> "RunLog":
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        path = self.runs_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.jsonl"
        log = RunLog(path)
        log.write({"event": "start", "goal": goal, "model": model})
        return log

    def lessons(self) -> list[Lesson]:
        if not self.lessons_path.exists():
            return []
        return [Lesson(**d) for d in json.loads(self.lessons_path.read_text())]

    def lessons_for(self, apps: list[str], limit: int = 8) -> list[str]:
        wanted = {a.lower() for a in apps if a}
        picked = [l for l in reversed(self.lessons()) if l.app.lower() in wanted or l.app == "*"]
        # Lessons from successful runs first, newest first within each group.
        picked.sort(key=lambda l: not l.success)
        seen, out = set(), []
        for l in picked:
            key = l.text.lower()
            if key not in seen:
                seen.add(key)
                out.append(f"({l.app}) {l.text}")
            if len(out) >= limit:
                break
        return out

    def add_lessons(self, app: str, texts: list[str], success: bool) -> int:
        existing = self.lessons()
        known = {(l.app.lower(), l.text.lower()) for l in existing}
        added = 0
        for t in texts:
            t = " ".join(str(t).split())
            if not t or len(t) > 300 or (app.lower(), t.lower()) in known:
                continue
            existing.append(Lesson(app=app, text=t, success=success, ts=time.time()))
            known.add((app.lower(), t.lower()))
            added += 1
        by_app: dict[str, list[Lesson]] = {}
        for l in existing:
            by_app.setdefault(l.app.lower(), []).append(l)
        trimmed = [l for group in by_app.values() for l in group[-MAX_LESSONS_PER_APP:]]
        trimmed.sort(key=lambda l: l.ts)
        self.home.mkdir(parents=True, exist_ok=True)
        self.lessons_path.write_text(json.dumps([l.__dict__ for l in trimmed], indent=1))
        return added


    def add_score(self, record: dict) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        RunLog(self.scores_path).write(record)

    def scores(self) -> list[dict]:
        if not self.scores_path.exists():
            return []
        out = []
        for line in self.scores_path.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out


class CapabilityStore:
    """Per app (bundle id): its name and the input methods that worked or did nothing there, one entry per action
    kind and method. Loaded into the executor at start; updated whenever what it knows changes."""

    def __init__(self, home: Path):
        self.home = Path(home)
        self.path = self.home / "capabilities.json"

    def apps(self) -> dict[str, dict]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def load(self) -> list:
        from wingman.lanes import FOREGROUND, Capability

        caps = []
        for bundle, entry in self.apps().items():
            for d in entry.get("capabilities", []) if isinstance(entry, dict) else []:
                if d.get("lane") == FOREGROUND:
                    continue  # written by older versions: see merge
                try:
                    caps.append(Capability.from_dict({**d, "bundle": bundle}))
                except TypeError:
                    continue
        return sorted(caps, key=lambda c: c.at)  # the newest success per kind is loaded last, so it wins

    def merge(self, caps: list, names: dict[str, str] | None = None) -> bool:
        """Record `caps` (newer facts replace older ones for the same app, kind and method). True if it changed.
        Methods that use your cursor or keyboard are never recorded: one worked for one element (a canvas click), and
        recorded per app it would come first for every element there, taking your cursor for buttons too."""
        from wingman.lanes import FOREGROUND

        data, changed = self.apps(), False
        for c in caps:
            if not c.bundle or c.lane == FOREGROUND:
                continue
            entry = data.setdefault(c.bundle, {"name": "", "capabilities": []})
            name = (names or {}).get(c.bundle)
            if name and entry.get("name") != name:
                entry["name"], changed = name, True
            items = entry.setdefault("capabilities", [])
            new = {"kind": c.kind, "method": c.method, "lane": c.lane, "ok": c.ok, "at": round(c.at, 3)}
            old = next((d for d in items if d.get("kind") == c.kind and d.get("method") == c.method), None)
            if old is None:
                items.append(new)
                changed = True
            elif (old.get("ok"), old.get("lane")) != (c.ok, c.lane):
                old.update(new)
                changed = True
        for bundle, name in (names or {}).items():
            if bundle and name and bundle in data and data[bundle].get("name") != name:
                data[bundle]["name"], changed = name, True
        if changed:
            self.home.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.home, prefix=".capabilities.", suffix=".tmp")
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, indent=1, sort_keys=True)
            os.replace(tmp, self.path)
        return changed


class RunLog:
    def __init__(self, path: Path):
        self.path = path

    def write(self, record: dict) -> None:
        record = {"ts": round(time.time(), 3), **record}
        with self.path.open("a") as f:
            f.write(json.dumps(record, default=str) + "\n")
