"""The notebook: everything learned about a place (an app and site, or an app and the kind of window a native game
shows), far beyond the few lessons every prompt gets, and the retrieval that picks the entries that matter now.

It is the same store as the lessons (lessons.py, <home>/lessons.json), in two tiers: "lesson" entries go into the
short block every prompt in their scope gets; "note" entries are retrieved per pass, ranked against what is on
screen (the window title, the element texts), the brain's own check line, the current sub-goal and the request.
Lessons you told it rank first. One store means one lifecycle (evidence, confirmations, retirement, Forget) and no
second copy of the same fact.

Ranking is lexical: BM25 (Robertson and Zaragoza, "The Probabilistic Relevance Framework: BM25 and Beyond", 2009;
k1 = 1.2, b = 0.75) over each entry's text, tags and topic. It needs no model call and no dependency, takes well under
a millisecond for a few hundred notes, and works on the little text a game screen has. `Ranker` is the interface: an
embedding ranker can replace BM25Ranker later without touching the callers.
"""

from __future__ import annotations

import json
import math
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

from wingman.lessons import (ACTIVE, LESSON, NOTE, RETIRED, STOPWORDS, Lesson, LessonStore, prompt_eligible,
                             site_matches, tokens)

K1, B = 1.2, 0.75
RELATIVE_FLOOR = 0.3      # an entry scoring under this share of the best one is not shown
MIN_SCORE = 0.2           # ... nor one under this absolute score (a single common word)
EXTRA_STOPWORDS = {"there", "here", "they", "them", "what", "will", "would", "should", "could", "have", "has", "had",
                   "been", "being", "were", "which", "while", "after", "before", "about", "into", "onto", "over",
                   "under", "more", "most", "less", "very", "just", "only", "also", "each", "every", "some", "any",
                   "click", "clicking", "press", "pressing", "button", "screen", "window", "now", "next", "then"}


def terms(text: str) -> list[str]:
    """Lower-case words of 2+ characters, minus stopwords, crudely stemmed ("fights" and "fighting" -> "fight")."""
    out = []
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(w) < 2 or w in STOPWORDS or w in EXTRA_STOPWORDS:
            continue
        for suffix, keep in (("ing", 5), ("ies", 4), ("es", 4), ("ed", 4), ("s", 3)):
            if w.endswith(suffix) and len(w) - len(suffix) >= keep - 1:
                w = w[: -len(suffix)] + ("y" if suffix == "ies" else "")
                break
        out.append(w)
    return out


class Ranker(Protocol):
    """Scores documents against a query: [(doc id, score)], best first, only those that match at all."""

    def rank(self, query: str, docs: Sequence[tuple[str, str]]) -> list[tuple[str, float]]: ...


class BM25Ranker:
    """Okapi BM25 over the documents given with each call (a scope's notes: small, so no persistent index)."""

    def __init__(self, k1: float = K1, b: float = B):
        self.k1, self.b = k1, b
        self._cache: tuple | None = None  # (docs signature, per-doc term counts, lengths, document frequencies)

    def _index(self, docs: Sequence[tuple[str, str]]):
        sig = tuple(docs)
        if self._cache is not None and self._cache[0] == sig:
            return self._cache[1:]
        counts, lengths, df = [], [], {}
        for _, text in docs:
            c: dict[str, int] = {}
            for t in terms(text):
                c[t] = c.get(t, 0) + 1
            counts.append(c)
            lengths.append(sum(c.values()))
            for t in c:
                df[t] = df.get(t, 0) + 1
        self._cache = (sig, counts, lengths, df)
        return counts, lengths, df

    def rank(self, query: str, docs: Sequence[tuple[str, str]]) -> list[tuple[str, float]]:
        if not docs:
            return []
        counts, lengths, df = self._index(docs)
        n, avg = len(docs), (sum(lengths) / len(lengths)) or 1.0
        q = set(terms(query))
        scored = []
        for (doc_id, _), c, length in zip(docs, counts, lengths):
            score = 0.0
            for t in q & c.keys():
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                tf = c[t]
                score += idf * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * length / avg))
            if score > 0:
                scored.append((doc_id, score))
        return sorted(scored, key=lambda x: -x[1])


@dataclass
class Retrieved:
    """What retrieval picked for one pass: prompt lines, the entries' ids and texts, their estimated tokens, and
    whether any is kept local (what a model writes from them is then local too: lessons.Lesson.seen_by)."""

    lines: list[str]
    ids: list[str]
    texts: list[str]
    tokens: int
    local: bool = False


def doc_text(l: Lesson) -> str:
    return " ".join([l.text, " ".join(l.tags), l.topic])


