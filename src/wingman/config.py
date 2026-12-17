"""Settings and model profiles.

Built-in defaults are merged with an optional TOML file, so a user file only needs the keys it changes.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

DEFAULT_CONFIG_PATH = Path(os.environ.get("WINGMAN_CONFIG", "~/.config/wingman/config.toml")).expanduser()
DEFAULT_HOME = Path(os.environ.get("WINGMAN_HOME", "~/.wingman")).expanduser()

PROVIDERS = ("ollama", "openai", "anthropic", "mlx-omni")
SPEEDS = {"deliberate": 1.0, "balanced": 0.5, "fast": 0.2}
CONFIRM_MODES = ("risky", "all", "never")


@dataclass
class ModelProfile:
    name: str
    provider: str
    model: str
    base_url: str = ""
    api_key_env: str | None = None
    vision: bool = True
    max_tokens: int = 600
    temperature: float = 0.0
    timeout: float = 180.0
    json_mode: bool = True
    num_ctx: int = 16384
    think: bool | None = None
    coord_scale: int = 0  # 0 = the model gives screenshot pixels; 1000 = a 0-1000 grid (Qwen-VL models)

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ValueError(f"model profile {self.name!r}: provider must be one of {PROVIDERS}, got {self.provider!r}")
        if not self.base_url:
            self.base_url = {
                "ollama": "http://localhost:11434",
                "openai": "https://api.openai.com/v1",
                "anthropic": "https://api.anthropic.com",
                "mlx-omni": "",
            }[self.provider]

    def api_key(self) -> str | None:
        if not self.api_key_env:
            return None
        key = os.environ.get(self.api_key_env)
        if not key:
            raise RuntimeError(f"model profile {self.name!r} needs the {self.api_key_env} environment variable")
        return key


BUILTIN_MODELS: dict[str, dict] = {
    "omni": {"provider": "mlx-omni", "model": "mlx-community/Qwen3-Omni-30B-A3B-Instruct-4bit", "vision": True,
             "max_tokens": 256},
    "qwen3-vl": {"provider": "ollama", "model": "qwen3-vl:32b-instruct-q4_K_M", "vision": True, "coord_scale": 1000},
    "gemma3": {"provider": "ollama", "model": "gemma3:12b", "vision": True},
    "qwen-vl": {"provider": "ollama", "model": "qwen2.5vl:7b", "vision": True},
    "qwen3-text": {"provider": "ollama", "model": "qwen3:8b", "vision": False, "think": False},
    "lmstudio": {"provider": "openai", "base_url": "http://localhost:1234/v1", "model": "local-model", "vision": True},
    "claude": {"provider": "anthropic", "model": "claude-sonnet-5-5", "api_key_env": "ANTHROPIC_API_KEY", "vision": True},
}


@dataclass
class Settings:
    default_model: str = "gemma3"
    live_model: str = "omni"
    live_fps: float = 4.0
    live_screenshot_width: int = 768  # 1.2 s to first action vs 2.0 s at 1280 (measured, M3 Max)
    live_max_batch: int = 3
    live_max_steps: int = 30
    max_steps: int = 40
    speed: str = "balanced"
    confirm: str = "risky"
    screenshot_width: int = 1280
    history_steps: int = 8
    max_elements: int = 150
    learn: bool = True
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

    def validate(self) -> None:
        if self.speed not in SPEEDS:
            raise ValueError(f"speed must be one of {list(SPEEDS)}, got {self.speed!r}")
        if self.confirm not in CONFIRM_MODES:
            raise ValueError(f"confirm must be one of {CONFIRM_MODES}, got {self.confirm!r}")
        self.profile()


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
