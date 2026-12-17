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
    "Opponent is thinking", "X wins", "O wins", "Draw") and a New game button. The opponent (O) plays a random
    free square, `delay` seconds of sim time after each X (0 = at once)."""

    name = "Google Chrome"
    pid = 42
    request = ("In the Chrome window titled \"Wingman bench: Tic-tac-toe\", play tic tac toe as X against the "
               "computer until you win a game. Press New game after a game you did not win.")

    def __init__(self, seed: int = 3, clock: Callable[[], float] | None = None, delay: float = 0.0):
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

    def _opponent(self) -> None:
        self._opponent_at = None
        self.board[self.rng.choice([i for i in range(9) if not self.board[i]])] = "O"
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
               Element(2, "AXStaticText", "You are X and you move first. Opponent: random.", "", 100, 70, 300, 20,
                       interactive=False)]
        els += [Element(i + 3, "AXButton", self.board[i], "", 100 + 60 * (i % 3), 100 + 60 * (i // 3), 50, 50,
                        ref=("cell", i)) for i in range(9)]
        els.append(Element(12, "AXStaticText", self.status, "", 100, 300, 200, 20, interactive=False))
        els.append(Element(13, "AXButton", "New game", "", 100, 340, 80, 24, ref=("new", 0)))
        return Observation(self.name, els, pid=self.pid)

    # executor
    def execute(self, action, point, pid=None, ref=None):
        if action.kind == "click" and ref is not None:
            self.press(ref)

    def press_element(self, ref):
        return self.press(ref)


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

    def press_element(self, ref):
        return self.press(ref)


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
)}
