"""Which window a request means (docs/working-window.md, D1-D3). Words only: no window is read here.

meant() fails toward asking. It answers "front" (the window in front when he asked) only on positive evidence that
he means it: a pointing word with a window noun ("this page", "the current document", "here"), an on-screen question
("what does this say", "what's on my screen"), or a direct UI instruction with no app, site or making in it ("click
Save", "scroll down", "close this", "type hi in the search box"). A window, tab or file he names: "named". A web
address or a site: "url". An app it can resolve: "own" (a place of the task's own there). With a previous request, a
follow-up ("try again", "now make it bold"): "again" (the previous task's window). Everything else: "ask".

app_in() is the one function that tells which app a request names, for every caller (place, engine, instant table).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Meant:
    kind: str               # "front" | "named" | "url" | "own" | "again" | "ask"
    app: str = ""           # the app the request names ("" for none)
    names: tuple = ()       # the windows, tabs and files it names
    url: str = ""           # kind "url": the address
    this_tab: bool = False  # "in this tab": a web address may be opened in the tab in front
    why: str = ""           # the evidence: "pointing", "screen", "ui", "name", "address", "site", "app", "follow-up",
    #                         or for "ask": "unknown app", "making", "follow-up", "two apps", "" (nothing to go on)
    wanted: str = ""        # kind "ask", why "unknown app": the app word it could not resolve
    making: str = ""        # what the request makes, when it says ("note", "spreadsheet")

    @property
    def pointed(self) -> bool:
        """He pointed at the window itself (a window noun, "here", a name): changing it needs no confirmation (D4)."""
        return self.kind == "named" or (self.kind == "front" and self.why in ("pointing", "name"))


# --- words

WINDOW_NOUNS = (r"(?:window|document|doc|page|webpage|site|website|tab|file|note|draft|sheet|spreadsheet|"
                r"presentation|slide|email|message|chat|conversation|thread|folder|pdf|dialog|form|list)s?")
DEIXIS = r"(?:this|that|these|those|the\s+current|the\s+front|the\s+frontmost|the\s+open|my\s+current|the\s+same|" \
         r"the\s+active)"
POINTING = re.compile(rf"\b{DEIXIS}\s+(?:[\w-]+\s+)?{WINDOW_NOUNS}\b(?!\s*:)", re.IGNORECASE)
HERE = re.compile(r"\b(?:right\s+|in\s+|over\s+)?here\b(?!\s*(?:is|are|'s)\b)", re.IGNORECASE)
SCREEN = re.compile(
    r"\bon\s+(?:my|the|this)\s+screen\b|\bon[-\s]screen\b|\bin\s+front\s+of\s+me\b|"
    r"\bwhat\s+(?:i'?m|i\s+am)\s+(?:looking\s+at|seeing|reading)\b|\bwhat\s+am\s+i\s+(?:looking\s+at|seeing)\b|"
    r"\bwhat(?:'s|\s+is)\s+in\s+front\b|\bwhat\s+(?:does|do)\s+(?:this|that|it)\s+(?:say|mean)\b|"
    r"^(?:what|who)(?:'s|\s+is|\s+are)\s+(?:this|that|these|those)\b", re.IGNORECASE)
THIS_TAB = re.compile(r"\b(?:in|on|use)\s+(?:this|the\s+current|the\s+same)\s+tab\b", re.IGNORECASE)
QUOTE = re.compile(r"[\"“”]([^\"“”]{1,200})[\"“”]|(?<!\w)'([^']{1,200})'(?!\w)")
# the text to type: after "saying", "that says"...; a colon only after a typing verb or "this X:" (never "Note: ...",
# "Please do this: ..."); a file name after "save it as", "rename it to"
PAYLOAD = re.compile(r"\b(?:saying|that\s+says|which\s+says|the\s+words|with\s+the\s+text)\b|"
                     r"(?P<after>\b(?:save|export)\b[^.!?]{0,40}?\bas\s+(?=\S)|\brename\b[^.!?]{0,40}?\bto\s+(?=\S)|"
                     r"\b(?:name|call)\s+it\s+(?=\S))", re.IGNORECASE)
TYPING_BEFORE_COLON = re.compile(
    r"(?:\b(?:type|write|enter|paste|put|insert|add|say|reply|answer|search(?:\s+for)?|jot\s+down|note\s+down)\b"
    r"[^.!?:]*|\bthis\s+[\w-]+\s*|\bthe\s+following\s*)$", re.IGNORECASE)
TYPING_VERB = re.compile(r"\b(?:type|write|enter|paste|say|search(?:\s+for)?|find|look\s+up|call\s+it|name\s+it|"
                         r"titled|rename\s+it\s+to)\s*$", re.IGNORECASE)
POLITE = re.compile(r"^(?:(?:please|pls|hey(?:\s+wingman)?|wingman|ok(?:ay)?|so)[,\s]+|"
                    r"(?:can|could|would|will)\s+you(?:\s+please)?\s+|i\s+(?:want|need)\s+you\s+to\s+)+",
                    re.IGNORECASE)

NAMED = re.compile(rf"\b(?:my|the|our|your|his|her)\s+((?:[\w.'&-]+\s+){{0,3}}?[\w.'&-]+)\s+{WINDOW_NOUNS}\b",
                   re.IGNORECASE)
CALLED = re.compile(rf"\b{WINDOW_NOUNS}\s+(?:called|named|titled)\s+([\w.'&-]+(?:\s+[A-Z0-9][\w.'&-]*){{0,3}})",
                    re.IGNORECASE)
NOT_A_NAME = {"new", "next", "previous", "prev", "last", "first", "second", "third", "other", "another", "same",
              "current", "front", "frontmost", "open", "opened", "blank", "empty", "this", "that", "a", "an", "the",
              "my", "our", "your", "active", "main", "old", "own", "whole", "entire", "top", "bottom", "left", "right",
              "one", "only", "start", "home", "web", "untitled", "browser", "app", "settings", "following"}
FILE_EXT = (r"txt|md|rtf|rtfd|doc|docx|pdf|pages|numbers|key|xls|xlsx|csv|ppt|pptx|py|js|ts|json|html|css|swift|"
            r"png|jpe?g|gif|heic|mov|mp4|zip|log|xml|yaml|yml|toml|sh|app")
FILE_NAME = re.compile(rf"(?<![\w/.@])([\w-]+(?:\s[\w-]+){{0,4}}\.(?:{FILE_EXT}))(?![\w.])", re.IGNORECASE)
CUT_WORDS = {"in", "on", "at", "of", "to", "from", "for", "with", "into", "onto", "open", "edit", "save", "close",
             "my", "the", "this", "that", "his", "her", "our", "your", "a", "an", "and", "or", "called", "named",
             "email", "send", "attach", "delete", "move", "copy", "print", "share", "upload"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
TLDS = (r"com|org|net|io|gov|edu|co|uk|dev|ai|me|tv|info|biz|us|ca|de|fr|jp|vn|au|in|ly|gg|so|xyz")
URL = re.compile(rf"\bhttps?://[^\s\"'<>]+|(?<![\w.@-])(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:{TLDS})\b"
                 rf"(?![.\w])(?::\d+)?(?:/[^\s\"'<>]*)?|"
                 r"\blocalhost(?::\d+)?(?:/[^\s\"'<>]*)?|(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?:/[^\s\"'<>]*)?",
                 re.IGNORECASE)
SITES = {"youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
         "wikipedia": "https://www.wikipedia.org", "reddit": "https://www.reddit.com", "github": "https://github.com",
         "amazon": "https://www.amazon.com", "facebook": "https://www.facebook.com",
         "instagram": "https://www.instagram.com", "twitter": "https://twitter.com", "netflix": "https://www.netflix.com",
         "linkedin": "https://www.linkedin.com", "ebay": "https://www.ebay.com", "bing": "https://www.bing.com",
         "yahoo": "https://www.yahoo.com", "humanbenchmark": "https://humanbenchmark.com"}
SITE = re.compile(rf"\b(?:{'|'.join(SITES)})\b", re.IGNORECASE)

# a direct instruction on what is on screen (D1): the verb starts the request
UI_VERB = re.compile(
    r"^(?:(?:double|right|left)[-\s]?click|click|tap|press|hit|push|scroll|swipe|drag|select|highlight|choose|pick|"
    r"toggle|close|minimi[sz]e|maximi[sz]e|zoom\s+(?:in|out)|expand|collapse|dismiss|"
    r"accept|submit|fill\s+(?:in|out)|hover|reload|refresh|page\s+(?:up|down)|"
    r"go\s+(?:back|forward)(?:\s+(?:a|one)\s+page)?$|(?:go|move|jump)\s+(?:up|down)\b|"
    r"go\s+to\s+the\s+(?:next|previous|top|bottom|end)\b|(?:next|previous)\s+page$|"
    r"open\s+(?:a\s+)?new\s+(?:tab|window)$)\b", re.IGNORECASE)
# editing verbs count as a UI instruction only with a pointing object ("save this", "copy that")
EDIT_ON_THIS = re.compile(r"^(?:copy|cut|paste|save|print|delete|remove|bold|italici[sz]e|underline|"
                          r"translate|summari[sz]e|explain|read)\s+(?:me\s+)?(?:this|that|these|those)\b(?!\s+\w+\s*:)",
                          re.IGNORECASE)
TYPE_INTO = re.compile(r"^(?:type|enter|write|paste|put|fill)\b.*\b(?:in|into|on)\s+(?:the|this)\s+"
                       r"(?:[\w-]+\s+){0,2}(?:box|field|bar|input|search|form)\b", re.IGNORECASE)
ON_SCREEN_THING = re.compile(
    r"\b(?:the|this|that)\s+(?:[\w-]+\s+){0,3}(?:button|link|field|box|checkbox|check\s+box|menu|dropdown|icon|"
    r"toggle|slider|address\s+bar|search\s+bar|search\s+box|text\s+box|popup|pop-up)s?\b", re.IGNORECASE)
NOT_UI = re.compile(r"\ball\s+(?:the\s+|my\s+|of\s+my\s+)?(?:windows|tabs|apps|documents)\b|\bthere\b", re.IGNORECASE)
MAKING = re.compile(rf"\b(?:make|create|start|write|draft|compose|add|jot|take|new)\b.{{0,30}}?"
                    rf"\b(?:a|an|new|another)\s+(?:new\s+)?(?:[\w-]+\s+)?({WINDOW_NOUNS}|letter|poem|story|event|"
                    rf"reminder|text|memo|essay)\b", re.IGNORECASE)
# a follow-up: with a previous request it means that request's window (D2); with none, it is asked about
FOLLOW_UP = re.compile(r"\b(?:again|retry|redo|undo|one\s+more|same\s+(?:thing|way)|keep\s+going|continue|"
                       r"carry\s+on|instead|it|that|them|those|previous|last\s+time|earlier|another)\b|^(?:now|then)\b",
                       re.IGNORECASE)


def normalize(request: str) -> str:
    text = " ".join((request or "").replace("’", "'").split())
    return POLITE.sub("", text).strip()


def _cut_payload(text: str) -> str:
    """The text before what it types: "saying ...", "save it as ...", a colon after a typing verb or "this X"."""
    m = PAYLOAD.search(text)
    end = (m.end() if m.group("after") else m.start()) if m else len(text)
    for c in re.finditer(r":(?=\s|$)", text[:end]):
        if TYPING_BEFORE_COLON.search(text[:c.start()]):
            return text[:c.start()] + ":"  # the colon kept: "this X:" is not pointing
    return text[:end]


def _pointing_text(request: str) -> str:
    """The request without politeness, what it quotes and the text to type."""
    return _cut_payload(QUOTE.sub(" ", normalize(request)))


def _after_cut(words: list[str]) -> list[str]:
    cut = max((i for i, w in enumerate(words) if w.lower() in CUT_WORDS), default=-1)
    return words[cut + 1:]


def names(request: str) -> list[str]:
    """What the request names as a window, tab or file of his: a quote (not the text to type or search for), "my
    YouTube tab", "the document called Budget", a file name ("notes.txt"; never one it is to save as)."""
    text = normalize(request)
    out = []
    for m in QUOTE.finditer(text):
        if not TYPING_VERB.search(text[:m.start()]) and not PAYLOAD.search(text[:m.start()]) \
                and _cut_payload(text[:m.start()]) == text[:m.start()]:
            out.append((m.group(1) or m.group(2)).strip())
    head = _cut_payload(QUOTE.sub(" ", text))
    for m in NAMED.finditer(head):
        words = [w for w in _after_cut(m.group(1).split()) if w.lower().strip(".'") not in NOT_A_NAME]
        if words:
            out.append(" ".join(words))
    for m in CALLED.finditer(head):
        out.append(m.group(1).strip(".,;:!?"))
    for f in FILE_NAME.findall(EMAIL.sub(" ", head)):
        words = _after_cut(f.split())
        if words:
            out.append(" ".join(words))
    return [n for n in dict.fromkeys(out) if n]


