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
SETTINGS = Path.home() / ".config" / "wingman" / "settings.json"
YIELD_S = 1.0  # Wingman waits until Khang has not typed or moved the mouse for this long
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


_app: int | None = None
_launched: set[int] = set()  # apps this process started; closed with close_opened() when the session ends


def app(name: str) -> dict:
    """Work in the app called `name` (opened if it is not running): later calls default to its front window."""
    global _app
    from AppKit import NSWorkspace

    def find() -> int | None:  # the window list is live; NSWorkspace's app list only updates with a run loop
        infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
        return next((i["kCGWindowOwnerPID"] for i in infos if i.get("kCGWindowLayer") == 0
                     and (i.get("kCGWindowOwnerName") or "").lower() == name.lower()), None)

    started = not any((a.localizedName() or "").lower() == name.lower()
                      for a in NSWorkspace.sharedWorkspace().runningApplications())
    if started:
        subprocess.run(["open", "-a", name], check=True)
    for _ in range(100):
        if (pid := find()) is not None:
            _app = pid
            if started:
                _launched.add(pid)
            if (w := window(pid)) is not None:
                return w
        time.sleep(0.1)
    raise RuntimeError(f"no window of {name}")


def close_opened() -> None:
    """Close what Wingman opened: its own Chrome and any app it started. Never Khang's windows."""
    from AppKit import NSRunningApplication

    close_chrome()
    for pid in _launched:
        a = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if a is not None:
            a.terminate()
    _launched.clear()


def window(pid: int | None = None) -> dict | None:
    """The largest normal window of `pid` (default: the app from lib.app, else Wingman's Chrome): {id, pid, x, y,
    w, h} in points."""
    pid = pid or _app or chrome_pid()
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


def capture(win: dict | None = None, hide_secrets: bool = False) -> np.ndarray:
    """The window's pixels as an RGB array (retina: two pixels per point). hide_secrets blacks out password
    fields (slower: it reads the app's accessibility tree)."""
    win = win or window()
    if win is None:
        raise RuntimeError("no window to capture")
    img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, win["id"],
                                         Quartz.kCGWindowImageBoundsIgnoreFraming)
    if img is None:
        raise RuntimeError("capture failed (screen recording permission?)")
    w, h, bpr = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img), Quartz.CGImageGetBytesPerRow(img)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
    arr = np.frombuffer(data, dtype=np.uint8).reshape(h, bpr // 4, 4)[:, :w][:, :, [2, 1, 0]].copy()
    if hide_secrets:
        scale = w / win["w"]
        for x, y, fw, fh in secret_fields(win["pid"]):
            x0, y0 = max(0, round((x - win["x"]) * scale)), max(0, round((y - win["y"]) * scale))
            arr[y0:round(y0 + fh * scale), x0:round(x0 + fw * scale)] = 0
    return arr


def secret_fields(pid: int, budget_s: float = 0.5) -> list[tuple]:
    """Screen frames (points) of the password fields in the app's windows."""
    import ApplicationServices as AX

    def get(el, attr):
        err, val = AX.AXUIElementCopyAttributeValue(el, attr, None)
        return val if err == 0 else None

    root = AX.AXUIElementCreateApplication(pid)
    AX.AXUIElementSetAttributeValue(root, "AXManualAccessibility", True)  # Chrome builds its web tree on request
    out, todo, end = [], [root], time.time() + budget_s
    while todo and time.time() < end:
        el = todo.pop()
        if get(el, "AXSubrole") == "AXSecureTextField" or get(el, "AXRole") == "AXSecureTextField":
            pos, size = get(el, "AXPosition"), get(el, "AXSize")
            if pos is not None and size is not None:
                _, p = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None)
                _, z = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
                out.append((p.x, p.y, z.width, z.height))
            continue
        todo.extend(get(el, "AXChildren") or [])
    return out


def click(x: float, y: float, button: str = "left", double: bool = False) -> None:
    """Click at (x, y) in points inside the target window. This uses the real cursor: the app comes to the front
    and the cursor goes back where Khang left it."""
    from AppKit import NSRunningApplication

    win = window()
    if win is None:
        raise RuntimeError("no window to click in")
    wait_for_khang()
    NSRunningApplication.runningApplicationWithProcessIdentifier_(win["pid"]).activateWithOptions_(0)
    time.sleep(0.15)
    back = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    at = (win["x"] + x, win["y"] + y)
    kinds = {"left": (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft),
             "right": (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight)}
    down, up, btn = kinds[button]
    Quartz.CGWarpMouseCursorPosition(at)
    for n in (1, 2) if double else (1,):
        for kind in (down, up):
            ev = Quartz.CGEventCreateMouseEvent(None, kind, at, btn)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n)
            Quartz.CGEventPost(Quartz.kCGSessionEventTap, ev)
            time.sleep(0.03)
    Quartz.CGWarpMouseCursorPosition(back)


def type_text(text: str, pid: int | None = None) -> None:
    """Type text into the target app in the background (no cursor, no focus needed)."""
    pid = _target(pid)
    for ch in text:
        wait_for_khang()
        for down in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(ev, len(ch.encode("utf-16-le")) // 2, ch)
            Quartz.CGEventPostToPid(pid, ev)
        time.sleep(0.01)


def save_png(arr: np.ndarray, path: str | Path, max_width: int | None = None) -> Path:
    from PIL import Image

    im = Image.fromarray(arr)
    if max_width and im.width > max_width:
        im = im.resize((max_width, round(im.height * max_width / im.width)))
    im.save(path)
    return Path(path)


def human_idle() -> float:
    """Seconds since Khang last typed, clicked or moved the mouse (hardware input only, not Wingman's)."""
    return Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateHIDSystemState,
                                                          Quartz.kCGAnyInputEventType)


def wait_for_khang() -> None:
    """Yield: no input from Wingman while Khang is typing or moving the mouse."""
    while (idle := human_idle()) < YIELD_S:
        time.sleep(YIELD_S - idle + 0.05)


def _target(pid: int | None) -> int:
    pid = pid or _app or chrome_pid()
    if pid is None:
        raise RuntimeError("no app to send input to: call lib.app(name) or lib.open_url(url) first")
    return pid


def _post_key(name: str, down: bool, pid: int | None) -> None:
    pid = _target(pid)
    if down:
        wait_for_khang()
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


HELPER = "openai/gpt-5.4-mini"


def settings() -> dict:
    """Khang's settings (model, talk key, speech, whether pictures may go to a cloud model)."""
    return json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {}


def pictures_allowed() -> bool:
    return settings().get("cloud_pictures", True) is not False


def ask(prompt: str, model: str = HELPER, image=None) -> str:
    """Ask a model one question (optionally about a picture: an RGB array or a file path). Returns its answer."""
    from wingman.model import ask as call, image_part

    if image is not None and not pictures_allowed():
        raise PermissionError("Khang's setting keeps pictures on the Mac")
    content = [{"type": "text", "text": prompt}] + ([image_part(image)] if image is not None else [])
    return call(model, [{"role": "user", "content": content}], max_tokens=4000).get("content") or ""


def report(**data) -> None:
    """A program's report to the brain: one JSON line on stdout. Include final=True in the last one."""
    sys.stdout.write(json.dumps(data) + "\n")
    sys.stdout.flush()
