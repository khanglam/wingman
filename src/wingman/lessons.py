"""Lessons: short notes, learned from what happened in a run, that later runs on the same app and site are shown.

A lesson is grounded: it comes from a fact observed in the run (an action that was refused and the one that worked
instead, an action that changed nothing, a popup choice that worked, the text the verifier read as success), and it
keeps that evidence (the run and the events). The model only phrases facts; a lesson that names nothing from the run,
repeats what the engine already enforces, or talks about scripts or routines is rejected when it is saved.

Scope: app + site (the host in a browser, "*.ext" for a document window, "" for the whole app) + an optional task
kind. Only lessons in the current scope reach a prompt, most specific and most recently confirmed first, within a
token budget. A lesson gains a confirmation when its fact is seen again or when it was shown in a run that succeeded
(verified); one contradicted by a later run, used only in failed runs, or unused for STALE_DAYS is retired (kept in
the file, shown with `wingman memory --all`).

Two tiers in one store (the notebook, notebook.py): "lesson" entries compete for the short block every prompt in their
scope gets (MAX_ACTIVE_PER_APP per app, PROMPT_TOKENS); "note" entries are reached only by retrieval, ranked
against what is on screen (notebook.Notebook.retrieve), and are kept up to NOTES_PER_SCOPE per app and site. A lesson
pushed out of the per-app cap becomes a note instead of being retired. Notes come from long tasks' checkpoints (the
model's notes, which must cite what was observed), from facts read off the run, and from the advisor.

Stored in <home>/lessons.json as {"version": 3, "lessons": [...]}. Version 2 files load as they are (every entry is a
lesson). The old format (a list of {app, text, success, ts}) still loads: each becomes an "unverified" legacy lesson,
which reaches a prompt only if it names something specific (a quoted text, a site or a key combination) and passes the
same rules. Fields a file has that a Lesson does not (an older version's `local` and `cloud`) are ignored, and the
file is copied to <home>/.backup-<date>/ before the first save drops them (back_up_unknown).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

VERSION = 3
LESSON, NOTE = "lesson", "note"   # tiers: the always-shown block, or retrieved only (notebook.py)
PLAYBOOK = "playbook"      # what worked in a place, offered whole to the same kind of request there (playbook.py)
NOTES_PER_SCOPE = 400      # notes kept per app and site; past it the least used are retired
ACTIVE, UNVERIFIED, RETIRED = "active", "unverified", "retired"
PROMPT_TOKENS = 150         # lessons in one prompt, estimated at 4 characters a token
MAX_NEW_PER_RUN = 3
MAX_ACTIVE_PER_APP = 30
MAX_EVIDENCE = 5
STALE_DAYS = 90
FAILED_USES_TO_RETIRE = 3   # shown in this many failed runs and never in a successful one: retired
MERGE_SIMILARITY = 0.6      # word overlap (Jaccard) at which two lessons in one scope are the same lesson
ASK_SIMILARITY = 0.25       # ... between this and MERGE_SIMILARITY the model is asked, when there is one
MIN_CHARS, MAX_CHARS = 12, 220

# Rejected at save time. The engine already does these (the verifier checks completion, the executor picks the
# input method and refuses coordinates without a screenshot, the session stops on Esc and on repeats), or they are
# about the run's environment, not the app.
ENGINE_ADVICE = re.compile(
    r"\b(screenshots?|element ids?|accessibility tree|coordinates?|api keys?|credentials?|configuration|"
    r"retr(?:y|ies|ying)|esc|escape|interrupt|verify|verifying|confirm|confirming|make sure|double-check|"
    r"before claiming|assum(?:e|ing)|wait for the state|expected state)\b", re.IGNORECASE)
ROUTINE_TALK = re.compile(r"\b(scripts?|scripted|routines?|automat\w*|skills?|game logic|javascript|write code|"
                          r"move-by-move)\b", re.IGNORECASE)
# Something specific: a quoted text, a host, or a key combination. A legacy lesson needs one to reach a prompt.
SPECIFIC = re.compile(r"[“\"'‘][^“”\"'’]{2,}[”\"'’]|\b[a-z0-9-]+\.(?:com|org|net|io|dev|app|edu|gov|co)\b|"
                      r"\b(?:cmd|ctrl|option|alt|shift)\+\w+", re.IGNORECASE)
STOPWORDS = {"the", "and", "for", "with", "that", "this", "when", "then", "into", "from", "its", "it's", "are", "was",
             "not", "but", "you", "your", "use", "using", "instead", "rather", "than", "page", "app", "on", "in"}
POINTER_KINDS = {"click", "double_click", "right_click"}
ADDRESS_LABEL = re.compile(r"address|search bar|url|location|smart search|enter address", re.IGNORECASE)
TEXT_ROLES = {"AXTextField", "AXComboBox", "AXSearchField", "AXTextArea"}
DOC_EXT = re.compile(r"\.([A-Za-z0-9]{1,6})\b")
# Said or typed to Wingman: always a lesson, with or without a task running ("remember the login is at the bottom").
EXPLICIT = re.compile(r"^\s*(?:please\s+|ok(?:ay)?,?\s+|and\s+)?(?:remember(?:\s+that\b|\s+this(?=\s*[:;-]))?|note\s+that|make\s+a\s+note\s+that|"
                      r"next\s+time|from\s+now\s+on|in\s+future|in\s+the\s+future)\b[\s,:;-]*(?P<rest>.+)$",
                      re.IGNORECASE | re.DOTALL)
OWNER_BLOCK = (  # heads his told lessons in a step prompt and in the result check
    "THE OWNER'S STANDING INSTRUCTIONS (he told you these once; they are part of every request here and "
    "must be followed: it is NOT done unless the screen shows each one that applies to this request is met):")
TOLD = "told"               # source of a lesson you said or typed: ranked first, retired only by you
SHOWN = "shown"             # source of a lesson from what you showed it (live/demonstration.py): ranked as TOLD
SUPERSEDE_SIMILARITY = 0.5  # a later instruction from you this close to an earlier one in the same scope replaces it
ASK_SUPERSEDE = 0.25        # ... between this and SUPERSEDE_SIMILARITY the model is asked whether it is the same point
_LOCKS: dict[str, threading.Lock] = {}
QUOTED = re.compile(r"[“\"']([^“”\"']{3,80})[”\"']")
# A label in quotes: curly, double, or single where the quote is not an apostrophe ("doesn't" is not a quote)
QUOTED_LABEL = re.compile(r"“[^”]*”|\"[^\"]*\"|‘[^’]*’|(?<![\w'])'[^']{1,80}'(?!\w)")


@dataclass
class Lesson:
    id: str
    app: str
    text: str
    site: str = ""                       # host in a browser, "*.ext" for a document, "" for the whole app
    kind: str = ""                       # task kind, "" for any
    status: str = ACTIVE                 # active | unverified (legacy, unchecked) | retired
    source: str = "run"                  # run | told (you said or typed it) | shown (you showed it) | legacy | manual
    fact: dict | None = None             # {"type", "target", "value", "polarity"}: what it was derived from
    evidence: list = field(default_factory=list)  # [{"run", "at", "events": [...]}], newest last
    created: float = 0.0
    confirmed: int = 0                   # seen again, or shown in a run that succeeded (verified)
    misses: int = 0                      # shown in a run that failed
    last_confirmed: float | None = None
    last_used: float | None = None
    retired_why: str = ""
    tier: str = LESSON                   # lesson (the short block every prompt gets) | note (retrieved only) | playbook
    tags: list = field(default_factory=list)  # a few words it is about ("cave", "shop"), ranked with its text
    topic: str = ""                      # what part of the task it is about ("where to fight", "money")

    @property
    def success(self) -> bool:  # older callers
        return self.status == ACTIVE

    @property
    def ts(self) -> float:
        return self.created

    @property
    def scope(self) -> str:
        return " · ".join(p for p in (self.app, self.site, self.kind) if p)

    @property
    def told(self) -> bool:
        """It came from you, said, typed or shown: ranked first, and retired only by you."""
        return self.source in (TOLD, SHOWN)

    def touched(self) -> float:
        return max(self.created, self.last_confirmed or 0.0, self.last_used or 0.0)

    def prompt_line(self) -> str:
        where = self.site or self.app
        return self.text if where and where.lower() in self.text.lower() else f"({where}) {self.text}"


def back_up_unknown(path: Path, records: list, known: set[str], backup_dir: Path) -> None:
    """Before `path` is rewritten: when one of its records has a field this version does not know (and so would drop),
    copy the file into backup_dir, once."""
    target = backup_dir / path.name
    if target.exists() or not any(isinstance(r, dict) and set(r) - known for r in records):
        return
    backup_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target)


def explicit_lesson(text: str) -> str:
    """'remember that the login is at the bottom' -> 'The login is at the bottom'; "" if it does not start so."""
    m = EXPLICIT.match(text or "")
    rest = " ".join(m.group("rest").split()).strip(" .") if m else ""
    return (rest[:1].upper() + rest[1:] + ".") if len(rest) >= 3 else ""


def lesson_id(app: str, site: str, text: str) -> str:
    return hashlib.sha1(f"{app.lower()}|{site.lower()}|{text.lower()}".encode()).hexdigest()[:8]


def tokens(text: str) -> int:
    return len(text) // 4 + 2


# ---------------------------------------------------------------------------------------------- scope


def host_of(value: str) -> str:
    """'https://www.humanbenchmark.com/tests/x' or 'data.bangtech.com/algorithm' -> the host, without www."""
    v = (value or "").strip()
    if not v or " " in v:
        return ""
    host = (urlsplit(v if "://" in v else f"//{v}").hostname or "").lower()
    host = host.removeprefix("www.")
    return host if "." in host and re.fullmatch(r"[a-z0-9.-]+", host) else ""


def address_of(obs) -> str:
    """The text of a browser window's address field, "" when it is not a browser or has none."""
    if obs is None or getattr(obs, "page", None) is None:
        return ""
    return next((e.value for e in getattr(obs, "elements", [])
                 if e.role in TEXT_ROLES and ADDRESS_LABEL.search(e.label or "")), "")


