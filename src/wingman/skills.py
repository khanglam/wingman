"""Skills: what Wingman has learned to do without asking a model at every step.

A macro is a recorded run that worked, replayed step by step at machine speed (targets are found again by role
and label, `{param}` placeholders are filled in). A routine is a small program a model wrote (routines.py).
Both run against a World. Each skill is one JSON file under ~/.wingman/skills/, with its track record: a skill
that failed three verified runs in a row is disabled until it is rewritten.
"""

from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from wingman.actions import Action
from wingman.grounding import find_targets
from wingman.lessons import ADDRESS_LABEL, host_of, site_matches
from wingman.routines import run_routine
from wingman.runner import succeeded
from wingman.world import Halt, Locator, World

KINDS = ("macro", "routine")
NOTHING_DONE = ("the screen already showed a finished state before your program did anything; it took no action. "
                "Start a new round first (use the restart/reset/new game control on screen), then do the task.")
DISABLE_AFTER = 3
BACKFILL_CACHE = "skills-site-backfill.json"  # in the home: the run logs last read for sites, and what stayed unknown
HISTORY_KEEP = 3
SCORES_KEEP = 20
_PARAM = re.compile(r"\{(\w+)\}")
_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = {"a", "an", "the", "to", "in", "on", "of", "for", "and", "with", "my", "me", "it", "please", "then",
              "into", "at", "is", "that", "this", "i", "you", "can"}


@dataclass
class Skill:
    name: str
    kind: str
    description: str = ""
    app: str = ""
    request: str = ""
    params: dict = field(default_factory=dict)   # name -> example value
    code: str = ""                                # routine
    steps: list = field(default_factory=list)    # macro: {"action": {...}, "target": Locator dict or None}
    memory: dict = field(default_factory=dict)   # kept between runs (World.memory)
    history: list = field(default_factory=list)  # routine: the last few replaced versions, for a rollback
    scores: list = field(default_factory=list)   # what its runs reported with w.score(): value, label, version, when
    exact_only: bool = False  # a macro with specific values baked in: replayed only for the very request it came from
    # What must be on screen before it replays, recorded when it was learned (files from before have none):
    needs: list | None = None  # [{"text", "role"}] it looks for and that were on screen then; None = not recorded
    window: str = ""           # the window title it was learned in
    # Where it was learned: a page's host or "*.ext" (lessons.site_of), "" = anywhere in its app, None = not recorded
    site: str | None = None
    # Written by a model whose prompt held something kept local (lessons.Lesson.local), or from such a run: its code,
    # steps, name and description never go to a model off this Mac (files from before: False)
    local: bool = False
    setup: str = ""            # the goal that got its subject on screen first, when that was needed
    runs: int = 0
    successes: int = 0
    fail_streak: int = 0
    total_seconds: float = 0.0
    version: int = 1
    created: float = 0.0
    updated: float = 0.0

    @property
    def enabled(self) -> bool:
        return self.fail_streak < DISABLE_AFTER

    @property
    def starts_anywhere(self) -> bool:
        """Its first step opens the app or page it needs, so it does not matter which app is in front."""
        first = self.steps[0]["action"] if self.kind == "macro" and self.steps else {}
        return first.get("kind") in ("open_app", "open_url")

    def fits(self, app: str, site: str, title: str) -> bool:
        """May it run in this app, on this site? A skill learned on one site is for that site: on another the page is
        different even when it does the same job (two sites can share a title, so a title says nothing). A skill from
        before sites were recorded stays away from pages with a site until its site is known (backfill_sites);
        elsewhere it keeps to its app, as before."""
        if self.starts_anywhere:
            return True
        if self.app and app and self.app.lower() != app.lower():
            return False
        if self.site is None:
            return not site
        return site_matches(self.site, site)

    def where(self) -> str:
        """Where it was learned, in words, for a refusal."""
        if self.site is None:
            return "a site not known yet (it was learned before sites were recorded)"
        return self.site or self.app or "another app"

    @property
    def targets(self) -> list[dict]:
        """What it looks for on screen to start, [{"text", "role"}]: as recorded, else read off its program (a
        routine's w.find filters, a macro's step targets up to its first open_app / open_url)."""
        if self.needs is not None:
            return [n for n in self.needs if isinstance(n, dict) and n.get("text")]
        if self.kind == "routine":
            return find_targets(self.code)
        return macro_targets(self.steps)

    def signature(self) -> str:
        return f"{self.name}({', '.join(self.params)})"

    def record(self) -> str:
        if not self.runs:
            return "new"
        return f"worked {self.successes}/{self.runs}, ~{self.total_seconds / self.runs:.0f}s"

    @classmethod
    def from_dict(cls, d: dict) -> "Skill":
        known = {f.name for f in fields(cls)}
        skill = cls(**{k: v for k, v in d.items() if k in known})
        if skill.kind not in KINDS or not skill.name:
            raise ValueError(f"not a skill: kind={skill.kind!r} name={skill.name!r}")
        return skill


