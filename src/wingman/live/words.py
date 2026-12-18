"""Plain words for people, shared by the panel, agent.log and the terminal: an action in the past tense by its
visible name, a refusal as a plain reason, model text without element ids cut at a sentence, durations and clocks.
No AppKit, no state."""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path

PROVIDER_NAMES = {"anthropic": "Anthropic", "openai": "OpenAI", "openrouter": "OpenRouter", "ollama": "Ollama Cloud"}

# friendly() in text_brain.py words an action as "Clicking “Search”"; a finished one reads "Clicked “Search”", one not
# carried out "Click “Search”", one in a dry run "Would click “Search”".
VERBS = {"Clicking": ("Clicked", "Click"), "Double-clicking": ("Double-clicked", "Double-click"),
         "Right-clicking": ("Right-clicked", "Right-click"), "Typing": ("Typed", "Type"),
         "Pressing": ("Pressed", "Press"), "Holding": ("Held", "Hold"), "Scrolling": ("Scrolled", "Scroll"),
         "Opening": ("Opened", "Open"),
         "Waiting": ("Waited", "Wait")}


_URL = re.compile(r"https?://(?:www\.)?([^\s”\"']+)")
_POINT = re.compile(r"\bat -?\d+(?:\.\d+)?, ?-?\d+(?:\.\d+)?")


def readable(said: str) -> str:
    """An action's words for people: a web address without its scheme, a point as "a spot in the window"."""
    said = _URL.sub(lambda m: short(m.group(1).rstrip("/"), 48), said)
    return _POINT.sub("a spot in the window", said)


def past(said: str) -> str:
    """'Clicking “Go”' -> 'Clicked “Go”'."""
    first, _, rest = readable(said).partition(" ")
    return f"{VERBS[first][0]} {rest}".strip() if first in VERBS else readable(said)


def imperative(said: str) -> str:
    """'Clicking “Go”' -> 'Click “Go”' (an action that was not carried out)."""
    first, _, rest = readable(said).partition(" ")
    return f"{VERBS[first][1]} {rest}".strip() if first in VERBS else readable(said)


def would(said: str) -> str:
    """'Clicking “Go”' -> 'Would click “Go”' (a dry run)."""
    first, _, rest = readable(said).partition(" ")
    return f"Would {VERBS[first][1].lower()} {rest}".strip() if first in VERBS else f"Would do: {readable(said)}"


_REASONS = [  # engine wording (written for the model) -> plain words for you
    (re.compile(r"needs your real cursor or keyboard|Background mode never uses (?:them|your real cursor)"),
     "it needs your cursor, and cursor use is set to Never in Settings"),
    (re.compile(r"coordinates need a screenshot"), "it had to see the screen first, so it looks again"),
    (re.compile(r"(?:moved|changed|is gone) since you looked"), "the page changed while it was thinking"),
    (re.compile(r"\d+ elements show"), "more than one thing on the page has that name"),
    (re.compile(r"you did exactly this (\d+) times"), "it already did that {0} times and nothing changed"),
    (re.compile(r"the user DENIED"), "you said no"),
    (re.compile(r"\bnot on screen\b"), "it is not on screen now"),
    (re.compile(r"scrolling did not move the page|scroll already failed"), "scrolling did not move the page"),
]


def reason(why: str, limit: int = 90) -> str:
    """Why something was not done, in plain words: known engine refusals reworded, otherwise the first clause (what
    follows a ';' is advice to the model) without element ids."""
    why = str(why or "").strip().strip("()")
    why = re.sub(r"^(?:not done|error)\s*:\s*", "", why)
    for pattern, words in _REASONS:
        m = pattern.search(why)
        if m:
            return words.format(*m.groups())
    return plain(why.split(";")[0], limit)


_AUTH = re.compile(r"\b(?:401|403)\b|invalid[ _-]?(?:x-)?api[ _-]?key|authenticat|unauthori[sz]ed|incorrect api key",
                   re.I)


def key_problem(text: str) -> str:
    """The provider whose API key was rejected, when `text` reads like that ("" otherwise)."""
    if not _AUTH.search(text or ""):
        return ""
    low = text.lower()
    return next((name for key, name in PROVIDER_NAMES.items() if key in low), "The cloud provider")


def duration(seconds: float) -> str:
    """The one way a duration is written for people (the panel, the History list): 0.84 -> '0.8 s', 12 -> '12 s',
    150 -> '3 min', 7200 -> '2 h'."""
    seconds = max(0.0, float(seconds))
    if seconds < 9.95:
        return f"{seconds:.1f} s"
    if seconds < 59.5:
        return f"{seconds:.0f} s"
    if seconds < 3570:
        return f"{max(1, int(seconds / 60 + 0.5))} min"
    return f"{int(seconds / 3600 + 0.5)} h"


def money(usd: float) -> str:
    """A cost in dollars, written one way: '$0.18', 'under $0.01'."""
    return f"${usd:.2f}" if usd >= 0.005 else "under $0.01"