def site_of(obs, window_title: str = "") -> str:
    """Where in the app an observation is: the page's host in a browser (read from its address field), "*.ext" for a
    window showing a document with an extension, else "" (the whole app)."""
    if obs is not None and getattr(obs, "page", None) is not None:
        return host_of(address_of(obs))
    m = DOC_EXT.search(window_title or "")
    return f"*.{m.group(1).lower()}" if m and not m.group(1).isdigit() else ""


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def local_place(value: str) -> str:
    """A page served from this Mac ('127.0.0.1:8123/pages/x.html?seed=3') -> host plus path without the port or query
    ('127.0.0.1/pages/x.html'): a local server picks a new port every run, and its pages are told apart by path.
    "" for any other address."""
    v = (value or "").strip()
    if not v or " " in v:
        return ""
    try:
        parts = urlsplit(v if "://" in v else f"//{v}")
        host = (parts.hostname or "").lower()
    except ValueError:
        return ""
    if host not in LOCAL_HOSTS:
        return ""
    path = re.sub(r"[^A-Za-z0-9._~/-]", "", parts.path).rstrip("/")
    return f"{host}{path}"


def lesson_site(obs, window_title: str = "") -> str:
    """Where a lesson is filed and looked up: site_of, except that a page from this Mac is keyed by host and path
    (local_place), not by the bare host every local test page shares (or none at all, for "localhost")."""
    return local_place(address_of(obs)) or site_of(obs, window_title)


