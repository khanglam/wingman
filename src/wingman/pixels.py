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
- Pixel values are sRGB by default (colour-matched from the display's profile inside the capture call), so a
  page's pure red reads (255, 0, 0) and pure green (3, 255, 0). With srgb=False they are the display's raw
  values: pure red read back as (234, 51, 35) and pure green as (117, 251, 76) on the built-in P3 display.
"""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CAPTURE_TIMEOUT_S = 2.0  # a normal capture takes 10-50 ms; the first one in a process up to ~0.2 s
HELPER_START_TIMEOUT_S = 5.0


class CaptureError(RuntimeError):
    """Screen capture is not possible right now (another process is capturing, or the call hung)."""


class CaptureBlocked(CaptureError):
    pass


class CaptureTimeout(CaptureError):
    pass


def cache_root() -> Path:
    """Per-user, machine-wide: never follows WINGMAN_HOME, so processes with different homes (benchmarks, --fresh)
    still see each other's capture lock."""
    for root in (Path.home() / "Library" / "Caches" / "wingman",
                 Path(tempfile.gettempdir()) / f"wingman-{os.getuid()}"):
        try:
            root.mkdir(parents=True, exist_ok=True)
            return root
        except OSError:
            continue
    raise CaptureError("no writable cache directory for the screen capture lock")


def interpreter_key() -> str:
    return hashlib.sha1(os.path.realpath(sys.executable).encode()).hexdigest()[:12]


class CaptureLock:
    """Only one process per executable can capture the screen on macOS 27.2 (docs/experiments.md, "Screen capture
    from more than one process"). As soon as a second process of the same program captures, both block: the
    newcomer gets nothing, the incumbent's captures stall, and it lasts as long as the incumbent lives, even idle.
    All Wingman processes run the same Python, so the first one to capture takes this lock for its lifetime; the
    others capture through a CaptureHelper instead. flock is released by the kernel when the holder exits."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._fd: int | None = None
        self._mutex = threading.Lock()

    @property
    def path(self) -> Path:
        if self._path is None:
            self._path = cache_root() / "locks" / f"capture-{interpreter_key()}.lock"
        return self._path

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
                raise CaptureBlocked(f"another process of this program is capturing the screen ({holder})") from None
            os.ftruncate(fd, 0)
            os.write(fd, f"pid {os.getpid()}: {' '.join(sys.argv)[:200]}".encode())
            self._fd = fd


capture_lock = CaptureLock()
_stuck: set[threading.Thread] = set()
_stuck_mutex = threading.Lock()


def capture(fn, timeout: float | None = None, lock: CaptureLock | None = None):
    """Run one capture call directly so that it can never hang the caller: under the process capture lock, on a
    helper thread, for at most `timeout` seconds. A call that hung stays stuck in its thread; until it returns,
    further calls fail at once instead of piling up more stuck threads."""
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


@dataclass
class RawImage:
    """BGRA pixels as captured, rows padded to bytes_per_row."""

    data: bytes
    width: int
    height: int
    bytes_per_row: int


Rect = tuple[float, float, float, float]


def _cg_image(rect: Rect | None, list_option: int, window_id: int, image_option: int,
              srgb: bool = True) -> RawImage | None:
    import Quartz

    from wingman.capture_helper import image_data

    cg = Quartz.CGWindowListCreateImage(Quartz.CGRectMake(*rect) if rect else Quartz.CGRectNull, list_option,
                                        window_id, image_option)
    return None if cg is None else RawImage(*image_data(cg, srgb))


class CaptureHelper:
    """A child process that captures for us, started from a private copy of the interpreter (a hardlink or a
    symlink does not count as another program; a copy does). Requests and pixels go over its pipes. It exits
    when we do (its stdin closes); its directory is removed at exit, and stale ones are swept on start."""

    def __init__(self, root: Path | None = None):
        self._root = root
        self._proc = None
        self._mutex = threading.Lock()
        self.dir: Path | None = None

    def _prepare(self) -> Path:
        import shutil

        base = (self._root or cache_root()) / "helpers"
        base.mkdir(parents=True, exist_ok=True)
        sweep_stale_helpers(base)
        real = Path(os.path.realpath(sys.executable))
        d = base / str(os.getpid())
        if not (d / "bin" / real.name).exists():
            (d / "bin").mkdir(parents=True, exist_ok=True)
            shutil.copy2(real, d / "bin" / real.name)
            lib = real.parent.parent / "lib"  # the copy finds libpython and the stdlib through ../lib
            if lib.is_dir() and not (d / "lib").exists():
                (d / "lib").symlink_to(lib)
        self.dir = d
        return d / "bin" / real.name

    def _start(self) -> None:
        import atexit
        import subprocess

        exe = self._prepare()
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p and os.path.isdir(p)),
                   PYTHONNOUSERSITE="1")
        self._proc = subprocess.Popen([str(exe), "-m", "wingman.capture_helper"], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, env=env)
        atexit.register(self.close)

    def image(self, rect: Rect | None, list_option: int, window_id: int, image_option: int, srgb: bool = True,
              timeout: float | None = None) -> RawImage | None:
        import json

        with self._mutex:
            limit = CAPTURE_TIMEOUT_S if timeout is None else timeout
            if self._proc is None or self._proc.poll() is not None:
                self._start()
                limit = max(limit, HELPER_START_TIMEOUT_S)  # the first request also waits for the imports
            req = {"rect": list(rect) if rect else None, "list": int(list_option), "wid": int(window_id),
                   "img": int(image_option), "srgb": bool(srgb)}
            try:
                self._proc.stdin.write(json.dumps(req).encode() + b"\n")
                self._proc.stdin.flush()
                deadline = time.monotonic() + limit
                head = json.loads(self._read_line(deadline))
                data = self._read_exact(head.get("n", 0), deadline)
            except (OSError, ValueError, CaptureTimeout) as e:
                self._kill()
                raise e if isinstance(e, CaptureTimeout) else CaptureError(f"capture helper failed: {e}") from e
        if not head.get("ok"):
            raise CaptureError(f"capture helper: {head.get('err')}")
        if not head.get("n"):
            return None
        return RawImage(data, head["w"], head["h"], head["bpr"])

    def _read_line(self, deadline: float) -> bytes:
        buf = b""
        while not buf.endswith(b"\n"):
            buf += self._read_some(1, deadline)
        return buf

    def _read_exact(self, n: int, deadline: float) -> bytes:
        chunks, got = [], 0
        while got < n:
            chunk = self._read_some(min(n - got, 1 << 20), deadline)
            chunks.append(chunk)
            got += len(chunk)
        return b"".join(chunks)

    def _read_some(self, n: int, deadline: float) -> bytes:
        import select

        fd = self._proc.stdout.fileno()
        wait = deadline - time.monotonic()
        if wait <= 0 or not select.select([fd], [], [], wait)[0]:
            raise CaptureTimeout("the capture helper did not answer in time")
        chunk = os.read(fd, n)
        if not chunk:
            raise CaptureError("the capture helper exited")
        return chunk

    def _kill(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.kill()
        self._proc = None

    def close(self) -> None:
        import shutil

        self._kill()
        if self.dir is not None:
            shutil.rmtree(self.dir, ignore_errors=True)


def sweep_stale_helpers(base: Path) -> None:
    """Remove helper copies left behind by processes that are gone."""
    import shutil

    for d in base.iterdir() if base.is_dir() else []:
        if d.name.isdigit() and int(d.name) != os.getpid() and not _alive(int(d.name)):
            shutil.rmtree(d, ignore_errors=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class CaptureRouter:
    """Captures directly while this process holds the capture lock (no overhead), otherwise through its helper:
    when another Wingman holds the lock, or when a direct call hung (some other process of this program captures
    without the lock). Set WINGMAN_CAPTURE_HELPER=0 to refuse instead of using a helper."""

    def __init__(self, lock: CaptureLock | None = None, helper: CaptureHelper | None = None, direct=None):
        self.lock = lock or capture_lock
        self.helper = helper or CaptureHelper()
        self._direct = direct or _cg_image
        self.mode: str | None = None  # "direct" / "helper", decided on the first capture
        self.reason = ""

    def helper_allowed(self) -> bool:
        return os.environ.get("WINGMAN_CAPTURE_HELPER", "1") != "0"

    def image(self, rect: Rect | None, list_option: int, window_id: int, image_option: int, srgb: bool = True,
              timeout: float | None = None) -> RawImage | None:
        args = (rect, list_option, window_id, image_option, srgb)
        if self.mode != "helper":
            try:
                result = capture(lambda: self._direct(*args), timeout, self.lock)
                self.mode = "direct"
                return result
            except CaptureBlocked as e:
                if not self.helper_allowed():
                    raise CaptureBlocked(f"{e}; macOS lets only one process per program capture at a time, so "
                                         "stop that one first") from None
                self.mode, self.reason = "helper", str(e)
            except CaptureTimeout as e:
                if not self.helper_allowed() or self.mode == "direct":
                    raise  # we did capture directly before: a stall now is not someone else holding the screen
                self.mode, self.reason = "helper", f"direct capture hung ({e})"
        return self.helper.image(*args, timeout=timeout)


router = CaptureRouter()


def window_image(rect: Rect | None, list_option: int, window_id: int, image_option: int, srgb: bool = True,
                 timeout: float | None = None) -> RawImage | None:
    """CGWindowListCreateImage(rect, list_option, window_id, image_option) as BGRA pixels, through the router: never
    hangs, and works while another Wingman process holds the screen capture. srgb=True (the default) returns sRGB,
    so colours match what a page specifies on any display; srgb=False returns the display's own values."""
    return router.image(rect, list_option, window_id, image_option, srgb, timeout)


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
    """Captures one window of app `pid` (the first normal window, or the one whose title starts with `title`).
    follow: once found, that window and no other, by its window number, whatever its title becomes (a page that
    navigates, a title that goes empty); `name` is its title as of the last capture."""

    def __init__(self, pid: int, title: str | None = None, nominal: bool = False, srgb: bool = True,
                 follow: bool = False):
        """srgb=False: the display's own colour values (as captured), not converted to sRGB."""
        self.pid = pid
        self.title = title
        self.nominal = nominal
        self.srgb = srgb
        self.follow = follow
        self.name: str | None = None
        self._wid: int | None = None
        self._chromium: bool | None = None

    def window(self) -> tuple[int, tuple[float, float, float, float]] | None:
        """(window id, (x, y, w, h) in points) of the target window if it is on screen, else None."""
        import Quartz

        infos = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
        followed = self._wid if self.follow else None
        for info in infos or []:
            if info.get("kCGWindowOwnerPID") != self.pid or info.get("kCGWindowLayer") != 0:
                continue
            if followed is not None:
                if int(info.get("kCGWindowNumber") or 0) != followed:
                    continue
            else:
                b = info.get("kCGWindowBounds") or {}
                if b.get("Width", 0) < 50 or b.get("Height", 0) < 50:
                    continue
                if self.title is not None and not str(info.get("kCGWindowName") or "").startswith(self.title):
                    continue
            b = info.get("kCGWindowBounds") or {}
            self._wid = int(info["kCGWindowNumber"])
            self.name = str(info.get("kCGWindowName") or "")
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
        options = Quartz.kCGWindowImageBoundsIgnoreFraming
        if self.nominal:
            options |= Quartz.kCGWindowImageNominalResolution
        raw = window_image(region, Quartz.kCGWindowListOptionIncludingWindow, wid, options, self.srgb)
        if raw is None:
            return None
        rgb = to_rgb(raw.data, raw.width, raw.height, raw.bytes_per_row)
        x, y, fw, fh = region or frame
        return WindowFrame(rgb, x, y, fw, fh, time.monotonic(), self._is_chromium() and self.fully_covered(wid, frame))

    def _is_chromium(self) -> bool:
        if self._chromium is None:
            from AppKit import NSRunningApplication

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(self.pid)
            self._chromium = app is not None and str(app.bundleIdentifier() or "") in CHROMIUM_BUNDLES
        return self._chromium
