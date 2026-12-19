import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from wingman.voice import speech


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.available = self.enterContext(patch.object(speech, "available", return_value=True))
        self.engine = Mock()
        self.stream = Mock()
        self.notify = Mock()
        self.speaker = speech.Speaker(None, self.notify, loader=lambda _: self.engine, stream=lambda _: self.stream)
        self.addCleanup(self.speaker.stop)
        self.closed = threading.Event()
        self.stream.close.side_effect = self.closed.set
        self.samples = np.ones(2400, dtype="float32")

    def test_interruption_cancels_queued_and_inflight_generation(self):
        started = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def create(text, **kwargs):
            if text == "Old.":
                started.set()
                release.wait(2)
                return -self.samples, 24000
            return self.samples, 24000

        self.engine.create.side_effect = create
        self.speaker.speak("Old. Another sentence.", "af_heart")
        self.assertTrue(started.wait(2))
        self.speaker.speak("New.", "bf_emma")
        release.set()
        self.assertTrue(self.closed.wait(2))
        self.assertEqual(self.engine.create.call_count, 2)
        self.assertEqual(self.engine.create.call_args.kwargs["lang"], "en-gb")
        self.assertEqual(self.stream.write.call_count, 5)
        self.assertTrue(all((call.args[0] > 0).all() for call in self.stream.write.call_args_list))
        self.notify.assert_called_once()
        self.assertEqual(self.notify.call_args.args, ("speech_latency",))

    def test_stop_during_audio_aborts_before_next_block(self):
        self.stream.write.side_effect = lambda _: self.speaker.stop()
        self.engine.create.return_value = self.samples, 24000
        self.speaker.speak("Stop this.", "af_bella")
        self.assertTrue(self.closed.wait(2))
        self.stream.abort.assert_called_once()
        self.stream.write.assert_called_once()

    def test_missing_weights_fall_back_to_interruptible_system_voice(self):
        self.available.return_value = False
        with patch.object(speech.subprocess, "Popen") as launch:
            launch.return_value.poll.return_value = None
            self.speaker.speak("Hello", "af_heart")
            launch.assert_called_once_with(["say", "--", "Hello"])
            self.speaker.stop()
            launch.return_value.terminate.assert_called_once()
        self.engine.create.assert_not_called()
