"""Choices you make in the panel (talk key, brain, ask-before mode, Dry-run / Background / Drive, the interface and
the marker), remembered between launches in ~/.wingman/prefs.json. Command-line flags still win for that run; a
choice left unset (None) falls back to the config file."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

UIS = ("popover", "pill")


@dataclass
class Prefs:
    talk_key: str = "right_option"
    live_model: str | None = None
    confirm: str | None = None
    show_transcript: bool = False
    speak_replies: bool = False
    mode: str = "drive"               # runner.MODES: "dry_run" | "background" | "drive"
    ui: str | None = None             # "popover" | "pill"; None: the config file's `ui`
    show_marker: bool | None = None   # the companion marker; None: the config file's `marker`

    @classmethod
    def load(cls, home: Path) -> "Prefs":
        path = home / "prefs.json"
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError:
            return cls()
        prefs = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        from wingman.runner import MODES

        if prefs.mode not in MODES:  # a file from a newer or older Wingman: the default, never an unknown mode
            prefs.mode = cls.mode
        if prefs.ui not in (None, *UIS):
            prefs.ui = None
        return prefs

    def save(self, home: Path) -> None:
        home.mkdir(parents=True, exist_ok=True)
        (home / "prefs.json").write_text(json.dumps(asdict(self), indent=1))
