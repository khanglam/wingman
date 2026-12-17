"""Watch how I do it: you show Wingman how to do something, and it learns from what it saw.

    "watch me", "let me show you"   ──► it stops acting. Each click, key and scroll of yours is recorded with the
                                       element under it (role and label), the app, window and page, and what changed
    "done", "your turn", Resume     ──► it says what it understood, keeps lessons for that app and site (source
                                       "shown", ranked with what you told it), a macro when the steps replay cleanly,
                                       and carries on with the task it was doing, with your steps in its prompt

The phrases are matched on the whole utterance (no model call; a request that only mentions watching is a request).
Each event is read as it arrives, on a thread of its own: the element under a click, the focused field (and whether it
is a password field) for a key, the app, window and page address. One read of the window once you pause says what
your steps changed. No screenshots.

What you type is never kept as you typed it. A typing step says what kind of thing went where ("typed an email address
into 'Email'"); only an address (in the address bar or anywhere) is kept, reduced to its host and path (a query string
or fragment can carry a token). Nothing at all is kept from a password field: the input watcher drops the characters
while macOS's secure input is on, and a field that was a password field, or could not be told apart in time, keeps
nothing. The literal text lives only in memory while its field is being typed in. A lesson from a demonstration with
typing in it is kept local: never sent to the cloud advisor (advisor.LocalKept). In a macro, what was typed becomes a
parameter, filled from the request when it named the value.

Nothing is recorded at any other time, nor what you do in Wingman's own panel.
"""

from __future__ import annotations

import queue
import re
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Callable
from urllib.parse import urlsplit

from wingman import author
from wingman.executor import KEYCODES, MODIFIER_FLAGS
from wingman.lessons import (ADDRESS_LABEL, MAX_CHARS, SHOWN, SUPERSEDE_SIMILARITY, address_of, host_of, plain_words,
                             rejection, similarity, site_of)
from wingman.live.instant import control_intent, normalize
from wingman.live.skill_driver import MACRO_MAX_STEPS, MACRO_MIN_STEPS
from wingman.perception import TEXT_INPUT_ROLES, Element, Observation
from wingman.skills import slugify
from wingman.world import Halt

MAX_STEPS = 200         # steps kept per demonstration; past it the rest is not kept, and the end says so
RAW_CAP = 5000          # input events waiting to be read; past it they are counted, not kept
TYPED_CAP = 200         # characters held per field while it is typed in
VIEW_TEXTS = 300        # texts kept from one read of the window, to tell what a step changed
SETTLE_S = 0.8          # you paused this long: the window is read to see what your steps changed
SCROLL_GAP_S = 1.5      # scrolls closer together than this are one step
DOUBLE_CLICK_PT = 6     # a second click this close to the first, counted by macOS as a double click
IDLE_END_S = 300.0      # nothing from you for this long ends the demonstration (what was shown is kept)
CORRECT_S = 120.0       # after one with no task running, a reply may correct what it understood this long
LINES_SHOWN = 12        # steps the step brain is shown when the task carries on

START = re.compile(r"(?:(?:no|wait|hold on|here|look|just|stop|actually)[,\s]+)*"
                   r"(?:let me show you|i'?ll show you|i will show you|watch me(?: do it)?"
                   r"|watch how i do (?:it|this|that)|watch what i do|let me demonstrate|i'?ll demonstrate)"
                   r"(?:\s+how(?:\s+(?:to do (?:it|this|that)|it'?s done|it works))?)?(?:\s+(?:first|once|instead))?")
END = re.compile(r"(?:(?:i'?m|i am)\s+)?(?:all\s+)?(?:done|finished)(?:\s+now)?"
                 r"|that'?s (?:it|all|how(?: you do it)?)|there you go|your turn|over to you"
                 r"|(?:now\s+)?you (?:try|do it|go)|stop watching|got it\??")
DISCARD = re.compile(r"cancel|discard(?: it| that)?|never ?mind|forget (?:it|that)|scratch that")
CORRECTION = re.compile(r"(?:no|nope|not|actually|wrong|that'?s not|that is not|i meant|instead|don'?t|do not"
                        r"|rather)\b")

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.IGNORECASE)
DATE = re.compile(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}")
URLISH = re.compile(r"(?P<scheme>[a-z][a-z0-9+.-]*://)?(?P<host>(?:[a-z0-9-]+\.)+(?P<tld>[a-z]{2,24}))(?::\d+)?"
                    r"(?:[/?#]\S*)?", re.IGNORECASE)
# Top-level domains a bare host typed without a scheme must end in to be taken for an address (any two-letter
# country code counts too); "notes.txt" or "hello.world" typed into the address bar is a search.
TLDS = {"com", "org", "net", "edu", "gov", "mil", "int", "io", "dev", "app", "ai", "co", "me", "info", "biz", "xyz",
        "site", "online", "tech", "cloud", "page", "blog", "shop", "store", "news", "wiki", "art", "design", "games",
        "live", "media", "social", "tools", "studio", "network", "systems", "software", "email", "photos", "video"}
TOKEN_SEGMENT = 16      # a path segment this long or longer is taken for an id or a token, not a word

MODS = (("cmd", MODIFIER_FLAGS["Command"]), ("ctrl", MODIFIER_FLAGS["Control"]), ("alt", MODIFIER_FLAGS["Alternate"]),
        ("shift", MODIFIER_FLAGS["Shift"]))
KEY_NAMES: dict[int, str] = {}
for _name, _code in KEYCODES.items():
    KEY_NAMES.setdefault(_code, _name)  # the first name of a key: "return" (not "enter"), "delete", "escape"
SPECIAL_KEYS = {"return", "tab", "escape", "delete", "forwarddelete", "home", "end", "pageup", "pagedown", "left",
                "right", "down", "up"} | {f"f{i}" for i in range(1, 13)}
