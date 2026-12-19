"""The library: see and act on the Mac. Used by the brain's tools and imported by Wingman's own programs.

Keys go to a process with CGEventPostToPid, so they reach Wingman's Chrome without focus or the cursor
(docs/experiments.md on main, "Background input lane"). A Chrome window must stay uncovered: a hidden one runs
its timers at about a quarter speed.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

import numpy as np
import Quartz

HOME = Path.home() / ".wingman"
SETTINGS = Path.home() / ".config" / "wingman" / "settings.json"
YIELD_S = 1.0  # Wingman waits until Khang has not typed or moved the mouse for this long
CHROME_PROFILE = HOME / "chrome"
# Only loop-owned tools install a cancellation check. Standalone programs use normal sleeps.
interrupt = ContextVar("interrupt", default=None)


def _pause(seconds: float, *, holding_key: bool = False) -> None:
    check = interrupt.get()
    if check is None and not holding_key:
        time.sleep(seconds)
        return
    end = time.monotonic() + seconds
    while True:
        if check:
            check()
        if holding_key and human_idle() < YIELD_S:
            release_all()
            raise RuntimeError("Key hold interrupted by user input")
        left = end - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(left, 0.05))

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
            _pause(0.1)


def open_url(url: str, width: int = 1280, height: int = 800) -> dict:
    """Open `url` in Wingman's own Chrome (its own profile), replacing any page it had open. Returns its window."""
    global _app
    _app = None
    close_chrome()
    CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
    subprocess.run(["open", "-na", "Google Chrome", "--args", f"--user-data-dir={CHROME_PROFILE}", "--no-first-run",
                    "--no-default-browser-check", f"--window-size={width},{height}", "--window-position=40,40",
                    "--new-window", url])
    for _ in range(100):
        if (pid := chrome_pid()) and (w := window(pid)) is not None:
            _pause(1.0)
            return window(pid) or w
        _pause(0.1)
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
        _pause(0.1)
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


def front_window() -> dict:
    """Select the frontmost regular window behind Wingman's non-activating panel."""
    global _app
    for info in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []:
        pid = info.get("kCGWindowOwnerPID")
        if not pid or pid == os.getpid() or info.get("kCGWindowLayer") != 0:
            continue
        _app = pid
        return {**_bounds(info), "app": info.get("kCGWindowOwnerName", "")}
    raise RuntimeError("No application window is visible")


def _bounds(info) -> dict:
    b = info["kCGWindowBounds"]
    return {"id": info["kCGWindowNumber"], "pid": info["kCGWindowOwnerPID"],
            "x": b["X"], "y": b["Y"], "w": b["Width"], "h": b["Height"]}


def window(pid: int | None = None) -> dict | None:
    """The frontmost normal window of `pid` (default: the app from lib.app, else Wingman's Chrome): {id, pid, x, y,
    w, h} in points."""
    pid = pid or _app or chrome_pid()
    if pid is None:
        return None
    infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    return next((_bounds(i) for i in infos if i.get("kCGWindowOwnerPID") == pid
                 and i.get("kCGWindowLayer") == 0), None)


@lru_cache(maxsize=4)
def _color_transform(source: bytes, target: str):
    from PIL import ImageCms

    if target not in ("sRGB", "Display P3"):
        raise ValueError("Use sRGB or Display P3")
    profile = ImageCms.getOpenProfile(io.BytesIO(source))
    destination = f"/System/Library/ColorSync/Profiles/{target}.icc"
    if target == "sRGB":
        destination = ImageCms.createProfile("sRGB")
    return ImageCms.buildTransform(profile, destination, "RGB", "RGB")


def convert_rgb(pixels: np.ndarray, source: bytes, target: str) -> np.ndarray:
    """Map captured RGB bytes from their embedded ICC profile to the controller's training space."""
    from PIL import Image, ImageCms

    result = ImageCms.applyTransform(Image.fromarray(pixels), _color_transform(source, target))
    return np.array(result)


