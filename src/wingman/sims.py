"""Simulated apps: an observer and an executor in one object, backed by a small in-memory model of an app.

They let routines (and the models that write them) be tried without a desktop: scripts/probe_coder.py runs
coder models against them, and the tests use them as fakes. Each sim says itself whether the task is solved,
from its own state, so success never rests on the routine's claim. The wording follows the benchmark pages
(src/wingman/bench/pages), so what a model learns to read here is what it will read there.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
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


class PaginatedList:
    """A list of invoices shown five per page with Previous/Next buttons and a "Page 2 of 6" line. Clicking a row
    opens it. Solved when the wanted row was opened (and no other one before it)."""

    name = "Google Chrome"
    pid = 43
    per_page = 5

    def __init__(self, seed: int = 3, clock: Callable[[], float] | None = None, rows: int = 30):
        rng = random.Random(seed)
        numbers = rng.sample(range(1000, 9999), rows)
        self.rows = [f"Invoice {n}" for n in numbers]
        self.target = self.rows[rng.randrange(self.per_page * 2, rows)]  # never on the first two pages
        self.page = 0
        self.opened: list[str] = []
        self.request = f'In the invoice list, click Next until the row "{self.target}" appears, then click that row.'

    @property
    def pages(self) -> int:
        return -(-len(self.rows) // self.per_page)

    def solved(self) -> bool:
        return self.opened[:1] == [self.target]

    def unsolved(self) -> str:
        if not self.opened:
            return f"no row was opened; the list is on page {self.page + 1} of {self.pages}"
        return f"opened {self.opened[0]!r} instead of {self.target!r}"

    def press(self, ref) -> bool:
        kind, value = ref
        if kind == "next" and self.page < self.pages - 1:
            self.page += 1
        elif kind == "previous" and self.page > 0:
            self.page -= 1
        elif kind == "row":
            self.opened.append(value)
        return True

    def observe(self, vision, pid=None):
        els = [Element(1, "AXHeading", "Invoices", "", 100, 40, 200, 30, interactive=False)]
        shown = self.rows[self.page * self.per_page:(self.page + 1) * self.per_page]
        for i, row in enumerate(shown):
            els.append(Element(len(els) + 1, "AXLink", row, "", 100, 80 + 30 * i, 200, 24, ref=("row", row)))
        els.append(Element(len(els) + 1, "AXStaticText", f"Page {self.page + 1} of {self.pages}", "", 100, 240, 100,
                           20, interactive=False))
        els.append(Element(len(els) + 1, "AXButton", "Previous", "", 100, 270, 80, 24, ref=("previous", 0)))
        els.append(Element(len(els) + 1, "AXButton", "Next", "", 200, 270, 80, 24, ref=("next", 0)))
        if self.opened:
            els.append(Element(len(els) + 1, "AXStaticText", f"Opened {self.opened[-1]}", "", 100, 310, 200, 20,
                               interactive=False))
        return Observation(self.name, els, pid=self.pid)

    def execute(self, action, point, pid=None, ref=None):
        if action.kind == "click" and ref is not None:
            self.press(ref)


WHACK_WINDOWS = (2.0, 1.5, 1.0, 0.7, 0.5, 0.35, 0.25)  # seconds per level, as on the page


class Whack:
    """The benchmark's whack page: press Start, then one of 9 squares at a time becomes the target for a window
    that shrinks level by level (5 targets per level). Like Chrome on the page, a square's label is
    "Square N: TARGET" or "Square N: empty". A click on another square is a wrong click; a target not clicked in
    its window is a miss. Reading the screen and clicking cost sim time, as they do for real, so speed matters.
    Before a game the status reads "Press Start to begin: ..."; after one the Start button reads "Play again" and
    starts a new game with a new schedule (game N uses seed "seed/N", as on the page). Solved when the last
    finished game hit at least half its targets."""

    name = "Google Chrome"
    pid = 44
    read_cost = 0.03   # sim seconds per read of the screen
    click_cost = 0.03  # sim seconds per click

    def __init__(self, seed: int = 3, clock: SimClock | None = None, per_level: int = 5,
                 windows: tuple[float, ...] = WHACK_WINDOWS):
        self.seed, self.per_level = seed, per_level
        self.clock = clock or SimClock()
        self.windows = windows
        self.games = 0
        self.last_game: tuple[int, int, int] | None = None  # (hits, misses, wrong) of the last finished game
        self._new_game(seed)
        self.started = False
        self.request = ("In the Chrome window titled \"Wingman bench: Whack\", press Start, then keep clicking the "
                        "square that says TARGET before it disappears, until the game is over.")

    def _new_game(self, seed) -> None:
        rng = random.Random(seed)
        self.schedule = []
        prev = -1
        for level, window in enumerate(self.windows, start=1):
            for _ in range(self.per_level):
                cell = rng.randint(0, 8)
                if cell == prev:
                    cell = (cell + 1 + rng.randint(0, 7)) % 9
                prev = cell
                self.schedule.append({"level": level, "window": window, "cell": cell, "gap": rng.uniform(0.3, 0.8)})
        self.i = 0
        self.shown_at: float | None = None
        self.next_at: float | None = None
        self.hits = self.misses = self.wrong = 0
        self._scored = False

    @property
    def total(self) -> int:
        return len(self.schedule)

    @property
    def over(self) -> bool:
        return self.i >= self.total

    def solved(self) -> bool:
        return self.last_game is not None and self.last_game[0] * 2 >= self.total

    def unsolved(self) -> str:
        if not self.started:
            return "the game was never started"
        if self.last_game is None:
            return f"the game is not over: {self.hits} hits, {self.misses} misses so far"
        hits, misses, wrong = self.last_game
        return f"only {hits} of {self.total} targets hit in the last game ({wrong} wrong clicks)"

    def _finish(self) -> None:
        if self.over and self.started and not self._scored:
            self._scored = True
            self.games += 1
            self.last_game = (self.hits, self.misses, self.wrong)

    def _tick(self) -> None:
        """Let sim time act: show the next target after its gap, count a miss when its window runs out."""
        now = self.clock()
        while self.started and not self.over:
            t = self.schedule[self.i]
            if self.shown_at is None:
                if now < self.next_at:
                    return
                self.shown_at = self.next_at
            if now - self.shown_at <= t["window"]:
                return
            self.misses += 1
            self._advance(self.shown_at + t["window"])
        self._finish()

    def _advance(self, at: float) -> None:
        self.i += 1
        self.shown_at = None
        if not self.over:
            self.next_at = at + self.schedule[self.i]["gap"]

    def press(self, ref) -> bool:
        self.clock.sleep(self.click_cost)
        self._tick()
        kind, index = ref
        if kind == "start":
            if self.started and self.over:  # "Play again"
                self._new_game(f"{self.seed}/{self.games + 1}")
                self.next_at = self.clock() + self.schedule[0]["gap"]
            elif not self.started:
                self.started = True
                self.next_at = self.clock() + self.schedule[0]["gap"]
        elif self.started and not self.over:
            if self.shown_at is not None and index == self.schedule[self.i]["cell"]:
                self.hits += 1
                self._advance(self.clock())
                self._finish()
            else:
                self.wrong += 1
        return True

    def status(self) -> str:
        if not self.started:
            return f"Press Start to begin: {self.total} targets over {len(self.windows)} levels."
        if self.over:
            return f"Game over: {self.hits} hits, {self.misses} misses, {self.wrong} wrong clicks"
        level = self.schedule[self.i]["level"]
        return f"Level {level} of {len(self.windows)} · Score {self.hits} · Missed {self.misses}"

    def observe(self, vision, pid=None):
        self.clock.sleep(self.read_cost)
        self._tick()
        target = self.schedule[self.i]["cell"] if self.shown_at is not None and not self.over else None
        els = [Element(1, "AXHeading", "Whack", "", 100, 40, 200, 30, interactive=False),
               Element(2, "AXStaticText", "Press Start, then click the square that says TARGET before it disappears.",
                       "", 100, 70, 400, 20, interactive=False),
               Element(3, "AXButton", "Play again" if self.started and self.over else "Start", "", 100, 100, 80,
                       24, ref=("start", 0))]
        for i in range(9):
            label = f"Square {i + 1}: {'TARGET' if i == target else 'empty'}"
            els.append(Element(len(els) + 1, "AXButton", label, "", 100 + 70 * (i % 3), 140 + 70 * (i // 3), 60, 60,
                               ref=("cell", i)))
        els.append(Element(len(els) + 1, "AXStaticText", self.status(), "", 100, 360, 300, 20, interactive=False))
        return Observation(self.name, els, pid=self.pid)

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


@dataclass(frozen=True)
class SimTask:
    id: str
    make: Callable[[int, SimClock], object]  # (seed, clock) -> sim
    note: str


SIM_TASKS: dict[str, SimTask] = {t.id: t for t in (
    SimTask("pagination", lambda seed, clock: PaginatedList(seed, clock),
            "easy loop: page through a list until a known row appears, click it"),
    SimTask("tictactoe-random", lambda seed, clock: TicTacToe(seed, clock, delay=0.3),
            "game: beat a random opponent who answers 0.3 s after each move"),
    SimTask("tictactoe-medium", lambda seed, clock: TicTacToe(seed, clock, delay=0.3, difficulty="medium"),
            "game: beat an opponent that wins or blocks when it can; needs real play"),
    SimTask("whack", lambda seed, clock: Whack(seed, clock),
            "speed: click each TARGET square within a window that shrinks from 2 s to 0.25 s"),
    SimTask("catch", lambda seed, clock: Catch(seed, clock),
            "real time: move a paddle with held arrow keys under falling balls, read from pixels only"),
)}
