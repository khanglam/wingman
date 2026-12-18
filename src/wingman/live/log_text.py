"""agent.log: the other renderer of the one event stream (the panel is face.py). Human-readable, one block per event,
with what the panel leaves out: timings, the acting model on every action, every model call's full reasoning, and
every row the panel folded away. run.jsonl stays the machine record.

    12:03:04.120  ── Search Wikipedia for Voyager 1 · Safari · en.wikipedia.org
    12:03:04.900  ┊ the page shows the search field   now: the search box is empty · next: type the query
    12:03:05.310  ✓ Clicked “Search”   0.21 s · qwen4
    12:03:06.002  ✗ Click “Go”: it is not on screen now   0.05 s · qwen4
    12:03:07.950  ◆ Result check · gpt-4.1-mini · ☁ cloud · 1.80 s:
                    reply: {"complete": true, "evidence": "The article is open."}
                    reasoning: The title reads "Voyager 1" and ...
    12:03:08.000  💬 you typed (correction): use the English one
    12:03:09.400  ✓ done: the Voyager 1 article is open.
                    learned: ...
                    $ $0.18 this task · $1.42 of $10.00 today
                    hosted: Result check gpt-4.1-mini $0.180 ×3

Renderers fans one event out to every renderer; a renderer that raises never stops the agent or the other renderers.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from wingman.live import spend
from wingman.live.face import ENDING_MARKS, budget_words, cost_words, role_words, shown_outcome
from wingman.live.words import imperative, money, past, reason, where_words

INDENT = " " * 16   # under the time stamp ("12:03:04.120  ")
NOTICE_MARKS = {"cursor": "🖱", "model_error": "⚠️ ", "model_server": "⏳", "input_monitoring": "⚠️ ",
                "not_heard": "💬", "unfinished_task": "⏯ ", "no_finish": "🔁", "took_over": "▶️ "}


class Renderers:
    """The sink of the engine's events.Stream: one event, every renderer (the panel, agent.log, the terminal)."""

    def __init__(self) -> None:
        self._renderers: list[Callable] = []

    def subscribe(self, renderer: Callable) -> None:
        self._renderers.append(renderer)

    def publish(self, ev) -> None:
        for renderer in list(self._renderers):
            try:
                renderer(ev)
            except Exception:  # noqa: BLE001 - a renderer's hiccup must not stop the agent
                pass


def stamp(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts)) + f".{int((ts % 1) * 1000):03d}"


def _one(text) -> str:
    return " ".join(str(text or "").split())


def _block(text: str) -> str:
    return str(text).strip()  # render() indents every line after the first


def lines_of(ev, daily_cap: float | None = None) -> list[str]:
    """The lines an event writes (none for one the log has nothing to say about). daily_cap: the last Budget's, for
    a task's cost line."""
    kind = ev.kind
    if kind == "task_start":
        where = " · ".join(x for x in (ev.app, ev.site or ev.window) if x)
        return [f"── {_one(ev.request)}" + (f" · {where}" if where else "")]
    if kind == "target":
        return [f"in {' · '.join(x for x in (ev.app, ev.window) if x)}" + (f" ({ev.why})" if ev.why else "")]
    if kind == "status":
        return [f"· {ev.state}" + (f": {ev.detail}" if ev.detail else "")]
    if kind == "model":
        return [f"working model ({role_words(ev.role)}): {ev.name} · {where_words(ev.where == 'cloud')}"
                + (f" ({ev.reason})" if ev.reason else "")]
    if kind == "thought":
        plan = " · ".join(f"{k}: {_one(v)}" for k, v in (("now", ev.now), ("next", ev.next)) if v)
        return [f"┊ {_one(ev.text)}" + (f"   {plan}" if plan else "") + ("   (says it is done)" if ev.complete else "")]
    if kind == "action_start":
        return []  # its end says it all, with its timing
    if kind == "action_end":
        how = " ".join(x for x in (ev.lane, ev.method) if x)
        tail = " · ".join(x for x in (f"{ev.seconds:.2f} s", ev.model, how, "your cursor" if ev.real_cursor else "")
                          if x)
        head = f"✓ {past(ev.said)}" if ev.ok else f"✗ {imperative(ev.said)}: {reason(ev.cause or ev.outcome, 200)}"
        out = [f"{head}   {tail}"]
        if not ev.ok and ev.outcome and ev.outcome != reason(ev.outcome, 200):
            out.append(f"engine: {_one(ev.outcome)}")
        return out
    if kind == "call_start":
        return []  # its end has the timing
    if kind == "call":
        first = f", first token {ev.first_token_s:.2f} s" if ev.first_token_s is not None else ""
        head = f"◆ {role_words(ev.role)} · {ev.model} · {where_words(ev.cloud)} · {ev.seconds:.2f} s{first}"
        out = [head + (f": error: {_one(ev.error)}" if ev.error else ":")]
        if ev.conclusion:
            out.append("reply: " + _block(ev.conclusion))
        if (ev.reasoning or "").strip():  # none returned: no line about it
            out.append("reasoning: " + _block(ev.reasoning))
        return out
    if kind == "user":
        return [f"💬 you {'said' if ev.spoken else 'typed'} ({ev.as_}): {_one(ev.text)}"]
    if kind == "say":
        return [f"🗨 {'asked' if ev.asking else 'said'}: {_one(ev.text)}"]
    if kind == "guidance":
        return [f"↳ following {ev.source or 'advice'}: {_one(ev.text)}"]
    if kind == "confirm":
        return [f"? asked you: {_one(ev.question)}" + (f" ({_one(ev.reason)})" if ev.reason else "")]
    if kind == "confirmed":
        return [f"? you {'allowed it' if ev.ok else 'said no'}"]
    if kind == "spend":
        return [f"$ {ev.model}: ${float(ev.cost):.4f} so far · {money(float(ev.per_hour))} an hour"]
    if kind == "checkpoint":
        out = [f"⚑ checkpoint {ev.index}: {_one(ev.line)}"]
        if ev.numbers:
            out.append("numbers: " + ", ".join(f"{k} {v}" for k, v in ev.numbers.items()))
        if ev.strategy:
            out.append("strategy: " + _block(ev.strategy))
        return out
    if kind == "demonstration":
        words = {"start": "watching you", "end": f"watched you: {ev.steps} steps", "cancelled": "stopped watching",
                 "understood": f"understood: {_one(ev.readback)}"}
        return [f"👀 {words.get(ev.stage, ev.stage)}"]
    if kind == "budget":
        words = budget_words(ev)
        if ev.state == "off":  # a cap of $0: hosted models off, not a pause (written once, on the change)
            return [f"$ {_one(ev.line)}"]
        if words is None:
            return [f"$ spend under the caps again: {money(float(ev.hour))} in the last hour · "
                    f"{money(float(ev.day))} of {money(float(ev.daily_cap))} today"]
        return [f"$ {''.join(words)}"]
    if kind == "task_end":
        outcome = shown_outcome(ev.outcome, ev.result)
        mark = ENDING_MARKS.get(outcome, "✓")
        out = [f"{mark} {outcome.replace('_', ' ')}: {_one(ev.result)}"] + [f"learned: {_one(x)}" for x in ev.learned]
        if ev.spend or float(ev.cost or 0.0) > 0:  # a local-only task: no cost line, as in the panel
            out.append(f"$ {cost_words(float(ev.cost or 0.0), float(ev.day_cost or 0.0), daily_cap)}")
            out.append("hosted: " + ", ".join(
                f"{role_words(b.get('role', ''))} {b.get('model', '')} {spend.money(float(b.get('cost') or 0.0))}"
                + (f" ×{b['calls']}" if int(b.get("calls") or 0) > 1 else "")
                + (" (estimated)" if b.get("estimated") else "") for b in ev.spend))
        return out
    if kind == "learned":
        return [f"learned: {_one(x)}" for x in ev.lines]
    if kind == "notice":
        return [f"{NOTICE_MARKS.get(ev.what, '·')} {_one(ev.line)}"]
    return []


