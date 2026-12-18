"""Settings and model profiles.

Built-in defaults are merged with an optional TOML file, so a user file only needs the keys it changes.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_CONFIG_PATH = Path(os.environ.get("WINGMAN_CONFIG", "~/.config/wingman/config.toml")).expanduser()
DEFAULT_HOME = Path(os.environ.get("WINGMAN_HOME", "~/.wingman")).expanduser()

PROVIDERS = ("ollama", "openai", "anthropic", "openrouter", "ollama-cloud")
# Cloud providers whose API keys Settings keeps in the Keychain (wingman.secrets), by the environment variable a
# profile names: a key saved in Settings works for a profile in any role, not just the advisor.
KEY_PROVIDERS = {"ANTHROPIC_API_KEY": "anthropic", "OPENAI_API_KEY": "openai", "OPENROUTER_API_KEY": "openrouter",
                 "OLLAMA_API_KEY": "ollama-cloud"}
ADVISOR_WHEN = ("auto", "ask", "never")
ADVISOR_VIEW = ("screen", "window")
CONFIRM_MODES = ("risky", "all", "never")
CURSOR_USE = ("fallback", "never")  # your cursor and keyboard: when nothing else works / never
ROLES = ("reactive", "deliberate", "coder", "triage", "verify")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def is_cloud_tag(model: str) -> bool:
    """An Ollama cloud model pulled into the local Ollama ("gpt-oss:120b-cloud", "glm-4.6:cloud"): the app on this Mac
    only relays it to ollama.com, where it runs."""
    tag = model.rpartition(":")[2] if ":" in model else ""
    return tag == "cloud" or tag.endswith("-cloud")


@dataclass
class ModelProfile:
    name: str
    provider: str
    model: str
    base_url: str = ""
    api_key_env: str | None = None
    vision: bool = True
    max_tokens: int = 0         # 0 = the provider's default (thinking models need room for the thinking too)
    temperature: float = 0.0    # not sent to Anthropic: current Claude models reject sampling parameters
    timeout: float = 180.0
    json_mode: bool = True
    num_ctx: int = 16384
    think: bool | str | None = None  # False = off; "low" / "medium" / "high" where the model supports levels
    coord_scale: int = 0  # 0 = the model gives screenshot pixels; 1000 = a 0-1000 grid (Qwen-VL models)
    effort: str | None = None   # Anthropic output_config.effort / OpenAI reasoning_effort: low, medium, high, ...
    fallbacks: str | list | None = None  # Anthropic server-side refusal fallbacks: "default" or [{model = ...}]
    input_usd_per_mtok: float = 0.0   # price per million tokens, for comparing models (0 = local)
    output_usd_per_mtok: float = 0.0
    cached_input_usd_per_mtok: float | None = None  # prompt-cache reads; None = the input price
    # Optional sampling settings, sent only when set (Ollama options; OpenAI-compatible servers that take them).
    top_p: float | None = None
    top_k: int | None = None
    presence_penalty: float | None = None
    repeat_penalty: float | None = None
    # The live text brain's reply is started with this text (the assistant turn prefilled; the model continues it),
    # put back in front of the streamed text before it is parsed. Ollama only. "" = none.
    live_prefill: str = ""
    # A server on a localhost URL that is not Ollama (an MLX or llama.cpp server) counts as running on this Mac only
    # with this mark: a localhost proxy to a cloud API looks the same from here.
    on_this_mac: bool = False
    # When a live reply ends right after its check line (not complete, no action), it is continued once from the
    # reply so far plus this text, in a second call on the same prompt. Ollama only, as live_prefill. "" = never.
    live_continue: str = ""

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ValueError(f"model profile {self.name!r}: provider must be one of {PROVIDERS}, got {self.provider!r}")
        if not self.base_url:
            self.base_url = {
                "ollama": "http://localhost:11434",
                "openai": "https://api.openai.com/v1",
                "anthropic": "https://api.anthropic.com",
                "openrouter": "https://openrouter.ai/api/v1",
                "ollama-cloud": "https://ollama.com",
            }[self.provider]
        if not self.max_tokens:
            self.max_tokens = 16000 if self.provider == "anthropic" else 600

    @property
    def key_provider(self) -> str | None:
        """The Settings provider id whose saved key this profile uses ("anthropic", "openai", "openrouter",
        "ollama-cloud"), or None for a profile that needs no key (a local server)."""
        if self.provider in ("anthropic", "openrouter", "ollama-cloud"):
            return self.provider
        return KEY_PROVIDERS.get(self.api_key_env or "")

    @property
    def local(self) -> bool:
        """The model runs on this Mac: nothing it is sent leaves it. A server on localhost is local, except for an
        Ollama cloud model, which the local Ollama only relays to ollama.com."""
        if urlsplit(self.base_url).hostname not in LOCAL_HOSTS:
            return False
        return not (self.provider == "ollama" and is_cloud_tag(self.model))

    def api_key(self) -> str | None:
        """The key saved in Settings (the Keychain) first, so what was set there is what is used; else the environment
        variable."""
        if not self.api_key_env and self.key_provider is None:
            return None
        key = None
        if self.key_provider is not None:
            from wingman import secrets

            key = secrets.get(self.key_provider)  # the Keychain, then the provider's own variable
        if not key and self.api_key_env:
            key = os.environ.get(self.api_key_env)
        if not key:
            where = f"the {self.api_key_env} environment variable or " if self.api_key_env else ""
            raise RuntimeError(f"model profile {self.name!r} needs an API key: {where}a key saved in Settings")
        return key


# Only brains that proved good enough to be worth picking (see docs/experiments.md). Others can be added in
# ~/.config/wingman/config.toml (any Ollama / OpenAI-compatible / Anthropic model).
BUILTIN_MODELS: dict[str, dict] = {
    # Qwen4-35B-A3B, measured on this M3 Max: 79-86 tok/s. Thinking off for step-by-step speed; "low" for writing
    # routines (48 s for a 65-line program that won on the real page at the first attempt).
    "qwen4": {"provider": "ollama", "model": "qwen4:35b-a3b-q4_K_M", "vision": True, "think": False},
    # The deep coder: thinking counts toward max_tokens (4000 cut routines off; a repair thinks ~20,000 characters
    # first). Only at temperature 0: above it the thinking overflowed even 8000 tokens and returned no code.
    "qwen4-think": {"provider": "ollama", "model": "qwen4:35b-a3b-q4_K_M", "vision": True, "think": "low",
                    "max_tokens": 12000},
    # The fast coder: thinking off with the model card's sampling (a repair in 16 s; at temperature 0 with thinking
    # off a reply ran away to 831 lines). docs/experiments.md, "Coder without thinking".
    "qwen4-code": {"provider": "ollama", "model": "qwen4:35b-a3b-q4_K_M", "vision": True, "think": False,
                   "temperature": 0.7, "top_p": 0.8, "presence_penalty": 1.5, "max_tokens": 4000},
    # Qwen3-VL-30B-A3B (about 19 GB) for Macs where qwen4 does not fit (32 GB); a config file selects it per role.
    # Points on a 0-1000 grid. eval/results/2026-12-17-m5/ has its measurements on an M5 with 32 GB.
    # Its live replies mostly skip the required check line; a prefilled '{"check":' gives it 60 of 60 times
    # (eval/results/2026-12-18-m5-planner-2/). On real prompts it then often ends the reply after that line: 44 of
    # 60 replies with no action; continued with '\n{"action":' the reply acts 58 of 60 times and is usable 60 of 60
    # (eval/results/2026-12-18-uat-1-fixes/).
    "qwen3-vl-fast": {"provider": "ollama", "model": "qwen3-vl:30b-a3b-instruct-q4_K_M", "vision": True,
                      "coord_scale": 1000, "live_prefill": '{"check":', "live_continue": '\n{"action":'},
    # Thinking cannot be turned off on Opus 5.5; low effort keeps it short for time to first action.
    "claude": {"provider": "anthropic", "model": "claude-opus-5-5", "api_key_env": "ANTHROPIC_API_KEY", "vision": True,
               "effort": "low", "fallbacks": "default", "input_usd_per_mtok": 4.0, "output_usd_per_mtok": 20.0,
               "cached_input_usd_per_mtok": 0.2},
}


@dataclass
class Settings:
    # Qwen4 in every role (docs/experiments.md): one model in memory, thinking only where it pays.
    default_model: str = "qwen4"
    live_model: str = "qwen4"           # the "reactive" role: decides each step while it watches the screen
    deliberate_model: str = "qwen4-think"  # the "deliberate" role: lessons, skill names, advice when stuck
    coder_model: str = "qwen4-code"     # the fast coder: repairs routines (16 s, never overflows); empty = the
                                        # deliberate model
    coder_deep_model: str = "qwen4-think"  # the deep coder: writes a routine's first program, and a fresh one
                                        # after coder_deep_after failed repairs in a row (empty = never)
    coder_deep_after: int = 3
    coder_first: str = "deep"           # who writes the first program: "deep" (strategy right first time) or "fast"
    # Bounds on a deep write before its first line of code (0 = none): past either, the call is aborted and the
    # fast coder writes the program. Thinking tokens are counted where the provider streams them apart (Ollama).
    coder_think_tokens: int = 2500
    coder_first_code_seconds: float = 60.0
    triage_model: str = ""              # steps or routine? one short call per request; empty = the reactive model
    # The triage call is made only when the request hints at something other than steps (a timed task, a
    # question, a follow-up) or the brain asks for a routine; otherwise the task is stepped with no call first.
    triage_always: bool = False
    verify_model: str = ""              # is it really done? empty = the deliberate model
    # Output caps for the short judgment calls, so a thinking profile cannot think for minutes on a yes/no.
    verify_max_tokens: int = 4000       # is it really done?
    deliberate_max_tokens: int = 4000   # advice when stuck, skill names, lessons
    triage_max_tokens: int = 1000       # steps, routine, answer or wait
    automate_after: int = 8             # passes before a task that needs a routine, being stepped, gets one
    routine_attempts: int = 6           # write + repair tries per routine (each failure so far was a different
                                        # shallow bug that the next repair fixed)
    retry_temperature: float = 0.7      # the coder returned the same program: it is asked once more at this
    rethinks: int = 2                   # times per request the deliberate model is asked for advice when stuck
    # A task runs until it is done or you stop it; what ends it early is lack of progress, not a count.
    stall_actions: int = 8              # a skill stops after this many actions in a row change nothing on screen
    stall_seconds: float = 20.0         # ... or when the screen has not changed for this long, beyond any wait it
                                        # asked for (0 = never)
    compute_seconds: float = 30.0       # a routine may compute this long without reading the screen (0 = no limit)
    review_seconds: float = 60.0        # a running routine is reviewed for progress after this long, then at
                                        # doubling intervals up to 10 min (0 = never)
    max_sleep_seconds: float = 120.0    # a routine's w.wait may keep a still screen from counting as stalled this
                                        # long past its last change; waiting for a text never does
    skill_max_actions: int = 100_000    # safety valves for one run of a skill (0 = unlimited)
    skill_max_seconds: float = 8 * 3600.0
    live_fps: float = 4.0
    live_screenshot_width: int = 768  # 1.2 s to first action vs 2.0 s at 1280 (measured, M3 Max)
    live_max_batch: int = 6             # actions per reply (it stops early when the screen changes under it)
    live_max_steps: int = 0             # passes per request (0 = unlimited; stalls are caught by the loop guard)
    vision: str = "auto"                # screenshots for the live brain: "auto" = only when the element list is
                                        # poor, an action changed nothing, or it asks; "always"; "never"
    vision_min_elements: int = 8        # "poor" = fewer elements than this inside the page / window content
    live_max_tokens: int = 300          # output cap for the reactive brain (not for thinking profiles)
    uncover_target: str = "auto"        # a fully covered Chrome window stops updating: "auto" brings it forward
                                        # once per task, "ask" asks first, "never" only warns
    confirm: str = "risky"
    # His choices to be asked less (both default to asking): the one question before a change to a window of his
    # (live/yours.py), and the per-app question before pictures of his windows go to a model off this Mac.
    ask_before_changing_yours: bool = True
    cloud_pictures: str = "ask"         # "ask" (once per app) | "always"
    max_elements: int = 150             # elements read from an app
    step_max_controls: int = 120        # a step's prompt: controls inside the page/window, in reading order
    step_max_text: int = 40             # ... lines of static text, each shortened to step_text_chars
    step_text_chars: int = 60
    answer_max_text: int = 100          # for a question, lines of static text shown, each up to answer_text_chars
    answer_text_chars: int = 300        # (about 2,000 tokens at most; the page's text is the point)
    learn: bool = True
    keep_runs: int = 50                 # run logs kept under <home>/runs, one folder per task (0 = none)
    speak: bool = False                 # say short replies aloud: questions, "done", "I'm stuck"
    marker: bool = True                 # popover: the small marker that shows where Wingman is working
    # The advisor: a much stronger cloud model, asked only when the local models are stuck, and for writing a
    # routine's first program (advisor.py). Settings (prefs.json) wins over these; its key is in the Keychain.
    advisor_model: str = ""             # "provider:model" or a bare provider id (its default model); "" = none
    advisor_when: str = "auto"          # "auto" (when stuck) | "ask" (ask before the first call of a task) | "never"
    advisor_view: str = "window"        # what its screenshots show: "window" (the one worked in) | "screen" (the
                                        # whole main display: never for a model that leaves the Mac)
    advisor_takeover_passes: int = 6    # still stuck after its advice: passes it drives itself (0 = never)
    advisor_max_calls: int = 10         # advisor calls per task, all purposes together
    advisor_effort: str = "medium"      # Anthropic effort / OpenAI reasoning_effort for its calls ("" = provider's)
    advisor_max_tokens: int = 16000     # its output cap (thinking counts toward it)
    advisor_timeout: float = 180.0      # seconds without a byte before a call is given up
    # The notebook (notebook.py): notes retrieved per pass for what is on screen, within this many tokens (on top of
    # the lessons' ~150); only when the place has notes. Measured on Qwen4 in docs/experiments.md.
    notes_tokens: int = 400
    notes_max: int = 12
    # Ongoing tasks (live/ongoing.py): no finish; a checkpoint every so many minutes of work, region trackers read
    # every so many seconds of work, the advisor at most so many calls an hour.
    checkpoint_minutes: float = 10.0
    # A sub-goal confirmed mid-task (live/skill_driver.py milestone) learns from the stretch that reached it at once:
    # at most one such learning pass every so many minutes (a stretch confirmed sooner waits for the next one).
    milestone_minutes: float = 2.0
    track_seconds: float = 15.0
    advisor_calls_per_hour: int = 4
    # Surviving hours: keep the Mac awake while a task runs; a failed model call, capture or read is retried this many
    # times (backoff 1, 2, 4 s) and then pauses a long task with a plain message; a local model server that went away
    # is waited for this long; a long task's logs rotate at each checkpoint, keeping this many old segments; and its
    # screenshots (checkpoints and failures only) are kept up to this many.
    keep_awake: bool = True
    failure_retries: int = 3
    model_wait_seconds: float = 120.0
    keep_segments: int = 6
    keep_shots: int = 20
    # The reactive model (live/engine.py, live/reactive.py): `--brain fast` reacts frame by frame. "step" is the usual
    # pass loop. reactive_model picks the model: "openai" (gpt-4.1-mini, cloud) or a local mlx-vlm one ("holo", "lfm").
    brain: str = "step"
    reactive_model: str = "holo"
    reactive_fps: float = 20.0          # window frames captured per second while it runs
    reactive_max_hz: float = 8.0        # requests per second at most (the polling cap with change-gating off)
    reactive_overlap: int = 1           # requests in flight (1-3); above 1 only in a timed phase
    reactive_gating: bool = False       # ask only when the frame changed (off: the no-cheating rule is open)
    reactive_results: int = 0           # last action results it is shown (a "Last: Pressed space" line made
                                          # LFM press on red 6 times in 15: docs/experiments.md)
    reactive_key: str = "space"         # what "press" presses
    reactive_max_actions: int = 0       # actions per task (0 = no limit; a stop or the page ends it)
    reactive_real_cursor: bool = False  # may click with your cursor where nothing else can (it gives it back)
    reactive_inspected_ok: list = field(default_factory=list)  # hosts you allowed although HTTPS is inspected
    reactive_max_age: float = 0.3       # s: in a timed phase, a reply whose frame is older than this is dropped
    reactive_check_seconds: float = 5.0  # s: the Planner's progress check on a Reactive run (live/supervise.py)
    reactive_idle_seconds: float = 10.0  # s: no action, or no change on screen, this long: the Planner looks
    # Spend on every model call that leaves the Mac, whatever makes it (live/spend.py), in USD at list prices. Hard
    # caps: a rolling hour and a calendar day (kept in <home>/spend.json): at either, no hosted call is started and
    # the task pauses with one line. The soft target: past it in an hour the Reactive model asks less often and the
    # advisor waits (the local models carry on). Settings (prefs.json) wins over these; only you raise them.
    spend_hourly_cap: float = 5.00
    spend_soft_target: float = 0.50
    spend_daily_cap: float = 10.00
    # Cursor use: "fallback" (your real cursor and keyboard when nothing else works) or "never" (Background mode).
    # load_settings also takes Settings' choice from <home>/prefs.json; either one saying "never" means never. The
    # engine puts its runner in that mode whatever started it (the panel, `wingman run`, the benchmark).
    cursor: str = "fallback"
    home: Path = DEFAULT_HOME
    voice_model: str = "mlx-community/whisper-large-v3-turbo"
    models: dict[str, ModelProfile] = field(default_factory=dict)
    # What loading the config file left out or changed (retired settings and profiles, a role naming a model that is
    # gone): said by `wingman doctor` and at start. Not a setting.
    load_notes: list[str] = field(default_factory=list, repr=False, compare=False)
    # Cursor use as the config file says it, before Settings' choice is applied (cursor is the effective value).
    # None: these settings were not loaded from a file (cursor is then what they were made with). Not a setting.
    config_cursor: str | None = field(default=None, repr=False, compare=False)

    def profile(self, name: str | None = None) -> ModelProfile:
        name = name or self.default_model
        try:
            return self.models[name]
        except KeyError:
            raise KeyError(f"unknown model {name!r}; known: {', '.join(sorted(self.models))}") from None

    def role_profile(self, role: str) -> ModelProfile:
        """The model profile filling a role: "reactive", "deliberate", "coder", "triage" or "verify"."""
        if role not in ROLES:
            raise KeyError(f"unknown role {role!r}; known: {', '.join(ROLES)}")
        name = {"reactive": self.live_model, "deliberate": self.deliberate_model,
                "coder": self.coder_model or self.deliberate_model, "triage": self.triage_model or self.live_model,
                "verify": self.verify_model or self.deliberate_model}[role]
        return self.profile(name)

    def deep_coder_profile(self) -> ModelProfile | None:
        """The deep coder's profile, or None when there is none (coder_deep_model empty)."""
        return self.profile(self.coder_deep_model) if self.coder_deep_model else None

    def validate(self) -> None:
        if self.vision not in ("auto", "always", "never"):
            raise ValueError(f"vision must be auto, always or never, got {self.vision!r}")
        if self.uncover_target not in ("auto", "ask", "never"):
            raise ValueError(f"uncover_target must be auto, ask or never, got {self.uncover_target!r}")
        if self.coder_first not in ("deep", "fast"):
            raise ValueError(f"coder_first must be deep or fast, got {self.coder_first!r}")
        if self.confirm not in CONFIRM_MODES:
            raise ValueError(f"confirm must be one of {CONFIRM_MODES}, got {self.confirm!r}")
        if self.advisor_when not in ADVISOR_WHEN:
            raise ValueError(f"advisor_when must be one of {ADVISOR_WHEN}, got {self.advisor_when!r}")
        if self.advisor_view not in ADVISOR_VIEW:
            raise ValueError(f"advisor_view must be one of {ADVISOR_VIEW}, got {self.advisor_view!r}")
        if self.cursor not in CURSOR_USE:
            raise ValueError(f"cursor must be one of {CURSOR_USE}, got {self.cursor!r}")
        if self.brain not in ("step", "fast"):
            raise ValueError(f"brain must be step or fast, got {self.brain!r}")
        if not 1 <= self.reactive_overlap <= 3:
            raise ValueError(f"reactive_overlap must be 1, 2 or 3, got {self.reactive_overlap!r}")
        for note in spend_cap_notes(self.spend_hourly_cap, self.spend_soft_target, self.spend_daily_cap):
            if note not in self.load_notes:
                self.load_notes.append(note)
        self.profile()
        for role in ROLES:
            self.role_profile(role)
        self.deep_coder_profile()


