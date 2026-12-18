"""The engine's shared parts (engine.py and its mixins): its constants, one run's state (_TaskState), the reader of
the working window's elements for a Reactive model (_Elements), and small helpers."""

from __future__ import annotations

import re
import threading
from collections import deque
from dataclasses import dataclass, field

from wingman.actions import Action
from wingman.live.text_brain import NO_CHANGE, STAYS_PUT, shows, short_text
from wingman.live.words import past
from wingman.perception import Element
from wingman.perception import Observation as Read

TIMED_WINDOW_S = 6.0      # after an action, a timed phase: overlap above 1 and the reply-age rules apply only then
IDLE_AFTER_S = 60.0       # nothing changed this long (gating off): at most one request a second
ELEMENTS_EVERY_S = 1.0    # the window is read for password fields this often while a Reactive model runs
ELEMENTS_FRESH_S = 3.0    # a cloud brain is sent nothing without a read this recent
GATING_HEARTBEAT_S = 1.0  # with gating on, an unchanged frame is asked about again after this long
SETTLE_S = 0.5            # after an action (gating on), frames are asked about once one differs, or after this
# Every decision dropped for this long and at least this many in a row: a stall, said and published (on_stall)
STALL_S = 10.0
STALL_DROPS = 10
CURSOR_QUIET_S = 1.5      # your cursor is taken only after you have left the mouse and keyboard alone this long
# Why a reply was not acted on (engine_frames._too_late and _handle), in words for agent.log
DROP_WORDS = {"stale": "its frame was from before the last action", "out of order": "a newer frame was handled",
              "changed": "the window changed since the frame it decided on", "old": "it came too late",
              "stopping": "the run was stopping", "other run": "it answered an earlier run",
              "ended": "the task had ended", "cursor": "you took your cursor back",
              "not the set key": "it named a key other than this task's key",
              "covered": "another window was over the point, so the click would not land in the window"}
TYPED_QUIET_S = 2.0       # no cloud frame this long after you pressed a printable key (a password being typed)
MASK_KEEP_READS = 3       # password fields seen in this many recent reads stay masked
ERRORS_BACKOFF = (0.5, 1.0, 2.0, 4.0)  # seconds between asks after 1, 2, 3, 4+ failed calls in a row
ERRORS_STOP = 8           # failed calls in a row after which a Reactive model is stopped with a plain line
TRACE_KEEP = 2000         # answered observations kept for measurements
RECENT_CAP, RECENT_KEEP = 400, 200  # the action history: past the cap the oldest lines go, down to the keep
REQUESTS_CAP = 50
FRESH_READ_S = 0.5        # a read this recent is still the screen (the instant check's read, reused by the first look)
SAME_ACTIONS = 2          # the same action on the same target changing nothing this many times: the next is refused
QUESTION_FOREGROUND = 2   # actions with your cursor or keyboard after which a question stops and says what it sees
ANSWER_READ_TEXT = 300    # static-text lines read for a question (the prompt shows answer_max_text of them)
TAB_ROLES = {"AXRadioButton", "AXTab", "AXTabButton"}  # a browser's tabs (outside the page)
NEW_TAB_KEYS = {"cmd+t", "cmd+n"}
SCROLL_INSTEAD = 'use find, or page down with the key "pagedown"'
# A failure that may pass: no connection, a local server restarting or loading the model, a dropped stream
PASSING_FAILURE = re.compile(r"cannot reach|connection|timed? ?out|refused|reset by peer|broken pipe|HTTP 50[0234]|"
                             r"loading|unreadable response|temporarily|try again", re.IGNORECASE)
AUTH_FAILURE = re.compile(r"did not accept|unauthori[sz]ed|invalid api key|incorrect api key|\b401\b|\b403\b",
                          re.IGNORECASE)


# ---------------------------------------------------------------------------------------------- one run's state

