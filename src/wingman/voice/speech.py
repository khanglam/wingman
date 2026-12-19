"""Local speech synthesis and interruptible playback. No reply text goes to a voice service."""

import queue
import re
import subprocess
import threading
import time
from pathlib import Path

VOICES = {"af_heart": "Heart · US", "af_bella": "Bella · US", "am_michael": "Michael · US",
          "am_fenrir": "Fenrir · US", "bf_emma": "Emma · UK"}
DEFAULT = "af_heart"
PREVIEW = "Hey, I'm Wingman. I found a faster way to do that. Want me to show you?"


def available(folder: Path) -> bool:
    return all((folder / name).is_file() for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"))


def phrases(text):
    """Keep a short first phrase and synthesize the rest while it plays."""
    for part in re.split(r"(?<=[.!?])\s+|\n+", text[:600].strip()):
        while len(part) > 135:
            cut = part.rfind(" ", 50, 135)
            cut = cut if cut > 0 else 135
            yield part[:cut]
            part = part[cut:].lstrip()
        if part:
            yield part


def load(folder):
    import onnxruntime as rt
    from kokoro_onnx import Kokoro

    options = rt.SessionOptions()
    options.intra_op_num_threads = 8
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    session = rt.InferenceSession(str(folder / "kokoro-v1.0.onnx"), options, providers=["CPUExecutionProvider"])
    return Kokoro.from_session(session, str(folder / "voices-v1.0.bin"))


def output(rate):
    import sounddevice as sd

    return sd.OutputStream(samplerate=rate, channels=1, dtype="float32", latency="low")


class Speaker:
    def __init__(self, folder, notify, *, stream=output, loader=load):
        self.folder, self.notify = folder, notify
        self.stream, self.loader = stream, loader
        self.engine = None
        self.synthesis = threading.Lock()
        self.cancel = threading.Event()
        self.system = None

    def stop(self):
        self.cancel.set()
        if self.system is not None and self.system.poll() is None:
            self.system.terminate()
        self.system = None

    def _engine(self):
        if self.engine is None:
            self.engine = self.loader(self.folder)
        return self.engine

    def prepare(self):
        def warm():
            try:
                with self.synthesis:
                    self._engine()
            except Exception:
                self.notify("voice_status", text="Local voice unavailable. Check the voice installation.")

        threading.Thread(target=warm, daemon=True).start()

    def speak(self, text, voice):
        self.stop()
        if not text.strip():
            return
        if voice not in VOICES or not available(self.folder):
            self.system = subprocess.Popen(["say", "--", text[:600]])
            return
        cancel = self.cancel = threading.Event()
        chunks = queue.Queue()
        started = time.monotonic()

        def synthesize():
            try:
                for phrase in phrases(text):
                    with self.synthesis:
                        if cancel.is_set():
                            break
                        samples, rate = self._engine().create(
                            phrase, voice=voice, speed=1.05, lang="en-gb" if voice.startswith("b") else "en-us")
                    if not cancel.is_set():
                        chunks.put((samples, rate))
            except Exception:
                if not cancel.is_set():
                    self.notify("voice_status", text="Voice generation failed. Select Mac system voice in Settings.")
            finally:
                chunks.put(None)

        def play():
            stream = None
            first = True
            try:
                while not cancel.is_set():
                    chunk = chunks.get()
                    if chunk is None or cancel.is_set():
                        break
                    samples, rate = chunk
                    if stream is None:
                        stream = self.stream(rate)
                        stream.start()
                    step = rate // 50
                    for pos in range(0, len(samples), step):
                        if cancel.is_set():
                            return
                        stream.write(samples[pos:pos + step])
                        if first:
                            first = False
                            self.notify("speech_latency", first_audio_ms=round((time.monotonic() - started) * 1000))
            except Exception:
                if not cancel.is_set():
                    cancel.set()
                    self.notify("voice_status", text="Couldn’t play audio. Check your Mac’s sound output.")
            finally:
                if stream is not None:
                    try:
                        stream.abort() if cancel.is_set() else stream.stop()
                    finally:
                        stream.close()

        threading.Thread(target=synthesize, daemon=True).start()
        threading.Thread(target=play, daemon=True).start()
