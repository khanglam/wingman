"""Push to talk: the microphone is open only while you hold the talk key (right Option) or the panel's mic button.

press   -> on_start()  (interrupts spoken output)
release -> on_end(audio)  (the request; ignored if shorter than MIN_HOLD_S)

words (dictation.LiveWords, optional) gets start() on press, every block as it is recorded, and finish() on release.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

SAMPLE_RATE = 16000
MIN_HOLD_S = 0.3
MAX_HOLD_S = 60.0


class PushToTalk:
    def __init__(self, on_start: Callable[[], None], on_end: Callable[[np.ndarray], None],
                 on_level: Callable[[float], None] | None = None, open_stream=None, words=None,
                 on_cancel: Callable[[], None] | None = None, on_error=None):
        self.on_error = on_error
        self._session = threading.RLock()
        self.on_cancel = on_cancel
        self.on_start, self.on_end = on_start, on_end
        self.words = words
        self.on_level = on_level or (lambda level: None)
        self._open_stream = open_stream or _sounddevice_stream
        self._lock = threading.Lock()
        self._blocks: list[np.ndarray] = []
        self._device = threading.Lock()
        self._take = None
        self._capturing = None
        self._held_since: float | None = None

    @property
    def holding(self) -> bool:
        return self._held_since is not None

    def press(self) -> None:
        with self._session:
            if self.holding:
                return
            self.on_start()
            with self._lock:
                self._blocks = []
                self._held_since = time.monotonic()
                take = self._take = threading.Event()
            self._timer = threading.Timer(MAX_HOLD_S, self._limit, args=(take,))
            self._timer.daemon = True
            self._timer.start()
            threading.Thread(target=self._capture, args=(take,), daemon=True).start()

    @property
    def capturing(self):
        return self._take is not None and self._take is self._capturing

    def _capture(self, take):
        """Serialize Core Audio sessions without holding the UI or the release lock."""
        try:
            with self._device:
                if take.is_set():
                    return
                stream = None
                try:
                    if self.words is not None:
                        self.words.start()
                    if not take.is_set():
                        self._capturing = take
                        stream = self._open_stream(lambda block: self._on_block(block, take))
                        take.wait()
                finally:
                    self._capturing = None
                    try:
                        if stream is not None:
                            try:
                                stream.stop()
                            finally:
                                stream.close()
                    finally:
                        if self.words is not None:
                            self.words.finish()
        except Exception as error:
            with self._session:
                if self._take is take:
                    self.release(cancel=True)
                    if self.on_error:
                        self.on_error(str(error))
                    else:
                        raise

    def release(self, *, cancel=False) -> None:
        with self._session:
            with self._lock:
                if not self.holding:
                    return
                held = time.monotonic() - self._held_since
                self._held_since = None
                self._take.set()
                self._take = None
                blocks, self._blocks = self._blocks, []
            self._timer.cancel()
            self.on_level(0.0)
            if not cancel and held >= MIN_HOLD_S and sum(map(len, blocks)) >= MIN_HOLD_S * SAMPLE_RATE:
                self.on_end(np.concatenate(blocks))
            elif self.on_cancel:
                self.on_cancel()

    def _on_block(self, block: np.ndarray, take=None) -> None:
        with self._lock:
            if self._held_since is None or (take is not None and take is not self._take):
                return
            self._blocks.append(block)
        if self.words is not None:
            self.words.feed(block)
        self.on_level(min(1.0, float(np.sqrt(np.mean(block ** 2))) * 12))

    def _limit(self, take) -> None:
        with self._session:
            if self._take is take:
                self.release()


def _sounddevice_stream(on_block):
    import sounddevice as sd

    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=int(SAMPLE_RATE * 0.03),
                            callback=lambda indata, frames, t, status: on_block(indata[:, 0].copy()))
    try:
        stream.start()
    except Exception:
        stream.close()
        raise
    return stream
