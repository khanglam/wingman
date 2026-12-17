"""Ears for brains that cannot hear: local speech-to-text with Whisper on the Apple GPU (MLX), fully offline.

Measured on an M3 Max: 5.2 s of speech -> 0.26 s with whisper-large-v3-turbo (~1.6 GB, downloaded once).
"""

from __future__ import annotations

import re
import threading

import numpy as np

# Whisper invents these from silence or noise.
HALLUCINATIONS = re.compile(r"^\W*(thank you\.?|thanks for watching!?|you|bye\.?|\.+)?\W*$", re.IGNORECASE)


class Ears:
    def __init__(self, model: str, log=print):
        self.model = model
        self.log = log
        self._ready = threading.Event()
        self._lock = threading.Lock()

    def load(self) -> None:
        """Load and warm up (first run downloads the model). Safe to call more than once."""
        with self._lock:
            if self._ready.is_set():
                return
            import mlx_whisper

            mlx_whisper.transcribe(np.zeros(16000, np.float32), path_or_hf_repo=self.model, language="en")
            self._ready.set()

    def load_in_background(self) -> None:
        threading.Thread(target=self.load, name="wingman-ears", daemon=True).start()

    def transcribe(self, audio: np.ndarray) -> str:
        import mlx_whisper

        self.load()
        with self._lock:
            text = mlx_whisper.transcribe(audio.astype(np.float32), path_or_hf_repo=self.model,
                                          language="en").get("text", "").strip()
        return "" if HALLUCINATIONS.match(text) else text
