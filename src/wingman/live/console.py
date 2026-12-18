"""`wingman run`: a typed request in a terminal, on the same engine as live mode.

There is one engine (live/headless.py: verified completion, skills, routines, the input lanes); this is only the
terminal around it. While a request runs, a line you type is a correction, as when you talk over it in live mode;
"/stop" ends the task.
"""

from __future__ import annotations

import queue
import threading
from typing import Callable

def read_lines(prompt: Callable[[], str] = input) -> "queue.Queue[str | None]":
    """Lines typed in the terminal, from a background thread; None at end of input."""
    q: queue.Queue = queue.Queue()

    def read() -> None:
        while True:
            try:
                q.put(prompt())
            except (EOFError, KeyboardInterrupt, OSError):  # closed or no terminal: no more typed input
                q.put(None)
                return

    threading.Thread(target=read, name="wingman-keyboard", daemon=True).start()
    return q


class Console:
    def __init__(self, agent, lines: "queue.Queue[str | None]", out: Callable[[str], None] = print,
                 timeout: float = 24 * 3600.0):
        self.agent = agent
        self.lines = lines
        self.out = out
        self.timeout = timeout  # a task runs until it is done or stopped; this is only a backstop
        self.quit = False

    def run_one(self, request: str) -> dict:
        """Run one request to its end, passing what you type meanwhile on as corrections."""
        result: dict = {}
        worker = threading.Thread(target=lambda: result.update(self.agent.run(request, self.timeout)),
                                  name="wingman-request", daemon=True)
        worker.start()
        reading = True
        while worker.is_alive():
            try:
                line = self.lines.get(timeout=0.1) if reading else None
            except queue.Empty:
                continue
            if line is None:  # no terminal (a script, a pipe): no corrections, the task goes on
                reading = False
                worker.join(0.1)
                continue
            text = line.strip()
            if text in ("/quit", "/q", "/exit"):
                self.quit = True
                self.agent.session.stop_task()
            elif text == "/stop":
                self.agent.session.stop_task()
            elif text:
                self.agent.session.submit_text(text)  # a correction: the task goes on with it
        worker.join()
        return result
