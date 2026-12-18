"""The panel's view of the one event stream, with no AppKit in it, so it is testable. Events go in (Face.apply); the
header, the task card, the flow and the ending come out. popover.py and marker.py only draw them; agent.log is the
other renderer of the same events (log_text.py).

    ◆ Wingman   qwen4 · local   ● Working  ⚙          the acting model and where it runs (click: switch)
    ╭ Search Wikipedia for Voyager 1          0:12  ■ ╮
    │ Safari · en.wikipedia.org                        │
    │ Now   the search box is empty                    │  as the model wrote them, never a made-up plan
    │ Next  type the query                             │
    │ Cost  $0.18 this task · $1.42 of $10.00 today    │  hosted spend; none for a local-only task
    │ Paused: hosted models reached today's cap (…)    │  at the soft target or a hard cap: its one line
    │ ┊ the page shows the search field                │  the working model's earlier check lines
    │ ✓ Clicked “Search”                               │
    │ ✓ Pressed Return (2×)                            │  repeats grouped
    │ ✗ Click “Go”   it is not on screen now           │  failures with their cause
    │ ╭ Result check · gpt-4.1-mini · ☁ cloud · 1.8 s ╮│  every other model call, in a tinted box
    │ │ The article is open.  ▸ Show reasoning        ││
    │ ╰───────────────────────────────────────────────╯│
    │                         💬 use the English one   │  what you typed or said during the task
    │ ✓ Done: the Voyager 1 article is open.           │  the ending, never cut
    │                                       Open log ↗ │
    ╰──────────────────────────────────────────────────╯

Everything shown comes from an event: nothing here guesses what the engine did not say. Text is never cut here (the
view wraps it). Each event carries its task's number: one stamped with another task's number (the next task's
folder, announced before that task starts) never lands on this task's card, and a call box needs its start seen on
this card. The engine stamps an event with the task current when it is published, and background learning with the
task it was submitted for, so learning that finishes after the next task has started stays on its own card. Growth is
bounded: the last LIVE_ROWS rows stay as rows; older ones fold into one summary per checkpoint stretch (the full
detail is in the log). Times are the events' own wall-clock `ts`, so a run.jsonl read back gives the same rows.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from wingman.live.dictation import Dictation
from wingman.live.spend import soft_line
from wingman.live.words import (ROLE_WORDS, Marker, duration, imperative, looks_raw, money, past,  # noqa: F401
                                plain, readable_evidence, reason, reply_words, role_words, title_of, where_words)

OK, FAILED, RUNNING, WAITING, NOTE = "ok", "failed", "running", "waiting", "note"
CONFIRM_ARM_S = 1.0     # the confirmation card takes a key (Return) as Allow only this long after it showed
TYPED_RECENTLY_S = 3.0  # ... and is not made the key window at all if he typed this recently (it may be in his app)
LIVE_ROWS = 120         # rows kept as rows; older ones fold into a summary per checkpoint stretch
MAX_SUMMARIES = 24      # summaries kept; the oldest two merge past this
WHOLE = 100_000         # plain()'s limit for text that is never cut

STATE_OF = {"idle": "idle", "listening": "listening", "thinking": "thinking", "loading": "loading",
            "acting": "working", "watching": "working", "covered": "working", "confirm": "waiting",
            "paused": "paused", "error": "error", "done": "done", "stopped": "idle", "observing": "observing"}
STATE_WORDS = {"idle": "Idle", "listening": "Listening", "thinking": "Thinking", "loading": "Loading model",
               "working": "Working", "waiting": "Waiting for you", "paused": "Paused", "error": "Error",
               "done": "Done", "observing": "Watching you"}
RESULT_SHOWN_S = 6.0    # "Done" / "Error" stay in the header and on the marker this long

ACTING_ROLES = ("text brain", "reactive model")   # their calls are the actions; every other call gets a box
OK_OUTCOMES = ("done", "answered", "already_done", "dry_run")
# your_turn: not an outcome the engine sends; a task that ended at a human-verification check it refused (a
# hand-over to you, not a failure) is shown that way (shown_outcome)
ENDING_WORDS = {"done": "Done", "answered": "Answered", "already_done": "Already done", "dry_run": "Dry run",
                "failed": "Couldn't finish", "stopped": "Stopped", "waiting": "Waiting for your answer",
                "your_turn": "Your turn"}
ENDING_MARKS = {"failed": "✗", "stopped": "■", "waiting": "?", "your_turn": "?"}   # every other outcome: ✓
# The engine's end messages start with the outcome's own word ("answered: …", "stopped: you pressed Stop"): said
# once, by the ending's words, not twice.
SAID_FIRST = {"done": ("done",), "answered": ("answered",), "already_done": ("already done",),
              "dry_run": ("dry run",), "stopped": ("stopped",), "waiting": ("waiting for your answer",)}


@dataclass
class Chip:
    """The acting model and where it runs: "qwen4 · local", "gpt-4.1-mini · ☁ cloud"."""

    name: str
    where: str   # local | cloud
    role: str = ""   # events.Model's role ("text brain" | "reactive model")

    @property
    def text(self) -> str:
        return f"{self.name} · {where_words(self.where == 'cloud')}"


@dataclass
class Row:
    kind: str                 # thought | action | call | you | said | note | checkpoint
    text: str
    state: str = NOTE         # ok | failed | running | waiting | note
    ts: float = 0.0
    id: str = ""
    cause: str = ""           # a failure's cause, in plain words
    cursor: bool = False      # the real cursor was used
    count: int = 1            # repeats grouped: "(2×)"
    model: str = ""           # the acting model, only when it differs from the header's
    seconds: float | None = None   # measured; hover and the file only, never in an action row
    role: str = ""            # a model call's role, in the owner's words
    cloud: bool = False       # it left the Mac
    conclusion: str = ""      # what the call concluded, in words, whole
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
            parts.append(f"took {duration(self.seconds)}")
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
                        + (f" ({self.cloud_calls} {where_words(True)})" if self.cloud_calls else ""))
        if self.yours:
            bits.append(f"{self.yours} message{'s' if self.yours != 1 else ''} from you")
        return f"{where}: {', '.join(bits)} · {duration(max(0.0, self.last - self.first))}"


@dataclass
class Ending:
    ok: bool
    outcome: str        # events.TaskEnd's outcome
    result: str         # what follows the ending's words, plain and whole ("" when there is nothing more to say)
    learned: list[str] = field(default_factory=list)
    evidence: str = ""  # what the result check saw, as it wrote it, when that was not words for a person (opens)

    @property
    def mark(self) -> str:
        return ENDING_MARKS.get(self.outcome, "✓")

    @property
    def words(self) -> str:
        return ENDING_WORDS.get(self.outcome, "Ended")

    @property
    def line(self) -> str:
        """'Done: the article is open.', or only 'Stopped' when there is nothing more to say."""
        return f"{self.words}: {self.result}" if self.result else self.words


@dataclass
class Card:
    title: str
    request: str
    started: float
    task: int = 0             # the task's number in this session (events' `task`); 0: not stamped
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
    hosted: float = 0.0       # this task's hosted spend so far (events.Budget's task_cost; TaskEnd's cost at the end)
    hosted_used: bool = False  # anything hosted was called for it (a local-only task shows no cost)
    day: float = 0.0          # today's hosted spend (Budget's day; TaskEnd's day_cost at the end)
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
        return " · ".join(x for x in (self.app, self.site or self.window) if x)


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
        self._claim = ""                     # the working model's last check line that said the task is done
        self._folders: dict[int, str] = {}   # run folders announced for a task that has not started yet
        self.budget = None                   # the last events.Budget: spend against the caps (not per task)
        self.idle_notice = ""                # the engine's last notice with no task on the card (shown instead of
                                             # the hint until a task starts)

    # ------------------------------------------------------------------ input

    def apply(self, ev) -> None:
        handler = getattr(self, f"_on_{ev.kind}", None)
        if handler is not None:
            handler(ev, float(getattr(ev, "ts", None) or self.clock()))
            self.version += 1

    @staticmethod
    def card_question(description: str, acting: str = "") -> str:
        """The confirmation card's question: a full question (the gate's "I'm about to type into your open document
        in TextEdit. OK?", a per-app question) is shown as it is; an action is "Allow <it>?"."""
        if description.rstrip().endswith("?"):
            return description.strip()
        return f"Allow {acting[:1].lower() + acting[1:]}?" if acting else f"Allow: {description}?"

    @staticmethod
    def confirm_key_ok(shown_at: float, now: float) -> bool:
        """A key (Return) may answer Allow only after the card was on screen CONFIRM_ARM_S: a keystroke he was already
        typing is never an approval."""
        return now - shown_at >= CONFIRM_ARM_S

    @staticmethod
    def may_take_keys(typed_at: float | None, now: float) -> bool:
        """The card's panel is made the key window only if he has not typed in the last TYPED_RECENTLY_S."""
        return typed_at is None or now - typed_at >= TYPED_RECENTLY_S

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
        self.chip = Chip(ev.name, ev.where, ev.role)

    def _on_task_start(self, ev, at):
        task = int(getattr(ev, "task", 0) or 0)
        self.card = Card(title_of(ev.request), ev.request, at, task=task, app=ev.app, site=ev.site,
                         window=ev.window, log_path=self._folders.get(task, ""))
        self._folders = {}
        self.rows, self.summaries, self._open = [], [], {}
        self.point, self.confirm = None, None
        self._result_at, self._result, self._claim = None, "", ""
        self.idle_notice = ""
        self.dictation.clear()

    def _on_target(self, ev, at):
        if self._live(ev):
            card = self.card
            if ev.app != card.app:
                card.site = ""
            card.app, card.window = ev.app, ev.window

    def _on_run_dir(self, ev, at):
        if self._mine(ev):
            self.card.log_path = ev.path
        else:  # announced before its task starts (the folder is made first): kept for that task's card
            self._folders[int(getattr(ev, "task", 0) or 0)] = ev.path

    def _on_thought(self, ev, at):
        if not self._live(ev):
            return
        self.card.now, self.card.next = ev.now or "", ev.next or ""
        text = plain(ev.text, WHOLE)
        if ev.complete and text:
            self._claim = text
        if text:
            self._add(Row("thought", text, NOTE, at))

    def _on_action_start(self, ev, at):
        if not self._live(ev):
            return
        row = self._add(Row("action", plain(ev.said, WHOLE), RUNNING, at, id=str(ev.id)))
        self._open[("a", ev.id)] = row
        if getattr(ev, "point", None):
            self.point = tuple(ev.point)

    def _on_action_end(self, ev, at):
        if not self._live(ev):
            return
        row = self._open.pop(("a", ev.id), None)
        if row is None or row not in self.rows:
            row = self._add(Row("action", "", RUNNING, at, id=str(ev.id)))
        row.state = OK if ev.ok else FAILED
        row.text = plain(past(ev.said) if ev.ok else imperative(ev.said), WHOLE)
        row.cause = "" if ev.ok else reason(ev.cause or "", WHOLE)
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
        if not self._live(ev) or ev.role in ACTING_ROLES:
            return
        self._open[("c", ev.id)] = self._add(Row("call", "", RUNNING, at, id=str(ev.id), role=role_words(ev.role),
                                                 model=ev.model, cloud=bool(ev.cloud)))

    def _on_call(self, ev, at):
        if not self._mine(ev) or ev.role in ACTING_ROLES:
            return
        row = self._open.pop(("c", ev.id), None)
        if row is None or row not in self.rows:
            return  # its start was not on this card (another task's call, stamped late; or folded away)
        row.state = FAILED if ev.error else NOTE
        row.role, row.model, row.cloud = role_words(ev.role), ev.model, bool(ev.cloud)
        row.seconds = ev.seconds
        words = reply_words(ev.conclusion or "")
        row.conclusion = words or (f"Failed: {plain(ev.error, WHOLE)}" if ev.error else "")
        row.reasoning = ev.reasoning if ev.reasoning and str(ev.reasoning).strip() else None
        row.text = row.conclusion

    def _on_user(self, ev, at):
        self.dictation.clear()
        if self._live(ev) and ev.as_ != "request":
            self._add(Row("you", " ".join(ev.text.split()), NOTE, at))

    def _on_say(self, ev, at):
        if self._live(ev):
            self._said(" ".join(ev.text.split()), WAITING if ev.asking else NOTE, at)

    def _on_notice(self, ev, at):
        text = plain(ev.line, WHOLE)
        if not text:
            return
        text = text[:1].upper() + text[1:]
        if self._live(ev):
            self._add(Row("note", text, NOTE, at))
        else:  # between tasks (Input Monitoring off, an unfinished long task at startup)
            self.idle_notice = text

    def _said(self, text: str, state: str, at: float) -> None:
        """Wingman's words to you. When they are what the model call just before concluded (a read-back), they are
        shown once, as said, and the call's box keeps its role, model and timing."""
        call = next((r for r in reversed(self.rows) if r.kind == "call"), None)
        if call is not None and same_words(call.conclusion, text):
            call.conclusion = call.text = ""
        self._add(Row("said", text, state, at))

    def _on_spend(self, ev, at):
        if self._live(ev):
            self.card.spend = (ev.model, float(ev.cost), float(ev.per_hour))

    def _on_budget(self, ev, at):
        self.budget = ev
        if self._live(ev):
            card = self.card
            card.hosted, card.day = float(ev.task_cost or 0.0), float(ev.day or 0.0)
            card.hosted_used = card.hosted_used or card.hosted > 0

    def _on_checkpoint(self, ev, at):
        if not self._live(ev):
            return
        card = self.card
        card.checkpoints = max(card.checkpoints + 1, ev.index)
        card.strategy = ev.strategy or card.strategy
        card.numbers = dict(ev.numbers or {}) or card.numbers
        self._add(Row("checkpoint", plain(ev.line, WHOLE), NOTE, at))

    def _on_demonstration(self, ev, at):
        if not self._live(ev):
            return
        if ev.stage == "start":
            self._open[("d", 0)] = self._add(Row("note", "Watching you: say “done” when you're finished", RUNNING,
                                                 at))
            return
        if ev.stage == "understood":
            if ev.readback:
                self._said(" ".join(ev.readback.split()), NOTE, at)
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
        ending = self.card.ending if self._mine(ev) else None
        if ending is not None:
            ending.learned += [" ".join(x.split()) for x in ev.lines if x.strip() and x not in ending.learned]

    def _on_task_end(self, ev, at):
        if self._live(ev):
            card = self.card
            if ev.spend or ev.cost or ev.day_cost:  # an ending that says no spend keeps the running figures
                card.hosted, card.day = float(ev.cost or 0.0), float(ev.day_cost or 0.0)
            card.hosted_used = card.hosted_used or bool(ev.spend) or card.hosted > 0
            self._end(self._ending(ev), at)

    def _ending(self, ev) -> Ending:
        """The ending in plain words: the outcome's words once; an element dump from the result check becomes the
        working model's own claim (or the dump made readable), the dump itself kept to open."""
        outcome = shown_outcome(ev.outcome, ev.result)
        result = said_once(outcome, " ".join(str(ev.result or "").split()))
        evidence = ""
        if looks_raw(result):
            evidence = result
            result = self._claim if outcome in ("done", "already_done") and self._claim else \
                readable_evidence(result)
        return Ending(outcome in OK_OUTCOMES, outcome, result,
                      [" ".join(str(x).split()) for x in ev.learned or [] if str(x).strip()], evidence)

    def _end(self, ending: Ending, at: float) -> None:
        card = self.card
        for key, row in list(self._open.items()):
            if key[0] == "c":
                continue  # a model call under way finishes on this card when its Call arrives
            if row.state == RUNNING:
                row.state = FAILED if row.kind == "action" else NOTE
                if row.kind == "action":  # "Clicking “Clear”" did not happen: "Click “Clear”", as a refusal reads
                    row.text = imperative(row.text)
            del self._open[key]
        if ending.result:  # what it said just before is the ending's own sentence: shown once, in the ending
            for i in range(len(self.rows) - 1, -1, -1):
                row = self.rows[i]
                if row.kind == "said" and same_words(row.text, ending.result):
                    del self.rows[i]
                    break
                if row.kind == "action" and row.state == FAILED and same_words(row.cause, ending.result):
                    row.cause = ""  # the refusal that ended it (a human check): its reason is the ending's
                    break
        card.ended, card.ending = at, ending
        card.now = card.next = ""
        self.confirm = None
        self._result_at = at
        self._result = "done" if ending.ok else {"waiting": "waiting", "your_turn": "waiting",
                                                 "stopped": "idle"}.get(ending.outcome, "error")

    # ------------------------------------------------------------------ output

    def shown_rows(self) -> list[Row]:
        """The flow's rows. The newest check line is the card's "Now" while the task runs (the engine's `now` is
        the check line itself), so it is not shown twice."""
        card = self.card
        if card is None or not card.running or not card.now:
            return list(self.rows)
        last = next((i for i in range(len(self.rows) - 1, -1, -1) if self.rows[i].kind == "thought"), None)
        if last is not None and same_words(self.rows[last].text, plain(card.now, WHOLE)):
            return self.rows[:last] + self.rows[last + 1:]
        return list(self.rows)

    def cost_line(self) -> str:
        """The card's Cost line: this task's hosted spend and today's against the daily cap, when anything hosted
        was used ("" for a local-only task). Before any Budget (an older run read back): the cloud Reactive model's
        running cost, as it said it."""
        card = self.card
        if card is None:
            return ""
        if card.hosted_used:
            cap = self.budget.daily_cap if self.budget is not None else None
            return cost_words(card.hosted, card.day, cap)
        if card.spend is not None and self.budget is None:
            model, cost, rate = card.spend
            return f"{model} · {where_words(True)} · {money(cost)} so far · {money(rate)} an hour"
        return ""

    def budget_line(self) -> tuple[str, str] | None:
        """At the soft target or a hard cap: the one plain line for the card, as (its first words, the rest), the
        pause line in the engine's own words; None while spend is under the caps."""
        return budget_words(self.budget)

    def header(self, now: float | None = None) -> tuple[str, str]:
        state = self._state(self.clock() if now is None else now)
        ending = self.card.ending if self.card is not None else None
        if state == "error" and ending is not None and not ending.ok and state == self._result:
            return state, ending.words  # a task that did not finish says so, not "Error"
        return state, STATE_WORDS[state]

    def marker(self, now: float | None = None) -> Marker:
        now = self.clock() if now is None else now
        state = self._state(now)
        running = self._running()
        label = "" if state == "idle" else STATE_WORDS.get(state, "")
        if state == "error":
            ending = self.card.ending if self.card is not None else None
            label = ending.words if ending is not None and not ending.ok else STATE_WORDS["error"]  # never cut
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

    def _mine(self, ev) -> bool:
        """The event belongs to the card's task (an event or a card without a number belongs to any)."""
        task = int(getattr(ev, "task", 0) or 0)
        return self.card is not None and (not task or not self.card.task or task == self.card.task)

    def _live(self, ev) -> bool:
        return self._running() and self._mine(ev)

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


