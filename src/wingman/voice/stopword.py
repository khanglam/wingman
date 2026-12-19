"""The spoken word "stop": while a task runs, Apple's on-device recogniser listens for it (nothing leaves the Mac).
The microphone is open only between begin() and end()."""

from __future__ import annotations

import re
import threading
import time

from wingman.voice.dictation import LiveWords
from wingman.voice.ptt import SAMPLE_RATE

STOP = re.compile(r"\bstop\b[\s.!,]*$", re.I)
RENEW_S = 50  # the recogniser ends a request after about a minute; start a new one before that


class StopWord:
    def __init__(self, on_stop, busy=lambda: False) -> None:
        self.on_stop, self.busy = on_stop, busy  # busy: the talk key is held, so his words are a request
        self.words = LiveWords(self._heard, log=lambda text: None)
        self.stream = None
        self.lock = threading.Lock()

    def begin(self) -> None:
        with self.lock:
            if self.stream is not None:
                return
            import sounddevice as sd

            self.words.start()
            self.started = time.time()
            self.stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                                         blocksize=int(SAMPLE_RATE * 0.05), callback=self._block)
            self.stream.start()

    def end(self) -> None:
        with self.lock:
            stream, self.stream = self.stream, None
        if stream is not None:
            stream.stop()
            stream.close()
            self.words.finish()

    def _block(self, indata, frames, t, status) -> None:
        if time.time() - self.started > RENEW_S:
            self.started = time.time()
            self.words.start()
        self.words.feed(indata[:, 0].copy())

    def _heard(self, kind: str, text: str) -> None:
        if kind == "words" and STOP.search(text) and not self.busy():
            self.started = time.time()
            self.words.start()
            self.on_stop()
