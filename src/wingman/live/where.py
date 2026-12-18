"""Which window a request means (docs/working-window.md). Words only: no window is read here.

The words decide only where a task starts; they never make a window "pointed" (exempt from asking before a change,
yours.py). That comes only from acts: his answer to the where-question, "watch me", a harness's pin, or a window
whose title is a name he gave in quotes or as a file name (Meant.exact), and then only that window.

meant() answers one of:
- "none": a question that needs no window ("what time is it in Tokyo"): answered without adopting or reading any.
- "front": the window in front, read freely, every change confirmed first: a question about what is on screen, a
  request that points at it ("this page", "here"), one that creates nothing and names no app or site, or names the
  app that is in front.
- "named": a window, tab or file he names ("my YouTube tab", "notes.txt", a quote).
- "url": a web address or a site: a window of the task's own in the browser.
- "own": an app named that is not the one in front, or creation intent in a named app ("open TextEdit and write
  hello"): a place of the task's own there (creates: a new document or window; else its main window).
- "again": a genuine follow-up ("try again", "now make it bold") of the previous task, which the engine passes only
  within FOLLOW_UP_S of its end and while the same app is in front: that task's place (never its pointed or yes).
- "ask": creation intent with no app it can resolve, an app it does not know, a bare "try again" with nothing to
  follow up.

app_in() is the one function that tells which app a request names, for every caller (place, engine, instant table).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


FOLLOW_UP_S = 120.0  # a follow-up keeps the previous task's place only this soon after that task ended


@dataclass(frozen=True)
class Meant:
    kind: str               # "none" | "front" | "named" | "url" | "own" | "again" | "ask"
    app: str = ""           # the app the request names ("" for none)
    names: tuple = ()       # the windows, tabs and files it names
    exact: tuple = ()       # of those, the ones he gave in quotes or as a file name: a window titled so is pointed
    url: str = ""           # kind "url": the address
    this_tab: bool = False  # "in this tab": a web address meant for the tab in front
    why: str = ""           # the evidence: "question", "screen", "pointing", "ui", "plain", "front app", "name",
    #                         "address", "site", "app", "making", "quit", "follow-up"; for "ask": "unknown app",
    #                         "making", "follow-up"
    wanted: str = ""        # kind "ask", why "unknown app": the app word it could not resolve
    making: str = ""        # what the request makes, when it says ("note", "spreadsheet")
    creates: bool = False   # creation intent: a new document, note, message... (its own place is a new one)
    ui: bool = False        # a direct instruction on what is on screen ("click Save", "close this")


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
POLITE = re.compile(r"^(?:(?:please|pls|hey(?:\s+wingman)?|wingman|ok(?:ay)?|so|um+|uh+|like)[,\s]+|"
                    r"what\s+i\s+(?:want|need)\s+(?:is\s+)?(?:for\s+you\s+)?to\s+|"
                    r"(?:can|could|would|will)\s+you(?:\s+please)?\s+|i\s+(?:want|need)\s+you\s+to\s+)+",
                    re.IGNORECASE)

NAMED = re.compile(rf"\b(?:my|the|our|your|his|her)\s+((?:[\w.'&-]+\s+){{0,3}}?[\w.'&-]+)\s+{WINDOW_NOUNS}\b",
                   re.IGNORECASE)
CALLED = re.compile(rf"\b{WINDOW_NOUNS}\s+(?:called|named|titled)\s+([\w.'&-]+(?:\s+[A-Z0-9][\w.'&-]*){{0,3}})",
                    re.IGNORECASE)
NOT_A_NAME = {"new", "next", "previous", "prev", "last", "first", "second", "third", "other", "another", "same",
              "current", "front", "frontmost", "open", "opened", "blank", "empty", "this", "that", "a", "an", "the",
              "my", "our", "your", "active", "main", "old", "own", "whole", "entire", "top", "bottom", "left", "right",
              "one", "only", "start", "home", "web", "untitled", "browser", "app", "settings", "following", "selected",
              "highlighted", "usual", "favourite", "favorite"}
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
MAKING = re.compile(rf"\b(?:make|create|start|write|draft|compose|add|jot|take|new|send)\b.{{0,30}}?"
                    rf"\b(?:a|an|new|another)\s+(?:new\s+)?(?:[\w-]+\s+)?({WINDOW_NOUNS}|letter|poem|story|event|"
                    rf"reminder|text|memo|essay)\b", re.IGNORECASE)
# a genuine follow-up of the previous request (G5f): a dummy "it" or a short request is not one
FOLLOW_UP = re.compile(
    r"^(?:(?:and|ok(?:ay)?|so)[,\s]+)?(?:(?:try|do\s+(?:it|that|this))\s+(?:it\s+)?again|again|retry|redo|"
    r"(?:one|once)\s+more(?:\s+time)?|undo\s+(?:that|it|this|the\s+last\b)|now\b|also\b|then\b|instead\b|"
    r"(?:do\s+)?the\s+same\s+(?:thing\s+)?(?:for|with|in|on|to)\b|same\s+(?:for|with|again)\b)|"
    r"\b(?:again|instead)\W*$", re.IGNORECASE)
# with nothing to follow up, these mean nothing on their own: asked about
BARE_AGAIN = re.compile(r"^(?:(?:try|do\s+(?:it|that|this))\s+(?:it\s+)?again|again|retry|redo|"
                        r"(?:one|once)\s+more(?:\s+time)?|resume|continue|keep\s+going|go\s+on|carry\s+on)\W*$",
                        re.IGNORECASE)
# a question that needs no window (G5a): a question word or a question mark, and nothing of the screen or of his
QUESTION = re.compile(r"^(?:what|what's|whats|who|who's|when|where|where's|why|how|which|tell\s+me)\b|"
                      r"^(?:is|are|was|were|does|do|did|will|would|should|can|could)\s+(?:i|you|we|they|there|he|"
                      r"she|anyone)\b|^(?:is|was|will|does|did)\s+it\b|\?\s*$", re.IGNORECASE)
SCREEN_WORDS = re.compile(r"\b(?:this|that|these|those|here|screen|in\s+front|front|window|tab|page|"
                          r"selected|highlighted|showing|shown|displayed|looking)\b", re.IGNORECASE)
HIS = re.compile(r"\b(?:my|mine|our|i'?ve|i\s+have|me\s+my)\b", re.IGNORECASE)
CHAT = re.compile(r"^(?:thanks?(?:\s+you)?(?:\s+so\s+much)?|thx|ty|hi|hello|hey|good\s+(?:job|morning|night)|"
                  r"great|cool|nice|ok(?:ay)?|got\s+it|never\s*mind)\W*$", re.IGNORECASE)
# creation intent (G5c): a new thing is made; with an app named, a writing verb is enough ("open TextEdit and write")
WRITING = re.compile(r"\b(?:write|type|draft|compose|jot|note\s+down|enter|paste|put|insert|[ée]cris|[ée]crire|"
                     r"schreib\w*|escrib\w*|scriv\w*|viết)\b", re.IGNORECASE)
NOTE_TAKING = re.compile(r"^(?:note|memo|reminder)\s*:|\b(?:take|make)\s+(?:a\s+)?note\b|\bremind\s+me\b|"
                         r"\b(?:write|make|add|create)\s+(?:this|the\s+following)\s+(?:note|memo|reminder|list)\b|"
                         r"\b(?:jot|note)\s+down\b",
                         re.IGNORECASE)
# writing into a window that is already there ("in the open TextEdit document", "at the end of my draft"): no new one
WRITE_INTO = re.compile(rf"\b(?:in|into|to|onto|on|at\s+the\s+(?:end|top|bottom|start)\s+of)\s+(?:the\s+open|"
                        rf"the\s+current|the\s+front|this|that|my|our)\s+(?:[\w-]+\s+)?(?:{WINDOW_NOUNS}|essays?|"
                        rf"letters?|stor(?:y|ies)|poems?|notes)\b", re.IGNORECASE)
NEW_PLACE = re.compile(rf"\b(?:in|into|on|to)\s+(?:a\s+)?new\s+(?:[\w-]+\s+)?{WINDOW_NOUNS}\b", re.IGNORECASE)
QUIT = re.compile(r"^(?:quit|close|exit|hide|minimi[sz]e|force\s+quit)\b", re.IGNORECASE)
# "search for X": X is what is searched for, never an app
SEARCHED = re.compile(r"\b(?:search(?:\s+(?:google|the\s+web|online))?\s+for|look\s+up|google)\s+.*$",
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
PLACE_BEFORE = re.compile(rf"(?:\b(?:(?:{OPEN_VERB[3:-1]})(?:\s+up)?|in|on|with|into|to|from|via|switch\s+to|go\s+to|"
                          r"fire\s+up|pop\s+open)\s+|^\s*)"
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
    """The request as app names are looked for in it: _plain_text without web addresses, nor what it searches for
    ("search for Notes app tips" names no app)."""
    return SEARCHED.sub(" ", URL.sub(" ", _plain_text(request)))


def _site_text(request: str) -> str:
    return URL.sub(" ", _plain_text(request))


def wanted_app(request: str) -> str:
    """The word after "open", "launch"... that names no app it knows ("open Brave" with no Brave): "" for none."""
    text = _app_text(request)
    m = re.search(rf"(?i:\b{OPEN_VERB}\s+(?:up\s+)?(?:the\s+)?)((?:[A-Z][\w.-]*|[\w.-]+)(?:\s+[A-Z][\w.-]*){{0,2}})",
                  text)
    if m is None:
        return ""
    word = re.sub(r"\s+(?:app|application)$", "", m.group(1), flags=re.IGNORECASE)
    if word.lower() in NOT_A_NAME | {"it", "them", "up", "to", "link"} or re.fullmatch(WINDOW_NOUNS, word, re.I):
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


def exact_names(request: str) -> list[str]:
    """The names he gave in quotes or as a file name (not the text to type): a window titled so is pointed (G1d)."""
    said = names(request)
    text = normalize(request)
    # a quote names a window only where a window is meant: 'the "Budget" window', 'in "Budget"', 'switch to
    # "Budget"', 'called "Budget"'; never a word to change or count ('change "Secret" to "Public"')
    quoted = {(m.group(1) or m.group(2)).strip() for m in QUOTE.finditer(text)
              if re.match(rf"\s*{WINDOW_NOUNS}\b", text[m.end():], re.IGNORECASE)
              or re.search(r"\b(?:in|into|open|switch\s+to|go\s+to|called|named|titled)\s+(?:the\s+|my\s+)?$",
                           text[:m.start()], re.IGNORECASE)}
    files = {f.strip() for f in FILE_NAME.findall(EMAIL.sub(" ", text))}
    return [n for n in said if n in quoted or n in files or any(n == " ".join(_after_cut(f.split())) for f in files)]


def meant(request: str, running, installed=(), previous: str = "", front_app: str = "") -> Meant:
    """Which window the request means. previous: the request before, passed by the engine only within FOLLOW_UP_S of
    its end and while the same app is in front; front_app: the app in front when he asked ("" when not known)."""
    text = normalize(request)
    head = _pointing_text(request)
    apps = apps_in(request, running, installed)
    app = apps[0] if apps else ""
    said, exact = tuple(names(request)), tuple(exact_names(request))
    plain = _plain_text(request)
    address = _address(plain)
    site = SITE.search(_site_text(request))
    making_m = MAKING.search(head)
    making = making_m.group(1).lower().rstrip("s") if making_m else ""
    into_his = bool(WRITE_INTO.search(head))
    creates = (bool(making_m) or bool(NOTE_TAKING.search(head)) or bool(NEW_PLACE.search(head))
               or bool(app and WRITING.search(head) and not into_his))
    ui = bool(UI_VERB.search(head) or EDIT_ON_THIS.search(head) or ON_SCREEN_THING.search(head)
              or TYPE_INTO.search(head))
    front = front_app.lower()
    in_front = bool(front) and any(a.lower() == front for a in apps)
    here_only = bool(HERE.search(head)) and not POINTING.search(head) and not EDIT_ON_THIS.search(head)
    pointing = bool(POINTING.search(head) or HERE.search(head) or EDIT_ON_THIS.search(head)
                    or re.search(r"\b(?:copy|cut|paste|forward|share|send|print|save)\s+(?:this|that)\b", head, re.I))
    screen = bool(SCREEN.search(head)) or (bool(QUESTION.search(head)) and bool(SCREEN_WORDS.search(head)))
    common = dict(names=said, exact=exact, making=making, creates=creates, ui=ui,
                  this_tab=bool(THIS_TAB.search(head)))
    source = next((a for a in apps if re.search(rf"\bfrom\s+(?:the\s+|my\s+)?{re.escape(a)}\b", _app_text(request),
                                                 re.IGNORECASE)), "")
    # a genuine follow-up of the previous task (the engine passes `previous` only when that may be meant)
    if previous and FOLLOW_UP.search(text) and not apps and not address and site is None and not said:
        return Meant("again", why="follow-up", **common)
    # a question that needs no window, or a pleasantry
    if CHAT.search(text) or (QUESTION.search(head) and not screen and not pointing and not HIS.search(head)
                             and not apps and not address and site is None and not said and not creates
                             and not UI_VERB.search(head)):
        return Meant("none", why="question", **common)
    # creation intent in a named app: its own place there, even when that app is in front ("write hello from here")
    if creates and app and (in_front or here_only or not (pointing or screen)):
        return Meant("own", app, why="making", **common)
    # what is on screen, or what he points at: the window in front (the source when another app is named too)
    if pointing or screen:
        if source and front and source.lower() != front:  # "copy this from Safari into Notes", Safari not in front
            return Meant("own", source, why="app", **common)
        return Meant("front", app, why="screen" if screen else "pointing", **common)
    if said:
        return Meant("named", app, why="name", **common)
    if address:
        return Meant("url", app, url=address, why="address", **common)
    if site is not None:
        return Meant("url", app, url=SITES[site.group(0).lower()], why="site", **common)
    if app:
        if QUIT.search(head):
            return Meant("own", app, why="quit", **common)  # its own window: never a new one made first
        if in_front and not creates:
            return Meant("front", app, why="front app", **common)
        return Meant("own", app, why="making" if creates else "app", **common)
    if creates:
        return Meant("ask", why="making", **common)
    wanted = wanted_app(request)
    if wanted:
        return Meant("ask", why="unknown app", wanted=wanted, **common)
    if BARE_AGAIN.search(text):
        return Meant("ask", why="follow-up", **common)
    return Meant("front", why="ui" if ui else "plain", **common)
