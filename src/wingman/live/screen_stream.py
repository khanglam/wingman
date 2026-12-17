"""Continuous capture of the main display, with a cheap change signal.

A background thread grabs a frame every 1/fps seconds (~10 ms each with CGWindowListCreateImage) and keeps only the
newest one. Every capture goes through pixels.window_image: it cannot hang (2 s timeout), and while another
Wingman process holds the screen capture (macOS 27.2 allows only one process per program, see pixels.CaptureLock)
it captures through a helper process instead. Only when that is switched off (WINGMAN_CAPTURE_HELPER=0) does the
stream report `blocked` and `last_error` at once, instead of waiting for frames that never come.

A 64x40 grayscale thumbnail of each frame is compared with the previous one, so the session knows when the screen
changed and when it has settled after an action, without looking at full frames.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageStat

THUMB = (64, 40)
BLOCKED_RETRY_S = 2.0
CHANGE_THRESHOLD = 1.5  # mean absolute difference (0-255) between thumbnails that counts as "changed"


@dataclass
class Frame:
    image: Image.Image  # full resolution, RGB
    ts: float
    points_w: float
    points_h: float


def change_score(a: Image.Image, b: Image.Image) -> float:
    """Mean absolute difference between two thumbnails, 0 (identical) to 255."""
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]


def thumb(img: Image.Image) -> Image.Image:
    return img.convert("L").resize(THUMB, Image.BILINEAR)


class ScreenStream:
    def __init__(self, fps: float = 4.0, grab=None):
        self.fps = fps
        self._grab = grab or (lambda: grab_main_display(self.exclude_window_id))
        self.exclude_window_id: int | None = None  # Wingman's panel: kept out of what the model sees
        self._lock = threading.Lock()
        self._latest: Frame | None = None
        self._last_thumb: Image.Image | None = None
        self.last_change = 0.0
        self.last_error: str = ""  # why the newest capture failed ("" once one succeeds), for a useful error message
        self.blocked = False  # another process holds the screen capture: no frames until it exits
        self._running = threading.Event()
        self._new_frame = threading.Condition(self._lock)

    def start(self) -> "ScreenStream":
        self._running.set()
        threading.Thread(target=self._loop, name="wingman-screen", daemon=True).start()
        return self

    def stop(self) -> None:
        self._running.clear()

    def latest(self) -> Frame | None:
        with self._lock:
            return self._latest

    def wait_first_frame(self, timeout: float = 10.0) -> Frame | None:
        with self._new_frame:
            self._new_frame.wait_for(lambda: self._latest is not None or self.blocked, timeout)
            return self._latest

    def wait_settled(self, after: float, quiet: float = 0.25, timeout: float = 2.0) -> bool:
        """Block until the screen has not changed for `quiet` seconds, looking only at frames taken after `after`.
        True if it settled, False on timeout (an animation, a video, a spinner...)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame = self.latest()
            if frame and frame.ts > after and time.monotonic() - max(self.last_change, after) >= quiet:
                return True
            time.sleep(0.03)
        return False

    def ingest(self, img: Image.Image, points_w: float, points_h: float, now: float | None = None) -> float:
        """Record a new frame. Returns its change score against the previous frame. Public for tests."""
        now = time.monotonic() if now is None else now
        t = thumb(img)
        score = 255.0 if self._last_thumb is None else change_score(self._last_thumb, t)
        with self._new_frame:
            self._latest = Frame(img, now, points_w, points_h)
            if score >= CHANGE_THRESHOLD:
                self.last_change = now
            self._last_thumb = t
            self._new_frame.notify_all()
        return score

    def _loop(self) -> None:
        from wingman.pixels import CaptureBlocked

        period = 1.0 / self.fps
        while self._running.is_set():
            started = time.monotonic()
            wait = period
            try:
                img, pw, ph = self._grab()
                self.blocked = False
                self.ingest(img, pw, ph)
                self.last_error = ""
            except CaptureBlocked as e:
                self.last_error = str(e)
                with self._new_frame:
                    self.blocked = True
                    self._new_frame.notify_all()  # wait_first_frame returns now, not after its timeout
                wait = BLOCKED_RETRY_S  # the other process may exit; look again now and then
            except Exception as e:  # noqa: BLE001 - a dropped frame is fine; the next one comes in 1/fps
                self.last_error = f"{type(e).__name__}: {e}"
            time.sleep(max(0.0, wait - (time.monotonic() - started)))


# Wingman's own capture anchor (popover.Popover.build): an invisible window ordered in below the panel and the marker.
# Every full-screen capture leaves out what is above it, so the model (and the advisor) never see Wingman's own UI,
# while your screenshots still do (its windows are not hidden from capture).
OWN_UI_ANCHOR: int | None = None


def grab_main_display(exclude_window_id: int | None = None, srgb: bool = True) -> tuple[Image.Image, float, float]:
    """The main display, in sRGB (srgb=False: the display's own colour values). Only windows below
    `exclude_window_id` (default: OWN_UI_ANCHOR), so Wingman's panel and marker are left out."""
    import Quartz

    exclude_window_id = exclude_window_id or OWN_UI_ANCHOR
    did = Quartz.CGMainDisplayID()
    bounds = Quartz.CGDisplayBounds(did)
    if exclude_window_id:
        option, relative_to = Quartz.kCGWindowListOptionOnScreenBelowWindow, exclude_window_id
    else:
        option, relative_to = Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID
    from wingman.pixels import window_image

    b = bounds
    raw = window_image((b.origin.x, b.origin.y, b.size.width, b.size.height), option, relative_to or 0,
                       Quartz.kCGWindowImageDefault, srgb)
    if raw is None:
        raise RuntimeError("screen capture returned nothing (Screen Recording permission?)")
    img = Image.frombuffer("RGBA", (raw.width, raw.height), raw.data, "raw", "BGRA", raw.bytes_per_row, 1)
    img = img.convert("RGB")
    return img, bounds.size.width, bounds.size.height


def grab_app_window(pid: int, srgb: bool = True) -> tuple[Image.Image, tuple[float, float, float, float]] | None:
    """The frontmost window of the app `pid`, even when other windows cover it. Returns the image and the
    window's frame in screen points (x, y, w, h), or None if it has no window on screen or cannot be captured now
    (the caller falls back to the full-screen frame)."""
    import Quartz

    from wingman.pixels import CaptureError, window_image

    infos = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
    for info in infos or []:
        if info.get("kCGWindowOwnerPID") != pid or info.get("kCGWindowLayer") != 0:
            continue
        b = info.get("kCGWindowBounds") or {}
        if b.get("Width", 0) < 50 or b.get("Height", 0) < 50:
            continue
        try:
            raw = window_image(None, Quartz.kCGWindowListOptionIncludingWindow, info["kCGWindowNumber"],
                               Quartz.kCGWindowImageBoundsIgnoreFraming, srgb)
        except CaptureError:
            return None
        if raw is None:
            return None
        img = Image.frombuffer("RGBA", (raw.width, raw.height), raw.data, "raw", "BGRA", raw.bytes_per_row, 1)
        return img.convert("RGB"), (b["X"], b["Y"], b["Width"], b["Height"])
    return None