def spend_cap_notes(hourly, soft, daily) -> list[str]:
    """The spend caps checked: a negative or non-number cap is refused (ValueError); caps out of the usual order
    (soft target <= hourly cap <= daily cap) are allowed, since he set them, with a warning line each."""
    import math

    for name, v in (("spend_hourly_cap", hourly), ("spend_soft_target", soft), ("spend_daily_cap", daily)):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise ValueError(f"{name} must be an amount of dollars, 0 or more, got {v!r}")
    notes = []
    if soft > hourly:
        notes.append(f"the spend soft target (${soft:.2f} an hour) is above the hourly cap (${hourly:.2f}): it "
                     "pauses at the cap before it ever slows down")
    if hourly > daily:
        notes.append(f"the hourly spend cap (${hourly:.2f}) is above the daily cap (${daily:.2f}): the daily cap "
                     "is reached first")
    return notes


# Settings renamed: an older config file's value is used under the new name.
RENAMED = {"reactive_budget_per_hour": "spend_hourly_cap", "reactive_soft_per_hour": "spend_soft_target"}
# Settings of features that were removed, ignored when an older config file still has them.
RETIRED = {"practice_confirm_runs", "practice_margin", "score_from_screen", "ui", "scout", "scout_actions",
           "scout_seconds", "screenshot_width", "max_steps", "speed", "history_steps"}
