"""Strategy pages: for each place and kind of goal, one short page saying how it is doing this now and why ("Fight
in the east cave: it gives about twice the XP per fight; rest when HP is under a third"), always in the prompt while a
long task runs.

A page is rewritten only at a checkpoint (live/ongoing.py), by the deliberate model or the advisor, from the tracked
numbers and the notes. Every version is kept with the rate the tracked number grew at while it was the current one
(per minute of work, summed over every session that used it), so a version that does worse than an earlier one is
rolled back to that one automatically.

A version written by a model that read something kept local (lessons.Lesson.local) is itself local: it is never shown
to a model off this Mac (live/ongoing.Ongoing.strategy_block).

Stored in <home>/strategies.json: {"version": 1, "pages": {key: {...}}}, key = "<app> · <site> · <goal kind>".
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

MAX_CHARS = 1000          # about 250 tokens
MAX_VERSIONS = 12
ROLLBACK_SECONDS = 300.0  # a version is judged only after this much work under it
ROLLBACK_MARGIN = 0.15    # ... and rolled back when its rate is this much below the best earlier version's
_LOCK = threading.Lock()


@dataclass
class Version:
    v: int
    text: str
    created: float
    by: str = ""          # deliberate | advisor | you
    why: str = ""
    gain: float = 0.0     # what the tracked number grew by while this version was current
    seconds: float = 0.0  # ... over this much active time
    local: bool = False   # written from a prompt with something kept local in it: never sent off this Mac

    @property
    def rate(self) -> float:
        """Growth per minute while it was current (0 before any time under it)."""
        return self.gain / self.seconds * 60 if self.seconds > 0 else 0.0


@dataclass
class Page:
    scope: str
    goal_kind: str
    unit: str = ""        # the tracked number its rate is in ("XP")
    current_v: int = 0
    versions: list[Version] = field(default_factory=list)
    log: list[str] = field(default_factory=list)  # rollbacks and rewrites, newest last

    def current(self) -> Version | None:
        return next((v for v in self.versions if v.v == self.current_v), None)

    def best_other(self) -> Version | None:
        cur = self.current_v
        judged = [v for v in self.versions if v.v != cur and v.seconds >= ROLLBACK_SECONDS]
        return max(judged, key=lambda v: v.rate, default=None)


def goal_kind(goal: str, proposed: str = "") -> str:
    """A short label for the kind of goal ("grind xp"): the model's when it gave one, else the goal's first content
    words. Pages are kept per kind, so "grind until I stop you" and "grind for 2 hours" share one."""
    text = proposed or goal
    words = [w for w in re.findall(r"[a-z]+", text.lower())
             if w not in {"the", "a", "an", "and", "in", "on", "for", "until", "i", "you", "me", "my", "this", "it",
                          "to", "of", "at", "keep", "stop", "hours", "hour", "minutes", "minute", "get", "better",
                          "doing", "do", "play", "game", "please", "while", "with"}]
    return " ".join(words[:3]) or "task"


def key_of(scope: str, kind: str) -> str:
    return f"{scope} · {kind}"


class StrategyBook:
    def __init__(self, home: Path, clock: Callable[[], float] = time.time):
        self.path = Path(home) / "strategies.json"
        self.clock = clock

    def _load(self) -> dict[str, Page]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        pages = {}
        for key, d in (data.get("pages") or {}).items() if isinstance(data, dict) else []:
            try:
                versions = [Version(**{k: v for k, v in x.items() if k in Version.__dataclass_fields__})
                            for x in d.get("versions", [])]
                pages[key] = Page(d.get("scope", ""), d.get("goal_kind", ""), d.get("unit", ""),
                                  int(d.get("current_v", 0)), versions, list(d.get("log", []))[-20:])
            except (TypeError, ValueError):
                continue
        return pages

    def _save(self, pages: dict[str, Page]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".strategies.", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump({"version": 1, "pages": {k: asdict(p) for k, p in pages.items()}}, f, indent=1,
                      ensure_ascii=False)
        os.replace(tmp, self.path)

    def all(self) -> list[Page]:
        return list(self._load().values())

    def get(self, key: str) -> Page | None:
        return self._load().get(key)

    def current(self, key: str) -> Version | None:
        page = self.get(key)
        return page.current() if page is not None else None

    def write(self, key: str, scope: str, kind: str, text: str, by: str, why: str = "", unit: str = "",
              local: bool = False) -> Version:
        """A new version, made current (local: written from a prompt with something kept local in it)."""
        text = " ".join(text.split())[:MAX_CHARS]
        with _LOCK:
            pages = self._load()
            page = pages.setdefault(key, Page(scope, kind, unit))
            page.unit = unit or page.unit
            v = Version(max((x.v for x in page.versions), default=0) + 1, text, self.clock(), by, why[:200],
                        local=local)
            page.versions.append(v)
            page.current_v = v.v
            page.versions = _keep(page.versions, page.current_v)
            page.log = (page.log + [f"v{v.v} by {by}: {why[:100]}"])[-20:]
            self._save(pages)
            return v

    def record(self, key: str, v: int, gain: float, seconds: float) -> None:
        """Add a stretch of work under version v: what the tracked number grew by, over how many active seconds."""
        if seconds <= 0:
            return
        with _LOCK:
            pages = self._load()
            page = pages.get(key)
            version = next((x for x in page.versions if x.v == v), None) if page is not None else None
            if version is None:
                return
            version.gain += gain
            version.seconds += seconds
            self._save(pages)

    def rollback_if_worse(self, key: str) -> tuple[Version, Version] | None:
        """If the current version has been judged long enough and does clearly worse than the best earlier one,
        make that one current again. Returns (from, to) when it rolled back."""
        with _LOCK:
            pages = self._load()
            page = pages.get(key)
            cur = page.current() if page is not None else None
            best = page.best_other() if page is not None else None
            if cur is None or best is None or cur.seconds < ROLLBACK_SECONDS:
                return None
            if cur.rate >= best.rate * (1 - ROLLBACK_MARGIN):
                return None
            page.current_v = best.v
            page.log = (page.log + [f"rolled back v{cur.v} ({cur.rate:.0f}/min) to v{best.v} ({best.rate:.0f}/min)"])[-20:]
            self._save(pages)
            return cur, best

    def reset(self, scope: str) -> int:
        """Forget every page of a place (Settings' Reset). Returns how many."""
        with _LOCK:
            pages = self._load()
            keep = {k: p for k, p in pages.items() if p.scope != scope}
            if len(keep) != len(pages):
                self._save(keep)
            return len(pages) - len(keep)


def _keep(versions: list[Version], current: int) -> list[Version]:
    """At most MAX_VERSIONS: the current one, the best-rated ones, then the newest."""
    if len(versions) <= MAX_VERSIONS:
        return versions
    ranked = sorted(versions, key=lambda v: (v.v == current, v.rate, v.v), reverse=True)[:MAX_VERSIONS]
    return sorted(ranked, key=lambda v: v.v)
