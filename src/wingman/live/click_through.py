"""Wingman's windows let the agent's own real-cursor actions through, and only those.

The bracket is the executor's own around every action that uses the real cursor or keyboard
(`MacExecutor.set_foreground_hooks(enter, exit)`, lanes.Driver): enter just before the input, after the cursor
etiquette has waited for a quiet moment and announced it; exit once the app and the pointer are put back, also when
the action raises. Background-lane work never calls them, so the panel stays clickable while Wingman works there.

    guard = ClickThrough(panel.set_click_through)     # set(on) blocks until the panel and the pill are switched
    executor.set_foreground_hooks(guard.engage, guard.release)
"""

from __future__ import annotations

import threading
from typing import Callable


class ClickThrough:
    def __init__(self, set_ignoring: Callable[[bool], None]):
        self._set = set_ignoring
        self._lock = threading.Lock()
        self.on = False

    def engage(self) -> None:
        with self._lock:
            if self.on:
                return
            self.on = True
        self._set(True)

    def release(self) -> None:
        with self._lock:
            if not self.on:
                return
            self.on = False
        self._set(False)