def capture(win: dict | None = None, hide_secrets: bool = False, *, profile: str | None = None) -> np.ndarray:
    """The window's pixels as an RGB array (retina: two pixels per point). hide_secrets blacks out password
    fields (slower: it reads the app's accessibility tree)."""
    win = win or window()
    if win is None:
        raise RuntimeError("no window to capture")
    img = Quartz.CGWindowListCreateImage(Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, win["id"],
                                         Quartz.kCGWindowImageBoundsIgnoreFraming)
    if img is None:
        raise RuntimeError("capture failed (screen recording permission?)")
    arr = image_pixels(img)
    if profile is not None:
        source = Quartz.CGColorSpaceCopyICCData(Quartz.CGImageGetColorSpace(img))
        if not source:
            raise RuntimeError("Window capture has no ICC profile")
        arr = convert_rgb(arr, bytes(source), profile)
    if hide_secrets:
        mask_fields(arr, win["x"], win["y"], win["w"], secret_fields(win["pid"]))
    return arr


def image_pixels(img) -> np.ndarray:
    """Copy a window or display image from Quartz BGRA storage into RGB."""
    w, h, bpr = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img), Quartz.CGImageGetBytesPerRow(img)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
    arr = np.frombuffer(data, dtype=np.uint8).reshape(h, bpr // 4, 4)[:, :w][:, :, [2, 1, 0]].copy()
    return arr


def mask_fields(arr, left, top, width, fields):
    scale = arr.shape[1] / width
    for x, y, w, h in fields:
        x0, y0 = round((x - left) * scale), round((y - top) * scale)
        x1, y1 = round((x + w - left) * scale), round((y + h - top) * scale)
        arr[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = 0


class MaskingUnavailable(RuntimeError):
    """The captured pixels must not be saved or sent."""


def secret_fields(pid: int, budget_s: float = 0.5) -> list[tuple]:
    """Screen frames (points) of the password fields in the app's windows."""
    import ApplicationServices as AX

    if not AX.AXIsProcessTrusted():
        raise MaskingUnavailable("Enable Accessibility so Wingman can check for password fields.")

    def get(el, attr):
        err, val = AX.AXUIElementCopyAttributeValue(el, attr, None)
        if err in (AX.kAXErrorCannotComplete, AX.kAXErrorAPIDisabled, AX.kAXErrorInvalidUIElement):
            raise MaskingUnavailable("Accessibility could not inspect the window. Screenshot withheld.")
        return val if err == 0 else None

    root = AX.AXUIElementCreateApplication(pid)
    AX.AXUIElementSetMessagingTimeout(root, max(0.01, budget_s))
    AX.AXUIElementSetAttributeValue(root, "AXManualAccessibility", True)  # Chrome builds its web tree on request
    out, todo, end = [], [root], time.monotonic() + budget_s
    while todo:
        if time.monotonic() >= end:
            raise MaskingUnavailable("Password field check timed out. Screenshot withheld.")
        el = todo.pop()
        if get(el, "AXSubrole") == "AXSecureTextField" or get(el, "AXRole") == "AXSecureTextField":
            pos, size = get(el, "AXPosition"), get(el, "AXSize")
            if pos is None or size is None:
                raise MaskingUnavailable("Cannot locate a password field. Screenshot withheld.")
            located, p = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None)
            measured, z = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
            if not located or not measured:
                raise MaskingUnavailable("Cannot locate a password field. Screenshot withheld.")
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
    if not (0 <= x < win["w"] and 0 <= y < win["h"]):
        raise ValueError("Click must be inside the observed window")
    wait_for_khang()
    target = NSRunningApplication.runningApplicationWithProcessIdentifier_(win["pid"])
    if target is None or window() != win:
        raise RuntimeError("Target changed while waiting. Inspect the window again.")
    target.activateWithOptions_(0)
    _pause(0.15)

    def check_target():
        if check := interrupt.get():
            check()
        if not target.isActive() or window() != win or human_idle() < YIELD_S:
            raise RuntimeError("Window or input changed during click. Inspect the target again.")

    def cursor():
        return tuple(Quartz.CGEventGetLocation(Quartz.CGEventCreate(None)))

    check_target()
    back = cursor()
    at = (win["x"] + x, win["y"] + y)
    kinds = {"left": (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft),
             "right": (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight)}
    down, up, btn = kinds[button]
    try:
        Quartz.CGWarpMouseCursorPosition(at)
        for n in (1, 2) if double else (1,):
            if n == 2:
                check_target()
            events = [Quartz.CGEventCreateMouseEvent(None, kind, at, btn) for kind in (down, up)]
            for ev in events:
                Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, n)
            Quartz.CGEventPost(Quartz.kCGSessionEventTap, events[0])
            try:
                _pause(0.03)
            finally:
                Quartz.CGEventPost(Quartz.kCGSessionEventTap, events[1])
            _pause(0.03)
    finally:
        # A user who moved the pointer during the click owns its new position.
        if cursor() == at:
            Quartz.CGWarpMouseCursorPosition(back)


