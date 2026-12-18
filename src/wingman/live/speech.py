"""Spoken replies, off unless you turn them on (settings.speak, --say, or the panel's "Speak replies").

Only short things are spoken: what the brain says to you and its questions, "done" with its one-line summary,
"I'm stuck: ...". Logs and long text are never read aloud: anything longer than ~200 characters is cut at the end of
a sentence, and emoji are left out. macOS `say` speaks them.
"""

from __future__ import annotations

import re
import subprocess
from typing import Callable

MAX_SPOKEN = 200


def speakable(text: str, limit: int = MAX_SPOKEN) -> str:
    """`text` as it should be spoken: without emoji and symbols, at most `limit` characters, cut at a sentence."""
    text = re.sub(r"[^\w\s.,;:!?'\"()%&/+-]", " ", text)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = max(head.rfind(". "), head.rfind("! "), head.rfind("? "))
    if end >= limit // 3:
        return head[:end + 1]
    return head.rsplit(" ", 1)[0]


class Speaker:
    """The session's say hook. `enabled` can change while it runs (the panel's menu)."""

    def __init__(self, enabled: bool = False, voice: Callable[[str], None] | None = None):
        self.enabled = enabled
        self._voice = voice or say

    def __call__(self, text: str) -> None:
        if not self.enabled:
            return
        spoken = speakable(text)
        if not spoken:
            return
        self._voice(spoken)


def say(text: str) -> None:
    subprocess.Popen(["say", text[:300]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
