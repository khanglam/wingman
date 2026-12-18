"""Where a task starts (docs/working-window.md). Words only: no window is read here, and nothing here exempts a
window from the gate (yours.py); words only choose a place.

meant() applies these rules in order (a harness pin and "watch me" come before it, in the engine):
1. App names are matched first, the longest name first ("Google Chrome", "System Settings"); an app name is never a
   site or a search term. "open <a word that is no app>" asks, with the closest app name if there is one.
2. A web address or a site: "url" (a window of the task's own in the browser).
3. App(s) named: the destination is the one after in/into/to/with/using (or the only one named). Making something
   there: "new" (its own new window or document); else "app" (that app's main window). Reading from one app to write
   into another ("copy X from Safari and paste it in Notes") starts in the source's window: "app".
4. No app named, but plainly a standard kind of thing (KINDS: an email, a message, a reminder, an event, a note, a
   piece of writing): that app ("new" when it makes one).
5. A plain question that needs no window, or a request to Wingman itself: "none".
6. Everything else: the window in front, "front".
A genuine follow-up ("try again", "now make it bold") of the task that ended less than FOLLOW_UP_S ago with the same
app in front is "again" (the engine passes `previous` only then).

app_in() is the one function that tells which app a request names, for every caller (place, engine, instant table).
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass


FOLLOW_UP_S = 120.0  # a follow-up keeps the previous task's place only this soon after that task ended


@dataclass(frozen=True)
class Meant:
    kind: str               # "none" | "front" | "url" | "new" | "app" | "again" | "ask"
    app: str = ""           # the app it starts in ("" for none)
    url: str = ""           # kind "url": the address
    names: tuple = ()       # the windows, tabs and files it names (the guard lets actions land there; never exempt)
    why: str = ""           # the rule: "app", "making", "source", "quit", "kind", "address", "site", "question",
    #                         "wingman", "front", "follow-up", "unknown app"
    wanted: str = ""        # kind "ask": the word that names no app it knows
    suggest: str = ""       # kind "ask": the known app closest to it ("Did you mean Chrome?")
    creates: bool = False   # it makes something (a new document, message, note...): kind "new" once the app is known


# --- words

WINDOW_NOUNS = (r"(?:window|document|doc|page|webpage|site|website|tab|file|note|draft|sheet|spreadsheet|"
                r"presentation|slide|email|message|chat|conversation|thread|folder|pdf|dialog|form|list)s?")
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
TLDS = r"com|org|net|io|gov|edu|co|uk|dev|ai|me|tv|info|biz|us|ca|de|fr|jp|vn|au|in|ly|gg|so|xyz"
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
SITE = re.compile(rf"\b(?:{'|'.join(SITES)})\b(?!\s+(?:tab|window)s?\b)", re.IGNORECASE)  # "my YouTube tab": a name

# making something: a writing verb, or making / adding a new document-sized thing (never "add a heading")
THINGS = (r"(?:note|document|doc|email|e-mail|mail|message|text|letter|poem|story|essay|list|reminder|event|"
          r"meeting|appointment|memo|draft|file|window|spreadsheet|presentation|cover\s+letter)s?")
CREATES = re.compile(
    rf"(?<!click )(?<!press )(?<!tap )(?<!the )\b(?:write|compose|draft|jot\s+down|note\s+down|[ée]cris|[ée]crire|"
    rf"schreib\w*|escrib\w*|scriv\w*|viết)\b|"
    rf"\b(?:a|an)\s+new\s+(?:[\w-]+\s+)?{THINGS}\b|"
    rf"\b(?:make|create|start|add|take|send|set|type)\s+(?:me\s+|\w+\s+)?(?:a|an|another)\s+(?:new\s+)?(?:[\w-]+\s+)?"
    rf"{THINGS}\b|^(?:note|memo|reminder)\s*:|^text\s+\w|\bremind\s+me\s+to\b", re.IGNORECASE)
# writing into something that is already there ("in the open TextEdit document", "at the end of my essay"): no new one
INTO_HIS = re.compile(rf"\b(?:in|into|to|onto|on|at\s+the\s+(?:end|top|bottom|start)\s+of)\s+(?:the\s+open|"
                      rf"the\s+current|the\s+front|this|that|my|our)\s+(?:[\w-]+\s+)?(?:{WINDOW_NOUNS}|essays?|"
                      rf"letters?|stor(?:y|ies)|poems?|notes)\b", re.IGNORECASE)
# 4. the standard kinds of thing, in one place: (what the request is for, the app); writing with nothing to write in
# goes to a new TextEdit document
KINDS = (
    (r"\be-?mails?\b|\bmail\b|\binbox\b", "Mail"),
    (r"\bi?messages?\b|^text\s+\w|\ba\s+text\b", "Messages"),
    (r"\breminders?\b|\bremind\s+me\s+to\b", "Reminders"),
    (r"\bevents?\b|\bcalendar\b|\bmeetings?\b|\bappointments?\b", "Calendar"),
    (r"\bnotes?\b|\bjot\s+down\b", "Notes"),
    (r"\b(?:poem|story|stories|essay|letter|document|doc|memo|draft)s?\b|^(?:write|draft|compose|viết|[ée]cris)\b",
     "TextEdit"),
)
# what is on screen: never one of the standard kinds ("this email", "the email field")
ON_SCREEN = re.compile(r"\b(?:this|that|these|those|here|screen|in\s+front|field|box|form|button|bar|link|menu|tab|"
                       r"page|window|popup|selected|highlighted)\b", re.IGNORECASE)
# 5. a question that needs no window: a question word or a question mark, and nothing of the screen or of his
QUESTION = re.compile(r"^(?:what|what's|whats|who|who's|when|where|where's|why|how|which|tell\s+me|define|convert|"
                      r"translate|remind\s+me\s+(?:what|how|who|why|when|where)|calculate)\b|"
                      r"^(?:is|are|was|were|does|do|did|will|would|should|can|could)\s+(?:i|you|we|they|there|he|"
                      r"she|anyone)\b|^(?:is|was|will|does|did)\s+it\b|\?\s*$", re.IGNORECASE)
SCREEN_WORDS = re.compile(r"\b(?:this(?!\s+(?:year|month|week|weekend|morning|afternoon|evening|time)\b)|that|these|"
                          r"those|here|screen|in\s+front|front|window|tab|page|selected|highlighted|showing|shown|"
                          r"displayed|looking|playing|unread)\b", re.IGNORECASE)
# 5. requests to Wingman itself, pleasantries and answers with nothing waiting: no window
WINGMAN = re.compile(
    r"^(?:help|help\s+me|can\s+you\s+help(?:\s+me)?|what\s+can\s+you\s+do|who\s+are\s+you|are\s+you\s+(?:there|"
    r"listening)|stop\s+listening|start\s+listening|(?:use|switch\s+to)\s+(?:the\s+)?(?:local|cloud|fast|other|"
    r"\w+)\s+model|what\s+model\b.*|how\s+much\s+(?:have\s+you|did\s+you)\s+spen[dt]\b.*|(?:show|open)\s+(?:me\s+)?"
    r"(?:my|your|wingman'?s?)\s+settings|thanks?(?:\s+you)?(?:\s+so\s+much)?|thx|ty|hi|hello|hey|good\s+(?:job|"
    r"morning|night)|great|cool|nice|ok(?:ay)?|got\s+it|never\s*mind|yes|yeah|yep|no|nope|sure|"
    r"(?:try|do\s+(?:it|that|this))\s+(?:it\s+)?again|again|retry|redo|(?:one|once)\s+more(?:\s+time)?|resume|"
    r"continue|keep\s+going|go\s+on|carry\s+on|\W*)\W*$", re.IGNORECASE)
# a genuine follow-up of the previous request: a dummy "it" or a short request is not one
FOLLOW_UP = re.compile(
    r"^(?:(?:and|ok(?:ay)?|so)[,\s]+)?(?:(?:try|do\s+(?:it|that|this))\s+(?:it\s+)?again|again|retry|redo|"
    r"(?:one|once)\s+more(?:\s+time)?|undo\s+(?:that|it|this|the\s+last\b)|now\b|also\b|then\b|instead\b|"
    r"(?:do\s+)?the\s+same\s+(?:thing\s+)?(?:for|with|in|on|to)\b|same\s+(?:for|with|again)\b)|"
    r"\b(?:again|instead)\W*$", re.IGNORECASE)
QUIT = re.compile(r"^(?:quit|close|exit|hide|minimi[sz]e|force\s+quit)\b", re.IGNORECASE)
SOURCE_WORDS = re.compile(r"\b(?:copy|cut|take|grab|move|get)\s+(?:all\s+(?:of\s+)?)?(?:this|that|these|those)\b",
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
    YouTube tab", "the document called Budget", a file name ("notes.txt"; never one it is to save as). The guard lets
    an action land on what he names; the gate still asks."""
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


