"""The engine's event stream: what renderers (the panel, agent.log) consume. docs/events.md describes it.

Every event is a frozen dataclass with `kind` (its name in the stream and in run.jsonl) and `ts` (wall clock,
time.time()), plus `task` (the task's number in this session; 0 between tasks). The engine hands each one to one
sink, `sink(event)`, and writes it to the task's run.jsonl as `{"event": "e:<kind>", "ts": ..., ...fields}`, so
`from_record` / `read_jsonl` replay a run as the same events.

Names follow the owner's vocabulary: tool (a model-callable action), skill, macro, script, controller, trigger,
Reactive model (fast), Planner model (slow), text brain (the step model reading the element list).
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Callable, ClassVar, Union

PREFIX = "e:"  # run.jsonl records of this stream: {"event": "e:action_end", ...}


def _now() -> float:
    return round(time.time(), 3)


@dataclass(frozen=True)
class Event:
    kind: ClassVar[str] = ""
    ts: float = field(default_factory=_now, kw_only=True)
    task: int = field(default=0, kw_only=True)


# --------------------------------------------------------------------------------------------- a task

@dataclass(frozen=True)
class TaskStart(Event):
    """A request became a task. app / window / site: the target it works in (site: a page's host, "*.ext", "")."""
    kind: ClassVar[str] = "task_start"
    request: str
    app: str = ""
    window: str = ""
    site: str = ""


@dataclass(frozen=True)
class TaskEnd(Event):
    """outcome: done | answered | already_done | failed | stopped | waiting | dry_run. result: one plain sentence,
    untruncated (the checker's evidence, the stuck message, what it said). learned: lines of what the task taught
    (may be empty; a lesson or skill learned later in the background arrives as Learned)."""
    kind: ClassVar[str] = "task_end"
    outcome: str
    result: str
    learned: tuple[str, ...] = ()
    # Hosted spend (USD, list prices; live/spend.py): the task's, by role and model ({"role", "model", "cost",
    # "calls", "estimated"}; empty for a local-only task), and the day's running total after it.
    cost: float = 0.0
    spend: tuple = ()
    day_cost: float = 0.0


@dataclass(frozen=True)
class Learned(Event):
    """What a finished task taught, once background learning wrote it (skills saved, lessons kept)."""
    kind: ClassVar[str] = "learned"
    lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class Status(Event):
    """state: idle | listening | thinking | loading | acting | watching | waiting | confirm | paused | error | done |
    stopped | observing. detail: a few plain words."""
    kind: ClassVar[str] = "status"
    state: str
    detail: str = ""


@dataclass(frozen=True)
class Target(Event):
    """The window a task works in, when it is set or changes (and after a take-over or resume, when re-checked)."""
    kind: ClassVar[str] = "target"
    app: str
    window: str = ""
    pid: int | None = None
    why: str = ""          # "start", "opened", "named in the request", "re-established after you took over", ...


@dataclass(frozen=True)
class RunDir(Event):
    kind: ClassVar[str] = "run_dir"
    path: str


# --------------------------------------------------------------------------------------------- the models

@dataclass(frozen=True)
class Model(Event):
    """The acting model (the header chip): sent at the start of every task and whenever it changes. role: "text
    brain" or "reactive model". where: "local" or "cloud" (settings_model.leaves_mac). reason: why it was picked
    or switched ("--brain fast", "default", "you picked it", "the advisor takes over", "the advisor hands back")."""
    kind: ClassVar[str] = "model"
    role: str
    name: str
    where: str
    reason: str = ""


@dataclass(frozen=True)
class Call(Event):
    """One model call, finished. Every call is reported, the acting model's included. role: "text brain",
    "reactive model", "triage", "checking", "careful", "coder", "deep coder", "advisor", ... cloud: what it was sent
    left the Mac. seconds: measured, send to last token. conclusion: the reply as written (an acting model's reply
    may be a few JSON lines). reasoning: the thinking text it returned, or None when it returned none."""
    kind: ClassVar[str] = "call"
    id: int
    role: str
    model: str
    cloud: bool
    seconds: float
    conclusion: str = ""
    reasoning: str | None = None
    first_token_s: float | None = None
    error: str = ""


@dataclass(frozen=True)
class CallStart(Event):
    """A model call began (for a live timer). Its Call has the same id."""
    kind: ClassVar[str] = "call_start"
    id: int
    role: str
    model: str
    cloud: bool


@dataclass(frozen=True)
class Thought(Event):
    """The working model's check line, as written. text: the line's words. now / next: what it says the screen
    shows now and the rest of its plan, exactly as written ("" when it wrote none). complete: it said the
    request is done (a claim; the TaskEnd says whether the check agreed)."""
    kind: ClassVar[str] = "thought"
    text: str
    now: str = ""
    next: str = ""
    complete: bool = False
    model: str = ""


@dataclass(frozen=True)
class Spend(Event):
    """A cloud model's running cost (USD, list prices) and its rate over the last minute, as dollars an hour."""
    kind: ClassVar[str] = "spend"
    model: str
    cost: float
    per_hour: float


@dataclass(frozen=True)
class Budget(Event):
    """Spend on every hosted call and where it stands against the caps (USD, list prices): spent in the last hour and
    today, the rate (the last minute as dollars an hour), the caps, and state: ok · throttled (at the soft target:
    fewer requests, the local models preferred) · paused (cap: hourly · daily · ledger, the record unreadable; line:
    the one plain line said), and task_cost: the current task's hosted spend so far."""
    kind: ClassVar[str] = "budget"
    hour: float
    day: float
    per_hour: float
    hourly_cap: float
    soft_target: float
    daily_cap: float
    state: str
    cap: str = ""
    line: str = ""
    task_cost: float = 0.0


# --------------------------------------------------------------------------------------------- acting

@dataclass(frozen=True)
class ActionStart(Event):
    """A tool call is about to run. said: present tense with the target's visible name ("Clicking “Start”").
    tool: the action kind (click, type, key, open_url, ...). target: the target in plain words ("“Start”", "the
    empty button at 410,220", ""). point: the screen point it acts at, for the marker (None if none). by: "text
    brain", "reactive model", "instant" (no model), "skill"."""
    kind: ClassVar[str] = "action_start"
    id: int
    said: str
    tool: str = ""
    target: str = ""
    point: tuple[float, float] | None = None
    model: str = ""
    by: str = ""


@dataclass(frozen=True)
class ActionEnd(Event):
    """Its result. ok: it was carried out. cause: why not, plain and short ("" when ok). outcome: the runner's own
    words (for agent.log). lane: "background" | "foreground" | "" (how it was input). real_cursor: it used your
    cursor or keyboard. seconds: how long it ran."""
    kind: ClassVar[str] = "action_end"
    id: int
    said: str
    ok: bool
    cause: str = ""
    outcome: str = ""
    lane: str = ""
    method: str = ""
    real_cursor: bool = False
    model: str = ""
    seconds: float = 0.0
    point: tuple[float, float] | None = None


@dataclass(frozen=True)
class Say(Event):
    """Wingman to you: an answer, a question (asking: it waits for your reply), a short note."""
    kind: ClassVar[str] = "say"
    text: str
    asking: bool = False


@dataclass(frozen=True)
class Notice(Event):
    """A line of the engine's own that no other event carries, in plain words (the log keeps its mark). kind: "cursor"
    (using or giving back your cursor), "model_error" (a model call failed mid-task and is tried again),
    "model_server" (the local model server is not answering, or answers again), "input_monitoring" (off: Esc Esc and
    the talk key cannot work), "not_heard" (speech gave no words), "unfinished_task" (a long task saved at startup),
    "no_finish" (a task that goes on until you stop it), "took_over" (how long you had it). task: the task it belongs
    to, 0 for none."""
    kind: ClassVar[str] = "notice"
    what: str
    line: str


@dataclass(frozen=True)
class Guidance(Event):
    """Advice the working model is now following: a second opinion (careful model) or the advisor's plan.
    source: "careful", "advisor"."""
    kind: ClassVar[str] = "guidance"
    text: str
    source: str = ""


@dataclass(frozen=True)
class RuleFired(Event):
    """One of the harness's rules over a model's reply acted: `name` (repeat_in_reply, dead_scroll, batch_limit, ...),
    `what` the action or situation it acted on, `pass_no` the look it fired in. eval/golden.py counts them by name."""
    kind: ClassVar[str] = "rule_fired"
    name: str
    what: str = ""
    pass_no: int = 0


@dataclass(frozen=True)
class User(Event):
    """What you typed or said, as the engine took it. as_: "request" (a new task), "correction" (during one),
    "control" (stop / pause / resume / watch me / done)."""
    kind: ClassVar[str] = "user"
    text: str
    spoken: bool = False
    as_: str = "request"


@dataclass(frozen=True)
class Confirm(Event):
    """It asks before a risky action (Allow / Deny)."""
    kind: ClassVar[str] = "confirm"
    question: str
    reason: str = ""


@dataclass(frozen=True)
class Confirmed(Event):
    kind: ClassVar[str] = "confirmed"
    ok: bool


@dataclass(frozen=True)
class Checkpoint(Event):
    """A long task's checkpoint: the one-line summary, the current strategy page, the tracked numbers now."""
    kind: ClassVar[str] = "checkpoint"
    index: int
    line: str
    strategy: str = ""
    numbers: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Demonstration(Event):
    """Watching you show it how. stage: start | end | cancelled | understood. steps: how many it recorded.
    readback: what it understood, in a sentence or two (stage "understood")."""
    kind: ClassVar[str] = "demonstration"
    stage: str
    steps: int = 0
    readback: str = ""


AnyEvent = Union[TaskStart, TaskEnd, Learned, Status, Target, RunDir, Model, Call, CallStart, Thought, Spend, Budget,
                 ActionStart, ActionEnd, Say, Notice, Guidance, RuleFired, User, Confirm, Confirmed, Checkpoint, Demonstration]
KINDS: dict[str, type] = {c.kind: c for c in AnyEvent.__args__}
Sink = Callable[[Event], None]


# --------------------------------------------------------------------------------------------- run.jsonl

def to_record(event: Event) -> dict:
    """The event as a run.jsonl record (JSON types only)."""
    return {"event": PREFIX + event.kind, **asdict(event)}


def from_record(record: dict) -> Event | None:
    """A run.jsonl record of this stream back as its event (None for any other record)."""
    name = str(record.get("event") or "")
    cls = KINDS.get(name.removeprefix(PREFIX)) if name.startswith(PREFIX) else None
    if cls is None:
        return None
    known = {f.name for f in fields(cls)}
    kw = {k: v for k, v in record.items() if k in known}
    for k in ("point",):
        if isinstance(kw.get(k), list):
            kw[k] = tuple(kw[k])
    for k in ("learned", "lines", "spend"):
        if isinstance(kw.get(k), list):
            kw[k] = tuple(kw[k])
    return cls(**kw)


def read_jsonl(path: Path) -> list[Event]:
    """Every event of this stream in a run.jsonl, in order (the other records are skipped)."""
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            ev = from_record(json.loads(line))
        except (ValueError, TypeError):
            continue
        if ev is not None:
            out.append(ev)
    return out


# --------------------------------------------------------------------------------------------- the stream

_origin = threading.local()


@contextlib.contextmanager
def from_task(task: int):
    """Events published on this thread inside the block belong to `task` (0: none), not to the task current when
    they are published: background work (learning after a task) carries the task it was submitted for."""
    before = getattr(_origin, "task", None)
    _origin.task = int(task or 0)
    try:
        yield
    finally:
        _origin.task = before


class Stream:
    """One publisher for the engine: stamps the task number (the current task's, or the one background work on this
    thread was submitted for: from_task), hands each event to the sink (a renderer's Stream.publish) and to
    run.jsonl. A failing sink never stops the engine."""

    def __init__(self, sink: Sink | None = None, write: Callable[[dict], None] | None = None):
        self.sink = sink
        self.write = write
        self.task = 0
        self._ids = 0
        self._ids_lock = threading.Lock()  # ids are taken on the engine's, the learner's and worker threads

    def next_id(self) -> int:
        with self._ids_lock:
            self._ids += 1
            return self._ids

    def __call__(self, event: Event) -> Event:
        origin = getattr(_origin, "task", None)
        task = self.task if origin is None else origin
        if not event.task and task:
            object.__setattr__(event, "task", task)
        if self.write is not None:
            try:
                self.write(to_record(event))
            except Exception:  # noqa: BLE001 - a log hiccup must not stop the agent
                pass
        if self.sink is not None:
            try:
                self.sink(event)
            except Exception:  # noqa: BLE001 - a renderer hiccup must not stop the agent
                pass
        return event


def from_legacy(record: dict) -> Event | None:
    """Records written by parts that do not publish events themselves yet (long tasks' checkpoints, watching a
    demonstration, the ladder's advice), as events. The engine calls this on every record it is given."""
    kind = record.get("event")
    if kind == "checkpoint":
        nums = record.get("numbers") or {}
        return Checkpoint(index=int(record.get("n") or 0), line=str(record.get("line") or ""),
                          strategy=str(record.get("strategy") or ""),
                          numbers={str(k): str(v) for k, v in (nums.items() if isinstance(nums, dict) else [])})
    if kind == "demonstration":
        steps = record.get("steps")
        n = len(steps) if isinstance(steps, list) else int(steps or 0)
        return Demonstration(stage=str(record.get("stage") or ""), steps=n,
                             readback=str(record.get("readback") or ""))
    if kind == "lessons":
        return Learned(lines=tuple(str(t) for t in (record.get("added") or []) + (record.get("confirmed") or [])))
    if kind == "ladder" and record.get("step") == "rethink" and record.get("advice"):
        return Guidance(text=str(record["advice"]), source="careful")
    if kind == "ladder" and record.get("step") == "advisor" and (record.get("diagnosis") or record.get("steps")):
        steps = record.get("steps") or []
        text = " ".join([str(record.get("diagnosis") or "")] + [f"{i}. {s}" for i, s in enumerate(steps, 1)])
        return Guidance(text=text.strip(), source="advisor")
    return None
