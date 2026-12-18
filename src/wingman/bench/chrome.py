"""Open benchmark pages in the user's Chrome and close exactly those tabs afterwards, nothing else.

`open -na "Google Chrome"` starts a second Chrome process that hands over to the running one and makes Chrome
offer "Restore pages?"; an agent once clicked that bubble. So a running Chrome is told over AppleScript to make a
new window with the URL, which also gives the window and tab ids; `open -a` is only used when Chrome is not
running. Making a window does not bring Chrome to the front, and the harness waits for Chrome in front (a run
from Terminal ended after 10 s with nothing sent), so the script also activates Chrome, as native tasks activate
their app. Closing matched only the active tab of each window before, and a page stayed open for half an hour and
blocked other desktop tests. Now every tab of every window is checked by URL (and the tab opened for the run by
id, in case the page navigated away), only that tab is closed (its window only when it was the window's only
tab), and a count afterwards confirms none is left.

All AppleScript receives its values as arguments (`on run argv`), never spliced into the source.
"""

from __future__ import annotations

import subprocess
from typing import Callable

BUNDLE_ID = "com.google.Chrome"

IS_RUNNING = f'on run argv\nreturn application id "{BUNDLE_ID}" is running\nend run'

OPEN_WINDOW = f"""on run argv
tell application id "{BUNDLE_ID}"
set w to make new window
set URL of active tab of w to item 1 of argv
activate
return (id of w as text) & " " & (id of active tab of w as text)
end tell
end run"""

# argv: mode ("contains" | "starts"), needle, action ("close" | "count"). Returns how many tabs matched.
TABS_MATCHING = f"""on run argv
set matchMode to item 1 of argv
set matchText to item 2 of argv
set matchAction to item 3 of argv
set n to 0
tell application id "{BUNDLE_ID}"
repeat with wid in (get id of every window)
set w to window id (contents of wid)
repeat with tid in (get id of every tab of w)
set u to URL of tab id (contents of tid) of w
if (matchMode is "contains" and u contains matchText) or (matchMode is "starts" and u starts with matchText) then
set n to n + 1
if matchAction is "close" then
if (count of tabs of w) is 1 then
close w
exit repeat
else
close tab id (contents of tid) of w
end if
end if
end if
end repeat
end repeat
end tell
return n
end run"""

# argv: window id, tab id. Closes that tab (its window if it is the only tab); "0" if it is gone already.
CLOSE_TAB_ID = f"""on run argv
tell application id "{BUNDLE_ID}"
try
set w to window id ((item 1 of argv) as integer)
set t to tab id ((item 2 of argv) as integer) of w
if (count of tabs of w) is 1 then
close w
else
close t
end if
return "1"
on error
return "0"
end try
end tell
end run"""


def osascript(script: str, *args: str) -> str:
    out = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=20)
    if out.returncode != 0:
        raise RuntimeError(f"osascript failed: {out.stderr.strip()[:300]}")
    return out.stdout.strip()


def run_command(argv: list[str]) -> None:
    subprocess.run(argv, check=True, capture_output=True, timeout=20)


class ChromePages:
    """Pages opened for the benchmark, keyed by the text that identifies a run in their URL (`run=<id>`)."""

    def __init__(self, osa: Callable[..., str] = osascript, run: Callable[[list[str]], None] = run_command,
                 log: Callable[[str], None] = print):
        self.osa = osa
        self.run = run
        self.log = log
        self.opened: dict[str, tuple[str, str]] = {}  # url -> (window id, tab id)

    def running(self) -> bool:
        try:
            return self.osa(IS_RUNNING).strip().lower() == "true"
        except RuntimeError:
            return False

    def open(self, url: str) -> tuple[str, str] | None:
        """A new window with `url`. Returns (window id, tab id) when Chrome was running, else None."""
        if not self.running():
            self.run(["open", "-a", "Google Chrome", url])
            return None
        window_id, tab_id = self.osa(OPEN_WINDOW, url).split()
        self.opened[url] = (window_id, tab_id)
        return window_id, tab_id

    def count(self, needle: str, mode: str = "contains") -> int:
        return int(self.osa(TABS_MATCHING, mode, needle, "count") or 0)

    def close(self, needle: str) -> int:
        """Close every tab opened for, or showing, a URL containing `needle`; warn if one is left. Returns how many
        were closed."""
        if not self.running():
            return 0
        closed = 0
        for url in [u for u in self.opened if needle in u]:
            closed += int(self.osa(CLOSE_TAB_ID, *self.opened.pop(url)) or 0)
        closed += int(self.osa(TABS_MATCHING, "contains", needle, "close") or 0)
        left = self.count(needle)
        if left:
            self.log(f"⚠️  bench: {left} Chrome tab(s) with {needle!r} are still open after closing")
        return closed

    def sweep(self, origin: str) -> int:
        """Close every tab whose URL starts with `origin` (the task server's own http://127.0.0.1:<port>/)."""
        if not origin.startswith("http://127.0.0.1:") or not self.running():
            return 0
        closed = int(self.osa(TABS_MATCHING, "starts", origin, "close") or 0)
        self.opened = {u: ids for u, ids in self.opened.items() if not u.startswith(origin)}
        left = self.count(origin, "starts")
        if left:
            self.log(f"⚠️  bench: {left} Chrome tab(s) under {origin} are still open after the sweep")
        return closed


def run_marker(run_id: str) -> str:
    """The URL text that identifies one run's page. The harness always puts task= right after run=, so the "&"
    keeps run "abc1" from matching run "abc12"."""
    return f"run={run_id}&"