@dataclass
class SkillRunResult:
    success: bool
    summary: str = ""
    failed_step: int | None = None  # macro: index of the step that failed
    reason: str = ""                # why it did not succeed
    halted: bool = False            # stopped from outside: you, or a budget
    actions: int = 0
    seconds: float = 0.0
    ended: str = ""                 # routine: done, gave up, stalled, budget, stopped, error

    def describe(self) -> str:
        if self.success:
            return f"finished: {self.summary or 'done'}"
        if self.halted:
            return f"stopped: {self.reason}"
        where = f" at step {self.failed_step + 1}" if self.failed_step is not None else ""
        return f"failed{where}: {self.reason or self.summary}"


def normalize(text: str) -> str:
    return " ".join(_WORD.findall(text.lower()))


_BROWSER_SUFFIX = re.compile(r"\s+[-–—]\s+(google chrome|chromium|microsoft edge|brave|arc|safari|(mozilla )?firefox)$",
                             re.IGNORECASE)
_CHROME_NOTE = re.compile(r"\s+[-–—]\s+high memory usage\b.*$", re.IGNORECASE)
_UNREAD = re.compile(r"^\(\d+\+?\)\s*")


def page_title(title: str) -> str:
    """A window or tab title as the page names itself: without the browser's name, Chrome's "High memory usage - 512
    MB" note and a leading unread count ("(3) Inbox - Gmail - Google Chrome" -> "inbox gmail")."""
    t = _CHROME_NOTE.sub("", _BROWSER_SUFFIX.sub("", (title or "").strip()))
    return normalize(_UNREAD.sub("", t))


_TAB = re.compile(r'RadioButton label="([^"]*)" checked')
_FIELD = re.compile(r'TextField label="([^"]*)" value="([^"]*)"')
SITE_SIGHTINGS = 2   # a page title seen with one host at least this often ...
SITE_SHARE = 0.8     # ... and that host this share of its sightings: the title's site
PLACEHOLDER_TITLES = {"new tab", "untitled", "just a moment"}  # shown before any page: no site of their own


def sites_by_title(runs: Path) -> dict[str, str]:
    """Which site each page title was seen on, read from the step prompts kept in the run logs (the browser's
    selected tab and its address field, in the same prompt). Only titles seen on one host clearly enough: a
    half-loaded page shows the old title with the new address, and an address being typed is no host at all."""
    seen: dict[str, Counter] = {}
    for path in sorted(runs.glob("*/run.jsonl")) + sorted(runs.glob("*.jsonl")):
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if '"event": "pass"' not in line:
                continue
            try:
                prompt = str(json.loads(line).get("prompt") or "")
            except ValueError:
                continue
            tabs = _TAB.findall(prompt)
            hosts = [host_of(value) for label, value in _FIELD.findall(prompt) if ADDRESS_LABEL.search(label)]
            if len(tabs) == 1 and hosts:
                seen.setdefault(page_title(tabs[0]), Counter())[hosts[0]] += 1
    out = {}
    for title, hosts in seen.items():
        host, n = hosts.most_common(1)[0]
        if host and title not in PLACEHOLDER_TITLES and n >= SITE_SIGHTINGS and n >= SITE_SHARE * sum(hosts.values()):
            out[title] = host
    return out


