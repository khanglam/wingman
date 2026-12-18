"""The panel's view of the one event stream, with no AppKit in it, so it is testable. Events go in (Face.apply); the
header, the task card, the flow and the ending come out. popover.py and marker.py only draw them; agent.log is the
other renderer of the same events (log_text.py).

    ◆ Wingman   qwen4 · local   ● Working  ⚙          the acting model and where it runs (click: switch)
    ╭ Search Wikipedia for Voyager 1          0:12  ■ ╮
    │ Safari · en.wikipedia.org                        │
    │ Now   the search box is empty                    │  as the model wrote them, never a made-up plan
    │ Next  type the query                             │
    │ ┊ the page shows the search field                │  the working model's own check line
    │ ✓ Clicked “Search”                               │
    │ ✓ Pressed Return (2×)                            │  repeats grouped
    │ ✗ Click “Go”   it is not on screen now           │  failures with their cause
    │ ╭ checking · gpt-4.1-mini ☁ · 1.8 s ─────────╮   │  every other model call, in a tinted box
    │ │ The article is open. ▸ full reasoning     │   │
    │ ╰───────────────────────────────────────────╯   │
    │ 💬 use the English one                           │  what you said
    │ ✅ Done: the Voyager 1 article is open.          │  the ending, never cut
    │                                     Open log ↗ │
    ╰──────────────────────────────────────────────────╯

Everything shown comes from an event: nothing here guesses what the engine did not say. Growth is bounded: the last
LIVE_ROWS rows stay as rows; older ones fold into one summary per checkpoint stretch (the full detail is in the log).
Times are the events' own wall-clock `ts`, so a run.jsonl read back gives the same rows.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from wingman.live.dictation import Dictation
from wingman.live.words import Marker, duration, imperative, past, plain, reason, short, title_of

OK, FAILED, RUNNING, WAITING, NOTE = "ok", "failed", "running", "waiting", "note"
LIVE_ROWS = 120         # rows kept as rows; older ones fold into a summary per checkpoint stretch
MAX_SUMMARIES = 24      # summaries kept; the oldest two merge past this
CONCLUSION_CHARS = 220  # a model call's conclusion, cut at a sentence (all of it opens with "▸ full reasoning")

STATE_OF = {"idle": "idle", "listening": "listening", "thinking": "thinking", "loading": "loading",
            "acting": "working", "watching": "working", "covered": "working", "confirm": "waiting",
            "paused": "paused", "error": "error", "done": "done", "stopped": "idle", "observing": "observing"}
STATE_WORDS = {"idle": "Idle", "listening": "Listening", "thinking": "Thinking", "loading": "Loading model",
               "working": "Working", "waiting": "Waiting for you", "paused": "Paused", "error": "Error",
               "done": "Done", "observing": "Watching you"}
RESULT_SHOWN_S = 6.0    # "Done" / "Error" stay in the header and on the marker this long

ACTING_ROLES = ("text brain", "reactive model")   # their calls are the actions; every other call gets a box
ROLE_WORDS = {"advisor": "helper", "checking": "checking", "careful": "planner", "coder": "script writer",
              "deep coder": "script writer", "triage": "deciding"}
OK_OUTCOMES = ("done", "answered", "already_done", "dry_run")
ENDING_WORDS = {"done": "Done", "answered": "Answered", "already_done": "Already done", "dry_run": "Dry run",
                "failed": "Couldn't finish", "stopped": "Stopped", "waiting": "Waiting for your answer"}


@dataclass
class Chip:
    """The acting model and where it runs: "qwen4 · local", "gpt-4.1-mini · cloud"."""

    name: str
    where: str   # local | cloud

    @property
    def text(self) -> str:
        return f"{self.name} · {self.where}"


@dataclass
class Row:
    kind: str                 # thought | action | call | you | said | note | checkpoint
    text: str
    state: str = NOTE         # ok | failed | running | waiting | note
    ts: float = 0.0
    id: str = ""
    cause: str = ""           # a failure's cause, a few words
    cursor: bool = False      # the real cursor was used
    count: int = 1            # repeats grouped: "(2×)"
    model: str = ""           # the acting model, only when it differs from the header's
    seconds: float | None = None   # measured; hover and the file only, never in a row
    role: str = ""            # a model call's role, in plain words
    cloud: bool = False       # it left the Mac
    conclusion: str = ""      # what the call concluded, cut at a sentence
    reasoning: str | None = None   # what the model wrote; None: it returned none
    segment: int = 0          # the checkpoint stretch it belongs to

    def same_as(self, other: "Row") -> bool:
        return (self.kind == other.kind == "action" and self.state == other.state != RUNNING
                and (self.text, self.cause, self.cursor, self.model) ==
                (other.text, other.cause, other.cursor, other.model))

    def hover(self) -> str:
        """The tooltip: the row's words plus what rows leave out (its timing)."""
        parts = [self.text + (f" — {self.cause}" if self.cause else "")]
        if self.seconds is not None:
            parts.append(f"took {self.seconds:.2f} s")
        if self.model:
            parts.append(f"by {self.model}")
        return " · ".join(parts)