MOVES_FOCUS = {"return", "tab", "escape"}  # keys after which the focused field or the page may be another
EDIT_SHORTCUTS = {"l", "a", "c", "x", "v", "z"}  # cmd+these stay on the page (cmd+l only moves to the address bar)
POINTER = {"click", "double_click", "right_click"}
PAST = {"click": "clicked", "double_click": "double-clicked", "right_click": "right-clicked"}


def _said(text: str) -> str:
    return normalize(text).lower().replace("’", "'")


def starts(text: str) -> bool:
    """"watch me", "let me show you", "watch how I do it", ... as the whole utterance."""
    return bool(START.fullmatch(_said(text)))


def ends(text: str) -> bool:
    """"done", "that's it", "your turn", "stop watching", "resume", ... as the whole utterance."""
    said = _said(text)
    return bool(END.fullmatch(said)) or control_intent(said) == "resume"


def discards(text: str) -> bool:
    """"cancel", "discard", "never mind", ... as the whole utterance: stop watching and keep nothing."""
    return bool(DISCARD.fullmatch(_said(text)))


def keys_shown(keys: str) -> str:
    """"cmd+l" -> "cmd+L", "return" -> "Return": a key as a person writes it."""
    *mods, key = keys.split("+")
    return "+".join([*mods, key.upper() if len(key) == 1 else key.title()])


def key_variants(keys: str) -> list[str]:
    """How a model may write a combination it was shown as "cmd+l": "cmd+l", "command+l", "cmd-l", "⌘l", "⌘+l"."""
    if "+" not in keys:
        return []
    *mods, key = keys.split("+")
    words = {"cmd": ("command", "⌘"), "ctrl": ("control", "⌃"), "alt": ("option", "⌥"), "shift": ("shift", "⇧")}
    out = [keys, keys.replace("+", "-")]
    out.append("+".join([*(words[m][0] for m in mods), key]))
    out.append("".join(words[m][1] for m in mods) + key)
    out.append("+".join([*(words[m][1] for m in mods), key]))
    return list(dict.fromkeys(out))


def is_address(text: str) -> bool:
    """`text` is an address: no spaces, and a scheme, or a host ending in a plausible top-level domain."""
    m = URLISH.fullmatch((text or "").strip())
    return m is not None and bool(m.group("scheme") or m.group("tld").lower() in TLDS or len(m.group("tld")) == 2)


def readable_segment(segment: str) -> bool:
    """A path segment that reads as a word ("tests", "reactiontime", "v1"), not an id or a token: short, no long run
    of hex, not mostly digits, not letters mixed with several digits or with both cases and digits (base64)."""
    if not segment or len(segment) >= TOKEN_SEGMENT or not re.fullmatch(r"[A-Za-z0-9._~-]+", segment):
        return False
    digits = sum(c.isdigit() for c in segment)
    if digits * 2 > len(segment) or digits >= 3 or re.fullmatch(r"[0-9a-fA-F]{8,}", segment):
        return False
    return not (digits and re.search(r"[a-z]", segment) and re.search(r"[A-Z]", segment))


def reduce_url(text: str) -> str:
    """An address as it may be kept: the host and the readable start of its path, no scheme, "www.", query string or
    fragment; at the first segment that looks like an id or a token the rest becomes "…"
    ("https://www.x.com/a/b?token=1#f" -> "x.com/a/b", "docs.google.com/document/d/1AbC.../edit" ->
    "docs.google.com/document/d/…"). "" when `text` is not an address."""
    value = (text or "").strip()
    if not is_address(value):
        return ""
    parts = urlsplit(value if "://" in value else f"//{value}")
    host = (parts.hostname or "").lower().removeprefix("www.")
    if "." not in host:
        return ""
    kept = []
    for segment in (s for s in parts.path.split("/") if s):
        if not readable_segment(segment):
            kept.append("…")
            break
        kept.append(segment)
    return "/".join([host, *kept])


def host_only(text: str) -> str:
    """`text` with every address in it cut down to its host: what a cloud model may be told of a lesson."""
    def host(m: re.Match) -> str:
        found = m.group(0)
        address = found.rstrip(".,;:'\")")
        reduced = reduce_url(address)
        return reduced.split("/", 1)[0] + found[len(address):] if reduced else found
    return URLISH.sub(host, text)


def _luhn(digits: str) -> bool:
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def typed_kind(text: str) -> str:
    """What kind of thing was typed, in words that carry none of it: "an email address", "a card number", ..."""
    t = text.strip()
    digits = re.sub(r"[\s-]", "", t)
    if EMAIL.fullmatch(t):
        return "an email address"
    if digits.isdigit():
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return "a card number"
        return "a code" if len(digits) == 6 and digits == t else "a number"
    if DATE.fullmatch(t):
        return "a date"
    return "a word" if len(t.split()) == 1 else "some text"


def changes_page(step: Shown) -> bool:
    """After this step the page (and what is where on it) may be another: a click, Return or Escape, a shortcut."""
    if step.kind in POINTER:
        return True
    if step.kind != "key":
        return False
    *mods, key = step.text.split("+")
    return key in ("return", "escape") or (("cmd" in mods or "ctrl" in mods) and key not in EDIT_SHORTCUTS)


# ---------------------------------------------------------------------------------------------- what was seen


