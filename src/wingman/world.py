"""The target app as skills see it: read what is on screen, find things, act, wait for a change.

Saved skills (recorded macros and model-written routines) run against a `World` instead of asking a model
what to do at every step, which is what makes them fast. Every action still goes through the ActionRunner, so
the safety gate, the kill switch and the "never touch Wingman's own console" rule apply to skills as well.

A skill may run for hours (a game, a long queue), so what stops it is lack of progress, not a fixed cap: a
watchdog halts it when many actions in a row, or a long stretch of time, leave the app exactly as it was. The
budget is only a generous safety valve. A skill can declare progress the app's state does not show (w.progress).
"""

from __future__ import annotations

import contextlib
import math
import os
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable

from wingman.actions import Action

TRACE_CAP, NOTES_CAP = 2000, 500


class Capped(list):
    """A list that keeps only its newest `cap` items as it grows (appends only; slicing and indexing as a list)."""

    def __init__(self, cap: int, items=()):
        super().__init__(items)
        self.cap = cap

    def append(self, item) -> None:
        super().append(item)
        if len(self) > self.cap:
            del self[: len(self) - self.cap]
from wingman.grounding import find_key
from wingman.perception import Element, Observation, element_line
from wingman.runner import succeeded


class Halt(BaseException):
    """The skill must stop now: you pressed stop, said something new, denied an action, a budget ran out, or it
    stalled. A BaseException so that `except Exception` inside model-written code cannot swallow it.
    by_user=False marks a stop that is the skill's own doing (a budget, a stall): worth a repair."""

    def __init__(self, reason: str = "", by_user: bool = True):
        super().__init__(reason)
        self.by_user = by_user


class Finished(BaseException):
    """The skill ended itself with w.done(...) or w.fail(...)."""

    def __init__(self, success: bool, summary: str):
        super().__init__(summary)
        self.success = success
        self.summary = summary


@dataclass
class Budget:
    """Safety valves for one run, not the stop rule (that is the stall watchdog). 0 = unlimited."""

    max_actions: int = 100_000
    max_seconds: float = 8 * 3600.0
    stall_actions: int = 8       # this many actions in a row that leave the app unchanged = stalled
    stall_seconds: float = 20.0  # the app unchanged this long, actions or not = stalled (only a deliberate sleep,
                                 # w.wait, extends this; waiting for a text or a change on a still screen does not)
    compute_seconds: float = 30.0  # a routine computing this long without reading the screen = stalled
    max_sleep_seconds: float = 120.0  # how far w.wait may extend the still-screen allowance past the last change


def fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"


@dataclass(frozen=True)
class Locator:
    """Finds the same element again on a later screen: by role and label, then by order among its twins."""

    role: str
    label: str = ""
    index: int = 0

    def to_dict(self) -> dict:
        return {"role": self.role, "label": self.label, "index": self.index}

    @classmethod
    def from_dict(cls, d: dict) -> "Locator":
        return cls(str(d.get("role", "")), str(d.get("label", "")), int(d.get("index", 0)))


def locator_for(obs: Observation, el: Element) -> Locator:
    twins = [e for e in obs.elements if e.role == el.role and e.label == el.label]
    index = next((i for i, e in enumerate(twins) if e is el or e.id == el.id), 0)
    return Locator(el.role, el.label, index)


def locate(obs: Observation, loc: Locator) -> Element | None:
    twins = [e for e in obs.elements if e.role == loc.role and e.label == loc.label]
    return twins[loc.index] if loc.index < len(twins) else None


def relocate(obs: Observation, el: "El") -> Element | None:
    """The element `el` (read earlier) on a newer screen: same role and label, nearest to where it was. Position
    beats order, because unlabeled twins (empty board squares, blank fields) shift order as they fill in."""
    twins = [e for e in obs.elements if e.role == el.locator.role and e.label == el.locator.label]
    return min(twins, key=lambda e: (e.center[0] - el.x) ** 2 + (e.center[1] - el.y) ** 2, default=None)


GUESSED_WAIT = 10.0  # s: the longest wait_for for a text never seen on screen
REVIEW_MAX = 600.0  # s: the longest gap between progress reviews of a routine that is doing fine
MAX_GRID_CELLS = 40_000  # w.pixels samples coarser than one cell per point above this

# Colours by name, by hue, saturation and value, so a shade or another colour space still counts: sRGB red, and the
# same red read in the display's colour space as (234, 51, 35), are both "red". Hue bins in degrees.
COLOR_NAMES = ("red", "orange", "yellow", "green", "cyan", "blue", "purple", "pink", "white", "black", "grey")
COLOR_ALIASES = {"gray": "grey", "magenta": "purple", "violet": "purple"}
_HUE_EDGES = (15, 40, 70, 170, 200, 260, 315, 345)
_HUE_NAMES = (0, 1, 2, 3, 4, 5, 6, 7, 0)  # the bins between the edges, red again above 345
DARK, PALE, BRIGHT = 51, 64, 217  # value below DARK: black; saturation below PALE: white (above BRIGHT) or grey
_LUT = None  # name index for every colour at 5 bits per channel: a search is one table lookup per pixel