@dataclass
class _TaskState:
    """One run of the loop (Engine.run): its target, its brain and, for a Reactive model, its frames and counters."""

    goal: str
    pid: int | None
    app: str
    started: float
    run: int = 0
    title: str = ""
    tools: frozenset | None = None   # the action kinds its prompt offered (None: not limited)
    brain: object = None
    hosted: bool = False             # a task of the session (stop, new input and the end of the task apply)
    frames: object = None            # the frame source (WindowFrames or a fake)
    diff: object = None              # frames.FrameDiff
    elements: object = None          # _Elements
    last_shot: float = 0.0
    frame_count: int = 0
    frame_no: int = 0
    asked: int = 0
    last_ask: float = -1e9
    answered: int = 0
    actions: int = 0
    errors: int = 0
    errors_row: int = 0              # failed calls in a row
    auth: bool = False               # the provider refused the key
    invalid: int = 0
    last_action: float | None = None
    acted_at: float | None = None
    changed_since_ask: bool = True
    new_result: bool = False
    results: list = field(default_factory=list)
    latencies: list = field(default_factory=list)
    idle: str = ""
    private: str = ""
    empty_said: bool = False
    soft_said: bool = False
    slow_said: bool = False
    done: bool = False
    settling: bool = False
    cursor_at: float | None = None
    cursor_gone: bool = False
    cursor_waiting: bool = False
    panel_at: float = -1e9
    handled_ts: float = -1e9         # capture time of the newest frame whose reply was handled
    drops: dict = field(default_factory=dict)   # replies not acted on, by reason
    dropped_actions: dict = field(default_factory=dict)  # ... of them, the presses and clicks, by reason
    dropped_presses: int = 0                    # ... of them, the presses
    key_refused: str = ""
    wrong_key_said: bool = False     # a key other than the task's was dropped (said once)
    watcher_off: bool = False        # a click with your cursor refused: the input watcher is off (the run pauses)
    window_moved: str = ""           # the watched window shows another page (a tab): keys stop, the run pauses
    key_title: str = ""              # the watched window's title that keys are held to (pinned at the first key)
    title_only_said: bool = False    # keys matched by title only (no window number): said once
    kept_at: float | None = None     # when a decision last passed the age and change checks (None: none yet)
    dropped_row: dict = field(default_factory=dict)  # decisions dropped since then, by reason
    stalled: bool = False            # a stall was published for this stretch
    stall_paused: bool = False       # ... and a cloud model's run pauses on it

    def latency(self) -> float:
        recent = self.latencies[-10:]
        return sorted(recent)[len(recent) // 2] if recent else 0.5

    def asked_rate(self) -> float:
        return 1.0 / max(self.latency(), 0.05)


# ---------------------------------------------------------------------------------------------- the window's elements

class _Elements:
    """The working window's elements, read now and then on a thread of its own while a Reactive model runs: the
    password fields to black out, numbered elements. A read counts only for the window it was of: the app's focused
    window (what the reader reads: its title, and its frame) is noted before and after each read, and a read during
    which it changed is not kept. A frame is judged fresh only against a recent read of the window it captured, as
    that window is at the capture (its title now, not when the task began; by its frame when it has no title), so a
    cloud brain is never sent a frame of one window masked from a read of another. Password fields seen in the last
    MASK_KEEP_READS reads stay masked."""

    def __init__(self, read, pid: int | None, clock, window=None, frame=None):
        """read(pid) -> perception.Observation; window(pid) -> the title of the app's focused window (None: unknown);
        frame(pid) -> that window's (x, y, w, h) in screen points (None: unknown)."""
        self._read, self.pid, self.clock, self._window_of, self._frame_of = read, pid, clock, window, frame
        self._latest: Read | None = None
        self._window: str | None = None
        self._number: int | None = None  # the window number the last read was of (perception stamps it)
        self._frame: tuple | None = None
        self._reading = threading.Lock()  # one read at a time: the loop's, or one taken with a capture (read_now)
        self._at = -1e9
        self._masked: deque = deque(maxlen=MASK_KEEP_READS)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        threading.Thread(target=self._loop, name="reactive-read", daemon=True).start()
        self._ready.wait(1.5)  # the first frame a cloud brain is sent waits for the first read

    def _title(self) -> str | None:
        if self._window_of is None or self.pid is None:
            return None
        try:
            return self._window_of(self.pid)
        except Exception:  # noqa: BLE001 - cannot tell which window it read
            return None

    def _box(self) -> tuple | None:
        if self._frame_of is None or self.pid is None:
            return None
        try:
            box = self._frame_of(self.pid)
        except Exception:  # noqa: BLE001 - cannot tell where the window it read is
            return None
        return None if box is None else tuple(round(float(v)) for v in box)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.read_now()
            except Exception:  # noqa: BLE001 - no read: a cloud brain is sent nothing until one works
                pass
            self._ready.set()
            self._stop.wait(ELEMENTS_EVERY_S)

    def read_now(self) -> Read:
        """Read the window now and keep the read (the loop's every ELEMENTS_EVERY_S, or one taken with a capture).
        A read stamped with its window's number (the pinned window, read by number) is known by it; else by the
        focused window's title (and frame, untitled) noted before and after the read."""
        with self._reading:
            before = self._title()
            untitled = before is not None and not _window_name(before)  # told apart by its frame only
            box_before = self._box() if untitled else None
            obs = self._read(self.pid)
            number = getattr(obs, "window", None)
            window = box = None
            if number is None:
                after = self._title()
                box_after = self._box() if untitled else None
                window = before if before is not None and _window_name(before) == _window_name(after) else None
                box = box_before if box_before == box_after else None
            with self._lock:
                self._latest, self._window, self._number, self._frame, self._at = obs, window, number, box, \
                    self.clock()
                key = number if number is not None else _window_name(window) if window is not None else None
                if key is not None:
                    self._masked.append((key, [e for e in obs.elements if e.masked]))
            return obs

    def snapshot(self, window: str | None = "", frame: tuple | None = None,
                 number: int | None = None) -> tuple[bool, list[Element]]:
        """(fresh, mask), taken together under one lock so a frame is never masked from one read and judged fresh
        from another. With window numbers (the frame's `number`, the read's), fresh is a recent read of that very
        window, nothing else. fresh: a read in the last ELEMENTS_FRESH_S of the window captured, as it was at the capture:
        `window` its title then as Quartz has it ("Cats - YouTube" for Accessibility's "Cats - YouTube - Google
        Chrome": the read's title, or that title without the app's suffix), `frame` its (x, y, w, h). A titled window is matched by
        its title; one with no title by its frame, which both sides must know; an unknown window never matches.
        mask: the password fields of the window last read, from its recent reads (one read missing a field keeps
        it); when fresh, that window is the one captured."""
        with self._lock:
            recent = self._latest is not None and self.clock() - self._at <= ELEMENTS_FRESH_S
            if number is not None or self._number is not None:  # by number: both must know it, and agree
                return recent and number is not None and number == self._number, self._mask()
            fresh = (recent and window is not None and self._window is not None
                     and window.strip() in (self._window.strip(), _window_name(self._window))
                     and (bool(window.strip()) or _same_box(self._frame, frame)))
            return fresh, self._mask()

    def _mask(self) -> list[Element]:
        if not self._masked:
            return []
        name = self._masked[-1][0]
        out, seen = [], set()
        for window, fields in reversed(self._masked):
            if window != name:
                continue
            for e in fields:
                key = (round(e.x), round(e.y), round(e.w), round(e.h))
                if key not in seen:
                    seen.add(key)
                    out.append(e)
        return out

    def empty(self) -> bool:
        """The last read found no element at all (nothing can be masked in this window)."""
        with self._lock:
            return self._latest is not None and not self._latest.elements

    def latest(self) -> list[Element] | None:
        with self._lock:
            return list(self._latest.elements) if self._latest else None

    def latest_read(self) -> Read | None:
        with self._lock:
            r = self._latest
        return None if r is None else Read(app=r.app, elements=list(r.elements), pid=r.pid, content=r.content,
                                           page=r.page, hidden=list(r.hidden))  # page and content: the guard's

    def stop(self) -> None:
        self._stop.set()


# ---------------------------------------------------------------------------------------------- helpers

def _window_name(title: str | None) -> str:
    """A window's own name: "Page - Google Chrome" (Accessibility) and "Page" (Quartz) are the same window."""
    return (title or "").rsplit(" - ", 1)[0].strip()


COUNTER = re.compile(r"[(\[]\s*\d[\d,.]*\+?\s*[)\]]")  # "(3)", "[12]", "(1,234)", "(99+)": an unread count


def _page_key(title: str | None, app: str = "") -> str | None:
    """What identifies a window's page in its title, for keys: the whole title, less the app's own name at its end
    (" - Google Chrome", or before a browser profile's name: " - Google Chrome - Person 1") and counter-like digit runs in parentheses or brackets ("(3) Inbox" is "Inbox"), whitespace
    collapsed. Anything else that differs, in any script, is another page ("Game 1" and "Game 2", "Untitled-1" and
    "Untitled-2", two inboxes): a false pause is the safe direction. None when the title cannot be read or is
    empty: then no key."""
    if not title:
        return None
    name = title.strip()
    for dash in (" - ", " — ", " – "):
        cut = name.rfind(dash + app) if app else -1
        rest = name[cut + len(dash + app):] if cut > 0 else None
        # at the end, or before the browser profile's name ("Page - Google Chrome - Person 1", Accessibility)
        if rest is not None and (not rest or any(rest.startswith(d) for d in (" - ", " — ", " – "))):
            name = name[:cut]
            break
    return " ".join(COUNTER.sub(" ", name).split()) or None


def _same_box(a: tuple | None, b: tuple | None) -> bool:
    """Two frames (x, y, w, h) of one window: both known and the same, to the point."""
    return a is not None and b is not None and all(abs(float(p) - float(q)) <= 1.0 for p, q in zip(a, b))


def _focused_frame(pid: int) -> tuple[float, float, float, float] | None:
    """The app's focused window's (x, y, w, h) in screen points, None if it has none or cannot be read."""
    from ApplicationServices import AXUIElementCreateApplication, AXValueGetValue, kAXValueCGPointType, \
        kAXValueCGSizeType

    from wingman.perception import _ax

    window = _ax(AXUIElementCreateApplication(pid), "AXFocusedWindow")
    pos, size = (_ax(window, "AXPosition"), _ax(window, "AXSize")) if window is not None else (None, None)
    if pos is None or size is None:
        return None
    ok1, p = AXValueGetValue(pos, kAXValueCGPointType, None)
    ok2, s = AXValueGetValue(size, kAXValueCGSizeType, None)
    return (p.x, p.y, s.width, s.height) if ok1 and ok2 else None


def _focused_title(pid: int) -> str | None:
    """The title of the app's focused window (where a posted key goes), None if it has none or cannot be read."""
    from ApplicationServices import AXUIElementCreateApplication

    from wingman.perception import _ax

    window = _ax(AXUIElementCreateApplication(pid), "AXFocusedWindow")
    return None if window is None else str(_ax(window, "AXTitle") or "")


_TAGS: dict = {}       # base url -> (when read, the local Ollama's /api/tags)
TAGS_KEEP_S = 10.0
TAGS_MAX = 8           # base urls kept at most


def ollama_tag(base_url: str, model: str):
    """The tag `model` is in the Ollama at `base_url` (a model_list.Available: its `cloud` says whether it runs on
    ollama.com), or None when it has no such tag. Raises when the list cannot be read. The list is read at most every
    TAGS_KEEP_S. A base url ending in /v1 (Ollama's OpenAI-compatible path) is read at its root."""
    import time

    from wingman import model_list

    base_url = re.sub(r"/v1/?$", "", (base_url or "").rstrip("/"))
    at, tags = _TAGS.get(base_url, (-1e9, None))
    if tags is None or time.monotonic() - at > TAGS_KEEP_S:
        tags, why = model_list.available("ollama", base_url)
        if why:
            raise RuntimeError(why)
        _TAGS.pop(base_url, None)
        while len(_TAGS) >= TAGS_MAX:
            _TAGS.pop(next(iter(_TAGS)))  # the oldest read first
        _TAGS[base_url] = (time.monotonic(), tags)
    return next((m for m in tags if m.id in (model, f"{model}:latest")), None)


def _focused_window_id(pid: int) -> int | None:
    """The window number (CGWindowID) of the app's focused window, where a posted key goes; None if it has none or it
    cannot be read (perception.window_number)."""
    try:
        from ApplicationServices import AXUIElementCreateApplication

        from wingman.perception import _ax, window_number

        return window_number(_ax(AXUIElementCreateApplication(pid), "AXFocusedWindow"))
    except Exception:  # noqa: BLE001 - cannot tell: the caller falls back to the title
        return None


def _secure_input_pid() -> int | None:
    """The process holding secure keyboard input (a password field it shows), from the login session's dictionary;
    None when no app holds it or it cannot be read."""
    try:
        from Quartz import CGSessionCopyCurrentDictionary

        info = CGSessionCopyCurrentDictionary() or {}
        pid = info.get("kCGSSessionSecureInputPID")
        return int(pid) if pid else None
    except Exception:  # noqa: BLE001
        return None


def _said(a: Action, key: str) -> str:
    if a.kind == "key":
        return f"Pressed {a.keys or key}"
    if a.kind == "click" and a.element is not None:
        return f"Clicked element {a.element}"
    if a.kind in ("click", "click_at") and a.x is not None:
        return f"Clicked at ({a.x:.0f}, {a.y:.0f})"
    return a.describe()


def _cause(outcome: str) -> str:
    """Why an action was not done, in plain words ("" when it was)."""
    from wingman.runner import succeeded

    if succeeded(outcome):
        return ""
    return outcome.removeprefix("not done:").strip() or outcome


def _target_words(said: str) -> str:
    """What an action's line names as its target: the quoted name ('Clicking “New Note”' -> 'New Note'), else what
    follows the verb ('Pressing cmd+t' -> 'cmd+t')."""
    m = re.search(r"“([^”]*)”", said)
    if m:
        return m.group(1)
    return said.split(" ", 1)[1] if " " in said else ""


def _split(e: dict) -> dict:
    """Where one action's time went, in ms from the capture: request start, first token, decision, action."""
    t0 = e.get("captured")
    if t0 is None:
        return {}
    out = {}
    for k in ("sent", "first_token", "decided", "acting", "acted"):
        if e.get(k) is not None:
            out[f"{k}_ms"] = round((e[k] - t0) * 1000, 1)
    out["captured_wall"] = e.get("wall")
    return out


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    return round(xs[min(len(xs) - 1, int(p * len(xs)))] * 1000, 1)


def _done(said: str) -> str:
    """'Clicking “Go”' -> 'clicked “Go”': what an instant action did, as its result."""
    done = past(said)
    return done[:1].lower() + done[1:] if done != said else said


_short_text = short_text


def _outcome(message: str) -> str:
    """A task's end message -> events.TaskEnd outcome."""
    if message.startswith("✅ answered"):
        return "answered"
    if message.startswith("✅ already done"):
        return "already_done"
    if message.startswith("✅"):
        return "done"
    if message.startswith("💬"):
        return "waiting"
    if message.startswith("🧪"):
        return "dry_run"
    if message.startswith("stopped") or message.startswith("🛑 stopped"):
        return "stopped"
    return "failed"


def _result_text(message: str) -> str:
    """A task's end message as one plain sentence, untruncated: its leading mark taken off."""
    for head in ("✅ ", "🛑 ", "💬 ", "🧪 "):
        if message.startswith(head):
            return message[len(head):].strip()
    return message.strip()


def _action_key(item: Action, target: Element | None) -> tuple:
    """What makes two actions "the same": the kind, the target (its role, text and rough place, so a renumbered
    element is still the same one), and what was typed, pressed, scrolled or opened."""
    if target is not None:
        cx, cy = target.center
        where = (target.role, shows(target), round(cx / (2 * STAYS_PUT)), round(cy / (2 * STAYS_PUT)))
    else:
        where = (item.element, item.x, item.y)
    return item.kind, where, item.text, item.keys, item.dy, item.app, item.url


def _scroll_key(item: Action) -> tuple:
    return item.element, item.dy, item.x, item.y


def _going_in_circles(recent: list[str], n: int = 3, futile: int = 4, lenient: bool = False) -> bool:
    """The same action n times in a row, or `futile` actions in a row (before this one) that changed nothing.
    lenient (a long task, or a screen with no readable elements: a game): the same action n times counts only if
    nothing changed after at least one of them, since pressing the same key that moves a character, or the same
    attack, each time with a visible effect is play, not a circle."""
    plain = [r.split(NO_CHANGE)[0] for r in recent]
    if (len(plain) >= n and len(set(plain[-n:])) == 1
            and (not lenient or any(NO_CHANGE in r for r in recent[-n:-1]))):
        return True
    return len(recent) > futile and all(NO_CHANGE in r for r in recent[-futile - 1:-1])


TITLED = re.compile(r"(?:window|page|tab)\s+(?:titled|called|named)\s+[\"“']([^\"”']+)[\"”']"
                    r"|[\"“]([^\"”]+)[\"”]\s+(?:window|page|tab)\b", re.IGNORECASE)


def _quoted_title(request: str) -> str:
    """The window or page title a request quotes ("the Chrome window titled \"Wingman bench: Reaction\""), or ""."""
    m = TITLED.search(request)
    return (m.group(1) or m.group(2)).strip() if m else ""


def _named_app(request: str, names: list[str]) -> str:
    """The running app a request names (where.app_in: the one function for every caller), or ""."""
    from wingman.live.where import app_in

    return app_in(request, names)