@dataclass
class Shown:
    """One step of a demonstration. Nothing in it is what you typed, except an address reduced to host and path."""

    kind: str                   # click | double_click | right_click | type | key | scroll | said
    at: float = 0.0             # seconds since it began watching
    app: str = ""
    pid: int | None = None
    window: str = ""
    site: str = ""              # the page's host in a browser, "*.ext" for a document window, else ""
    url: str = ""               # the address the browser showed at the step (host and path)
    role: str = ""              # the element acted on
    label: str = ""
    text: str = ""              # an address typed (host and path), the keys ("cmd+l"), or what you said to Wingman
    typed: str = ""             # what kind of thing was typed ("an email address"); the text itself is not kept
    secure: bool = False        # a password field (role or subrole AXSecureTextField, or secure input was on)
    withheld: bool = False      # nothing typed here is kept: a password field, or the field could not be told in time
    local: bool = False         # typed something other than an address: its lessons never leave the Mac
    from_request: str = ""      # what was typed, where the request itself names it (a macro fills it from there)
    dy: int = 0                 # scroll: lines, positive up
    point: tuple | None = None
    target: dict | None = None  # world.Locator of the element, to find it again when a macro replays
    unsettled: bool = False     # no read of this same page backs its target: a macro would not find it again
    changed: str = ""           # what changed, read when you paused
    together: int = 0           # ... after this many steps before it as well (no pause between them)
    reached: str = ""           # the address the browser showed after it, when that changed

    def _what(self) -> str:
        role = self.role.removeprefix("AX")
        return f"{role} '{self.label}'" if self.label else f"an unnamed {role}" if role else "a point in the window"

    def phrase(self) -> str:
        """The step in a few words, every name exactly as it was on screen."""
        if self.kind in POINTER:
            return f"{PAST[self.kind]} the password field" if self.secure else f"{PAST[self.kind]} {self._what()}"
        if self.kind == "type":
            into = f" into {self._what()}" if self.label or self.role else ""
            if self.secure:
                return "typed into a password field"
            if self.withheld:
                return f"typed into {self._what()}" if into else "typed something"
            return f"typed '{self.text}'{into}" if self.text else f"typed {self.typed}{into}"
        if self.kind == "key":
            return f"pressed '{keys_shown(self.text)}'"
        if self.kind == "scroll":
            return f"scrolled {'up' if self.dy > 0 else 'down'}"
        return f"said '{self.text}'"

    def told(self) -> str:
        """The step as said back to you: "pressed ⌘L", "typed an email address into 'Email'"."""
        if self.kind == "key":
            mods = {"cmd": "⌘", "ctrl": "⌃", "alt": "⌥", "shift": "⇧"}
            *held, key = keys_shown(self.text).split("+")
            return "pressed " + "".join(mods[m] for m in held) + key
        if self.kind == "type" and not self.withheld:
            what = f"'{self.text}'" if self.text else self.typed
            return f"typed {what}" + (f" into '{self.label}'" if self.label else "")
        if self.kind in POINTER and self.label and not self.secure:
            return f"{PAST[self.kind]} '{self.label}'"
        return self.phrase()

    def imperative(self) -> str:
        """The step as an instruction for next time."""
        if self.kind in POINTER:
            verb = {"click": "click", "double_click": "double-click", "right_click": "right-click"}[self.kind]
            return f"{verb} '{self.label}'" if self.label else f"{verb} {self.phrase().split(' ', 1)[1]}"
        if self.kind == "type":
            into = f" into '{self.label}'" if self.label else ""
            if self.secure:
                return "type into the password field"
            if self.withheld:
                return f"type{into}" if into else "type"
            return f"type '{self.text}'{into}" if self.text else f"type {self.typed}{into}"
        if self.kind == "key":
            return f"press '{keys_shown(self.text)}'"
        return self.phrase()

    def record(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", 0, False) or k == "kind"}


@dataclass
class View:
    """One read of an app's window: what steps changed is told by comparing two."""

    app: str
    title: str
    url: str
    site: str
    texts: list[str]
    obs: Observation


def view_of(obs: Observation, title: str) -> View:
    texts: list[str] = []
    for e in obs.elements:
        for t in (e.label, "" if e.role in TEXT_INPUT_ROLES else e.value):  # a field's text is yours, not the app's
            t = " ".join((t or "").split())
            if t and t not in texts:
                texts.append(t)
    return View(obs.app, title, reduce_url(address_of(obs)), site_of(obs, title), texts[:VIEW_TEXTS], obs)


def change(before: View, after: View, typed: list[str] = ()) -> str:
    """What differs between two reads of one window, in a few words: "now at x.com/y; shows 'Start', 'Score'". A new
    text that holds something you typed (a message you sent, a name you entered) is left out."""
    parts = []
    if after.url and after.url != before.url:
        parts.append(f"now at {after.url[:80]}")
    elif after.title and after.title != before.title:
        parts.append(f"window now '{after.title[:60]}'")
    old = set(before.texts)
    mine = [plain_words(t) for t in typed]
    new = [t for t in after.texts if t not in old and 2 <= len(t) <= 60 and t != after.title
           and not any(m in plain_words(t) for m in mine)][:3]
    if new:
        parts.append("shows " + ", ".join(f"'{t}'" for t in new))
    return "; ".join(parts) or "nothing visible changed"


def locator(view: View | None, el: Element | None, point: tuple | None) -> dict | None:
    """The element as a macro finds it again (world.Locator): role, label, and which of its twins it is."""
    if el is None or not el.label:
        return None
    twins = [e for e in view.obs.elements if e.role == el.role and e.label == el.label] if view is not None else []
    x, y = point if point is not None else el.center
    index = min(range(len(twins)), key=lambda i: (twins[i].center[0] - x) ** 2 + (twins[i].center[1] - y) ** 2,
                default=0)
    return {"role": el.role, "label": el.label, "index": index}


class MacProbe:
    """The Accessibility reads the recorder needs, on the real desktop."""

    def __init__(self, observer, windows=None):
        self.observer, self.windows = observer, windows

    def element_at(self, x: float, y: float) -> tuple[Element | None, int | None]:
        from wingman.perception import element_at_point

        return element_at_point(x, y)

    def focused(self) -> tuple[Element | None, int | None]:
        from wingman.perception import focused_element

        return focused_element()

    def where(self, pid: int) -> tuple[str, str, str]:
        from wingman.perception import window_context

        return window_context(pid)

    def read(self, pid: int) -> Observation:
        return self.observer.observe(vision=False, pid=pid)

    def title(self, pid: int) -> str:
        from wingman.perception import window_titles

        titles = self.windows.titles(pid) if self.windows is not None else window_titles(pid)
        return titles[0] if titles else ""


class Recorder:
    """Turns your input into steps. feed() takes events from the input watcher's thread (control.Control.observe).
    Each is read as it arrives, on a thread of its own once started: what was under a click or had the focus, and the
    app, window and address then. A read made while a later click or focus-moving key was already waiting may have
    seen what came after it, so it is marked stale: the element is not trusted, and typing read that way keeps
    nothing. pump(), on the session's thread, makes the steps."""

    def __init__(self, probe, clock: Callable[[], float], own_pids: set | frozenset = frozenset(),
                 log: Callable[[str], None] = lambda line: None, request: str = ""):
        self.probe, self.clock, self.own, self.log, self.request = probe, clock, set(own_pids), log, request
        self.raw: list = []
        self.steps: list[Shown] = []
        self.began = clock()
        self.last_input = self.began
        self.views: dict[int, View] = {}
        self.dropped = 0              # steps past MAX_STEPS, not kept
        self.overflow = 0             # input events past RAW_CAP (or the reader's queue), not kept
        self._typing: Shown | None = None
        self._literal = ""            # what is being typed into the open field: in memory only, until it closes
        self._typed: list[str] = []   # ... what was typed, in memory only, to keep it out of "what changed"
        self._field: tuple | None = None
        self._since: list[Shown] = []  # steps since the window was last read
        self._last_click = ""         # what the last click hit: "password", "unknown" (not read) or ""
        self._scroll_at = 0.0
        self._read_scroll_at: float | None = None  # the reader's last scroll: the next one close to it needs no read
        self._read_focus: tuple | None = None      # the field the reader last saw focused
        self._lock = threading.Lock()
        self._inbox: queue.Queue | None = None
        self._reader: threading.Thread | None = None

    def start(self) -> None:
        """Read events on a thread of their own from now on (without it, feed() reads them itself)."""
        self._inbox = queue.Queue(maxsize=RAW_CAP)
        self._reader = threading.Thread(target=self._read_inbox, name="wingman-demonstration", daemon=True)
        self._reader.start()

    def feed(self, event: dict) -> None:
        now = self.clock()
        self.last_input = now
        if self._inbox is None:
            self._read(now, event)
            return
        try:
            self._inbox.put_nowait((now, event))
        except queue.Full:  # the reader is stuck on an app that does not answer
            self.overflow += 1

    def drain(self, timeout: float = 2.0) -> bool:
        """Wait until every event fed so far has been read. True if they were in time."""
        deadline = time.monotonic() + timeout
        while self._inbox is not None and self._inbox.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)
        return True

    def look(self, pid: int | None) -> View | None:
        """Read the app's window now, and keep it as the state the next steps start from."""
        if pid is None or pid in self.own:
            return None
        try:
            view = view_of(self.probe.read(pid), self.probe.title(pid))
        except Exception as e:  # noqa: BLE001 - an app that quit or does not answer: the steps still count
            self.log(f"(could not read the window while watching: {e})")
            return None
        self.views[pid] = view
        return view

    def pump(self) -> None:
        with self._lock:
            events, self.raw = self.raw, []
        for at, event in events:
            kind = event.get("kind")
            try:
                if kind == "click":
                    self._click(at, event)
                elif kind == "scroll":
                    self._scroll(at, event)
                elif kind == "key":
                    self._key(at, event)
            except Exception as e:  # noqa: BLE001 - one unreadable step must not end the demonstration
                self.log(f"(a step could not be read while watching: {e})")
        if self._since and self._typing is None and self.clock() - self.last_input >= SETTLE_S:
            self._settle()

    def said(self, text: str) -> None:
        """Something you said or typed to Wingman while showing it: kept with the steps, in order."""
        self._close_typing()
        self._add(Shown("said", at=round(self.clock() - self.began, 2), text=" ".join(text.split())[:200]))

    def finish(self) -> list[Shown]:
        if self._inbox is not None:
            self.drain()
            self._inbox.put(None)
            self._reader.join(timeout=1.0)
            self._inbox = None
        self.pump()
        self._close_typing()
        if self._since:
            self._settle()
        self._typed = []
        return list(self.steps)

    # ------------------------------------------------------------------ reading events as they arrive

    def _read_inbox(self) -> None:
        while True:
            item = self._inbox.get()
            try:
                if item is None:
                    return
                self._read(*item)
            finally:
                self._inbox.task_done()

    def _read(self, at: float, event: dict) -> None:
        kind = event.get("kind")
        try:
            if kind == "click" or (kind == "scroll" and (self._read_scroll_at is None
                                                         or at - self._read_scroll_at > SCROLL_GAP_S)):
                hit = self.probe.element_at(float(event["x"]), float(event["y"]))
                event = {**event, "hit": hit, "where": self._where(hit[1])}
                self._read_focus = None
            elif kind == "key":
                focus = self.probe.focused()
                event = {**event, "focus": focus}
                key = self._focus_key(focus)
                if key != self._read_focus or not _printable(event):
                    event["where"] = self._where(focus[1])
                self._read_focus = key
            if kind in ("click", "key"):
                event["stale"] = self._moved_after()
        except Exception as e:  # noqa: BLE001 - an app that does not answer: the event is still a step
            self.log(f"(could not read what you acted on: {e})")
            event = {**event, "stale": True}
        self._read_scroll_at = at if kind == "scroll" else None
        with self._lock:
            if len(self.raw) >= RAW_CAP:
                self.overflow += 1
            else:
                self.raw.append((at, event))

    def _where(self, pid: int | None) -> tuple | None:
        return self.probe.where(pid) if pid is not None and pid not in self.own else None

    def _moved_after(self) -> bool:
        """A click or a focus-moving key was waiting behind the event just read: the read may show its effect."""
        if self._inbox is None:
            return False
        with self._inbox.mutex:
            waiting = list(self._inbox.queue)
        return any(item is not None and _moves(item[1]) for item in waiting)

    @staticmethod
    def _focus_key(focus: tuple) -> tuple:
        el, pid = focus
        return (pid, el.role, el.label, round(el.x), round(el.y)) if el is not None else (pid,)

    # ------------------------------------------------------------------ events

    def _click(self, at: float, event: dict) -> None:
        self._close_typing()
        point = (float(event["x"]), float(event["y"]))
        last = self.steps[-1] if self.steps else None
        if (not event.get("right") and int(event.get("clicks") or 1) >= 2 and last is not None
                and last.kind in ("click", "double_click") and last.point is not None
                and abs(last.point[0] - point[0]) + abs(last.point[1] - point[1]) <= DOUBLE_CLICK_PT):
            last.kind = "double_click"
            return
        el, pid = event.get("hit") or (None, None)
        if pid in self.own:
            return
        if event.get("stale"):
            el = None  # read after the page may have moved on: what was hit is not known
        self._last_click = "unknown" if el is None else "password" if el.masked else ""
        step = self._step("right_click" if event.get("right") else "click", at, pid, el, point, event.get("where"))
        self._add(step)

    def _scroll(self, at: float, event: dict) -> None:
        dy = int(event.get("dy") or 0)
        if not dy:
            return
        last = self.steps[-1] if self.steps else None
        if last is not None and last.kind == "scroll" and at - self._scroll_at <= SCROLL_GAP_S:
            last.dy += dy
            self._scroll_at = at
            return
        self._close_typing()
        _, pid = event.get("hit") or (None, None)
        if pid in self.own:
            return
        step = self._step("scroll", at, pid, None, None, event.get("where"))
        step.dy = dy
        self._scroll_at = at
        self._add(step)

    def _key(self, at: float, event: dict) -> None:
        flags, chars = int(event.get("flags") or 0), str(event.get("chars") or "")
        name = KEY_NAMES.get(int(event.get("keycode", -1)), "")
        mods = [m for m, bit in MODS if flags & bit]
        command = "cmd" in mods or "ctrl" in mods
        if event.get("secure_input") and not command and name not in SPECIAL_KEYS:
            self._type(at, "", event, secure=True)  # macOS secure input was on: a password, its characters dropped
            return
        if name == "delete" and not command and self._typing is not None:
            self._literal = self._literal[:-1]
            return
        if command or name in SPECIAL_KEYS:
            key = name or chars.lower()
            if not key:
                return
            self._close_typing()
            _, pid = event.get("focus") or (None, None)
            if pid in self.own:
                return
            step = self._step("key", at, pid, None, None, event.get("where"))
            step.text = "+".join([*mods, key])
            self._add(step)
        elif chars and chars.isprintable():
            self._type(at, chars, event)

    def _type(self, at: float, chars: str, event: dict, secure: bool = False) -> None:
        el, pid = event.get("focus") or (None, None)
        if pid in self.own:
            return
        where = self._focus_key((el, pid))
        stale = bool(event.get("stale"))
        moved = self._typing is not None and self._field != where
        if moved:  # the focus moved with no click or key in between: neither field's typing can be trusted
            self._typing.withheld = True
        if self._typing is None or moved:
            self._close_typing()
            step = self._step("type", at, pid, el, None, event.get("where"))
            step.secure = secure or (el is not None and el.masked) or (el is None and self._last_click == "password")
            step.withheld = step.secure or stale or moved or (el is None and self._last_click == "unknown")
            self._typing, self._field = self._add(step), where
        if self._typing is None:
            return
        if secure or stale:
            self._typing.secure = self._typing.secure or secure
            self._typing.withheld = True
        if self._typing.withheld:
            self._literal = ""
        else:
            self._literal = (self._literal + chars)[:TYPED_CAP]

    # ------------------------------------------------------------------ helpers

    def _step(self, kind: str, at: float, pid: int | None, el: Element | None, point: tuple | None,
              where: tuple | None) -> Shown:
        """A step with the app, window and address read when it happened (`where`), and its target's locator from the
        last read of the window when that read is of the same page and nothing since could have changed it."""
        view = self.views.get(pid) if pid is not None else None
        if view is None and pid is not None:
            view = self.look(pid)
        app, title, url = where if where is not None else (
            (view.app, view.title, view.url) if view is not None else ("", "", ""))
        url = reduce_url(url)
        site = host_of(url) or site_of(None, title)
        if point is None and el is not None:
            point = el.center
        prev = self._since[-1] if self._since else None
        same_page = view is not None and view.url == url and (prev is None or not changes_page(prev))
        return Shown(kind, at=round(at - self.began, 2), app=app, pid=pid, window=title, site=site, url=url,
                     role=el.role if el is not None else "",
                     label=" ".join(el.label.split())[:80] if el is not None else "",
                     secure=el is not None and el.masked, point=point,
                     target=locator(view if same_page else None, el, point),
                     unsettled=el is not None and bool(el.label) and not same_page)

    def _add(self, step: Shown) -> Shown | None:
        if len(self.steps) >= MAX_STEPS:
            self.dropped += 1
            return None
        self.steps.append(step)
        if step.kind != "said":
            self._since.append(step)
        return step

    def _close_typing(self) -> None:
        typing, literal = self._typing, self._literal
        self._typing, self._field, self._literal = None, None, ""
        if typing is None or typing.withheld:
            if typing is not None:
                typing.local = True
            return
        if not literal.strip():
            self._drop(typing)  # typed, then deleted it all
            return
        address = reduce_url(literal)
        named = re.search(re.escape(literal.strip()), self.request, re.IGNORECASE) if self.request else None
        if address:
            typing.text, typing.typed = address, "an address"
            if "…" in address:  # a link with an id in it: a macro needs it whole, from the request
                typing.from_request = named.group(0) if named else ""
                self._typed.append(literal.strip())
            return
        search = ADDRESS_LABEL.search(typing.label or "")
        typing.typed, typing.local = "a search" if search else typed_kind(literal), True
        typing.from_request = named.group(0) if named else ""
        if len(literal.strip()) >= 3:
            self._typed.append(literal.strip())

    def _drop(self, step: Shown) -> None:
        if step in self.steps:
            self.steps.remove(step)
        if step in self._since:
            self._since.remove(step)

    def _settle(self) -> None:
        """Read the window once you paused: what the steps since the last read changed, and the targets that a read
        of the same page now backs."""
        since, self._since = self._since, []
        last = since[-1]
        before = self.views.get(last.pid) if last.pid is not None else None
        after = self.look(last.pid)
        if after is not None:
            for step in since:
                if step.unsettled and step.pid == last.pid and step.url == after.url:
                    step.target, step.unsettled = locator(after, Element(0, step.role, step.label, "", 0, 0, 0, 0),
                                                          step.point), False
        if before is None or after is None:
            return
        said = change(before, after, self._typed)
        if last.kind != "type" or said != "nothing visible changed":  # a field's own text is left out of a read
            last.changed = said
            last.together = len(since) - 1
        if after.url and after.url != before.url:
            last.reached = after.url