def slugify(text: str, limit: int = 40) -> str:
    words = [w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS] or _WORD.findall(text.lower())
    slug = "_".join(words)[:limit].strip("_")
    return slug if slug and slug[0].isalpha() else f"skill_{slug}".strip("_")


# Words that describe where a request happens rather than what it does ("in the Chrome window titled ...").
_PLACE_WORDS = {"chrome", "google", "safari", "window", "titled", "called", "named", "app", "page", "tab", "browser",
                "wingman", "bench"}


def snake(text: str, limit: int = 40) -> str:
    """A name as given, in snake_case (all its words kept, unlike slugify)."""
    name = "_".join(_WORD.findall(text.lower()))[:limit].strip("_")
    return name if name and name[0].isalpha() else f"skill_{name}".strip("_")


_SPECIFIC = re.compile(r"\d|[\"“'][^\"”']+[\"”']")


def has_specific_values(request: str) -> bool:
    """The request names specific values (numbers, quoted text) that a replay would repeat."""
    return bool(_SPECIFIC.search(request))


def short_name(text: str, words: int = 5) -> str:
    """A provisional skill name: the first few words of a request that say what it does."""
    what = re.sub(r"\b(titled|called|named)\s+[\"“'][^\"”']*[\"”']", " ", text, flags=re.IGNORECASE)
    if re.match(r"\s*in\b", what, flags=re.IGNORECASE) and "," in what:
        what = what.split(",", 1)[1]  # "In the Chrome window ..., play tic tac toe": where, then what
    found = [w for w in _WORD.findall(what.lower()) if w not in _STOPWORDS and w not in _PLACE_WORDS]
    return slugify(" ".join(found[:words]) or text)


def macro_targets(steps: list) -> list[dict]:
    """The labelled elements a macro acts on before it opens an app or page of its own: [{"text", "role"}]."""
    out: list[dict] = []
    for step in steps:
        if (step.get("action") or {}).get("kind") in ("open_app", "open_url"):
            break
        target = step.get("target") or {}
        need = {"text": str(target.get("label") or "").strip(), "role": str(target.get("role") or "")}
        if need["text"] and need not in out:
            out.append(need)
    return out


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS}


def request_pattern(skill: Skill) -> re.Pattern | None:
    """The skill's request with its parameter values as wildcards: "make a note titled {title}"."""
    if not skill.params:
        return None
    text = normalize(skill.request)
    names = {}
    for name, value in sorted(skill.params.items(), key=lambda kv: -len(str(kv[1]))):
        v = normalize(str(value))
        if not v or v not in text:
            return None
        token = f"\x00{len(names)}\x00"
        names[token] = name
        text = text.replace(v, token, 1)
    pattern = re.escape(text)
    for token, name in names.items():
        pattern = pattern.replace(re.escape(token), f"(?P<{name}>.+?)")
    return re.compile(f"^{pattern}$")


def _locked(method):
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    wrapper.__doc__, wrapper.__name__ = method.__doc__, method.__name__
    return wrapper