# --- app names (D3)

# app names that are also plain words: a word unless written in an app's place ("open notes", "in Notes")
COMMON = {"notes", "messages", "mail", "music", "photos", "maps", "home", "books", "clock", "preview", "pages",
          "numbers", "stocks", "weather", "shortcuts", "finder", "terminal", "news", "podcasts", "calendar",
          "reminders", "contacts", "tv", "freeform", "keynote", "calculator", "word", "edge", "arc", "opera", "brave",
          "code", "teams", "slack", "discord", "zoom", "chrome", "console", "passwords", "phone", "journal", "games",
          "chess", "dictionary", "settings", "notion", "signal", "messenger", "outlook", "excel", "safari", "photo"}
ALIASES = {"vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "system preferences": "System Settings",
           "settings": "System Settings"}
VENDORS = {"google", "microsoft", "apple", "adobe", "mozilla", "jetbrains"}
SUFFIXES = {"browser", "app", "desktop"}
OPEN_VERB = r"(?:open|launch|start|run|use|using|abre|abrir|mở|ouvre|ouvrir|öffne|öffnen|apri)"
PLACE_BEFORE = re.compile(rf"(?:\b(?:{OPEN_VERB[3:-1]}|in|on|with|into|to|from|via|switch\s+to|go\s+to)\s+|^\s*)"
                          r"((?:the|my)\s+)?$", re.IGNORECASE)