@dataclass
class Summary:
    """Older rows of one checkpoint stretch, folded: counts only (the rows are in the log)."""

    segment: int
    first: float
    last: float
    actions: int = 0
    failed: int = 0
    calls: int = 0
    cloud_calls: int = 0
    thoughts: int = 0
    yours: int = 0

    def take(self, row: Row) -> None:
        self.last = max(self.last, row.ts)
        if row.kind == "action":
            self.actions += row.count
            self.failed += row.count if row.state == FAILED else 0
        elif row.kind == "call":
            self.calls += 1
            self.cloud_calls += row.cloud
        elif row.kind == "thought":
            self.thoughts += 1
        elif row.kind == "you":
            self.yours += 1

    def merge(self, other: "Summary") -> None:
        self.first, self.last = min(self.first, other.first), max(self.last, other.last)
        for name in ("actions", "failed", "calls", "cloud_calls", "thoughts", "yours"):
            setattr(self, name, getattr(self, name) + getattr(other, name))

    @property
    def text(self) -> str:
        where = "Before the first checkpoint" if self.segment == 0 else f"After checkpoint {self.segment}"
        bits = [f"{self.actions} action{'s' if self.actions != 1 else ''}"
                + (f" ({self.failed} failed)" if self.failed else "")]
        if self.calls:
            bits.append(f"{self.calls} model call{'s' if self.calls != 1 else ''}"
                        + (f" ({self.cloud_calls} cloud)" if self.cloud_calls else ""))
        if self.yours:
            bits.append(f"{self.yours} from you")
        return f"{where}: {', '.join(bits)} · {duration(max(0.0, self.last - self.first))}"


@dataclass
class Ending:
    ok: bool
    outcome: str        # events.TaskEnd's outcome
    result: str         # one sentence, never cut
    learned: list[str] = field(default_factory=list)

    @property
    def mark(self) -> str:
        return "✅" if self.ok else "✗"

    @property
    def words(self) -> str:
        return ENDING_WORDS.get(self.outcome, self.outcome)


@dataclass
class Card:
    title: str
    request: str
    started: float
    app: str = ""
    site: str = ""
    window: str = ""
    ended: float | None = None
    now: str = ""             # the model's "now", as written
    next: str = ""            # the model's "next", as written
    strategy: str = ""        # a long task's strategy page
    numbers: dict = field(default_factory=dict)   # tracked numbers, name -> value as text
    checkpoints: int = 0
    spend: tuple | None = None   # (model, cost, per_hour) of a cloud reactive model
    log_path: str = ""
    ending: Ending | None = None

    @property
    def running(self) -> bool:
        return self.ended is None

    def seconds(self, now: float) -> float:
        return (self.ended if self.ended is not None else now) - self.started

    def clock(self, now: float) -> str:
        s = max(0, int(self.seconds(now)))
        return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"

    @property
    def where(self) -> str:
        return " · ".join(x for x in (self.app, self.site or short(self.window, 60)) if x)