MODEL_SETTINGS = ("default_model", "live_model", "deliberate_model", "coder_model", "coder_deep_model", "triage_model",
                  "verify_model")
RETIRED_PROVIDERS = {"mlx-omni"}  # the local audio-hearing brain (Qwen3-Omni through mlx-vlm)


def cursor_use(config: str, chosen: str) -> str:
    """The cursor use in force: "never" when the config file or Settings says never, whichever was changed last."""
    return "never" if "never" in (config, chosen) else config  # anything else in the file: validate() says so


def cursor_source(config: str, chosen: str) -> str:
    """Where a "never" comes from, in words ("" when cursor use is not never)."""
    return {(True, True): "the config file and Settings", (True, False): "the config file",
            (False, True): "Settings"}.get((config == "never", chosen == "never"), "")


def _cursor_use(settings: Settings, notes: list[str]) -> str:
    """Cursor use: "never" when the config file or Settings (prefs.json in the home) says never. Read here because
    every way of loading settings comes through load_settings, the benchmark's config-file-only load included: a
    choice that keeps his real cursor and keyboard out of it must not depend on how Wingman was started. A prefs.json
    that cannot be read counts as "never" (Prefs.load), and says so."""
    from wingman.prefs import Prefs

    prefs = Prefs.load(settings.home)
    if prefs.unreadable:
        notes.append(prefs.unreadable)
    settings.config_cursor = settings.cursor
    return cursor_use(settings.cursor, prefs.cursor)


