"""Optional voice input: listens on the mic, cuts utterances on silence, transcribes them locally with Whisper
(MLX, on the Apple GPU) and hands the text to a callback. Install with: uv sync --extra voice

Saying "stop" kills a run and "pause" pauses it; anything else becomes a goal (when idle) or a new instruction
(while a run is going).
"""

from __future__ import annotations

import queue
import re
import subprocess
import threading
import time

SAMPLE_RATE = 16000
BLOCK_S = 0.05
SILENCE_END_S = 0.8
MIN_SPEECH_S = 0.4
MAX_UTTERANCE_S = 30.0
STOP_WORDS = re.compile(r"^\W*(wingman[\s,]+)?(stop|cancel|abort)\W*$", re.IGNORECASE)
PAUSE_WORDS = re.compile(r"^\W*(wingman[\s,]+)?(pause|hold on|wait)\W*$", re.IGNORECASE)
NOISE = re.compile(r"^\W*(thank you\.?|thanks for watching!?|you)?\W*$", re.IGNORECASE)  # common Whisper hallucinations


class VoiceListener:
    def __init__(self, on_text, on_stop, on_pause, model: str, log=print, threshold: float | None = None):
        self.on_text, self.on_stop, self.on_pause = on_text, on_stop, on_pause
        self.model = model
        self.log = log
        self.threshold = threshold
        self._audio: queue.Queue = queue.Queue()
        self._running = threading.Event()

    def start(self) -> None:
        try:
            import mlx_whisper  # noqa: F401
            import numpy  # noqa: F401
            import sounddevice  # noqa: F401
        except ImportError as e:
            raise RuntimeError("voice needs the optional extras: uv sync --extra voice") from e
        self._running.set()
        threading.Thread(target=self._capture, name="wingman-mic", daemon=True).start()
        threading.Thread(target=self._segment, name="wingman-vad", daemon=True).start()

    def stop(self) -> None:
        self._running.clear()

    def _capture(self) -> None:
        import sounddevice as sd

        def cb(indata, frames, t, status):
            self._audio.put(indata[:, 0].copy())

        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                            blocksize=int(SAMPLE_RATE * BLOCK_S), callback=cb):
            while self._running.is_set():
                time.sleep(0.1)

    def _segment(self) -> None:
        import numpy as np

        threshold = self.threshold or self._calibrate()
        self.log(f"🎙  listening (say \"stop\" to stop a run)")
        speech: list = []
        silent_for = 0.0
        while self._running.is_set():
            block = self._audio.get()
            loud = float(np.sqrt(np.mean(block**2))) > threshold
            if loud:
                speech.append(block)
                silent_for = 0.0
            elif speech:
                speech.append(block)
                silent_for += BLOCK_S
            dur = len(speech) * BLOCK_S
            if speech and (silent_for >= SILENCE_END_S or dur >= MAX_UTTERANCE_S):
                if dur - silent_for >= MIN_SPEECH_S:
                    self._transcribe(np.concatenate(speech))
                speech, silent_for = [], 0.0

    def _calibrate(self) -> float:
        import numpy as np

        blocks = [self._audio.get() for _ in range(int(1.0 / BLOCK_S))]
        noise = float(np.sqrt(np.mean(np.concatenate(blocks) ** 2)))
        return max(noise * 3.0, 0.01)

    def _transcribe(self, audio) -> None:
        import mlx_whisper

        text = mlx_whisper.transcribe(audio, path_or_hf_repo=self.model, language="en").get("text", "").strip()
        if not text or NOISE.match(text):
            return
        if STOP_WORDS.match(text):
            self.on_stop()
        elif PAUSE_WORDS.match(text):
            self.on_pause()
        else:
            self.on_text(text)


def say(text: str) -> None:
    subprocess.Popen(["say", text[:300]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
