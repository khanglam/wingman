"""Opening a web address in one particular browser process, and finding the window that shows it.

`open <url>` lets LaunchServices pick the process. With two Chrome processes running (his own and one started with
its own --user-data-dir for a test) that can be his, and the engine then had to guess which process got the page
(UAT round 1, bug 3). Here a page for a task that already works in a browser is sent to that process only: the
kAEGetURL ("GURL") Apple Event addressed by process id. That is the event LaunchServices itself sends a browser for
`open <url>`, so every Mac browser handles it the way it handles a link from another app (a new tab; no existing tab
is navigated), and because it is addressed by process id it reaches that process and no other, whichever profile
or user-data-dir it runs. macOS asks him once per browser whether Wingman may send it Apple Events (Privacy &
Security ▸ Automation). That question is never raised during a task: permission is checked first without asking,
and if it is not given yet the action says what to allow and how (`wingman doctor --ask-automation`). The event is
sent with a short timeout and no interaction, and a stop ends the wait. Afterwards the windows are read through
Accessibility to see which one shows the page; an event that arrived late, after the action gave up, is found on
the next try for the same page instead of being sent again.

The engine works only in a tab or window that the action itself made: one whose window number was not there before
(a new window), or a window whose tab count went up and whose front tab is another element than before (a new tab
in front). A window that already showed the same site, his own, is never taken for the new one.
"""

from __future__ import annotations

import re
import struct
import time
from typing import Callable, NamedTuple
from urllib.parse import urlsplit

SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:(//|(?=[^0-9]))")  # "https://", "mailto:x"; not "localhost:8080"
SHOWN_TIMEOUT = 8.0  # s: how long a page may take to show in a window (a browser that was not running launches)
SEND_TIMEOUT = 2.0  # s: how long a send waits for the browser to take the event (it never shows a question)
EVENT_NOT_PERMITTED = -1743  # errAEEventNotPermitted: he said no (or the app's setting is off)
CONSENT_NEEDED = -1744  # errAEEventWouldRequireUserConsent: macOS has not asked him yet
AE_TIMEOUT = -1712  # errAETimeout: no reply in time; the event may still arrive (the windows tell)
ASK_HOW = "run `wingman doctor --ask-automation` while you are at the Mac and click OK"


# Pages inside a browser: only the browser itself opens them, `open` cannot (they go to the task's browser).
BROWSER_PAGES = {"about", "chrome", "chrome-extension", "edge", "brave", "vivaldi", "opera", "arc", "view-source"}


def with_scheme(url: str) -> str:
    """A web address with its scheme: "humanbenchmark.com/reaction" -> "https://humanbenchmark.com/reaction" (`open`
    takes a bare one for a file path and fails). This Mac, a private network address, a .local name, and a host with
    a port and no dot (a dev server: "localhost:3000", "devbox:8080") get http://, which is what they serve. A bare
    word that is none of these is not an address: ValueError."""
    url = url.strip()
    if SCHEME.match(url):
        return url
    bare = url.lstrip("/")
    authority = re.split(r"[/?#]", bare, maxsplit=1)[0].rpartition("@")[2]
    host, port = authority, ""
    if authority.startswith("["):  # [::1]:8080
        host, _, rest = authority[1:].partition("]")
        port = rest.removeprefix(":")
    elif authority.count(":") == 1:
        host, port = authority.split(":")
    host = host.lower().rstrip(".")
    if _private(host) or (port and "." not in host):
        return f"http://{bare}"
    if "." not in host:
        raise ValueError(f"{url!r} is not a web address: it has no domain (such as example.com) and is not this Mac")
    return f"https://{bare}"


def _private(host: str) -> bool:
    """This Mac or a private network: localhost, a .local or .localhost name, a loopback, private or link-local IP."""
    import ipaddress

    if host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def is_browser_page(url: str) -> bool:
    return urlsplit(url).scheme.lower() in BROWSER_PAGES


# Addresses for other apps that open them, taken only when his request names that very address or file.
HIS_ADDRESSES = {"mailto", "tel", "facetime", "facetime-audio", "sms", "file"}
# A file that runs something when it is opened: never opened from an address, whatever the request says.
RUNS = {".app", ".command", ".sh", ".bash", ".zsh", ".csh", ".tool", ".scpt", ".scptd", ".applescript", ".workflow",
        ".action", ".shortcut", ".terminal", ".py", ".rb", ".pl", ".php", ".js", ".jar", ".pkg", ".mpkg", ".dmg",
        ".prefpane", ".saver", ".bundle", ".plugin", ".kext", ".osax", ".exe", ".bat", ".url", ".webloc",
        ".inetloc", ".fileloc"}


def check_address(url: str, request: str | None) -> None:
    """Refuse, in one plain line (RuntimeError), an address Wingman must not open: only http, https and about:blank
    always (never the browser's own pages: chrome://settings, about:config, edge://, arc://, an extension's);
    mailto:, tel:, facetime:, sms: and file: only when `request` (what he asked) contains that address or path; never
    a file: that is an app, a script, an installer or another program; no other scheme (an app's own, shortcuts:,
    x-apple-...) at all."""
    from urllib.parse import unquote

    scheme = urlsplit(url).scheme.lower()
    if scheme in ("http", "https") or url.strip().lower() == "about:blank":
        return
    if scheme in BROWSER_PAGES or scheme.endswith("-extension"):
        raise RuntimeError(f"I do not open {url}: it is one of the browser's own pages (settings, history, "
                           "extensions), which hold your things; I open web pages (http and https) and about:blank")
    asked = " ".join(unquote(str(request or "")).split()).lower()
    if scheme == "file":
        import os

        path = unquote(urlsplit(url).path)
        parts = [x.lower() for x in path.rstrip("/").split("/") if x]
        if any(os.path.splitext(x)[1] in RUNS for x in parts) or (
                os.path.isfile(path) and os.access(path, os.X_OK)):
            raise RuntimeError(f"I do not open {path}: it is a program, a script or an installer, and opening it would "
                               "run it")
        if not path.strip("/") or path.rstrip("/").lower() not in asked:
            raise RuntimeError(f"I do not open the file {path or url}: you did not name that file in your request")
        return
    if scheme in HIS_ADDRESSES:
        rest = unquote(url.split(":", 1)[1]).lstrip("/").split("?")[0].strip().lower()
        digits = "".join(c for c in rest if c.isdigit())
        said = ["".join(c for c in run if c.isdigit()) for run in re.findall(r"\+?[\d][\d\s().-]*\d", asked)]
        # a number as he wrote it, give or take spacing, dashes and a country code in front of seven digits or more
        number = scheme != "mailto" and "@" not in rest and len(digits) >= 3 and any(
            d == digits or (min(len(d), len(digits)) >= 7 and (d.endswith(digits) or digits.endswith(d)))
            for d in said)
        named = bool(rest) and (rest in asked or number)
        if not named:
            raise RuntimeError(f"I do not open {url}: that address is not in your request")
        return
    raise RuntimeError(f"I do not open {scheme}: addresses: they make another app do something; I open web pages "
                       "(http and https), and mail, phone or file addresses you named")


def is_web(url: str) -> bool:
    return urlsplit(url).scheme in ("http", "https")


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


# Suffixes under which anyone gets a site of their own (alice.github.io and bob.github.io are not one site), and
# second-level suffixes of country domains (bbc.co.uk and shop.co.uk are not one site). A small built-in list of the
# well-known ones; a host under a country domain whose second level is short and not listed is compared exactly.
SHARED_SUFFIXES = frozenset("""
github.io gitlab.io githubusercontent.com herokuapp.com vercel.app netlify.app pages.dev workers.dev web.app
firebaseapp.com appspot.com blogspot.com wordpress.com tumblr.com substack.com medium.com azurewebsites.net
cloudfront.net s3.amazonaws.com amazonaws.com cloudapp.net glitch.me repl.co replit.app onrender.com fly.dev
ngrok.io ngrok-free.app ngrok.app trycloudflare.com surge.sh neocities.org itch.io carrd.co wixsite.com
squarespace.com webflow.io bitbucket.io readthedocs.io notion.site
co.uk org.uk ac.uk gov.uk me.uk ltd.uk plc.uk net.uk com.au net.au org.au edu.au gov.au co.nz org.nz co.jp ne.jp
or.jp ac.jp go.jp co.kr or.kr com.br net.br org.br com.cn net.cn org.cn com.mx com.ar com.tr com.tw com.hk com.sg
com.my co.in net.in org.in co.za co.il com.ua com.pl co.id com.vn com.ph com.pk com.eg com.sa com.co com.pe
""".split())


def site_of(url: str) -> str:
    """The site an address belongs to: its registrable domain ("mail.google.com" -> "google.com"; under a shared
    suffix one label more: "alice.github.io", "bbc.co.uk"), or the exact host when that cannot be told (an IP
    address, a name with no dot, an unlisted second level under a country domain)."""
    import ipaddress

    host = _host(url)
    try:
        ipaddress.ip_address(host.strip("[]"))
        return host
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2:
        return host
    for n in (3, 2):  # the longest listed suffix wins
        if len(labels) > n - 1 and ".".join(labels[-n:]) in SHARED_SUFFIXES:
            return ".".join(labels[-n - 1:]) if len(labels) > n else host
    if len(labels) > 2 and len(labels[-1]) == 2 and len(labels[-2]) <= 3:
        return host  # maybe a country's second level not listed above: only the exact host is surely one site
    return ".".join(labels[-2:])


def same_page(shown: str, wanted: str) -> bool:
    """Whether a window's address is the page asked for: the same site (www. aside, a subdomain either way: a site
    that sends you on to m. or login. still counts; alice.github.io is not bob.github.io), any scheme, path and query
    (a redirect may change those)."""
    a, b = _host(shown), _host(wanted)
    return bool(a and b) and (a == b or site_of(shown) == site_of(wanted))


class Win(NamedTuple):
    """One window of a browser process as Accessibility shows it."""

    number: int | None  # its window number (CGWindowID); None when it cannot be read
    title: str
    address: str        # the address its front tab shows ("" if none was read)
    tabs: int           # its tabs (1 when it has no tab strip)
    tab: object = None  # the front tab's element (compared with ==), None when it cannot be read


def new_windows(before: list[Win] | None, now: list[Win], url: str = "") -> tuple[list[Win], bool]:
    """(the windows in `now` that are new or show a new tab in front since `before`, whether some window could not be
    told apart). before None: the process was not running before. Its windows may be his restored session, so only
    one window with one tab, showing the site of `url`, counts as made by the action."""
    if before is None:
        if len(now) == 1 and now[0].tabs == 1 and now[0].number is not None and same_page(now[0].address, url):
            return [now[0]], False
        return [], bool(now)
    old = {w.number: w for w in before if w.number is not None}
    out, unclear = [], False
    for w in now:
        if w.number is None:
            unclear = True  # cannot tell whether it is new
            continue
        b = old.get(w.number)
        if b is None or (w.tabs > b.tabs and w.tab is not None and w.tab != b.tab):
            out.append(w)
    return out, unclear


# Loading a page in one window, matched by its bounds (argv: left, top, right, bottom, url, "front" | "tab"). "1" when
# exactly one window has those bounds and the page was set in it, "0" otherwise. Values come only as arguments.
_LOAD = """on run argv
set b to {}
repeat with i from 1 to 4
set end of b to (item i of argv) as integer
end repeat
set u to item 5 of argv
tell application id "BUNDLE"
set hits to {}
repeat with w in (get every window)
set wb to bounds of w
set same to true
repeat with i from 1 to 4
set d to (item i of wb) - (item i of b)
if d > 2 or d < -2 then set same to false
end repeat
if same then set end of hits to contents of w
end repeat
if (count of hits) is not 1 then return "0"
set w to item 1 of hits
if item 6 of argv is "tab" then
TAB
else
FRONT
end if
end tell
return "1"
end run"""
_CHROMIUM_LOAD = _LOAD.replace("TAB", "make new tab at end of tabs of w with properties {URL:u}").replace(
    "FRONT", "set URL of active tab of w to u")
_SAFARI_LOAD = _LOAD.replace("TAB", "set t to make new tab at end of tabs of w with properties {URL:u}\n"
                             "set current tab of w to t").replace("FRONT", "set URL of current tab of w to u")
_CHROMIUM_SCRIPTED = ("com.google.Chrome", "com.google.Chrome.canary", "org.chromium.Chromium", "com.brave.Browser",
                      "com.microsoft.edgemac", "com.vivaldi.Vivaldi")
LOAD_IN_WINDOW = {**{b: _CHROMIUM_LOAD for b in _CHROMIUM_SCRIPTED}, "com.apple.Safari": _SAFARI_LOAD}


def _code(s: str) -> int:
    return struct.unpack(">I", s.encode())[0]


class MacBrowsers:
    """The Mac side: which process is a browser, which processes would get a page, sending one, and reading the
    addresses its windows show. Tests use a fake with the same methods."""

    def is_browser(self, pid: int) -> bool:
        """The app in this process opens web pages (it is one of the apps macOS offers for an https address)."""
        from AppKit import NSURL, NSRunningApplication, NSWorkspace

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None or app.bundleURL() is None:
            return False
        mine = app.bundleURL().path()
        handlers = NSWorkspace.sharedWorkspace().URLsForApplicationsToOpenURL_(NSURL.URLWithString_("https://a.b"))
        return any(h.path() == mine for h in handlers or [])

    def handlers(self, url: str) -> list[int]:
        """The running processes of the app macOS opens `url` with (the default browser), oldest first."""
        from AppKit import NSURL, NSBundle, NSWorkspace

        from wingman.perception import pids_of_bundle

        target = NSURL.URLWithString_(url)
        app_url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(target) if target is not None else None
        bundle = NSBundle.bundleWithURL_(app_url).bundleIdentifier() if app_url is not None else None
        # the same process listing as perception's, current from any thread
        return pids_of_bundle(str(bundle)) if bundle else []

    def permission(self, pid: int, ask: bool = False) -> str:
        """May Wingman send this process a web address: "allowed", "not allowed", "not asked" or "unknown". Asks him
        (macOS's own question) only with ask=True, which only `wingman doctor --ask-automation` uses."""
        import ctypes

        class AEDesc(ctypes.Structure):
            _fields_ = [("descriptorType", ctypes.c_uint32), ("dataHandle", ctypes.c_void_p)]

        lib = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
        lib.AECreateDesc.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_long, ctypes.POINTER(AEDesc)]
        lib.AECreateDesc.restype = ctypes.c_int16
        lib.AEDisposeDesc.argtypes = [ctypes.POINTER(AEDesc)]
        determine = lib.AEDeterminePermissionToAutomateTarget
        determine.argtypes = [ctypes.POINTER(AEDesc), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_ubyte]
        determine.restype = ctypes.c_int32
        desc, target = AEDesc(), ctypes.c_int32(pid)
        if lib.AECreateDesc(_code("kpid"), ctypes.byref(target), 4, ctypes.byref(desc)) != 0:  # typeKernelProcessID
            return "unknown"
        try:
            status = determine(ctypes.byref(desc), _code("GURL"), _code("GURL"), 1 if ask else 0)
        finally:
            lib.AEDisposeDesc(ctypes.byref(desc))
        return {0: "allowed", EVENT_NOT_PERMITTED: "not allowed", CONSENT_NEEDED: "not asked"}.get(status, "unknown")

    def send(self, pid: int, url: str) -> None:
        """Hand `url` to this process only (kAEGetURL addressed by process id), waiting at most SEND_TIMEOUT and never
        letting macOS show a question. Raises with the reason in words; no reply in time is not an error (the windows
        tell whether it arrived)."""
        from Foundation import NSAppleEventDescriptor

        target = NSAppleEventDescriptor.descriptorWithProcessIdentifier_(pid)
        event = NSAppleEventDescriptor.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(
            _code("GURL"), _code("GURL"), target, -1, 0)  # kAutoGenerateReturnID, kAnyTransactionID
        event.setParamDescriptor_forKeyword_(NSAppleEventDescriptor.descriptorWithString_(url), _code("----"))
        _, error = event.sendEventWithOptions_timeout_error_(0x3 | 0x10, SEND_TIMEOUT, None)  # WaitReply, NeverInteract
        if error is None or error.code() == AE_TIMEOUT:
            return
        if error.code() in (EVENT_NOT_PERMITTED, CONSENT_NEEDED):
            raise PermissionError("macOS does not let Wingman send this browser a web address: " + (
                ASK_HOW if error.code() == CONSENT_NEEDED else
                "turn it on in System Settings ▸ Privacy & Security ▸ Automation"))
        raise RuntimeError(f"the browser did not take the address: {error.localizedDescription()}")

    def load_in(self, pid: int, number: int, url: str, new_tab: bool) -> bool:
        """Load `url` in the task's own window `number` (a CGWindowID) of this browser process, never another window:
        its front tab goes to `url`, or (new_tab) a new tab at the end of that window does. Chrome-family browsers and
        Safari only, through their scripting (`tell application id`), which names an app, not a process, so only
        when this process is the app's only one running. The scripting's window ids are not window numbers, so the
        window is matched by its frame: the window number's bounds as Quartz reads them, and exactly one of the app's
        scripting windows with those bounds (within 2 points). False, with nothing loaded, when any of that cannot be
        proved (another browser, a second process of the app, no frame, no window or two with that frame, an error):
        the caller then sends the page as before."""
        import subprocess

        import Quartz
        from AppKit import NSRunningApplication

        from wingman.perception import pids_of_bundle

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        bundle = str(app.bundleIdentifier() or "") if app is not None else ""
        script = LOAD_IN_WINDOW.get(bundle)
        if script is None or pids_of_bundle(bundle) != [pid]:
            return False
        infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, number) or []
        info = next((i for i in infos if int(i.get("kCGWindowNumber") or 0) == number
                     and i.get("kCGWindowOwnerPID") == pid), None)
        b = (info or {}).get("kCGWindowBounds") or {}
        if not b.get("Width") or not b.get("Height"):
            return False
        x, y = round(b["X"]), round(b["Y"])
        bounds = [str(v) for v in (x, y, x + round(b["Width"]), y + round(b["Height"]))]
        try:
            out = subprocess.run(["osascript", "-e", script.replace("BUNDLE", bundle), *bounds, url,
                                  "tab" if new_tab else "front"], capture_output=True, text=True,
                                 timeout=SEND_TIMEOUT * 2)
        except subprocess.TimeoutExpired:
            return True  # it may still have loaded there: not sent again (the windows tell, as for a late send)
        return out.returncode == 0 and out.stdout.strip() == "1"

    def open(self, url: str, background: bool) -> None:
        """Open `url` the usual way, in whichever process macOS picks (`open`)."""
        import subprocess

        subprocess.run(["open", *(["-g"] if background else []), url], check=True, capture_output=True)

    def shown(self, pid: int, budget_s: float = 0.6) -> list[Win]:
        """Each of the process's windows: its number, title, the address its front tab shows, its tabs and its front
        tab (the tab strip's selected tab; without a strip, the window's one page)."""
        from wingman.perception import _app_element, _ax, _timed, _url_of, window_number

        deadline = time.monotonic() + budget_s
        out = []
        for window in list(_ax(_app_element(pid), "AXWindows") or []):
            title = str(_ax(_timed(window), "AXTitle") or "")
            queue, seen, area, strip = [(window, 0)], 0, None, None
            while (area is None or strip is None) and queue and seen < 300 and time.monotonic() < deadline:
                el, depth = queue.pop(0)  # the tab strip and the web area sit a few levels below the window
                seen += 1
                role = _ax(_timed(el), "AXRole")
                if role == "AXWebArea" and area is None:
                    area = el
                elif role == "AXTabGroup" and strip is None:
                    strip = el
                elif depth < 8:
                    queue.extend((c, depth + 1) for c in _ax(el, "AXChildren") or [])
            tabs, front = 1, area
            if strip is not None:
                kids = [c for c in _ax(strip, "AXChildren") or [] if _ax(c, "AXRole") == "AXRadioButton"]
                tabs = max(len(kids), 1)
                front = next((c for c in kids if _ax(c, "AXValue") in (1, True)), None)
            out.append(Win(window_number(window), title, _url_of(area) if area is not None else "", tabs, front))
        return out