def _forms(name: str) -> list[tuple[str, bool]]:
    """(spelling, exact): how an app name may be written. exact: its own capitalisation; the others any case."""
    words = name.split()
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)  # "TextEdit" written "Text Edit"
    out = [(name, True), (name.lower(), False), (name.replace(" ", "").lower(), False), (spaced.lower(), False)]
    if len(words) > 1 and words[0].lower() in VENDORS:
        out += [(" ".join(words[1:]), True), (" ".join(words[1:]).lower(), False)]
    if len(words) > 1 and words[-1].lower() in SUFFIXES:
        out += [(" ".join(words[:-1]), True), (" ".join(words[:-1]).lower(), False)]
    out += [(alias, False) for alias, full in ALIASES.items() if full == name]
    return list(dict.fromkeys(out))


def _counts(text: str, start: int, end: int, spelling: str, exact: bool) -> bool:
    """A match of an app's name at text[start:end] names the app (D3): in an app's place (after "open", "in", ...,
    or "the X app", or "X:" first), or written as its own name: a word that is not also a plain word in any case, a
    plain word only capitalised as its name and not first in a sentence (unless nothing, "app", ":" or "," follows),
    never followed by a window noun other than "window" ("the Pages folder" is a folder)."""
    before, after = text[:start], text[end:]
    if re.match(rf"\s+(?!window\b|app\b){WINDOW_NOUNS}\b", after, re.IGNORECASE) and re.search(
            r"\b(?:the|my|our|your|his|her)\s+$", before, re.IGNORECASE):
        return False  # "the Pages folder", "my Slack messages": a name; "a new TextEdit document" is the app
    place = PLACE_BEFORE.search(before)
    if place is not None:
        if not before.strip():  # first in the request: "TextEdit: write hello", "Chrome, open a tab"
            if re.match(r"\s*(?::|,|$|\s+app\b)", after):
                return True
        elif not place.group(1) or text[start:end] == spelling and exact or re.match(r"\s+app\b", after, re.I):
            return True  # "open notes", "in my Mail", "open the Home app"; never "on the clock"
    if re.match(r"\s+(?:app|application)\b", after, re.IGNORECASE) and re.search(r"\bthe\s+$", before, re.I):
        return True
    word = spelling.lower()
    single_common = word in COMMON or all(w in COMMON for w in word.split())
    if not single_common and " " not in spelling:
        return True  # "textedit", "Slack" is common, "TextEdit" is not
    if not exact or text[start:end] != spelling:
        return False
    first = not before.strip() or re.search(r"[.!?;:]\s*$", before)
    if first and single_common:
        return bool(re.match(r"\s*(?::|,|$|\s+app\b|\s+and\b|\.)", after))
    return True


