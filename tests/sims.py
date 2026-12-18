"""Simulated apps: an observer and an executor in one object, backed by a small in-memory model of an app.

They let routines be tried without a desktop: the tests use them as fakes. Each sim says itself whether the task is solved,
from its own state, so success never rests on the routine's claim. The wording follows the benchmark pages
(src/wingman/bench/pages), so what a model learns to read here is what it will read there.
"""

from __future__ import annotations

import random
from typing import Callable

from wingman.perception import Element, Observation


class SimClock:
    """Time that passes only when someone sleeps: waits in a routine cost nothing in a simulation."""

    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.001)


LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


class TicTacToe:
    """The benchmark's tic-tac-toe page: 9 buttons whose text is "" / "X" / "O", a status line ("Your turn",
    "Opponent is thinking", "X wins", "O wins", "Draw") and a New game button. The opponent (O) answers `delay`
    seconds of sim time after each X (0 = at once): "random" plays any free square, "medium" (as on the page)
    wins if it can, else blocks X, else plays randomly."""

    name = "Google Chrome"
    pid = 42
    request = ("In the Chrome window titled \"Wingman bench: Tic-tac-toe\", play tic tac toe as X against the "
               "computer until you win a game. Press New game after a game you did not win.")

    def __init__(self, seed: int = 3, clock: Callable[[], float] | None = None, delay: float = 0.0,
                 difficulty: str = "random"):
        self.difficulty = difficulty
        self.rng = random.Random(seed)
        self.clock = clock or (lambda: 0.0)
        self.delay = delay
        self.board = [""] * 9
        self.status = "Your turn"
        self.games = 0
        self.x_wins = 0
        self.presses = 0
        self._opponent_at: float | None = None

    def solved(self) -> bool:
        return self.x_wins > 0

    def unsolved(self) -> str:
        return f"no game won as X yet; the status line says {self.status!r}"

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
        self.status = {"X": "X wins", "O": "O wins", "draw": "Draw"}[w]
        self.x_wins += w == "X"
        return True

    def _completing(self, mark: str) -> int | None:
        for i in (i for i in range(9) if not self.board[i]):
            self.board[i] = mark
            done = self.winner() == mark
            self.board[i] = ""
            if done:
                return i
        return None

    def _opponent(self) -> None:
        self._opponent_at = None
        move = None
        if self.difficulty == "medium":
            move = self._completing("O")
            move = self._completing("X") if move is None else move
        if move is None:
            move = self.rng.choice([i for i in range(9) if not self.board[i]])
        self.board[move] = "O"
        if not self.finish_if_over():
            self.status = "Your turn"

    def press(self, ref) -> bool:
        self.presses += 1
        kind, index = ref
        if kind == "new":
            self.board, self.status, self._opponent_at = [""] * 9, "Your turn", None
        elif self.status == "Your turn" and not self.board[index]:
            self.board[index] = "X"
            if not self.finish_if_over():
                self.status = "Opponent is thinking"
                self._opponent_at = self.clock() + self.delay
                if self.delay <= 0:
                    self._opponent()
        return True

    # observer
    def observe(self, vision, pid=None):
        if self._opponent_at is not None and self.clock() >= self._opponent_at:
            self._opponent()
        els = [Element(1, "AXHeading", "Tic-tac-toe", "", 100, 40, 200, 30, interactive=False),
               Element(2, "AXStaticText", f"You are X and you move first. Opponent: {self.difficulty}.", "", 100,
                       70, 300, 20, interactive=False)]
        els += [Element(i + 3, "AXButton", self.board[i], "", 100 + 60 * (i % 3), 100 + 60 * (i // 3), 50, 50,
                        ref=("cell", i)) for i in range(9)]
        els.append(Element(12, "AXStaticText", self.status, "", 100, 300, 200, 20, interactive=False))
        els.append(Element(13, "AXButton", "New game", "", 100, 340, 80, 24, ref=("new", 0)))
        return Observation(self.name, els, pid=self.pid)

    # executor
    def execute(self, action, point, pid=None, ref=None):
        if action.kind == "click" and ref is not None:
            self.press(ref)


class Catch:
    """A catch game drawn on a canvas, read only through pixels: press Start, then hold the left and right arrow
    keys to move a green paddle under red balls that fall one after another. The playfield is one element
    ("Catch playfield") with nothing inside it, as a canvas is for Accessibility; the status line counts catches.
    Reading the elements costs as much sim time as on a real page (the whole app is read), a pixel capture of the
    playfield little, so a loop that reads elements every round reacts late and overshoots. After a game the Start
    button reads "Play again" and starts a new one (game N uses seed "seed/N"). Solved when a game has finished."""

    name = "Google Chrome"
    pid = 45
    read_cost = 0.03     # sim seconds per read of the elements
    grab_cost = 0.004    # ... per pixel capture
    playfield = (100.0, 120.0, 300.0, 200.0)  # x, y, w, h in screen points
    background, ball_color, paddle_color = (20, 20, 30), (230, 40, 40), (40, 200, 60)
    ball_size, paddle_w, paddle_h = 10.0, 40.0, 8.0
    paddle_speed = 320.0  # points per second while an arrow key is held

    def __init__(self, seed: int = 3, clock: SimClock | None = None, balls: int = 20, fall_seconds: float = 0.9):
        self.seed, self.balls, self.fall_seconds = seed, balls, fall_seconds
        self.clock = clock or SimClock()
        self.games = 0
        self.last_game: tuple[int, int] | None = None  # (caught, missed) of the last finished game
        self.held: set[str] = set()
        self.started = False
        self.request = ("In the Chrome window titled \"Wingman bench: Catch\", press Start and catch as many falling "
                        "balls as you can with the paddle (left and right arrow keys) until the game is over.")
        self._new_game(seed)

    def _new_game(self, seed) -> None:
        self.rng = random.Random(seed)
        self.caught = self.missed = 0
        self.paddle_x = self.playfield[2] / 2  # centre, playfield coordinates
        self.ball_x = self.rng.uniform(10, self.playfield[2] - 10)
        self.ball_at = self.clock()  # when the current ball started falling
        self.last = self.clock()

    @property
    def over(self) -> bool:
        return self.caught + self.missed >= self.balls

    def solved(self) -> bool:
        return self.last_game is not None

    def unsolved(self) -> str:
        if not self.started:
            return "the game was never started"
        return f"the game is not over: {self.caught} caught, {self.missed} missed so far"

    def _ball_y(self, now: float) -> float:
        return (self.playfield[3] - self.paddle_h) * min(1.0, (now - self.ball_at) / self.fall_seconds)

    def _move(self, seconds: float) -> None:
        direction = ("right" in self.held) - ("left" in self.held)
        half = self.paddle_w / 2
        moved = self.paddle_x + direction * self.paddle_speed * seconds
        self.paddle_x = min(self.playfield[2] - half, max(half, moved))

    def _tick(self) -> None:
        """Let sim time act: the paddle moves while a key is held; each ball lands fall_seconds after it appeared."""
        now = self.clock()
        while self.started and not self.over:
            lands = self.ball_at + self.fall_seconds
            if now < lands:
                break
            self._move(lands - self.last)
            self.last = lands
            if abs(self.ball_x - self.paddle_x) <= (self.paddle_w + self.ball_size) / 2:
                self.caught += 1
            else:
                self.missed += 1
            self.ball_at, self.ball_x = lands, self.rng.uniform(10, self.playfield[2] - 10)
            if self.over:
                self.games += 1
                self.last_game = (self.caught, self.missed)
        if self.started and not self.over:
            self._move(now - self.last)
        self.last = now

    def status(self) -> str:
        if not self.started:
            return f"Press Start to begin: {self.balls} balls."
        if self.over:
            return f"Game over: {self.caught} caught, {self.missed} missed"
        return f"Caught {self.caught} · Missed {self.missed} · Ball {self.caught + self.missed + 1} of {self.balls}"

    # observer
    def observe(self, vision, pid=None):
        self.clock.sleep(self.read_cost)
        self._tick()
        x, y, w, h = self.playfield
        els = [Element(1, "AXHeading", "Catch", "", 100, 40, 200, 30, interactive=False),
               Element(2, "AXStaticText", "Press Start, then move the paddle with the left and right arrow keys to "
                       "catch the falling balls.", "", 100, 70, 400, 20, interactive=False),
               Element(3, "AXButton", "Play again" if self.started and self.over else "Start", "", 100, 95, 80, 24,
                       ref=("start", 0)),
               Element(4, "AXImage", "Catch playfield", "", x, y, w, h, interactive=False),
               Element(5, "AXStaticText", self.status(), "", 100, y + h + 20, 300, 20, interactive=False)]
        return Observation(self.name, els, pid=self.pid)

    # executor
    def execute(self, action, point, pid=None, ref=None):
        self._tick()
        if action.kind == "click" and ref is not None and ref[0] == "start":
            if not self.started:
                self.started = True
                self._new_game(self.seed)
            elif self.over:
                self._new_game(f"{self.seed}/{self.games + 1}")

    def key_down(self, keys, pid=None, ref=None):
        self._tick()
        if keys in ("left", "right"):
            self.held.add(keys)

    def key_up(self, keys, pid=None, ref=None):
        self._tick()
        self.held.discard(keys)

    # pixel source
    def window(self, pid):
        return (0.0, 0.0, 800.0, 600.0)

    def grab(self, pid, region=None):
        import numpy as np

        from wingman.pixels import WindowFrame

        self.clock.sleep(self.grab_cost)
        self._tick()
        x, y, w, h = self.playfield
        rgb = np.empty((int(h), int(w), 3), dtype=np.uint8)
        rgb[:] = self.background
        if self.started:
            px0 = int(self.paddle_x - self.paddle_w / 2)
            rgb[int(h - self.paddle_h):int(h), px0:px0 + int(self.paddle_w)] = self.paddle_color
            if not self.over:
                by, bx = int(self._ball_y(self.clock())), int(self.ball_x - self.ball_size / 2)
                rgb[max(0, by - int(self.ball_size)):max(1, by), max(0, bx):bx + int(self.ball_size)] = self.ball_color
        return WindowFrame(rgb, x, y, w, h, self.clock())