class Face:
    def __init__(self, clock: Callable[[], float] = time.time, live_rows: int = LIVE_ROWS):
        self.clock = clock
        self.live_rows = live_rows
        self.version = 0                     # bumped on every change: redraw only when needed
        self.status_state, self.status_detail, self.status_at = "idle", "", clock()
        self.chip: Chip | None = None
        self.card: Card | None = None
        self.rows: list[Row] = []
        self.summaries: list[Summary] = []
        self.confirm: tuple[str, str] | None = None
        self.point: tuple | None = None
        self.dictation = Dictation()
        self._open: dict[tuple, Row] = {}    # running action / call rows by ("a" | "c", id)
        self._result_at: float | None = None
        self._result = ""

    # ------------------------------------------------------------------ input

    def apply(self, ev) -> None:
        handler = getattr(self, f"_on_{ev.kind}", None)
        if handler is not None:
            handler(ev, float(getattr(ev, "ts", None) or self.clock()))
            self.version += 1

    def ask(self, question: str, reason_: str = "") -> None:
        self.confirm = (question, reason_)
        self.version += 1

    def answered(self, ok: bool) -> None:
        self.confirm = None
        self.version += 1

    # ------------------------------------------------------------------ events

    def _on_status(self, ev, at):
        self.status_state, self.status_detail, self.status_at = ev.state, ev.detail or "", at

    def _on_model(self, ev, at):
        self.chip = Chip(ev.name, ev.where)

    def _on_task_start(self, ev, at):
        self.card = Card(title_of(ev.request), ev.request, at, app=ev.app, site=ev.site, window=ev.window)
        self.rows, self.summaries, self._open = [], [], {}
        self.point, self.confirm = None, None
        self._result_at, self._result = None, ""
        self.dictation.clear()

    def _on_target(self, ev, at):
        card = self.card
        if card is not None and card.running:
            if ev.app != card.app:
                card.site = ""
            card.app, card.window = ev.app, ev.window

    def _on_run_dir(self, ev, at):
        if self.card is not None:
            self.card.log_path = ev.path

    def _on_thought(self, ev, at):
        if not self._running():
            return
        self.card.now, self.card.next = ev.now or "", ev.next or ""
        text = plain(ev.text, 160)
        if text:
            self._add(Row("thought", text, NOTE, at))

    def _on_action_start(self, ev, at):
        if not self._running():
            return
        row = self._add(Row("action", plain(ev.said, 120), RUNNING, at, id=str(ev.id)))
        self._open[("a", ev.id)] = row
        if getattr(ev, "point", None):
            self.point = tuple(ev.point)

    def _on_action_end(self, ev, at):
        if not self._running():
            return
        row = self._open.pop(("a", ev.id), None)
        if row is None or row not in self.rows:
            row = self._add(Row("action", "", RUNNING, at, id=str(ev.id)))
        row.state = OK if ev.ok else FAILED
        row.text = plain(past(ev.said) if ev.ok else imperative(ev.said), 120)
        row.cause = "" if ev.ok else reason(ev.cause or "", 60)
        row.cursor, row.seconds = bool(ev.real_cursor), ev.seconds
        row.model = ev.model if ev.model and self.chip is not None and ev.model != self.chip.name else ""
        if getattr(ev, "point", None):
            self.point = tuple(ev.point)
        last = self.rows[-2] if len(self.rows) > 1 and self.rows[-1] is row else None
        if last is not None and last.same_as(row):
            self.rows.pop()
            last.count += 1
            last.seconds = (last.seconds or 0) + (row.seconds or 0) if row.seconds is not None else last.seconds

    def _on_call_start(self, ev, at):
        if not self._running() or ev.role in ACTING_ROLES:
            return
        self._open[("c", ev.id)] = self._add(Row("call", "", RUNNING, at, id=str(ev.id), role=role_words(ev.role),
                                                 model=ev.model, cloud=bool(ev.cloud)))

    def _on_call(self, ev, at):
        if not self._running() or ev.role in ACTING_ROLES:
            return
        row = self._open.pop(("c", ev.id), None)
        if row is None or row not in self.rows:
            row = self._add(Row("call", "", RUNNING, at, id=str(ev.id)))
        row.state = FAILED if ev.error else NOTE
        row.role, row.model, row.cloud = role_words(ev.role), ev.model, bool(ev.cloud)
        row.seconds = ev.seconds
        row.conclusion = plain(ev.conclusion or (f"Failed: {ev.error}" if ev.error else ""), CONCLUSION_CHARS)
        row.reasoning = ev.reasoning if ev.reasoning and str(ev.reasoning).strip() else None
        row.text = row.conclusion

    def _on_user(self, ev, at):
        self.dictation.clear()
        if self._running() and ev.as_ != "request":
            self._add(Row("you", " ".join(ev.text.split()), NOTE, at))

    def _on_say(self, ev, at):
        if self._running():
            self._add(Row("said", " ".join(ev.text.split()), WAITING if ev.asking else NOTE, at))

    def _on_spend(self, ev, at):
        if self.card is not None:
            self.card.spend = (ev.model, float(ev.cost), float(ev.per_hour))

    def _on_checkpoint(self, ev, at):
        if not self._running():
            return
        card = self.card
        card.checkpoints = max(card.checkpoints + 1, ev.index)
        card.strategy = ev.strategy or card.strategy
        card.numbers = dict(ev.numbers or {}) or card.numbers
        self._add(Row("checkpoint", plain(ev.line, 220), NOTE, at))

    def _on_demonstration(self, ev, at):
        if not self._running():
            return
        if ev.stage == "start":
            self._open[("d", 0)] = self._add(Row("note", "Watching you · say “done” when you're finished", RUNNING,
                                                 at))
            return
        if ev.stage == "understood":
            if ev.readback:
                self._add(Row("said", f"Understood: {' '.join(ev.readback.split())}", NOTE, at))
            return
        row = self._open.pop(("d", 0), None)
        if row is None:
            return
        if ev.stage == "end":
            row.state, row.text = OK, f"Watched you: {ev.steps} step{'s' if ev.steps != 1 else ''}"
        else:
            row.state, row.text = FAILED, "Stopped watching: nothing kept"

    def _on_confirm(self, ev, at):
        self.confirm = (ev.question, ev.reason)

    def _on_confirmed(self, ev, at):
        self.confirm = None

    def _on_learned(self, ev, at):
        ending = self.card.ending if self.card is not None else None
        if ending is not None:
            ending.learned += [" ".join(x.split()) for x in ev.lines if x.strip() and x not in ending.learned]

    def _on_task_end(self, ev, at):
        if self._running():
            self._end(Ending(ev.outcome in OK_OUTCOMES, ev.outcome, " ".join(str(ev.result or "").split()),
                             [" ".join(str(x).split()) for x in ev.learned or [] if str(x).strip()]), at)

    def _end(self, ending: Ending, at: float) -> None:
        card = self.card
        for row in self._open.values():
            if row.state == RUNNING:
                row.state = FAILED if row.kind == "action" else NOTE
        self._open = {}
        card.ended, card.ending = at, ending
        card.now = card.next = ""
        self.confirm = None
        self._result_at = at
        self._result = "done" if ending.ok else {"waiting": "waiting", "stopped": "idle"}.get(ending.outcome,
                                                                                               "error")

    # ------------------------------------------------------------------ output

    def header(self, now: float | None = None) -> tuple[str, str]:
        state = self._state(self.clock() if now is None else now)
        return state, STATE_WORDS[state]

    def marker(self, now: float | None = None) -> Marker:
        now = self.clock() if now is None else now
        state = self._state(now)
        running = self._running()
        label = {"idle": "", "loading": "Loading", "listening": "Listening", "thinking": "Thinking",
                 "working": "Working", "waiting": "Waiting for you", "paused": "Paused", "done": "Done",
                 "observing": "Watching you"}.get(state, "")
        if state == "error":
            ending = self.card.ending if self.card is not None else None
            label = short(ending.result, 32) if ending is not None and ending.result else "Something went wrong"
        point = self.point if running or state in ("done", "error") else None
        return Marker(state, label, point if state not in ("idle", "listening", "observing") else None,
                      running and state not in ("idle", "observing"))

    def is_busy(self) -> bool:
        """Something changes by itself (the clock, a fading result): redraw on a timer."""
        return self._running() or self._result_at is not None or \
            self.status_state in ("listening", "thinking", "loading") or self.dictation.visible(self.clock())

    # ------------------------------------------------------------------ helpers

    def _running(self) -> bool:
        return self.card is not None and self.card.running

    def _add(self, row: Row) -> Row:
        row.segment = self.card.checkpoints if self.card is not None else 0
        self.rows.append(row)
        while len(self.rows) > self.live_rows:
            self._fold(self.rows.pop(0))
        return row

    def _fold(self, row: Row) -> None:
        if row.state == RUNNING:
            self._open = {k: v for k, v in self._open.items() if v is not row}
        last = self.summaries[-1] if self.summaries else None
        if last is None or last.segment != row.segment:
            last = Summary(row.segment, row.ts, row.ts)
            self.summaries.append(last)
        last.take(row)
        if len(self.summaries) > MAX_SUMMARIES:
            first = self.summaries.pop(0)
            self.summaries[0].merge(first)
            self.summaries[0].segment = first.segment

    def _state(self, now: float) -> str:
        if self.confirm is not None:
            return "waiting"
        state = STATE_OF.get(self.status_state, "working")
        if self._running():
            return "working" if state in ("idle", "done") else state
        if self._result_at is not None and now - self._result_at <= RESULT_SHOWN_S and (
                self.status_at <= self._result_at or state in ("idle", "working", "done")):
            return self._result
        return state if state in ("listening", "thinking", "loading", "paused", "error", "working", "observing") and \
            (self._result_at is None or self.status_at > self._result_at) else "idle"


def role_words(role: str) -> str:
    return ROLE_WORDS.get(role, role.replace("_", " "))