# A model call's role in the owner's words (the events' role names are internal and never shown).
ROLE_WORDS = {"text brain": "Planner Model (Slow)", "reactive model": "Reactive Model (Fast)",
              "careful": "Planner Model (Slow), second look", "advisor": "Advisor", "checking": "Result check",
              "coder": "Script writer", "deep coder": "Script writer", "triage": "Request sorting",
              "read-back": "Read-back"}


def role_words(role: str) -> str:
    """A model call's role in the owner's words; an unknown one capitalised, never as an internal name."""
    if role in ROLE_WORDS:
        return ROLE_WORDS[role]
    words = re.sub(r"[_-]+", " ", str(role or "")).strip()
    return words[:1].upper() + words[1:] if words else "Model call"


def where_words(cloud: bool) -> str:
    """Where a model runs, written the same way everywhere: 'local' or '☁ cloud'."""
    return "☁ cloud" if cloud else "local"


def clock_text(seconds: float) -> str:
    """The task card's running clock: '0:08', '12:03'."""
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def ago(then: float, now: float) -> str:
    """'now', '4 min', '3 h', or the weekday, for the Recent list."""
    s = now - then
    if s < 60:
        return "now"
    if s < 3600:
        return f"{int(s // 60)} min"
    if s < 86400:
        return f"{int(s // 3600)} h"
    return time.strftime("%a", time.localtime(then))


def title_of(request: str) -> str:
    """The task card's title: the whole request on one line, without speech punctuation (the view wraps it)."""
    text = " ".join(request.split()).strip().rstrip(".!")
    return text[:1].upper() + text[1:]


def short(text: str, limit: int = 90) -> str:
    """One line of at most `limit` characters, cut at a word where that keeps most of it."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    word = cut.rsplit(" ", 1)[0]
    return (word if len(word) >= limit * 0.6 else cut).rstrip(" ,;:") + "…"


def _quote(text: str, limit: int = 48) -> str:
    return f"“{short(text, limit)}”"


@dataclass
class Recent:
    title: str
    outcome: str        # done | failed | stopped | dry_run | waiting
    seconds: float
    ended: float
    path: Path | None = None   # its run log, read when it is expanded

    @property
    def ok(self) -> bool:
        return self.outcome in ("done", "dry_run")


def recent_runs(runs: Path, limit: int = 5) -> list[Recent]:
    """The newest finished tasks in <home>/runs, newest first: title, outcome and duration from task_start and
    task_end (the rest of the run log is read only when one is expanded). Read-only."""
    try:
        folders = sorted((p for p in Path(runs).iterdir() if (p / "run.jsonl").is_file()), key=lambda p: p.name,
                         reverse=True)
    except OSError:
        return []
    found: list[Recent] = []
    for folder in folders:
        start = end = None
        try:
            with (folder / "run.jsonl").open(encoding="utf-8") as f:
                for line in f:
                    if '"task_start"' not in line and '"task_end"' not in line:
                        continue  # passes carry whole prompts: skip them unparsed
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if record.get("event") == "task_start" and start is None:
                        start = record
                    elif record.get("event") == "task_end":
                        end = record
        except OSError:
            continue
        if start is None or end is None:
            continue
        message = str(end.get("message") or "")
        outcome = "dry_run" if message.startswith("🧪") else "done" if end.get("success") else \
            "waiting" if message.startswith("💬") else "stopped" if message.startswith("stopped") else "failed"
        t0, t1 = float(start.get("ts") or 0), float(end.get("ts") or 0)
        found.append(Recent(title_of(str(start.get("request") or "")), outcome, max(0.0, t1 - t0), t1,
                            path=folder / "run.jsonl"))
        if len(found) >= limit:
            break
    return found



# ---------------------------------------------------------------- the marker's movement

@dataclass
class Marker:
    kind: str                    # idle | listening | thinking | working | waiting | paused | error | done | loading
    label: str                   # the pill's words ("" = no pill)
    point: tuple | None          # where it is working (screen points, top-left origin); None: near your cursor
    stop: bool                   # the pill shows a stop button


MARKER_OFFSET = (16.0, 18.0)   # points from your cursor (idle), so it never sits under the pointer
TARGET_OFFSET = (12.0, 12.0)   # points from where it acts, so it does not cover what it acts on


def marker_spot(m: Marker, mouse: tuple[float, float]) -> tuple[float, float]:
    """Where the marker's centre belongs (screen points, top-left origin): beside the point it is acting on while it
    works, else beside your cursor. It only ever moves itself; it never moves your cursor."""
    if m.point is not None:
        return (m.point[0] + TARGET_OFFSET[0], m.point[1] + TARGET_OFFSET[1])
    return (mouse[0] + MARKER_OFFSET[0], mouse[1] + MARKER_OFFSET[1])


def glide(current: tuple[float, float], target: tuple[float, float], dt: float,
          rate: float = 10.0) -> tuple[float, float]:
    """One frame of smooth movement toward `target`: the same share of the way per second at any frame rate, and it
    arrives (within half a point) instead of creeping forever."""
    k = 1.0 - math.exp(-rate * max(0.0, dt))
    x = current[0] + (target[0] - current[0]) * k
    y = current[1] + (target[1] - current[1]) * k
    if abs(target[0] - x) < 0.5 and abs(target[1] - y) < 0.5:
        return target
    return (x, y)



# ---------------------------------------------------------------- model and engine text

_IDS = re.compile(r"\s*\((?:[^()]*\[\d+\][^()]*)\)|\s*\[\d+\]|\s*\bid \d+\b|\s*\b(?:element|tab|popup|button|"
                  r"field) (?=[,.;)]|$)")
_STOPPED = {"the last action changed what it acted on": "that changed what it acted on",
            "something new appeared on screen": "something new appeared on screen",
            "the next target is gone": "what it meant to act on next is gone"}


def unmarked(line: str) -> str:
    """A transcript line without its leading mark and indent ("🖱 Using your cursor …" -> "Using your cursor …"; a
    line wholly in parentheses loses them), one line."""
    text = " ".join(str(line or "").split())
    text = re.sub(r"^[^\w“\"(]+", "", text)
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    return text


def plain(text: str, limit: int = 160) -> str:
    """Model or engine text for the transcript: element ids and their parentheses removed, one line, cut at the end
    of a sentence (else a word) within `limit`."""
    text = " ".join(str(text or "").split())
    text = _IDS.sub("", text)
    text = re.sub(r"\s+([,.;:)])", r"\1", text)
    text = re.sub(r",\s*,", ",", text).strip(" ,;")
    if len(text) <= limit:
        return text
    cut = text[:limit]
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s|$)", cut)]
    if ends and ends[-1] >= limit * 0.4:
        return cut[:ends[-1]].strip()
    return short(text, limit)


def thought_line(thinking: str, limit: int = 140) -> str:
    """One or two lines of a model's own thinking for the transcript: its first sentences, never anything else."""
    return plain(thinking, limit) if thinking.strip() else ""


