"""Pixels of one app's window, covered or not, for loops that watch a game or a canvas at 10-30 Hz.

The Accessibility tree says nothing about what a canvas shows, so a game loop needs pixels. Capturing a single
window by id (CGWindowListCreateImage) gives its own content even under other windows, without touching the
screen you are looking at. Measured on macOS 27.2 (docs/experiments.md, "Background input lane"):

- Capture + numpy pixel read of a 760x520 pt Chrome window: median 20-21 ms at 2x (1520x1040 px), 16.5 ms with
  `nominal=True` (1x), 14-15 ms for a 60x60 pt `region` (the fixed cost dominates). One thread sustains ~45 Hz
  at full size, so a 10-30 Hz loop fits with room for the decision step.
- Native apps keep painting while covered: a covered Calculator showed a change 23 ms after it happened.
- Chrome stops painting a window that is FULLY covered: the capture then shows the last frame from before it was
  covered (the page's JavaScript still runs). A partly visible window, or one on another display, is fresh.
  WindowFrame.stale_risk flags this case. Chrome also does not build its web Accessibility tree for a page that
  loads while its window is fully covered.
- A minimized window cannot be captured at all (None), and keystrokes posted to it are dropped.
- Pixel values are in the display's colour space: sRGB pure red read back as (234, 51, 35) on the built-in P3
  display and (255, 18, 18) on an external one. Compare colours with a tolerance, or against a reference pixel
  captured the same way.
"""

from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CAPTURE_TIMEOUT_S = 2.0  # a normal capture takes 10-50 ms; the first one in a process up to ~0.2 s


class CaptureError(RuntimeError):
    """Screen capture is not possible right now (another process is capturing, or the call hung)."""


class CaptureBlocked(CaptureError):
    pass


class CaptureTimeout(CaptureError):
    pass


class CaptureLock:
    """Only one process per executable can capture the screen on macOS 27.2 (docs/experiments.md, "Screen capture
    from more than one process"). As soon as a second process of the same program captures, both block: the
    newcomer gets nothing, the incumbent's captures stall, and it lasts as long as the incumbent lives, even idle.
    All Wingman processes run the same Python, so the first one to capture takes this lock for its lifetime and
    the others fail at once with a clear message. flock is released by the kernel when the holder exits."""

    def __init__(self, path: Path | None = None):
        if path is None:
            home = Path(os.environ.get("WINGMAN_HOME", "~/.wingman")).expanduser()
            exe = os.path.realpath(sys.executable)
            path = home / "locks" / f"capture-{hashlib.sha1(exe.encode()).hexdigest()[:12]}.lock"
        self.path = path
        self._fd: int | None = None
        self._mutex = threading.Lock()

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> None:
        """Take the lock (once per process) or raise CaptureBlocked naming the process that holds it."""
        if self._fd is not None:
            return
        import fcntl

        with self._mutex:
            if self._fd is not None:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                holder = os.read(fd, 512).decode(errors="replace").strip() or "unknown"
                os.close(fd)
                raise CaptureBlocked(
                    f"another process of this program is capturing the screen ({holder}); macOS lets only one "
                    "process per program capture at a time, so stop that one first") from None
            os.ftruncate(fd, 0)
            os.write(fd, f"pid {os.getpid()}: {' '.join(sys.argv)[:200]}".encode())
            self._fd = fd


capture_lock = CaptureLock()
_stuck: set[threading.Thread] = set()
_stuck_mutex = threading.Lock()


def capture(fn, timeout: float | None = None, lock: CaptureLock | None = None):
    """Run one capture call so that it can never hang the caller: under the process capture lock, on a helper
    thread, for at most `timeout` seconds. A call that hung stays stuck in its thread; until it returns, further
    calls fail at once instead of piling up more stuck threads."""
    (lock or capture_lock).acquire()
    with _stuck_mutex:
        _stuck.difference_update({t for t in _stuck if not t.is_alive()})
        if _stuck:
            raise CaptureTimeout("an earlier screen capture call is still blocked")
    box: dict = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001 - handed to the caller below
            box["error"] = e

    t = threading.Thread(target=run, name="wingman-capture", daemon=True)
    t.start()
    limit = CAPTURE_TIMEOUT_S if timeout is None else timeout
    t.join(limit)
    if t.is_alive():
        with _stuck_mutex:
            _stuck.add(t)
        raise CaptureTimeout(f"screen capture did not return within {limit:.1f}s")
    if "error" in box:
        raise box["error"]
    return box["value"]


CHROMIUM_BUNDLES = {"com.google.Chrome", "com.google.Chrome.canary", "com.brave.Browser", "com.microsoft.edgemac",
                    "company.thebrowser.Browser", "com.vivaldi.Vivaldi", "org.chromium.Chromium",
                    "com.operasoftware.Opera"}


