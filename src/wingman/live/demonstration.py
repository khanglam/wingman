"""Watch how I do it: you show Wingman how to do something, and it learns from what it saw.

    "watch me", "let me show you"   ──► it stops acting. Each click, key and scroll of yours is recorded with the
                                       element under it, the app and the page, and what kind of change followed
    "done", "your turn", Resume     ──► it says what it understood, keeps lessons for that app and site (source
                                       "shown", ranked with what you told it), a macro when the steps replay cleanly,
                                       and carries on with the task it was doing, with your steps in its prompt

The phrases are matched on the whole utterance (no model call; a request that only mentions watching is a request).

Safe by construction: it records what you did, never what the screen said once you began entering text. A
demonstration has two states. CLEAN runs from the start until your own first entry: a click or Tab into a text field,
a printable key, macOS's secure input coming on, a paste, drag or fill, or a read that failed or came too late. While
it is clean, elements are named by their labels, what changed may name new labels, and every label seen joins the
clean set. From the first entry on (AFTER-ENTRY, to the end) an element is named only when its exact label is in the
clean set and it is a control; anything else is described by role and position, and what changed is a kind only ("a
new page opened", "the list grew"). No text and no window title read after entry is stored. Typing is a kind of
thing ("an email address") and the field; the one text kept is an address typed into the browser's own address bar,
reduced to its host and a few plain path words (reduce_url). Typed characters are held only while one field is being
typed in, to classify them, and are dropped when it closes; nothing compares them with the screen.

Each event is read as it arrives, on a thread of its own, in light Accessibility reads bounded in time. Nothing is
recorded at any other time, nor what you do in Wingman's own panel.
"""

from __future__ import annotations

import contextlib
import itertools
import math
import queue
import re
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from typing import Callable
from urllib.parse import urlsplit

from wingman import author
from wingman.control import secure_input
from wingman.executor import KEYCODES, MODIFIER_FLAGS
from wingman.lessons import MAX_CHARS, SHOWN, SUPERSEDE_SIMILARITY, host_of, plain_words, rejection, similarity, site_of
from wingman.live import events as ev
from wingman.live.engine_parts import _outcome, _result_text
from wingman.live.instant import control_intent, normalize
from wingman.live.skill_driver import MACRO_MAX_STEPS, MACRO_MIN_STEPS
from wingman.perception import TEXT_INPUT_ROLES, Element, Observation
from wingman.skills import page_title, slugify
from wingman.world import Halt

MAX_STEPS = 200         # steps kept per demonstration; past it the rest is not kept, and the end says so
RAW_CAP = 5000          # input events waiting to be read; past it they are counted, not kept
VIEW_TEXTS = 300        # labels kept from one clean read of the window, to tell what a step changed
SETTLE_S = 0.8          # you paused this long: the window is read to see what your steps changed
SCROLL_GAP_S = 1.5      # scrolls closer together than this are one step
DOUBLE_CLICK_PT = 6     # a second click this close to the first, counted by macOS as a double click
IDLE_END_S = 300.0      # nothing from you for this long ends the demonstration (what was shown is kept)
CORRECT_S = 120.0       # after one with no task running, a reply may correct what it understood this long
LINES_SHOWN = 12        # steps the step brain is shown when the task carries on
# A key or click read more than this after it happened may see what came after it (the focus moved on): it counts as
# unreadable. Measured on an M3 Max (2026-12-17, Chrome in front): a light focus read takes 0.18 ms median, 0.88 ms
# p99, 22 ms at worst in 200; a fast typist's keys come 50-120 ms apart.
LAG_S = 0.1
EVENT_BUDGET_S = 0.3    # all the reads for one event (element, focus, app, window, address): past it it is unreadable
TYPED_BEFORE_S = 120.0  # you typed this recently before it began: the page on screen then is not trusted for labels
ESC_HOLD_S = 1.2        # Esc keys at the end are held back this long: Esc Esc ends watching and is not a step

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
DATE = re.compile(r"[0-9]{1,4}[-/.][0-9]{1,2}[-/.][0-9]{1,4}")
URLISH = re.compile(r"(?P<scheme>https?://)?(?P<host>(?:[A-Za-z0-9-]+\.)+(?P<tld>[A-Za-z]{2,24}))(?::\d+)?"
                    r"(?P<rest>[/?#]\S*)?")
# Top-level domains a bare host typed with no scheme and no path must end in to be an address. Two-letter country
# codes count too, except those that are also file extensions (secrets.py, notes.md, main.rs).
TLDS = {"com", "org", "net", "edu", "gov", "mil", "int", "io", "dev", "app", "ai", "co", "me", "info", "biz", "xyz",
        "site", "online", "tech", "cloud", "page", "blog", "shop", "store", "news", "wiki", "art", "design", "games",
        "live", "media", "social", "tools", "studio", "network", "systems", "software", "email", "photos", "video"}
FILE_LIKE = {"py", "md", "js", "ts", "rs", "sh", "pl", "rb", "cs", "cc", "hs", "ml", "mm", "kt", "db", "gz", "so",
             "ps", "ai", "tf", "in", "am", "pm", "rc", "sql", "csv", "txt", "doc", "pdf", "log", "json", "yaml", "toml"}
PLAIN = re.compile(r"[a-z]+(?:-[a-z]+)*")  # a host label or path segment kept as it is: lowercase words and hyphens
PATH_SEGMENTS = 3       # path words kept at most
# A path word after which comes who or what a link is for: it and the rest are never kept
DENY_SEGMENTS = {"reset", "join", "invite", "share", "token", "auth", "verify", "confirm", "login", "signin", "u",
                 "user", "users", "in", "to", "pay", "transfer", "s", "d"}
# Each browser's address bar, as Accessibility names it (role, label): only text typed there may be kept, as an
# address, and only when the field is in the window's toolbar, not inside the page
ADDRESS_BARS = {
    "Google Chrome": ({"AXTextField"}, re.compile(r"^address and search bar$", re.IGNORECASE)),
    "Microsoft Edge": ({"AXTextField"}, re.compile(r"^address and search bar$", re.IGNORECASE)),
    "Brave Browser": ({"AXTextField"}, re.compile(r"^address and search bar$", re.IGNORECASE)),
    "Safari": ({"AXTextField"}, re.compile(r"^smart search field$", re.IGNORECASE)),
    "Firefox": ({"AXTextField", "AXComboBox"}, re.compile(r"^search with .+ or enter address$", re.IGNORECASE)),
    "Arc": ({"AXTextField"}, re.compile(r"^search or enter url$", re.IGNORECASE)),
}
EDITABLE = TEXT_INPUT_ROLES | {"AXSearchField"}
# Roles named by their label after entry, when that label was seen before it
CONTROLS = {"AXButton", "AXLink", "AXTab", "AXTabButton", "AXMenuItem", "AXCheckBox", "AXRadioButton",
            "AXPopUpButton", "AXMenuButton"}