def cost_words(task: float, day: float, daily_cap: float | None) -> str:
    """'$0.18 this task · $1.42 of $10.00 today' (the cap left out when it is not known)."""
    today = f"{money(day)} of {money(daily_cap)} today" if daily_cap is not None else f"{money(day)} today"
    return f"{money(task)} this task · {today}"


def budget_words(b) -> tuple[str, str] | None:
    """A Budget's plain line split after its first words ('Paused', ': hosted models reached today's cap …'); None
    when its state is ok."""
    if b is None or b.state not in ("throttled", "paused"):
        return None
    if b.state == "paused":
        line = " ".join(str(b.line or "").split()).lstrip("⏸ ").strip()
        if not line:
            which = {"hourly": "the hourly cap", "daily": "today's cap", "ledger": "the spend record"}
            line = f"Paused: hosted models stopped at {which.get(b.cap, 'a spend cap')}."
    else:
        line = soft_line(float(b.hour), float(b.per_hour), float(b.soft_target))
    head, sep, rest = line.partition(":")
    return (head, sep + rest) if sep else (line, "")


def shown_outcome(outcome: str, result: str) -> str:
    """The ending to show: "your_turn" for a task that ended at a human-verification check it refused (the runner's
    HUMAN_CHECK line: a hand-over, not a failure), else the outcome as sent."""
    from wingman.runner import HUMAN_CHECK

    head, _, tail = HUMAN_CHECK.partition("{what}")
    text = " ".join(str(result or "").split()).lstrip("🛑 ").strip()
    if outcome == "failed" and text.startswith(head) and text.endswith(tail.strip()):
        return "your_turn"
    return outcome


def said_once(outcome: str, result: str) -> str:
    """The result without the outcome's own word in front ("answered: 42" -> "42"; "stopped" -> "")."""
    low = result.lower()
    for first in SAID_FIRST.get(outcome, ()):
        if low.startswith(first) and (len(result) == len(first) or not result[len(first)].isalnum()):
            return result[len(first):].strip(" :,;-—()").strip()
    return result


def same_words(a: str, b: str) -> bool:
    """The same sentence, give or take spacing, case and closing punctuation."""
    def norm(t: str) -> str:
        return " ".join(str(t or "").split()).rstrip(" .!").lower()
    return bool(norm(a)) and norm(a) == norm(b)
