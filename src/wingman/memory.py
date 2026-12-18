"""Getting better over time, level 1: every run is logged, and after each run lessons grounded in what happened in it
are fed back into later runs on the same app and site (lessons.py).

Runs are JSONL under ~/.wingman/runs/ (also the training data if you later fine-tune a model on its best runs).
Lessons live in ~/.wingman/lessons.json (`wingman memory`). Live mode appends one line per finished task to ~/.wingman/scores.jsonl
(how it was done, whether it worked, how long it took), which is how improvement is measured. Which input methods
work in which app (lanes.Capability) is kept in ~/.wingman/capabilities.json, so it is not relearned.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from wingman.lessons import Lesson, LessonStore

__all__ = ["CapabilityStore", "Memory", "RunLog"]


class Memory:
    """The lessons (lessons.LessonStore) and the one-line-per-task scores of a home."""

    def __init__(self, home: Path):
        self.home = home
        self.scores_path = home / "scores.jsonl"

    @property
    def lesson_store(self) -> LessonStore:
        return LessonStore(self.home)

    def lessons(self) -> list[Lesson]:
        return self.lesson_store.all()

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
            entry.setdefault("capabilities", [])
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
            self._write(data)
        return changed


    # What he said once per app about where Wingman may work and what it may show (docs/working-window.md D6, D7):
    # "use_window" (it may work in an app it has no table entry for), "cloud_view" (pictures of that app's windows may
    # go to a model that leaves the Mac). Kept with the app's input methods; shown and forgotten with them.
    CHOICES = ("use_window", "cloud_view")

    def choice(self, bundle: str, key: str) -> bool | None:
        entry = self.apps().get(bundle) if bundle else None
        value = entry.get("choices", {}).get(key) if isinstance(entry, dict) else None
        return value if isinstance(value, bool) else None

    def set_choice(self, bundle: str, name: str, key: str, value: bool) -> None:
        if not bundle or key not in self.CHOICES:
            return
        data = self.apps()
        entry = data.setdefault(bundle, {"name": name, "capabilities": []})
        entry["name"] = entry.get("name") or name
        entry.setdefault("choices", {})[key] = bool(value)
        self._write(data)

    def forget_choices(self, app: str) -> int:
        """Forget what he said for the app named `app` (its name or bundle id, any case): how many choices."""
        data, n = self.apps(), 0
        for bundle, entry in data.items():
            if isinstance(entry, dict) and app.lower() in (bundle.lower(), str(entry.get("name", "")).lower()):
                n += len(entry.pop("choices", {}) or {})
        if n:
            self._write(data)
        return n

    def _write(self, data: dict) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.home, prefix=".capabilities.", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)


class RunLog:
    def __init__(self, path: Path):
        self.path = path

    def write(self, record: dict) -> None:
        record = {"ts": round(time.time(), 3), **record}
        with self.path.open("a") as f:
            f.write(json.dumps(record, default=str) + "\n")