def window_kind(title: str) -> str:
    """What kind of window a native app shows, from its title without numbers, counters or punctuation ("Save 3 -
    Forest (Day 12)" -> "save forest day"): the notebook's scope for a native game, where there is no site."""
    words = [w for w in re.findall(r"[a-z]+", (title or "").lower()) if len(w) > 1][:5]
    return "window:" + " ".join(words) if words else ""


def scope_site(obs, window_title: str = "") -> str:
    """The notebook's place for an observation: the site (host, "*.ext"), else the kind of window a native app
    shows (window_kind), else "" (the whole app)."""
    site = lesson_site(obs, window_title)
    if site or (obs is not None and getattr(obs, "page", None) is not None):
        return site
    return window_kind(window_title)


def site_matches(lesson_site: str, site: str) -> bool:
    if not lesson_site:
        return True
    return bool(site) and (site == lesson_site or site.endswith("." + lesson_site)
                           or site.startswith(lesson_site + "/"))  # a host's lesson holds on its local pages


# ---------------------------------------------------------------------------------------------- rules


def rejection(text: str, anchors: list[str] | None = None) -> str:
    """Why a lesson must not be saved, or "". With `anchors`, it must name at least one of them verbatim."""
    t = " ".join((text or "").split())
    if not (MIN_CHARS <= len(t) <= MAX_CHARS):
        return "empty or too long"
    bare = QUOTED_LABEL.sub("", t)  # a quoted label ("Confirm", 'Retry', the key 'Escape') is not advice
    if m := ROUTINE_TALK.search(bare):
        return f"about scripts or routines ({m.group(0)!r}); the agent steps through the screen"
    if m := ENGINE_ADVICE.search(bare):
        return f"advice the engine already enforces ({m.group(0)!r})"
    if anchors is not None:
        flat = _plain(t)
        if not any(a and _plain(a) in flat for a in anchors):
            return "names nothing observed in the run"
    return ""


def _plain(s: str) -> str:
    return " ".join(re.sub(r"[“”\"'‘’]", "", s).lower().split())


def plain_words(s: str) -> str:
    """Lower case, no quotes, single spaces: for "is this text in that one" checks."""
    return _plain(s)


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", _plain(s)) if len(w) >= 3 and w not in STOPWORDS}