def _printable(event: dict) -> bool:
    flags, chars = int(event.get("flags") or 0), str(event.get("chars") or "")
    return bool(chars) and chars.isprintable() and not flags & (MODIFIER_FLAGS["Command"] | MODIFIER_FLAGS["Control"])


def _moves(event: dict) -> bool:
    """An input event after which what is focused or on screen may be another."""
    if event.get("kind") == "click":
        return True
    if event.get("kind") != "key":
        return False
    flags = int(event.get("flags") or 0)
    name = KEY_NAMES.get(int(event.get("keycode", -1)), "")
    return name in MOVES_FOCUS or bool(flags & (MODIFIER_FLAGS["Command"] | MODIFIER_FLAGS["Control"]))


# ---------------------------------------------------------------------------------------------- what it keeps


def acts(steps: list[Shown]) -> list[Shown]:
    return [s for s in steps if s.kind != "said"]


def lines(steps: list[Shown]) -> list[str]:
    """The steps, numbered, with the app (and site) where it changes and what they changed."""
    out, app = [], None
    for n, s in enumerate(acts(steps), start=1):
        where = ""
        if s.app and s.app != app:
            where = f" in {s.app}" + (f" ({s.site})" if s.site else "")
            app = s.app
        changed = ""
        if s.changed:
            changed = f" -> after steps {n - s.together}-{n}: {s.changed}" if s.together else f" -> {s.changed}"
        out.append(f"{n}. {s.phrase()}{where}{changed}")
    return out


