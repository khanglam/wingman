"""Choices you make in the panel and the Settings window, remembered between launches in ~/.wingman/prefs.json.
Command-line flags still win for that run; a choice left unset (None) falls back to the config file.

`user_settings` is how every entry point loads its settings (live, run, doctor, memory): the
config file, then the models added and the roles chosen in Settings. Only the benchmark reads the config file alone,
except cursor use: config.load_settings reads that choice for every entry point.

API keys are never stored here: they are in the macOS Keychain (wingman.secrets)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from wingman.config import CURSOR_USE as CURSOR_CHOICES  # my cursor and keyboard: when nothing else works / never

# Choices of removed features, still in older prefs.json files: ignored (kept in the file), and named by the doctor.
RETIRED_PREFS = {"ui": "the slim pill interface", "show_transcript": "the pill's transcript"}
ADVISOR_WHEN = ("auto", "ask", "never")
ADVISOR_VIEW = ("screen", "window")
SPEND_PREFS = ("spend_hourly_cap", "spend_soft_target", "spend_daily_cap")
TEXT_SIZES = ("small", "medium", "large")      # the panel's text (Settings ▸ Behaviour)


@dataclass
class Prefs:
    talk_key: str = "right_option"
    live_model: str | None = None        # Everyday brain (the reactive role); None: the config file's live_model
    deliberate_model: str | None = None  # Careful brain (lessons, skill names, a second opinion)
    coder_model: str | None = None       # Coder
    triage_model: str | None = None      # Deciding (steps or a routine); "": the Everyday brain
    verify_model: str | None = None      # Checking (is it really done); "": the Careful brain
    models: dict = field(default_factory=dict)       # models added in Settings: {name: ModelProfile fields}
    hidden_models: list = field(default_factory=list)  # built-in / config models left out of Settings' menus
    model_overrides: dict = field(default_factory=dict)  # built-in / config models edited in Settings: {name: fields}
    # Providers left out of Settings ▸ Add model, the Advisor menu and doctor's checks ("openrouter", "ollama-cloud",
    # "anthropic", "openai"); set by hand in prefs.json. Models already in the list stay usable.
    hidden_providers: list = field(default_factory=list)
    confirm: str | None = None
    speak_replies: bool = False
    cursor: str = "fallback"             # "fallback": when nothing else works; "never": never (was "Background")
    dry_run: bool = False                # show what it would do, do nothing
    show_marker: bool | None = None      # the companion marker; None: the config file's `marker`
    advisor_enabled: bool = True
    advisor_model: str = ""              # "provider:model" (or a bare provider id = its default); "" = none
    advisor_when: str = "auto"           # "auto" (when stuck) | "ask" (ask me first) | "never"
    advisor_view: str = "window"         # "window" (only the window being worked in) | "screen" (whole screen:
                                         # never for a model that leaves the Mac, so never for a cloud advisor)
    # Spend caps in USD (config.Settings spend_*; live/spend.py); None: the config file's.
    spend_hourly_cap: float | None = None
    spend_soft_target: float | None = None
    spend_daily_cap: float | None = None
    text_size: str = "medium"            # the panel's text: small | medium | large
    panel_detached: bool = False         # the panel floats on its own instead of hanging from the menu-bar item
    panel_frame: list | None = None      # the detached panel's [x, y, width, height] (screen points, bottom-left)
    notes: list[str] = field(default_factory=list, repr=False)  # what load() changed, for the log (never saved)
    bases: dict = field(default_factory=dict, repr=False)  # edited models as they were before (never saved)
    retired: list[str] = field(default_factory=list, repr=False)  # keys of removed features in the file (never saved)
    unreadable: str = field(default="", repr=False)  # why prefs.json could not be read; cursor use is then "never"

    @property
    def mode(self) -> str:
        """The runner's mode (runner.MODES) these choices add up to."""
        if self.dry_run:
            return "dry_run"
        return "background" if self.cursor == "never" else "drive"

    @classmethod
    def load(cls, home: Path) -> "Prefs":
        path = home / "prefs.json"
        if not path.exists():
            return cls()
        try:
            return cls._parse(json.loads(path.read_text()), path)
        except Exception as e:  # noqa: BLE001 - unreadable, not JSON, not an object, a value of the wrong kind
            # His cursor choice cannot be known, and it may have been "Never": fail closed, and say so.
            return cls(cursor="never", unreadable=f"{path} could not be read ({type(e).__name__}: {e}): cursor use is "
                                                  "Never until it is fixed or moved away")

    @classmethod
    def _parse(cls, data, path: Path) -> "Prefs":
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        known = set(cls.__dataclass_fields__) - {"notes", "bases", "retired", "unreadable"}
        prefs = cls(**{k: v for k, v in data.items() if k in known})
        prefs.retired = [f"prefs.json: {k!r} was for {RETIRED_PREFS[k]}, which was removed; ignored"
                         for k in sorted(RETIRED_PREFS) if k in data]
        old_mode = data.get("mode")
        if old_mode is not None and "cursor" not in data:  # written before cursor use became a setting
            if old_mode == "dry_run":
                prefs.dry_run = True
            elif old_mode == "background":
                # Background was the panel's default, not a choice: it refused every click that needs the real
                # cursor. Back to the default once; "Never" in Settings is the same thing when it is wanted.
                prefs.notes.append("Cursor use was reset to “When nothing else works” (the old Background mode was "
                                   "the panel's default, not your choice). Choose “Never” in Settings to change it.")
        if prefs.cursor not in CURSOR_CHOICES:  # not a choice this version knows: it may have meant never
            prefs.unreadable = (f"cursor in {path} is {prefs.cursor!r}, not one of {CURSOR_CHOICES}: cursor use is Never "
                                "until it is chosen again in Settings")
            prefs.cursor = "never"
        if prefs.advisor_when not in ADVISOR_WHEN:
            prefs.advisor_when = cls.advisor_when
        if prefs.advisor_view not in ADVISOR_VIEW:
            prefs.advisor_view = cls.advisor_view
        for name in SPEND_PREFS:  # a cap that is not an amount of dollars: the config file's, said once
            v = getattr(prefs, name)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or not v >= 0
                                  or v == float("inf")):
                prefs.notes.append(f"prefs.json: {name} = {v!r} is not an amount of dollars; the config file's is "
                                   "used")
                setattr(prefs, name, None)
        if prefs.text_size not in TEXT_SIZES:
            prefs.text_size = cls.text_size
        prefs.panel_detached = bool(prefs.panel_detached)
        if not (isinstance(prefs.panel_frame, list) and len(prefs.panel_frame) == 4
                and all(isinstance(v, (int, float)) for v in prefs.panel_frame)):
            prefs.panel_frame = None
        if not isinstance(prefs.advisor_model, str):
            prefs.advisor_model = ""
        if not isinstance(prefs.models, dict):
            prefs.models = {}
        prefs.models = {str(k): v for k, v in prefs.models.items() if isinstance(v, dict)}
        if not isinstance(prefs.hidden_models, list):
            prefs.hidden_models = []
        if not isinstance(prefs.hidden_providers, list):
            prefs.hidden_providers = []
        prefs.hidden_providers = [str(p).strip().lower() for p in prefs.hidden_providers if str(p).strip()]
        if not isinstance(prefs.model_overrides, dict):
            prefs.model_overrides = {}
        prefs.model_overrides = {str(k): v for k, v in prefs.model_overrides.items() if isinstance(v, dict)}
        prefs._migrate_local_choices()
        return prefs

    def _migrate_local_choices(self) -> None:
        """Before the model list, a role could name a pulled Ollama model directly as "ollama:<model>". Such a choice
        becomes an entry in the list, named by the model, and the role names that entry."""
        from wingman.model_list import VISION_HINTS

        for attr in ("live_model", "deliberate_model", "coder_model", "triage_model", "verify_model"):
            value = getattr(self, attr)
            if not (isinstance(value, str) and value.startswith("ollama:")):
                continue
            model = value.split(":", 1)[1]
            if model not in self.models:
                self.models[model] = {"provider": "ollama", "model": model,
                                      "vision": any(h in model.lower() for h in VISION_HINTS)}
                self.notes.append(f"{model} is now in the model list (Settings ▸ Models), where it can be edited or "
                                  "removed.")
            setattr(self, attr, model)

    def save(self, home: Path) -> None:
        home.mkdir(parents=True, exist_ok=True)
        data = {k: v for k, v in asdict(self).items() if k not in ("notes", "bases", "retired", "unreadable")}
        path = home / "prefs.json"
        try:  # keep keys another part of Wingman wrote that this version does not know
            old = json.loads(path.read_text()) if path.exists() else {}
        except (OSError, json.JSONDecodeError):
            old = {}
        extra = {k: v for k, v in old.items() if k not in data and k != "mode"} if isinstance(old, dict) else {}
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({**extra, **data}, indent=1))
        tmp.replace(path)


