"""The popover's view of what Wingman is doing, with no AppKit in it, so it is testable: the session's status
changes, log lines and events (session.on_event: the run-log records plus a few for the panel only) go in; the
header's state, the task card with its live log, the marker's state and the history come out. popover.py, marker.py
and settings_window.py only draw it.

    Search for Jev                                0:08  [■ Stop]
    ✓ Typed “search for Jev”
    · field is empty, the search box is in view                     the model's own check line (quiet)
    ✓ Clicked “Search field”                             1.1 s      an action, past tense, by its visible name
    ✗ Click “Search”   it is not on screen now                       a refusal, with a plain reason
    ◌ Thinking                                           1.2 s      in progress: a live timer
    ○ Press Search                                                  the brain's stated next step

The live log is plain words only: no element ids, lanes, JSON or per-pass timings (those go to agent.log and
run.jsonl, which the card's "Open log" reveals). Consecutive identical lines collapse ("Waited ×3").

Times are wall-clock seconds (time.time), so a run log read back (its records carry "ts") gives the same rows as
the live session did: Recent expands a finished task by replaying its run.jsonl through a fresh Timeline.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from wingman.live.dictation import Dictation

DONE, ACTIVE, UPCOMING, FAILED, WAITING, NOTE = "done", "active", "upcoming", "failed", "waiting", "note"

# session status -> the header's state (its word comes from STATE_WORDS)
STATE_OF = {"idle": "idle", "listening": "listening", "thinking": "thinking", "loading": "loading",
            "acting": "working", "watching": "working", "covered": "working", "confirm": "waiting",
            "paused": "paused", "error": "error", "done": "done", "stopped": "idle", "observing": "observing"}
STATE_WORDS = {"idle": "Idle", "listening": "Listening", "thinking": "Thinking", "loading": "Loading model",
               "working": "Working", "waiting": "Waiting for you", "paused": "Paused", "error": "Error",
               "done": "Done", "observing": "Watching you"}
READ_LINES = 4  # what it said to you and how the task ended: lines shown before the row is opened
RESULT_SHOWN_S = 6.0  # "Done" / "Error" stay in the header and on the marker this long, then it is Idle again

TIMED = {"action", "instant", "routine", "run", "setup", "scout"}  # kinds whose duration is worth showing
PROVIDER_NAMES = {"anthropic": "Anthropic", "openai": "OpenAI", "openrouter": "OpenRouter", "ollama": "Ollama Cloud"}

# friendly() in session.py words an action as "Clicking “Search”"; a finished one reads "Clicked “Search”", one not
# carried out "Click “Search”", one in a dry run "Would click “Search”".
VERBS = {"Clicking": ("Clicked", "Click"), "Double-clicking": ("Double-clicked", "Double-click"),
         "Right-clicking": ("Right-clicked", "Right-click"), "Typing": ("Typed", "Type"),
         "Pressing": ("Pressed", "Press"), "Holding": ("Held", "Hold"), "Scrolling": ("Scrolled", "Scroll"),
         "Opening": ("Opened", "Open"),
         "Waiting": ("Waited", "Wait")}

ROUTINE_ENDS = {  # a routine attempt's "ended" (develop.py) -> (row text, state)
    "aborted": ("Stopped writing the routine", FAILED),
    "cut off": ("The routine was cut off at the coder's limit", FAILED),
    "no program": ("No program in the coder's reply", FAILED),
    "same program": ("The coder wrote the same program again", FAILED),
    "not run": ("Routine not run", FAILED),
    "not run (repeats)": ("Routine not run: it repeats a search that found nothing", FAILED),
    "not run (warning)": ("Routine not run: it waits for texts not on screen", FAILED),
    "stopped": ("Routine stopped", FAILED),
    "done": ("Routine finished", DONE),
    "did nothing": ("The routine did nothing", FAILED),
    "done but blind": ("The routine finished without looking", FAILED),
    "done but not verified": ("The routine said it finished, but it is not done", FAILED),
}
STATUS_ROWS = {  # a "thinking" status detail -> (row kind, row text) while that model call runs
    "checking it is really done": ("verify", "Checking it is done"),
    "rethinking": ("rethink", "Asking for a second opinion"),
    "trying it first": ("scout", "Trying it first"),
    "checkpoint": ("checkpoint", "Checkpoint: looking back at the last stretch"),
}
TRIAGE_WORDS = {"routine": "Taken as a timed task: a routine will do it", "watch": "Taken as something to watch for",
                "answer": "Taken as a question"}
REPORTED_BY_EVENTS = re.compile(r"changed since you looked|moved since you looked|is gone since you looked|"
                                r"you did exactly this")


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
    (re.compile(r"needs your real cursor or keyboard|Background mode never uses them"),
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
    """0.84 -> '0.8 s', 12 -> '12 s', 150 -> '3 min' (as in the timeline's right column)."""
    if seconds < 10:
        return f"{seconds:.1f} s"
    if seconds < 60:
        return f"{seconds:.0f} s"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.0f} h"