def scope(steps: list[Shown]) -> tuple[str, str]:
    """(app, site) the lessons are kept for: where the demonstration began."""
    first = next((s for s in acts(steps) if s.app), None)
    return (first.app, first.site) if first is not None else ("", "")


def where_words(app: str, site: str) -> str:
    return f"On {site}" if site and not site.startswith("*.") else f"In {app or 'this app'}"


def anchors(steps: list[Shown], site: str = "") -> list[str]:
    """What a worded lesson must name at least one of: a label acted on, an address typed or reached, a key
    combination. The app and the site it is kept for do not count: every lesson starts with them."""
    out: list[str] = []
    for s in acts(steps):
        if len(s.label) >= 3:
            out.append(s.label)
        if s.kind == "type" and len(s.text) >= 3:
            out.append(s.text)
        if s.kind == "key":
            out += key_variants(s.text)
        host = host_of(s.reached)
        if host and host != site:
            out += [s.reached, host]
    return list(dict.fromkeys(a for a in out if a and a != site))


def names_any(text: str, marks: list[str]) -> bool:
    flat = plain_words(text)
    return any(plain_words(m) in flat for m in marks if m)


def template_readback(steps: list[Shown]) -> str:
    done = [s.told() for s in acts(steps)]
    if len(done) > 6:
        done = done[:5] + [f"{len(done) - 5} more steps"]
    said = done[0] if len(done) == 1 else ", ".join(done[:-1]) + " and " + done[-1]
    return f"You {said}. I'll do it that way next time."