def action_line(said: str, outcome: str, thought: float | None = None) -> str:
    """One line per action: 'Clicked “Go” · used your cursor · thought 2.9 s', or why it was not done."""
    if outcome.startswith("ok") and "dry run" in outcome:
        head = would(said)
    elif outcome.startswith("ok"):
        head = past(said)
    else:
        head = f"{imperative(said)}: not done, {reason(outcome, 100)}"
    parts = [head]
    if outcome.startswith("ok") and "used your cursor" in outcome:
        parts.append("used your cursor")
    if thought is not None:
        parts.append(f"thought {thought:.1f} s")
    return "▶ " + " · ".join(parts)


def stopped_note(why: str) -> str:
    """The quiet note when a reply's remaining actions are dropped to look again."""
    return f"   ↻ {_STOPPED.get(why, plain(why, 80))}; looking again"


# ---------------------------------------------------------------- a model's reply and a check's evidence

_ATTRS = re.compile(r'\b(?:AX)?[A-Z][A-Za-z]*(?:\s+\w+="[^"]*")+')
_ATTR = re.compile(r'(\w+)="([^"]*)"')
_REPLY_FIELDS = ("readback", "answer", "summary", "evidence", "missing", "advice", "diagnosis", "description", "said",
                 "text", "reason")


def looks_raw(text: str) -> bool:
    """Text that is an element dump for a program, not words for a person: 'StaticText label="Input" value="1,813"'."""
    return bool(_ATTR.search(text or "")) or bool(re.search(r"\bAX[A-Z][a-z]+", text or ""))


def readable_evidence(text: str) -> str:
    """An element dump in plain words: 'StaticText label="Input" value="1,813"' -> '“Input” shows 1,813'. Anything
    that is not a dump is returned as it is."""
    def one(m: re.Match) -> str:
        attrs = dict(_ATTR.findall(m.group(0)))
        name = attrs.get("label") or attrs.get("title") or attrs.get("name") or attrs.get("description") or ""
        value = attrs.get("value", "")
        if name and value and value != name:
            return f"“{name}” shows {value}"
        return f"“{name or value}”" if (name or value) else ""

    return " ".join(_ATTRS.sub(one, str(text or "")).split())


def reply_words(text: str) -> str:
    """What a model call concluded, in words: a JSON reply's words (its read-back, answer, evidence, advice, ...),
    element dumps made readable; plain text as it is. '' when a JSON reply holds no words for a person."""
    text = str(text or "").strip()
    data = None
    if text[:1] in "{[":
        try:
            data = json.loads(text)
        except ValueError:
            data = None
    if isinstance(data, list):
        data = next((x for x in data if isinstance(x, dict)), None)
    if isinstance(data, dict):
        found = [" ".join(str(data[k]).split()) for k in _REPLY_FIELDS
                 if isinstance(data.get(k), (str, int, float)) and str(data[k]).strip()]
        return readable_evidence(" · ".join(found[:2])) if found else ""
    if data is not None:
        return ""
    return readable_evidence(" ".join(text.split())) if looks_raw(text) else " ".join(text.split())
