"""The target app as skills see it: read what is on screen, find things, act, wait for a change.

Saved skills (recorded macros and model-written routines) run against a `World` instead of asking a model
what to do at every step, which is what makes them fast. Every action still goes through the ActionRunner, so
the safety gate, the kill switch and the "never touch Wingman's own console" rule apply to skills as well.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable

from wingman.actions import Action
from wingman.perception import Element, Observation


class Halt(BaseException):
    """The skill must stop now: you pressed stop, said something new, denied an action, or a budget ran out.
    A BaseException so that `except Exception` inside model-written code cannot swallow it."""


class Finished(BaseException):
    """The skill ended itself with w.done(...) or w.fail(...)."""

    def __init__(self, success: bool, summary: str):
        super().__init__(summary)
        self.success = success
        self.summary = summary


@dataclass
class Budget:
    max_actions: int = 400
    max_seconds: float = 900.0


@dataclass(frozen=True)
class Locator:
    """Finds the same element again on a later screen: by role and label, then by order among its twins."""

    role: str
    label: str = ""
    index: int = 0

    def to_dict(self) -> dict:
        return {"role": self.role, "label": self.label, "index": self.index}

    @classmethod
    def from_dict(cls, d: dict) -> "Locator":
        return cls(str(d.get("role", "")), str(d.get("label", "")), int(d.get("index", 0)))


def locator_for(obs: Observation, el: Element) -> Locator:
    twins = [e for e in obs.elements if e.role == el.role and e.label == el.label]
    index = next((i for i, e in enumerate(twins) if e is el or e.id == el.id), 0)
    return Locator(el.role, el.label, index)


def locate(obs: Observation, loc: Locator) -> Element | None:
    twins = [e for e in obs.elements if e.role == loc.role and e.label == loc.label]
    return twins[loc.index] if loc.index < len(twins) else None


def relocate(obs: Observation, el: "El") -> Element | None:
    """The element `el` (read earlier) on a newer screen: same role and label, nearest to where it was. Position
    beats order, because unlabeled twins (empty board squares, blank fields) shift order as they fill in."""
    twins = [e for e in obs.elements if e.role == el.locator.role and e.label == el.locator.label]
    return min(twins, key=lambda e: (e.center[0] - el.x) ** 2 + (e.center[1] - el.y) ** 2, default=None)


def _has(el: "El", text: str) -> bool:
    if text == "":
        return not el.label and not el.value
    needle = text.lower()
    return needle in el.label.lower() or needle in el.value.lower()


def signature(obs: Observation) -> tuple:
    """The app's state as far as Accessibility shows it. Two equal signatures = nothing visible changed."""
    return tuple((e.role, e.label, e.value) for e in obs.elements)


@dataclass(frozen=True)
class El:
    """An on-screen element handed to skill code. Plain data: acting on it goes through the World."""

    id: int
    role: str      # without the AX prefix: "Button", "TextField", "StaticText", "Link", ...
    label: str
    value: str
    x: float       # centre, screen points
    y: float
    w: float
    h: float
    locator: Locator = field(repr=False, compare=False, default=Locator(""))

    @property
    def text(self) -> str:
        return self.label or self.value

    def describe(self) -> str:
        """'[3] Button text="X" x=160 y=100', literally what el.text holds ("" when it has none). Label and value
        are shown apart only when both are set and differ, the one case where el.text alone would hide one."""
        if self.label and self.value and self.value != self.label:
            shown = f'label="{_clip(self.label, 70)}" value="{_clip(self.value, 50)}"'
        else:
            shown = f'text="{_clip(self.text, 70)}"'
        return f"[{self.id}] {self.role} {shown} x={self.x:.0f} y={self.y:.0f}"


def _clip(text: str, n: int) -> str:
    text = " ".join(text.split()).replace('"', "'")
    return text if len(text) <= n else text[: n - 1] + "…"