def template_lesson(steps: list[Shown], app: str, site: str) -> str:
    """The steps as one rule, as many as fit in a lesson: "In Safari, as the user showed: press 'cmd+L', then ..."."""
    head = f"{where_words(app, site)}, as the user showed: "
    text = ""
    for s in acts(steps):
        if s.kind == "scroll":
            continue
        more = (", then " if text else "") + s.imperative()
        if len(head) + len(text) + len(more) > MAX_CHARS:
            break
        text += more
    return head + text if text else ""


@dataclass
class Understanding:
    readback: str
    lessons: list[str]
    task: str = ""
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (text, why) of the model's wordings left out


def understood(reply: dict, steps: list[Shown], app: str, site: str) -> Understanding:
    """The model's wording, kept only where it names what was recorded (lessons.rejection with the steps' anchors);
    the steps' own wording stands in for what is not."""
    marks = anchors(steps, site)
    kept, rejected = [], []
    for text in reply.get("lessons") or []:
        why = rejection(text, marks)
        if not why and any(similarity(text, k) >= SUPERSEDE_SIMILARITY for k in kept):
            why = "says what another lesson from it says"
        (rejected.append((text, why)) if why else kept.append(text))
    if not kept:
        fallback = template_lesson(steps, app, site)
        if fallback and not rejection(fallback, marks):
            kept = [fallback]
    readback = reply.get("readback") or ""
    if not readback or len(readback) > 400 or not names_any(readback, marks):
        if readback:
            rejected.append((readback, "names nothing that was recorded"))
        readback = template_readback(steps)
    return Understanding(readback, kept, str(reply.get("task") or ""), rejected)