class Notebook:
    """Read side of the store for retrieval: the file is parsed again only when it changed on disk (by size and
    modification time), so a pass costs a stat and a ranking, not a JSON parse."""

    def __init__(self, store: LessonStore, ranker: Ranker | None = None):
        self.store = store
        self.ranker = ranker or BM25Ranker()
        self._lock = threading.Lock()
        self._sig: tuple | None = None
        self._entries: list[Lesson] = []

    def entries(self) -> list[Lesson]:
        try:
            st = self.store.path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return []
        with self._lock:
            if sig != self._sig:
                self._entries, self._sig = self.store.all(), sig
            return list(self._entries)

    def in_scope(self, app: str, site: str) -> list[Lesson]:
        """Entries that can be shown here: not retired, for this app (or every app), filed under this site or the
        whole app."""
        if not app:
            return []
        out = []
        for l in self.entries():
            if l.status == RETIRED or not prompt_eligible(l) and l.tier == LESSON:
                continue
            if l.app.lower() != app.lower() and not (l.app == "*" and l.status == ACTIVE):
                continue
            if site_matches(l.site, site):
                out.append(l)
        return out

    def has_notes(self, app: str, site: str) -> bool:
        """Something only retrieval would show here (a note, or a lesson beyond the always-shown block)."""
        return any(l.tier == NOTE for l in self.in_scope(app, site))

    def retrieve(self, app: str, site: str, query: Sequence[str], budget: int, limit: int = 12,
                 exclude: set[str] | frozenset = frozenset(), *, off_machine: bool) -> Retrieved:
        """The entries that matter for what is on screen now, within `budget` tokens: lessons you told it first (if
        the always-shown block did not have room for them), then the rest by rank against `query` (window title,
        screen texts, the check line, the sub-goal, the request). `exclude`: ids the prompt already shows. Each as
        the model the prompt is for may be told it (lessons.Lesson.seen_by)."""
        pool = [seen for l in self.in_scope(app, site)
                if l.id not in exclude and (seen := l.seen_by(off_machine)) is not None]
        if not pool or budget <= 0 or limit <= 0:
            return Retrieved([], [], [], 0)
        told = sorted((l for l in pool if l.told), key=lambda l: -(l.last_confirmed or l.created))
        rest = [l for l in pool if not l.told]
        ranked = self.ranker.rank(" ".join(q for q in query if q), [(l.id, doc_text(l)) for l in rest])
        best = ranked[0][1] if ranked else 0.0
        by_id = {l.id: l for l in rest}
        chosen = told + [by_id[i] for i, score in ranked if score >= max(MIN_SCORE, RELATIVE_FLOOR * best)]
        lines, ids, texts, used, local = [], [], [], 0, False
        for l in chosen:
            line = l.prompt_line()
            cost = tokens(line)
            if used + cost > budget:
                continue
            lines.append(line)
            ids.append(l.id)
            texts.append(l.text)
            local = local or l.local
            used += cost
            if len(lines) >= limit:
                break
        return Retrieved(lines, ids, texts, used, local)

    def summary(self) -> list[dict]:
        """Per scope: {"app", "site", "lessons", "notes", "told"} counts of what can still be shown, most first."""
        groups: dict[tuple[str, str], dict] = {}
        for l in self.entries():
            if l.status == RETIRED:
                continue
            g = groups.setdefault((l.app, l.site), {"app": l.app, "site": l.site, "lessons": 0, "notes": 0,
                                                    "told": 0})
            g["notes" if l.tier == NOTE else "lessons"] += 1
            g["told"] += int(l.told)
        return sorted(groups.values(), key=lambda g: (-(g["lessons"] + g["notes"]), g["app"].lower(), g["site"]))


_NOTEBOOKS: dict[str, Notebook] = {}


def notebook_for(home: Path) -> Notebook:
    """One Notebook per home (its parse cache is shared by every caller)."""
    key = str(Path(home).resolve())
    nb = _NOTEBOOKS.get(key)
    if nb is None:
        nb = _NOTEBOOKS[key] = Notebook(LessonStore(Path(home)))
    return nb


def sticky(shown: list[str], new: list[str], k: int = 3) -> bool:
    """Replace the notes a prompt shows with `new`? Only when at least half of the new top entries are not shown
    already: the notes sit in the prompt's stable part, and every change there costs a fresh read of it."""
    top = new[:k]
    if not top:
        return bool(shown)
    missing = [i for i in top if i not in shown]
    return len(missing) * 2 > len(top)


def describe(home: Path) -> str:
    """`wingman notebook`: per scope, what it knows, the strategy pages, and the last tracked numbers."""
    from wingman import strategy

    nb = notebook_for(home)
    lines = []
    groups = nb.summary()
    if not groups:
        lines.append("nothing in the notebook yet")
    for g in groups:
        where = g["site"] or "(whole app)"
        app = "any app" if g["app"] == "*" else g["app"]
        told = f", {g['told']} told by you" if g["told"] else ""
        lines.append(f"{app} · {where}: {g['lessons']} lessons, {g['notes']} notes{told}")
    pages = strategy.StrategyBook(home).all()
    if pages:
        lines.append("")
        lines.append("strategy pages")
        for page in pages:
            cur = page.current()
            if cur is None:
                continue
            rate = f", {cur.rate:.0f} {page.unit}/min over {cur.seconds / 60:.0f} min" if cur.seconds else ""
            lines.append(f"  {page.scope} · {page.goal_kind}: v{cur.v} of {len(page.versions)}{rate}")
            lines.append(f"    {cur.text}")
    state = Path(home) / "ongoing.json"
    if state.exists():
        try:
            data = json.loads(state.read_text())
            lines.append("")
            lines.append(f"unfinished long task: {data.get('goal', '')} (`wingman resume` continues it)")
            for name, t in (data.get("trackers") or {}).items():
                lines.append(f"  {name}: last {t.get('last')}, {t.get('rate', 0):.0f}/min")
        except (OSError, ValueError):
            pass
    lines.append("")
    lines.append(f"stored in {nb.store.path}")
    return "\n".join(lines)