def clock_text(seconds: float) -> str:
    """The task card's running clock: '0:08', '12:03'."""
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def ago(then: float, now: float) -> str:
    """'now', '4 m', '3 h', or the weekday, for the Recent list."""
    s = now - then
    if s < 60:
        return "now"
    if s < 3600:
        return f"{int(s // 60)} m"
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
class Row:
    kind: str     # request, action, instant, think, setup, scout, routine, verify, rethink, say, note, end, confirm
    text: str
    state: str    # DONE | ACTIVE | UPCOMING | FAILED | WAITING | NOTE
    started: float
    ended: float | None = None
    note: str = ""                  # grey words after the text (a reason, the evidence, "instant")
    seconds: float | None = None    # a measured duration (from the record), shown instead of ended - started
    live: bool = False              # a running timer on the right while it is active
    warn: bool = False              # the note is a warning ("nothing changed")
    said: str = ""                  # an action's friendly wording, to match its record
    detail: str = ""                # what the model thought, in full (shown when the row is expanded)
    count: int = 1                  # identical lines in a row, shown once as "×3"
    lines: int = 2                  # lines shown before it is opened (what it said and the result: more)
    opens: str = ""                 # a click opens this ("settings": a rejected API key)

    def right(self, now: float) -> str:
        """The right column: a live timer while it runs, the duration of an action when it is over, else nothing."""
        if self.state in (ACTIVE, WAITING) and self.live:
            return duration(max(0.0, now - self.started))
        if self.kind in TIMED and self.state in (DONE, FAILED, NOTE):
            took = self.seconds if self.seconds is not None else \
                (self.ended - self.started if self.ended is not None else None)
            return duration(took) if took is not None and took >= 0.05 else ""
        return ""

    def finish(self, at: float, state: str = DONE, text: str | None = None, note: str | None = None) -> None:
        self.state, self.ended, self.live = state, at, False
        if text is not None:
            self.text = text
        if note is not None:
            self.note = note


@dataclass
class Card:
    """One task: the request as its title, a running clock, the steps."""

    title: str
    started: float
    ended: float | None = None
    outcome: str = ""   # "" while running, then done | failed | stopped | dry_run | waiting
    where: str = ""     # the app and window it works in
    message: str = ""   # how it ended, in its own words
    rows: list[Row] = field(default_factory=list)
    next: str = ""      # the brain's stated next step (the check line's "next"), shown as the upcoming row
    log_path: str = ""  # its run folder (agent.log, run.jsonl), for "Open log"
    request: str = ""   # what was asked (its title); a later typed or spoken line is a correction, shown as a line
    asked: bool = False  # the request's own typed/spoken line has been seen

    @property
    def running(self) -> bool:
        return self.ended is None

    def clock(self, now: float) -> str:
        return clock_text((self.ended if self.ended is not None else now) - self.started)

    def seconds(self, now: float) -> float:
        return (self.ended if self.ended is not None else now) - self.started

    def shown_rows(self) -> list[Row]:
        """The rows to draw: every step (identical finished lines in a row as one, "×n"), then the stated next step
        as an upcoming row while it runs."""
        rows: list[Row] = []
        for row in self.rows:
            last = rows[-1] if rows else None
            if (last is not None and row.state not in (ACTIVE, WAITING) and last.state == row.state
                    and (last.kind, last.text, last.note) == (row.kind, row.text, row.note) and not row.detail):
                def took_of(r: Row) -> float:
                    return r.seconds if r.seconds is not None else (r.ended or r.started) - r.started
                took = took_of(last) + took_of(row)
                rows[-1] = replace(last, count=last.count + 1, seconds=took if took else None)
                continue
            rows.append(row)
        if self.running and self.next:
            rows.append(Row("next", short(self.next[:1].upper() + self.next[1:], 70), UPCOMING, 0.0))
        return rows


@dataclass
class Recent:
    title: str
    outcome: str        # done | failed | stopped | dry_run | waiting
    seconds: float
    ended: float
    card: Card | None = None   # its timeline (a live task), or None until read from its run log
    path: Path | None = None   # its run log, read when it is expanded

    @property
    def ok(self) -> bool:
        return self.outcome in ("done", "dry_run")


