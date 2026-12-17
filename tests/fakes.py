"""Fakes for skills, routines and the World: a scriptable app, a scripted brain, slow models, a live session wired
to them, and a reference tic-tac-toe routine. The clock and the tic-tac-toe game come from wingman.sims."""

from __future__ import annotations

import re

from dataclasses import dataclass, field

from wingman.perception import Element, Observation
from wingman.runner import ActionRunner
from wingman.sims import SimClock as FakeClock, TicTacToe  # noqa: F401 - re-exported for the tests
from wingman.world import Budget, World


@dataclass
class FakeApp:
    """An app whose screen is a list of elements. Clicking an element calls its handler, if it has one."""

    name: str = "Notes"
    elements: list[Element] = field(default_factory=list)
    handlers: dict = field(default_factory=dict)  # label -> fn(app, action)
    log: list = field(default_factory=list)
    targets: list = field(default_factory=list)  # the element each action went to
    on_observe: object = None  # fn(app) called before every read: late elements, other parties acting
    pid: int = 7

    def add(self, role: str, label: str = "", value: str = "", x: float = 0, y: float = 0, handler=None) -> Element:
        el = Element(0, role, label, value, x, y, 20, 20, ref=None)
        self.elements.append(el)
        if handler is not None:
            self.handlers[label] = handler
        return el

    # observer
    def observe(self, vision, pid=None):
        if self.on_observe:
            self.on_observe(self)
        els = []
        for i, e in enumerate(self.elements, start=1):
            els.append(Element(i, e.role, e.label, e.value, e.x, e.y, e.w, e.h, ref=e, enabled=e.enabled,
                               interactive=e.interactive))
        return Observation(self.name, els, pid=self.pid)

    # executor
    def execute(self, action, point, pid=None, ref=None):
        self.log.append((action.kind, getattr(ref, "label", None), action.text or action.keys or action.app or action.url))
        self.targets.append(ref)
        if action.kind == "type" and ref is not None:
            ref.value = action.text
        handler = self.handlers.get(getattr(ref, "label", None)) if ref is not None else None
        if handler and action.kind == "click":
            handler(self, action)


def make_world(app, *, clock=None, cancel=None, control=None, budget=None, confirm=True, memory=None, logs=None):
    clock = clock or FakeClock()
    runner = ActionRunner(app, lambda d, r: confirm, "risky", None, log=lambda *_: None)
    return World(app, runner, pid=app.pid, cancel=cancel, control=control, log=(logs.append if logs is not None
                 else lambda *_: None), budget=budget or Budget(), memory=memory, clock=clock, sleep=clock.sleep)


# ---------------------------------------------------------------- tic-tac-toe


TIC_TAC_TOE_ROUTINE = '''
LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def cells(w):
    return [b for b in w.find(role="Button") if b.text in ("", "X", "O")]


def pick(board):
    for mark in ("X", "O"):  # win if possible, else block
        for line in LINES:
            marks = [board[i] for i in line]
            if marks.count(mark) == 2 and marks.count("") == 1:
                return line[marks.index("")]
    for i in (4, 0, 2, 6, 8, 1, 3, 5, 7):
        if board[i] == "":
            return i
    return None


def run(w):
    for _ in range(200):
        if w.has_text("X wins"):
            w.done("the page says X wins")
        if w.has_text("O wins") or w.has_text("Draw"):
            w.click(w.find(role="Button", text="New game")[0])
            w.wait_change()
            continue
        if not w.has_text("Your turn"):
            w.wait_change()
            continue
        squares = cells(w)
        if len(squares) != 9:
            w.fail(f"expected 9 squares, found {len(squares)}")
        move = pick([s.text for s in squares])
        if move is None:
            w.wait(0.5)
            continue
        w.click(squares[move])
        w.wait_change()
    w.fail("did not win in 200 moves")
'''


# ---------------------------------------------------------------- live session


class ScriptedBrain:
    def __init__(self, passes, hears_audio=False, on_pass=None):
        from wingman.config import ModelProfile

        self.profile = ModelProfile(name="reactive", provider="mlx-omni", model="m", vision=False)
        self.hears_audio = hears_audio
        self.passes = list(passes)
        self.calls = []
        self.on_pass = on_pass

    def stream(self, system, prompt, image, audio, cancel, *, stable=""):
        import json

        # "prompt" is the whole text as the brain reads it (stable part first), so tests can look for any section
        self.calls.append({"system": system, "prompt": f"{stable}\n\n{prompt}" if stable else prompt, "stable": stable})
        if self.on_pass:
            self.on_pass(len(self.calls))
        for line in (self.passes.pop(0) if self.passes else []):
            if cancel.is_set():
                return
            yield json.dumps(line) + "\n"


class FakeScreen:
    last_change = float("inf")

    def latest(self):
        return None

    def wait_settled(self, after, quiet=0.25, timeout=2.0):
        return True


class FakeModel:
    """A slow model (coder / deliberate). `replies` is a list (used in order) or a function of (system, text)."""

    def __init__(self, replies, name="slow"):
        from wingman.config import ModelProfile

        self.profile = ModelProfile(name=name, provider="ollama", model="m")
        self.replies = replies if callable(replies) else list(replies)
        self.prompts = []
        self.triaged = []

    def complete(self, system, text, image_jpeg=None):
        from wingman.author import TRIAGE_SYSTEM

        if system == TRIAGE_SYSTEM and not callable(self.replies):
            self.triaged.append(text)  # tests that care about triage pass a function instead
            later = re.search(r"\b(tell me|let me know|notify me|alert me)\b", text, flags=re.IGNORECASE)
            return '{"kind": "%s", "reason": "fake"}' % ("watch" if later else "steps")
        self.prompts.append((system, text))
        if callable(self.replies):
            return self.replies(system, text)
        if not self.replies:
            raise RuntimeError("out of replies")
        return self.replies.pop(0)


def live_session(tmp_path, passes, app, *, coder=None, deliberate=None, store=True, memory=True, on_pass=None,
                 triage=None, **settings):
    """triage: the kind every triage call returns ("routine": a task that gets routines), else the models' own."""
    from wingman.config import Settings
    from wingman.control import Control
    from wingman.live.session import LiveSession
    from wingman.memory import Memory
    from wingman.skills import SkillStore

    settings.setdefault("scout", False)  # trying first takes brain passes: tests of it turn it on (test_scout.py)
    s = Settings(home=tmp_path, **settings)
    brain = ScriptedBrain(passes, on_pass=on_pass)
    logs = []
    runner = ActionRunner(app, lambda d, r: True, "risky", None, log=lambda *_: None)
    clock = FakeClock()
    sess = LiveSession(s, brain, FakeScreen(), app, runner, Control(), log=logs.append, clock=clock,
                       skills=SkillStore(tmp_path) if store else None, memory=Memory(tmp_path) if memory else None,
                       deliberate=deliberate, coder=coder)
    sess.sleep = runner.sleep = clock.sleep
    sess.on_detail = logs.append  # tests read both levels: the transcript and the agent.log detail
    sess._frontmost = lambda: (app.name, app.pid)
    sess._pid_for_app = lambda name: app.pid
    sess._grab_window = lambda pid: None
    if triage is not None:
        sess.skills.triager = FakeModel(lambda system, text: '{"kind": "%s", "reason": "fake"}' % triage, "triage")
    return sess, brain, logs


def run_until_idle(sess, limit=60):
    for _ in range(limit):
        sess.tick(0)
        if not (sess._want_full or sess._want_early) and sess.events.empty():
            break
    sess.wait_for_learning()
