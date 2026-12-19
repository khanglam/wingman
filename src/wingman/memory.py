"""Local preferences and task evidence. Only people set preferences."""

from __future__ import annotations

import os
import re
import sqlite3
import time
import unicodedata
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

_OUTCOMES = {"evaluation", "feedback"}
_STOP = set("a an and are as at be by can do for from how http https i in is it me my of on or please that the "
            "this to with you".split())


# Restrict expansion to familiar nouns. Blindly stripping "s" conflates unrelated terms.
_VARIANTS = {
    form: group[0]
    for group in (
        ("invoice",), ("receipt",), ("meeting",), ("email", "e-mail"),
        ("photo", "photograph", "picture"), ("spreadsheet", "workbook"),
    )
    for noun in group
    for form in (noun, noun + "s")
}
_TOKEN = re.compile(
    r"https?://[^\s<>\"']+"
    r"|(?:[^\W_]+(?:-[^\W_]+)*\.)+[^\W_]+(?:-[^\W_]+)*(?::\d+)?(?:[/?#][^\s<>\"']*)?"
    r"|e-mails?\b|[^\W_]+"
)


def _words(text: str) -> set[str]:
    # A URL denotes a site. Never treat path, query or subdomain fragments as
    # independent keywords that could activate a preference on a different site.
    words = set()
    for token in _TOKEN.findall(unicodedata.normalize("NFKC", text).casefold()):
        if "." in token or token.startswith(("http://", "https://")):
            try:
                url = token if token.startswith(("http://", "https://")) else "//" + token
                token = (urlsplit(url).hostname or "").rstrip(".,)")
            except ValueError:
                continue
        if token:
            token = token.removeprefix("www.")
            words.add(_VARIANTS.get(token, token))
    return words - _STOP


def _field(text: str, label: str, limit: int) -> str:
    if not isinstance(text, str) or not (0 < len(text.strip()) <= limit) or "\0" in text:
        raise ValueError(f"{label} must contain 1 to {limit} characters")
    return text.strip()


def _scope(task: str | None) -> str:
    return "" if task is None else _field(task, "task", 255)


def _key(key: str) -> str:
    return _field(key.casefold() if isinstance(key, str) else key, "key", 100)


def _entry(row: sqlite3.Row, detailed: bool) -> dict:
    item = {"scope": f"task:{row['scope']}" if row["scope"] else "global", "key": row["key"], "value": row["value"]}
    if detailed:
        outcome = row["source"] in _OUTCOMES
        wins, losses = row["successes"], row["failures"]
        # A uniform prior prevents one run from looking like a guarantee.
        confidence = (wins + 1) / (wins + losses + 2) if outcome else (0.5 if row["source"] == "legacy" else 1.0)
        item.update(kind="outcome" if outcome else "preference", source=row["source"], origin=row["origin"],
                    when=row["keywords"], updated=row["updated"], superseded=row["superseded"],
                    successes=wins, failures=losses, confidence=round(confidence, 3))
    return item


