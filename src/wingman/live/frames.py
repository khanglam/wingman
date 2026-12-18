"""Frames of the working window for the engine (engine.py): the in-process capture of that one window, what changed
in it (a grid print per frame, change.py), and the image a brain is shown (password fields blacked out, cropped,
scaled). Never the whole screen."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

import numpy as np
from PIL import Image

from wingman.live import change
from wingman.perception import Element, Geometry

ROI_KEEP_S = 15.0         # a region that changed stays in the region of interest this long
ALWAYS_FRACTION = 0.5     # a cell that changed in this share of recent frames is masked (a video, a spinner)
ALWAYS_FRAMES = 40
# A cell that changed in at least NOISE_CHANGES frame-to-frame differences in the NOISE_WINDOW_S before a decision's
# frame changes on its own (a clock, a ticker, a blinking caret, an animation): a later change there does not make the
# decision stale (engine_frames._changed). One change is not enough: it may be the very change the decision answers
# (a lamp turning green). Two within 3 s catch anything changing at least every 1.5 s (a 1 Hz clock always shows 2 or
# 3); a lamp that flipped twice in those 3 s is taken for noise too, the price of not starving on a clock.
# A change counts toward that at a third of the tolerance: a clock's digits move a cell at its edge by more at some
# ticks than at others, and a cell that crossed the tolerance only at the larger ticks would not look like noise. For
# the same reason the cells next to a noisy cell are noise too: the print is a smoothed downscale, so a big tick
# bleeds into the neighbouring cell (a status lamp right beside a clock is the price).
NOISE_WINDOW_S = 3.0
NOISE_CHANGES = 2
NOISE_TOLERANCE = change.TOLERANCE / 3
RECENT_KEEP_S = 30.0  # differences kept for that (a slow model decides on frames some seconds old)


@dataclass
class Shot:
    """One capture of the working window, at 1 pixel per point."""

    image: Image.Image
    x: float
    y: float
    w: float
    h: float
    ts: float
    wall: float
    stale: bool = False   # a fully covered Chrome window: it stopped painting
    window: str | None = None  # the captured window's title at this capture (Quartz's: "Page"); None: not known
    number: int | None = None  # the captured window's number; None: not known


class WindowFrames:
    """Frames of one window from the in-process capture (pixels.window_image, under the capture lock: never another
    process), on screen_stream's thread, at `fps`. Never the whole screen."""

    def __init__(self, pid: int, title: str | None = None, fps: float = 20.0, pixels=None, stream=None,
                 number: int | None = None):
        """number: the working window's number (pinned by the engine): that window and no other from the start."""
        from wingman.live.screen_stream import ScreenStream
        from wingman.pixels import WindowPixels

        self.pid = pid
        # The window's own name as Quartz has it: "Page - Google Chrome" in Accessibility is "Page" there.
        title = (title or "").rsplit(" - ", 1)[0] or None
        self.pixels = pixels or WindowPixels(pid, title=title, nominal=True, follow=True)  # that window, renamed
        if number is not None and pixels is None:
            self.pixels._wid = number
        self._shot: Shot | None = None
        self._cond = threading.Condition()
        self._woken = False
        self.visible = True
        self.stream = stream or ScreenStream(fps=fps, grab=self._grab)

    def _grab(self):
        wf = self.pixels.grab()
        if wf is None:
            self.visible = False
            raise LookupError("the window is not on screen")
        self.visible = True
        shot = Shot(wf.image(), wf.x, wf.y, wf.w, wf.h, wf.ts, time.time(), wf.stale_risk,
                    getattr(self.pixels, "name", None), getattr(self.pixels, "_wid", None))
        if shot.image.width != round(wf.w):  # a Retina capture despite nominal: scale to points
            shot.image = shot.image.resize((max(1, round(wf.w)), max(1, round(wf.h))), Image.BILINEAR)
        with self._cond:
            self._shot = shot
            self._cond.notify_all()
        return shot.image, wf.w, wf.h

    @property
    def window_id(self) -> int | None:
        """The window number (CGWindowID) of the window being watched: the first one captured, pinned for the run
        (WindowPixels follow), so a same-titled window brought forward never becomes it."""
        return getattr(self.pixels, "_wid", None)

    def wake(self) -> None:
        """An event came from the brain: the engine stops waiting for a frame and handles it now."""
        with self._cond:
            self._woken = True
            self._cond.notify_all()

    def start(self) -> "WindowFrames":
        self.stream.start()
        return self

    def stop(self) -> None:
        self.stream.stop()

    def next(self, after: float, timeout: float) -> Shot | None:
        """The newest frame taken after `after`, waiting up to `timeout` (or until wake()); None if none came."""
        with self._cond:
            self._woken = False
            self._cond.wait_for(lambda: self._woken or (self._shot is not None and self._shot.ts > after), timeout)
            shot = self._shot
        return shot if shot is not None and shot.ts > after else None


