"""The screen capture guard (pixels.capture, CaptureLock) and how ScreenStream reports a blocked capture."""

import subprocess
import sys
import threading
import time

import pytest
from PIL import Image

from wingman import pixels
from wingman.live.screen_stream import ScreenStream
from wingman.pixels import CaptureBlocked, CaptureLock, CaptureTimeout, capture


@pytest.fixture(autouse=True)
def no_stuck_calls():
    pixels._stuck.clear()
    yield
    pixels._stuck.clear()


def test_capture_returns_the_value_and_reraises_errors(tmp_path):
    lock = CaptureLock(tmp_path / "c.lock")
    assert capture(lambda: 42, lock=lock) == 42 and lock.held
    with pytest.raises(ZeroDivisionError):
        capture(lambda: 1 / 0, lock=lock)


def test_a_hung_call_times_out_and_later_calls_fail_fast_until_it_returns(tmp_path):
    lock = CaptureLock(tmp_path / "c.lock")
    release = threading.Event()
    t0 = time.monotonic()
    with pytest.raises(CaptureTimeout):
        capture(release.wait, timeout=0.1, lock=lock)
    assert time.monotonic() - t0 < 0.5
    t1 = time.monotonic()
    with pytest.raises(CaptureTimeout, match="still blocked"):
        capture(lambda: 1, lock=lock)
    assert time.monotonic() - t1 < 0.05  # no new thread, no waiting
    release.set()
    time.sleep(0.05)
    assert capture(lambda: 1, lock=lock) == 1


def test_a_second_process_is_refused_at_once_and_gets_the_lock_when_the_first_exits(tmp_path):
    path = tmp_path / "c.lock"
    holder = subprocess.Popen([sys.executable, "-c", (
        "import sys, time; from pathlib import Path; from wingman.pixels import CaptureLock; "
        f"CaptureLock(Path({str(path)!r})).acquire(); print('held', flush=True); time.sleep(30)")],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        lock = CaptureLock(path)
        t0 = time.monotonic()
        with pytest.raises(CaptureBlocked, match=f"pid {holder.pid}"):
            lock.acquire()
        assert time.monotonic() - t0 < 0.1
    finally:
        holder.kill()
        holder.wait()
    lock.acquire()  # the kernel dropped the dead holder's lock
    assert lock.held


def test_screen_stream_reports_blocked_at_once_and_recovers(monkeypatch):
    monkeypatch.setattr("wingman.live.screen_stream.BLOCKED_RETRY_S", 0.1)
    state = {"blocked": True}

    def grab():
        if state["blocked"]:
            raise CaptureBlocked("another process of this program is capturing the screen (pid 1)")
        return Image.new("RGB", (64, 40), "white"), 64, 40

    s = ScreenStream(fps=20, grab=grab)
    s.start()
    try:
        t0 = time.monotonic()
        assert s.wait_first_frame(timeout=5) is None
        assert time.monotonic() - t0 < 1 and s.blocked and "pid 1" in s.last_error
        state["blocked"] = False
        import wingman.live.screen_stream as ss

        deadline = time.monotonic() + ss.BLOCKED_RETRY_S + 2
        while s.latest() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert s.latest() is not None and not s.blocked and s.last_error == ""
    finally:
        s.stop()