def macro_steps(steps: list[Shown]) -> tuple[list[dict], dict, str]:
    """The demonstration as macro steps (skills.py's format) and their parameters, or why it would not replay. What
    you typed is a parameter, {name}, with its value where the request names it, else "" (the brain supplies one); an
    address is kept as typed (host and path). Scrolls are left out: a macro finds its targets by role and label
    wherever they are."""
    todo = [s for s in acts(steps) if s.kind != "scroll"]
    if not MACRO_MIN_STEPS <= len(todo) <= MACRO_MAX_STEPS:
        return [], {}, f"{len(todo)} steps"
    if len({s.pid for s in todo}) > 1:
        return [], {}, "it went through more than one app"
    out, params, typed = [], {}, []
    for s in todo:
        if s.secure:
            return [], {}, "it typed into a password field"
        if s.withheld:
            return [], {}, "its typing could not be told apart in time"
        if s.unsettled:
            return [], {}, f"it {s.phrase()} before the page could be read again"
        if s.kind in POINTER or s.kind == "type":
            if s.target is None:
                return [], {}, f"it {s.phrase()}, which has no name to find it by again"
            action = {"kind": s.kind}
            if s.kind == "type":
                if s.target in typed:
                    return [], {}, "it typed into the same field twice"
                typed.append(s.target)
                if s.text and "…" not in s.text:  # an address kept whole; a cut one comes from the request
                    action["text"] = s.text
                else:
                    name = base = slugify(s.label or s.typed.split(" ", 1)[-1], 30)
                    n = 1
                    while name in params:
                        n += 1
                        name = f"{base}_{n}"
                    params[name] = s.from_request
                    action["text"] = "{" + name + "}"
            out.append({"action": action, "target": s.target})
        else:
            out.append({"action": {"kind": "key", "keys": s.text}, "target": None})
    return out, params, ""


# ---------------------------------------------------------------------------------------------- the session side


