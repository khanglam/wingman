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


# --- machine-wide lock, router, helper ---

def test_lock_path_ignores_wingman_home(monkeypatch, tmp_path):
    monkeypatch.setenv("WINGMAN_HOME", str(tmp_path / "a"))
    a = CaptureLock().path
    monkeypatch.setenv("WINGMAN_HOME", str(tmp_path / "b"))
    assert CaptureLock().path == a
    assert str(tmp_path) not in str(a)


def test_cache_root_falls_back_to_tmp(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")  # Library/Caches cannot be created under a file
    monkeypatch.setattr(pixels.Path, "home", staticmethod(lambda: blocker))
    monkeypatch.setattr(pixels.tempfile, "gettempdir", lambda: str(tmp_path))
    assert pixels.cache_root() == tmp_path / f"wingman-{pixels.os.getuid()}"


class FakeLock:
    def __init__(self, holder=None):
        self.holder = holder

    def acquire(self):
        if self.holder:
            raise CaptureBlocked(f"another process of this program is capturing the screen ({self.holder})")


class FakeHelper:
    def __init__(self):
        self.calls = 0

    def image(self, *args, timeout=None):
        self.calls += 1
        return pixels.RawImage(b"h", 1, 1, 4)


def test_router_captures_directly_when_it_holds_the_lock():
    h = FakeHelper()
    r = pixels.CaptureRouter(FakeLock(), h, direct=lambda *a: pixels.RawImage(b"d", 1, 1, 4))
    assert r.image(None, 0, 0, 0).data == b"d" and r.mode == "direct" and h.calls == 0


def test_router_uses_the_helper_when_another_process_holds_the_lock(monkeypatch):
    h = FakeHelper()
    r = pixels.CaptureRouter(FakeLock("pid 9: wingman live"), h, direct=lambda *a: 1 / 0)
    assert r.image(None, 0, 0, 0).data == b"h" and r.mode == "helper" and "pid 9" in r.reason
    assert r.image(None, 0, 0, 0).data == b"h" and h.calls == 2
    monkeypatch.setenv("WINGMAN_CAPTURE_HELPER", "0")
    r = pixels.CaptureRouter(FakeLock("pid 9: wingman live"), FakeHelper(), direct=lambda *a: 1 / 0)
    with pytest.raises(CaptureBlocked, match="stop that one first"):
        r.image(None, 0, 0, 0)


def test_router_switches_to_the_helper_when_its_first_direct_capture_hangs(tmp_path):
    release = threading.Event()
    h = FakeHelper()
    r = pixels.CaptureRouter(CaptureLock(tmp_path / "c.lock"), h, direct=lambda *a: release.wait())
    assert r.image(None, 0, 0, 0, timeout=0.1).data == b"h" and r.mode == "helper"
    release.set()


def test_a_stall_after_direct_captures_worked_is_reported_not_rerouted(tmp_path):
    state = {"hang": False}
    release = threading.Event()

    def direct(*a):
        if state["hang"]:
            release.wait()
        return pixels.RawImage(b"d", 1, 1, 4)

    r = pixels.CaptureRouter(CaptureLock(tmp_path / "c.lock"), FakeHelper(), direct=direct)
    r.image(None, 0, 0, 0)
    state["hang"] = True
    with pytest.raises(CaptureTimeout):
        r.image(None, 0, 0, 0, timeout=0.1)
    release.set()


def fake_helper_process(script: str) -> pixels.CaptureHelper:
    h = pixels.CaptureHelper()
    h._proc = subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    return h


def test_helper_protocol_returns_pixels_and_none():
    h = fake_helper_process(
        "import sys, json\n"
        "for i, line in enumerate(sys.stdin.buffer):\n"
        "    json.loads(line)\n"
        "    head = {'ok': True, 'n': 8, 'w': 2, 'h': 1, 'bpr': 8} if i == 0 else {'ok': True, 'n': 0}\n"
        "    sys.stdout.buffer.write(json.dumps(head).encode() + b'\\n' + (b'BGRABGRA' if i == 0 else b''))\n"
        "    sys.stdout.buffer.flush()\n")
    try:
        raw = h.image((0, 0, 2, 1), 1, 0, 0)
        assert (raw.data, raw.width, raw.height, raw.bytes_per_row) == (b"BGRABGRA", 2, 1, 8)
        assert h.image(None, 1, 5, 0) is None  # e.g. the window is minimized
    finally:
        h.close()


def test_a_helper_that_does_not_answer_times_out_and_is_killed():
    h = fake_helper_process("import time; time.sleep(30)")
    proc = h._proc
    t0 = time.monotonic()
    with pytest.raises(CaptureTimeout):
        h.image(None, 1, 0, 0, timeout=0.2)
    assert time.monotonic() - t0 < 1
    proc.wait(timeout=2)
    assert h._proc is None


def test_stale_helper_copies_are_swept(tmp_path):
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    (tmp_path / str(dead.pid)).mkdir()
    (tmp_path / str(pixels.os.getppid())).mkdir()  # alive
    pixels.sweep_stale_helpers(tmp_path)
    assert not (tmp_path / str(dead.pid)).exists() and (tmp_path / str(pixels.os.getppid())).exists()


# --- captures come back in sRGB ---

def p3_image(pixels_bgra: bytes, w: int, h: int):
    """A CGImage whose pixels are in Display P3, like a capture on the built-in display."""
    import Quartz

    p3 = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceDisplayP3)
    provider = Quartz.CGDataProviderCreateWithData(None, pixels_bgra, len(pixels_bgra), None)
    return Quartz.CGImageCreate(w, h, 8, 32, w * 4, p3,
                                Quartz.kCGImageAlphaPremultipliedFirst | Quartz.kCGBitmapByteOrder32Little,
                                provider, None, False, Quartz.kCGRenderingIntentDefault)


