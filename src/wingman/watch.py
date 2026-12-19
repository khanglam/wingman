"""Watch Khang work: screenshots and mouse-click positions with the window under each click. Never keys or text."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import Quartz
from PIL import Image

from wingman import lib

MAX_FRAMES = 120
BUTTONS = {Quartz.kCGEventLeftMouseDown: "left", Quartz.kCGEventRightMouseDown: "right",
           Quartz.kCGEventOtherMouseDown: "other"}


def _window_at(x: float, y: float) -> tuple[str, str]:
    for i in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []:
        b = i["kCGWindowBounds"]
        if i.get("kCGWindowLayer") == 0 and b["X"] <= x < b["X"] + b["Width"] and b["Y"] <= y < b["Y"] + b["Height"]:
            return i.get("kCGWindowOwnerName") or "", i.get("kCGWindowName") or ""
    return "", ""


def _screen() -> Image.Image | None:
    bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    img = Quartz.CGWindowListCreateImage(bounds, Quartz.kCGWindowListOptionOnScreenOnly,
                                         Quartz.kCGNullWindowID, Quartz.kCGWindowImageDefault)
    if img is None:
        return None
    arr = lib.image_pixels(img)
    h, w = arr.shape[:2]
    windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    pids = {info["kCGWindowOwnerPID"] for info in windows if info.get("kCGWindowLayer") == 0}
    for pid in pids:
        fields = lib.secret_fields(pid, budget_s=0.5 / len(pids))
        lib.mask_fields(arr, bounds.origin.x, bounds.origin.y, bounds.size.width, fields)
    pic = Image.fromarray(arr)
    if w > 1280:
        pic = pic.resize((1280, round(h * 1280 / w)))
    return pic


class Watch:
    def __init__(self, folder: Path, every: float = 3.0):
        self.folder, self.every = Path(folder), every
        self.clicks: list[dict] = []
        self.frames: list[str] = []
        self.clicks_error: str | None = None
        self.frames_error: str | None = None
        self._t0 = 0.0
        self._done = threading.Event()
        self._snap_soon = threading.Event()
        self._loop = None
        self._tap = None
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self._t0 = time.time()
        ready = threading.Event()
        self._threads = [threading.Thread(target=self._clicks, args=(ready,), daemon=True),
                         threading.Thread(target=self._frames, daemon=True)]
        for t in self._threads:
            t.start()
        ready.wait(2)

    def stop(self) -> dict:
        self._done.set()
        self._snap_soon.set()
        if self._tap is not None:
            Quartz.CGEventTapEnable(self._tap, False)
        if self._loop is not None:
            Quartz.CFRunLoopStop(self._loop)
        for t in self._threads:
            t.join(5)
        out = {"seconds": time.time() - self._t0, "clicks": self.clicks, "frames": self.frames}
        if self.clicks_error:
            out["clicks_error"] = self.clicks_error
        if self.frames_error:
            out["frames_error"] = self.frames_error
        return out

    def _on_event(self, proxy, kind, event, refcon):
        if kind in BUTTONS:
            p = Quartz.CGEventGetLocation(event)
            app, title = _window_at(p.x, p.y)
            self.clicks.append({"t": time.time() - self._t0, "x": p.x, "y": p.y, "button": BUTTONS[kind],
                                "app": app, "title": title})
            self._snap_soon.set()
        return event

    def _clicks(self, ready: threading.Event) -> None:
        mask = sum(Quartz.CGEventMaskBit(k) for k in BUTTONS)
        self._tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                            Quartz.kCGEventTapOptionListenOnly, mask, self._on_event, None)
        if self._tap is None:
            self.clicks_error = "could not listen for clicks (Input Monitoring permission?)"
            ready.set()
            return
        if self._done.is_set():
            ready.set()
            return
        self._loop = Quartz.CFRunLoopGetCurrent()
        src = Quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
        Quartz.CFRunLoopAddSource(self._loop, src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(self._tap, True)
        ready.set()
        Quartz.CFRunLoopRun()

    def _frames(self) -> None:
        while not self._done.is_set() and len(self.frames) < MAX_FRAMES:
            if self._snap_soon.wait(self.every):
                if self._done.wait(0.3):
                    break
                self._snap_soon.clear()
            try:
                pic = _screen()
            except lib.MaskingUnavailable as error:
                self.frames_error = str(error)
                continue
            if self._done.is_set():
                break
            if pic is None:
                self.frames_error = "no screen pictures (Screen Recording permission?)"
                continue
            path = self.folder / f"watch-{len(self.frames)}.jpg"
            pic.save(path, "JPEG", quality=70)
            self.frames.append(str(path))
