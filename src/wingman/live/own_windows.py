"""Where a click with your real cursor may land. Such a click goes through the HID tap and lands on whatever window
takes clicks at that point, so the one rule (lanes.Driver, just before the pointer is moved and again before each
mouse-down, for every path that clicks with the real cursor) is: the topmost window at the point that takes clicks
must be the task's window, by number (lanes.Driver.task_window: from the task, never from the point). A Wingman
window there (its panel, the marker's pill, a dialog), a notification banner or another app's window refuses the
click. When the task's window is not known, the topmost window must still not be Wingman's and must belong to the
target app, the app must have only one window at the point (else which one is the task's cannot be told: refused),
and what was not checked is said.

PASSIVE holds this process's windows that ignore mouse events now (the capture anchor, the marker's mark, the pill
or the panel while they let clicks through): a click over them reaches the window underneath, so they are skipped.
Every setIgnoresMouseEvents_ of a Wingman window goes through set_passive, and numbers of windows that no longer
exist are pruned at each check (a window number can be given to a new window later). Other apps' windows are never
skipped: whether one of them takes clicks cannot be told, so it refuses."""

from __future__ import annotations

import os

# A menu, pop-up or suggestion list of the target app (a window above the ordinary layer) over the click point.
# What to do comes first: the model's history keeps only the start of each line (protocol.RECENT_CHARS).
MENU_ON_TOP = ("Pick from it by its element or with keys in the background (Escape closes it), or wait for it to close: "
               "a menu, pop-up or suggestion list of the app is open over that point, so I did not click")
# What to do instead when the app has several windows and the task's window is not known.
SEVERAL_WINDOWS_INSTEAD = ("Use an element of the window (its id) or keys in the background instead, or ask the user "
                           "which window to work in")
PASSIVE: set[int] = set()  # window numbers of this process's windows that ignore mouse events now


def set_passive(number: int, ignores: bool) -> None:
    """Window `number` of this process ignores mouse events (True) or takes them again (False)."""
    if ignores:
        PASSIVE.add(int(number))
    else:
        PASSIVE.discard(int(number))


def prune(alive) -> None:
    """Forget passive windows that no longer exist (`alive`: the numbers of this process's windows now)."""
    PASSIVE.intersection_update({int(n) for n in alive})


def contains(bounds: dict, point: tuple[float, float]) -> bool:
    x, y = float(bounds.get("X", 0)), float(bounds.get("Y", 0))
    w, h = float(bounds.get("Width", 0)), float(bounds.get("Height", 0))
    return x <= point[0] < x + w and y <= point[1] < y + h


def top_window_at(infos, point: tuple[float, float], own_pid: int, passive=frozenset()) -> dict | None:
    """The window a click at `point` reaches in a CGWindowListCopyWindowInfo list (front to back), None if none:
    the first one under the point, skipping this process's windows that ignore clicks or are fully transparent."""
    for info in infos or []:
        if info.get("kCGWindowOwnerPID") == own_pid and (int(info.get("kCGWindowNumber") or 0) in passive
                                                         or not info.get("kCGWindowAlpha", 1)):
            continue
        if contains(info.get("kCGWindowBounds") or {}, point):
            return info
    return None


def _describe(info: dict) -> str:
    owner, name = str(info.get("kCGWindowOwnerName") or ""), str(info.get("kCGWindowName") or "")
    return f"{owner}: {name}" if owner and name else owner or name or f"window {info.get('kCGWindowNumber')}"


def landing_in(infos, point: tuple[float, float], own_pid: int, passive=frozenset(), window: int | None = None,
               pid: int | None = None) -> tuple[str, str]:
    """(why a real click at `point` must not happen, "" if it may; what was not checked, "" if nothing). window: the
    number of the window it must land in (None: unknown); pid: the target app (None: unknown)."""
    top = top_window_at(infos, point, own_pid, passive)
    if top is None:
        return "no window is on screen at that point, so I did not click", ""
    if top.get("kCGWindowOwnerPID") == own_pid:
        name = str(top.get("kCGWindowName") or "") or "Wingman's panel"
        return f"that point is on Wingman's own window ({name}), so I did not click; move it off the app", ""
    if pid is not None and top.get("kCGWindowOwnerPID") == pid and top.get("kCGWindowLayer", 0):
        return MENU_ON_TOP, ""
    if window is not None:
        if int(top.get("kCGWindowNumber") or 0) == int(window):
            return "", ""
        return f"another window is on top at that point ({_describe(top)}), so I did not click", ""
    if pid is not None:
        if top.get("kCGWindowOwnerPID") != pid:
            return f"another app's window is on top at that point ({_describe(top)}), so I did not click", ""
        mine = [i for i in infos or [] if i.get("kCGWindowOwnerPID") == pid and not i.get("kCGWindowLayer", 0)
                and contains(i.get("kCGWindowBounds") or {}, point)]
        if len(mine) > 1:
            return (f"{SEVERAL_WINDOWS_INSTEAD}: the app has more than one window at that point and I do not know "
                    "which one I am working in, so I did not click"), ""
        return "", ("whether that is the window the task works in was not checked (its number is not known); it is "
                    "the app's only window at that point")
    return "", "only Wingman's own windows were checked at the click point (the target app is not known)"


def windows_of(pid: int) -> int:
    """How many ordinary (layer 0) windows app `pid` has on screen now. Raises when the list cannot be read."""
    import Quartz

    infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
    if infos is None:
        raise RuntimeError("the window list could not be read")
    return sum(1 for i in infos if i.get("kCGWindowOwnerPID") == pid and not i.get("kCGWindowLayer", 0))


def unmoved_above(infos, point: tuple[float, float], own_pid: int, pid: int | None, frontmost: bool) -> str:
    """Before the target app is brought forward: why a click at `point` will not land in it anyway, "" if it may. An
    activation moves other apps' ordinary windows (layer 0) behind the app's, so only windows it does not move
    refuse: other apps' windows above layer 0 (a notification banner, an always-on-top window), and with the app
    already in front (no activation), any other app's window. Wingman's windows are left to the check after the
    activation (its panel lets clicks through then). That check (landing_in) still decides."""
    for info in infos or []:
        if not contains(info.get("kCGWindowBounds") or {}, point):
            continue
        owner = info.get("kCGWindowOwnerPID")
        if owner == own_pid:
            continue
        if pid is None or owner == pid:
            return ""
        if info.get("kCGWindowLayer", 0) or frontmost:
            return (f"another window is on top at that point ({_describe(info)}) and stays there when the app is "
                    "brought forward, so I did not click")
    return ""


def landing(point: tuple[float, float], window: int | None = None, pid: int | None = None) -> tuple[str, str]:
    """landing_in on the window list now. Raises when it cannot be read (the caller refuses the click: it cannot
    tell)."""
    import Quartz

    me = os.getpid()
    if PASSIVE:  # the slower read of every window first: the windows at the point are read last, as close to the
        every = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID)  # press
        if every is not None:
            prune(int(i.get("kCGWindowNumber") or 0) for i in every if i.get("kCGWindowOwnerPID") == me)
    infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
    if infos is None:
        raise RuntimeError("the window list could not be read")
    return landing_in(infos, point, me, PASSIVE, window, pid)
