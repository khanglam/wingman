"""Choices you make in the panel (talk key, brain, ask-before mode), remembered between launches in
~/.wingman/prefs.json. Command-line flags still win for that run."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class Prefs:
    talk_key: str = "right_option"
    live_model: str | None = None
    confirm: str | None = None
    show_transcript: bool = False
    speak_replies: bool = False

    @classmethod
    def load(cls, home: Path) -> "Prefs":
        path = home / "prefs.json"
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError:
            return cls()
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    def save(self, home: Path) -> None:
        home.mkdir(parents=True, exist_ok=True)
        (home / "prefs.json").write_text(json.dumps(asdict(self), indent=1))