def apps_in(request: str, running, installed=()) -> list[str]:
    """Every app the request names (D3), in the order written; for one spelling that fits several apps, the running
    one, then the shortest name, then the first in alphabetical order (never set order)."""
    text = _app_text(request)
    found: dict[str, tuple[int, int, str]] = {}  # name -> (start, -length, name)
    pool = sorted(set(running) | set(installed), key=lambda n: (n not in set(running), len(n), n))
    taken: list[tuple[int, int]] = []
    hits = []
    for name in pool:
        for spelling, exact in _forms(name):
            if not spelling:
                continue
            flags = 0 if exact else re.IGNORECASE
            for m in re.finditer(rf"(?<![\w.@/]){re.escape(spelling)}(?![\w@]|\.\w)", text, flags):
                if _counts(text, m.start(), m.end(), spelling, exact):
                    hits.append((m.start(), -(m.end() - m.start()), pool.index(name), name, m.end()))
    for start, neg, _, name, end in sorted(hits):
        if any(s < end and start < e for s, e in taken):
            continue  # a longer or better match already holds these words
        taken.append((start, end))
        found.setdefault(name, (start, neg, name))
    return [n for n, _ in sorted(found.items(), key=lambda kv: kv[1])]


def app_in(request: str, running, installed=()) -> str:
    """The app the request names: the first written (apps_in), or ""."""
    found = apps_in(request, running, installed)
    return found[0] if found else ""