def load_settings(path: Path | None = None) -> Settings:
    """Built-in defaults, overlaid with the TOML file at `path` (or the default path, if it exists)."""
    data: dict = {}
    explicit = path is not None
    path = path or DEFAULT_CONFIG_PATH
    if path.exists():
        data = tomllib.loads(path.read_text())
    elif explicit:
        raise FileNotFoundError(path)

    notes: list[str] = []
    raw_models = {name: dict(spec) for name, spec in BUILTIN_MODELS.items()}
    for name, spec in data.pop("models", {}).items():
        if spec.get("provider") in RETIRED_PROVIDERS:  # the profile is left out, the rest still loads
            notes.append(f"model profile {name!r} in {path} uses provider {spec.get('provider')!r}, which was "
                         "removed: it is left out")
            continue
        raw_models[name] = {**raw_models.get(name, {}), **spec}

    for old, new in RENAMED.items():  # it caps every hosted call now, not only a cloud Reactive model's
        if old in data:
            value = data.pop(old)
            data.setdefault(new, value)
            notes.append(f"{old} in {path} is now {new} (it caps every hosted model call, not only the Reactive "
                         f"model's): using {data[new]!r}")
    known = {f.name for f in fields(Settings)} - {"models", "load_notes", "config_cursor"}
    retired = sorted(RETIRED & set(data))
    for key in retired:  # settings of removed features: an older config file still loads
        data.pop(key)
    if retired:
        notes.append(f"{', '.join(retired)} in {path} no longer do anything (their features were removed): ignored")
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown settings in {path}: {', '.join(sorted(unknown))}")

    defaults = Settings()
    for attr in MODEL_SETTINGS:  # a role naming a model that is gone (a retired profile): the default instead
        name = data.get(attr)
        if name and name not in raw_models:
            notes.append(f"{attr} = {name!r} in {path} names a model that no longer exists: using "
                         f"{getattr(defaults, attr)!r}")
            data.pop(attr)
    from wingman.models import CLIENTS

    for name, spec in raw_models.items():  # continuing a reply needs a server that continues an assistant turn
        client = CLIENTS.get(spec.get("provider", "ollama"))
        if spec.get("live_continue") and client is not None and not client.continues_turn:
            spec["live_continue"] = ""
            notes.append(f"live_continue on model {name!r} is ignored: its server ({spec.get('provider')}) cannot "
                         "continue a reply it started, so it would make a second whole call and throw it away")
    settings = Settings(**{k: v for k, v in data.items()})
    settings.home = Path(settings.home).expanduser()
    settings.cursor = _cursor_use(settings, notes)
    settings.models = {name: ModelProfile(name=name, **spec) for name, spec in raw_models.items()}
    settings.load_notes = notes
    settings.validate()
    return settings