@dataclass
class Marker:
    kind: str                    # idle | listening | thinking | working | waiting | paused | error | done | loading
    label: str                   # the pill's words ("" = no pill)
    point: tuple | None          # where it is working (screen points, top-left origin); None: near your cursor
    stop: bool                   # the pill shows a stop button


class Timeline:
    def __init__(self, clock: Callable[[], float] = time.time, recent_limit: int = 5, max_rows: int = 200):
        self.clock = clock
        self.recent_limit = recent_limit
        self.max_rows = max_rows
        self.status_state, self.status_detail, self.status_at = "idle", "", clock()
        self.card: Card | None = None
        self.recent: list[Recent] = []
        self.confirm: tuple[str, str] | None = None   # (question, reason) while it waits for your OK
        self.point: tuple | None = None                # the last point it acted at, this task
        self.version = 0                               # bumped on every change, for redrawing only when needed
        self._think: Row | None = None                 # the pass's Looking / Thinking row
        self._transcribing_at: float | None = None
        self._result_at: float | None = None           # when the last task ended (Done / Error fade after this)
        self._result = ""                              # "done" | "error"
        self.dictation = Dictation()                   # the words in the ask box while you speak

    # ------------------------------------------------------------------ inputs

    def status(self, state: str, detail: str = "", at: float | None = None) -> None:
        at = self._at(at)
        self.status_state, self.status_detail, self.status_at = state, detail or "", at
        self.version += 1
        card = self.card if self.card is not None and self.card.running else None
        if state == "thinking":
            if detail == "transcribing":
                self._transcribing_at = at
                return
            if card is None or not detail or detail.startswith("getting a head start"):
                return
            if detail in STATUS_ROWS:
                kind, text = STATUS_ROWS[detail]
                self._start(kind, text, at)
            elif detail.startswith(("writing a routine", "fixing the routine")):
                deep = " (deep coder)" if "(deep)" in detail else ""
                text = ("Writing a routine" if detail.startswith("writing") else "Fixing the routine") + deep
                self._start("routine", text, at)
            else:
                self._start("think", short(detail[:1].upper() + detail[1:], 60), at)
        elif state == "acting" and card is not None:
            low = detail.lower()
            if low.startswith("running the routine") or low.startswith("running skill"):
                row = self._active("routine") or self._active("run")
                count = detail.split("·")[1].strip() if "·" in detail else ""
                if row is not None and row.kind == "routine":
                    row.text = "Running the routine"
                    row.note = count
                elif row is not None:
                    row.note = count
                else:
                    text = "Running the routine" if low.startswith("running the routine") else \
                        f"Running the saved skill {detail.split(' ', 2)[-1].split(' ·')[0]}"
                    self._start("run", text, at).note = count
            elif "using your cursor" in low:
                row = self._active("action")
                if row is not None:
                    row.note = "using your cursor"
        elif state == "paused" and card is not None:
            self._add(Row("note", "Paused", WAITING, at, note=short(detail or "you took over", 60)))
        elif state == "error":
            if card is not None:  # the session ends the task without a task_end record (a brain error)
                self._on_task_end({"success": False, "message": f"🛑 {detail or 'something went wrong'}"}, at)
            self._result_at, self._result = at, "error"

    def log(self, line: str, at: float | None = None) -> None:
        at = self._at(at)
        text = line.strip()
        card = self.card if self.card is not None and self.card.running else None
        if text.startswith(("🗣", "⌨️")):
            self.dictation.clear()  # taken as the request
            said = text.split(" ", 1)[-1].strip()
            heard = text.startswith("🗣")
            took = at - self._transcribing_at if heard and self._transcribing_at is not None else None
            self._transcribing_at = None
            if card is None:
                return
            if not card.asked and said and card.request in (said, "", "speech"):
                card.asked = True  # the request itself: it is the card's title, not a line of its own
                card.request, card.title = said, title_of(said)
                self.version += 1
                return
            self._add(Row("request", f"{'Heard' if heard else 'Typed'} {_quote(said)}", DONE, at, at,
                          seconds=took, said=said))
        elif card is None:
            return
        elif text.startswith("💬"):
            said = text[1:].strip()
            if said == "waiting for your answer":
                return
            asking = said.endswith("?")
            self._add(Row("say", f"{'Asked' if asking else 'Said'}: {' '.join(said.split())}",
                          WAITING if asking else DONE, at, None if asking else at, lines=READ_LINES))
        elif text.startswith("🔍 find"):
            self._add(Row("note", f"Searched the page for {_quote(text.split(' ', 2)[-1].strip(chr(34)))}", DONE,
                          at, at))
        elif text.startswith("⚡ I know this one:"):
            self._add(Row("note", "Replaying a saved skill", DONE, at, at, note=text.split(":", 1)[1].strip()))
        elif text.startswith("❌"):
            self._close_active(at, FAILED)
            body = text.lstrip("❌ ").split(":", 1)[-1].strip()
            who = key_problem(text)
            if "advisor" in text.lower() and not who:
                self._add(Row("note", "The advisor could not help", FAILED, at, at, note=reason(body, 80)))
            elif who:
                self._add(Row("note", f"{who} did not accept the saved API key", FAILED, at, at,
                              note="click to open Settings", opens="settings"))
            else:
                self._add(Row("note", "The model failed", FAILED, at, at, note=reason(body, 80)))
        elif text.startswith("(not done:") and not REPORTED_BY_EVENTS.search(text):
            self._close_think(at)
            self._add(Row("note", "Didn't do it", FAILED, at, at, note=reason(text[len("(not done:"):].rstrip(")"))))

    def event(self, record: dict, at: float | None = None) -> None:
        at = self._at(at if at is not None else record.get("ts"))
        kind = record.get("event")
        handler = getattr(self, f"_on_{kind}", None)
        if handler is not None:
            handler(record, at)
            self.version += 1

    def ask(self, question: str, reason: str = "", at: float | None = None) -> None:
        """It waits for your OK on a risky action (runner → panel.ask_confirm)."""
        at = self._at(at)
        acting = self._active("action")
        q = f"Allow {acting.text[:1].lower() + acting.text[1:]}?" if acting is not None else \
            f"Allow: {short(question, 80)}?"
        self.confirm = (q, reason)
        if self.card is not None and self.card.running:
            self._add(Row("confirm", "Waiting for your OK", WAITING, at, live=True))
        self.version += 1

    def answered(self, ok: bool, at: float | None = None) -> None:
        at = self._at(at)
        self.confirm = None
        row = self._active("confirm")
        if row is not None:
            row.finish(at, DONE if ok else FAILED, "You allowed it" if ok else "You said no")
        self.version += 1

    # ------------------------------------------------------------------ events

    def _on_task_start(self, r: dict, at: float) -> None:
        request = str(r.get("request") or "")
        spoken = self.dictation.text if request == "speech" else ""  # a brain that hears the audio itself
        self.dictation.clear()
        self.card = Card(title_of(request) if request != "speech" else title_of(spoken) or "Listening", at,
                         request="" if request == "speech" else request)
        self.point, self._think, self.confirm = None, None, None
        self._result_at, self._result = None, ""

    def _on_heard(self, r: dict, at: float) -> None:
        self.dictation.final(str(r.get("text") or ""), at)

    def _on_run_dir(self, r: dict, at: float) -> None:
        if self.card is not None:
            self.card.log_path = str(r.get("path") or "")

    def _on_noted(self, r: dict, at: float) -> None:
        if self._card():
            where = r.get("site") or (r.get("app") if r.get("app") not in (None, "", "*") else "every app")
            self._add(Row("noted", f"Noted for {where}: {plain(r.get('text') or '', 140)}", NOTE, at, at))

    def _on_demonstration(self, r: dict, at: float) -> None:
        """Watching you show it how (live/demonstration.py): one row while it watches, closed when it ends."""
        if not self._card():
            return
        stage = r.get("stage")
        if stage == "start":
            self._close_think(at)
            self._add(Row("note", "Watching you", ACTIVE, at, live=True, note="say “done” when you're finished"))
            return
        row = self._active("note")
        if stage == "end" and row is not None:
            steps = [s for s in r.get("steps") or [] if s.get("kind") != "said"]
            row.finish(at, DONE, f"Watched you: {len(steps)} step{'s' if len(steps) != 1 else ''}", "")
        elif stage == "cancelled" and row is not None:
            row.finish(at, FAILED, "Stopped watching", "nothing kept")

    def _on_target(self, r: dict, at: float) -> None:
        if self.card is not None:
            app, title = r.get("app") or "", r.get("title") or ""
            self.card.where = f"{app} · {short(title, 50)}" if app and title else app or title

    def _on_pass_start(self, r: dict, at: float) -> None:
        if self._card():
            self._close_think(at)
            self._think = self._add(Row("think", "Looking", ACTIVE, at, live=True))

    def _on_model_start(self, r: dict, at: float) -> None:
        if self._card():
            if self._think is None or self._think.state != ACTIVE:
                self._think = self._add(Row("think", "Thinking", ACTIVE, at, live=True))
            else:
                self._think.text = "Thinking"

    def _on_check(self, r: dict, at: float) -> None:
        """The step brain's check line: what it sees and what it will do next, as written (thinking is off for it).
        It ends the pass's Thinking row, which becomes the reasoning row with the time it took."""
        if not self._card():
            return
        self.card.next = "" if r.get("complete") else str(r.get("next") or "")
        text = plain(r.get("text") or "", 110)
        if not text:
            return
        if self._think is not None and self._think.state == ACTIVE:
            row, self._think = self._think, None
            row.kind = "reason"
            row.finish(at, NOTE, text)
        else:
            self._add(Row("reason", text, NOTE, at, at))

    def _on_acting(self, r: dict, at: float) -> None:
        if not self._card():
            return
        said = str(r.get("said") or "")
        start = at
        if self._think is not None and self._think.state == ACTIVE:  # the look and the thought belong to this step
            start = self._think.started
            self._drop(self._think)
            self._think = None
        self._close_active(at, DONE, kinds=("action",))
        self._add(Row("action", said or "Acting", ACTIVE, start, live=True, said=said))
        if r.get("point"):
            self.point = tuple(r["point"])

    def _on_action(self, r: dict, at: float) -> None:
        if not self._card():
            return
        said = str(r.get("said") or "") or str(r.get("action") or "")
        row = self._active("action")
        if row is None or (row.said and said and row.said != said):
            run_s = float(r.get("run_s") or 0.0)
            row = self._add(Row("action", said, ACTIVE, at - run_s, said=said))
        self._finish_action(row, str(r.get("outcome") or ""), at)

    def _on_instant(self, r: dict, at: float) -> None:
        if not self._card():
            return
        intent = r.get("intent")
        if r.get("refused"):
            self._add(Row("instant", "Didn't do it", FAILED, at, at, note=reason(r["refused"])))
        elif intent == "find":
            n = r.get("matches") or 0
            self._add(Row("instant", f"Found {_quote(r.get('request') or '')} {n} time{'s' if n != 1 else ''}",
                          DONE, at, at, note="instant", seconds=r.get("seconds")))
        elif r.get("action"):
            said = str(r.get("said") or r.get("action"))
            row = self._active("action")
            if row is None:
                row = self._add(Row("action", said, ACTIVE, at, said=said))
            row.kind = "instant"
            self._finish_action(row, str(r.get("outcome") or ""), at)
            if row.state == DONE:
                row.note = "instant" if not row.note else f"{row.note} · instant"

    def _on_pass(self, r: dict, at: float) -> None:
        if r.get("early"):
            return
        if self._think is not None and self._think.state == ACTIVE:  # a pass with nothing to show for it
            self._drop(self._think)
            self._think = None

    def _on_setup(self, r: dict, at: float) -> None:
        if not self._card():
            return
        stage, goal = r.get("stage"), short(r.get("goal") or "", 70)
        if stage == "start":
            self._add(Row("setup", f"Setting up: {goal}", ACTIVE, at, live=True))
        elif stage in ("done", "failed"):
            row = self._active("setup") or self._add(Row("setup", "", ACTIVE, at))
            if stage == "done":
                row.finish(at, DONE, f"Set up: {goal}", short(r.get("evidence") or "", 70))
            else:
                row.finish(at, FAILED, "Setup not done", short(r.get("why") or goal, 80))

    def _on_scout(self, r: dict, at: float) -> None:
        if not self._card():
            return
        if r.get("stage") == "done":
            row = self._active("scout")
            if row is not None:
                n = r.get("actions") or 0
                row.finish(at, DONE, "Tried it first", f"{n} action{'s' if n != 1 else ''}")
                row.seconds = r.get("seconds")
            return
        what = f"{r.get('action') or ''} {r.get('target') or ''}".strip()
        ok = not str(r.get("outcome") or "ok").startswith(("not done", "error"))
        note = "nothing changed" if r.get("nothing") else ("" if ok else short(r.get("outcome"), 60))
        self._add(Row("scout", f"Tried {short(what, 50)}", DONE if ok else FAILED, at, at, note=note,
                      warn=bool(r.get("nothing"))))

    def _on_routine_attempt(self, r: dict, at: float) -> None:
        if not self._card():
            return
        ended = str(r.get("ended") or "")
        text, state = ROUTINE_ENDS.get(ended, ("Routine failed", FAILED))
        n = r.get("attempt")
        if n and n > 1:
            text += f" (try {n})"
        why = r.get("summary") if state == DONE else r.get("problem")
        why = re.sub(r"^(stopped before any code: |WARNING, not run yet: )", "", str(why or ""))
        row = self._active("routine") or self._active("run")
        if row is None:
            row = self._add(Row("routine", text, state, at))
        row.kind = "routine"
        row.finish(at, state, text, short(why, 90))
        row.detail = str(r.get("thinking") or "")
        row.seconds = round(float(r.get("model_seconds") or 0) + float(r.get("seconds") or 0), 2) or None

    def _on_verdict(self, r: dict, at: float) -> None:
        if not self._card():
            return
        row = self._active("verify") or self._add(Row("verify", "", ACTIVE, at))
        row.detail = str(r.get("thinking") or "")
        if r.get("complete"):
            row.finish(at, DONE, "Checked: it is done", plain(r.get("evidence") or "", 90))
        else:
            row.finish(at, FAILED, "Checked: not done yet", plain(r.get("missing") or "", 90))

    def _on_ladder(self, r: dict, at: float) -> None:
        if not self._card():
            return
        step = r.get("step")
        if step == "automate":
            self._add(Row("note", "Handing it to a routine", DONE, at, at))
        elif step == "rethink":
            row = self._active("rethink") or self._add(Row("rethink", "", ACTIVE, at))
            who = str(r.get("advisor") or r.get("by_name") or "")
            advice = plain(r.get("advice") or "", 400)
            row.finish(at, DONE, f"Second opinion{f' from {who}' if who else ''}: {advice or 'none given'}", "")
            row.detail = "\n\n".join(x for x in (advice if len(advice) > 110 else "",
                                                 str(r.get("thinking") or "")) if x)
        elif step == "advisor":
            row = self._active("think") or self._active("rethink")
            if row is not None and row.state == ACTIVE:
                self._drop(row)
            plan = [plain(str(x), 160) for x in (r.get("steps") or [])]
            text = plain(r.get("diagnosis") or "", 300) or (plan[0] if plan else "")
            row = self._add(Row("rethink", f"The advisor's advice: {text}", DONE, at, at))
            row.detail = "\n".join(f"{i}. {s}" for i, s in enumerate(plan, start=1))
        elif step == "advisor_takes_over":
            n = r.get("passes") or 0
            self._add(Row("note", f"The advisor takes over for up to {n} step{'s' if n != 1 else ''}", DONE, at, at))
        elif step == "advisor_hands_back":
            self._add(Row("note", "The advisor handed back", DONE, at, at, note=plain(r.get("why") or "", 80)))
        elif step == "stop":
            self._add(Row("note", "Stopped trying", FAILED, at, at, note=reason(r.get("why") or "")))

    def _on_advisor(self, r: dict, at: float) -> None:
        """What was sent to the cloud advisor, in its own plain line ("Asked the advisor (…) for advice: sent …")."""
        if self._card() and r.get("line"):
            self._close_think(at)
            self._add(Row("advisor", plain(r["line"], 200), NOTE, at, at))

    def _on_triage(self, r: dict, at: float) -> None:
        if not self._card() or r.get("by") == "hints":
            return
        why = plain(r.get("reason"), 160)
        words = TRIAGE_WORDS.get(r.get("kind"))
        text = f"{words}: {why}" if words and why else (words or why or "Doing it step by step")
        self._add(Row("reason", text, NOTE, at - float(r.get("seconds") or 0), at,
                      detail=str(r.get("thinking") or "")))

    def _on_review(self, r: dict, at: float) -> None:
        if not self._card() or r.get("progressing") is None:
            return
        words = "Progress check: getting there" if r["progressing"] else "Progress check: not getting anywhere"
        self._add(Row("reason", words, NOTE if r["progressing"] else FAILED, at, at, note=plain(r.get("why"), 90),
                      detail=str(r.get("thinking") or "")))

    def _on_checkpoint(self, r: dict, at: float) -> None:
        """A long task's checkpoint: one plain line ("10 min: 420 XP/min, up from 310. Now ...")."""
        if not self._card():
            return
        row = self._active("checkpoint")
        if row is not None:
            self._drop(row)
        self._add(Row("checkpoint", plain(r.get("line") or "", 220), NOTE, at, at,
                      detail=plain(r.get("summary") or "", 600)))

    def _on_ongoing(self, r: dict, at: float) -> None:
        if not self._card() or r.get("stage") != "start":
            return
        names = ", ".join(str(t.get("name")) for t in r.get("trackers") or []) or "nothing it can read"
        limit = f"for {r['minutes']:.0f} min" if r.get("minutes") else "until you stop it"
        self._add(Row("note", f"No finish: it keeps going {limit} and tracks {names}", NOTE, at, at))

    def _on_took_over(self, r: dict, at: float) -> None:
        if self._card():
            self._add(Row("note", f"You took over for {duration(float(r.get('seconds') or 0))}", NOTE, at, at))

    def _on_model_server(self, r: dict, at: float) -> None:
        if self._card():
            back = r.get("back")
            self._add(Row("note", "The local model server answers again" if back else
                          "The local model server did not come back", DONE if back else FAILED, at, at))

    def _on_effect(self, r: dict, at: float) -> None:
        if not self._card() or r.get("elements_changed") or r.get("pixels_changed") is True:
            return
        last = next((x for x in reversed(self.card.rows) if x.kind in ("action", "instant")), None)
        if last is not None and last.state == DONE and "nothing changed" not in last.note:
            last.note = "nothing changed" if not last.note else f"{last.note} · nothing changed"
            last.warn = True

    def _on_same_actions(self, r: dict, at: float) -> None:
        if self._card():
            self._close_think(at)
            self._add(Row("note", "Didn't repeat it", FAILED, at, at,
                          note=f"it already did that {r.get('times') or 2} times and nothing changed"))

    def _on_stale_target(self, r: dict, at: float) -> None:
        if self._card():
            self._close_think(at)
            self._add(Row("note", "Didn't do it", FAILED, at, at, note="the page changed while it was thinking"))

    def _on_refused(self, r: dict, at: float) -> None:
        if self._card() and self._active("action") is None:  # an action's own refusal shows on its row
            self._add(Row("note", "Didn't do it", FAILED, at, at, note=reason(r.get("why") or "")))

    def _on_task_end(self, r: dict, at: float) -> None:
        card = self.card
        if card is None or not card.running:
            return
        message = str(r.get("message") or "")
        body = message.lstrip("✅🛑💬🧪 ").strip()
        if message.startswith("🧪"):
            outcome, text, state = "dry_run", "Dry run finished", DONE
            body = body.removeprefix("dry run:").strip().removesuffix("; nothing was carried out")
        elif r.get("success"):
            outcome, state = "done", DONE
            text = "Done"
            for prefix, words in (("answered:", "Answered"), ("already done:", "Already done")):
                if body.startswith(prefix):
                    text, body = words, body[len(prefix):].strip()
        elif message.startswith("💬"):
            outcome, text, state = "waiting", "Waiting for your answer", WAITING
            body = ""
        elif message.startswith("stopped"):
            outcome, text, state = "stopped", "Stopped", FAILED
            body = body.removeprefix("stopped:").strip()
        else:
            outcome, text, state = "failed", "Couldn't finish", FAILED
            body = body.removeprefix("Stopped:").strip()
        self._close_active(at, DONE if state == DONE else FAILED)
        if self._think is not None:
            self._drop(self._think)
            self._think = None
        body = plain(body, 2000)
        self._add(Row("end", f"{text}: {body}" if body else text, state, at, at, lines=READ_LINES))
        card.ended, card.outcome, card.message, card.next = at, outcome, body, ""
        self.confirm = None
        self._result_at = at
        self._result = "done" if state == DONE else "waiting" if state == WAITING else \
            ("idle" if outcome == "stopped" else "error")
        self.recent.insert(0, Recent(card.title, outcome, card.seconds(at), at, card))
        del self.recent[self.recent_limit:]

    # ------------------------------------------------------------------ outputs

    def header(self, now: float | None = None) -> tuple[str, str]:
        """(state, word) for the header's dot and text."""
        now = self.clock() if now is None else now
        state = self._state(now)
        return state, STATE_WORDS[state]

    def marker(self, now: float | None = None) -> Marker:
        """What the companion marker shows: where, in which state, with which words."""
        now = self.clock() if now is None else now
        state = self._state(now)
        running = self.card is not None and self.card.running
        label = {"idle": "", "loading": "Loading", "listening": "Listening", "thinking": "Thinking",
                 "working": "Working", "waiting": "Waiting for you", "paused": "Paused", "done": "Done",
                 "observing": "Watching you"}.get(state, "")
        if state == "error":
            failed = next((r for r in reversed(self.card.rows) if r.state == FAILED), None) if self.card else None
            words = (self.card.message if self.card is not None else "") or \
                (failed.note or failed.text if failed is not None else "")
            label = short(words, 32) if words else "Something went wrong"
        point = self.point if running or state in ("done", "error") else None
        return Marker(state, label, point if state not in ("idle", "listening", "observing") else None,
                      running and state not in ("idle", "observing"))  # watching you: beside your cursor, no stop

    def is_busy(self) -> bool:
        """Something on screen changes by itself (a clock, a live timer, a fading result): redraw on a timer."""
        return (self.card is not None and self.card.running) or self._result_at is not None or \
            self.status_state in ("listening", "thinking", "loading") or self.dictation.visible(self.clock())

    def load_recent(self, runs: Path, limit: int | None = None) -> None:
        """The newest finished tasks from <home>/runs (their run.jsonl), after the ones this session saw."""
        limit = limit or self.recent_limit
        for item in recent_runs(runs, limit):
            seen = any(r.title == item.title and abs(r.ended - item.ended) < 3 for r in self.recent)
            if not seen and len(self.recent) < limit:
                self.recent.append(item)
        self.recent.sort(key=lambda r: r.ended, reverse=True)
        self.version += 1

    # ------------------------------------------------------------------ helpers

    def _state(self, now: float) -> str:
        if self.confirm is not None:
            return "waiting"
        state = STATE_OF.get(self.status_state, "working")
        if self.card is not None and self.card.running:
            return "working" if state in ("idle", "done") else state
        if self._result_at is not None and now - self._result_at <= RESULT_SHOWN_S and (
                self.status_at <= self._result_at or state in ("idle", "working", "done")):
            return self._result  # how the last task ended, for a few seconds (a newer status of its own wins)
        return state if state in ("listening", "thinking", "loading", "paused", "error", "working", "observing") and \
            (self._result_at is None or self.status_at > self._result_at) else "idle"

    def _at(self, at) -> float:
        return float(at) if at is not None else self.clock()

    def _card(self) -> bool:
        return self.card is not None and self.card.running

    def _add(self, row: Row) -> Row:
        rows = self.card.rows
        rows.append(row)
        if len(rows) > self.max_rows:
            del rows[:len(rows) - self.max_rows]  # the newest stay (the request is the card's title)
        self.version += 1
        return row

    def _drop(self, row: Row) -> None:
        if self.card is not None and row in self.card.rows:
            self.card.rows.remove(row)

    def _active(self, kind: str) -> Row | None:
        if self.card is None:
            return None
        return next((r for r in reversed(self.card.rows) if r.kind == kind and r.state in (ACTIVE, WAITING)), None)

    def _start(self, kind: str, text: str, at: float) -> Row:
        self._close_think(at)
        row = self._active(kind)
        if row is not None and row.text == text:
            return row
        if row is not None:
            row.finish(at)
        return self._add(Row(kind, text, ACTIVE, at, live=True))

    def _close_think(self, at: float) -> None:
        if self._think is not None and self._think.state == ACTIVE:
            self._drop(self._think)
        self._think = None

    def _close_active(self, at: float, state: str, kinds: tuple | None = None) -> None:
        for row in self.card.rows if self.card is not None else []:
            if row.state in (ACTIVE, WAITING) and (kinds is None or row.kind in kinds):
                row.finish(at, state)

    def _finish_action(self, row: Row, outcome: str, at: float) -> None:
        said = row.said or row.text
        if outcome.startswith("ok") and "dry run" in outcome:
            ask = re.search(r"would ask you first \(([^)]*)\)", outcome)
            row.finish(at, DONE, would(said), f"would ask you first: {ask.group(1)}" if ask else "dry run")
        elif outcome.startswith("ok"):
            row.finish(at, DONE, past(said), "used your cursor" if "used your cursor" in outcome else row.note)
        else:
            row.finish(at, FAILED, imperative(said), reason(outcome))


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


