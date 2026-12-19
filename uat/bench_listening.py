"""Time the talk key handler through WebKit DOM acknowledgment with a slow fake microphone.

The offscreen view measures neither hardware key dispatch nor display scanout.
Run with uv run python uat/bench_listening.py on macOS.
"""

import statistics
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch

from AppKit import NSApplication
from Foundation import NSURL, NSDate, NSRunLoop
from PyObjCTools import AppHelper
from WebKit import WKWebView, WKWebViewConfiguration

from wingman import lib, loop, window


def wait(test):
    deadline = time.monotonic() + 3
    while not test():
        if time.monotonic() >= deadline:
            raise TimeoutError("Listening state did not arrive")
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(.001))


def benchmark():
    NSApplication.sharedApplication()
    view = WKWebView.alloc().initWithFrame_configuration_(((0, 0), (480, 316)), WKWebViewConfiguration.new())
    view.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(str(window.PAGE)),
                                             NSURL.fileURLWithPath_(str(window.PAGE.parent)))
    wait(lambda: not view.isLoading())
    session = loop.Loop("test")
    bridge = window.Bridge.alloc().initWithLoop_(session)
    bridge.view, bridge.ready = view, True
    closed = threading.Event()

    def open_mic(callback):
        time.sleep(.15)
        stream = Mock()
        stream.close.side_effect = closed.set
        return stream

    def listen(event):
        if event["kind"] == "voice":
            AppHelper.callAfter(bridge.push, event)

    def state():
        values = []
        view.evaluateJavaScript_completionHandler_(
            "app.classList.contains('listening') && $('speech').textContent === 'Listening…'",
            lambda result, error: values.append(bool(result) if not error else None))
        wait(lambda: values)
        if values[0] is None:
            raise RuntimeError("Could not query WebKit")
        return values[0]

    session.log.listeners.append(listen)
    with patch("wingman.voice.ptt._sounddevice_stream", open_mic), patch("wingman.voice.dictation.LiveWords"), \
            patch("wingman.voice.ears.Ears"):
        ptt = window.voice(session, session.stop, bridge.speaker.stop)
        times = []
        for _ in range(20):
            closed.clear()
            start = time.monotonic()
            ptt.press()
            try:
                wait(state)
                times.append(round(1000 * (time.monotonic() - start), 2))
                wait(lambda: ptt.capturing)
            finally:
                ptt.release(cancel=True)
            wait(closed.is_set)
            wait(lambda: not state())
        print(f"20 trials, median {statistics.median(times)} ms, p95 {sorted(times)[18]} ms, max {max(times)} ms")
        if sorted(times)[18] >= 100:
            raise SystemExit(1)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        with patch.multiple(lib, HOME=root, SETTINGS=root / "settings.json"), \
                patch.multiple(loop, LOGS=root / "logs", TASKS=root / "tasks"):
            benchmark()