class SkillStore:
    def __init__(self, home: Path):
        self.dir = Path(home) / "skills"
        self._lock = threading.RLock()  # renames (learner thread) against saves and runs (session thread)

    def _path(self, name: str) -> Path:
        return self.dir / f"{name}.json"

    def all(self) -> list[Skill]:
        if not self.dir.exists():
            return []
        out = []
        for path in sorted(self.dir.glob("*.json")):
            try:
                out.append(Skill.from_dict(json.loads(path.read_text())))
            except (OSError, ValueError, TypeError):
                continue  # a corrupt or foreign file must not take the other skills down
        return out

    def get(self, name: str) -> Skill | None:
        path = self._path(name)
        try:
            return Skill.from_dict(json.loads(path.read_text()))
        except (OSError, ValueError, TypeError):
            return None

    def _write(self, skill: Skill) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        data = asdict(skill)
        data["memory"] = json.loads(json.dumps(skill.memory, default=str))  # routines may store anything
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=f".{skill.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, indent=1)
            os.replace(tmp, self._path(skill.name))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    @_locked
    def save(self, skill: Skill) -> Skill:
        """Store a newly learned or rewritten skill. Re-learning the same thing (same request, or the same
        name, app and parameters) replaces the old version and clears its failure streak; anything else that
        collides on the name gets a numbered suffix."""
        skill.name = slugify(skill.name) if not re.fullmatch(r"[a-z][a-z0-9_]*", skill.name) else skill.name
        base, n = skill.name, 1
        now = time.time()
        while (old := self.get(skill.name)) is not None:
            if self._same(old, skill):
                skill.version = old.version + 1
                skill.created = old.created
                skill.runs, skill.successes, skill.total_seconds = old.runs, old.successes, old.total_seconds
                skill.memory = skill.memory or old.memory
                skill.local = skill.local or old.local  # its history keeps the old code
                skill.history = list(old.history)
                skill.scores = list(old.scores) + list(skill.scores)
                if old.kind == "routine" and old.code and old.code != skill.code:
                    skill.history = (skill.history + [{"version": old.version, "code": old.code,
                                                       "replaced": now, "why": "learned again"}])[-HISTORY_KEEP:]
                break
            n += 1
            skill.name = f"{base}_{n}"
        skill.fail_streak = 0
        skill.created = skill.created or now
        skill.updated = now
        self._write(skill)
        return skill

    @staticmethod
    def _same(old: Skill, new: Skill) -> bool:
        if normalize(old.request) == normalize(new.request):
            return True
        return (old.kind == new.kind and old.app.lower() == new.app.lower() and bool(new.params)
                and set(old.params) == set(new.params))

    @_locked
    def delete(self, name: str) -> bool:
        path = self._path(name)
        if not path.exists():
            return False
        path.unlink()
        return True

    @_locked
    def record_run(self, name: str, success: bool, seconds: float) -> Skill | None:
        skill = self.get(name)
        if skill is None:
            return None
        skill.runs += 1
        skill.successes += bool(success)
        skill.fail_streak = 0 if success else skill.fail_streak + 1
        skill.total_seconds += max(0.0, seconds)
        skill.updated = time.time()
        self._write(skill)
        return skill

    @_locked
    def record_score(self, name: str, value: float, label: str, version: int | None = None) -> Skill | None:
        """One run's score, kept with the version that achieved it (the newest SCORES_KEEP)."""
        skill = self.get(name)
        if skill is None:
            return None
        skill.scores = (skill.scores + [{"value": float(value), "label": label,
                                         "version": skill.version if version is None else version,
                                         "when": time.time()}])[-SCORES_KEEP:]
        self._write(skill)
        return skill

    @_locked
    def rewrite(self, name: str, code: str, note: str = "", needs: list | None = None,
                local: bool = False) -> Skill | None:
        """A repaired routine replaces the skill's code as a new version; the old code goes into its history (the
        last HISTORY_KEEP versions), so `wingman skills rollback NAME` can bring it back. needs: what the new code
        looks for and was seen on screen (else it is read off the code when it replays). local: written from a
        prompt with something kept local in it (a local skill stays local: its history keeps the old code)."""
        skill = self.get(name)
        if skill is None:
            return None
        skill.local = skill.local or local
        skill.history = (skill.history + [{"version": skill.version, "code": skill.code, "replaced": time.time(),
                                           "why": note}])[-HISTORY_KEEP:]
        skill.code = code
        skill.needs = needs
        skill.version += 1
        skill.fail_streak = 0
        skill.updated = time.time()
        self._write(skill)
        return skill

    @_locked
    def rollback(self, name: str) -> Skill | None:
        """Back to the code before the last rewrite (as a new version). None if there is nothing to go back to."""
        skill = self.get(name)
        if skill is None or not skill.history:
            return None
        previous = skill.history.pop()
        skill.code = previous["code"]
        skill.needs = None  # recorded for the code it replaces
        skill.version += 1
        skill.fail_streak = 0
        skill.updated = time.time()
        self._write(skill)
        return skill

    @_locked
    def rename(self, name: str, new_name: str, description: str = "") -> Skill | None:
        """Give a skill a better name (and description) in place: request, stats, memory and history stay. The new
        file is written before the old one goes, so the skill is never missing. None if it was deleted meanwhile;
        a name taken by another skill gets a numbered suffix."""
        skill = self.get(name)
        if skill is None:
            return None
        wanted = new_name if re.fullmatch(r"[a-z][a-z0-9_]*", new_name or "") else snake(new_name or "")
        if description:
            skill.description = " ".join(description.split())[:200]
        if wanted and wanted != name:
            base, n = wanted, 1
            while self._path(wanted).exists():
                n += 1
                wanted = f"{base}_{n}"
            skill.name = wanted
        skill.updated = time.time()
        self._write(skill)
        if skill.name != name:
            self._path(name).unlink(missing_ok=True)
        return skill

    @_locked
    def remember(self, name: str, setup: str = "", window: str = "", site: str | None = None) -> Skill | None:
        """After a verified run: keep the setup goal that got its subject on screen, the window it worked in and its
        site, where the skill has none recorded yet (a skill learned before they were recorded). What is recorded
        stays."""
        skill = self.get(name)
        if skill is None:
            return None
        changed = False
        for key, value in (("setup", setup), ("window", window)):
            if value and not getattr(skill, key):
                setattr(skill, key, value)
                changed = True
        if skill.site is None and site is not None:
            skill.site = site
            changed = True
        if changed:
            self._write(skill)
        return skill

    @_locked
    def backfill_sites(self, runs: Path) -> tuple[list[Skill], list[Skill]]:
        """Skills from before sites were recorded get the site their window title was seen on in the run logs, once
        that is clear (sites_by_title). Returns (the skills given a site, the ones still without). Before the first
        file is changed, every such file is copied to skills/.backup-<date>/. The run logs are read again only when
        they changed since the last time left skills unresolved (BACKFILL_CACHE)."""
        legacy = [s for s in self.all() if s.site is None]
        if not legacy:
            return [], []
        runs = Path(runs)
        logs = sorted(runs.glob("*/run.jsonl")) + sorted(runs.glob("*.jsonl"))
        seen = hashlib.sha1("\n".join(f"{p.relative_to(runs)} {p.stat().st_size} {p.stat().st_mtime_ns}"
                                       for p in logs).encode()).hexdigest()
        cache = self.dir.parent / BACKFILL_CACHE
        try:
            last = json.loads(cache.read_text())
        except (OSError, ValueError):
            last = {}
        names = sorted(s.name for s in legacy)
        if last.get("runs") == seen and set(names) <= set(last.get("unresolved", [])):
            return [], legacy
        sites = sites_by_title(runs)
        found = [(s, sites.get(page_title(s.window))) for s in legacy if s.window and sites.get(page_title(s.window))]
        if found:
            backup = self.dir / f".backup-{time.strftime('%Y%m%d')}"
            backup.mkdir(exist_ok=True)
            for skill in legacy:
                if not (backup / f"{skill.name}.json").exists():
                    shutil.copy2(self._path(skill.name), backup / f"{skill.name}.json")
        for skill, site in found:
            skill.site = site
            self._write(skill)
        done = [s for s, _ in found]
        left = [s for s in legacy if s not in done]
        cache.write_text(json.dumps({"runs": seen, "unresolved": sorted(s.name for s in left)}))
        return done, left

    @_locked
    def save_memory(self, name: str, memory: dict) -> None:
        skill = self.get(name)
        if skill is not None and memory != skill.memory:
            skill.memory = memory
            self._write(skill)

    def exact(self, request: str, app: str = "") -> tuple[Skill, dict] | None:
        """An enabled skill learned from this very request (or from the same request with other parameter
        values), with the arguments to run it with. Only skills for this app, or that open their own app. A skill with a
        parameter the request never gave a value for ("", what you typed while showing it) is not one: it is offered
        to the brain, which supplies the value."""
        wanted = normalize(request)
        if not wanted:
            return None
        usable = [s for s in self.all() if s.enabled and all(s.params.values())
                  and (not app or not s.app or s.app.lower() == app.lower() or s.starts_anywhere)]
        for skill in usable:
            if normalize(skill.request) == wanted:
                return skill, dict(skill.params)
        for skill in usable:
            pattern = request_pattern(skill)
            m = pattern.match(wanted) if pattern else None
            if m:
                return skill, _original_case(request, m.groupdict())
        return None

    def candidates(self, request: str, app: str = "", limit: int = 6,
                   here: tuple[str, str] | None = None, *, off_machine: bool = False) -> list[Skill]:
        """Enabled skills that look relevant to the request: words shared with the skill's request,
        description and name, with a bonus for the same app. here: (site, window title) to offer only the skills
        that fit this app, site and window (Skill.fits). off_machine: for a model off this Mac, so none kept local."""
        words = _tokens(request)
        scored = []
        for skill in self.all():
            if not skill.enabled or skill.exact_only:  # it would repeat its own values for another request
                continue
            if off_machine and skill.local:
                continue
            if here is not None and not skill.fits(app, *here):
                continue
            theirs = _tokens(f"{skill.request} {skill.description} {skill.name.replace('_', ' ')}")
            overlap = len(words & theirs)
            if not overlap:
                continue
            score = overlap / (len(words) or 1) + (0.5 if app and skill.app.lower() == app.lower() else 0)
            scored.append((score, skill.successes - skill.runs, skill.name, skill))
        scored.sort(key=lambda t: (-t[0], -t[1], t[2]))
        return [t[3] for t in scored[:limit]]

    def for_prompt(self, request: str, app: str = "", limit: int = 6, here: tuple[str, str] | None = None, *,
                   off_machine: bool) -> list[str]:
        return [f"{s.signature()}: {s.description or s.request} [{s.kind}, {s.record()}]"
                for s in self.candidates(request, app, limit, here, off_machine=off_machine)]


