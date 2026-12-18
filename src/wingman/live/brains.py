"""The live brain: any step-mode profile (Ollama, OpenAI-compatible, Anthropic) streaming through its client, token by
token, cancellable mid-sentence. Your speech reaches it as text, transcribed locally by Whisper (live/ears.py).
"""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import Iterator

from PIL import Image

from wingman.config import ModelProfile


class ClientBrain:
    """A step-mode model client used as a live brain. Its text is passed on as it streams in, so the session runs
    each action line the moment it is complete; a cancel closes the connection, so the model stops generating."""

    def __init__(self, client):
        self.client = client
        # Live mode wants several JSON lines per reply; a JSON-only mode (Ollama's "format": "json") allows one.
        client.profile = replace(client.profile, json_mode=False)
        self.profile = client.profile

    def stream(self, system: str, prompt: str, image: Image.Image | None, cancel: threading.Event, *,
               stable: str = "", temperature: float | None = None, max_tokens: int | None = None) -> Iterator[str]:
        """`stable`: the start of the prompt that rarely changes between passes, kept apart from the changing
        `prompt` so a server can reuse it. `temperature` and `max_tokens` override the profile's for this one
        generation (None: the profile's)."""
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


def make_brain(profile: ModelProfile) -> ClientBrain:
    from wingman.models import make_client

    return ClientBrain(make_client(profile))
