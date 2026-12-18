"""Requests that need no model: a small table matched against the whole request before triage or any pass.

    scroll up | scroll down [a bit] | page up | page down    -> scroll
    scroll to the top | scroll to the bottom                 -> key home | end
    go back | go forward | reload | new tab                  -> cmd+[ | cmd+] | cmd+r | cmd+t   (a browser only)
    close tab                                                -> cmd+w   (only a tab Wingman opened, in front)
    find <text> | find "<text>" [on this page]               -> read the whole page, bring the first match into view
    open <bare domain>                                       -> open_url https://<domain>
    open <installed app>                                     -> open_app
    stop | pause | resume                                    -> the task itself (control_intent)
    tell me when ... | notify me ... | keep an eye on ...    -> one line: not supported yet (asks_to_watch)
    click | press | tap | open <label>, or just <label>      -> a click, when exactly one control matches

A match becomes ordinary actions that the session runs through the ActionRunner (the safety gate, the guard on the
user's own page, the input lanes), and is logged. Anything else, anything ambiguous, and a match that does not apply
here (back outside a browser, a find with no match on the page) goes on to the usual path. Speech ends sentences
with punctuation and politeness ("Open amazon.com.", "please scroll down"): both are stripped before matching.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from wingman.actions import Action
from wingman.perception import TEXT_INPUT_ROLES, Element, Observation

POLITE = re.compile(r"^(?:(?:please|hey wingman|wingman|ok|okay|now|and)[,\s]+|(?:can|could|would|will) you\s+)+",
                    re.IGNORECASE)
PLEASE_AFTER = re.compile(r"[,\s]+please$", re.IGNORECASE)
TRAILING = " \t.!?,;:"
# Words that make a phrase a task for the model rather than a name or a label ("open the settings and turn on ...").
TASKY = re.compile(r"\b(and|then|until|if|for|with|into|from|about|after|before|so that)\b|[,;:]", re.IGNORECASE)
ARTICLE = re.compile(r"^(a|an|some|my|our|your)\b", re.IGNORECASE)
DOMAIN = re.compile(r"^(?:https?://)?((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24})(/[^\s]*)?$", re.IGNORECASE)
# Controls a bare label may press: never a text field (typing needs words to type), an image or a row.
PRESSABLE = {"AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuButton", "AXMenuItem", "AXTab",
             "AXTabButton", "AXDisclosureTriangle", "AXPopUpButton"}
LABEL_WORDS = 5  # a bare label longer than this is a request, not a name
APP_ALIASES = {"chrome": "Google Chrome", "settings": "System Settings", "vs code": "Visual Studio Code",
               "vscode": "Visual Studio Code"}


@dataclass(frozen=True)
class Rule:
    """One instant intent: the whole (normalised) request matches `pattern`; `make` turns the match into the
    actions; `browser`: only when the target is a browser (these keys mean other things elsewhere)."""

    name: str
    pattern: str
    make: Callable[[re.Match], list[Action]]
    browser: bool = False

    def match(self, text: str) -> re.Match | None:
        return re.fullmatch(self.pattern, text, re.IGNORECASE)


def _key(keys: str) -> Callable[[re.Match], list[Action]]:
    return lambda m: [Action("key", keys=keys)]


def _scroll(dy: int) -> Callable[[re.Match], list[Action]]:
    return lambda m: [Action("scroll", dy=dy if not m.groupdict().get("bit") else dy // abs(dy) * 2)]


BIT = r"(?:\s+(?P<bit>a\s+(?:little\s+)?bit|a\s+little|slightly))?"
PAGE = r"(?:\s+(?:the|this)\s+page)?"
TABLE: tuple[Rule, ...] = (
    Rule("scroll down", rf"(?:scroll(?:\s+down)?|(?:go|move)\s+down){BIT}|page\s*down", _scroll(-5)),
    Rule("scroll up", rf"(?:scroll|go|move)\s+up{BIT}|page\s*up", _scroll(5)),
    Rule("scroll to the top", rf"(?:scroll|go|jump)\s+(?:back\s+)?(?:up\s+)?to\s+the\s+top(?:\s+of{PAGE})?|top\s+of{PAGE}",
         _key("home")),
    Rule("scroll to the bottom", rf"(?:scroll|go|jump)\s+(?:down\s+)?to\s+the\s+(?:bottom|end)(?:\s+of{PAGE})?"
                                 rf"|bottom\s+of{PAGE}", _key("end")),
    Rule("go back", r"(?:go\s+)?back(?:\s+a\s+page)?", _key("cmd+["), browser=True),
    Rule("go forward", r"go\s+forward(?:\s+a\s+page)?", _key("cmd+]"), browser=True),
    Rule("reload", rf"(?:reload|refresh){PAGE}", _key("cmd+r"), browser=True),
    Rule("new tab", r"(?:open\s+)?(?:a\s+)?new\s+tab", _key("cmd+t"), browser=True),
    Rule("close tab", r"close\s+(?:the\s+|this\s+|that\s+)?tab", _key("cmd+w"), browser=True),
)
CONTROL = {"stop": r"stop(?:\s+(?:it|that|now))?|cancel", "pause": r"pause(?:\s+it)?|hold\s+on",
           "resume": r"resume|continue|carry\s+on|go\s+on|keep\s+going"}
FIND = re.compile(r"find\s+(?P<q>[\"“'‘](?P<quoted>[^\"”'’]+)[\"”'’]|.+?)(?P<page>\s+(?:on|in)\s+(?:this|the)\s+page)?",
                  re.IGNORECASE)
OPEN = re.compile(r"open\s+(?:up\s+)?(?:the\s+)?(?P<name>.+?)(?:\s+(?:app|application))?", re.IGNORECASE)
VERB_LABEL = re.compile(r"(?:click|press|tap|hit|choose|open)\s+(?:on\s+)?(?:the\s+)?(?P<label>.+?)"
                        r"(?:\s+(?:button|link|tab|checkbox|menu))?", re.IGNORECASE)


@dataclass
class Instant:
    """What an instant request does. kind: the rule's name, "find", "open app", "open url" or "click"."""

    kind: str
    actions: list[Action] = field(default_factory=list)
    text: str = ""  # find: the text to look for; open: the app or the address; click: the label
    element: Element | None = None  # click: the one control the label names
    browser: bool = False  # the rule works only in a browser