def _plain_text(request: str) -> str:
    """No quotes, no text to type, no e-mail addresses, no file names ("Wingman.app" is a file)."""
    return FILE_NAME.sub(" ", EMAIL.sub(" ", _pointing_text(request)))


def app_named(word: str, running, installed=()) -> str:
    """The app whose name `word` is, whole (any of its spellings: "text edit", "Brave", "VS Code"), or ""."""
    app = app_in(f"open {word}", running, installed)
    w = " ".join(word.split()).lower()
    return app if app and any(f.lower() == w for f, _ in _forms(app)) else ""


def _app_text(request: str) -> str:
    """The request as app names are looked for in it: _plain_text without web addresses."""
    return URL.sub(" ", _plain_text(request))


def wanted_app(request: str) -> str:
    """The word after "open", "launch"... that names no app it knows ("open Brave" with no Brave): "" for none."""
    text = _app_text(request)
    m = re.search(rf"(?i:\b{OPEN_VERB}\s+(?:up\s+)?(?:the\s+)?)((?:[A-Z][\w.-]*|[\w.-]+)(?:\s+[A-Z][\w.-]*){{0,2}})",
                  text)
    if m is None:
        return ""
    word = re.sub(r"\s+(?:app|application)$", "", m.group(1), flags=re.IGNORECASE)
    if word.lower() in NOT_A_NAME | {"it", "them", "up", "to", "file", "link", "folder", "tab", "window", "page"}:
        return ""
    return word


# --- the decision


def _address(rest: str) -> str:
    url = URL.search(rest)
    if url is None:
        return ""
    address = url.group(0).rstrip(".,;:!?)")
    if "://" in address:
        return address
    local = address.lower().startswith("localhost") or re.match(r"\d", address)
    return f"{'http' if local else 'https'}://{address}"


def meant(request: str, running, installed=(), previous: str = "") -> Meant:
    """Which window the request means (D1-D3). previous: the request before, when no task is running (D2)."""
    text = normalize(request)
    head = _pointing_text(request)
    apps = apps_in(request, running, installed)
    app = apps[0] if apps else ""
    said = tuple(names(request))
    this_tab = bool(THIS_TAB.search(head))
    making = MAKING.search(head)
    making = making.group(1).lower().rstrip("s") if making else ""
    if POINTING.search(head) or HERE.search(head):
        return Meant("front", app, said, this_tab=this_tab, why="pointing")
    if SCREEN.search(head):
        return Meant("front", app, said, why="screen")
    if said:
        return Meant("named", app, said, why="name")
    rest = _app_text(request)
    plain = _plain_text(request)
    if previous and not apps and not URL.search(plain) and not SITE.search(rest) and (
            FOLLOW_UP.search(text) or len(text.split()) <= 4):
        return Meant("again", why="follow-up")
    if TYPE_INTO.search(head) and not apps:
        return Meant("front", "", said, why="ui")
    address = _address(plain)
    if address:
        return Meant("url", app, said, url=address, why="address")
    site = SITE.search(rest)
    if site is not None:
        return Meant("url", app, said, url=SITES[site.group(0).lower()], why="site")
    if app:
        return Meant("own", app, said, why="app")
    if FOLLOW_UP.search(text) and re.search(r"\b(?:again|retry|redo|undo|it|that|them|instead|now)\b", text, re.I) \
            and not EDIT_ON_THIS.search(head) and not UI_VERB.search(head):
        return Meant("ask", why="follow-up")
    wanted = wanted_app(request)
    if wanted:
        return Meant("ask", why="unknown app", wanted=wanted, making=making)
    if not making and not NOT_UI.search(head) and (UI_VERB.search(head) or EDIT_ON_THIS.search(head)
                                                   or ON_SCREEN_THING.search(head)):
        return Meant("front", "", said, why="ui")
    return Meant("ask", why="making" if making else "", making=making)
