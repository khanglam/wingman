"""Live brains: models that stream their answer token by token and can be cancelled mid-sentence.

- OmniMLXBrain: Qwen3-Omni (or another audio+vision model) running locally on the Apple GPU through mlx-vlm.
  It hears your voice directly; no transcription step.
- ClientBrain:  wraps any step-mode profile (Ollama, OpenAI-compatible, Anthropic), streaming through its client.
  It cannot hear audio; the session gives it your speech as text, transcribed locally by Whisper (live/ears.py).
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from typing import Iterator, Protocol

import numpy as np
from PIL import Image

from wingman.config import ModelProfile


class LiveBrain(Protocol):
    profile: ModelProfile
    hears_audio: bool

    def stream(self, system: str, prompt: str, image: Image.Image | None, audio: np.ndarray | None,
               cancel: threading.Event, *, stable: str = "", temperature: float | None = None,
               max_tokens: int | None = None) -> Iterator[str]:
        """`stable`: the start of the prompt that rarely changes between passes, kept apart from the changing
        `prompt` so a server can reuse it; empty if the caller does not split the prompt. `temperature` and
        `max_tokens` override the profile's for this one generation (None: the profile's)."""
        ...


class OmniMLXBrain:
    hears_audio = True

    def __init__(self, profile: ModelProfile, log=print):
        self.profile = profile
        self.log = log
        self._model = None
        self._processor = None
        self._lock = threading.Lock()

    def load(self) -> None:
        if self._model is not None:
            return
        from mlx_vlm import load

        started = time.monotonic()
        self.log(f"🧠 loading {self.profile.model} ...")
        self._model, self._processor = load(self.profile.model)
        if hasattr(self._model, "disable_talker"):
            self._model.disable_talker()  # we only need text out; the speech generator costs memory and time
        self.log(f"🧠 ready in {time.monotonic() - started:.0f}s")

    def stream(self, system: str, prompt: str, image: Image.Image | None, audio: np.ndarray | None,
               cancel: threading.Event, *, stable: str = "", temperature: float | None = None,
               max_tokens: int | None = None) -> Iterator[str]:
        from mlx_vlm import apply_chat_template, stream_generate

        self.load()
        prompt = f"{stable}\n\n{prompt}" if stable else prompt  # mlx-vlm keeps no prefix cache across calls
        images = [image] if image is not None else None
        audios = [audio] if audio is not None else None
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        formatted = apply_chat_template(self._processor, self._model.config, messages,
                                        num_images=len(images or []), num_audios=len(audios or []))
        with self._lock:  # one generation at a time on the GPU
            for result in stream_generate(self._model, self._processor, formatted, image=images, audio=audios,
                                          max_tokens=max_tokens or self.profile.max_tokens,
                                          temperature=self.profile.temperature if temperature is None else temperature):
                if cancel.is_set():
                    return
                if result.text:
                    yield result.text


class ClientBrain:
    """A step-mode model client used as a live brain. Its text is passed on as it streams in, so the session runs
    each action line the moment it is complete; a cancel closes the connection, so the model stops generating."""

    hears_audio = False

    def __init__(self, client):
        self.client = client
        # Live mode wants several JSON lines per reply; a JSON-only mode (Ollama's "format": "json") allows one.
        client.profile = replace(client.profile, json_mode=False)
        self.profile = client.profile

    def stream(self, system, prompt, image, audio, cancel, *, stable: str = "", temperature: float | None = None,
               max_tokens: int | None = None) -> Iterator[str]:
        from wingman.perception import to_jpeg

        image_jpeg = to_jpeg(image) if image is not None else None
        # Only the overrides actually given are passed on, so simpler clients (and test fakes) keep working.
        extra = {k: v for k, v in (("temperature", temperature), ("max_tokens", max_tokens)) if v is not None}
        stream = getattr(self.client, "stream", None)
        if stream is not None:
            yield from stream(system, prompt, image_jpeg, cancel, **({"stable": stable} if stable else {}), **extra)
            return
        if stable:
            prompt = f"{stable}\n\n{prompt}"
        text = self.client.complete(system, prompt, image_jpeg, **extra)  # a client that cannot stream
        if not cancel.is_set():
            yield text


def make_brain(profile: ModelProfile, log=print) -> LiveBrain:
    if profile.provider == "mlx-omni":
        return OmniMLXBrain(profile, log)
    from wingman.models import make_client

    return ClientBrain(make_client(profile))
