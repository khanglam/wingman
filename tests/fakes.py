"""Fakes for skills, routines and the World: a clock that advances when slept, a scriptable app, and an in-memory
tic-tac-toe game behind a fake observer/executor pair."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from wingman.perception import Element, Observation
from wingman.runner import ActionRunner
from wingman.world import Budget, World


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.001)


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
            els.append(Element(i, e.role, e.label, e.value, e.x, e.y, e.w, e.h, ref=e))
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

    def press_element(self, ref):
        return False


def make_world(app, *, clock=None, cancel=None, control=None, budget=None, confirm=True, memory=None, logs=None):
    clock = clock or FakeClock()
    runner = ActionRunner(app, lambda d, r: confirm, "risky", None, log=lambda *_: None)
    return World(app, runner, pid=app.pid, cancel=cancel, control=control, log=(logs.append if logs is not None
                 else lambda *_: None), budget=budget or Budget(), memory=memory, clock=clock, sleep=clock.sleep)


# ---------------------------------------------------------------- tic-tac-toe


LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


class TicTacToe:
    """9 buttons labelled "" / "X" / "O", a status text and a Reset button, in a browser page. The bot (O) moves
    at random right after each X, like the Easy level of the benchmark page."""

    pid = 42
    name = "Google Chrome"

    def __init__(self, seed: int = 3):
        self.rng = random.Random(seed)
        self.board = [""] * 9
        self.status = "Your turn"
        self.games = 0
        self.x_wins = 0
        self.presses = 0

    def winner(self) -> str:
        for a, b, c in LINES:
            if self.board[a] and self.board[a] == self.board[b] == self.board[c]:
                return self.board[a]
        return "draw" if all(self.board) else ""

    def finish_if_over(self) -> bool:
        w = self.winner()
        if not w:
            return False
        self.games += 1
        self.status = {"X": "Player (X) has won!", "O": "AI (O) has won!", "draw": "It's a draw!"}[w]
        self.x_wins += w == "X"
        return True

    def press(self, ref) -> bool:
        self.presses += 1
        kind, index = ref
        if kind == "reset":
            self.board, self.status = [""] * 9, "Your turn"
        elif self.status == "Your turn" and not self.board[index]:
            self.board[index] = "X"
            if not self.finish_if_over():
                self.board[self.rng.choice([i for i in range(9) if not self.board[i]])] = "O"
                self.finish_if_over()
        return True

    # observer
    def observe(self, vision, pid=None):
        els = [Element(i + 1, "AXButton", self.board[i], "", 100 + 60 * (i % 3), 100 + 60 * (i // 3), 50, 50,
                       ref=("cell", i)) for i in range(9)]
        els.append(Element(10, "AXStaticText", self.status, "", 100, 300, 200, 20, interactive=False))
        els.append(Element(11, "AXButton", "Reset", "", 100, 340, 80, 24, ref=("reset", 0)))
        return Observation("Google Chrome", els, pid=42)

    # executor
    def execute(self, action, point, pid=None, ref=None):
        if action.kind == "click" and ref is not None:
            self.press(ref)

    def press_element(self, ref):
        return self.press(ref)


TIC_TAC_TOE_ROUTINE = '''
LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def cells(w):
    return [b for b in w.find(role="Button") if b.label in ("", "X", "O")]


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
        if w.has_text("Player (X) has won"):
            w.done("the page says Player (X) has won")
        if w.has_text("has won") or w.has_text("draw"):
            w.click(w.find(role="Button", label="Reset")[0])
            w.wait_change()
            continue
        squares = cells(w)
        if len(squares) != 9:
            w.fail(f"expected 9 squares, found {len(squares)}")
        board = [s.label for s in squares]
        if board.count("X") > board.count("O"):
            w.wait_change()
            continue
        move = pick(board)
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

    def stream(self, system, prompt, image, audio, cancel):
        import json

        self.calls.append({"system": system, "prompt": prompt})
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

    def complete(self, system, text, image_jpeg=None):
        self.prompts.append((system, text))
        if callable(self.replies):
            return self.replies(system, text)
        if not self.replies:
            raise RuntimeError("out of replies")
        return self.replies.pop(0)


def live_session(tmp_path, passes, app, *, coder=None, deliberate=None, store=True, memory=True, on_pass=None,
                 **settings):
    from wingman.config import Settings
    from wingman.control import Control
    from wingman.live.session import LiveSession
    from wingman.memory import Memory
    from wingman.skills import SkillStore

    s = Settings(home=tmp_path, **settings)
    brain = ScriptedBrain(passes, on_pass=on_pass)
    logs = []
    runner = ActionRunner(app, lambda d, r: True, "risky", None, log=lambda *_: None)
    clock = FakeClock()
    sess = LiveSession(s, brain, FakeScreen(), app, runner, Control(), log=logs.append, clock=clock,
                       skills=SkillStore(tmp_path) if store else None, memory=Memory(tmp_path) if memory else None,
                       deliberate=deliberate, coder=coder)
    sess.sleep = clock.sleep
    sess._frontmost = lambda: (app.name, app.pid)
    sess._pid_for_app = lambda name: app.pid
    sess._grab_window = lambda pid: None
    return sess, brain, logs


def run_until_idle(sess, limit=60):
    for _ in range(limit):
        sess.tick(0)
        if not (sess._want_full or sess._want_early) and sess.events.empty():
            break
    sess.wait_for_learning()