def version_history(skill: Skill) -> list[str]:
    """Its versions, newest first, each with why it was written: learned, repaired (and the problem), practice
    (and the change). Only the versions still kept are listed by name."""
    reasons = {h.get("version", 0) + 1: h.get("why") or "rewritten" for h in skill.history}
    oldest = min((h.get("version", skill.version) for h in skill.history), default=skill.version)
    lines = []
    for v in range(skill.version, oldest - 1, -1):
        why = "learned" if v == 1 else reasons.get(v, "rewritten or rolled back (no reason kept)")
        lines.append(f"v{v}{' (this one)' if v == skill.version else ''}: {why}")
    if oldest > 1:
        lines.append(f"v1{f'-v{oldest - 1}' if oldest > 2 else ''}: older, not kept")
    return lines


def score_history(skill: Skill, limit: int = 10, dates: bool = True) -> list[str]:
    """Its newest scores, oldest first, one per line: "v3: 12 catches (2026-12-17 14:02)"."""
    out = []
    for s in skill.scores[-limit:]:
        when = time.strftime(" (%Y-%m-%d %H:%M)", time.localtime(s.get("when") or 0)) if dates else ""
        out.append(f"v{s.get('version')}: {float(s.get('value', 0)):g} {s.get('label') or ''}".rstrip() + when)
    return out