def similarity(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / len(wa | wb) if wa and wb else 0.0


def prompt_eligible(l: Lesson) -> bool:
    if l.status == ACTIVE:
        return True
    return l.status == UNVERIFIED and bool(SPECIFIC.search(l.text)) and not rejection(l.text)


# ---------------------------------------------------------------------------------------------- facts from a run


@dataclass
class Step:
    """One action of a task, as the step loop did it (SkillDriver.record), with whether the screen changed after."""

    n: int
    app: str
    site: str
    kind: str
    target: str = ""                     # the element's label or value, "" if none
    point: bool = False                  # a click at a point with no element under it
    text: str = ""                       # what was typed or chosen
    outcome: str = "ok"
    foreground: bool = False             # it used your cursor or keyboard
    changed: bool | None = None          # the screen changed after it (None: not known)
    said: str = ""                       # the action in plain words with its keys ("press right for 0.8s"): playbooks

    @property
    def ok(self) -> bool:
        return self.outcome == "ok" or self.outcome.startswith("ok ")

    def phrase(self) -> str:
        verb = {"click": "clicking", "double_click": "double-clicking", "right_click": "right-clicking",
                "select": "choosing", "type": "typing into", "key": "pressing", "scroll": "scrolling"}.get(
            self.kind, self.kind)
        if self.kind == "select":
            return f"choosing “{self.text}” in “{self.target}”" if self.target else f"choosing “{self.text}”"
        if self.target:
            return f"{verb} “{self.target}”"
        if self.point:
            return f"{verb} a point inside the page"
        return verb

    def event(self) -> str:
        changed = {True: ", screen changed", False: ", nothing changed", None: ""}[self.changed]
        return f"action {self.n}: {self.phrase()} -> {self.outcome[:120]}{changed}"


@dataclass
class RunFacts:
    """What learning needs from a finished task."""

    run: str
    app: str
    goal: str
    success: bool                        # verified (or claimed where nothing can verify)
    outcome: str = ""
    steps: list[Step] = field(default_factory=list)
    evidence: str = ""                   # the verifier's evidence for success
    final_texts: list[str] = field(default_factory=list)  # texts on screen at the end
    window_title: str = ""
    site: str = ""                       # where it ended
    shown: list[str] = field(default_factory=list)  # ids of lessons shown in its prompts
    told: list[tuple[str, int]] = field(default_factory=list)  # (lesson id, actions before it) you told it mid-run
    corrected: bool = False              # a claim was rejected, or it started over or redid a step
    final: bool = True                   # the end-of-task review; False: a slice learned mid-task (a milestone)


def _where(app: str, site: str) -> str:
    return f"On {site}" if site and not site.startswith("*.") else f"In {app}"


def derive_facts(run: RunFacts) -> list[dict]:
    """Facts observed in the run, newest kinds of evidence first. Each: type, app, site, target, value, polarity
    (+1 works, -1 does not), anchors (what a phrasing must keep), template (a plain phrasing), events."""
    facts: list[dict] = []
    steps = [s for s in run.steps if s.app]

    def add(type_, s: Step, target: str, value: str, polarity: int, template: str, events: list[str],
            anchors: list[str]) -> None:
        key = (type_, s.app.lower(), s.site, target.lower(), value.lower())
        if any(f["key"] == key for f in facts):
            return
        facts.append({"key": key, "type": type_, "app": s.app, "site": s.site, "target": target, "value": value,
                      "polarity": polarity, "template": template, "events": events,
                      "anchors": [a for a in anchors if a]})

    # 1. refused or failed, then something else worked on the same app and site
    for i, bad in enumerate(steps):
        if bad.ok:
            continue
        family = POINTER_KINDS if bad.kind in POINTER_KINDS else {bad.kind}
        good = next((s for s in steps[i + 1:i + 4] if s.ok and s.changed is not False and s.kind in family
                     and (s.app, s.site) == (bad.app, bad.site) and (s.target or s.point)), None)
        if good is None or (good.target and good.target == bad.target):
            continue
        cursor = " (it used the real cursor)" if good.foreground else ""
        text = f"{_where(good.app, good.site)}, {good.phrase()} works{cursor}"
        add("worked", good, good.target or "(point)", good.text, 1, text, [bad.event(), good.event()],
            [good.target] if good.target else [good.site])
    # 2. the same action on the same element changed nothing, twice or more
    seen: dict[tuple, list[Step]] = {}
    for s in steps:
        if s.ok and s.changed is False and s.target and s.kind not in ("wait", "type"):
            seen.setdefault((s.app, s.site, s.kind, s.target), []).append(s)
    for group in seen.values():
        if len(group) >= 2:
            s = group[0]
            add("no_effect", s, s.target, s.text, -1, f"{_where(s.app, s.site)}, {s.phrase()} changes nothing",
                [g.event() for g in group[:3]], [s.target])
    # 3. a click at a point where no element was listed worked (a canvas or a custom control)
    for s in steps:
        if s.ok and s.point and s.changed and s.site and not s.site.startswith("*."):
            cursor = " with the real cursor" if s.foreground else ""
            add("worked", s, "(point)", "", 1, f"On {s.site}, the active area lists no element; clicking a point "
                                               f"inside it works{cursor}", [s.event()], [s.site])
            break
    # 4. a choice in a popup that worked
    for s in steps:
        if s.ok and s.kind == "select" and s.target and s.text:
            add("control", s, s.target, s.text, 1, f"{_where(s.app, s.site)}, the “{s.target}” popup offers "
                                                    f"“{s.text}”", [s.event()], [s.target])
    # 5. the text the verifier read as success (only from a verified success)
    if run.success and run.evidence and (run.app or steps):
        last = steps[-1] if steps else Step(0, run.app, run.site, "")
        anchor = Step(0, last.app or run.app, run.site or last.site, "")
        for text in success_texts(run):
            add("success_text", anchor, text, "", 1, f"{_where(anchor.app, anchor.site)}, “{text}” is shown once "
                                                     f"it is done", [f"verifier: {run.evidence[:200]}"], [text])
    for f in facts:
        f.pop("key")
    return facts


def worth_learning(run: RunFacts, facts: list[dict]) -> list[dict]:
    """The facts a run may add as new lessons: none from a run that went straight through (nothing was learned),
    from a failed run only what failed and what then got past it (not guesses at why it stalled), and never one that
    carries the task's own typed text."""
    if (run.success and not run.told and not run.corrected
            and all(s.ok and s.changed is not False for s in run.steps)):
        return []
    if not run.success:
        facts = [f for f in facts if f["type"] == "worked"]
    return [f for f in facts if not typed_in(f["template"], run)]


def typed_in(text: str, run: RunFacts) -> bool:
    """Does a lesson carry the task's own typed text (the note it wrote, not a fact about the app)?"""
    flat = _plain(text)
    return any(len(t) >= 3 and t in flat for t in (_plain(s.text) for s in run.steps if s.kind == "type"))


def success_texts(run: RunFacts, limit: int = 2) -> list[str]:
    """Texts the verifier quoted as its evidence of success that are not the request's own words, a window title,
    a URL, or a number read off this run (a time, a count)."""
    goal, title = _plain(run.goal), _plain(run.window_title)
    quoted = [q.strip() for q in QUOTED.findall(run.evidence)]
    on_screen = [t for t in run.final_texts if 3 <= len(t) <= 80 and t in run.evidence]
    out: list[str] = []
    for t in on_screen + quoted:
        p = _plain(t)
        if (not p or re.search(r"\d", p) or p in goal or (title and (p in title or title in p))
                or p == _plain(run.app) or typed_in(t, run) or host_of(t) or any(_plain(o) == p for o in out)):
            continue
        out.append(t)
    return out[:limit]


# ---------------------------------------------------------------------------------------------- the store


@dataclass
class Learned:
    added: list[Lesson] = field(default_factory=list)
    confirmed: list[Lesson] = field(default_factory=list)
    retired: list[Lesson] = field(default_factory=list)
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (text, why)

    def lines(self) -> list[str]:
        """Short lines for the session to show at the end of a task."""
        out = [f"+ {l.text}" for l in self.added]
        out += [f"✓ {l.text} (confirmed {l.confirmed}×)" for l in self.confirmed]
        out += [f"- {l.text} ({l.retired_why})" for l in self.retired]
        return out


class LessonStore:
    def __init__(self, home: Path, clock: Callable[[], float] = time.time):
        self.home = Path(home)
        self.path = self.home / "lessons.json"
        self.clock = clock
        self.lock = _LOCKS.setdefault(str(self.path), threading.Lock())  # the learner and a "noted" thread

    # ----------------------------------------------------------------- load / save

    def all(self) -> list[Lesson]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        items = data.get("lessons", []) if isinstance(data, dict) else data if isinstance(data, list) else []
        out = []
        for d in items:
            if not isinstance(d, dict) or not d.get("text"):
                continue
            if "id" not in d:  # the first format: {app, text, success, ts}
                app, text = str(d.get("app", "*")), " ".join(str(d["text"]).split())
                ok = d.get("success", True)
                out.append(Lesson(id=lesson_id(app, "", text), app=app, text=text,
                                  status=UNVERIFIED if ok else RETIRED, source="legacy",
                                  created=float(d.get("ts") or 0.0),
                                  retired_why="" if ok else "a model's note after a failed run, never checked"))
                continue
            known = {k: d[k] for k in Lesson.__dataclass_fields__ if k in d}
            out.append(Lesson(**known))
        return out

    def save(self, lessons: list[Lesson]) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            data = None
        records = data.get("lessons", []) if isinstance(data, dict) else data if isinstance(data, list) else []
        back_up_unknown(self.path, records, set(Lesson.__dataclass_fields__),
                        self.home / f".backup-{time.strftime('%Y%m%d')}")
        fd, tmp = tempfile.mkstemp(dir=self.home, prefix=".lessons.", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump({"version": VERSION, "lessons": [asdict(l) for l in lessons]}, f, indent=1,
                      ensure_ascii=False)
        os.replace(tmp, self.path)

    # ----------------------------------------------------------------- reading for a prompt

    def for_prompt(self, app: str, site: str = "", kind: str = "", budget: int = PROMPT_TOKENS,
                   limit: int = 8) -> list[Lesson]:
        """Lessons for this app, site and task kind: the most specific first (this site, then the whole app), then
        the most recently confirmed; within `budget` tokens. Legacy lessons with nothing specific in them are left
        out, and so is anything filed under another site."""
        if not app:
            return []
        now = self.clock()
        picked = [l for l in self.all() if l.tier == LESSON and prompt_eligible(l) and not self._stale(l, now)
                  and (l.app.lower() == app.lower() or (l.app == "*" and l.status == ACTIVE))
                  and site_matches(l.site, site) and (not l.kind or l.kind == kind)]
        picked.sort(key=lambda l: (l.told, bool(l.site), bool(l.kind), l.status == ACTIVE, l.app != "*",
                                   l.last_confirmed or 0.0, l.confirmed, l.created), reverse=True)
        out, used, seen = [], 0, set()
        for l in picked:
            if _plain(l.text) in seen:
                continue
            cost = tokens(l.prompt_line())
            if used + cost > budget and out:
                continue
            out.append(l)
            used += cost
            seen.add(_plain(l.text))
            if len(out) >= limit:
                break
        return out

    # ----------------------------------------------------------------- changing

    def add(self, app: str, texts: list[str], success: bool = True, site: str = "", source: str = "manual") -> int:
        """Lessons given directly (no run behind them): unchecked against a run, but the rules still apply to a
        failed run's. Exact duplicates in the same scope are skipped."""
        with self.lock:
            return self._add(app, texts, success, site, source)

    def _add(self, app: str, texts: list[str], success: bool, site: str, source: str) -> int:
        lessons, added, now = self.all(), 0, self.clock()
        known = {(l.app.lower(), l.site, _plain(l.text)) for l in lessons}
        for t in texts:
            t = " ".join(str(t).split())
            if not t or len(t) > 300 or (app.lower(), site, _plain(t)) in known:
                continue
            lessons.append(Lesson(id=lesson_id(app, site, t), app=app, site=site, text=t, source=source,
                                  status=ACTIVE if success else UNVERIFIED, created=now))
            known.add((app.lower(), site, _plain(t)))
            added += 1
        if added:
            self.save(lessons)
        return added

    def tell(self, app: str, site: str, text: str, utterance: str, run: str = "", events: list[str] | None = None,
             same_point: Callable[[str, str], bool] | None = None, source: str = TOLD) -> tuple[Lesson, list[Lesson]]:
        """A lesson you said or typed (source TOLD), or one worded from what you showed it (SHOWN). It is never retired
        by a run: only a later one from you on the same point (same scope; word overlap, the model breaking ties)
        replaces it, or `wingman memory forget`. Returns (the lesson, the ones it replaced)."""
        with self.lock:
            lessons, now = self.all(), self.clock()
            text = " ".join(text.split())[:300]
            replaced = []
            for l in lessons:
                if not l.told or l.status == RETIRED or l.app.lower() != app.lower() or l.site != site:
                    continue
                score = similarity(l.text, text)
                hit = score >= SUPERSEDE_SIMILARITY or _plain(l.text) == _plain(text)
                if not hit and score >= ASK_SUPERSEDE and same_point is not None:
                    try:
                        hit = bool(same_point(l.text, text))
                    except Exception:  # noqa: BLE001
                        hit = False
                if hit:
                    l.status, l.retired_why = RETIRED, f"replaced by what you said later: {text[:80]}"
                    replaced.append(l)
            lesson = Lesson(id=lesson_id(app, site, f"{text}|{now}"), app=app, site=site, text=text, source=source,
                            created=now, last_confirmed=now, evidence=[{"run": run, "at": round(now, 3),
                                                                        "said": utterance, "events": list(events or [])}])
            lessons.append(lesson)
            self.save(lessons)
            return lesson, replaced

    def add_evidence(self, lesson_id_: str, events: list[str]) -> None:
        """What was done after you said it (the end of the task it was said in)."""
        if not events:
            return
        with self.lock:
            lessons = self.all()
            hit = next((l for l in lessons if l.id == lesson_id_), None)
            if hit is not None and hit.evidence:
                hit.evidence[-1]["then"] = list(events)
                self.save(lessons)

    def forget(self, lesson_id_: str) -> Lesson | None:
        with self.lock:
            return self._forget(lesson_id_)

    def _forget(self, lesson_id_: str) -> Lesson | None:
        lessons = self.all()
        hit = next((l for l in lessons if l.id == lesson_id_ or (len(lesson_id_) >= 4 and l.id.startswith(lesson_id_))),
                   None)
        if hit is not None:
            self.save([l for l in lessons if l is not hit])
        return hit

    def learn(self, run: RunFacts, phrase=None, same=None) -> Learned:
        with self.lock:
            return self._learn(run, phrase, same)

    def _learn(self, run: RunFacts, phrase: Callable[[RunFacts, list[dict]], dict[int, str]] | None = None,
              same: Callable[[str, str], bool] | None = None) -> Learned:
        """After a task: credit the lessons it was shown, retire contradicted and stale ones, and add lessons for
        the facts observed in it (phrased by `phrase` when given, else from the fact's template)."""
        now, out = self.clock(), Learned()
        lessons = self.all()
        by_id = {l.id: l for l in lessons}
        # 1. the lessons it was shown
        for lid in dict.fromkeys(run.shown):
            l = by_id.get(lid)
            if l is None or l.status == RETIRED:
                continue
            l.last_used = now
            if run.success:
                l.confirmed += 1
                l.last_confirmed = now
                if l.status == UNVERIFIED:
                    l.status, l.retired_why = ACTIVE, ""
                out.confirmed.append(l)
            else:
                l.misses += 1
                if l.misses >= FAILED_USES_TO_RETIRE and l.confirmed == 0 and not l.told:
                    self._retire(l, f"shown in {l.misses} failed runs and no successful one", out)
        # 2. facts: seen again (confirmed), contradicting (retire the old), or new
        facts = derive_facts(run)
        new: list[dict] = []
        for f in facts:
            same_scope = [l for l in lessons if l.status != RETIRED and l.fact and l.tier != PLAYBOOK
                          and l.app.lower() == f["app"].lower()
                          and l.site == f["site"] and l.fact.get("target", "").lower() == f["target"].lower()]
            for l in same_scope:
                if l.fact.get("polarity") != f["polarity"] and l.fact.get("type") != "control":
                    self._retire(l, f"contradicted in run {run.run}: {f['events'][-1][:100]}", out)
            again = next((l for l in same_scope if l.status != RETIRED and l.fact.get("type") == f["type"]
                          and l.fact.get("value", "").lower() == f["value"].lower()), None)
            if again is not None:
                if not any(e.get("run") == run.run for e in again.evidence) or (run.final and run.success):
                    self._confirm(again, run, f, now, out)  # learned earlier in this run: only a good end confirms it
            else:
                new.append(f)
        new = worth_learning(run, new)[:MAX_NEW_PER_RUN]
        phrased: dict[int, str] = {}
        if new and phrase is not None:
            try:
                phrased = phrase(run, new) or {}
            except Exception:  # noqa: BLE001 - the templates are the fallback
                phrased = {}
        for i, f in enumerate(new, start=1):
            text, why = self._phrasing(phrased.get(i, ""), f, out)
            if text and typed_in(text, run):
                text, why = "", "carries the task's own typed text"
            if not text:
                out.rejected.append((f["template"], why))
                continue
            twin = self._twin(lessons, f, text, same)
            if twin is not None:
                self._confirm(twin, run, f, now, out)
                continue
            l = Lesson(id=lesson_id(f["app"], f["site"], text), app=f["app"], site=f["site"], text=text,
                       fact={k: f[k] for k in ("type", "target", "value", "polarity")},
                       evidence=[{"run": run.run, "at": round(now, 3), "events": f["events"]}], created=now)
            lessons.append(l)
            out.added.append(l)
        # 3. housekeeping: stale, and too many for one app
        for l in lessons:
            if l.status != RETIRED and self._stale(l, now):
                self._retire(l, f"not used or confirmed in {STALE_DAYS} days", out)
        demoted = cap_tiers(lessons, out)
        if run.shown or out.added or out.confirmed or out.retired or demoted:
            self.save(lessons)
        return out

    # ----------------------------------------------------------------- the notebook tier

    def add_note(self, app: str, site: str, text: str, tags: list[str] | None = None, topic: str = "",
                 source: str = "note", run: str = "", events: list[str] | None = None,
                 same: Callable[[str, str], bool] | None = None) -> tuple[Lesson | None, bool]:
        """A note for the notebook tier: (the note, True) when new, (the entry it repeats, False) when one in the
        same scope already says it (word overlap, `same` breaking ties), which is then confirmed. (None, False) if
        it breaks the rules (lessons.rejection)."""
        text = " ".join((text or "").split())
        if rejection(text):
            return None, False
        with self.lock:
            lessons, now = self.all(), self.clock()
            evidence = {"run": run, "at": round(now, 3), "events": list(events or [])[:6]}
            fact = {"app": app, "site": site}
            twin = self._twin(lessons, fact, text, same)
            if twin is not None:
                twin.confirmed += 1
                twin.last_confirmed = now
                twin.evidence = (twin.evidence + [evidence])[-MAX_EVIDENCE:]
                twin.tags = list(dict.fromkeys([*twin.tags, *(tags or [])]))[:8]
                self.save(lessons)
                return twin, False
            note = Lesson(id=lesson_id(app, site, text), app=app, site=site, text=text, source=source, tier=NOTE,
                          tags=[str(t)[:30] for t in (tags or [])][:8], topic=topic[:60], created=now,
                          evidence=[evidence])
            lessons.append(note)
            cap_tiers(lessons, Learned())
            self.save(lessons)
            return note, True

    def touch(self, confirm: list[str] = (), retire: dict[str, str] | None = None, used: list[str] = (),
              run: str = "") -> tuple[list[Lesson], list[Lesson]]:
        """Confirm, retire (never one you told it) and mark as used entries by id. Returns (confirmed, retired)."""
        retire = retire or {}
        if not (confirm or retire or used):
            return [], []
        with self.lock:
            lessons, now = self.all(), self.clock()
            confirmed, retired = [], []
            for l in lessons:
                if l.status == RETIRED:
                    continue
                if l.id in retire and not l.told:
                    l.status, l.retired_why = RETIRED, f"retired at a checkpoint: {retire[l.id][:100]}"
                    retired.append(l)
                    continue
                if l.id in confirm:
                    l.confirmed += 1
                    l.last_confirmed = now
                    if l.status == UNVERIFIED:
                        l.status = ACTIVE
                    if run:
                        l.evidence = (l.evidence + [{"run": run, "at": round(now, 3), "events": ["confirmed at a "
                                                                                                "checkpoint"]}])[-MAX_EVIDENCE:]
                    confirmed.append(l)
                if l.id in used:
                    l.last_used = now
            self.save(lessons)
            return confirmed, retired

    def forget_scope(self, app: str, site: str | None = None) -> int:
        """Delete every lesson and note of an app (and site, when given): Settings' Reset. Returns how many."""
        with self.lock:
            lessons = self.all()
            keep = [l for l in lessons if not (l.app.lower() == app.lower() and (site is None or l.site == site))]
            if len(keep) != len(lessons):
                self.save(keep)
            return len(lessons) - len(keep)

    def _phrasing(self, proposed: str, f: dict, out: Learned) -> tuple[str, str]:
        proposed = " ".join((proposed or "").split()).strip('"')
        if proposed:
            why = rejection(proposed, f["anchors"])
            if not why:
                return proposed, ""
            out.rejected.append((proposed, why))
        why = rejection(f["template"], f["anchors"])
        return ("", why) if why else (f["template"], "")

    @staticmethod
    def _twin(lessons: list[Lesson], f: dict, text: str, same: Callable[[str, str], bool] | None) -> Lesson | None:
        """An existing lesson in the same scope that says the same: by word overlap, the model breaking ties."""
        best, score = None, 0.0
        for l in lessons:
            if l.status == RETIRED or l.tier == PLAYBOOK or l.app.lower() != f["app"].lower() or l.site != f["site"]:
                continue
            s = similarity(l.text, text)
            if s > score:
                best, score = l, s
        if best is None or score < ASK_SIMILARITY:
            return None
        if score >= MERGE_SIMILARITY:
            return best
        try:
            return best if same is not None and same(best.text, text) else None
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _confirm(l: Lesson, run: RunFacts, f: dict, now: float, out: Learned) -> None:
        l.confirmed += 1
        l.last_confirmed = now
        if l.status == UNVERIFIED:
            l.status, l.retired_why = ACTIVE, ""
        l.evidence = (l.evidence + [{"run": run.run, "at": round(now, 3), "events": f["events"]}])[-MAX_EVIDENCE:]
        if l not in out.confirmed:
            out.confirmed.append(l)

    @staticmethod
    def _retire(l: Lesson, why: str, out: Learned) -> None:
        l.status, l.retired_why = RETIRED, why
        if l in out.confirmed:
            out.confirmed.remove(l)
        if l not in out.retired:
            out.retired.append(l)

    @staticmethod
    def _stale(l: Lesson, now: float) -> bool:
        return l.status != RETIRED and not l.told and now - l.touched() > STALE_DAYS * 86400


def cap_tiers(lessons: list[Lesson], out: Learned) -> int:
    """Keep the tiers within their caps: past MAX_ACTIVE_PER_APP active lessons for an app the least used become notes
    (still retrievable), and past NOTES_PER_SCOPE notes in one app and site the least used are retired. Lessons you
    told it are never moved or retired. Returns how many were demoted."""
    per_app: dict[str, list[Lesson]] = {}
    for l in lessons:
        if l.status == ACTIVE and not l.told and l.tier == LESSON:
            per_app.setdefault(l.app.lower(), []).append(l)
    demoted = 0
    for group in per_app.values():
        group.sort(key=lambda l: (l.confirmed, l.touched()), reverse=True)
        for l in group[MAX_ACTIVE_PER_APP:]:
            l.tier = NOTE
            demoted += 1
    per_scope: dict[tuple[str, str], list[Lesson]] = {}
    for l in lessons:
        if l.status != RETIRED and not l.told and l.tier == NOTE:
            per_scope.setdefault((l.app.lower(), l.site), []).append(l)
    for group in per_scope.values():
        group.sort(key=lambda l: (l.confirmed, l.touched()), reverse=True)
        for l in group[NOTES_PER_SCOPE:]:
            LessonStore._retire(l, f"more than {NOTES_PER_SCOPE} notes here; it was used least", out)
    return demoted


# ---------------------------------------------------------------------------------------------- seeing them


def summary(home: Path, include_all: bool = False, clock: Callable[[], float] = time.time) -> list[dict]:
    """Lessons grouped by app, then site, for `wingman memory` and the UI:
    [{"app": "Google Chrome", "sites": [{"site": "humanbenchmark.com", "lessons": [{"id", "text", "status",
    "confirmed", "misses", "last_used", "last_confirmed", "created", "retired_why", "in_prompts"}]}]}].
    Sites in alphabetical order with the whole app ("") last; lessons most confirmed first. Without include_all,
    only lessons that can reach a prompt."""
    now = clock()
    groups: dict[str, dict[str, list[dict]]] = {}
    for l in LessonStore(home, clock).all():
        eligible = prompt_eligible(l) and not LessonStore._stale(l, now)
        if not include_all and not eligible:
            continue
        groups.setdefault(l.app, {}).setdefault(l.site, []).append({
            "id": l.id, "text": l.text, "status": l.status, "confirmed": l.confirmed, "misses": l.misses,
            "last_used": l.last_used, "last_confirmed": l.last_confirmed, "created": l.created,
            "retired_why": l.retired_why, "in_prompts": eligible, "source": l.source,
            "told": l.told, "tier": l.tier, "tags": list(l.tags)})
    out = []
    for app in sorted(groups, key=lambda a: (a == "*", a.lower())):
        sites = groups[app]
        out.append({"app": app, "sites": [
            {"site": s, "lessons": sorted(sites[s], key=lambda d: (not d["told"], -d["confirmed"],
                                                          -(d["last_used"] or d["created"])))}
            for s in sorted(sites, key=lambda s: (s == "", s))]})
    return out


def ago(ts: float | None, now: float) -> str:
    if not ts:
        return "never"
    s = max(0.0, now - ts)
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if s >= n:
            return f"{int(s // n)} {unit} ago"
    return "just now"


def format_summary(groups: list[dict], path: Path, include_all: bool = False, hidden: int = 0,
                   now: float | None = None) -> str:
    now = time.time() if now is None else now
    if not groups:
        lines = ["no lessons yet: they are learned in `wingman live` from what happens in each task"]
    else:
        lines = []
        for g in groups:
            lines.append("any app" if g["app"] == "*" else g["app"])
            for s in g["sites"]:
                lines.append(f"  {s['site'] or '(whole app)'}")
                for d in s["lessons"]:
                    tag = "" if d["status"] == ACTIVE else f" [{d['status']}" + (
                        f": {d['retired_why']}" if d["retired_why"] else "") + "]"
                    if d["status"] == UNVERIFIED and not d["in_prompts"]:
                        tag = tag[:-1] + ", not shown to the model]"
                    who = ("shown by you" if d["source"] == SHOWN else "told by you") if d["told"] else \
                        f"confirmed {d['confirmed']}×"
                    who += " · note" if d.get("tier") == NOTE else " · playbook" if d.get("tier") == PLAYBOOK else ""
                    lines.append(f"    {d['id']}  {who}, used {ago(d['last_used'], now)}  {d['text']}{tag}")
    lines.append("")
    lines.append(f"stored in {path}")
    if hidden and not include_all:
        lines.append(f"{hidden} more (retired, or unverified and not shown to the model): wingman memory --all")
    return "\n".join(lines)
