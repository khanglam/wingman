"""The words in the ask box while you speak: what it shows (Dictation, no AppKit) and where the words come from
(LiveWords: Apple's on-device recogniser, fed the push-to-talk audio as it is recorded).

    press    ──► listening  "Listening…"
    words    ──► partial    the words so far; those the recogniser just changed are drawn lighter
    release  ──► released   the last words stay while Whisper makes the final transcript
    heard    ──► final      Whisper's transcript replaces them; taken as the request, the box clears

The live words are for reading along only. The request is Whisper's transcript: on recorded test phrases Apple's
recogniser wrote "opened" for "open" and "side" for "site" (docs/experiments.md,
"words while you speak").
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable

import numpy as np

HOLD_S = 3.0  # released or final words stay at most this long when nothing takes them (a short hold, "stop")


@dataclass
class Dictation:
    state: str = "idle"  # idle | listening | partial | released | final
    text: str = ""
    settled: int = 0     # leading characters the last update left as they were (drawn firm, the rest lighter)
    at: float = 0.0      # when the state last changed

    def listen(self, at: float) -> None:
        self.state, self.text, self.settled, self.at = "listening", "", 0, at

    def words(self, text: str, at: float) -> bool:
        """The recogniser's newest guess at everything said so far. False if it changes nothing on screen."""
        text = " ".join(text.split())
        if self.state not in ("listening", "partial", "released") or text == self.text:
            return False
        self.settled = settled_prefix(self.text, text)
        self.text = text
        if self.state == "listening":
            self.state, self.at = "partial", at
        return True

    def release(self, at: float) -> None:
        if self.state in ("listening", "partial"):
            self.state, self.at = "released", at

    def final(self, text: str, at: float) -> None:
        """The transcript the request is made of ("" when nothing was caught: the box clears)."""
        text = " ".join(text.split())
        if not text:
            self.clear()
            return
        self.state, self.text, self.settled, self.at = "final", text, len(text), at

    def clear(self) -> None:
        self.state, self.text, self.settled = "idle", "", 0

    def visible(self, now: float) -> bool:
        if self.state in ("released", "final"):
            return now - self.at <= HOLD_S
        return self.state != "idle"


def settled_prefix(old: str, new: str) -> int:
    """How many leading characters of `new` are whole words `old` had in the same places."""
    end = 0
    for a, b in zip(old.split(" "), new.split(" ")):
        if a != b:
            break
        end += len(b) + 1
    return min(end, len(new))


class LiveWords:
    """Streams the words you are saying: Apple's on-device SFSpeechRecognizer with partial results, fed the push-to-
    talk audio (16 kHz mono float32) block by block. on_change(kind, text) gets "listen", "words" (everything heard
    so far, refined as it goes) and "release", from the push-to-talk and recogniser threads. Without the recogniser
    (another locale, no on-device model) only "listen" and "release" come, and the box shows "Listening…"."""

    def __init__(self, on_change: Callable[[str, str], None], log: Callable[[str], None] = print,
                 locale: str = "en-US"):
        self.on_change, self.log, self.locale = on_change, log, locale
        self._lock = threading.Lock()
        self._recogniser = None
        self._format = None
        self._request = None
        self._task = None
        self._take = 0
        self._broken = False

    def prepare(self) -> None:
        """Load the recogniser and wake its model with a moment of silence, so the first hold is not the slow one
        (a cold first result took 2.6 s instead of 0.8 s)."""
        with self._lock:
            if self._recogniser is not None:
                return
            request, _task = self._open(-1)  # take -1: its results go nowhere
        if request is None:
            return
        self._append(request, np.zeros(8000, np.float32))
        request.endAudio()

    def prepare_in_background(self) -> None:
        threading.Thread(target=self.prepare, name="wingman-words", daemon=True).start()

    def start(self) -> None:
        self.on_change("listen", "")
        with self._lock:
            self._take += 1
            if self._task is not None:
                self._task.cancel()
            self._request, self._task = self._open(self._take)

    def feed(self, block: np.ndarray) -> None:
        request = self._request
        if request is not None and len(block):
            self._append(request, block)

    def _append(self, request, block: np.ndarray) -> None:
        import AVFoundation

        buffer = AVFoundation.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(self._format, len(block))
        buffer.setFrameLength_(len(block))
        np.frombuffer(buffer.floatChannelData()[0].as_buffer(len(block)), np.float32)[:] = block
        request.appendAudioPCMBuffer_(buffer)

    def finish(self) -> None:
        with self._lock:
            request, self._request = self._request, None
        if request is not None:
            request.endAudio()  # the task stays: its final result comes a few tens of ms later
        self.on_change("release", "")

    def _open(self, take: int):
        """(request, task) for a new hold, or (None, None) without a recogniser. Called with the lock held."""
        if self._broken:
            return None, None
        try:
            return self._begin(take)
        except Exception as e:  # noqa: BLE001 - the words are a nicety: Whisper still hears you
            self._broken = True
            self.log(f"⚠️  no live words while you speak: {e}")
            return None, None

    def _begin(self, take: int):
        import AVFoundation
        import Foundation
        import Speech

        if self._recogniser is None:
            recogniser = Speech.SFSpeechRecognizer.alloc().initWithLocale_(
                Foundation.NSLocale.localeWithLocaleIdentifier_(self.locale))
            if recogniser is None or not recogniser.supportsOnDeviceRecognition():
                raise RuntimeError(f"this Mac has no on-device speech recogniser for {self.locale}")
            recogniser.setQueue_(Foundation.NSOperationQueue.alloc().init())  # results off the main thread
            self._recogniser = recogniser
            self._format = AVFoundation.AVAudioFormat.alloc().initWithCommonFormat_sampleRate_channels_interleaved_(
                AVFoundation.AVAudioPCMFormatFloat32, 16000.0, 1, False)
        request = Speech.SFSpeechAudioBufferRecognitionRequest.alloc().init()
        request.setRequiresOnDeviceRecognition_(True)  # never sent to Apple
        request.setShouldReportPartialResults_(True)
        request.setAddsPunctuation_(True)
        request.setContextualStrings_(getattr(self, "names", []))

        def result(res, error):
            if res is not None:
                self._words(take, str(res.bestTranscription().formattedString()))

        return request, self._recogniser.recognitionTaskWithRequest_resultHandler_(request, result)

    def _words(self, take: int, text: str) -> None:
        if take == self._take:  # not a late result of an earlier hold
            self.on_change("words", text)