def _original_case(request: str, args: dict) -> dict:
    """Arguments matched on the normalized request, given back as the user wrote them where possible."""
    out = {}
    for name, value in args.items():
        words = value.split()
        m = re.search(r"\W+".join(re.escape(w) for w in words), request, flags=re.IGNORECASE) if words else None
        out[name] = m.group(0) if m else value
    return out


def parameterize(steps: list[dict], params: dict) -> tuple[list[dict], dict]:
    """Replace each parameter's example value in the steps' text/url/app with `{name}`. Returns the new steps
    and the parameters that were actually found (a value the steps never used is not a parameter)."""
    out = [{"action": dict(s["action"]), "target": s.get("target")} for s in steps]
    used = {}
    for name, value in sorted(params.items(), key=lambda kv: -len(str(kv[1]))):
        value = str(value)
        if not value or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
            continue
        for step in out:
            for key in ("text", "url", "app"):
                v = step["action"].get(key)
                if isinstance(v, str) and value in v:
                    step["action"][key] = v.replace(value, "{" + name + "}")
                    used[name] = value
    return out, used


# ---------------------------------------------------------------- running


def fill(step_action: dict, args: dict, params: dict) -> Action:
    """A recorded step with `{param}` placeholders in text/url/app filled in. Unknown {words} stay literal."""
    data = dict(step_action)
    for key in ("text", "url", "app"):
        if isinstance(data.get(key), str):
            def sub(m: re.Match) -> str:
                name = m.group(1)
                if name not in params:
                    return m.group(0)
                if name not in args:
                    raise KeyError(name)
                return str(args[name])
            data[key] = _PARAM.sub(sub, data[key])
    known = {f.name for f in fields(Action)}
    return Action(**{k: v for k, v in data.items() if k in known})