class Memory:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        with closing(self._connect()) as db, db:
            # Serialize the additive migration across sessions opening the same old database.
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY,
                    scope TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    UNIQUE(scope, key)
                )
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(memories)")}
            for name, declaration in {"source": "TEXT DEFAULT 'legacy'", "origin": "TEXT DEFAULT ''",
                                      "keywords": "TEXT DEFAULT ''", "updated": "REAL DEFAULT 0",
                                      "superseded": "INTEGER DEFAULT 0"}.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE memories ADD COLUMN {name} {declaration} NOT NULL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS episodes (
                    memory INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    revision INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    observed REAL NOT NULL,
                    UNIQUE(memory, origin)
                )
            """)

            db.execute("""
                CREATE TABLE IF NOT EXISTS lessons (
                    memory INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    revision INTEGER NOT NULL,
                    lesson TEXT NOT NULL,
                    PRIMARY KEY(memory, revision)
                )
            """)
            # Older databases only know the text of the current revision.
            db.execute("""
                INSERT OR IGNORE INTO lessons
                SELECT id, superseded, value FROM memories WHERE source IN ('evaluation', 'feedback')
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA secure_delete = ON")
        db.create_function("casefold", 1, str.casefold, deterministic=True)
        return db

    def remember(self, key: str, value: str, task: str | None = None, *, source: str = "user",
                 origin: str = "", when: str | None = None) -> None:
        """Preserve conditions unless explicitly changed. Never retain stale preference text."""
        if source not in ("user", "correction"):
            raise ValueError("Preferences must come from the user")
        if when not in (None, ""):
            when = _field(when, "when", 160)
            if when != "*" and not _words(when):
                raise ValueError("Use relevance keywords, * for always, or omit when")
        self._save(_scope(task), key, value, source, origin, when, None)

    def record_outcome(self, task: str, key: str, lesson: str, *, success: bool, origin: str,
                       source: str = "evaluation") -> bool:
        """Count a distinct assessment of a procedure, never overriding a person's preference."""
        if source not in _OUTCOMES or type(success) is not bool:
            raise ValueError("Expected an evaluation or feedback with a boolean outcome")
        return self._save(_field(task, "task", 255), key, lesson, source, _field(origin, "origin", 255), "", success)

    def _save(self, scope: str, key: str, value: str, source: str, origin: str,
              when: str | None, success: bool | None) -> bool:
        key, value = _key(key), _field(value, "value", 500)
        if origin != "":
            origin = _field(origin, "origin", 255)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM memories WHERE scope=? AND key=?", (scope, key)).fetchone()
            if when is None:
                when = old["keywords"] if old else ""
            revision = 0
            if old:
                was_outcome = old["source"] in _OUTCOMES
                if success is not None and (not was_outcome or db.execute(
                        "SELECT 1 FROM episodes WHERE memory=? AND origin=?", (old["id"], origin)).fetchone()):
                    return False
                changed = (old["value"], old["keywords"], was_outcome) != (value, when, success is not None)
                revision = old["superseded"] + changed

            now = time.time()
            row = db.execute("""
                INSERT INTO memories(scope, key, value, source, origin, keywords, updated, superseded)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(scope, key) DO UPDATE SET
                    value=excluded.value, source=excluded.source, origin=excluded.origin,
                    keywords=excluded.keywords, updated=excluded.updated, superseded=excluded.superseded
                RETURNING id
            """, (scope, key, value, source, origin, when, now, revision)).fetchone()
            if success is not None:
                db.execute("INSERT OR IGNORE INTO lessons VALUES (?, ?, ?)", (row["id"], revision, value))
                db.execute("INSERT INTO episodes VALUES (?, ?, ?, ?, ?, ?)",
                           (row["id"], revision, source, origin, success, now))
            elif old and was_outcome:
                db.execute("DELETE FROM lessons WHERE memory=?", (row["id"],))
                db.execute("DELETE FROM episodes WHERE memory=?", (row["id"],))
            return True

    def history(self, task: str, key: str) -> list[dict]:
        """Inspect this task's last 20 assessments without adding obsolete lessons to context."""
        with closing(self._connect()) as db:
            rows = db.execute("""
                SELECT e.observed, e.origin, e.source, e.success, l.lesson, e.revision,
                       e.revision = m.superseded AS current
                FROM memories m JOIN episodes e ON m.id=e.memory
                LEFT JOIN lessons l ON e.memory=l.memory AND e.revision=l.revision
                WHERE m.scope=? AND m.key=? AND m.source IN ('evaluation', 'feedback')
                ORDER BY e.observed DESC, e.rowid DESC LIMIT 20
            """, (_field(task, "task", 255), _key(key)))
            return [dict(row, current=bool(row["current"]), success=bool(row["success"])) for row in rows]

    def forget(self, key: str, task: str | None = None) -> bool:
        """Delete the current value and all underlying observations in this scope."""
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM memories WHERE scope=? AND key=?", (_scope(task), _key(key))).rowcount > 0

    def _read(self, where: str = "", args: tuple = (), *, detailed: bool, limit: int | None = None) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute(f"""
                SELECT m.*, count(e.success) FILTER (WHERE e.success=1) AS successes,
                       count(e.success) FILTER (WHERE e.success=0) AS failures
                FROM memories m LEFT JOIN episodes e ON m.id=e.memory AND m.superseded=e.revision
                {where} GROUP BY m.id ORDER BY m.updated DESC, m.id DESC LIMIT ?
            """, (*args, limit if limit is not None else -1))
            return [_entry(row, detailed) for row in rows]

    def recall(self, task: str | None = None, query: str = "", *, detailed: bool = False) -> list[dict]:
        """Explicit literal search includes both scopes, even if one shadows the other."""
        query = query.casefold()
        return self._read("""WHERE scope IN ('', ?) AND
                          (instr(key, ?) OR instr(casefold(value), ?) OR instr(casefold(keywords), ?))""",
                          (_scope(task), query, query, query), detailed=detailed, limit=24)

    def entries(self, *, detailed: bool = False) -> list[dict]:
        """List all memories for the local settings view, most recently updated first."""
        return self._read(detailed=detailed)

    def context(self, task: str | None, request: str) -> list[dict]:
        """Select relevant evidence and one applicable preference per key for the prompt."""
        words = _words(request)
        chosen = {}
        for entry in self._read("WHERE scope IN ('', ?)", (_scope(task),), detailed=True):
            local = entry["scope"] != "global"
            when = entry["when"]
            matched = words & _words(when)
            relevance = 3 * len(words & _words(entry["key"])) + len(words & _words(entry["value"]))
            if when and when != "*" and not matched:
                continue
            if not when and not local and not relevance:
                continue
            # A task preference overrides a global default. An experiment never does.
            priority = (entry["kind"] == "preference", local)
            rank = (len(matched) + relevance, *priority, entry["updated"])
            key = entry["key"]
            if key not in chosen or priority > chosen[key][0]:
                chosen[key] = priority, rank, entry
        ranked = sorted(chosen.values(), key=lambda row: row[1], reverse=True)
        return [entry for _, _, entry in ranked[:24]]
