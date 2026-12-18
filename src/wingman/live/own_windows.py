"""Wingman's own windows on screen, for a click with your real cursor: such a click goes through the HID tap and lands
on whatever window is on top at that point, so it must never be a point on Wingman's panel, its marker's pill or any
other window of this process. The panel's click-through (live/app.py ClickThrough) covers only executor.execute,
not a click at a point, and a click that passed through would land somewhere the model did not see (frames leave
Wingman's windows out): the click is refused instead.

PASSIVE holds the windows that never take a click (the capture anchor, the marker's mark): a click over them reaches
the window underneath, so they do not count."""

from __future__ import annotations

import os

PASSIVE: set[int] = set()  # window numbers of this process's windows that ignore mouse events


def contains(bounds: dict, point: tuple[float, float]) -> bool:
    x, y = float(bounds.get("X", 0)), float(bounds.get("Y", 0))
    w, h = float(bounds.get("Width", 0)), float(bounds.get("Height", 0))
    return x <= point[0] < x + w and y <= point[1] < y + h


def own_window_in(infos, point: tuple[float, float], pid: int, passive=frozenset()) -> str:
    """The name of the first visible window of process `pid` under `point` (screen points) in a
    CGWindowListCopyWindowInfo list, "" if none. A window with no name is "Wingman's panel"."""
    for info in infos or []:
        if info.get("kCGWindowOwnerPID") != pid or int(info.get("kCGWindowNumber") or 0) in passive:
            continue
        if not info.get("kCGWindowAlpha", 1):
            continue
        if contains(info.get("kCGWindowBounds") or {}, point):
            return str(info.get("kCGWindowName") or "") or "Wingman's panel"
    return ""


def own_window_at(point: tuple[float, float]) -> str:
    """Which of Wingman's own windows is on screen at `point` now ("" if none). Raises when the window list cannot
    be read (the caller refuses the click: it cannot tell)."""
    import Quartz

    infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
    if infos is None:
        raise RuntimeError("the window list could not be read")
    return own_window_in(infos, point, os.getpid(), PASSIVE)