POPUP_ITEMS = {"AXMenuItem", "AXRow", "AXCell", "AXStaticText", "AXOption"}  # what autofill lists are made of
LISTS = {"AXRow", "AXCell"}
FILL_SHORTCUTS = {"\\"}  # cmd+\: a password manager filling the form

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
ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")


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


# ---------------------------------------------------------------------------------------------- addresses


def address_bar(app: str, role: str, label: str, in_page: bool) -> bool:
    """The field is the browser's own address bar (ADDRESS_BARS, and not inside the page): the only place typed text
    may be kept, as an address. An app or field not known there is not one."""
    known = ADDRESS_BARS.get(app)
    return not in_page and known is not None and role in known[0] and bool(known[1].search(label or ""))


def reduce_url(text: str) -> str:
    """An address as it may be kept, or "" when `text` is not taken for one. Kept: the host without labels that look
    like ids (and without "www."), then at most PATH_SEGMENTS path words while each is lowercase letters and hyphens
    of at most 15 characters and not in DENY_SEGMENTS; at the first other one the rest becomes "…". No scheme, query
    string or fragment. Taken for an address: no spaces, and a scheme, or a host of plain lowercase labels ending in a
    known top-level domain (a two-letter one only if it is not also a file extension, unless a path follows)."""
    m = URLISH.fullmatch((text or "").strip())
    if m is None:
        return ""
    labels = m.group("host").split(".")
    scheme, rest, tld = m.group("scheme"), m.group("rest") or "", m.group("tld")
    if not scheme:
        plain = all(PLAIN.fullmatch(label) for label in labels)
        known = tld in TLDS or (len(tld) == 2 and (rest or tld not in FILE_LIKE))
        if not plain or not known or (not rest and tld in FILE_LIKE):
            return ""
    labels = [label.lower() for label in labels if PLAIN.fullmatch(label.lower()) and len(label) < 16]
    if labels and labels[0] == "www":
        labels = labels[1:]
    if len(labels) < 2:
        return ""
    kept = []
    for segment in (s for s in urlsplit("//x" + rest).path.split("/") if s):
        if len(kept) == PATH_SEGMENTS or len(segment) > 15 or not PLAIN.fullmatch(segment) or segment in DENY_SEGMENTS:
            kept.append("…")
            break
        kept.append(segment)
    return "/".join([".".join(labels), *kept])


def _luhn(digits: str) -> bool:
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def typed_kind(text: str) -> str:
    """What kind of thing was typed, in words that carry none of it: "an email address", "a card number", ..."""
    t = text.strip()
    digits = re.sub(r"[ \t-]", "", t)
    if EMAIL.fullmatch(t):
        return "an email address"
    if re.fullmatch(r"[0-9]+", digits):
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return "a card number"
        return "a code" if len(digits) == 6 and digits == t else "a number"
    if DATE.fullmatch(t):
        return "a date"
    if reduce_url(t):
        return "an address"
    return "a word" if len(t.split()) == 1 else "some text"


def _entry_like(event: dict) -> bool:
    """What the input watcher sees, without reading the screen, that is an entry of yours: a printable key (or one
    under secure input), Tab, a paste, fill, undo or redo shortcut, a drag, the dictation key, or a moment the
    watcher was switched off."""
    if event.get("kind") in ("drag", "dictation", "lost"):
        return True
    if event.get("kind") != "key":
        return False
    flags, chars = int(event.get("flags") or 0), str(event.get("chars") or "")
    name = KEY_NAMES.get(int(event.get("keycode", -1)), "")
    command = flags & (MODIFIER_FLAGS["Command"] | MODIFIER_FLAGS["Control"])
    if command:  # a paste, a fill, an undo or redo (it may put back what was typed)
        return name in ("v", "z") or chars in FILL_SHORTCUTS or name in FILL_SHORTCUTS
    return bool(event.get("secure_input")) or name == "tab" or (bool(chars) and chars.isprintable()
                                                               and name not in SPECIAL_KEYS)