class World:
    def __init__(self, observer, runner, pid: int | None = None, cancel: threading.Event | None = None,
                 control=None, log: Callable[[str], None] = print, say: Callable[[str], None] | None = None,
                 budget: Budget | None = None, memory: dict | None = None, coord_scale: int = 0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 on_retarget: Callable[[Action], int | None] | None = None):
        self.observer = observer
        self.runner = runner
        self.pid = pid
        self.cancel = cancel
        self.control = control
        self.log = log
        self._say = say or (lambda text: None)
        self.budget = budget or Budget()
        self.memory = memory if memory is not None else {}  # kept between runs of the same skill
        self.clock = clock
        self._sleep = sleep
        self._on_retarget = on_retarget
        self.actions = 0
        self.trace: list[str] = []  # what the skill did, for the log and for repairing a routine that failed
        self.notes: list[str] = []  # what the routine wrote down with w.note(): its own view, for a repair
        # Every label and value read during the run, in the order first seen: shows a repair which texts really
        # appeared on screen. Dicts, not sets, to keep that order.
        self.seen_labels: dict[str, None] = {}
        self.seen_values: dict[str, None] = {}
        self._started = clock()
        self._obs: Observation | None = None
        self._stale = True
        # What wait_change() compares against: the last read, or the screen just before the last action.
        self._baseline: Observation | None = None

    # ------------------------------------------------------------------ seeing

    def look(self) -> list[El]:
        """Read the screen now. Returns every element, in reading order."""
        self.check()
        self._obs = self._baseline = self._observe()
        self._stale = False
        return self._els()

    def find(self, role: str | None = None, text: str | None = None, label: str | None = None,
             value: str | None = None) -> list[El]:
        """Elements matching all given filters. role: exact, case-insensitive, AX prefix optional.
        text: case-insensitive substring of the label or the value; "" finds elements with no text at all.
        label: case-insensitive substring of the label. value: exact ("" finds empty ones)."""
        want_role = role.lower().removeprefix("ax") if role else None
        out = []
        for e in self._current():
            if want_role is not None and e.role.lower() != want_role:
                continue
            if text is not None and not _has(e, str(text)):
                continue
            if label is not None and label.lower() not in e.label.lower():
                continue
            if value is not None and e.value != value:
                continue
            out.append(e)
        return out

    def texts(self) -> list[str]:
        """Every piece of text on screen (labels and values), in reading order."""
        out = []
        for e in self._current():
            for t in (e.label, e.value):
                if t and t not in out[-1:]:
                    out.append(t)
        return out

    def has_text(self, text: str) -> bool:
        needle = text.lower()
        return any(needle in t.lower() for t in self.texts())

    def app(self) -> str:
        self._current()
        return self._obs.app if self._obs else ""

    def describe(self, limit: int = 150) -> str:
        """The screen as text, the way a routine's author sees it."""
        els = self._current()
        return "\n".join(e.describe() for e in els[:limit]) or "(no readable elements)"

    def wait_change(self, timeout: float = 3.0, settle: float = 0.3) -> bool:
        """Wait until the screen differs from the last read (or from just before the last action), then until
        it has stopped changing for `settle` seconds, so a reply that follows an action (an opponent's move, a
        page that keeps loading) is included. True if it changed."""
        if self._baseline is None:
            self.look()
        before = signature(self._baseline)
        deadline = self.clock() + timeout
        changed_at, last = None, before
        while True:
            self._sleep(0.1)
            self.check()
            obs = self._observe()
            self._obs, self._stale = obs, False
            sig, now = signature(obs), self.clock()
            if sig != last:
                changed_at, last = now, sig
            if changed_at is None and now >= deadline:
                self._baseline = obs
                return False
            if changed_at is not None and (now - changed_at >= settle or now >= deadline + settle):
                self._baseline = obs
                return True

    def wait_for(self, text: str, timeout: float = 5.0) -> bool:
        """Wait until `text` appears anywhere on screen. True if it did."""
        deadline = self.clock() + timeout
        while True:
            self.look()
            if self.has_text(text):
                return True
            if self.clock() >= deadline:
                return False
            self._sleep(0.15)

    # ------------------------------------------------------------------ acting

    def click(self, el: El) -> bool:
        return self._act(Action("click"), el)

    def double_click(self, el: El) -> bool:
        return self._act(Action("double_click"), el)

    def type(self, text: str, el: El | None = None) -> bool:
        return self._act(Action("type", text=str(text)), el)

    def key(self, keys: str) -> bool:
        return self._act(Action("key", keys=str(keys).strip().lower()), None)

    def scroll(self, dy: int, el: El | None = None) -> bool:
        return self._act(Action("scroll", dy=int(dy)), el)

    def open_app(self, name: str) -> bool:
        return self._act(Action("open_app", app=str(name)), None)

    def open_url(self, url: str) -> bool:
        return self._act(Action("open_url", url=str(url)), None)

    def wait(self, seconds: float = 0.5) -> None:
        end = self.clock() + max(0.0, min(float(seconds), 30.0))
        while True:  # in slices, so stop / speaking ends a long wait at once
            self.check()
            left = end - self.clock()
            if left <= 0:
                break
            self._sleep(min(left, 0.1))
        self._stale = True

    def say(self, text: str) -> None:
        self.log(f"💬 {text}")
        self._say(str(text))

    def note(self, text: str) -> None:
        self.notes.append(str(text))
        self.trace.append(f"note: {text}")
        self.log(f"   · {text}")

    def done(self, summary: str = "done") -> None:
        raise Finished(True, str(summary))

    def fail(self, reason: str = "could not finish") -> None:
        raise Finished(False, str(reason))

    # ------------------------------------------------------------------ plumbing

    def check(self) -> None:
        """Raises Halt if the skill has to stop. Called before every read and action."""
        if self.cancel is not None and self.cancel.is_set():
            raise Halt("interrupted")
        if self.control is not None and (self.control.killed.is_set() or self.control.paused.is_set()):
            raise Halt("stopped by you")
        if self.actions >= self.budget.max_actions:
            raise Halt(f"budget: {self.budget.max_actions} actions used")
        if self.clock() - self._started >= self.budget.max_seconds:
            raise Halt(f"budget: ran for {self.budget.max_seconds:.0f}s")

    def run_action(self, action: Action, target: Locator | None = None, appear_timeout: float = 2.0) -> str:
        """Run a recorded action (macro replay). The target is found by locator, waiting briefly for it to appear."""
        self.check()
        action = replace(action)  # the recorded step stays as it was; only this copy gets an element id
        obs = self._observe()
        if target is not None:
            deadline = self.clock() + appear_timeout
            found = locate(obs, target)
            while found is None and self.clock() < deadline:
                self._sleep(0.15)
                self.check()
                obs = self._observe()
                found = locate(obs, target)
            if found is None:
                return f"not done: no {target.role.removeprefix('AX')} \"{target.label}\" on screen"
            action.element = found.id
        return self._execute(action, obs)

    def _act(self, action: Action, el: El | None) -> bool:
        self.check()
        obs = self._observe()
        if el is not None:
            if not isinstance(el, El):
                raise TypeError(f"expected an element from w.find()/w.look(), got {type(el).__name__}")
            found = relocate(obs, el)
            if found is None:
                self._obs, self._stale = obs, False
                self.trace.append(f"{action.kind} {el.describe()} -> not on screen any more")
                return False
            action.element = found.id
        outcome = self._execute(action, obs)
        return outcome == "ok"

    def _execute(self, action: Action, obs: Observation) -> str:
        outcome = self.runner.run(action, obs)
        self.actions += 1
        self._stale = True
        self._baseline = obs
        self.trace.append(f"{action.describe()} -> {outcome}")
        if "DENIED" in outcome:
            raise Halt("you denied an action")
        if outcome == "ok" and self._on_retarget is not None and action.kind in ("open_app", "open_url"):
            pid = self._on_retarget(action)
            if pid is not None:
                self.pid = pid
        return outcome

    def _observe(self) -> Observation:
        obs = self.observer.observe(vision=False, pid=self.pid)
        for e in obs.elements:
            if e.label:
                self.seen_labels.setdefault(e.label)
            if e.value:
                self.seen_values.setdefault(e.value)
        return obs

    def seen_texts(self) -> list[str]:
        return list(dict.fromkeys([*self.seen_labels, *self.seen_values]))

    def _current(self) -> list[El]:
        if self._stale or self._obs is None:
            return self.look()
        return self._els()

    def _els(self) -> list[El]:
        obs = self._obs
        counts: dict[tuple[str, str], int] = {}
        out = []
        for e in obs.elements:
            key = (e.role, e.label)
            index = counts.get(key, 0)
            counts[key] = index + 1
            cx, cy = e.center
            out.append(El(e.id, e.role.removeprefix("AX"), e.label, e.value, cx, cy, e.w, e.h,
                          Locator(e.role, e.label, index)))
        return out