def normalize(request: str) -> str:
    """The request without politeness and the punctuation speech adds at the end; its case is kept (names)."""
    text = " ".join(request.replace("’", "'").split())
    text = POLITE.sub("", text)
    text = text.rstrip(TRAILING)
    text = PLEASE_AFTER.sub("", text).rstrip(TRAILING)
    return text


# Asks to be told, or to have something done, when something happens later. Not supported yet: answered with one
# plain line, before any model call. Only a request that starts so ("do X and tell me when it's done" is a task).
WATCH = re.compile(
    r"(?:(?:tell|let) me (?:know )?(?:when|once|as soon as|whenever)|(?:notify|alert|remind|ping) me|whenever|"
    r"keep an eye on|watch (?:for|out for)|monitor|"
    r"when(?:ever)? (?:a|an|the|it|my|new)\b.*\b(?:arrives?|finish(?:es|ed)?|completes?|changes?|appears?|"
    r"turns? (?:green|red)|is (?:green|red|ready|back|done))\b)\b", re.IGNORECASE)
WATCH_UNSUPPORTED = "Telling you when something happens later isn't supported yet."


def asks_to_watch(request: str) -> bool:
    """"tell me when the download finishes", "notify me when ...", "keep an eye on ...": a request to be told (or to
    react) later, which Wingman does not do yet."""
    return WATCH.match(normalize(request)) is not None


def control_intent(request: str) -> str:
    """"stop", "pause" or "resume" when that is the whole request, else ""."""
    text = normalize(request)
    return next((name for name, rx in CONTROL.items() if re.fullmatch(rx, text, re.IGNORECASE)), "")


def candidate(request: str) -> bool:
    """Could this request be an instant one? Decided from the words alone, so a request that cannot be costs no read
    of the window."""
    text = normalize(request)
    if not text or "\n" in text or len(text) > 120:
        return False
    if any(rule.match(text) for rule in TABLE) or (FIND.fullmatch(text) and match(text, None) is not None):
        return True
    m = OPEN.fullmatch(text)
    if m is not None and (DOMAIN.fullmatch(m.group("name")) or _short_name(m.group("name"))):
        return True
    m = VERB_LABEL.fullmatch(text)
    label = m.group("label") if m else text
    return len(label.split()) <= LABEL_WORDS and not TASKY.search(label)