def replay(path: Path) -> Card | None:
    """A finished task's timeline, rebuilt from its run log the way the live session built it."""
    tl = Timeline(clock=lambda: 0.0)
    try:
        with Path(path).open(encoding="utf-8") as f:
            for line in f:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                for big in ("prompt", "raw", "code", "block", "facts"):
                    record.pop(big, None)
                tl.event(record)
    except OSError:
        return None
    return tl.card


# ---------------------------------------------------------------- the marker's movement (no AppKit either)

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
    import math

    k = 1.0 - math.exp(-rate * max(0.0, dt))
    x = current[0] + (target[0] - current[0]) * k
    y = current[1] + (target[1] - current[1]) * k
    if abs(target[0] - x) < 0.5 and abs(target[1] - y) < 0.5:
        return target
    return (x, y)


# ---------------------------------------------------------------- the transcript's words (session logs, chat output)
# Two levels: the transcript (the panel, the popover, `wingman chat`) says what happened in plain words; agent.log
# and run.jsonl keep the full detail (element ids, lanes, timings, raw replies, the whole evidence).

_IDS = re.compile(r"\s*\((?:[^()]*\[\d+\][^()]*)\)|\s*\[\d+\]|\s*\bid \d+\b|\s*\b(?:element|tab|popup|button|"
                  r"field) (?=[,.;)]|$)")
_STOPPED = {"the last action changed what it acted on": "that changed what it acted on",
            "something new appeared on screen": "something new appeared on screen",
            "the next target is gone": "what it meant to act on next is gone"}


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