def replay_macro(skill: Skill, args: dict, world: World, settle_timeout: float = 1.5) -> SkillRunResult:
    started = world.clock()

    def result(success: bool, summary: str = "", step: int | None = None, reason: str = "", halted=False):
        return SkillRunResult(success, summary, step, reason, halted, world.actions, world.clock() - started)

    for i, step in enumerate(skill.steps):
        try:
            action = fill(step["action"], args, skill.params)
        except KeyError as e:
            return result(False, step=i, reason=f"missing argument {e.args[0]!r}")
        target = Locator.from_dict(step["target"]) if step.get("target") else None
        try:
            outcome = world.run_action(action, target)
            if not succeeded(outcome):
                return result(False, step=i, reason=outcome)
            world.wait_change(timeout=settle_timeout, settle=0.25)
        except Halt as h:
            return result(False, step=i, reason=str(h), halted=h.by_user)
    return result(True, f"replayed {len(skill.steps)} steps")


def run_skill(skill: Skill, args: dict, world: World) -> SkillRunResult:
    """Run a saved skill. Never raises for anything the skill does; the World's memory is the skill's. It starts
    once the app's screen holds still (a page that has just opened has no buttons yet)."""
    world.memory = skill.memory
    try:
        world.settle()
    except Halt as h:
        return SkillRunResult(False, reason=str(h), halted=h.by_user)
    if skill.kind == "macro":
        return replay_macro(skill, args or {}, world)
    r = run_routine(skill.code, world)
    if r.success and not r.actions:  # it only looked: the finished state on screen is not its work
        return SkillRunResult(False, r.summary, None, NOTHING_DONE, False, 0, r.seconds, "did nothing")
    return SkillRunResult(r.success, r.summary, None, "" if r.success else r.problem(), r.halted, r.actions,
                          r.seconds, r.ended)