def open_in(browsers, url: str, pid: int | None, background: bool, clock: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep, timeout: float = SHOWN_TIMEOUT,
            stopped: Callable[[], bool] = lambda: False, late: dict | None = None,
            his_input: Callable[[float], bool | None] | None = None, request: str | None = None,
            own: Callable[[], set] | None = None) -> tuple[int | None, Win | None, str]:
    """Open `url` and find where it went: (process, the new window or the window with the new tab, how it was
    opened). With `pid` a browser (the task's working browser), a web page goes to that process only, in a new tab;
    when the task made one window of its own there (`own()`), into that window (browsers.load_in: its blank front tab,
    or a new tab of it), never wherever the browser puts a link, which is the window he used last.
    Otherwise it opens as `open` does, in the app macOS opens it with. Success is a tab or window that this action
    made (new_windows), whatever address it ends up on (a site may send you on: gmail.com to mail.google.com); its
    address is recorded as seen. A web page that no new tab or window shows in time raises: nothing is guessed, and a
    tab that was there before is never used. An address for another app (mailto:) that shows no new window is
    reported as handed to that app: (None, None, how). `stopped()`: a stop ends the wait at once. `late`: the
    caller's record of pages sent that showed no new tab in time ({(pid, url): (the windows when it gave up, when)});
    a tab of that site that has appeared since is used instead of sending it again, and one that gave up is recorded
    there. `his_input(since)`: whether he used the keyboard or mouse since then (clock time), None when that cannot
    be known. `request`: what he asked, for check_address (an address that is not a web page must be in it).

    He may press cmd+t or cmd+n in his own browser window while it waits, so before the deadline only a new tab or
    window showing the page's site is taken. At the deadline a new tab showing another site (a redirect: gmail.com
    to mail.google.com) or no readable address yet is taken only when it is the one new tab or window and he did not
    use the keyboard or mouse meanwhile; when that cannot be known it fails with one plain line."""
    url = with_scheme(url)
    check_address(url, request)
    web, inside = is_web(url), is_browser_page(url)
    sent = pid is not None and (web or inside) and browsers.is_browser(pid)
    if inside and not sent:
        raise RuntimeError(f"{url} is a page inside a browser: it opens only in the task's browser, and this task is "
                           "not working in one")
    candidates = (lambda: [pid]) if sent else (lambda: browsers.handlers(url))
    late = {} if late is None else late
    if sent and (pid, url) in late:  # sent before and given up on: did it arrive after all?
        gave_up, at = late[(pid, url)]
        # new since it gave up (a window he opened before then is not it), of the page's site (not a tab another page
        # of the task opened since), and not while he was using the keyboard or mouse (his cmd+t, then the site)
        arrived, _ = new_windows(gave_up, browsers.shown(pid), url)
        arrived = [w for w in arrived if same_page(w.address, url)]
        if arrived and not (his_input is not None and his_input(at)):
            del late[(pid, url)]
            return pid, arrived[0], "it had opened after the last try"
    before = {p: browsers.shown(p) for p in candidates()}
    if sent:
        how = "sent to that browser process"
        allowed = browsers.permission(pid)
        if allowed in ("not asked", "not allowed"):  # never a question from macOS in the middle of a task
            raise PermissionError(f"macOS does not let Wingman open pages in {_app_words([pid])} yet: " + (
                ASK_HOW if allowed == "not asked" else
                "turn it on in System Settings ▸ Privacy & Security ▸ Automation"))
        target = _own_window(before.get(pid) or [], own)
        loaded: list[bool] = []
        if target is not None:  # in the task's own window, never wherever the browser puts a link (his window)
            new_tab = is_web(target.address)  # its front tab shows a page of the task: kept, the page gets a tab
            _until_stopped(lambda: loaded.append(browsers.load_in(pid, target.number, url, new_tab)), stopped)
        if loaded and loaded[0]:
            how = "loaded in the task's own window"
        elif not stopped():
            _until_stopped(lambda: browsers.send(pid, url), stopped)
    else:
        how = "opened"
        browsers.open(url, background)
    since = clock()
    deadline = since + timeout

    def shows(address: str) -> bool:  # a web page: its site; a page inside the browser: that page
        return same_page(address, url) if web else address.rstrip("/").lower() == url.rstrip("/").lower()

    def give_up() -> None:  # it may still arrive: the next try for it looks first, at what is new from now on
        if sent:
            late[(pid, url)] = (browsers.shown(pid), clock())

    while True:
        if stopped():
            give_up()
            raise RuntimeError(f"stopped before a new tab or window showed {url}")
        over = clock() >= deadline
        found, unclear = [], False
        for p in candidates():
            new, unsure = new_windows(before.get(p), browsers.shown(p), url)
            found += [(p, w) for w in new]
            unclear = unclear or unsure
        same = next(((p, w) for p, w in found if shows(w.address)), None)
        if same is not None:
            return same[0], same[1], how
        if own is not None:  # the page loaded in a window the task made itself (a browser reuses its empty new-tab
            mine = own()     # page instead of adding a tab): that window shows it
            there = next(((p, w) for p in candidates() for w in browsers.shown(p)
                          if w.number in mine and shows(w.address)), None)
            if there is not None:
                return there[0], there[1], how
        if found and not (web or inside):  # another app's window (mailto: in Mail): no site to compare
            return found[0][0], found[0][1], how
        if over and found:
            if len(found) == 1 and not unclear and his_input is not None and his_input(since) is False:
                return found[0][0], found[0][1], how  # the one new tab, a redirect or still loading
            give_up()
            other = _host(found[0][1].address)
            raise RuntimeError(f"{how} {url}, but " + (
                f"{len(found)} new tabs or windows appeared and none shows it" if len(found) > 1 else
                f"the new tab shows {other or 'no address yet'}" + (
                    ", and you used the keyboard or mouse meanwhile" if his_input is not None and his_input(since)
                    else ", and I cannot tell whether you opened it")) + ", so I am not working in it")
        if over:
            give_up()
            if not (web or inside) and not found:
                return None, None, f"handed {url} to {_app_words(candidates())}; no new window of it was seen"
            if unclear:  # one plain line; the task stays where it was
                raise RuntimeError(f"{how} {url} in {_app_words(candidates())}, but I could not tell which of its "
                                   "tabs or windows is new, so I am not working in any of them")
            raise RuntimeError(f"{how} {url}, but no new tab or window showed it within {timeout:.0f}s"
                               + ("; if it shows later, asking for it again uses that tab" if sent else ""))
        sleep(0.2)


def _own_window(windows: list[Win], own: Callable[[], set] | None) -> Win | None:
    """The one window of the process that the task made itself; None when it made none there or several (which one
    it works in is not told here)."""
    mine = own() if own is not None else set()
    made = [w for w in windows if w.number is not None and w.number in mine]
    return made[0] if len(made) == 1 else None


def _until_stopped(call: Callable[[], None], stopped: Callable[[], bool]) -> None:
    """Run `call` on a thread of its own and wait for it in slices, leaving at once on a stop (the call ends on its
    own within SEND_TIMEOUT). Its error is raised here."""
    import threading

    box: dict = {}

    def run() -> None:
        try:
            call()
        except BaseException as e:  # noqa: BLE001 - handed to the caller
            box["error"] = e

    worker = threading.Thread(target=run, name="wingman-send-url", daemon=True)
    worker.start()
    while worker.is_alive():
        if stopped():
            return  # the wait for the new tab sees the stop next
        worker.join(0.05)
    if "error" in box:
        raise box["error"]


def _app_words(pids: list[int]) -> str:
    from wingman.perception import app_name_for

    name = next((n for n in (app_name_for(p) for p in pids) if n), "")
    return name or "the app macOS opens it with"