def user_settings(config_path: Path | None = None):
    """(settings, prefs, notes): the config file with what Settings chose applied on top (the models added there and
    the roles); notes say what loading changed (a one-time migration, saved now) or could not use."""
    from wingman.config import load_settings
    from wingman.settings_model import apply_role_prefs

    s = load_settings(config_path)
    prefs = Prefs.load(s.home)
    notes = list(s.load_notes) + list(prefs.notes)
    if prefs.notes:
        prefs.save(s.home)
    notes += apply_role_prefs(s, prefs)
    for name in SPEND_PREFS:  # the caps set in Settings
        if getattr(prefs, name) is not None:
            setattr(s, name, float(getattr(prefs, name)))
    s.validate()
    return s, prefs, notes


def panel_mode(settings, prefs: Prefs, dry_run: bool) -> str:
    """The runner's mode in the panel, at start and each time Settings changes cursor use or dry run (dry_run: the
    --dry-run flag). settings.cursor becomes the cursor use in force: a "never" in the config file still holds when
    Settings says "When nothing else works", and the other way round."""
    from wingman.config import cursor_use

    if settings.config_cursor is None:  # not loaded from a file: what it was made with is the file's value
        settings.config_cursor = settings.cursor
    settings.cursor = cursor_use(settings.config_cursor, prefs.cursor)
    if dry_run or prefs.dry_run:
        return "dry_run"
    return "background" if settings.cursor == "never" else "drive"


def cursor_shown(settings, prefs: Prefs) -> tuple[str, str]:
    """(value, note) for Settings' cursor-use menu: the value in force, and where a "never" Settings cannot undo comes
    from ("" when there is nothing to add)."""
    from wingman.config import cursor_use

    config = settings.config_cursor if settings.config_cursor is not None else settings.cursor
    value = cursor_use(config, prefs.cursor)
    if prefs.unreadable:
        return value, prefs.unreadable
    if config == "never":
        return value, "Never, set in the config file: change it there (cursor = \"fallback\") to allow it here."
    return value, ""
