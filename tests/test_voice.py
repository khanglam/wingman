import queue
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from wingman import window
from wingman.voice.ptt import SAMPLE_RATE, PushToTalk


class VoiceTests(unittest.TestCase):
    def test_microphone_failure_allows_retry(self):
        failed, submit = threading.Event(), Mock()
        opened, closed = threading.Event(), threading.Event()
        stream = Mock()
        stream.close.side_effect = closed.set

        def microphone(callback):
            if not failed.is_set():
                raise OSError("no mic")
            opened.set()
            return stream
        ptt = PushToTalk(Mock(), submit, open_stream=microphone,
                         on_error=lambda error: failed.set())
        ptt.press()
        self.assertTrue(failed.wait(1))
        self.assertFalse(ptt.holding)
        ptt.press()
        self.assertTrue(opened.wait(1))
        ptt.release(cancel=True)
        self.assertTrue(closed.wait(1))
        stream.close.assert_called_once()
        submit.assert_not_called()

    def test_stop_during_slow_open_and_late_audio_cannot_reach_next_take(self):
        callbacks = queue.Queue()
        resume = threading.Event()
        self.addCleanup(resume.set)

        def open_stream(callback):
            callbacks.put(callback)
            resume.wait(2)
            return Mock()

        submit = Mock()
        ptt = PushToTalk(Mock(), submit, open_stream=open_stream)
        self.addCleanup(ptt.release, cancel=True)
        ptt.press()
        old = callbacks.get(timeout=1)
        ptt.release(cancel=True)
        ptt.press()
        resume.set()
        current = callbacks.get(timeout=1)
        old(np.zeros(SAMPLE_RATE, dtype=np.float32))
        current(np.ones(SAMPLE_RATE, dtype=np.float32))
        ptt._held_since -= 1
        ptt.release()
        submit.assert_called_once()
        np.testing.assert_array_equal(submit.call_args.args[0], np.ones(SAMPLE_RATE))

    def setUp(self):
        self.loop = Mock(voice_generation=0)
        self.main = queue.Queue()
        self.stop = Mock()
        self.enterContext(patch.object(window.AppHelper, "callAfter", side_effect=lambda *job: self.main.put(job)))
        self.enterContext(patch("wingman.voice.dictation.LiveWords"))
        self.ears = self.enterContext(patch("wingman.voice.ears.Ears")).return_value
        self.enterContext(patch("wingman.voice.ptt._sounddevice_stream"))
        self.quiet = Mock()
        self.loop.log.listeners = []
        self.ptt = window.voice(self.loop, self.stop, self.quiet)

    def take(self, words):
        self.ears.transcribe.return_value = words
        self.ptt.press()
        self.ptt._held_since -= 1
        self.ptt._on_block(np.ones(SAMPLE_RATE, np.float32))
        self.ptt.release()
        callback, *args = self.main.get(timeout=3)
        return lambda: callback(*args)

    def test_new_take_invalidates_pending_result(self):
        old = self.take("first")
        self.quiet.assert_called_once()
        new = self.take("second")
        old()
        self.loop.send.assert_not_called()
        new()
        self.loop.send.assert_called_once_with("second")
        self.assertTrue(self.loop.voice_last)

    def test_stop_is_local(self):
        self.take("Stop!")()
        self.stop.assert_called_once()
        self.loop.send.assert_not_called()

    def test_stop_during_hold_discards_audio(self):
        self.ptt.press()
        self.ptt._held_since -= 1
        self.ptt._on_block(np.ones(SAMPLE_RATE, np.float32))
        self.ptt.release(cancel=True)
        self.ptt.release()
        self.ears.transcribe.assert_not_called()
