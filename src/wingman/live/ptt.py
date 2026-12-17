"""Push to talk: the microphone is open only while you hold the talk key (right Option) or the panel's mic button.

press   -> session.on_speech_start()  (interrupts whatever Wingman is doing)
holding -> session.on_speech_partial(audio so far), every second (lets it open the right app early)
release -> session.on_speech_end(audio)  (the request; ignored if shorter than MIN_HOLD_S)

words (dictation.LiveWords, optional) gets start() on press, every block as it is recorded, and finish() on release.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

SAMPLE_RATE = 16000
MIN_HOLD_S = 0.3
PARTIAL_EVERY_S = 1.0
MAX_HOLD_S = 60.0


class PushToTalk:
    def __init__(self, on_start: Callable[[], None], on_partial: Callable[[np.ndarray], None],
                 on_end: Callable[[np.ndarray], None], on_level: Callable[[float], None] | None = None,
                 open_stream=None, words=None):
        self.on_start, self.on_partial, self.on_end = on_start, on_partial, on_end
        self.words = words
        self.on_level = on_level or (lambda level: None)
        self._open_stream = open_stream or _sounddevice_stream
        self._lock = threading.Lock()
        self._blocks: list[np.ndarray] = []
        self._stream = None
        self._held_since: float | None = None
        self._partial_thread: threading.Thread | None = None

    @property
    def holding(self) -> bool:
        return self._held_since is not None

    def press(self) -> None:
        with self._lock:
            if self._held_since is not None:
                return
            self._blocks = []
            self._held_since = time.monotonic()
            if self.words is not None:
                self.words.start()
            self._stream = self._open_stream(self._on_block)
        self.on_start()
        self._partial_thread = threading.Thread(target=self._partials, name="wingman-ptt", daemon=True)
        self._partial_thread.start()

    def release(self) -> None:
        with self._lock:
            if self._held_since is None:
                return
            held = time.monotonic() - self._held_since
            self._held_since = None
            stream, self._stream = self._stream, None
            audio = np.concatenate(self._blocks) if self._blocks else np.zeros(0, np.float32)
        if stream is not None:
            stream.stop()
            stream.close()
        if self.words is not None:
            self.words.finish()
        self.on_level(0.0)
        if held >= MIN_HOLD_S and len(audio) >= int(MIN_HOLD_S * SAMPLE_RATE):
            self.on_end(audio)

    def _on_block(self, block: np.ndarray) -> None:
        with self._lock:
            if self._held_since is None:
                return
            self._blocks.append(block)
        if self.words is not None:
            self.words.feed(block)
        self.on_level(min(1.0, float(np.sqrt(np.mean(block ** 2))) * 12))

    def _partials(self) -> None:
        sent = 0
        while True:
            time.sleep(0.1)
            with self._lock:
                if self._held_since is None:
                    return
                held = time.monotonic() - self._held_since
                if held >= MAX_HOLD_S:
                    break
                n = len(self._blocks)
                audio = np.concatenate(self._blocks) if self._blocks and held - sent >= PARTIAL_EVERY_S else None
            if audio is not None and n:
                sent = held
                self.on_partial(audio)
        self.release()


def _sounddevice_stream(on_block):
    try:
        import sounddevice as sd
    except ImportError as e:
        raise RuntimeError("the microphone needs: uv sync --extra local-omni") from e
    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=int(SAMPLE_RATE * 0.03),
                            callback=lambda indata, frames, t, status: on_block(indata[:, 0].copy()))
    stream.start()
    return stream