def render(ev, daily_cap: float | None = None) -> str:
    """The event's block in agent.log, timestamped ("" when it writes nothing)."""
    lines = lines_of(ev, daily_cap)
    if not lines:
        return ""
    ts = ev.ts or time.time()
    rest = "\n".join(lines[1:]).split("\n") if lines[1:] else []
    return "\n".join([f"{stamp(ts)}  {lines[0]}"] + [INDENT + x for x in rest])


class LogFile:
    """Appends each event's block to agent.log in the task's run folder (from the run_dir event; nothing is written
    before a folder is known). note() adds the engine's own lines that no event carries (its detail lines, and
    notices such as a pause or using your cursor; some repeat what an event wrote, none is dropped). Thread-safe; a failed write is dropped, never raised."""

    def __init__(self, path: Path | None = None, echo: Callable[[str], None] | None = None):
        self.path = Path(path) if path else None
        self.echo = echo          # the terminal (`wingman run`): the same text
        self._lock = threading.Lock()
        self._task = None         # the task the folder belongs to
        self._budget = ("ok", "")  # the last Budget's state and cap: a budget line only on a change
        self._noticed: deque = deque(maxlen=8)  # notices just written: the same line noted after them is not repeated
        self._daily_cap: float | None = None

    def __call__(self, ev) -> None:
        if ev.kind == "run_dir":
            self.path = Path(ev.path) / "agent.log" if ev.path else None
            self._task = ev.task
        elif ev.kind == "task_start" and self._task is not None and ev.task != self._task:
            self.path = None  # no folder for this task (it could not be made): never the last task's log
        elif ev.kind == "budget":  # written when where spend stands changes, as the panel's line does
            self._daily_cap = float(ev.daily_cap)
            state, self._budget = self._budget, (ev.state, ev.cap)
            if self._budget == state:
                return
        text = render(ev, self._daily_cap)
        if not text:
            return
        if ev.kind == "notice":
            self._noticed.append(_one(ev.line))
        if self.echo is not None:
            self.echo(text)
        self._write(text)

    def note(self, line: str) -> None:
        """An engine line for agent.log, timestamped now."""
        text = str(line or "").rstrip()
        if not text.strip():
            return
        from wingman.live.words import unmarked

        said = unmarked(text)
        if said in self._noticed:  # the engine said a line it also published as a notice: written once
            self._noticed.remove(said)
            return
        lines = text.split("\n")
        self._write("\n".join([f"{stamp(time.time())}  {lines[0]}"] + [INDENT + x for x in lines[1:]]))

    def _write(self, text: str) -> None:
        if self.path is None:
            return
        with self._lock:
            try:
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(text + "\n")
            except OSError:
                pass