def match(request: str, obs: Observation | None, apps: Callable[[], Iterable[str]] = lambda: ()) -> Instant | None:
    """The instant action for the whole request on this window, or None (it goes on to the model). obs: the target
    window's read (its controls for the one-control rule; obs.page says whether it is a browser). apps: the names of
    the installed apps, asked only for "open <name>"."""
    text = normalize(request)
    if not text or "\n" in text or len(text) > 120:
        return None
    browser = obs is not None and obs.page is not None
    for rule in TABLE:
        m = rule.match(text)
        if m is not None and (browser or not rule.browser):  # "back" outside a browser may still name a button
            return Instant(rule.name, rule.make(m), browser=rule.browser)
    m = FIND.fullmatch(text)
    if m is not None:
        query = (m.group("quoted") or m.group("q")).strip()
        # unquoted, "find" reads as a task ("find a cheap flight to Paris") unless it is short and says "on the page"
        if m.group("quoted") or m.group("page") or (len(query.split()) <= 3 and not ARTICLE.match(query)
                                                     and not TASKY.search(query)):
            return Instant("find", text=query)
        return None
    m = OPEN.fullmatch(text)
    if m is not None:
        name = m.group("name").strip().rstrip(TRAILING)
        d = DOMAIN.fullmatch(name)
        if d is not None:
            return Instant("open url", [Action("open_url", url=f"https://{d.group(1).lower()}{d.group(2) or ''}")],
                           text=d.group(1).lower())
    control = one_control(text, obs)
    if control is not None:
        return Instant("click", [Action("click", element=control.id, label=_text_of(control))], text=_text_of(control),
                       element=control)
    if m is not None:
        app = _installed(m.group("name").strip(), apps)
        if app:
            return Instant("open app", [Action("open_app", app=app)], text=app)
    return None


def one_control(text: str, obs: Observation | None) -> Element | None:
    """The single control the request names: "click Save" (the label as whole words of exactly one control), or
    just "Save" (exactly one control showing exactly that). None when none or several match."""
    if obs is None:
        return None
    m = VERB_LABEL.fullmatch(text)
    label, exact = (m.group("label").strip(), False) if m else (text, True)
    words = label.split()
    if not words or len(words) > LABEL_WORDS or TASKY.search(label) or (exact and ARTICLE.match(label)):
        return None
    want = " ".join(words).lower()
    whole = re.compile(rf"(?<!\w){re.escape(want)}(?!\w)")
    hits = []
    for e in obs.elements:
        if e.role not in PRESSABLE or not e.enabled or e.role in TEXT_INPUT_ROLES:
            continue
        shown = _text_of(e).lower()
        if shown and (shown == want if exact else whole.search(shown)):
            hits.append(e)
    return hits[0] if len(hits) == 1 else None


def _text_of(e: Element) -> str:
    return " ".join((e.label or e.value or "").split())


def _short_name(name: str) -> bool:
    """Reads as a name (of an app or a control), not as a task: a few words, no "and", "then", "for", ..."""
    return bool(name) and len(name.split()) <= 4 and not TASKY.search(name) and not ARTICLE.match(name)


def _installed(name: str, apps: Callable[[], Iterable[str]]) -> str:
    """The installed app a name means (any case, a few common short names), or ""."""
    if not _short_name(name):
        return ""
    want = APP_ALIASES.get(name.lower(), name).lower()
    return next((a for a in apps() if a.lower() == want), "")


APP_FOLDERS = ("/Applications", "/System/Applications", "/System/Applications/Utilities",
               "/Applications/Utilities", "~/Applications")
_APPS: list[str] | None = None


def installed_apps() -> list[str]:
    """The apps in the usual folders, by name (read once)."""
    global _APPS
    if _APPS is None:
        names = set()
        for folder in APP_FOLDERS:
            try:
                names |= {p.stem for p in Path(folder).expanduser().glob("*.app")}
            except OSError:
                continue
        _APPS = sorted(names)
    return _APPS