def utf16_len(text: str) -> int:
    """How many characters a field holds as Accessibility counts them (UTF-16 units: an emoji is two)."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def is_field(el: Element | None) -> bool:
    """Text can go into it, or it cannot be told: a text field, a password field, an element whose value can be set or
    that lies in an editable region (Element.editable), or a focus that could not be read."""
    return el is None or el.role in EDITABLE or el.masked or el.editable


def changes_page(step: Shown) -> bool:
    """After this step the page (and what is where on it) may be another: a click, Return or Escape, a shortcut."""
    if step.kind in POINTER or step.kind in ("paste", "drag"):
        return True
    if step.kind != "key":
        return False
    *mods, key = step.text.split("+")
    return key in ("return", "escape") or (("cmd" in mods or "ctrl" in mods) and key not in EDIT_SHORTCUTS)


# ---------------------------------------------------------------------------------------------- what was seen


@dataclass
class Shown:
    """One step of a demonstration: what you did, never what the screen said after you began entering text."""

    kind: str                   # click | double_click | right_click | type | paste | drag | key | scroll | said
    at: float = 0.0             # seconds since it began watching
    app: str = ""
    pid: int | None = None
    window: str = ""            # the window's title as the page names itself (skills.page_title), while clean only
    site: str = ""              # the page's host as the browser shows it, "*.ext" for a document window (clean only)
    role: str = ""              # the element acted on
    label: str = ""             # its label: one seen while clean, and after entry only for a control
    place: str = ""             # where it is, when it has no label to name it by ("the second AXRow from the top")
    clean: bool = False         # `label` was seen before your first entry: a macro may look for it
    text: str = ""              # an address typed into the address bar (reduced), the keys ("cmd+l"), what you said
    typed: str = ""             # what kind of thing was typed ("an email address"); the text itself is not kept
    secure: bool = False        # a password field (role or subrole AXSecureTextField, or secure input was on)
    withheld: bool = False      # the field could not be told for sure: a password field, or a read too late
    from_request: str = ""      # what was typed, where the request itself names it (a macro fills it from there)
    dy: int = 0                 # scroll: lines, positive up
    point: tuple | None = None
    target: dict | None = None  # world.Locator of the element, to find it again when a macro replays
    unsettled: bool = False     # no read of this same page backs its target: a macro would not find it again
    changed: str = ""           # what changed, read when you paused (a kind only after entry)
    together: int = 0           # ... after this many steps before it as well (no pause between them)
    reached: str = ""           # the host a new page opened on, when it came from an address typed (reduce_url)

    def _what(self) -> str:
        role = self.role.removeprefix("AX")
        if self.label:
            return f"{role} '{self.label}'"
        if self.place:
            return f"the {self.place}"
        return f"an unnamed {role}" if role else "a point in the window"

    def phrase(self) -> str:
        """The step in a few words."""
        into = f" into {self._what()}" if self.label or self.role else ""
        if self.kind in POINTER:
            return f"{PAST[self.kind]} the password field" if self.secure else f"{PAST[self.kind]} {self._what()}"
        if self.kind == "type":
            if self.secure:
                return "typed into a password field"
            if self.withheld:
                return f"typed into {self._what()}" if into else "typed something"
            return f"typed '{self.text}'{into}" if self.text else f"typed {self.typed}{into}"
        if self.kind == "paste":
            return f"pasted{into}"
        if self.kind == "drag":
            return "dragged something in"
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
        if self.kind == "paste" and self.label:
            return f"pasted into '{self.label}'"
        if self.kind in POINTER and self.label and not self.secure:
            return f"{PAST[self.kind]} '{self.label}'"
        return self.phrase()

    def imperative(self) -> str:
        """The step as an instruction for next time."""
        into = f" into '{self.label}'" if self.label else ""
        if self.kind in POINTER:
            verb = {"click": "click", "double_click": "double-click", "right_click": "right-click"}[self.kind]
            return f"{verb} '{self.label}'" if self.label else f"{verb} {self._what()}"
        if self.kind == "type":
            if self.secure:
                return "type into the password field"
            if self.withheld:
                return f"type{into}"
            return f"type '{self.text}'{into}" if self.text else f"type {self.typed}{into}"
        if self.kind == "paste":
            return f"paste{into}"
        if self.kind == "key":
            return f"press '{keys_shown(self.text)}'"
        return self.phrase()

    def record(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, "", 0, False) or k == "kind"}


@dataclass
class View:
    """One read of an app's window, in memory only: what steps changed is told by comparing two. Its labels are used
    only while clean; after entry only its address, title and element roles are compared, and nothing of it is kept."""

    app: str
    title: str
    url: str                    # the address as read, unreduced: only compared
    obs: Observation
    ended: int = 0              # the input events fed when the read's last part was done (Recorder._fed)
    prints: dict = field(default_factory=dict)  # each text field -> how many characters it holds (None: unread)
    fresh: set | None = None    # the labels this read added to the clean set; None while it may not add any

    @property
    def labels(self) -> list[str]:
        seen: list[str] = []
        for e in self.obs.elements:
            label = " ".join((e.label or "").split())
            if label and label not in seen:
                seen.append(label)
        return seen[:VIEW_TEXTS]


def change(before: View, after: View, reached: str = "") -> str:
    """What differs between two reads of one window, in a few words. When the later read may name things (it added
    to the clean set: after.fresh), "now on x.com; shows 'Start'", naming only labels that joined the clean set.
    Otherwise a kind only: a new page opened (on `reached`, the host of an address you typed into the address bar),
    the window title changed, the list grew, the page changed, nothing visible changed."""
    if after.fresh is None:
        if after.url != before.url:
            return f"a new page opened on {reached}" if reached else "a new page opened"
        if after.title != before.title:
            return "the window title changed"
        roles_before = Counter(e.role for e in before.obs.elements)
        roles_after = Counter(e.role for e in after.obs.elements)
        if sum(roles_after[r] for r in LISTS) > sum(roles_before[r] for r in LISTS):
            return "the list grew"
        return "the page changed" if roles_after != roles_before else "nothing visible changed"
    parts = []
    host = host_of(after.url)
    if after.url != before.url and host:
        parts.append(f"now on {host}")
    elif after.title and after.title != before.title:
        named = after.title in after.fresh
        parts.append(f"window now '{page_title(after.title)[:60]}'" if named else "the window title changed")
    old = set(before.labels)
    new = [t for t in after.labels if t not in old and t in after.fresh and 2 <= len(t) <= 60][:3]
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


def position(view: View | None, el: Element) -> str:
    """Where an element is among the others of its role, by role and place only: "second AXRow from the top"."""
    twins = sorted((e for e in view.obs.elements if e.role == el.role), key=lambda e: (round(e.y), e.x)) \
        if view is not None else []
    if not twins:
        return ""
    i = min(range(len(twins)), key=lambda n: abs(twins[n].center[0] - el.center[0]) + abs(twins[n].center[1] -
                                                                                           el.center[1]))
    nth = ORDINALS[i] if i < len(ORDINALS) else f"{i + 1}th"
    return f"{nth} {el.role.removeprefix('AX')} from the top"


class MacProbe:
    """The Accessibility reads the recorder needs, on the real desktop: light ones (perception.light_element), each app
    bounded by perception.LIGHT_READ_TIMEOUT_S."""

    def __init__(self, observer, windows=None):
        self.observer, self.windows = observer, windows

    def element_at(self, x: float, y: float, deadline: float | None = None) -> tuple[Element | None, int | None]:
        from wingman.perception import element_at_point

        return element_at_point(x, y, deadline)

    def focused(self, deadline: float | None = None) -> tuple[Element | None, int | None]:
        from wingman.perception import focused_field

        return focused_field(deadline)

    def where(self, pid: int, near: Element | None = None, budget: float = EVENT_BUDGET_S) -> tuple[str, str, str]:
        from wingman.perception import window_context

        return window_context(pid, near.ref if near is not None else None, budget)

    def in_page(self, el: Element, deadline: float | None = None) -> bool:
        from wingman.perception import in_web_area

        return in_web_area(el.ref, deadline)

    def content(self, el: Element, deadline: float | None = None) -> int | None:
        """A fingerprint of a field's content that carries none of it: how many characters (UTF-16 units) it holds,
        its value counted and dropped here when the field does not say; None when neither can be read."""
        from wingman.perception import _ax, content_size

        size = content_size(el.ref, deadline)
        if size is not None:
            return size
        value = _ax(el.ref, "AXValue")
        return utf16_len(value) if isinstance(value, str) else None

    def pastes(self, el: Element, deadline: float | None = None) -> bool:
        from wingman.perception import menu_command_char

        return menu_command_char(el.ref, deadline).upper() == "V"

    def read(self, pid: int) -> Observation:
        return self.observer.observe(vision=False, pid=pid)

    def title(self, pid: int) -> str:
        from wingman.perception import window_titles

        titles = self.windows.titles(pid) if self.windows is not None else window_titles(pid)
        return titles[0] if titles else ""


class Recorder:
    """Turns your input into steps. feed() numbers each event on the input watcher's thread (control.Control.observe)
    and marks an entry it can see without reading the screen; each event is then read as it arrives, on a thread of
    its own once started (what was under a click or had the focus, the app, window and address), and pump(), on the
    session's thread, makes the steps in order. A read made more than LAG_S after its event, past EVENT_BUDGET_S, or
    while a later click or focus-moving key was already waiting, is unreadable: its element is not trusted, typing
    read that way is not told apart, and it ends CLEAN.

    Whether a read of the window may add to the clean set (or name what changed) is decided in one place, _verdict:
    only when it ENDED before any entry was fed (the input watcher sees every event before it can reach the screen),
    every event fed by then has been made a step, and that left it CLEAN. Until then it is held, and dropped once an
    entry turns up at or before its end. A text field whose content changed between two reads of its page with no
    key seen (dictation, undo, autofill, a password manager) is an entry at the earlier read."""

    def __init__(self, probe, clock: Callable[[], float], own_pids: set | frozenset = frozenset(),
                 log: Callable[[str], None] = lambda line: None, request: str = "", typed_before: bool = False,
                 secure: Callable[[], bool] = lambda: False, blind: bool = False):
        """typed_before: you typed shortly before it began, so what is on screen then may show it: it adds nothing to
        the clean set (pages reached later do). secure: whether macOS's secure input is on now (keys typed then never
        reach the input watcher, so it is asked at each event and read). blind: the input watcher cannot hold events
        back (a listen-only tap), so nothing on screen can be trusted: AFTER-ENTRY from the start."""
        self.probe, self.clock, self.own, self.log, self.request = probe, clock, set(own_pids), log, request
        self.raw: list = []
        self.steps: list[Shown] = []
        self.began = clock()
        self.last_input = self.began
        self.views: dict[int, View] = {}
        self.dropped = 0              # steps past MAX_STEPS, not kept
        self.overflow = 0             # input events that came too fast to be read, not kept
        self.clean = not blind        # no entry of yours yet: what the screen shows may be named
        self.secure = secure
        self.clean_labels: set[str] = set()  # labels seen while clean, by the rule of _clean_in
        self.filled = False           # a paste, drag or fill: what a field holds is not known, so no macro
        self._seq = itertools.count(1)
        self._fed = 0                 # input events fed so far (numbered on the input watcher's thread)
        self._done = 0                # ... and the number of the last one made a step
        self._entry = 0 if blind else math.inf  # the number of your first entry (seen by the watcher or found later)
        self._held: list[tuple] = []  # (view, pid) reads waiting for the events before them to be made steps
        self._page_labels: dict[tuple, set] = {}  # (pid, address) -> labels seen on that page so far
        self._page_prints: dict[tuple, tuple] = {}  # (pid, address) -> (ended, prints) of its last admitted read
        self._clean_titles: set[str] = set()      # window titles read while clean, with the focus not in a field
        self._start: tuple | None = None          # (pid, address) of the first read: what was on screen at the start
        self._typed_before = typed_before
        self._field_prints: dict[tuple, object] = {}  # each text field -> its content's last fingerprint
        self._typing: Shown | None = None
        self._literal = ""            # what is being typed into the open field: held only to classify it on close
        self._field: tuple | None = None
        self._entered_field = False   # the last thing you did was enter a text field: a list now is its autofill
        self._reached = ""            # the host of an address you just typed into the address bar
        self._since: list[Shown] = []  # steps since the window was last read
        self._urls: dict[int, str] = {}  # id(step) -> the address read at it, in memory only: to confirm its target
        self._last_click = ""         # what the last click hit: "password", "unknown" (not read) or ""
        self._scroll_at = 0.0
        self._read_scroll_at: float | None = None  # the reader's last scroll: the next one close to it needs no read
        self._read_focus: tuple | None = None      # the field the reader last saw focused
        self._read_in_page = True                  # ... whether it lies inside the page (not the browser's toolbar)
        self._read_url = ""           # the address read for the step being made
        self._now = 0                 # the number of the event being made a step
        self._lock = threading.Lock()
        self._inbox: queue.Queue | None = None
        self._reader: threading.Thread | None = None
        self._stopping = threading.Event()

    def start(self) -> None:
        """Read events on a thread of their own from now on (without it, feed() reads them itself)."""
        self._inbox = queue.Queue(maxsize=RAW_CAP)
        self._reader = threading.Thread(target=self._read_inbox, args=(self._inbox,), name="wingman-demonstration",
                                        daemon=True)
        self._reader.start()

    def feed(self, event: dict) -> None:
        """An input event, on the input watcher's thread: numbered, and an entry it shows by itself noted at once."""
        now = self.clock()
        self.last_input = now
        seq = next(self._seq)
        event = {**event, "seq": seq}
        if _entry_like(event) or self.secure():
            self._entry = min(self._entry, seq)
        self._fed = seq
        if self._inbox is None:
            self._read(now, event)
            return
        try:
            self._inbox.put_nowait((now, event))
        except queue.Full:  # the reader is stuck on an app that does not answer: what this was is not known
            self.overflow += 1
            self._entry = min(self._entry, seq)

    def drain(self, timeout: float = 2.0) -> bool:
        """Wait until every event fed so far has been read. True if they were in time."""
        deadline = time.monotonic() + timeout
        while self._inbox is not None and self._inbox.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.005)
        return True

    def look(self, pid: int | None) -> View | None:
        """Read the app's window now, and keep it (in memory) as the state the next steps start from. What it may add
        to the clean set is decided once every event fed before it began has been made a step (_admit)."""
        if pid is None or pid in self.own:
            return None
        try:
            obs, title = self.probe.read(pid), self.probe.title(pid)
            _, _, url = self.probe.where(pid, None, EVENT_BUDGET_S)
            focus = self.probe.focused()[0]
        except Exception as e:  # noqa: BLE001 - an app that quit or does not answer: the steps still count
            self.log(f"(could not read the window while watching: {type(e).__name__})")
            return None
        ended = self._fed  # after the read's last part: nothing fed later can be in it
        prints, elements = {}, []
        for e in obs.elements:  # a field's content is counted, then dropped from what is kept of the read
            if is_field(e):
                prints[self._field_key(e)] = None if e.unread else utf16_len(e.value)
                e = replace(e, value="")
            elements.append(e)
        obs.hidden.clear()  # browser chrome left out of the read, with its fields' values: not kept anywhere
        obs = replace(obs, elements=elements, hidden=[])
        if is_field(focus) or self.secure():  # the focus in a field, or secure input on: an entry, seen right here
            self._entry = min(self._entry, ended)
            self.clean = False
        view = View(obs.app, title, url, obs, ended, prints)
        if self._start is None:
            self._start = (pid, url)
        self.views[pid] = view
        self._held.append((view, pid))
        self._admit()
        return view

    def _verdict(self, view: View, pid: int) -> str:
        """The one place that decides whether a read may add to the clean set: "add", "wait" (events fed before it
        ended are not all steps yet) or "drop" (an entry came at or before its end, or it is AFTER-ENTRY). A field whose
        content changed since the page's last admitted read, with no key seen, is an entry at that read; a count that
        could not be read, then or now, counts as changed."""
        if not self.clean or self._entry <= view.ended:
            return "drop"
        if self._done < view.ended:
            return "wait"
        last = self._page_prints.get((pid, view.url))
        if last is not None and any(v is None or last[1].get(k, v) != v for k, v in view.prints.items()):
            self._entry = min(self._entry, last[0] + 1)
            self.clean = False
            return "drop"
        return "add"

    def _admit(self) -> None:
        """Merge the held reads whose preceding events have all been made steps: into the clean set while CLEAN and
        no entry came at or before them; dropped otherwise."""
        waiting = []
        for view, pid in self._held:
            verdict = self._verdict(view, pid)
            if verdict == "wait":
                waiting.append((view, pid))
            elif verdict == "add":
                view.fresh = self._clean_in(view, pid)
                self.clean_labels |= view.fresh
                self._page_prints[(pid, view.url)] = (view.ended, view.prints)
                self._field_prints.update(view.prints)
        self._held = waiting

    def _clean_in(self, view: View, pid: int) -> set[str]:
        """The labels of an admitted read (the focus was not in a field: _verdict) that join the clean set: all of the
        first read of a page, and later those that first appear. If you typed shortly before it began, nothing on
        screen then is: only pages of the app it began in that are reached later. The window's title joins the clean
        titles likewise."""
        page = (pid, view.url)
        first = page not in self._page_labels
        seen = self._page_labels.setdefault(page, set())
        labels = {" ".join(e.label.split()) for e in view.obs.elements if e.label}
        new = labels - seen
        seen |= labels
        if self._typed_before and (pid != self._start[0] or page == self._start):
            return set()
        self._clean_titles.add(view.title)
        return labels if first else new

    def pump(self, final: bool = False, esc_end: bool = False) -> None:
        """Make steps of the events read so far, in the order they were fed. Esc keys at the end, and what was read
        while they waited, are held back until ESC_HOLD_S has passed or something follows them (Esc Esc ends watching).
        final: the end; esc_end: it ended on Esc Esc, so those Escs are not steps and do not make earlier reads
        unreadable."""
        with self._lock:
            events, self.raw = self.raw, []
        if esc_end:
            while events and _escape(events[-1][1]):
                events.pop()
        elif not final:
            hold = len(events)
            while hold > 0 and (_escape(events[hold - 1][1]) or events[hold - 1][1].get("stale_esc")):
                hold -= 1
            if hold < len(events) and any(_escape(e) for _, e in events[hold:]) \
                    and self.clock() - events[-1][0] < ESC_HOLD_S:
                with self._lock:
                    self.raw = events[hold:] + self.raw
                events = events[:hold]
        for at, event in events:
            if event.get("stale_esc") and not esc_end:
                event["stale"] = True
            self._now = event["seq"]
            if event.get("stale") or self._entry <= self._now:  # unreadable, or an entry the watcher saw at it
                self._enter()
            if event["kind"] in ("lost", "dictation"):
                self._enter()  # unseen input, or the dictation key: what went in is not known
                self.filled = self.filled or event["kind"] == "dictation"
            elif event["kind"] == "key" and is_field((event.get("focus") or (None, None))[0]):
                self._enter()  # any key with the focus in a field (or unknown), Return and arrows included
            if event["kind"] in ("click", "scroll", "drag", "key"):
                handle = {"click": self._click, "scroll": self._scroll, "drag": self._drag, "key": self._key}
                handle[event["kind"]](at, event)
            self._done = event["seq"]
            self._admit()
        if self._entry <= self._fed and not self.raw and (self._inbox is None or not self._inbox.unfinished_tasks):
            self.clean = False  # an entry the watcher saw at an event never made a step (lost, not kept)
        if self._since and self._typing is None and self.clock() - self.last_input >= SETTLE_S:
            self._settle()

    def said(self, text: str) -> None:
        """Something you said or typed to Wingman while showing it: kept with the steps, in order."""
        self._close_typing()
        self._add(Shown("said", at=round(self.clock() - self.began, 2), text=" ".join(text.split())[:200]))

    def finish(self, esc_end: bool = False) -> list[Shown]:
        """The steps. Events the reader had not reached within a moment are counted as lost (overflow). Whatever
        happens, the reader stops and nothing typed stays in memory."""
        try:
            if self._inbox is not None:
                if not self.drain():
                    self.overflow += self._inbox.unfinished_tasks
                self._stopping.set()
                self._reader.join(timeout=1.0)
                self._inbox = None
            self.pump(final=True, esc_end=esc_end)
            self._close_typing()
            if self._since:
                self._settle()
            return list(self.steps)
        finally:
            self.abandon()

    def abandon(self) -> None:
        """Stop the reader and forget everything held in memory (what was typed, the reads)."""
        self._stopping.set()
        self._inbox, self._literal, self.raw, self.views, self._urls, self._held = None, "", [], {}, {}, []

    # ------------------------------------------------------------------ reading events as they arrive

    def _read_inbox(self, inbox: queue.Queue) -> None:
        while not self._stopping.is_set():
            try:
                item = inbox.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                self._read(*item)
            finally:
                inbox.task_done()

    def _read(self, at: float, event: dict) -> None:
        """Every read for one event shares one deadline, EVENT_BUDGET_S from the start of its first read."""
        kind = event.get("kind")
        deadline = time.monotonic() + EVENT_BUDGET_S
        try:
            if kind in ("click", "drag") or (kind == "scroll" and (self._read_scroll_at is None
                                                         or at - self._read_scroll_at > SCROLL_GAP_S)):
                hit = self.probe.element_at(float(event["x"]), float(event["y"]), deadline)
                event = {**event, "hit": hit}
                if kind == "click":
                    focus = self.probe.focused(deadline)[0]
                    event["in_field"] = is_field(focus)
                    if focus is not None and event["in_field"]:
                        event["field"] = (self._field_key(focus), self.probe.content(focus, deadline))
                if hit[0] is not None and hit[0].role == "AXMenuItem":
                    event["paste"] = self.probe.pastes(hit[0], deadline)
                event["where"] = self._where(hit[1], hit[0], deadline)
                self._read_focus = None
            elif kind == "key":
                focus = self.probe.focused(deadline)
                event = {**event, "focus": focus}
                key = self._focus_key(focus)
                if key != self._read_focus:
                    self._read_in_page = focus[0] is None or self.probe.in_page(focus[0], deadline)
                if key != self._read_focus or not _printable(event):
                    event["where"] = self._where(focus[1], focus[0], deadline)
                event["in_page"] = self._read_in_page
                self._read_focus = key
            movers = self._waiting_movers()
            late = self.clock() - at > LAG_S or time.monotonic() > deadline
            event["stale"] = late or any(not _escape(m) for m in movers)
            event["stale_esc"] = not event["stale"] and bool(movers)
        except Exception as e:  # noqa: BLE001 - an app that does not answer: the event is still a step
            self.log(f"(could not read what you acted on: {type(e).__name__})")
            event = {**event, "stale": True}
        self._read_scroll_at = at if kind == "scroll" else None
        with self._lock:
            if len(self.raw) >= RAW_CAP:
                self.overflow += 1
                self._entry = min(self._entry, event["seq"])
            else:
                self.raw.append((at, event))

    def _where(self, pid: int | None, near: Element | None, deadline: float) -> tuple:
        """The app, window title and address for an event, within what is left of its budget."""
        left = deadline - time.monotonic()
        if pid is None or pid in self.own or left <= 0:
            return ("", "", "")
        return self.probe.where(pid, near, left)

    def _waiting_movers(self) -> list[dict]:
        """The clicks and focus-moving keys already waiting behind the event just read."""
        if self._inbox is None:
            return []
        with self._inbox.mutex:
            waiting = list(self._inbox.queue)
        return [item[1] for item in waiting if item is not None and _moves(item[1])]

    @staticmethod
    def _field_key(el: Element) -> tuple:
        return (el.role, el.label, round(el.x), round(el.y))

    @staticmethod
    def _focus_key(focus: tuple) -> tuple:
        el, pid = focus
        return (pid, el.role, round(el.x), round(el.y)) if el is not None else (pid,)

    # ------------------------------------------------------------------ events

    def _content_changed(self, field_print: tuple | None) -> bool:
        """The focused field's content changed since it was last seen (a read, or an earlier click): it was filled
        without a key the input watcher saw (dictation, autofill, a password manager, undo)."""
        if field_print is None:
            return False
        key, now = field_print
        before = self._field_prints.get(key)
        self._field_prints[key] = now
        return now is None or (before is not None and before != now)  # a count that cannot be read: changed

    def _enter(self) -> None:
        """Your first entry, at the event being made a step now: AFTER-ENTRY from here to the end."""
        self.clean = False
        self._entry = min(self._entry, self._now)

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
        if el is not None and event.get("paste"):
            self._paste(at, (None, pid), event.get("where"))
            return
        if el is not None and el.role in POPUP_ITEMS and self._entered_field and el.label not in self.clean_labels:
            self.filled = True  # a suggestion from the field's autofill or autocomplete
        self._entered_field = el is not None and is_field(el)
        if self._content_changed(event.get("field")) or event.get("in_field", True):
            self._enter()  # the focus in a field (or unknown) when clicking, or its content changed with no key seen
        known = el is not None and (not el.label or " ".join(el.label.split()) in self.clean_labels)
        if not known or self._entered_field:
            self._enter()  # unread, into a field, or not known to be clean: entry, before anything it read is told
        self._add(self._step("right_click" if event.get("right") else "click", at, pid, el, point, event.get("where")))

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

    def _drag(self, at: float, event: dict) -> None:
        """Something dragged: it may have been dropped into a field."""
        self._close_typing()
        _, pid = event.get("hit") or (None, None)
        if pid in self.own:
            return
        self.filled = True
        self._enter()
        self._add(self._step("drag", at, pid, None, None, event.get("where")))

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
        if command and (name == "v" or chars in FILL_SHORTCUTS or name in FILL_SHORTCUTS):
            self._paste(at, event.get("focus") or (None, None), event.get("where"))
            return
        if command or name in SPECIAL_KEYS:
            key = name or chars.lower()
            if not key:
                return
            self._close_typing()
            _, pid = event.get("focus") or (None, None)
            if pid in self.own:
                return
            if name == "tab" or (command and key == "z"):
                self._enter()  # Tab may land in a field; undo may put back what was typed
            self._entered_field = False
            step = self._step("key", at, pid, None, None, event.get("where"))
            step.text = "+".join([*mods, key])
            self._add(step)
        elif chars and chars.isprintable():
            self._type(at, chars, event)

    def _paste(self, at: float, focus: tuple, where: tuple | None) -> None:
        """Pasted or filled: what went in is not known."""
        self._close_typing()
        el, pid = focus
        if pid in self.own:
            return
        self.filled = True
        self._enter()
        self._add(self._step("paste", at, pid, el, None, where))

    def _type(self, at: float, chars: str, event: dict, secure: bool = False) -> None:
        """One step per field visit, however the keys were read: a key read late stays in the step it belongs to (and
        that step tells nothing apart); the focus moving with no click or key between hides both fields."""
        el, pid = event.get("focus") or (None, None)
        if pid in self.own:
            return
        where = self._focus_key((el, pid))
        stale = bool(event.get("stale"))
        if self._typing is not None and self._field != where and not stale:
            self._typing.withheld = True  # the focus moved under the typing: neither field can be told for sure
            self._close_typing()
            self._open_typing(at, el, pid, where, event, secure, moved=True)
        elif self._typing is None:
            self._open_typing(at, el, pid, where, event, secure, moved=False)
        self._enter()
        self._entered_field = True
        if self._typing is None:
            return
        if secure or stale:
            self._typing.secure = self._typing.secure or secure
            self._typing.withheld = True
        self._literal = "" if self._typing.withheld else self._literal + chars

    def _open_typing(self, at: float, el: Element | None, pid: int | None, where: tuple, event: dict, secure: bool,
                     moved: bool) -> None:
        step = self._step("type", at, pid, el, None, event.get("where"))
        step.secure = secure or (el is not None and el.masked) or (el is None and self._last_click == "password")
        step.withheld = (step.secure or moved or bool(event.get("stale"))
                         or (el is None and self._last_click == "unknown"))
        bar = el is not None and address_bar(step.app, el.role, el.label, bool(event.get("in_page", True)))
        step.text = "address bar" if bar and not step.withheld else ""  # replaced by the address on close
        self._typing, self._field = self._add(step), where

    # ------------------------------------------------------------------ helpers

    def _step(self, kind: str, at: float, pid: int | None, el: Element | None, point: tuple | None,
              where: tuple | None) -> Shown:
        """A step with what may be told of it now: while clean the app, window, site and the element's label; after
        entry the app, and the label only of a control whose label is in the clean set (else its role and place)."""
        view = self.views.get(pid) if pid is not None else None
        if view is None and pid is not None:
            view = self.look(pid)
        app, title, url = where if where is not None else ((view.app, view.title, view.url) if view else ("", "", ""))
        if point is None and el is not None:
            point = el.center
        label = " ".join(el.label.split())[:80] if el is not None else ""
        clean = bool(label) and label in self.clean_labels
        named = clean and (self.clean or el.role in CONTROLS or el.role in EDITABLE)  # a field: its label, as in R4
        prev = self._since[-1] if self._since else None
        same_page = view is not None and view.url == url and (prev is None or not changes_page(prev))
        self._read_url = url
        return Shown(kind, at=round(at - self.began, 2), app=app, pid=pid,
                     window=page_title(title) if self.clean and title in self._clean_titles else "",
                     site=(host_of(url) or site_of(None, title)) if self.clean else "",
                     role=el.role if el is not None else "", label=label if named else "",
                     place=position(view, el) if el is not None and not named else "", clean=named,
                     secure=el is not None and el.masked, point=point,
                     target=locator(view if same_page else None, el, point) if named else None,
                     unsettled=named and not same_page)

    def _add(self, step: Shown) -> Shown | None:
        if len(self.steps) >= MAX_STEPS:
            self.dropped += 1
            return None
        self.steps.append(step)
        if step.kind != "said":
            self._since.append(step)
            self._urls[id(step)] = self._read_url
        return step

    def _close_typing(self) -> None:
        typing, literal = self._typing, self._literal
        self._typing, self._field, self._literal = None, None, ""
        if typing is None or typing.withheld:
            return
        if not literal.strip():
            self._drop(typing)  # typed, then deleted it all
            return
        named = re.search(re.escape(literal.strip()), self.request, re.IGNORECASE) if self.request else None
        typing.from_request = named.group(0) if named else ""
        bar = typing.text == "address bar"
        typing.text = reduce_url(literal) if bar else ""
        typing.typed = "an address" if typing.text else "a search" if bar else typed_kind(literal)
        if typing.text:
            self._reached = typing.text.split("/", 1)[0]

    def _drop(self, step: Shown) -> None:
        if step in self.steps:
            self.steps.remove(step)
        if step in self._since:
            self._since.remove(step)

    def _settle(self) -> None:
        """Read the window once you paused: what the steps since the last read changed, and the targets that this read
        backs (a step's own page, with nothing after it that could have changed the page)."""
        since, self._since = self._since, []
        last = since[-1]
        before = self.views.get(last.pid) if last.pid is not None else None
        after = self.look(last.pid)
        if after is not None:
            for i, step in enumerate(since):  # only a step that changed nothing, with nothing after it that could
                if step.unsettled and step.pid == last.pid and self._urls.get(id(step)) == after.url \
                        and not any(changes_page(s) for s in since[i:]):
                    step.target, step.unsettled = locator(after, Element(0, step.role, step.label, "", 0, 0, 0, 0),
                                                          step.point), False
        if before is None or after is None:
            return
        reached, self._reached = (self._reached, "") if after.url != before.url else ("", self._reached)
        said = change(before, after, reached)
        if last.kind != "type" or said != "nothing visible changed":
            last.changed = said
            last.together = len(since) - 1
        if reached and after.url != before.url:
            last.reached = reached


