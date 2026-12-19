"""Ears for brains that cannot hear: local speech-to-text with Whisper on the Apple GPU (MLX), fully offline.

Measured on an M3 Max: 5.2 s of speech -> 0.26 s with whisper-large-v3-turbo (~1.6 GB, downloaded once).

Once the model is in the Hugging Face cache it is loaded from there by path, with HF_HUB_OFFLINE set for the load:
mlx_whisper otherwise asks huggingface.co for the repo's latest revision at every start. Only a model that is not
cached yet is downloaded (the first start).
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import numpy as np

# Whisper invents these from silence or noise.
HALLUCINATIONS = re.compile(r"^\W*(thank you\.?|thanks for watching!?|you|bye\.?|\.+)?\W*$", re.IGNORECASE)


def hf_cache_dir() -> Path:
    """Where the Hugging Face hub keeps models (HF_HUB_CACHE, else HF_HOME/hub, else ~/.cache/huggingface/hub)."""
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"]).expanduser()
    home = os.environ.get("HF_HOME") or os.path.join(os.environ.get("XDG_CACHE_HOME") or "~/.cache", "huggingface")
    return Path(home).expanduser() / "hub"


def whisper_cache(model: str, cache: Path | None = None) -> Path | None:
    """The cached snapshot folder of `model` (a repo id; a local folder is itself), or None when it is not cached.
    Read from the disk only: nothing is asked of huggingface.co."""
    if Path(model).expanduser().is_dir():
        return Path(model).expanduser()
    repo = (cache or hf_cache_dir()) / ("models--" + model.replace("/", "--"))
    try:
        revision = (repo / "refs" / "main").read_text().strip()
    except OSError:
        return None
    snapshot = repo / "snapshots" / revision
    has_weights = any(snapshot.glob("*.safetensors")) or any(snapshot.glob("*.npz"))
    return snapshot if (snapshot / "config.json").exists() and has_weights else None


class Ears:
    def __init__(self, model: str, log=print, cache: Path | None = None):
        self.repo = model
        self.model = model  # what mlx_whisper is given: the cached folder once known, else the repo id
        self.log = log
        self.cache = cache
        self.source = ""  # where the model was loaded from, for the log and doctor
        self._ready = threading.Event()
        self._lock = threading.Lock()

    def load(self) -> None:
        """Load and warm up (first run downloads the model). Safe to call more than once."""
        with self._lock:
            if self._ready.is_set():
                return
            import mlx_whisper

            cached = whisper_cache(self.repo, self.cache)
            if cached is not None:
                self.model, self.source = str(cached), f"the Hugging Face cache ({cached}), offline"
                with _offline():
                    mlx_whisper.transcribe(np.zeros(16000, np.float32), path_or_hf_repo=self.model, language="en")
            else:
                self.source = f"huggingface.co ({self.repo}, downloaded once)"
                mlx_whisper.transcribe(np.zeros(16000, np.float32), path_or_hf_repo=self.model, language="en")
            self._ready.set()
            self.log(f"🎙  voice model loaded from {self.source}")

    def load_in_background(self) -> None:
        threading.Thread(target=self.load, name="wingman-ears", daemon=True).start()

    def transcribe(self, audio: np.ndarray, names: list[str] | None = None) -> str:
        """names: words he is likely to say (his task names), so "Wickvale" is not heard as "Veil"."""
        import mlx_whisper

        self.load()
        prompt = ("Names: " + ", ".join(names) + ".") if names else None
        with self._lock:
            text = mlx_whisper.transcribe(audio.astype(np.float32), path_or_hf_repo=self.model, language="en",
                                          initial_prompt=prompt).get("text", "").strip()
        return "" if HALLUCINATIONS.match(text) else text


class _offline:
    """HF_HUB_OFFLINE=1 for the time of a load from the cache (put back afterwards)."""

    def __enter__(self):
        self.before = os.environ.get("HF_HUB_OFFLINE")
        os.environ["HF_HUB_OFFLINE"] = "1"

    def __exit__(self, *exc):
        if self.before is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = self.before