class FrameDiff:
    """What changed in the window: a grid print of each frame (change.py), compared with the last frame a brain was
    shown. Cells that change in most frames on their own (a video, a spinner, a caret) are masked. The region of
    interest is what changed in the last ROI_KEEP_S seconds, in screen points."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._prev = None            # print of the previous frame
        self._shown = None           # print of the last frame a brain was shown
        self._history: deque = deque(maxlen=ALWAYS_FRAMES)  # changed-cell grids, frame to frame
        self._seen: np.ndarray | None = None                 # when each cell last changed (monotonic)
        self._recent: deque = deque(maxlen=2000)             # (capture time, per-cell difference), frame to frame
        self.last_change = 0.0
        self.frames = 0
        self.changes = 0

    def update(self, shot: Shot) -> bool:
        """Take a frame. True if it differs (outside the masked cells) from the last one a brain was shown."""
        fp = change.fingerprint(shot.image)
        self.frames += 1
        moved = change.moving(self._prev, fp)
        if moved is not None:
            self._history.append(moved)
            self._recent.append((shot.ts, np.abs(self._prev - fp).max(axis=2)))
            while self._recent and self._recent[0][0] < shot.ts - RECENT_KEEP_S:
                self._recent.popleft()
        elif self._prev is not None:  # the window changed size: start over
            self._history.clear()
            self._recent.clear()
            self._seen = None
        self._prev = fp
        live = change.moving(self._shown, fp)
        if live is None:  # nothing shown yet (or a new size): new to the brain, but no region has changed
            return True
        live = live & ~self.always()
        changed = bool(live.any())
        if changed:
            now = self.clock()
            if self._seen is None or self._seen.shape != live.shape:
                self._seen = np.full(live.shape, -1e9)
            self._seen[live] = now
            self.last_change = now
            self.changes += 1
        return changed

    def shown(self) -> None:
        """The frame just taken was handed to a brain: later changes are measured against it."""
        self._shown = self._prev

    def noisy(self, before: float, shape) -> np.ndarray:
        """The cells that changed on their own in the frames leading up to capture time `before`: in at least
        NOISE_CHANGES of the frame-to-frame differences of the NOISE_WINDOW_S before it (none known: no cell)."""
        grids = [d > NOISE_TOLERANCE for ts, d in self._recent
                 if before - NOISE_WINDOW_S < ts <= before and d.shape == tuple(shape)]
        if not grids:
            return np.zeros(shape, dtype=bool)
        noisy = np.sum(np.stack(grids), axis=0) >= NOISE_CHANGES
        padded = np.pad(noisy, 1)
        rows, cols = noisy.shape
        return np.any([padded[1 + dr:1 + dr + rows, 1 + dc:1 + dc + cols]
                       for dr in (-1, 0, 1) for dc in (-1, 0, 1)], axis=0)

    def always(self) -> np.ndarray:
        if len(self._history) < ALWAYS_FRAMES // 2:
            return np.zeros(self._prev.shape[:2], dtype=bool)
        return np.mean(np.stack(self._history), axis=0) > ALWAYS_FRACTION

    def region(self, shot: Shot) -> tuple[float, float, float, float] | None:
        """(x, y, w, h) in screen points of what changed recently, or None before anything has."""
        if self._seen is None:
            return None
        cells = (self.clock() - self._seen <= ROI_KEEP_S) & ~self.always()
        if not cells.any() or cells.all():
            return None
        rows, cols = np.nonzero(cells)
        ch, cw = shot.h / change.ROWS, shot.w / change.COLS
        x0, x1 = cols.min() * cw, (cols.max() + 1) * cw
        y0, y1 = rows.min() * ch, (rows.max() + 1) * ch
        return shot.x + x0, shot.y + y0, x1 - x0, y1 - y0


def view_of(shot: Shot, rect: tuple[float, float, float, float] | None, px: int,
            masked: list[Element] = ()) -> tuple[Image.Image, Geometry]:
    """The image a brain is shown: password fields blacked out at full size (as advisor.mask_secure does), then
    `rect` (screen points; None = the whole window) cropped and scaled to `px` on its long edge."""
    from wingman.advisor import mask_secure

    img = shot.image
    full = Geometry(img.width, img.height, shot.w, shot.h, shot.x, shot.y)
    if masked:
        img = img.copy()
        mask_secure(img, masked, full)
    if rect is not None:
        x0, y0 = full.to_image(rect[0], rect[1])
        x1, y1 = full.to_image(rect[0] + rect[2], rect[1] + rect[3])
        box = (max(0, int(x0)), max(0, int(y0)), min(img.width, int(x1 + 0.999)), min(img.height, int(y1 + 0.999)))
        img = img.crop(box)
        ox, oy = full.to_points(box[0], box[1])
        pw, ph = (box[2] - box[0]) * shot.w / full.image_w, (box[3] - box[1]) * shot.h / full.image_h
    else:
        ox, oy, pw, ph = shot.x, shot.y, shot.w, shot.h
    k = px / max(img.width, img.height)
    if k < 1:
        img = img.resize((max(1, round(img.width * k)), max(1, round(img.height * k))), Image.BILINEAR)
    return img, Geometry(img.width, img.height, pw, ph, ox, oy)


def pad(rect, by: float, shot: Shot) -> tuple[float, float, float, float]:
    x, y, w, h = rect
    x0, y0 = max(shot.x, x - by), max(shot.y, y - by)
    x1, y1 = min(shot.x + shot.w, x + w + by), min(shot.y + shot.h, y + h + by)
    return x0, y0, x1 - x0, y1 - y0