def _printable(event: dict) -> bool:
    flags, chars = int(event.get("flags") or 0), str(event.get("chars") or "")
    return bool(chars) and chars.isprintable() and not flags & (MODIFIER_FLAGS["Command"] | MODIFIER_FLAGS["Control"])


def _escape(event: dict) -> bool:
    return event.get("kind") == "key" and KEY_NAMES.get(int(event.get("keycode", -1)), "") == "escape" \
        and not int(event.get("flags") or 0) & (MODIFIER_FLAGS["Command"] | MODIFIER_FLAGS["Control"])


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
    """The steps, numbered, with the app (and site) where it changes and what they changed. Kept on this Mac."""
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
    """The demonstration as macro steps (skills.py's format) and their parameters, or why it would not replay. Every
    target is found by a label seen while clean; what you typed is a parameter, {name}, with its value where the
    request names it, else "" (the brain supplies one). Scrolls are left out: a macro finds its targets by role and
    label wherever they are."""
    todo = [s for s in acts(steps) if s.kind != "scroll"]
    if not MACRO_MIN_STEPS <= len(todo) <= MACRO_MAX_STEPS:
        return [], {}, f"{len(todo)} steps"
    if len({s.pid for s in todo}) > 1:
        return [], {}, "it went through more than one app"
    out, params, typed = [], {}, []
    for s in todo:
        if s.kind in ("paste", "drag"):
            return [], {}, "something was pasted, dragged or filled in, and what went in is not known"
        if s.secure:
            return [], {}, "it typed into a password field"
        if s.withheld:
            return [], {}, "its typing could not be told apart in time"
        if s.unsettled:
            return [], {}, f"it {s.phrase()} before the page could be read again"
        if s.kind in POINTER or s.kind == "type":
            if s.target is None or not s.clean:
                return [], {}, f"it {s.phrase()}, and I have no name to find that by again (it had none, or I " \
                               "did not see its name before your first entry)"
            action = {"kind": s.kind}
            if s.kind == "type":
                if s.target in typed:
                    return [], {}, "it typed into the same field twice"
                typed.append(s.target)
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
            sess.task_no += 1  # a task of its own in the event stream: its own card, folder and number
            sess.events.task = sess.task_no
            sess._open_run(said)
            if sess.run_log is None or sess.pinned_log:
                sess._notify({"event": "task_start", "request": said})
            sess.events(ev.TaskStart(request=said, app=sess._app_name(), window=sess.target_title))
        sess.log(f"⌨️  {said}")
        if self.probe is None:
            self.probe = self._make_probe()
        request = task.goal if self.task_running and task is not None else ""
        typed_at = getattr(sess.control, "last_typed", None)
        typed_before = typed_at is not None and time.monotonic() - typed_at < TYPED_BEFORE_S
        blind = sess.control.listen_only
        self.recorder = Recorder(self.probe, sess.clock, sess.skills._own_pids(), log=sess.detail, request=request,
                                 typed_before=typed_before, secure=secure_input, blind=blind)
        self.recorder.start()
        sess.control.observe = self.recorder.feed  # before the first read: nothing you do during it goes unseen
        self.recorder.look(sess.target_pid)
        sess.record_event({"event": "demonstration", "stage": "start", "said": said})
        sess.log("👀 Watching you. Do it your way; say or type “done” when you're finished.")
        if not sess.control.tap_ok:
            said = "   (Input Monitoring is off, so I can't see your clicks or keys: nothing you do will be recorded.)"
            notice = getattr(sess, "notice", None)  # the engine: the panel hears it too
            notice("input_monitoring", said) if notice is not None else sess.log(said)
        elif blind:
            sess.log("   (macOS only lets me listen to your input here, so I won't name anything on the screen.)")
        sess.say("OK, I'm watching.")
        sess._status("observing", "")

    def tick(self) -> None:
        """Between the session's ticks: make steps of the newest input; end after IDLE_END_S of nothing."""
        try:
            self.recorder.pump()
        except Exception as e:  # noqa: BLE001 - never takes the session down
            self._broke(e)
            return
        if not self.session.doing.startswith("observing"):  # a transcription in between said "thinking"
            self.session._status("observing", "")
        if self.session.clock() - self.recorder.last_input >= IDLE_END_S:
            self.finish(f"nothing happened for {IDLE_END_S / 60:.0f} minutes")

    def cancel(self, why: str) -> None:
        """Stop watching and keep nothing."""
        try:
            steps = self._stop()
        except Exception as e:  # noqa: BLE001
            self._broke(e)
            return
        sess = self.session
        sess.record_event({"event": "demonstration", "stage": "cancelled", "why": why, "steps": len(acts(steps))})
        sess.log(f"👀 Stopped watching ({why}); nothing kept.")
        if self.own_run:
            self._own_end(f"stopped: {why}")
            sess._status("stopped", why)
        elif sess.task_active:
            self._carry_on(None)

    def finish(self, why: str, esc_end: bool = False) -> None:
        """Stop watching; say what it understood, keep it, and carry on with the task if there was one. esc_end: it
        ended on Esc Esc, which is not a step. Anything that goes wrong ends it with nothing kept, never the session."""
        try:
            self._finish(why, esc_end)
        except Exception as e:  # noqa: BLE001
            self._broke(e)

    def _broke(self, e: Exception) -> None:
        """Something went wrong while watching: stop, keep nothing, say so plainly. The error's own words can hold
        what was typed, so only its kind goes to the detail log."""
        sess = self.session
        sess.control.observe = None
        recorder, self.recorder = self.recorder, None
        if recorder is not None:
            recorder.abandon()
        sess.detail(f"(watching failed: {type(e).__name__})")
        sess.log("👀 Stopped watching: something went wrong while reading what you did; nothing kept.")
        sess.record_event({"event": "demonstration", "stage": "cancelled", "why": "an error", "steps": 0})
        if self.own_run:
            self._own_end("stopped: watching failed")
            sess._status("stopped", "watching failed")
        elif sess.task_active:
            self._carry_on(None)

    def _finish(self, why: str, esc_end: bool) -> None:
        sess = self.session
        recorder = self.recorder
        steps = self._stop(esc_end)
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
        if recorder.overflow:
            u.readback += " Some of what you did came too fast for me to keep, so I saved no skill from it."
        if recorder.dropped:
            u.readback += f" I kept only your first {MAX_STEPS} steps, so I saved no skill from it."
        if recorder.filled and not (recorder.overflow or recorder.dropped):
            u.readback += " Something was pasted or filled in, so I saved no skill from it."
        sess.log(f"💬 {u.readback}")
        sess.say(u.readback)
        self._keep(u, steps, app, site, macro=not (recorder.overflow or recorder.dropped or recorder.filled))
        self._after(u.readback, (steps, u))

    # ------------------------------------------------------------------ helpers

    def _stop(self, esc_end: bool = False) -> list[Shown]:
        self.session.control.observe = None
        recorder, self.recorder = self.recorder, None
        return recorder.finish(esc_end)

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
                as_role = getattr(client, "as_role", None)  # engine.Metered: the panel labels this call "read-back"
                with as_role("read-back") if as_role else contextlib.nullcontext():
                    reply = author.understand_shown(client, where_words(app, site), goal, self.before, lines(steps),
                                                    said)
            except (Exception, Halt) as e:  # noqa: BLE001 - the steps' own wording stands in
                sess.detail(f"(could not word what you showed: {e})")
        u = understood(reply, steps, app, site)
        sess.record_event({"event": "demonstration", "stage": "understood", "readback": u.readback,
                           "lessons": u.lessons, "task": u.task,
                           "rejected": [f"{t} ({why})" for t, why in u.rejected]})
        return u

    def _keep(self, u: Understanding, steps: list[Shown], app: str, site: str, macro: bool) -> None:
        """The lessons ("shown by you"), and a macro when the
        steps replay cleanly: nothing in a dry run or with learning off."""
        sess = self.session
        k = sess.skills
        if not sess.s.learn or sess.dry_run:
            sess.log("   (nothing kept: learning is off)" if not sess.s.learn else "   (nothing kept in a dry run)")
            return
        events = lines(steps)
        if k.memory is not None and app:
            for text in u.lessons:
                k._noted(app, site, text, f"shown: {len(acts(steps))} steps", events[:8], None, source=SHOWN)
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
            self._own_end(f"✅ {readback}" if kept is not None else f"stopped: {readback}")
            sess._status("done" if kept is not None else "stopped", readback)
        if kept is not None:
            steps, u = kept
            app, site = scope(steps)
            self.correcting = (sess.clock() + CORRECT_S, app, site, lines(steps), u.readback)

    def _make_probe(self) -> "MacProbe":
        """What it watches you in is the window you are in (you point at it by working there), not the task's pinned
        working window: the session's observer without the pin."""
        sess = self.session
        return MacProbe(getattr(sess.observer, "_inner", sess.observer), sess.windows)

    def _own_end(self, message: str) -> None:
        """The end of a demonstration that was a task of its own: its task_end record and its TaskEnd."""
        sess = self.session
        ended = getattr(sess, "_task_spend_ended", None)  # its hosted spend (the read-back may be hosted)
        spent = ended() if ended is not None else {"cost": 0.0, "by": [], "day": 0.0}
        sess.record_event({"event": "task_end", "success": message.startswith("✅"), "message": message,
                           "cost": spent["cost"], "spend": spent["by"], "day_cost": spent["day"]})
        sess.events(ev.TaskEnd(outcome=_outcome(message), result=_result_text(message), cost=spent["cost"],
                               spend=tuple(spent["by"]), day_cost=spent["day"]))

    def _carry_on(self, kept: tuple | None) -> None:
        """The task resumes from the screen as you left it, with your steps in its prompt, as after a take-over: the
        runner forgets its last click, and the window you showed it in becomes its working window (published)."""
        sess = self.session
        task = sess.skills.task
        if kept is not None:
            steps, u = kept
            if task is not None:
                task.shown = "\n".join(lines(steps)[:LINES_SHOWN] + [f"Rule: {l}" for l in u.lessons])
                task.unclean = task.unclean or "you showed it how midway"
            sess.recent.append("(the user showed you how while you watched; the screen has changed: look before "
                               "acting, and do it their way)")
        sess.control.reset()
        sess._paused_announced = False
        sess.plan = sess.nudge = ""
        sess.skills.reset_ladder()
        sess.log("▶️  resuming" + sess._took_over_note())
        sess._forget_click()  # you may have gone elsewhere: not its last click's doing
        sess._point_at_front("you showed me how")  # the window you showed it in is the one you meant
        sess._want_full = True

    def _correction(self, text: str) -> bool:
        """With no task running, shortly after a demonstration: a reply that starts like a correction and that the
        model reads as being about what you showed ("no, I used the search box") is kept as a lesson and starts no
        task. Anything else ("actually, open my calendar") is a request."""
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