# --- app names

# app names that are also plain words: a word unless written in an app's place ("open notes", "in Notes")
COMMON = {"notes", "messages", "mail", "music", "photos", "maps", "home", "books", "clock", "preview", "pages",
          "numbers", "stocks", "weather", "shortcuts", "finder", "terminal", "news", "podcasts", "calendar",
          "reminders", "contacts", "tv", "freeform", "keynote", "calculator", "word", "edge", "arc", "opera", "brave",
          "code", "teams", "zoom", "console", "passwords", "phone", "journal", "games", "chess", "dictionary",
          "settings", "signal", "messenger", "photo"}
ALIASES = {"vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "system preferences": "System Settings",
           "settings": "System Settings"}
VENDORS = {"google", "microsoft", "apple", "adobe", "mozilla", "jetbrains"}
SUFFIXES = {"browser", "app", "desktop"}
OPEN_VERB = r"(?:open|launch|lauch|start|run|use|using|abre|abrir|mở|ouvre|ouvrir|öffne|öffnen|apri)"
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
    """A match of an app's name at text[start:end] names the app: in an app's place (after "open", "in", ..., or
    "the X app", or "X:" first), or written as its own name: a word that is not also a plain word in any case, a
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
        return " " in spelling and not single_common  # "google chrome", "system settings" in any case
    first = not before.strip() or re.search(r"[.!?;:]\s*$", before)
    if first and single_common:
        return bool(re.match(r"\s*(?::|,|$|\s+app\b|\s+and\b|\.)", after))
    return True


def _app_hits(text: str, running, installed) -> list[tuple[int, int, str]]:
    """(start, end, app) for every app named in `text`, in the order written, the longest name winning its words;
    for one spelling that fits several apps, the running one, then the shortest name, then alphabetical order."""
    pool = sorted(set(running) | set(installed), key=lambda n: (n not in set(running), len(n), n))
    hits = []
    for name in pool:
        for spelling, exact in _forms(name):
            flags = 0 if exact else re.IGNORECASE
            for m in re.finditer(rf"(?<![\w.@/]){re.escape(spelling)}(?![\w@]|\.\w)", text, flags):
                if spelling and _counts(text, m.start(), m.end(), spelling, exact):
                    hits.append((m.start(), -(m.end() - m.start()), pool.index(name), name, m.end()))
    taken, out = [], []
    for start, _, _, name, end in sorted(hits):
        if any(s < end and start < e for s, e in taken):
            continue  # a longer or better match already holds these words
        taken.append((start, end))
        out.append((start, end, name))
    return out


def _app_text(request: str) -> str:
    """The request as app names are looked for in it: no quotes, no text to type, no e-mail addresses, no file names
    ("Wingman.app" is a file), no web addresses."""
    return URL.sub(" ", FILE_NAME.sub(" ", EMAIL.sub(" ", _pointing_text(request))))


def apps_in(request: str, running, installed=()) -> list[str]:
    """Every app the request names, in the order written."""
    return list(dict.fromkeys(name for _, _, name in _app_hits(_app_text(request), running, installed)))


def app_in(request: str, running, installed=()) -> str:
    """The app the request names: the first written (apps_in), or ""."""
    found = apps_in(request, running, installed)
    return found[0] if found else ""


def app_named(word: str, running, installed=()) -> str:
    """The app whose name `word` is, whole (any of its spellings: "text edit", "Brave", "VS Code"), or ""."""
    app = app_in(f"open {word}", running, installed)
    w = " ".join(word.split()).lower()
    return app if app and any(f.lower() == w for f, _ in _forms(app)) else ""


def close_app(word: str, running, installed=()) -> str:
    """The known app whose name is closest to `word` ("chrom" -> "Google Chrome"), or ""."""
    spellings = {f.lower(): name for name in set(running) | set(installed) for f, _ in _forms(name)}
    near = difflib.get_close_matches(word.lower(), sorted(spellings), n=1, cutoff=0.75)
    return spellings[near[0]] if near else ""


def short_name(app: str) -> str:
    """How an app is said: "Chrome" for "Google Chrome", "Word" for "Microsoft Word"."""
    words = app.split()
    return " ".join(words[1:]) if len(words) > 1 and words[0].lower() in VENDORS else app


def wanted_app(request: str) -> str:
    """The word after "open", "launch"... that names no app it knows ("open Brave" with no Brave): "" for none."""
    text = _app_text(request)
    m = re.search(rf"(?i:(?:^|\b(?:and|then)\s+|[,;]\s*){OPEN_VERB}\s+(?:up\s+)?(?:the\s+|my\s+)?)"
                  rf"((?:[A-Z][\w.-]*|[\w.-]+)(?:\s+[A-Z][\w.-]*){{0,2}})", text)
    if m is None or re.match(rf"\s+{WINDOW_NOUNS}\b", text[m.end():], re.IGNORECASE):
        return ""  # "open my Downloads folder": a folder, not an app
    word = re.sub(r"\s+(?:app|application)$", "", m.group(1), flags=re.IGNORECASE)
    if word.lower() in NOT_A_NAME | CUT_WORDS | {"it", "them", "up", "link"} or re.fullmatch(WINDOW_NOUNS, word, re.I):
        return ""
    return word


def _address(text: str) -> str:
    url = URL.search(text)
    if url is None:
        return ""
    address = url.group(0).rstrip(".,;:!?)")
    if "://" in address:
        return address
    local = address.lower().startswith("localhost") or re.match(r"\d", address)
    return f"{'http' if local else 'https'}://{address}"


# --- the decision

def _destination(text: str, hits: list) -> tuple[str, str]:
    """(destination, source) among the apps named: the destination is the one after in/into/to/with/using, else the
    last named; the source the one after "from" (or "" when none is said)."""
    def after(words: str) -> list:
        return [name for start, _, name in hits if re.search(rf"\b(?:{words})\s+(?:the\s+|my\s+|a\s+new\s+)?$",
                                                             text[:start], re.IGNORECASE)]
    to = after("in|into|to|with|using|onto")
    source = next(iter(after("from")), "")
    dest = to[-1] if to else next((name for _, _, name in reversed(hits) if name != source), source)
    return dest, source


def meant(request: str, running, installed=(), previous: str = "", front_app: str = "") -> Meant:
    """Where the request starts (the module's rules, in order). previous: the request before, passed by the engine
    only within FOLLOW_UP_S of its end and while the same app is in front; front_app: the app in front."""
    text = normalize(request)
    head = _pointing_text(request)
    app_text = _app_text(request)
    hits = _app_hits(app_text, running, installed)
    said = tuple(names(request))
    creates = bool(CREATES.search(head)) and not INTO_HIS.search(head)
    common = dict(names=said, creates=creates)
    rest = app_text
    for start, end, _ in reversed(hits):  # an app name is never a site
        rest = rest[:start] + " " + rest[end:]
    address = _address(FILE_NAME.sub(" ", EMAIL.sub(" ", head)))
    site = SITE.search(rest)
    if previous and FOLLOW_UP.search(text) and not hits and not address and site is None and not said:
        return Meant("again", why="follow-up", **common)
    if WINGMAN.fullmatch(text):  # 5: to Wingman itself
        return Meant("none", why="wingman", **common)
    if hits:  # 1, 3
        dest, source = _destination(app_text, hits)
        if source and source != dest:
            return Meant("app", source, why="source", **common)  # it reads there first; the destination comes later
        if SOURCE_WORDS.search(head) and front_app and front_app.lower() != dest.lower():
            return Meant("front", why="source", **common)  # "copy this into Notes": this is what is in front
        if QUIT.search(head):
            return Meant("app", dest, why="quit", **common)  # its own window: never a new one made first
        if address or site is not None:
            return Meant("url", dest, url=address or SITES[site.group(0).lower()],
                         why="address" if address else "site", **common)
        return Meant("new" if creates else "app", dest, why="making" if creates else "app", **common)
    wanted = wanted_app(request)
    if wanted and not address and site is None:  # 1: "open Flurble", "open chrom"
        return Meant("ask", why="unknown app", wanted=wanted, suggest=close_app(wanted, running, installed), **common)
    if address:  # 2
        return Meant("url", url=address, why="address", **common)
    if site is not None:
        return Meant("url", url=SITES[site.group(0).lower()], why="site", **common)
    if not ON_SCREEN.search(head):  # 4
        kind = next((app for words, app in KINDS if re.search(words, head, re.IGNORECASE)), "")
        if kind and (kind != "TextEdit" or creates):
            return Meant("new" if creates else "app", kind, why="kind", **common)
    if QUESTION.search(head) and not SCREEN_WORDS.search(head):  # 5
        return Meant("none", why="question", **common)
    return Meant("front", why="front", **common)  # 6