@dataclass
class WindowFrame:
    rgb: np.ndarray  # H x W x 3, uint8 (a view on the captured buffer)
    x: float  # top-left of the captured area, screen points (global, top-left origin)
    y: float
    w: float
    h: float
    ts: float
    stale_risk: bool = False

    @property
    def scale(self) -> float:
        """Pixels per point."""
        return self.rgb.shape[1] / self.w if self.w else 1.0

    def to_pixel(self, px: float, py: float) -> tuple[int, int]:
        s = self.scale
        return int((px - self.x) * s), int((py - self.y) * s)

    def to_point(self, ix: float, iy: float) -> tuple[float, float]:
        s = self.scale
        return self.x + ix / s, self.y + iy / s

    def pixel(self, px: float, py: float) -> tuple[int, int, int]:
        """Colour at a screen point."""
        ix, iy = self.to_pixel(px, py)
        r, g, b = self.rgb[iy, ix]
        return int(r), int(g), int(b)

    def region(self, px: float, py: float, pw: float, ph: float) -> np.ndarray:
        """Pixels of a screen-point rectangle, clipped to the frame."""
        x0, y0 = self.to_pixel(px, py)
        x1, y1 = self.to_pixel(px + pw, py + ph)
        return self.rgb[max(y0, 0):max(y1, 0), max(x0, 0):max(x1, 0)]

    def image(self):
        from PIL import Image

        return Image.fromarray(np.ascontiguousarray(self.rgb))


def close(a: tuple[int, int, int], b: tuple[int, int, int], tolerance: int = 40) -> bool:
    return all(abs(int(x) - int(y)) <= tolerance for x, y in zip(a, b))


def to_rgb(raw: bytes, width: int, height: int, bytes_per_row: int) -> np.ndarray:
    """BGRA rows (with padding) -> H x W x 3 RGB view, no copy."""
    arr = np.frombuffer(raw, dtype=np.uint8).reshape(height, bytes_per_row)[:, : width * 4].reshape(height, width, 4)
    return arr[..., 2::-1]


class WindowPixels:
    """Captures one window of app `pid` (the first normal window, or the one whose title starts with `title`)."""

    def __init__(self, pid: int, title: str | None = None, nominal: bool = False):
        self.pid = pid
        self.title = title
        self.nominal = nominal
        self._wid: int | None = None
        self._chromium: bool | None = None

    def window(self) -> tuple[int, tuple[float, float, float, float]] | None:
        """(window id, (x, y, w, h) in points) of the target window if it is on screen, else None."""
        import Quartz

        infos = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
        for info in infos or []:
            if info.get("kCGWindowOwnerPID") != self.pid or info.get("kCGWindowLayer") != 0:
                continue
            b = info.get("kCGWindowBounds") or {}
            if b.get("Width", 0) < 50 or b.get("Height", 0) < 50:
                continue
            if self.title is not None and not str(info.get("kCGWindowName") or "").startswith(self.title):
                continue
            self._wid = int(info["kCGWindowNumber"])
            return self._wid, (b["X"], b["Y"], b["Width"], b["Height"])
        return None

    def fully_covered(self, wid: int, frame: tuple[float, float, float, float]) -> bool:
        import Quartz

        x, y, w, h = frame
        infos = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenAboveWindow, wid) or []
        for info in infos:
            if info.get("kCGWindowLayer") != 0 or not info.get("kCGWindowAlpha", 1):
                continue
            b = info.get("kCGWindowBounds") or {}
            if b.get("X", 0) <= x and b.get("Y", 0) <= y and b.get("X", 0) + b.get("Width", 0) >= x + w \
                    and b.get("Y", 0) + b.get("Height", 0) >= y + h:
                return True
        return False

    def grab(self, region: tuple[float, float, float, float] | None = None) -> WindowFrame | None:
        """The window (or a screen-point `region` of it). None when it is minimized, closed or off screen; raises
        CaptureError when capturing is impossible right now (another process captures, or the call hung)."""
        import Quartz

        found = self.window()
        if found is None:
            return None
        wid, frame = found
        rect = Quartz.CGRectMake(*region) if region else Quartz.CGRectNull
        options = Quartz.kCGWindowImageBoundsIgnoreFraming
        if self.nominal:
            options |= Quartz.kCGWindowImageNominalResolution
        cg = capture(lambda: Quartz.CGWindowListCreateImage(rect, Quartz.kCGWindowListOptionIncludingWindow, wid,
                                                             options))
        if cg is None:
            return None
        w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
        raw = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg))
        rgb = to_rgb(bytes(raw), w, h, Quartz.CGImageGetBytesPerRow(cg))
        x, y, fw, fh = region or frame
        return WindowFrame(rgb, x, y, fw, fh, time.monotonic(), self._is_chromium() and self.fully_covered(wid, frame))

    def _is_chromium(self) -> bool:
        if self._chromium is None:
            from AppKit import NSRunningApplication

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(self.pid)
            self._chromium = app is not None and str(app.bundleIdentifier() or "") in CHROMIUM_BUNDLES
        return self._chromium