def _classify(rgb):
    """COLOR_NAMES index per pixel, computed from hue, saturation and value (numpy, any shape ... x 3)."""
    import numpy as np

    px = rgb.astype(np.int32)
    r, g, b = px[..., 0], px[..., 1], px[..., 2]
    mx, mn = px.max(axis=-1), px.min(axis=-1)
    d = (mx - mn).astype(np.float32)
    safe = np.where(d == 0, 1.0, d)
    hue = np.where(mx == r, ((g - b) / safe) % 6, np.where(mx == g, (b - r) / safe + 2, (r - g) / safe + 4)) * 60
    labels = np.asarray(_HUE_NAMES, dtype=np.uint8)[np.digitize(hue, _HUE_EDGES)]
    sat = (mx - mn) * 255 // np.maximum(mx, 1)
    labels = np.where(sat < PALE, np.where(mx > BRIGHT, 8, 10), labels).astype(np.uint8)
    labels[mx < DARK] = 9
    return labels


def color_labels(rgb=None, planes=None):
    """One COLOR_NAMES index per pixel (numpy uint8 array), through a table of 32,768 colours made once. planes:
    the three channels as contiguous arrays, when the caller has them (faster than the interleaved array)."""
    import numpy as np

    global _LUT
    if _LUT is None:
        levels = np.arange(32, dtype=np.int32) * 8 + 4  # the middle of each 5-bit step
        grid = np.stack(np.meshgrid(levels, levels, levels, indexing="ij"), axis=-1)
        _LUT = _classify(grid).ravel()
    r, g, b = planes if planes is not None else (rgb[..., 0], rgb[..., 1], rgb[..., 2])
    index = (r >> 3).astype(np.uint16) << 10
    index |= (g >> 3).astype(np.uint16) << 5
    index |= b >> 3
    return _LUT[index]


def color_key(colors) -> str:
    """A search's colour argument as one readable key: '"green"', '(0, 255, 0)', '"red" or (255, 18, 18)'."""
    return " or ".join(f'"{c}"' if isinstance(c, str) else f"({', '.join(str(int(v)) for v in c)})"
                       for c in _colors(colors))


def _colors(colors) -> list:
    if isinstance(colors, str) or (len(colors) == 3 and not isinstance(colors[0], (str, tuple, list))):
        return [colors]
    return list(colors)


def _name_index(name: str) -> int:
    key = COLOR_ALIASES.get(name.strip().lower(), name.strip().lower())
    if key not in COLOR_NAMES:
        raise ValueError(f"unknown colour {name!r}; use one of {', '.join(COLOR_NAMES)}, or (r, g, b)")
    return COLOR_NAMES.index(key)