# what Chrome showed for sRGB red, green, blue, yellow, grey 128 on a Display P3 screen (measured)
P3_READINGS = [(234, 51, 35), (117, 251, 76), (0, 0, 245), (255, 255, 84), (128, 128, 128)]
SRGB_COLOURS = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (128, 128, 128)]


def bgra(colours):
    return b"".join(bytes((b, g, r, 255)) for r, g, b in colours)


def rgb_of(data: bytes, n: int):
    return [(data[i * 4 + 2], data[i * 4 + 1], data[i * 4]) for i in range(n)]


def test_display_p3_values_convert_back_to_the_srgb_colours_a_page_specified():
    from wingman.capture_helper import image_data

    data, w, h, bpr = image_data(p3_image(bgra(P3_READINGS), 5, 1), srgb=True)
    assert (w, h) == (5, 1)
    for want, got in zip(SRGB_COLOURS, rgb_of(data, 5)):
        assert max(abs(a - b) for a, b in zip(want, got)) <= 4, (want, got)


def test_raw_capture_is_left_as_the_display_values():
    from wingman.capture_helper import image_data

    data, *_ = image_data(p3_image(bgra(P3_READINGS), 5, 1), srgb=False)
    assert rgb_of(data, 5) == P3_READINGS


def test_srgb_flag_reaches_the_direct_capture_and_the_helper():
    seen = []
    r = pixels.CaptureRouter(FakeLock(), FakeHelper(), direct=lambda *a: seen.append(a[-1]) or None)
    r.image(None, 0, 0, 0)
    r.image(None, 0, 0, 0, srgb=False)
    assert seen == [True, False]
    h = FakeHelper()
    h.args = []
    h.image = lambda *a, timeout=None: h.args.append(a) or None
    pixels.CaptureRouter(FakeLock("pid 1"), h).image(None, 0, 0, 0, srgb=False)
    assert h.args[0][-1] is False


def test_helper_request_carries_srgb():
    h = fake_helper_process(
        "import sys, json\n"
        "for line in sys.stdin.buffer:\n"
        "    req = json.loads(line)\n"
        "    sys.stdout.buffer.write(json.dumps({'ok': True, 'n': 4, 'w': 1, 'h': 1, 'bpr': 4}).encode() + b'\\n'\n"
        "                            + (b'srgb' if req['srgb'] else b'raw!'))\n"
        "    sys.stdout.buffer.flush()\n")
    try:
        assert h.image(None, 1, 0, 0).data == b"srgb" and h.image(None, 1, 0, 0, srgb=False).data == b"raw!"
    finally:
        h.close()
