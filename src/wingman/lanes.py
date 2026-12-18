"""Two input lanes, so the agent never fights you for the mouse and keyboard but can still do anything you can.

- background lane: Accessibility actions and keystrokes posted to the target process. Your cursor does not move,
  the frontmost app does not change, and you can keep typing elsewhere.
- foreground lane: real cursor and keyboard events through the HID tap, with the target app brought to the
  front. Used only when nothing in the background lane can do the job; the caller is told (Outcome.lane) and
  `on_foreground` fires first, so the agent can announce it and yield.

What each background method can and cannot do was measured on macOS 27.2 (docs/experiments.md, "Background
input lane"; rerun with scripts/probe_input.py). The facts this module relies on:

- Mouse and scroll-wheel events posted to a pid never arrive (Chrome, Calculator, TextEdit; frontmost or not,
  with or without the window-under-pointer fields). A click at a point has no background form, so a click on
  something with no AX press (a canvas, a game board) needs the foreground lane.
- AXPress on a web element fires mousedown/mouseup/click at the element's corner, not at a point: right for
  buttons and small widgets, wrong for anything that reads the click position. Hence POINT_SENSITIVE_SIZE.
- Keystrokes posted to a pid land in that app's main window, whatever element was focused through
  Accessibility in another window; making the target window main first (AXMain, plus AXRaise within the app
  when AXMain alone is ignored) redirects them, without activating the app. Chrome inserts nothing for a
  multi-character unicode event, so text is posted one character per event. Held keys (down ... up) arrive
  as one continuous hold, same as through the HID tap.
- Shortcuts with cmd posted to a pid reach the page's JavaScript but the app's menu key equivalents do not
  run (cmd+a selects nothing). An enabled menu item with that shortcut can be pressed through Accessibility
  instead (works in the background for app-level items such as File > New; text items like Select All are
  disabled while the app is inactive).
- Chrome's web area has no scroll bar in Accessibility. A web page scrolls in the background with PageDown /
  PageUp / arrow keys posted to the pid (web area focused), but only while the window is not fully covered (the
  scroll is applied when it is uncovered). AXScrollToVisible works in every case, covered included.
- Setting AXValue on a text field fires `input` in web pages (React-style controlled inputs update too) and is
  the fastest way to fill an empty field. AXSelectedText inserts at the caret in native apps; Chrome ignores it.

This module holds only the decisions; the Mac calls live behind `Backend` (executor.MacBackend), so the logic
is testable with fakes.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Callable, Protocol

BACKGROUND = "background"
FOREGROUND = "foreground"

TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
POINT_SENSITIVE_ROLES = {"AXImage", "AXWebArea", "AXScrollArea", "AXLayoutArea", "AXUnknown", "AXSplitGroup"}
POINT_SENSITIVE_SIZE = 160.0  # points: a pressable element larger than this may care where it is clicked
MAX_HOLD_S = 5.0  # a held key is released automatically after this, unless key_up comes first
# After this many "covered" refusals in a row (a banner, another window over the point), real-cursor actions wait
# before trying again: COVERED_BACKOFF_S, doubling with each further refusal, up to COVERED_BACKOFF_MAX_S. Without
# it each refusal after an activation switched his front app at the Reactive model's rate.
COVERED_ROW = 2
COVERED_BACKOFF_S, COVERED_BACKOFF_MAX_S = 1.0, 8.0
MAX_SCROLL_STEPS = 60
LINES_PER_PAGE = 5  # scroll dy: every 5 lines is one PageDown/PageUp (~90 % of the view), the rest arrow keys (~40 px)
SCROLL_SETTLE_S = 0.8  # how long to watch for the view to move
FOREGROUND_SETTLE_S = 1.2  # a wheel into a window just brought forward lands ~0.3 s later
TYPEAHEAD_S = 1.1  # Chrome resets a <select>'s type-ahead after ~1 s without keys

# The methods each action kind can use, in the order measurements justify. Foreground methods come last.
PLANS: dict[str, list[str]] = {
    "click": ["ax_press", "ax_focus", "hid_click"],
    "right_click": ["ax_show_menu", "hid_click"],
    "double_click": ["hid_click"],
    "type": ["ax_value", "ax_selected_text", "pid_keys", "hid_keys"],
    "key": ["ax_menu", "pid_keys", "hid_keys"],
    "scroll": ["ax_scroll_bar", "pid_scroll_keys", "hid_wheel"],
    "key_down": ["pid_keys", "hid_keys"],
    "key_up": ["pid_keys", "hid_keys"],
}
FOREGROUND_METHODS = {"hid_click", "hid_keys", "hid_wheel", "hid_select_all"}
# Replacing a field's content (type with an element, the default): background first. Each method is idempotent, so
# when one does not read back right the next one simply sets the content again.
REPLACE_METHODS = ["ax_value", "select_all_keys", "hid_select_all"]
VERIFY_S = 0.3
# Roles whose AXEnabled means "can be used now". Others (text, groups, images) are not checked: a canvas or a
# static text inside a button must not block a click.
CONTROL_ROLES = {"AXButton", "AXPopUpButton", "AXMenuButton", "AXCheckBox", "AXRadioButton", "AXLink", "AXMenuItem",
                 "AXTab", "AXTabButton", "AXSlider", "AXIncrementor", "AXDisclosureTriangle", "AXColorWell",
                 "AXComboBox", "AXTextField", "AXTextArea", "AXSearchField", "AXSecureTextField"}
NOUNS = {"AXButton": "button", "AXPopUpButton": "menu", "AXMenuButton": "menu button", "AXCheckBox": "checkbox",
         "AXRadioButton": "option", "AXLink": "link", "AXMenuItem": "menu item", "AXSlider": "slider",
         "AXComboBox": "field", "AXTextField": "field", "AXTextArea": "text area", "AXSearchField": "search field",
         "AXSecureTextField": "field"}
ELEMENT_KINDS = {"click", "double_click", "right_click", "type", "select", "adjust"}
# Background mode (Driver.background_only): what only the real cursor or keyboard could do is refused, and the brain
# is told so in these words. Nothing is tried in the foreground lane.
# The task has no working window settled yet (docs/working-window.md R1: withheld): no real input at all.
# What to do comes first: the model's history keeps only the start of each line (protocol.RECENT_CHARS).
NO_WINDOW = ("Wait, or say which window to work in: I have not settled which window I am working in yet, so I do not "
             "use your cursor or keyboard")
NO_WINDOW_KEYS = ("Wait, or say which window to work in: I have not settled which window I am working in yet, so I "
                  "send no keys")
NEEDS_CURSOR = ("Background mode never uses your real cursor or keyboard: do it another way, or say what you could not "
                "do (that needed them: {how}; Drive mode can)")


@dataclass
class Target:
    """What an action is aimed at, as the backend found it."""

    pid: int | None = None
    bundle: str = ""
    ref: object = field(default=None, repr=False, compare=False)  # AX element: given, or hit-tested at `point`
    role: str = ""
    actions: tuple[str, ...] = ()
    size: tuple[float, float] | None = None
    point: tuple[float, float] | None = None
    value: str | None = None
    web: bool = False  # inside a browser page (has an AXWebArea ancestor)
    frontmost: bool = False
    enabled: bool | None = None  # AXEnabled; None when the element does not say
    value_settable: bool | None = None  # text fields: False when read-only or disabled
    under_sheet: bool = False  # its window has a sheet (dialog) open and the element is not in it


@dataclass
class Outcome:
    ok: bool
    kind: str
    method: str = ""
    lane: str = ""
    activated: bool = False  # the target app was brought to the front for this action
    detail: str = ""
    bundle: str = ""  # the target app's bundle id ("" when unknown)
    # type/set_text: did the field read back equal to the text? None = could not tell (Chrome's Accessibility
    # values lag or freeze for a covered window, secure fields cannot be read, append mode has nothing to check)
    verified: bool | None = None
    # why nothing was tried: "disabled", "read-only", "dialog", "foreground", "active", "watcher", "covered" or
    # "window" (no working window settled: Driver.window_withheld)
    refused: str = ""

    @property
    def took_over(self) -> bool:
        """True when the real cursor or keyboard focus was used."""
        return self.lane == FOREGROUND


class Refused(RuntimeError):
    """Raised by MacExecutor.execute for an action that was deliberately not attempted (Outcome.refused set):
    the element is disabled, read-only, or under a dialog. Not an error to retry: wait or do something else.
    str() is the sentence for the model, e.g. "that button is disabled right now; ..."."""

    def __init__(self, outcome: "Outcome"):
        super().__init__(outcome.detail)
        self.outcome = outcome


class Yielded(Exception):
    """Raised by an on_foreground hook or a foreground action's check to call it off (you are using the mouse or
    keyboard: refused "active"; your input cannot be seen, the input watcher is off or was switched off meanwhile:
    "watcher"; the click would not land in the target window: "covered"): the driver returns a refused Outcome
    instead of trying another method. pressed: presses already posted (a double click stopped after its first), set
    by the backend. typed: what real typing had typed before it stopped (Driver._type_chars)."""

    def __init__(self, why: str, refused: str = "active"):
        super().__init__(why)
        self.refused = refused
        self.pressed = 0
        self.typed: tuple[str, str] | None = None  # (typed, the whole text): real typing stopped part-way


@dataclass
class Capability:
    """Which method worked (or did not) for an app and action kind. Serialisable, for a per-app store."""

    bundle: str
    kind: str
    method: str
    lane: str
    ok: bool
    at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Capability":
        return cls(**{k: d[k] for k in ("bundle", "kind", "method", "lane", "ok", "at") if k in d})


class Backend(Protocol):
    def inspect(self, pid: int | None, ref, point: tuple[float, float] | None) -> Target: ...
    def perform(self, ref, action: str) -> bool: ...
    def value(self, ref) -> str | None: ...
    def set_attr(self, ref, attr: str, value) -> bool: ...
    def key_target(self, target: Target): ...  # context manager -> bool: keys go to target; main window put back
    def type_chars(self, pid: int | None, text: str) -> None: ...
    def key_event(self, pid: int | None, code: int, down: bool, flags: int) -> None: ...
    def menu_item(self, pid: int, char: str, mods: list[str]): ...
    def scroll_arrows(self, target: Target) -> tuple[object, object] | None: ...
    def scroll_probe(self, target: Target): ...  # () -> snapshot of the view's scroll state, compared for equality
    def covered(self, target: Target) -> bool: ...
    def visible(self, target: Target) -> bool: ...
    def frame_center(self, ref) -> tuple[float, float] | None: ...
    def scroll_focus(self, target: Target): ...
    def hid_click(self, point: tuple[float, float], button: str, count: int, check=None) -> None: ...
    def landing(self, point: tuple[float, float], t: Target, window: int | None = None) -> tuple[str, str]: ...
    def landing_before(self, point: tuple[float, float], t: Target, window: int | None = None) -> str: ...
    def key_landing(self, t: Target, window: int | None = None) -> tuple[str, str]: ...
    def pid_key_landing(self, t: Target, window: int) -> str: ...
    def hid_wheel(self, point: tuple[float, float] | None, dy: int) -> None: ...
    def foreground(self, t: Target): ...  # context manager: activate, then restore cursor and front app
    def popup_items(self, ref, wait: float = 1.0) -> list[tuple[str, object]]: ...
    def menu_open(self, pid: int | None) -> bool: ...


def point_insensitive(t: Target) -> bool:
    """Can pressing the element stand in for clicking at the point? Not for canvases and big click areas."""
    if t.role in POINT_SENSITIVE_ROLES:
        return False
    return t.size is None or max(t.size) <= POINT_SENSITIVE_SIZE or t.role in ("AXButton", "AXLink", "AXMenuItem",
                                                                              "AXCheckBox", "AXRadioButton")


def applicable(method: str, kind: str, t: Target, text: str = "", mods: tuple[str, ...] = ()) -> bool:
    has_ref = t.ref is not None
    one_line = "\n" not in text or t.role == "AXTextArea"
    if method == "ax_press":
        return has_ref and "AXPress" in t.actions and point_insensitive(t)
    if method == "ax_focus":
        return has_ref and t.role in TEXT_ROLES
    if method == "ax_show_menu":
        return has_ref and "AXShowMenu" in t.actions and point_insensitive(t)
    if method == "hid_click":
        return t.point is not None
    if method == "ax_value":
        return has_ref and t.role in TEXT_ROLES and not t.value and one_line
    if method == "ax_selected_text":
        return has_ref and t.role in TEXT_ROLES and not t.web and one_line
    if method == "ax_menu":
        return t.pid is not None and "Command" in mods
    if method == "pid_keys":
        if t.pid is None or (kind == "key" and "Command" in mods):
            return False
        return kind != "type" or has_ref or t.point is None  # with only a point, focusing it needs a real click
    if method == "ax_scroll_bar":
        return t.pid is not None and not t.web
    if method == "pid_scroll_keys":
        return t.pid is not None and t.web
    return method in ("hid_keys", "hid_wheel")


def refusal(kind: str, t: Target, text: str = "", append: bool = False) -> Outcome | None:
    """An action that must not be attempted at all, least of all with the real cursor: the element is disabled,
    a text field is read-only, or a dialog sheet covers it. Measured: AXPress on a disabled web button reports
    success and does nothing, and before this the driver could fall back to clicking it with your cursor."""
    if t.ref is None or kind not in ELEMENT_KINDS:
        return None
    noun = NOUNS.get(t.role, "element")
    if t.enabled is False and t.role in CONTROL_ROLES:
        return Outcome(False, kind, detail=f"that {noun} is disabled right now; wait until it is enabled, or do "
                       "something else", bundle=t.bundle, refused="disabled")
    if kind == "type" and t.role in TEXT_ROLES and t.value_settable is False:
        return Outcome(False, kind, detail=f"that {noun} is read-only; its text cannot be changed",
                       bundle=t.bundle, refused="read-only")
    if t.under_sheet:
        return Outcome(False, kind, detail="a dialog is open over that window; answer or close the dialog first",
                       bundle=t.bundle, refused="dialog")
    return None


def plan(kind: str, t: Target, text: str = "", mods: tuple[str, ...] = (), avoid: set[str] | frozenset = frozenset(),
         prefer: str | None = None) -> list[str]:
    """The methods to try for `kind` on `t`, in order. `avoid`/`prefer` come from what was learned about the app.
    A learned preference only reorders background methods: a canvas click that needed the real cursor must not
    make every later click in that app use it."""
    methods = [m for m in PLANS.get(kind, []) if m not in avoid and applicable(m, kind, t, text, mods)]
    if prefer in methods and lane_of(prefer) == BACKGROUND:
        methods.remove(prefer)
        methods.insert(0, prefer)
    return methods


def replaceable(t: Target, text: str) -> bool:
    """Can the field's whole content be set? Needs an editable text element (secure fields excluded: they cannot
    be read back) and no line break other than a final Return in a one-line field."""
    body = text[:-1] if text.endswith("\n") else text
    return t.ref is not None and t.role in TEXT_ROLES and ("\n" not in body or t.role == "AXTextArea")


def lane_of(method: str) -> str:
    return FOREGROUND if method in FOREGROUND_METHODS else BACKGROUND


class HeldKeys:
    """Keys the agent is holding down. Each is released automatically after `max_hold` seconds, so a crash or a
    forgotten key_up cannot leave a key stuck (a game character running forever, a modifier held system-wide)."""

    def __init__(self, release: Callable[[int | None, int], None], max_hold: float = MAX_HOLD_S,
                 clock: Callable[[], float] = time.monotonic):
        self._release = release
        self.max_hold = max_hold
        self._clock = clock
        self._held: dict[tuple[int | None, int], float] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def down(self, pid: int | None, code: int, hold: float | None = None) -> None:
        with self._lock:
            self._held[(pid, code)] = self._clock() + min(hold or self.max_hold, self.max_hold)
        self._ensure_watch()

    def up(self, pid: int | None, code: int) -> bool:
        with self._lock:
            return self._held.pop((pid, code), None) is not None

    def held(self) -> list[tuple[int | None, int]]:
        with self._lock:
            return list(self._held)

    def release_expired(self) -> list[tuple[int | None, int]]:
        now = self._clock()
        with self._lock:
            due = [k for k, deadline in self._held.items() if deadline <= now]
            for k in due:
                del self._held[k]
        for pid, code in due:
            self._release(pid, code)
        return due

    def release_all(self) -> None:
        with self._lock:
            keys, self._held = list(self._held), {}
        for pid, code in keys:
            self._release(pid, code)

    def _ensure_watch(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return

        def watch() -> None:
            while self.held():
                time.sleep(0.05)
                self.release_expired()

        self._thread = threading.Thread(target=watch, name="wingman-held-keys", daemon=True)
        self._thread.start()


class Driver:
    """Runs an action through the first method that works, background lane first."""

    def __init__(self, backend: Backend, on_foreground: Callable[[str, str], None] | None = None,
                 max_hold: float = MAX_HOLD_S):
        self.b = backend
        self.on_foreground = on_foreground or (lambda kind, method: None)
        self.held = HeldKeys(self._release_key, max_hold)
        self._learned: dict[tuple[str, str], Capability] = {}
        self.avoid: dict[tuple[str, str], set[str]] = {}  # (bundle, kind) -> methods known not to work there
        self._last_typeahead: dict[int | None, float] = {}
        self.background_only = False  # Background mode: the foreground lane is off (ActionRunner.mode sets it)
        # Called around every use of the real cursor or keyboard (set_foreground_hooks): enter just before, exit
        # right after, also when the action raises.
        self.on_enter_foreground: Callable[[], None] | None = None
        self.on_exit_foreground: Callable[[], None] | None = None
        # Set by a caller for one action (the Reactive model's click with your cursor): why the real cursor must
        # not be used now ("" if it may), asked before the foreground lane is entered and again just before each
        # mouse-down is posted. A reason calls the action off (a refused Outcome, "active").
        self.last_moment: Callable[..., str] | None = None
        # The window the task works in, by number (set_task_window): every real click, key and wheel step must reach
        # it. It is the task's working window (docs/working-window.md), never the window found at the point.
        self.task_window: int | None = None
        self.window_withheld = False  # no working window is settled (withheld): no real input at all
        self.on_note: Callable[[str], None] = lambda line: None  # what a real click's check could not check
        # Why his input cannot be seen for a foreground action that began at the given time (the input watcher:
        # control.Control.unobserved), "" if it can. Asked before the foreground lane is entered and again just before
        # every event it posts (each mouse-down, key press and wheel step): with the watcher off nothing is done with
        # the real cursor or keyboard, on any path. None: not checked (a Driver on its own, for its logic in tests);
        # MacExecutor always sets it, refusing everything when it was given no watcher.
        self.watcher: Callable[[float], str] | None = None
        self._since: float | None = None  # when the foreground action under way began
        self._target: Target | None = None  # ... and its target
        self._noted: set[str] = set()  # what its checks could not check, said once per action
        self.clock: Callable[[], float] = time.monotonic
        self._covered_row = 0  # "covered" refusals in a row (a real action that went through ends the row)
        self._covered_until = 0.0  # no real-cursor action before this (clock), after COVERED_ROW of them
        self._covered_why = ""

    def set_task_window(self, number: int | None, withheld: bool = False) -> None:
        """The window the task works in (CGWindowID): its working window (Engine._sync_task_window). Every real click
        must land in it (Backend.landing), every real key go to it (Backend.key_landing). None: not known; then a click
        into an app with more than one window at the point, or a key to an app with more than one window, is refused.
        withheld: the task has no window settled: the foreground lane refuses everything (NO_WINDOW)."""
        self.task_window = None if number is None else int(number)
        self.window_withheld = bool(withheld)

    def new_task(self) -> None:
        """A task begins: the back-off after "covered" refusals of the last task does not carry over."""
        self._covered_row, self._covered_until, self._covered_why = 0, 0.0, ""

    def set_foreground_hooks(self, enter: Callable[[], None] | None, exit: Callable[[], None] | None) -> None:
        """Callbacks around each foreground action (e.g. the panel letting clicks pass through while the real cursor
        is used). exit runs after the target app and your pointer are put back, whatever happened."""
        self.on_enter_foreground, self.on_exit_foreground = enter, exit

    @contextmanager
    def _foreground(self, t: Target, since: float):
        if self.on_enter_foreground is not None:
            self.on_enter_foreground()
        self._since, self._target, self._noted = since, t, set()
        try:
            with self.b.foreground(t):
                yield
            self._covered_row = 0  # it went through: a later refusal starts a new row
        finally:
            self._since, self._target = None, None
            if self.on_exit_foreground is not None:
                self.on_exit_foreground()

    def _may_enter(self, t: Target, point: tuple[float, float] | None = None) -> float:
        """Before the foreground lane is entered (before the etiquette's wait and the activation): the caller's rule
        (last_moment), the input watcher, a back-off after repeated "covered" refusals, and for a click or a wheel
        at `point` what the activation would not change at that point (Backend.landing_before: a banner, an
        always-on-top window, the app's element there in another window than the task's), so a click refused anyway
        does not switch his front app first. Raises Yielded; returns when the action began."""
        since = time.monotonic()
        self._settled()
        if self.last_moment is not None and (why := self.last_moment()):
            raise Yielded(why)
        self._watch(since)
        if self.clock() < self._covered_until:
            raise Yielded(self._covered_why, "covered")  # the same line: said once
        if point is not None and (why := self.b.landing_before(point, t, self.task_window)):
            raise Yielded(why, "covered")
        return since

    def _called_off(self, e: Yielded) -> None:
        """A foreground action was called off: "covered" refusals in a row start the back-off."""
        if e.refused != "covered":
            return
        self._covered_row += 1
        self._covered_why = str(e)
        if self._covered_row >= COVERED_ROW:
            wait = min(COVERED_BACKOFF_S * 2 ** (self._covered_row - COVERED_ROW), COVERED_BACKOFF_MAX_S)
            self._covered_until = self.clock() + wait

    def _settled(self) -> None:
        """Yielded ("window") while the task has no working window settled: nothing goes with the real cursor or
        keyboard, wherever it would land."""
        if self.window_withheld:
            raise Yielded(NO_WINDOW, "window")

    def _pid_keys_check(self, t: Target) -> None:
        """Before keys are posted to the app's process with no element to make main first: they land in whichever of
        its windows has the keyboard, so that must be the task's window (Backend.pid_key_landing); none settled
        (withheld): no keys. Yielded ("window"). With the task's window not known (no window numbers), unchecked.
        Releases are never checked: a key pressed must be let go where it went."""
        if self.window_withheld:
            raise Yielded(NO_WINDOW_KEYS, "window")
        if self.task_window is not None and (why := self.b.pid_key_landing(t, self.task_window)):
            raise Yielded(why, "window")

    def _watch(self, since: float | None = None) -> None:
        """Yielded ("watcher") when his input cannot be seen now, or was not seen at some moment since `since`."""
        if self.watcher is not None and (why := self.watcher(time.monotonic() if since is None else since)):
            raise Yielded(why, "watcher")

    def _key_event(self, pid: int | None, code: int, down: bool, flags: int) -> None:
        """A key event; through the real keyboard (pid None) a press is checked first (_before_key). A release never
        is: a key left down would stay down."""
        if pid is None and down:
            self._before_key()
        self.b.key_event(pid, code, down, flags)

    def _type_chars(self, pid: int | None, text: str) -> None:
        """Text to the app's process at once, or through the real keyboard one character at a time, each checked
        just before it is posted (_before_key): a focus change, his input or the watcher lost stops it part-way, and
        the Yielded says how much was typed."""
        if pid is not None:
            self.b.type_chars(pid, text)
            return
        for i, ch in enumerate(text):
            try:
                self._before_key()
            except Yielded as e:
                e.typed = (text[:i], text)
                raise
            self.b.type_chars(None, ch)

    def _before_key(self) -> None:
        """Just before the real keyboard posts a press, the same check as a real click's: the caller's rule
        (last_moment: he is using the mouse or keyboard), his input can be seen, and the task's window is the one
        with the keyboard (Backend.key_landing: the target app in front, its focused window the task's window)."""
        self._settled()
        if self.last_moment is not None and (why := self.last_moment("press")):
            raise Yielded(why)
        self._watch(self._since)
        t = self._target or Target()
        why, unchecked = self.b.key_landing(t, self.task_window)
        if why:
            raise Yielded(why, "covered")
        self._note_once(unchecked)

    def _before_wheel(self, t: Target) -> None:
        """Just before each real wheel step (it moves his pointer to the point first), the same check as a real
        click's: the caller's rule, his input can be seen, and the task's window is the topmost window at the point
        (Backend.landing)."""
        self._settled()
        if self.last_moment is not None and (why := self.last_moment("press")):
            raise Yielded(why)
        self._watch(self._since)
        why, unchecked = self.b.landing(t.point, t, self.task_window)
        if why:
            raise Yielded(why.replace("so I did not click", "so I did not scroll"), "covered")
        self._note_once(unchecked)

    def _note_once(self, unchecked: str) -> None:
        if unchecked and unchecked not in self._noted:
            self._noted.add(unchecked)
            self.on_note(unchecked)

    # --- per-app capability memory (the store lives elsewhere) ---

    def learned(self) -> list[Capability]:
        return list(self._learned.values())

    def load(self, caps: list[Capability]) -> None:
        for c in caps:
            if c.ok:
                self._learned[(c.bundle, c.kind)] = c
            else:
                self.avoid.setdefault((c.bundle, c.kind), set()).add(c.method)

    def mark_failed(self, bundle: str, kind: str, method: str) -> Capability:
        """The caller saw that `method` reported success but had no effect (e.g. a value that did not stick)."""
        self.avoid.setdefault((bundle, kind), set()).add(method)
        if (prev := self._learned.get((bundle, kind))) is not None and prev.method == method:
            del self._learned[(bundle, kind)]
        return Capability(bundle, kind, method, lane_of(method), False, time.time())

    # --- actions ---

    def run(self, kind: str, t: Target, text: str = "", keys: str = "", dy: int = 0, button: str = "left",
            count: int = 1, only: tuple[str, ...] | None = None, append: bool = False) -> Outcome:
        if (refused := refusal(kind, t, text, append)) is not None:
            return refused
        if kind == "scroll":
            return self.scroll(t, dy)
        if kind == "key_up" and (released := self._release(t, keys)) is not None:
            return released
        if kind == "type" and not append and replaceable(t, text):
            return self.set_text(t, text)
        mods: tuple[str, ...] = ()
        code = None
        if kind in ("key", "key_down", "key_up"):
            from wingman.executor import parse_keys

            code, mod_list = parse_keys(keys)
            mods = tuple(mod_list)
        known = self._learned.get((t.bundle, kind))
        methods = plan(kind, t, text, mods, self.avoid.get((t.bundle, kind), frozenset()), known and known.method)
        if only is not None:
            methods = [m for m in methods if m in only]
        withheld = [m for m in methods if lane_of(m) == FOREGROUND] if self.background_only else []
        methods = [m for m in methods if m not in withheld]
        tried = []
        for m in methods:
            lane = lane_of(m)
            activated = False
            try:
                if lane == FOREGROUND:
                    clicks = m == "hid_click" or m == "hid_keys" and kind == "type" and t.ref is None
                    since = self._may_enter(t, t.point if clicks else None)
                    self.on_foreground(kind, m)
                    activated = not t.frontmost
                    with self._foreground(t, since):
                        ok = self._do(m, kind, t, text, code, mods, dy, button, count)
                else:
                    ok = self._do(m, kind, t, text, code, mods, dy, button, count)
            except Yielded as e:  # called off before the cursor or keyboard was used (or between presses)
                self._called_off(e)
                if e.pressed:
                    return Outcome(False, kind, m, lane, activated,
                                   f"pressed {e.pressed} of {count} times, then stopped: {e}", t.bundle)
                if e.typed is not None and e.typed[0]:
                    return Outcome(False, kind, m, lane, activated, _typed_part(e), t.bundle)
                return Outcome(False, kind, detail=str(e), bundle=t.bundle, refused=e.refused)
            except Exception as e:  # noqa: BLE001 - try the next method, report the last error
                tried.append(f"{m}: {e}")
                continue
            if ok:
                if t.bundle:
                    self._learned[(t.bundle, kind)] = Capability(t.bundle, kind, m, lane, True, time.time())
                return Outcome(True, kind, m, lane, activated, "; ".join(tried), t.bundle)
            tried.append(f"{m}: no effect")
        if withheld:
            return self._needs_cursor(kind, t, withheld[0], tried)
        return Outcome(False, kind, detail="; ".join(tried) or "no method applies", bundle=t.bundle)

    def _needs_cursor(self, kind: str, t: Target, method: str, tried: list[str]) -> Outcome:
        """Background mode: the action was left undone because only the foreground lane could still do it."""
        how = f"{kind} by {method}" + (f", after {'; '.join(tried)}" if tried else "")
        return Outcome(False, kind, detail=NEEDS_CURSOR.format(how=how), bundle=t.bundle, refused="foreground")

    def set_text(self, t: Target, text: str, append: bool = False) -> Outcome:
        """Make the field's content equal `text` (append=False), whatever it held before, so typing the same
        thing twice leaves it there once. A trailing newline is a Return pressed after the content is set.
        append=True, secure fields and multi-line text for a one-line field keep the keystroke behaviour."""
        if (refused := refusal("type", t, text, append)) is not None:
            return refused
        if append or not replaceable(t, text):
            return self.run("type", t, text=text, append=True)
        body, enter = (text[:-1], True) if text.endswith("\n") else (text, False)
        known = self._learned.get((t.bundle, "type"))
        methods = list(REPLACE_METHODS)
        if t.pid is None:
            methods = [m for m in methods if m != "select_all_keys"]
        if known is not None and known.method in methods and lane_of(known.method) == BACKGROUND:
            methods.remove(known.method)
            methods.insert(0, known.method)
        # A method once seen not to work in this app is tried after the others, never dropped: each one is checked by
        # reading the field back, and with all of them dropped typing had nothing left ("no method applies").
        # Background methods, avoided or not, still come before your keyboard.
        avoid = self.avoid.get((t.bundle, "type"), set())
        methods = sorted(methods, key=lambda m: (lane_of(m) == FOREGROUND, m in avoid))
        withheld = [m for m in methods if lane_of(m) == FOREGROUND] if self.background_only else []
        methods = [m for m in methods if m not in withheld]
        tried: list[str] = []
        done: Outcome | None = None
        for m in methods:
            lane = lane_of(m)
            try:
                if lane == FOREGROUND:
                    with self.b.key_target(t) as focusable:
                        if not focusable:
                            tried.append(f"{m}: the field cannot be focused")  # don't take the screen for nothing
                            continue
                        since = self._may_enter(t)
                        self.on_foreground("type", m)
                        with self._foreground(t, since):
                            ok, verified = self._replace_checked(m, t, body, enter)
                else:
                    ok, verified = self._replace_checked(m, t, body, enter)
            except Yielded as e:  # called off: not a method that failed
                self._called_off(e)
                if e.typed is not None and e.typed[0]:
                    return Outcome(False, "type", m, lane, lane == FOREGROUND and not t.frontmost, _typed_part(e),
                                   t.bundle)
                return Outcome(False, "type", detail=str(e), bundle=t.bundle, refused=e.refused)
            except Exception as e:  # noqa: BLE001 - try the next method
                tried.append(f"{m}: {e}")
                continue
            if not ok:
                tried.append(f"{m}: not possible here")
                continue
            done = Outcome(True, "type", m, lane, lane == FOREGROUND and not t.frontmost, "; ".join(tried), t.bundle,
                           verified)
            if verified is False:
                tried.append(f"{m}: read back different")
                continue  # setting the content again another way is harmless
            if t.bundle:
                self._learned[(t.bundle, "type")] = Capability(t.bundle, "type", m, lane, True, time.time())
            return done
        if done is not None:
            done.detail = "; ".join(tried)
            return done
        if withheld:
            return self._needs_cursor("type", t, withheld[0], tried)
        return Outcome(False, "type", detail="; ".join(tried) or "no method applies", bundle=t.bundle)

    def _replace_checked(self, m: str, t: Target, body: str, enter: bool) -> tuple[bool, bool | None]:
        """Set the content with `m`, read it back, and only then press Return: Return first would navigate to whatever
        the field shows (Chrome's address field adds its own suggestion after the typed text) and the read-back would
        then see the page's address instead of what was typed."""
        if not self._replace(m, t, body):
            return False, None
        verified = self._verify(t, body, m)
        if enter and verified is not False:
            self._key(m, t, "return")
        return True, verified

    def _key(self, m: str, t: Target, name: str) -> None:
        """One key for the field `m` just filled: to the app's process through key_target (background methods), or
        through the real keyboard inside the foreground lane."""
        from wingman.executor import KEYCODES

        code = KEYCODES[name]
        if lane_of(m) == FOREGROUND or t.pid is None:
            self._key_event(None, code, True, 0)
            self._key_event(None, code, False, 0)
            return
        with self.b.key_target(t):
            self.b.key_event(t.pid, code, True, 0)
            self.b.key_event(t.pid, code, False, 0)

    def _replace(self, m: str, t: Target, body: str) -> bool:
        from wingman.executor import KEYCODES, MODIFIER_FLAGS

        b = self.b
        pid = t.pid if m == "select_all_keys" else None
        if m == "ax_value":
            return b.set_attr(t.ref, "AXValue", body)
        with b.key_target(t) as focused:
            if not focused:
                return False  # the keys would land in whatever else has focus, even in the foreground
            cmd, shift = MODIFIER_FLAGS["Command"], MODIFIER_FLAGS["Shift"]
            if m == "select_all_keys":
                # cmd+a is a menu key equivalent and does nothing in an inactive app; these two are text key
                # bindings and select everything in background web inputs, textareas and native text views.
                keys = [(KEYCODES["up"], cmd), (KEYCODES["down"], cmd | shift)]
            else:
                keys = [(KEYCODES["a"], cmd)]
            for code, flags in keys:
                self._key_event(pid, code, True, flags)
                self._key_event(pid, code, False, flags)
            time.sleep(0.05)  # let the selection land before the first character replaces it
            if body:
                self._type_chars(pid, body)
            else:
                self._key_event(pid, KEYCODES["delete"], True, 0)
                self._key_event(pid, KEYCODES["delete"], False, 0)
        return True

    def _verify(self, t: Target, body: str, m: str = "") -> bool | None:
        """Read the field back. In a web page a mismatch is 'unknown': Chrome stops updating Accessibility values
        of a covered window although the page has the new value (docs/experiments.md). The typed text followed by more
        is an inline suggestion (Chrome's address field completes "humanbenchmark.com/reaction" to ".../reaction/test",
        the added part selected): Delete removes it, once, and the field is read again. Not a failure of the method."""
        deadline = time.monotonic() + VERIFY_S
        dropped = False
        while True:
            value = self.b.value(t.ref)
            if value == body:
                return True
            if (body and not dropped and value is not None and len(value) > len(body)
                    and value.lower().startswith(body.lower())):
                dropped = True
                self._key(m or "ax_value", t, "delete")
                deadline = time.monotonic() + VERIFY_S
                continue
            if time.monotonic() >= deadline:
                return None if t.web or value is None else False
            time.sleep(0.02)

    def scroll(self, t: Target, dy: int) -> Outcome:
        """Scroll the view under the target by dy lines (negative = down; 5 lines = about a page) and check that it
        moved. Web pages: PageDown/PageUp and arrow keys to the pid; native views: the scroll bar's arrow buttons;
        last, a real scroll wheel through the foreground lane. A web page whose window is visible but did not move
        is at its end: the real wheel would not move it either, so it is not used (same for a native view whose scroll
        bar buttons were pressed). A fully covered web page gets the real wheel at once: Chrome holds keys sent to
        it and would apply them on uncovering, on top of the wheel."""
        down = dy < 0
        if t.web and self.b.covered(t):
            methods = ["hid_wheel"]  # keys to a fully covered page are held and applied on uncovering: no double scroll
        elif t.web:
            methods = ["pid_scroll_keys", "hid_wheel"]
        elif t.pid is not None:
            methods = ["ax_scroll_bar", "hid_wheel"]
        else:
            methods = ["hid_wheel"]
        avoid = self.avoid.get((t.bundle, "scroll"), set())
        methods = [m for m in methods if m not in avoid]
        withheld = [m for m in methods if lane_of(m) == FOREGROUND] if self.background_only else []
        methods = [m for m in methods if m not in withheld]
        if not methods and withheld:
            return self._needs_cursor("scroll", t, withheld[0], [])
        probe = self.b.scroll_probe(t)
        before = probe()
        tried: list[str] = []
        background_ran = False
        for m in methods:
            if m == "hid_wheel":
                if t.point is None and t.ref is not None:
                    t.point = self.b.frame_center(t.ref)
                if t.point is None:
                    tried.append("hid_wheel: no point to scroll at")
                    continue
                if background_ran:
                    break  # a background method reached the view and it did not move: it is at its end
            lane = lane_of(m)
            try:
                if lane == FOREGROUND:
                    since = self._may_enter(t, t.point)
                    self.on_foreground("scroll", m)
                    with self._foreground(t, since):
                        # watch from here: a window that was covered reports stale positions until it is in front
                        fg_probe = self.b.scroll_probe(t)
                        fg_before = fg_probe()
                        done = self._scroll_step(m, t, dy)
                        moved = done and self._moved(fg_probe, fg_before, FOREGROUND_SETTLE_S)
                else:
                    done = self._scroll_step(m, t, dy)
                    moved = done and self._moved(probe, before)
                    background_ran = background_ran or done
            except Yielded as e:  # called off: not a method that failed
                self._called_off(e)
                return Outcome(False, "scroll", detail=str(e), bundle=t.bundle, refused=e.refused)
            except Exception as e:  # noqa: BLE001 - try the next method
                tried.append(f"{m}: {e}")
                continue
            if moved:
                if t.bundle:
                    self._learned[(t.bundle, "scroll")] = Capability(t.bundle, "scroll", m, lane, True, time.time())
                return Outcome(True, "scroll", m, lane, lane == FOREGROUND and not t.frontmost, "; ".join(tried),
                               t.bundle, verified=True)
            tried.append(f"{m}: {'nothing moved' if done else 'not possible here'}")
        if withheld and not background_ran:  # the background could not reach the view; the real wheel was not tried
            return self._needs_cursor("scroll", t, withheld[0], tried)
        where = "bottom" if down else "top"
        if t.web and t.pid is not None and not self.b.covered(t):
            detail = f"the page did not move; it is probably already at the {where}"
        elif any("nothing moved" in x for x in tried):
            detail = f"nothing moved; this view is probably already at the {where}, or it does not scroll"
        else:
            detail = "this view cannot be scrolled from here: " + "; ".join(tried)
        return Outcome(False, "scroll", detail=detail, bundle=t.bundle, verified=False)

    def scroll_to(self, t: Target) -> Outcome:
        """Scroll until the element is visible (AXScrollToVisible: works in web pages even when the window is
        covered, and in native lists). Verified by the element's frame entering its view."""
        if t.ref is None:
            return Outcome(False, "scroll", detail="no element to scroll to", bundle=t.bundle)
        if self.b.visible(t):
            return Outcome(True, "scroll", "already_visible", BACKGROUND, bundle=t.bundle, verified=True)
        if not self.b.perform(t.ref, "AXScrollToVisible"):
            return Outcome(False, "scroll", detail="that element cannot be scrolled into view", bundle=t.bundle)
        deadline = time.monotonic() + SCROLL_SETTLE_S
        while time.monotonic() < deadline:
            if self.b.visible(t):
                return Outcome(True, "scroll", "ax_scroll_to_visible", BACKGROUND, bundle=t.bundle, verified=True)
            time.sleep(0.03)
        return Outcome(False, "scroll", "ax_scroll_to_visible", BACKGROUND, bundle=t.bundle, verified=False,
                       detail="asked the app to scroll that element into view, but it is still not visible")

    def _moved(self, probe, before, settle: float | None = None) -> bool:
        deadline = time.monotonic() + (SCROLL_SETTLE_S if settle is None else settle)
        while True:
            if probe() != before:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.03)

    def _scroll_step(self, m: str, t: Target, dy: int) -> bool:
        from wingman.executor import KEYCODES

        b = self.b
        if m == "ax_scroll_bar":
            arrows = b.scroll_arrows(t)  # (up, down) arrow buttons of the vertical scroll bar under the target
            if arrows is None:
                return False
            arrow = arrows[0] if dy > 0 else arrows[1]
            return all(b.perform(arrow, "AXPress") for _ in range(min(abs(dy), MAX_SCROLL_STEPS)))
        if m == "pid_scroll_keys":
            if t.ref is None:  # the page of the app's main window: it must be the task's window
                self._pid_keys_check(t)
            el = b.scroll_focus(t)
            if el is None:
                return False
            with b.key_target(Target(pid=t.pid, ref=el, web=True)) as focused:
                if not focused:
                    return False
                pages, lines = divmod(min(abs(dy), MAX_SCROLL_STEPS), LINES_PER_PAGE)
                page_key, line_key = ("pageup", "up") if dy > 0 else ("pagedown", "down")
                for code in [KEYCODES[page_key]] * pages + [KEYCODES[line_key]] * lines:
                    b.key_event(t.pid, code, True, 0)
                    b.key_event(t.pid, code, False, 0)
            return True
        if m == "hid_wheel":
            for _ in range(min(abs(dy), MAX_SCROLL_STEPS)):
                self._before_wheel(t)
                b.hid_wheel(t.point, 1 if dy > 0 else -1)
            return True
        return False

    def click_at(self, t: Target, button: str = "left", count: int = 1) -> Outcome:
        """A real click at t.point, foreground lane only (canvases). t.ref must be the app's element under the
        point: without one the point is outside the app's windows and the click would hit another app."""
        kind = "right_click" if button == "right" else "double_click" if count == 2 else "click"
        if t.pid is None or t.point is None or t.ref is None:
            return Outcome(False, kind, detail="the point is not inside the app's windows", bundle=t.bundle)
        return self.run(kind, t, button=button, count=count, only=("hid_click",))

    def _do(self, m: str, kind: str, t: Target, text: str, code, mods, dy: int, button: str, count: int) -> bool:
        b = self.b
        if m == "ax_press":
            return b.perform(t.ref, "AXPress")
        if m == "ax_focus":
            with b.key_target(t) as focused:
                return focused
        if m == "ax_show_menu":
            return b.perform(t.ref, "AXShowMenu")
        if m == "hid_click":
            b.hid_click(t.point, button, count, check=self._click_check(t))
            return True
        if m == "ax_value":
            return b.set_attr(t.ref, "AXValue", text)
        if m == "ax_selected_text":
            return b.set_attr(t.ref, "AXSelectedText", text)
        if m == "ax_menu":  # a menu's shortcut acts on the app's key window: it must be the task's (when known)
            if self.task_window is not None and (why := self.b.pid_key_landing(t, self.task_window)):
                raise Yielded(why, "window")
            item = b.menu_item(t.pid, _menu_char(code), [x for x in mods if x != "Command"])
            return item is not None and b.perform(item, "AXPress")
        if m in ("pid_keys", "hid_keys"):
            pid = t.pid if m == "pid_keys" else None
            if kind == "type" and t.ref is not None:
                with b.key_target(t) as focused:
                    if not focused and m == "pid_keys":
                        return False  # the keys would land in whatever window is main instead
                    self._type_chars(pid, text)
                return True
            if m == "pid_keys" and (kind == "key_down" or t.ref is None and kind in ("type", "key")):
                self._pid_keys_check(t)  # no element made main first: they go to whichever window has the keyboard
            if kind == "type":
                if m == "hid_keys" and t.point is not None:
                    b.hid_click(t.point, "left", 1, check=self._click_check(t))
                    time.sleep(0.15)
                self._type_chars(pid, text)
                return True
            flags = _flags(mods)
            if kind == "key" and t.ref is not None:
                with b.key_target(t) as focused:
                    if not focused and m == "pid_keys":
                        return False  # the key would land in whatever window is main instead
                    self._key_event(pid, code, True, flags)
                    time.sleep(0.02)
                    b.key_event(pid, code, False, flags)
                return True
            if kind in ("key", "key_down"):
                self._key_event(pid, code, True, flags)
                if kind == "key_down":
                    self.held.down(pid, code)
                    return True
            if kind in ("key", "key_up"):
                if kind == "key":
                    time.sleep(0.02)
                b.key_event(pid, code, False, flags)
                self.held.up(pid, code)
            return True
        return False

    def _click_check(self, t: Target) -> Callable[[str], None]:
        """The one check of a click with the real cursor, on every path (a Reactive model's click, the text brain's,
        a skill's click_at): called by the backend just before the pointer is moved and again just before each
        mouse-down. It raises Yielded when the caller's rule says no (last_moment: he is using the mouse), his input
        cannot be seen (watcher), or the click would not land in the target window (Backend.landing: the topmost window at the point that takes
        clicks), and says once per action what it could not check."""
        noted = []

        def check(stage: str) -> None:
            self._settled()
            if self.last_moment is not None and (why := self.last_moment(stage)):
                raise Yielded(why)
            self._watch(self._since)
            why, unchecked = self.b.landing(t.point, t, self.task_window)
            if why:
                raise Yielded(why, "covered")
            if unchecked and not noted:
                noted.append(unchecked)
                self.on_note(unchecked)
        return check

    def key_down(self, t: Target, keys: str) -> Outcome:
        return self.run("key_down", t, keys=keys)

    def _release(self, t: Target, keys: str) -> Outcome | None:
        """A held key is let go at once, where it was pressed (the app's process, or the real keyboard), with no
        check: a release held back left the key down until HeldKeys let it go up to MAX_HOLD_S later, perhaps with
        another app in front by then. None when the key is not held (nothing to let go of: the usual plan runs)."""
        from wingman.executor import parse_keys

        code, mods = parse_keys(keys)
        where = [pid for pid, c in self.held.held() if c == code]
        if not where:
            return None
        for pid in where:
            self.held.up(pid, code)
            self.b.key_event(pid, code, False, _flags(mods))
        lane = FOREGROUND if None in where else BACKGROUND
        return Outcome(True, "key_up", "hid_keys" if lane == FOREGROUND else "pid_keys", lane, bundle=t.bundle)

    def key_up(self, t: Target, keys: str) -> Outcome:
        return self.run("key_up", t, keys=keys)

    def release_all_keys(self) -> None:
        self.held.release_all()

    def _release_key(self, pid: int | None, code: int) -> None:
        self.b.key_event(pid, code, False, 0)

    def select_option(self, t: Target, option: str) -> Outcome:
        """Choose `option` in a pop-up menu. Web <select>: focus it and type the option's name (its options are
        not in the Accessibility tree while closed). Native pop-up button: open it and press the matching item."""
        if t.ref is None:
            return Outcome(False, "select", detail="no element", bundle=t.bundle)
        if (refused := refusal("select", t)) is not None:
            return refused
        if t.web:
            with self.b.key_target(t) as focused:
                if not focused:
                    return Outcome(False, "select", detail="could not focus the <select> without activating the app",
                                   bundle=t.bundle)
                # Typing selects by prefix within a ~1 s type-ahead window: a second selection typed sooner would be
                # read as one long name.
                time.sleep(max(0.0, self._last_typeahead.get(t.pid, 0.0) + TYPEAHEAD_S - time.monotonic()))
                self.b.type_chars(t.pid, option)
                self._last_typeahead[t.pid] = time.monotonic()
            return Outcome(True, "select", "type_select", BACKGROUND, bundle=t.bundle)
        # AXPress opens a real menu on screen (above your windows, at the button) and an item press closes it with
        # a ~0.3 s fade. Pressing the button again during the fade leaves a menu stuck open, so wait it out.
        self._wait_menu_closed(t.pid)
        if not self.b.perform(t.ref, "AXPress"):
            return Outcome(False, "select", detail="could not open the pop-up", bundle=t.bundle)
        items = self.b.popup_items(t.ref)
        wanted = option.strip().lower()
        match = next((r for title, r in items if title.strip().lower() == wanted), None) or \
            next((r for title, r in items if title.strip().lower().startswith(wanted)), None)
        if match is not None and self.b.perform(match, "AXPress"):
            self._wait_menu_closed(t.pid)
            return Outcome(True, "select", "ax_menu_pick", BACKGROUND, bundle=t.bundle)
        from wingman.executor import KEYCODES

        self.b.key_event(t.pid, KEYCODES["escape"], True, 0)  # Esc to the app closes its open menu
        self.b.key_event(t.pid, KEYCODES["escape"], False, 0)
        self._wait_menu_closed(t.pid)
        return Outcome(False, "select", detail=f"no item {option!r} in {[title for title, _ in items][:12]}",
                       bundle=t.bundle)

    def _wait_menu_closed(self, pid: int | None, timeout: float = 1.0) -> bool:
        deadline = time.monotonic() + timeout
        while self.b.menu_open(pid):
            if time.monotonic() > deadline:
                return False
            time.sleep(0.03)
        return True

    def adjust(self, t: Target, steps: int) -> Outcome:
        """Sliders, steppers, range inputs: AXIncrement / AXDecrement `steps` times (negative = down)."""
        if (refused := refusal("adjust", t)) is not None:
            return refused
        action = "AXIncrement" if steps > 0 else "AXDecrement"
        if t.ref is None or action not in t.actions:
            return Outcome(False, "adjust", detail=f"element has no {action}", bundle=t.bundle)
        ok = all(self.b.perform(t.ref, action) for _ in range(min(abs(steps), MAX_SCROLL_STEPS)))
        return Outcome(ok, "adjust", "ax_increment", BACKGROUND, bundle=t.bundle)


def _typed_part(e: Yielded) -> str:
    """What real typing stopped part-way typed, exactly, for the model: so it neither types it again nor thinks it
    is all there."""
    done, whole = e.typed
    return f"typed {len(done)} of {len(whole)} characters ({done!r}), then stopped: {e}"


def _flags(mods) -> int:
    from wingman.executor import MODIFIER_FLAGS

    flags = 0
    for m in mods:
        flags |= MODIFIER_FLAGS[m]
    return flags


def _menu_char(code: int | None) -> str:
    from wingman.executor import KEYCODES

    name = next((k for k, v in KEYCODES.items() if v == code and len(k) == 1), "")
    return name.upper()