class Demonstration:
    """Watch how I do it, wired into a live session: started and ended from what you say or type (handles), recorded
    between ticks (tick), and turned into a read-back, lessons and a macro when it ends."""

    def __init__(self, session):
        self.session = session
        self.probe = None             # MacProbe on the session's observer, made when first needed (a seam for tests)
        self.recorder: Recorder | None = None
        self.task_running = False     # a task was running when it began: it carries on afterwards
        self.own_run = False          # no task was running: the demonstration has its own run folder and card
        self.before: list[str] = []   # what the task had just tried, for the model
        self.correcting: tuple | None = None  # (until, app, site, lines, readback): a reply may correct it

    @property
    def active(self) -> bool:
        return self.recorder is not None

    def handles(self, text: str) -> bool:
        """Text you said or typed. True when it was for the demonstration: to start or end one, said during one
        (kept as narration; it never starts a task), or a correction of what it just understood."""
        sess = self.session
        if self.active:
            sess.log(f"⌨️  {text}")
            intent = control_intent(text)
            if ends(text):
                self.finish("you said so")
            elif discards(text):
                self.cancel("you said so")
            elif intent == "stop":
                self.cancel("you said stop")
                if sess.task_active:
                    sess.stops += 1
                    sess._end_task("stopped: you said stop")
            elif intent == "pause":
                sess.log("   (I'm not doing anything: I'm watching you. Say “done” when you're finished.)")
            else:
                self.recorder.said(text)
            return True
        if starts(text):
            self.start(text)
            return True
        return not sess.task_active and self._correction(text)

    def start(self, said: str) -> None:
        sess = self.session
        self.correcting = None
        self.task_running = sess.task_active
        self.own_run = not sess.task_active
        task = sess.skills.task
        if self.task_running:
            self.before = [s.event() for s in task.trace[-3:]] if task is not None else []
            sess._pause_began("showing")
        else:
            self.before = []
            sess.aim()
            sess._open_run(said)
            if sess.run_log is None or sess.pinned_log:
                sess._notify({"event": "task_start", "request": said})
        sess.log(f"⌨️  {said}")
        if self.probe is None:
            self.probe = MacProbe(sess.observer, sess.windows)
        request = task.goal if self.task_running and task is not None else ""
        self.recorder = Recorder(self.probe, sess.clock, sess.skills._own_pids(), log=sess.detail, request=request)
        self.recorder.look(sess.target_pid)
        self.recorder.start()
        sess.control.observe = self.recorder.feed
        sess.record_event({"event": "demonstration", "stage": "start", "said": said})
        sess.log("👀 Watching you. Do it your way; say or type “done” when you're finished.")
        sess.say("OK, I'm watching.")
        sess._status("observing", "")

    def tick(self) -> None:
        """Between the session's ticks: make steps of the newest input; end after IDLE_END_S of nothing."""
        self.recorder.pump()
        if not self.session.doing.startswith("observing"):  # a transcription in between said "thinking"
            self.session._status("observing", "")
        if self.session.clock() - self.recorder.last_input >= IDLE_END_S:
            self.finish(f"nothing happened for {IDLE_END_S / 60:.0f} minutes")

    def cancel(self, why: str) -> None:
        """Stop watching and keep nothing."""
        steps = self._stop()
        sess = self.session
        sess.record_event({"event": "demonstration", "stage": "cancelled", "why": why, "steps": len(acts(steps))})
        sess.log(f"👀 Stopped watching ({why}); nothing kept.")
        if self.own_run:
            sess.record_event({"event": "task_end", "success": False, "message": f"stopped: {why}"})
            sess._status("stopped", why)
        elif sess.task_active:
            self._carry_on(None)

    def finish(self, why: str) -> None:
        """Stop watching; say what it understood, keep it, and carry on with the task if there was one."""
        sess = self.session
        recorder = self.recorder
        steps = self._stop()
        lost = recorder.dropped + recorder.overflow
        sess.record_event({"event": "demonstration", "stage": "end", "why": why,
                           "steps": [s.record() for s in steps], "dropped": recorder.dropped,
                           "overflow": recorder.overflow})
        done = acts(steps)
        if not any(s.kind != "scroll" for s in done):
            sess.log("👀 Stopped watching: I didn't see you do anything, so nothing is kept.")
            self._after("I didn't see you do anything", None)
            return
        kinds = Counter("click" if s.kind in POINTER else s.kind for s in done)
        counted = ", ".join(f"{n} {k}{'s' if n > 1 else ''}" for k, n in kinds.items())
        sess.log(f"👀 Stopped watching ({why}): {len(done)} steps ({counted})")
        sess.detail("shown:\n" + "\n".join(lines(steps)))
        app, site = scope(steps)
        u = self._understand(steps, app, site)
        if lost:
            u.readback += " Some of what you did came too fast for me to keep, so I saved no skill from it."
        sess.log(f"💬 {u.readback}")
        sess.say(u.readback)
        self._keep(u, steps, app, site, macro=not lost)
        self._after(u.readback, (steps, u))

    # ------------------------------------------------------------------ helpers

    def _stop(self) -> list[Shown]:
        self.session.control.observe = None
        recorder, self.recorder = self.recorder, None
        return recorder.finish()

    def _understand(self, steps: list[Shown], app: str, site: str) -> Understanding:
        sess = self.session
        k = sess.skills
        client = k.deliberate or k.triager
        reply: dict = {}
        if client is not None:
            sess._status("thinking", "understanding what you showed")
            sess.cancel.clear()  # set by the input that ended it; anything newer cuts the call short
            said = [s.text for s in steps if s.kind == "said"]
            goal = k.task.goal if self.task_running and k.task is not None else ""
            try:
                reply = author.understand_shown(client, where_words(app, site), goal, self.before, lines(steps), said)
            except (Exception, Halt) as e:  # noqa: BLE001 - the steps' own wording stands in
                sess.detail(f"(could not word what you showed: {e})")
        u = understood(reply, steps, app, site)
        sess.record_event({"event": "demonstration", "stage": "understood", "readback": u.readback,
                           "lessons": u.lessons, "task": u.task,
                           "rejected": [f"{t} ({why})" for t, why in u.rejected]})
        return u

    def _keep(self, u: Understanding, steps: list[Shown], app: str, site: str, macro: bool) -> None:
        """The lessons ("shown by you"; kept local when you typed anything but an address), and a macro when the steps
        replay cleanly: nothing in a dry run or with learning off."""
        sess = self.session
        k = sess.skills
        if not sess.s.learn or sess.dry_run:
            sess.log("   (nothing kept: learning is off)" if not sess.s.learn else "   (nothing kept in a dry run)")
            return
        events = lines(steps)
        local = any(s.local for s in steps)
        if k.memory is not None and app:
            for text in u.lessons:  # a cloud model is told at most an address's host
                k._noted(app, site, text, f"shown: {len(acts(steps))} steps", events[:8], None, source=SHOWN,
                         local=local, cloud=host_only(text))
        if k.skills is None or not macro:
            return
        todo, slots, why = macro_steps(steps)
        task = k.task
        own_steps = task is not None and (task.steps or task.batch)
        request = task.goal if self.task_running and task is not None and not own_steps else u.task
        if why or not request:
            sess.detail(f"(no macro from what you showed: {why or 'nothing to call it by'})")
            return
        window = next((s.window for s in reversed(acts(steps)) if s.window), "")
        k.learner.submit("learning a skill", lambda: k.save_macro(request, app, todo, window, site, slots=slots))

    def _after(self, readback: str, kept: tuple | None) -> None:
        sess = self.session
        if self.task_running and sess.task_active:
            self._carry_on(kept)
            return
        if self.own_run:
            sess.record_event({"event": "task_end", "success": kept is not None, "message":
                               f"✅ {readback}" if kept is not None else f"🛑 {readback}"})
            sess._status("done" if kept is not None else "stopped", readback)
        if kept is not None:
            steps, u = kept
            app, site = scope(steps)
            self.correcting = (sess.clock() + CORRECT_S, app, site, lines(steps), u.readback)

    def _carry_on(self, kept: tuple | None) -> None:
        """The task resumes from the screen as you left it, with your steps in its prompt."""
        sess = self.session
        task = sess.skills.task
        if kept is not None:
            steps, u = kept
            shown = lines(steps)[:LINES_SHOWN] + [f"Rule: {l}" for l in u.lessons]
            if task is not None:
                task.shown = "\n".join(shown)
                task.unclean = task.unclean or "you showed it how midway"
            sess.recent.append("(the user showed you how while you watched; the screen has changed: look before "
                               "acting, and do it their way)")
        sess.control.reset()
        sess._paused_announced = False
        sess.plan = sess.nudge = ""
        sess.skills.reset_ladder()
        sess.log("▶️  resuming" + sess._took_over_note())
        sess._want_early = False
        sess._want_full = True

    def _correction(self, text: str) -> bool:
        """With no task running, shortly after a demonstration: a reply that starts like a correction and that the
        model reads as being about what you showed ("no, I used the search box") is kept as a lesson and starts no
        task. Anything else ("actually, open my calendar") is a request as usual."""
        if self.correcting is None:
            return False
        sess = self.session
        until, app, site, shown, readback = self.correcting
        if sess.clock() > until or not CORRECTION.match(_said(text)):
            self.correcting = None
            return False
        k = sess.skills
        client = k.deliberate or k.triager
        if client is None or k.memory is None or not sess.s.learn:
            return False
        sess.cancel.clear()
        try:
            lesson = author.shown_reply(client, text, where_words(app, site), readback, shown)
        except (Exception, Halt) as e:  # noqa: BLE001 - then it is a request like any other
            sess.detail(f"(could not judge what you said: {e})")
            return False
        self.correcting = None
        if not lesson:
            return False
        sess.log(f"⌨️  {text}")
        k._noted(app or "*", site, lesson, text, shown[-4:], None)
        return True