class PixelGrid:
    """What w.pixels returns: a captured rectangle of the app's window, with searches in screen points.

    The searches run in numpy inside Wingman (a few milliseconds for a 480x360 area, where a Python loop over
    tuples took tens), at full resolution. Nothing numpy is reachable from routine code: the array lives in an
    underscore slot the validator forbids, and every method returns plain ints, floats, tuples and lists. `rows`
    (tuples of (r, g, b), one per point, coarser for big areas) is built only when asked for. A colour is a name
    ("green": by hue, so any shade and colour space) or (r, g, b) matched within `tol` per channel (default 60;
    captures are sRGB, within 3 of the page's colour as measured); every search takes one colour or a list, so
    "red here or red there" is one scan. Each search is reported to `seen` (the World's pixel grounding)."""

    __slots__ = ("x", "y", "step", "_rgb", "_scale", "_rows", "_labels", "_planes", "_seen")

    def __init__(self, x: float, y: float, step: float, rgb, scale: float = 1.0, seen=None):
        self.x, self.y, self.step = float(x), float(y), float(step)
        self._rgb, self._scale, self._rows, self._labels, self._seen = rgb, float(scale) or 1.0, None, None, seen
        self._planes = None

    @property
    def _stride(self) -> int:
        return max(1, round(self.step * self._scale))

    @property
    def rows(self) -> tuple:
        if self._rows is None:
            s = self._stride
            self._rows = tuple(tuple(tuple(px) for px in row) for row in self._rgb[::s, ::s].tolist())
        return self._rows

    @property
    def width(self) -> int:
        return -(-self._rgb.shape[1] // self._stride) if self._rgb.size else 0

    @property
    def height(self) -> int:
        return -(-self._rgb.shape[0] // self._stride) if self._rgb.size else 0

    def at(self, x: float, y: float) -> tuple[int, int, int]:
        """Colour at a screen point inside the grid."""
        h, w = self._rgb.shape[:2]
        iy = min(max(int((float(y) - self.y) * self._scale), 0), h - 1)
        ix = min(max(int((float(x) - self.x) * self._scale), 0), w - 1)
        r, g, b = self._rgb[iy, ix]
        return int(r), int(g), int(b)

    def _mask(self, colors, tol):
        """Where the colours are, at full resolution. The channels are split into contiguous planes once per grid,
        and each exact colour is one unsigned compare per channel: lo <= v <= hi is (v - lo) <= hi - lo with
        wraparound (0.1 ms for 960x720 px, where an int16 copy with abs took 8)."""
        import numpy as np

        if self._planes is None:
            self._planes = tuple(np.ascontiguousarray(self._rgb[..., k]) for k in range(3))
        mask = np.zeros(self._rgb.shape[:2], dtype=bool)
        for c in _colors(colors):
            if isinstance(c, str):
                if self._labels is None:
                    self._labels = color_labels(planes=self._planes)
                mask |= self._labels == _name_index(c)
                continue
            hit = None
            for plane, v in zip(self._planes, c):
                lo, hi = max(int(v) - int(tol), 0), min(int(v) + int(tol), 255)
                part = (plane - np.uint8(lo)) <= np.uint8(hi - lo)
                hit = part if hit is None else hit & part
            mask |= hit
        if self._seen is not None:
            self._seen(color_key(colors), bool(mask.any()))
        return mask

    def _point(self, iy: float, ix: float) -> tuple[float, float]:
        return self.x + (ix + 0.5) / self._scale, self.y + (iy + 0.5) / self._scale

    def find_color(self, colors, tol: int = 60, limit: int = 5000) -> list[tuple[float, float]]:
        """Screen points (one per point of the grid, like rows) whose colour matches; at most `limit`."""
        import numpy as np

        s = self._stride
        ys, xs = np.nonzero(self._mask(colors, tol)[::s, ::s])
        return [(self.x + (i + 0.5) * self.step, self.y + (j + 0.5) * self.step)
                for j, i in zip(ys[:limit].tolist(), xs[:limit].tolist())]

    def count(self, colors, tol: int = 60) -> int:
        """How many points of the grid match."""
        s = self._stride
        return int(self._mask(colors, tol)[::s, ::s].sum())

    def box(self, colors, tol: int = 60) -> tuple[float, float, float, float] | None:
        """Bounding box (x, y, w, h) in screen points of everything that matches, or None."""
        import numpy as np

        mask = self._mask(colors, tol)
        ys, xs = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
        if not len(xs):
            return None
        x0, y0 = self.x + xs[0] / self._scale, self.y + ys[0] / self._scale
        return (float(x0), float(y0), float((xs[-1] + 1 - xs[0]) / self._scale),
                float((ys[-1] + 1 - ys[0]) / self._scale))

    def centroid(self, colors, tol: int = 60) -> tuple[float, float] | None:
        """The centre (x, y) of everything that matches, or None."""
        import numpy as np

        mask = self._mask(colors, tol)
        total = int(mask.sum())
        if not total:
            return None
        rows, cols = mask.sum(axis=1), mask.sum(axis=0)
        iy = float(np.arange(len(rows)) @ rows) / total
        ix = float(np.arange(len(cols)) @ cols) / total
        return tuple(float(v) for v in self._point(iy, ix))

    def lowest(self, colors, tol: int = 60) -> tuple[float, float] | None:
        """The matching point lowest on screen (largest y): the middle of the matches on that row."""
        return self._extreme(colors, tol, lowest=True)

    def highest(self, colors, tol: int = 60) -> tuple[float, float] | None:
        """The matching point highest on screen (smallest y)."""
        return self._extreme(colors, tol, lowest=False)

    def _extreme(self, colors, tol, lowest: bool) -> tuple[float, float] | None:
        import numpy as np

        mask = self._mask(colors, tol)
        rows = np.flatnonzero(mask.any(axis=1))
        if not len(rows):
            return None
        row = rows[-1] if lowest else rows[0]
        return tuple(float(v) for v in self._point(row, np.flatnonzero(mask[row]).mean()))


class WindowPixelSource:
    """Captures of an app's window (pixels.WindowPixels), one capturer per process. pinned(pid), when set (the live
    engine with a desktop sets it): the task's working window number for that app, captured by that number only;
    None (nothing pinned, or withheld): nothing is captured, never the app's front window."""

    def __init__(self):
        self._by_pid: dict = {}
        self.pinned: Callable[[int], int | None] | None = None

    def _for(self, pid):
        from wingman.pixels import WindowPixels

        if self.pinned is not None:
            number = self.pinned(pid)
            if number is None:
                return None
            have = self._by_pid.get(pid)
            if have is None or not have.follow or have._wid != number:
                have = WindowPixels(pid, follow=True)
                have._wid = number  # that window and no other, whatever its title
                self._by_pid[pid] = have
            return have
        if pid not in self._by_pid:
            self._by_pid[pid] = WindowPixels(pid)
        return self._by_pid[pid]

    def grab(self, pid, region=None):
        px = None if pid is None else self._for(pid)
        return None if px is None else px.grab(region)

    def window(self, pid):
        px = None if pid is None else self._for(pid)
        found = None if px is None else px.window()
        return found[1] if found else None


def _has(el: "El", text: str) -> bool:
    if text == "":
        return not el.label and not el.value
    needle = text.lower()
    return needle in el.label.lower() or needle in el.value.lower()


def signature(obs: Observation) -> tuple:
    """The app's state as far as Accessibility shows it. Two equal signatures = nothing visible changed."""
    return tuple((e.role, e.label, e.value) for e in obs.elements)


@dataclass(frozen=True)
class El:
    """An on-screen element handed to skill code. Plain data: acting on it goes through the World."""

    id: int
    role: str      # without the AX prefix: "Button", "TextField", "StaticText", "Link", ...
    label: str
    value: str
    x: float       # centre, screen points
    y: float
    w: float
    h: float
    locator: Locator = field(repr=False, compare=False, default=Locator(""))
    enabled: bool = True

    @property
    def text(self) -> str:
        return self.label or self.value

    def describe(self) -> str:
        """The same literal line the live brain sees (perception.element_line): '[3] Button text="X" x=160 y=100',
        inputs with label and value (value="" when empty), checkboxes checked/unchecked, "disabled" when greyed."""
        return element_line(self.id, self.locator.role or "AX" + self.role, self.label, self.value, self.enabled,
                            self.x, self.y)


class World:
    def __init__(self, observer, runner, pid: int | None = None, cancel: threading.Event | None = None,
                 control=None, log: Callable[[str], None] = print, say: Callable[[str], None] | None = None,
                 budget: Budget | None = None, memory: dict | None = None, coord_scale: int = 0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 on_retarget: Callable[[Action], int | None] | None = None,
                 on_progress: Callable[["World"], None] | None = None, progress_every: float = 3.0,
                 pixels=None):
        """on_progress is called at most every `progress_every` seconds while the skill runs (status lines,
        saving its memory), from the skill's own thread. pixels: a PixelSource for w.pixel/w.pixels/w.window."""
        self.observer = observer
        self.runner = runner
        self.pid = pid
        self.cancel = cancel
        self.control = control
        self.log = log
        self._say = say or (lambda text: None)
        self.budget = budget or Budget()
        self.memory = memory if memory is not None else {}  # kept between runs of the same skill
        self.clock = clock
        self._sleep = sleep
        self._on_retarget = on_retarget
        self.actions = 0
        # Bounded: a routine may run for hours (only the newest are kept; repairs read the last few dozen)
        self.trace: list[str] = Capped(TRACE_CAP)  # what the skill did, for the log and for repairing a routine
        self.notes: list[str] = Capped(NOTES_CAP)  # what the routine wrote down with w.note(), for a repair
        self.guessed: set[str] = set()  # texts the program waits for that were never seen: their waits are short
        # Progress review (set by the session): reviewer(world, elapsed) -> {"progressing", "why"} or None, asked on
        # its own thread every review interval (doubling while it goes well); two "not progressing" in a row stop
        # the routine as its own fault. stop_reason is raised by check(), so it lands like a stall.
        self.reviewer: Callable[["World", float], dict | None] | None = None
        self.on_review: Callable[[dict], None] = lambda record: None
        self.review_every = 60.0
        self.stop_reason: Halt | None = None
        # Whether the task this skill runs for has ended (set by the session): a human-verification check met by
        # one of its actions ends the task, and nothing more of it runs.
        self.ended: Callable[[], bool] = lambda: False
        self._review_at: float | None = None
        self._reviewing = False
        self._review_misses = 0
        # Pixel grounding: per colour argument, [searches, searches that matched]; and what the captured regions
        # showed, by colour name (a sample of every capture).
        self.pixel_searches: dict[str, list[int]] = {}
        self.find_searches: dict[tuple, list[int]] = {}  # per w.find filter (grounding.find_key): [reads, matched]
        self.pixel_colors: dict[str, int] = {}
        self.activity = {"clicks": 0, "keys": 0, "typed": 0}  # what the run did, for the verifier
        # Every label and value read during the run, in the order first seen: shows a repair which texts really
        # appeared on screen. Dicts, not sets, to keep that order.
        self.seen_labels: dict[str, None] = {}
        self.seen_values: dict[str, None] = {}
        self.seen_roles: dict[str, tuple[dict, dict]] = {}  # role (lowercase, no AX) -> (labels, values) seen on it
        self.element_reads = 0  # Accessibility reads of the app, and pixel captures: how lean a loop was
        self.pixel_reads = 0
        self._started = clock()
        self._obs: Observation | None = None
        # What wait_change() compares against: the last read, or the screen just before the last action.
        self._baseline: Observation | None = None
        self._on_progress = on_progress
        self._progress_every = progress_every
        self._reported = self._started
        # Stall watchdog: the app's state seen last, when it last changed, actions since it last changed.
        self._last_sig: tuple | None = None
        self._changed_at = self._started
        self._unchanged_actions = 0
        self._allow_until = self._started  # an explicit wait the skill asked for, which a stall must not cut short
        self.line: int | None = None  # the routine line running now (set by the routine's tracer)
        self._pixels = pixels
        self._last_pixels: dict[tuple, int] = {}  # region -> hash of what it showed: changed pixels are progress
        self.held: list[str] = []  # keys held down with key_down, released when the skill ends
        self._key_pids_ok: set = set()  # apps already checked not to be Wingman's own console
        self._key_counts: dict[str, int] = {}

    # ------------------------------------------------------------------ seeing

    def look(self) -> list[El]:
        """Read the screen now. Returns every element, in reading order."""
        self.check()
        self._obs = self._baseline = self._observe()
        return self._els()

    def find(self, role: str | None = None, text: str | None = None, label: str | None = None,
             value: str | None = None) -> list[El]:
        """Elements matching all given filters. role: exact, case-insensitive, AX prefix optional.
        text: case-insensitive substring of the label or the value; "" finds elements with no text at all.
        label: case-insensitive substring of the label. value: exact ("" finds empty ones)."""
        want_role = role.lower().removeprefix("ax") if role else None
        out = []
        for e in self._current():
            if want_role is not None and e.role.lower() != want_role:
                continue
            if text is not None and not _has(e, str(text)):
                continue
            if label is not None and label.lower() not in e.label.lower():
                continue
            if value is not None and e.value != value:
                continue
            out.append(e)
        tally = self.find_searches.setdefault(find_key(role, text, label, value), [0, 0])
        tally[0] += 1
        tally[1] += bool(out)
        return out

    def texts(self) -> list[str]:
        """Every piece of text on screen (labels and values), in reading order."""
        out = []
        for e in self._current():
            for t in (e.label, e.value):
                if t and t not in out[-1:]:
                    out.append(t)
        return out

    def has_text(self, text: str) -> bool:
        needle = text.lower()
        return any(needle in t.lower() for t in self.texts())

    def app(self) -> str:
        self._current()
        return self._obs.app if self._obs else ""

    def describe(self, limit: int = 150) -> str:
        """The screen as text, the way a routine's author sees it."""
        els = self._current()
        return "\n".join(e.describe() for e in els[:limit]) or "(no readable elements)"

    def settle(self, timeout: float = 3.0, gap: float = 0.25) -> bool:
        """Before a skill's first action: wait until the app's screen holds still (two reads `gap` apart show the
        same elements) and, in a browser, its page is there. A saved skill otherwise acts on a page that has just
        opened, before its buttons exist. One extra read when the app is already settled; at most `timeout`, then
        it goes ahead and says so. True if it settled."""
        deadline = self.clock() + timeout
        last = self._observe()
        while True:
            self._sleep(gap)
            obs = self._observe()
            if signature(obs) == signature(last) and getattr(obs, "page", None) is not False:
                self._obs = self._baseline = obs
                return True
            if self.clock() >= deadline:
                self._obs = self._baseline = obs
                self.trace.append(f"the screen was still changing after {fmt_duration(timeout)}: started anyway")
                return False
            last = obs

    def wait_change(self, timeout: float = 3.0, settle: float = 0.3) -> bool:
        """Wait until the screen differs from the last read (or from just before the last action), then until
        it has stopped changing for `settle` seconds, so a reply that follows an action (an opponent's move, a
        page that keeps loading) is included. True if it changed."""
        if self._baseline is None:
            self.look()
        before = signature(self._baseline)
        deadline = self.clock() + timeout
        changed_at, last = None, before
        while True:
            self._sleep(0.1)
            with self._waiting("the screen to change"):
                self.check()
            obs = self._observe()
            self._obs = obs
            sig, now = signature(obs), self.clock()
            if sig != last:
                changed_at, last = now, sig
            if changed_at is None and now >= deadline:
                self._baseline = obs
                return False
            if changed_at is not None and (now - changed_at >= settle or now >= deadline + settle):
                self._baseline = obs
                return True

    def wait_for(self, text: str, timeout: float = 5.0) -> bool:
        """Wait until `text` appears anywhere on screen. True if it did. The still-screen rule keeps running: a
        wait for a text on a screen that does not change ends as a stall that says what was awaited."""
        if text in self.guessed and timeout > GUESSED_WAIT:
            self.trace.append(f'wait_for("{text}") shortened to {GUESSED_WAIT:.0f} s: that text was never seen on '
                              'screen')
            timeout = GUESSED_WAIT
        deadline = self.clock() + timeout
        while True:
            with self._waiting(f'"{text}"'):
                self.look()
            if self.has_text(text):
                return True
            if self.clock() >= deadline:
                return False
            self._sleep(0.15)

    # ------------------------------------------------------------------ acting

    def click(self, el: El) -> bool:
        return self._act(Action("click"), el)

    def double_click(self, el: El) -> bool:
        return self._act(Action("double_click"), el)

    def type(self, text: str, el: El | None = None, append: bool = False) -> bool:
        """Into a field: replaces what is in it (append=True adds to it)."""
        return self._act(Action("type", text=str(text), append=bool(append)), el)

    def key(self, keys: str) -> bool:
        return self._act(Action("key", keys=str(keys).strip().lower()), None)

    def scroll(self, dy: int, el: El | None = None) -> bool:
        return self._act(Action("scroll", dy=int(dy)), el)

    def open_app(self, name: str) -> bool:
        return self._act(Action("open_app", app=str(name)), None)

    def open_url(self, url: str) -> bool:
        return self._act(Action("open_url", url=str(url)), None)

    def select(self, el: El, option: str) -> bool:
        return self._act(Action("select", text=str(option)), el)

    def adjust(self, el: El, steps: int) -> bool:
        return self._act(Action("adjust", dy=int(steps)), el)

    def key_down(self, keys: str) -> bool:
        keys = str(keys).strip().lower()
        ok = self._held_key("key_down", keys)
        if ok and keys not in self.held:
            self.held.append(keys)
        return ok

    def key_up(self, keys: str) -> bool:
        keys = str(keys).strip().lower()
        if keys in self.held:
            self.held.remove(keys)
        return self._held_key("key_up", keys)

    def click_at(self, x: float, y: float, button: str = "left", count: int = 1) -> bool:
        """A real click at a screen point, for things with no element (a canvas, a game board)."""
        return self._act(Action("click_at", x=float(x), y=float(y), button=str(button), count=int(count)), None)

    def release_keys(self) -> None:
        """Let go of every held key. Runs when the skill ends for any reason, so it skips the stop checks."""
        ex = self._executor()
        for keys in list(self.held):
            try:
                if ex is not None and hasattr(ex, "key_up"):
                    ex.key_up(keys, pid=self.pid)
                else:
                    self.runner.run(Action("key_up", keys=keys), self.observer.observe(vision=False, pid=self.pid))
            except Exception:  # noqa: BLE001 - the executor also releases everything on stop
                pass
        self.held.clear()

    def _executor(self):
        return getattr(self.runner, "executor", None)

    def _held_key(self, kind: str, keys: str) -> bool:
        """Held keys in a game loop go straight to the executor: no Accessibility read and no runner per key (48 ms
        that way, against 0.2 ms; measured). They target no element. Wingman's own console stays off limits,
        checked once per app; the safety gate has nothing to ask about a held key."""
        self.check()
        ex = self._executor()
        if ex is None or not hasattr(ex, kind):
            return self._act(Action(kind, keys=keys), None)  # an executor without the fast path
        if self.pid not in self._key_pids_ok:
            host = getattr(self.runner, "host_pid", None)
            if self.pid is None or self.pid in (host, os.getpid()):
                self.trace.append(f"{kind} {keys} -> not done: no target app, or it is Wingman's own console")
                return False
            self._key_pids_ok.add(self.pid)
        if self.budget.stall_actions and self._unchanged_actions >= self.budget.stall_actions:
            raise Halt(f"stalled: nothing on screen changed for {self.budget.stall_actions} actions", by_user=False)
        try:
            outcome = getattr(ex, kind)(keys, pid=self.pid)
        except Exception as e:  # noqa: BLE001 - reported to the routine like any action that failed
            self.trace.append(f"{kind} {keys} -> error: {e}")
            return False
        if getattr(outcome, "refused", ""):  # not sent (e.g. another window has the keyboard): said, not counted
            self.trace.append(f"{kind} {keys} -> not done: {outcome.detail}")
            return False
        self.actions += 1
        self._unchanged_actions += 1
        if kind == "key_down" and getattr(outcome, "ok", True):
            self.activity["keys"] += 1
        self._tally_key(kind, keys)
        return getattr(outcome, "ok", True)

    def _tally_key(self, kind: str, keys: str) -> None:
        """One trace line counting held-key events, not one line per event (a 30 Hz loop makes thousands)."""
        if not (self.trace and self.trace[-1].startswith("held keys: ")):
            self._key_counts = {}
            self.trace.append("")
        key = f"{keys} {'down' if kind == 'key_down' else 'up'}"
        self._key_counts[key] = self._key_counts.get(key, 0) + 1
        self.trace[-1] = "held keys: " + ", ".join(f"{k} ×{n}" for k, n in self._key_counts.items())

    def window(self) -> tuple[float, float, float, float]:
        """The app's window (x, y, w, h) in screen points."""
        self.check()
        frame = self._need_pixels().window(self.pid)
        if frame is None:
            raise RuntimeError("the app has no window on screen (minimized or closed)")
        return tuple(float(v) for v in frame)

    def pixel(self, x: float, y: float) -> tuple[int, int, int]:
        """Colour at a screen point, from a fresh capture of the app's window."""
        frame = self._grab((float(x), float(y), 1.0, 1.0))
        return frame.pixel(float(x), float(y))

    def pixels(self, x: float, y: float, w: float, h: float) -> "PixelGrid":
        """A fresh capture of a screen-point rectangle as a read-only grid (one cell per point, coarser for big
        areas)."""
        x, y, w, h = float(x), float(y), max(float(w), 1.0), max(float(h), 1.0)
        frame = self._grab((x, y, w, h))
        step = max(1, math.ceil(math.sqrt(w * h / MAX_GRID_CELLS)))
        rgb = frame.region(x, y, w, h).copy()  # its own memory: the capture buffer is not ours to keep
        self._pixels_progress((x, y, w, h), hash(rgb[::4, ::4].tobytes()))
        self._tally_colors(rgb[::4, ::4])
        return PixelGrid(x, y, float(step), rgb, frame.scale, seen=self._searched)

    def _searched(self, key: str, matched: bool) -> None:
        tally = self.pixel_searches.setdefault(key, [0, 0])
        tally[0] += 1
        tally[1] += matched

    def _tally_colors(self, sample) -> None:
        import numpy as np

        if not sample.size:
            return
        counts = np.bincount(color_labels(sample).ravel(), minlength=len(COLOR_NAMES))
        for name, n in zip(COLOR_NAMES, counts.tolist()):
            if n:
                self.pixel_colors[name] = self.pixel_colors.get(name, 0) + n

    def pixel_report(self) -> str:
        """The pixel equivalent of the text facts: what each colour search found, and what was really there."""
        if not self.pixel_searches:
            return ""
        found = "; ".join(f"{key} matched {hit} of {n} times" for key, (n, hit) in self.pixel_searches.items())
        total = sum(self.pixel_colors.values()) or 1
        shown = sorted(self.pixel_colors.items(), key=lambda kv: -kv[1])[:5]
        areas = ", ".join(f"{name} {100 * n / total:.0f} %" for name, n in shown)
        # what WAS there first: a repair given only "green matched 0" searches for green again
        shows = f"the regions you captured showed {areas}; " if areas else ""
        return f"YOUR PIXEL SEARCHES: {shows}{found}"

    def blind_searches(self, rounds: int = 20) -> list[str]:
        """Colours searched for in at least `rounds` searches that never matched once."""
        return [key for key, (n, hit) in self.pixel_searches.items() if n >= rounds and not hit]

    def maybe_review(self) -> None:
        """Called by the routine's watchdog: start a progress review when one is due. It never blocks the routine:
        the model is asked on a thread of its own, and an error or an unreadable reply means carry on."""
        if self.reviewer is None or self._reviewing or self.stop_reason is not None:
            return
        now = self.clock()
        if self._review_at is None:
            self._review_at = self._started + self.review_every
        if now < self._review_at:
            return
        self._reviewing = True
        elapsed = now - self._started

        def review() -> None:
            try:
                verdict = self.reviewer(self, elapsed)
            except Exception:  # noqa: BLE001 - a review that fails changes nothing
                verdict = None
            self._reviewed(verdict, elapsed)

        threading.Thread(target=review, name="wingman-review", daemon=True).start()

    def _reviewed(self, verdict: dict | None, elapsed: float) -> None:
        interval = self._review_at - self._started if self._review_at is not None else self.review_every
        if verdict is not None and verdict.get("progressing") is False:
            self._review_misses += 1
            gap = self.review_every  # look again soon: one doubt is not enough to stop it
        else:
            self._review_misses = 0
            gap = min(max(interval, self.review_every) * 2, REVIEW_MAX)
        why = (verdict or {}).get("why", "")
        stop = self._review_misses >= 2
        self.on_review({"event": "review", "elapsed": round(elapsed, 1),
                        "progressing": None if verdict is None else verdict.get("progressing"), "why": why,
                        "stopped": stop, "thinking": (verdict or {}).get("thinking", "")})
        said = "no verdict" if verdict is None else \
            ("not progressing" if verdict.get("progressing") is False else "progressing") + (f" ({why})" if why else "")
        self.trace.append(f"review at {fmt_duration(elapsed)}: {said}")
        if stop:
            self.stop_reason = Halt(f"not getting anywhere: {why or 'no visible progress in two reviews'}",
                                    by_user=False)
        self._review_at = self.clock() + gap
        self._reviewing = False

    def last_app(self) -> str:
        """The app the routine last read, without reading again."""
        return self._obs.app if self._obs is not None else ""

    @property
    def last_observation(self) -> Observation | None:
        """What the routine last read, without reading again."""
        return self._obs

    def screen_text(self, limit: int = 60) -> str:
        """The screen as the routine last read it, one element per line, without reading again."""
        if self._obs is None:
            return "(not read yet)"
        return "\n".join(e.describe() for e in self._els()[:limit])

    def activity_line(self) -> str:
        a = self.activity
        return (f"the program pressed {a['keys']} keys, clicked {a['clicks']} times and typed {a['typed']} "
                "characters")

    def _need_pixels(self):
        if self._pixels is None:
            raise RuntimeError("reading pixels is not available here")
        return self._pixels

    def _grab(self, region: tuple[float, float, float, float]):
        self.check()
        self.pixel_reads += 1
        frame = self._need_pixels().grab(self.pid, region)
        if frame is None:  # seen right after windows are restacked: a moment later it works
            self._sleep(0.01)
            frame = self._need_pixels().grab(self.pid, region)
        if frame is None:
            raise RuntimeError("no frame from the app's window this time; read again (if it keeps failing, the "
                               "window is minimized, closed or off screen)")
        if region[2] <= 1 and region[3] <= 1:
            self._pixels_progress(region, hash(frame.pixel(region[0], region[1])))
        return frame

    def _pixels_progress(self, region: tuple, digest: int) -> None:
        """A canvas changes nothing the Accessibility tree shows; changed pixels still count as progress."""
        before = self._last_pixels.get(region)
        self._last_pixels[region] = digest
        if before is not None and before != digest:
            self._unchanged_actions = 0
            self._changed_at = self.clock()

    def _allow(self, seconds: float) -> None:
        """A deliberate sleep (w.wait) longer than the stall limit may run out, and the skill then gets the usual
        limit to react; never more than max_sleep_seconds past the screen's last change. Shorter waits change
        nothing: a loop of short waits on a frozen screen is a stall."""
        limit = self.budget.stall_seconds
        if limit and seconds > limit:
            until = max(self._allow_until, self.clock() + seconds + limit)
            cap = self.budget.max_sleep_seconds
            self._allow_until = min(until, self._changed_at + max(cap, limit)) if cap else until

    @contextlib.contextmanager
    def _waiting(self, what: str):
        """A stall during a wait says what was awaited and what the screen shows instead."""
        try:
            yield
        except Halt as h:
            if h.by_user or not str(h).startswith("stalled"):
                raise
            els = self._els() if self._obs is not None else []
            shown = list(dict.fromkeys(t for e in els for t in (e.label, e.value) if t))[:8]
            still = fmt_duration(self.clock() - self._changed_at)
            where = f" (last line executed: {self.line})" if self.line else ""
            raise Halt(f"stalled: you were waiting for {what}; the screen has not changed for {still} and shows: "
                       + (", ".join(f'"{t[:60]}"' for t in shown) or "nothing readable") + where,
                       by_user=False) from None

    def wait(self, seconds: float = 0.5) -> None:
        end = self.clock() + max(0.0, min(float(seconds), 30.0))
        self._allow(end - self.clock())
        while True:  # in slices, so stop / speaking ends a long wait at once
            self.check()
            left = end - self.clock()
            if left <= 0:
                break
            self._sleep(min(left, 0.1))

    def say(self, text: str) -> None:
        self.log(f"💬 {text}")
        self._say(str(text))

    def progress(self, reason: str = "") -> None:
        """Progress the app's state does not show (a counter elsewhere, a long wait that is expected)."""
        self._unchanged_actions = 0
        self._changed_at = self.clock()
        if reason:
            self.trace.append(f"progress: {reason}")

    def note(self, text: str) -> None:
        self.notes.append(str(text))
        self.trace.append(f"note: {text}")
        getattr(self, "detail", self.log)(f"   · {text}")  # the program's own notes: agent.log only

    def done(self, summary: str = "done") -> None:
        raise Finished(True, str(summary))

    def fail(self, reason: str = "could not finish") -> None:
        raise Finished(False, str(reason))

    # ------------------------------------------------------------------ plumbing

    def credit(self, seconds: float) -> None:
        """The skill was computing, not looking, for `seconds`: that time does not count as an idle screen."""
        self._changed_at += seconds
        if self._allow_until > self._changed_at - seconds:
            self._allow_until += seconds

    def check(self, idle: bool = True) -> None:
        """Raises Halt if the skill has to stop. Called before every read and action, and by a routine's watchdog
        (idle=False: without the idle-screen rule and the progress callback, which belong to the skill's own
        thread)."""
        if self.stop_reason is not None:
            raise self.stop_reason
        if self.cancel is not None and self.cancel.is_set():
            raise Halt("interrupted")
        if self.control is not None and (self.control.killed.is_set() or self.control.paused.is_set()):
            raise Halt("stopped by you")
        if self.ended():
            raise Halt("the task has ended")
        now, b = self.clock(), self.budget
        if b.max_actions and self.actions >= b.max_actions:
            raise Halt(f"budget: {b.max_actions} actions used", by_user=False)
        if b.max_seconds and now - self._started >= b.max_seconds:
            raise Halt(f"budget: ran for {fmt_duration(b.max_seconds)}", by_user=False)
        if not idle:
            return
        if b.stall_seconds and now - self._changed_at >= b.stall_seconds and now >= self._allow_until:
            where = f" (last line executed: {self.line})" if self.line else ""
            raise Halt(f"stalled: nothing changed on screen for {fmt_duration(now - self._changed_at)}{where}",
                       by_user=False)
        if self._on_progress is not None and now - self._reported >= self._progress_every:
            self._reported = now
            self._on_progress(self)

    def run_action(self, action: Action, target: Locator | None = None, appear_timeout: float = 2.0) -> str:
        """Run a recorded action (macro replay). The target is found by locator, waiting briefly for it to appear."""
        self.check()
        action = replace(action)  # the recorded step stays as it was; only this copy gets an element id
        obs = self._observe()
        if target is not None:
            deadline = self.clock() + appear_timeout
            found = locate(obs, target)
            while found is None and self.clock() < deadline:
                self._sleep(0.15)
                self.check()
                obs = self._observe()
                found = locate(obs, target)
            if found is None:
                return f"not done: no {target.role.removeprefix('AX')} \"{target.label}\" on screen"
            action.element = found.id
        return self._execute(action, obs)

    def _act(self, action: Action, el: El | None) -> bool:
        self.check()
        obs = self._observe()
        if el is not None:
            if not isinstance(el, El):
                raise TypeError(f"expected an element from w.find()/w.look(), got {type(el).__name__}")
            found = relocate(obs, el)
            if found is None:
                self._obs = obs
                self.trace.append(f"{action.kind} {el.describe()} -> not on screen any more")
                return False
            action.element = found.id
        outcome = self._execute(action, obs)
        return succeeded(outcome)

    def _execute(self, action: Action, obs: Observation) -> str:
        # `obs` was read just before this action, so it shows what the previous actions did.
        if self.budget.stall_actions and self._unchanged_actions >= self.budget.stall_actions:
            raise Halt(f"stalled: nothing on screen changed for {self.budget.stall_actions} actions", by_user=False)
        outcome = self.runner.run(action, obs)
        self._unchanged_actions += 1
        self.actions += 1
        if succeeded(outcome):
            kind = action.kind
            if kind in ("click", "double_click", "right_click", "click_at", "select", "adjust"):
                self.activity["clicks"] += 1
            elif kind in ("key", "key_down"):
                self.activity["keys"] += 1
            elif kind == "type":
                self.activity["typed"] += len(action.text or "")
        self._baseline = obs
        self.trace.append(f"{action.describe()} -> {outcome}")
        if "DENIED" in outcome:
            raise Halt("you denied an action")
        if succeeded(outcome) and self._on_retarget is not None and action.kind in ("open_app", "open_url"):
            pid = self._on_retarget(action)
            if pid is not None:
                self.pid = pid
        return outcome

    def _observe(self) -> Observation:
        self.element_reads += 1
        obs = self.observer.observe(vision=False, pid=self.pid)
        sig = signature(obs)
        if sig != self._last_sig:
            if self._last_sig is not None:
                self._unchanged_actions = 0
                self._changed_at = self.clock()
            self._last_sig = sig
        for e in obs.elements:
            if not (e.label or e.value):
                continue
            labels, values = self.seen_roles.setdefault(e.role.lower().removeprefix("ax"), ({}, {}))
            if e.label:
                self.seen_labels.setdefault(e.label)
                labels.setdefault(e.label)
            if e.value:
                self.seen_values.setdefault(e.value)
                values.setdefault(e.value)
        return obs

    def _current(self) -> list[El]:
        # Every query reads the screen anew. A cached answer looked cheaper, but a routine polling
        # `while not w.has_text(...)` then never saw the screen change and spun forever.
        return self.look()

    def _els(self) -> list[El]:
        obs = self._obs
        counts: dict[tuple[str, str], int] = {}
        out = []
        for e in obs.elements:
            key = (e.role, e.label)
            index = counts.get(key, 0)
            counts[key] = index + 1
            cx, cy = e.center
            out.append(El(e.id, e.role.removeprefix("AX"), e.label, e.value, cx, cy, e.w, e.h,
                          Locator(e.role, e.label, index), e.enabled))
        return out
