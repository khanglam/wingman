"""The library: see and act on the Mac. Used by the brain's tools and imported by Wingman's own programs.

Keys go to a process with CGEventPostToPid, so they reach Wingman's Chrome without focus or the cursor
(docs/experiments.md on main, "Background input lane"). A Chrome window must stay uncovered: a hidden one runs
its timers at about a quarter speed.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import Quartz

HOME = Path.home() / ".wingman"
CHROME_PROFILE = HOME / "chrome"

KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26,
    "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "return": 36, "l": 37, "j": 38, "k": 40, "n": 45,
    "m": 46, "tab": 48, "space": 49, "delete": 51, "escape": 53, "left": 123, "right": 124, "down": 125, "up": 126,
}


def chrome_pid() -> int | None:
    out = subprocess.run(["pgrep", "-f", f"user-data-dir={CHROME_PROFILE}"], capture_output=True, text=True).stdout
    for pid in out.split():
        cmd = subprocess.run(["ps", "-o", "command=", "-p", pid], capture_output=True, text=True).stdout
        if "--type=" not in cmd:
            return int(pid)
    return None


def close_chrome() -> None:
    if pid := chrome_pid():
        subprocess.run(["kill", str(pid)])
        for _ in range(50):
            if not chrome_pid():
                return
            time.sleep(0.1)


def open_url(url: str, width: int = 1280, height: int = 800) -> dict:
    """Open `url` in Wingman's own Chrome (its own profile), replacing any page it had open. Returns its window."""
    close_chrome()
    CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
    subprocess.run(["open", "-na", "Google Chrome", "--args", f"--user-data-dir={CHROME_PROFILE}", "--no-first-run",
                    "--no-default-browser-check", f"--window-size={width},{height}", "--window-position=40,40",
                    "--new-window", url])
    for _ in range(100):
        if (w := window()) is not None:
            time.sleep(1.0)
            return window() or w
        time.sleep(0.1)
    raise RuntimeError("Chrome window did not appear")


def window(pid: int | None = None) -> dict | None:
    """The largest normal window of `pid` (default: Wingman's Chrome): {id, pid, x, y, w, h} in points."""
    pid = pid or chrome_pid()
    if pid is None:
        return None
    infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    best = None
    for i in infos:
        if i.get("kCGWindowOwnerPID") != pid or i.get("kCGWindowLayer") != 0:
            continue
        b = i["kCGWindowBounds"]
        w = {"id": i["kCGWindowNumber"], "pid": pid, "x": b["X"], "y": b["Y"], "w": b["Width"], "h": b["Height"]}
        if best is None or w["w"] * w["h"] > best["w"] * best["h"]:
            best = w
    return best


def capture(win: dict | None = None) -> np.ndarray:
    """The window's pixels as an RGB array (retina: two pixels per point)."""
    win = win or window()
    if win is None:
        raise RuntimeError("no window to capture")
    img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, win["id"],
                                         Quartz.kCGWindowImageBoundsIgnoreFraming)
    if img is None:
        raise RuntimeError("capture failed (screen recording permission?)")
    w, h, bpr = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img), Quartz.CGImageGetBytesPerRow(img)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
    arr = np.frombuffer(data, dtype=np.uint8).reshape(h, bpr // 4, 4)[:, :w]
    return arr[:, :, [2, 1, 0]].copy()


def save_png(arr: np.ndarray, path: str | Path, max_width: int | None = None) -> Path:
    from PIL import Image

    im = Image.fromarray(arr)
    if max_width and im.width > max_width:
        im = im.resize((max_width, round(im.height * max_width / im.width)))
    im.save(path)
    return Path(path)


def _post_key(name: str, down: bool, pid: int | None) -> None:
    pid = pid or chrome_pid()
    if pid is None:
        raise RuntimeError("no app to send keys to")
    ev = Quartz.CGEventCreateKeyboardEvent(None, KEYCODES[name], down)
    Quartz.CGEventSetFlags(ev, 0)
    Quartz.CGEventPostToPid(pid, ev)


def key_down(name: str, pid: int | None = None) -> None:
    _post_key(name, True, pid)


def key_up(name: str, pid: int | None = None) -> None:
    _post_key(name, False, pid)


def key(name: str, hold: float = 0.05, pid: int | None = None) -> None:
    key_down(name, pid)
    time.sleep(hold)
    key_up(name, pid)


def release_all(pid: int | None = None) -> None:
    for name in KEYCODES:
        try:
            key_up(name, pid)
        except RuntimeError:
            return


def report(**data) -> None:
    """A program's report to the brain: one JSON line on stdout. Include final=True in the last one."""
    sys.stdout.write(json.dumps(data) + "\n")
    sys.stdout.flush()
