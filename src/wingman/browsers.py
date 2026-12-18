"""Opening a web address in one particular browser process, and finding the window that shows it.

`open <url>` lets LaunchServices pick the process. With two Chrome processes running (his own and one started with
its own --user-data-dir for a test) that can be his, and the engine then had to guess which process got the page
(UAT round 1, bug 3). Here a page for a task that already works in a browser is sent to that process only: the
kAEGetURL ("GURL") Apple Event addressed by process id. That is the event LaunchServices itself sends a browser for
`open <url>`, so every Mac browser handles it the way it handles a link from another app (a new tab; no existing tab
is navigated), and because it is addressed by process id it reaches that process and no other, whichever profile
or user-data-dir it runs. macOS asks him once per browser whether Wingman may send it Apple Events (Privacy &
Security ▸ Automation). Afterwards the windows are read through Accessibility to see which one shows the page.
"""

from __future__ import annotations

import re
import struct
import time
from typing import Callable
from urllib.parse import urlsplit

SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:(//|(?=[^0-9]))")  # "https://", "mailto:x"; not "localhost:8080"
SHOWN_TIMEOUT = 8.0  # s: how long a page may take to show in a window (a browser that was not running launches)
SEND_TIMEOUT = 60.0  # s: the first send waits while macOS asks him whether Wingman may send the browser events
EVENT_NOT_PERMITTED = -1743  # errAEEventNotPermitted: he said no (or the app's setting is off)


def with_scheme(url: str) -> str:
    """A web address with its scheme: "humanbenchmark.com/reaction" -> "https://humanbenchmark.com/reaction" (`open`
    takes a bare one for a file path and fails)."""
    url = url.strip()
    return url if SCHEME.match(url) else f"https://{url.lstrip('/')}"


def is_web(url: str) -> bool:
    return urlsplit(url).scheme in ("http", "https")


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


def same_page(shown: str, wanted: str) -> bool:
    """Whether a window's address is the page asked for: the same site (www. aside, a subdomain either way: a site
    that sends you on to m. or login. still counts), any scheme, path and query (a redirect may change those)."""
    a, b = _host(shown), _host(wanted)
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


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
        from AppKit import NSURL, NSBundle, NSRunningApplication, NSWorkspace

        target = NSURL.URLWithString_(url)
        app_url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(target) if target is not None else None
        bundle = NSBundle.bundleWithURL_(app_url).bundleIdentifier() if app_url is not None else None
        if not bundle:
            return []
        return sorted(int(a.processIdentifier()) for a in
                      NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle) if not a.isTerminated())

    def send(self, pid: int, url: str) -> None:
        """Hand `url` to this process only (kAEGetURL addressed by process id). Raises with the reason in words."""
        from Foundation import NSAppleEventDescriptor

        target = NSAppleEventDescriptor.descriptorWithProcessIdentifier_(pid)
        event = NSAppleEventDescriptor.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(
            _code("GURL"), _code("GURL"), target, -1, 0)  # kAutoGenerateReturnID, kAnyTransactionID
        event.setParamDescriptor_forKeyword_(NSAppleEventDescriptor.descriptorWithString_(url), _code("----"))
        # kAEWaitReply | kAECanInteract: a first send may show macOS's "allow Wingman to control ..." question
        _, error = event.sendEventWithOptions_timeout_error_(0x3 | 0x20, SEND_TIMEOUT, None)
        if error is not None:
            if error.code() == EVENT_NOT_PERMITTED:
                raise PermissionError("macOS does not allow Wingman to send this browser a web address (System "
                                      "Settings ▸ Privacy & Security ▸ Automation)")
            raise RuntimeError(f"the browser did not take the address: {error.localizedDescription()}")

    def open(self, url: str, background: bool) -> None:
        """Open `url` the usual way, in whichever process macOS picks (`open`)."""
        import subprocess

        subprocess.run(["open", *(["-g"] if background else []), url], check=True, capture_output=True)

    def shown(self, pid: int, budget_s: float = 0.6) -> list[tuple[str, str]]:
        """(window title, page address) of each of the process's windows: the address its front tab shows."""
        from wingman.perception import _app_element, _ax, _timed, _url_of

        deadline = time.monotonic() + budget_s
        out = []
        for window in list(_ax(_app_element(pid), "AXWindows") or []):
            title = str(_ax(_timed(window), "AXTitle") or "")
            queue, seen, area = [(window, 0)], 0, None
            while area is None and queue and seen < 150 and time.monotonic() < deadline:
                el, depth = queue.pop(0)  # the web area sits a few levels below the window
                seen += 1
                if _ax(_timed(el), "AXRole") == "AXWebArea":
                    area = el
                elif depth < 8:
                    queue.extend((c, depth + 1) for c in _ax(el, "AXChildren") or [])
            out.append((title, _url_of(area) if area is not None else ""))
        return out


def open_in(browsers, url: str, pid: int | None, background: bool, clock: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep, timeout: float = SHOWN_TIMEOUT) -> tuple[int, str, str]:
    """Open `url` and find where it went: (process, window title, how it was opened). With `pid` a browser (the task's
    working browser), it goes to that process only, in a new tab. Otherwise it opens as `open` does, and the process
    whose window now shows it (one that did not before, or one just launched) is the one found. Raises when no
    window shows it in time: nothing is guessed."""
    url = with_scheme(url)
    sent = pid is not None and is_web(url) and browsers.is_browser(pid)
    candidates = (lambda: [pid]) if sent else (lambda: browsers.handlers(url))
    before = {p: {t for t, u in browsers.shown(p) if same_page(u, url)} for p in candidates()}
    if sent:
        how = "sent to that browser process"
        browsers.send(pid, url)
    else:
        how = "opened"
        browsers.open(url, background)
    deadline = clock() + timeout
    while True:
        late = clock() >= deadline
        for p in candidates():
            for title, shown in browsers.shown(p):
                # a window that showed the page before counts only when it is the process the page was sent to
                if same_page(shown, url) and (p not in before or title not in before[p] or (late and sent)):
                    return p, title, how
        if late:
            raise RuntimeError(f"{how} {url}, but no browser window showed it within {timeout:.0f}s")
        sleep(0.2)
