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

PROVIDERS = ("ollama", "openai", "anthropic", "openrouter", "ollama-cloud", "mlx-omni")
# Cloud providers whose API keys Settings keeps in the Keychain (wingman.secrets), by the environment variable a
# profile names: a key saved in Settings works for a profile in any role, not just the advisor.
KEY_PROVIDERS = {"ANTHROPIC_API_KEY": "anthropic", "OPENAI_API_KEY": "openai", "OPENROUTER_API_KEY": "openrouter",
                 "OLLAMA_API_KEY": "ollama-cloud"}
ADVISOR_WHEN = ("auto", "ask", "never")
ADVISOR_VIEW = ("screen", "window")
SPEEDS = {"deliberate": 1.0, "balanced": 0.5, "fast": 0.2}
CONFIRM_MODES = ("risky", "all", "never")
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
                "mlx-omni": "",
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
        if self.provider == "mlx-omni":
            return True
        if urlsplit(self.base_url).hostname not in LOCAL_HOSTS:
            return False
        return not (self.provider == "ollama" and is_cloud_tag(self.model))

    def api_key(self) -> str | None:
        """The key from the environment variable, else the one saved in Settings (the Keychain)."""
        if not self.api_key_env and self.key_provider is None:
            return None
        key = os.environ.get(self.api_key_env) if self.api_key_env else None
        if not key and self.key_provider is not None:
            from wingman import secrets

            key = secrets.get(self.key_provider)
        if not key:
            where = f"the {self.api_key_env} environment variable or " if self.api_key_env else ""
            raise RuntimeError(f"model profile {self.name!r} needs an API key: {where}a key saved in Settings")
        return key


# Only brains that proved good enough to be worth picking (see docs/experiments.md). Others can be added in
# ~/.config/wingman/config.toml (any Ollama / OpenAI-compatible / Anthropic model, or provider "mlx-omni").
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
    "qwen3-vl-fast": {"provider": "ollama", "model": "qwen3-vl:30b-a3b-instruct-q4_K_M", "vision": True,
                      "coord_scale": 1000},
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
    # Before the first program of a routine task (no saved skill), the step brain does the first actions itself
    # and Wingman records what each one changed; the coder is told what was observed.
    scout: bool = True
    scout_actions: int = 2
    scout_seconds: float = 30.0
    triage_model: str = ""              # steps or routine? one short call per request; empty = the reactive model
    # The triage call is made only when the request hints at something other than steps (a timed task, a watch, a
    # question, a follow-up) or the brain asks for a routine; otherwise the task is stepped with no call first.
    triage_always: bool = False
    verify_model: str = ""              # is it really done? empty = the deliberate model
    # Output caps for the short judgment calls, so a thinking profile cannot think for minutes on a yes/no.
    verify_max_tokens: int = 4000       # is it really done?
    deliberate_max_tokens: int = 4000   # advice when stuck, skill names, lessons
    triage_max_tokens: int = 1000       # steps, routine or watch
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
    practice_confirm_runs: int = 2      # `wingman practice` runs each version this many times per round
    practice_margin: float = 0.0        # `wingman practice` keeps a new version only if it scores more than this
                                        # above the old one
    score_from_screen: bool = False     # practice: when a routine reports no score, the verifier may read one
                                        # number off the final screen (never one that is not shown there)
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
    screenshot_width: int = 1280        # screenshots in the terminal live mode
    # Read by nothing since run/chat moved onto the live engine; accepted so older config files still load.
    max_steps: int = 40
    speed: str = "balanced"
    history_steps: int = 8
    max_elements: int = 150             # elements read from an app
    step_max_controls: int = 120        # a step's prompt: controls inside the page/window, in reading order
    step_max_text: int = 40             # ... lines of static text, each shortened to step_text_chars
    step_text_chars: int = 60
    answer_max_text: int = 100          # for a question, lines of static text shown, each up to answer_text_chars
    answer_text_chars: int = 80         # (about 2,000 tokens at most; the page's text is the point)
    learn: bool = True
    keep_runs: int = 50                 # run logs kept under <home>/runs, one folder per task (0 = none)
    speak: bool = False                 # say short replies aloud: questions, "done", "I'm stuck", watcher alerts
    ui: str = "popover"                 # `wingman live`: "popover" (menu-bar item, task timeline) or "pill"
    marker: bool = True                 # popover: the small marker that shows where Wingman is working
    # The advisor: a much stronger cloud model, asked only when the local models are stuck, and for writing a
    # routine's first program (advisor.py). Settings (prefs.json) wins over these; its key is in the Keychain.
    advisor_model: str = ""             # "provider:model" or a bare provider id (its default model); "" = none
    advisor_when: str = "auto"          # "auto" (when stuck) | "ask" (ask before the first call of a task) | "never"
    advisor_view: str = "screen"        # what its screenshots show: "screen" (the whole main display) | "window"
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
    home: Path = DEFAULT_HOME
    voice_model: str = "mlx-community/whisper-large-v3-turbo"
    models: dict[str, ModelProfile] = field(default_factory=dict)

    @property
    def settle_seconds(self) -> float:
        return SPEEDS[self.speed]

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
        if self.speed not in SPEEDS:
            raise ValueError(f"speed must be one of {list(SPEEDS)}, got {self.speed!r}")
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
        if self.ui not in ("popover", "pill"):
            raise ValueError(f"ui must be popover or pill, got {self.ui!r}")
        self.profile()
        for role in ROLES:
            self.role_profile(role)
        self.deep_coder_profile()


def load_settings(path: Path | None = None) -> Settings:
    """Built-in defaults, overlaid with the TOML file at `path` (or the default path, if it exists)."""
    data: dict = {}
    explicit = path is not None
    path = path or DEFAULT_CONFIG_PATH
    if path.exists():
        data = tomllib.loads(path.read_text())
    elif explicit:
        raise FileNotFoundError(path)

    raw_models = {name: dict(spec) for name, spec in BUILTIN_MODELS.items()}
    for name, spec in data.pop("models", {}).items():
        raw_models[name] = {**raw_models.get(name, {}), **spec}

    known = {f.name for f in fields(Settings)} - {"models"}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown settings in {path}: {', '.join(sorted(unknown))}")

    settings = Settings(**{k: v for k, v in data.items()})
    settings.home = Path(settings.home).expanduser()
    settings.models = {name: ModelProfile(name=name, **spec) for name, spec in raw_models.items()}
    settings.validate()
    return settings