def type_text(text: str, pid: int | None = None) -> None:
    """Type text into the target app in the background (no cursor, no focus needed)."""
    pid = _target(pid)
    for index, ch in enumerate(text):
        wait_for_khang(pid, typing=bool(index))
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


def wait_for_khang(pid: int | None = None, *, typing: bool = False) -> None:
    """Yield: no input from Wingman while Khang is typing or moving the mouse."""
    if check := interrupt.get():
        check()
    idle = human_idle()
    if idle >= YIELD_S:
        return
    release_all()
    if typing:
        raise RuntimeError("Typing interrupted by user input. Inspect the field before continuing.")
    before = window(pid)
    while idle < YIELD_S:
        _pause(YIELD_S - idle + 0.05)
        idle = human_idle()
    if before is None or window(pid) != before:
        raise RuntimeError("Target changed while waiting. Inspect the window again.")


def _target(pid: int | None) -> int:
    pid = pid or _app or chrome_pid()
    if pid is None:
        raise RuntimeError("no app to send input to: call lib.app(name) or lib.open_url(url) first")
    return pid


_key_lock = threading.RLock()
_held_keys: set[tuple[int, str]] = set()


def _post_key(name: str, down: bool, pid: int) -> None:
    ev = Quartz.CGEventCreateKeyboardEvent(None, KEYCODES[name], down)
    Quartz.CGEventSetFlags(ev, 0)
    Quartz.CGEventPostToPid(pid, ev)


def key_down(name: str, pid: int | None = None) -> int:
    """Press a key and return the PID that must receive its release."""
    target = _target(pid)
    if name not in KEYCODES:
        raise ValueError("Unknown key")
    wait_for_khang(target)
    with _key_lock:
        if check := interrupt.get():
            check()
        # The parent can release a controller's exact keys even after a forced exit.
        if directory := os.getenv("WINGMAN_KEY_DIR"):
            (Path(directory) / f"{target}-{name}").touch()
        _held_keys.add((target, name))
        _post_key(name, True, target)
        return target


def key_up(name: str, pid: int | None = None) -> None:
    with _key_lock:
        owners = [owner for owner, key in _held_keys if key == name]
        if not owners or (pid is not None and pid not in owners):
            return
        target = owners[0] if pid is None and len(owners) == 1 else _target(pid)
        if target not in owners:
            raise RuntimeError("Ambiguous key owner. Specify the target PID.")
        _post_key(name, False, target)
        _held_keys.discard((target, name))
        if directory := os.getenv("WINGMAN_KEY_DIR"):
            (Path(directory) / f"{target}-{name}").unlink(missing_ok=True)


def key(name: str, hold: float = 0.05, pid: int | None = None) -> None:
    target = key_down(name, pid)
    try:
        _pause(hold, holding_key=True)
    finally:
        key_up(name, target)


def release_all(pid: int | None = None) -> None:
    with _key_lock:
        for owner, name in list(_held_keys):
            if pid is None or owner == pid:
                key_up(name, owner)


def release_child_keys(directory: Path) -> None:
    """Run after the subprocess exits. Never guess the target from the focused app."""
    for marker in directory.iterdir():
        owner, _, name = marker.name.partition("-")
        if owner.isdecimal() and 0 < int(owner) < 2**31 and name in KEYCODES:
            _post_key(name, False, int(owner))
            marker.unlink(missing_ok=True)


HELPER = "openai/gpt-5.4-mini"


def settings() -> dict:
    """Khang's settings (model, talk key, speech, whether pictures may go to a cloud model)."""
    return json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {}


def pictures_allowed() -> bool:
    return settings().get("cloud_pictures", True) is not False


def ask(prompt: str, model: str = HELPER, image=None) -> str:
    """Ask a model one question (optionally about a picture: an RGB array or a file path). Returns its answer."""
    from wingman.model import ask as call
    from wingman.model import image_part

    if image is not None and not pictures_allowed():
        raise PermissionError("Khang's setting keeps pictures on the Mac")
    content = [{"type": "text", "text": prompt}] + ([image_part(image)] if image is not None else [])
    return call(model, [{"role": "user", "content": content}], max_tokens=4000).get("content") or ""


def report(**data) -> None:
    """A program's report to the brain: one JSON line on stdout. Include final=True in the last one."""
    sys.stdout.write(json.dumps(data) + "\n")
    sys.stdout.flush()
