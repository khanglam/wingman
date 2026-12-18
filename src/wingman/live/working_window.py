"""The task's working window: the one window of the target app a task works in, pinned by its window number once the
task has settled where it works (place.py: the window he points at or names, else a place of its own), and pinned
again only by the rules there (docs/working-window.md).

- Both brains read and capture that window by number (PinnedObserver, Engine._grab_window, WindowFrames), never
  "whichever window of the app is focused". Nothing of the target app is read while no window is settled
  (withheld). Closed, minimised or unreadable, the task says so and asks; it never moves to a window of his on its
  own. A window that appears after the task's own action (a dialog, a sheet, a compose window) is the task's: while
  it is key it is the working window, and when it closes the task goes back to the window it came from.
- The guard on his pages works by identity: every window of the app that was there before the task (by number)
  and was not adopted, and the tabs that were in the working window at its first read (by Accessibility element,
  and position where none), except what his request names. On every read of a browser's working window, one of his
  tabs in front is not read: the task says so and goes back to its own tab.
- One function (Engine.picture_for) makes every picture that may go to a model that leaves the Mac: only the working
  window, its password fields masked from a read of that same window taken with the capture, nothing while he is
  typing or any process holds secure input. Whether a picture leaves is decided by where the receiving model runs.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from PIL import Image

from wingman.actions import POINTER_KINDS, Action
from wingman.live.yours import NO_KEY_WINDOW
from wingman.perception import TEXT_INPUT_ROLES, Element, Geometry, Observation as Read

TAB_ROLES = {"AXRadioButton", "AXTab", "AXTabButton"}  # a browser's tabs (outside the page)
KEY_KINDS = {"key", "type", "key_down", "key_up", "hold"}
NEW_PLACE_KEYS = {"cmd+n"}  # a new window: how a task makes a place of its own (place.py, R3), browsers too
HIS_TAB = "(one of your tabs)"  # what a read shows of a tab of his that the request does not name
UNSURE_WINDOW = ("A window opened that I can't be sure is mine — to have me work in it, click it, then say "
                 "“use it”.")
# keys that switch tabs: a browser's next / previous tab and tab by number
TAB_SWITCH_KEYS = re.compile(r"(?:ctrl\+(?:shift\+)?tab|cmd\+[1-9]|cmd\+opt\+(?:left|right)|opt\+cmd\+(?:left|right)|"
                             r"cmd\+shift\+[\[\]]|shift\+cmd\+[\[\]]|cmd\+[{}]|ctrl\+(?:pageup|pagedown))")


@dataclass(frozen=True)
class Tab:
    """One tab of a browser window: its Accessibility element (compared by identity), whether it is selected, its
    title (for matching what he names, never kept or sent) and its box."""

    ref: object
    selected: bool
    title: str = ""
    box: tuple = (0, 0, 0, 0)


@dataclass(frozen=True)
class WindowInfo:
    """One normal window of an app, as Quartz lists it."""

    number: int
    title: str          # Quartz's name ("Page" for Accessibility's "Page - Google Chrome"); "" when not given
    box: tuple          # (x, y, w, h) in screen points
    on_screen: bool     # False: minimised, hidden, or on another Space


class MacDesktop:
    """The real windows: listed by Quartz, the focused one told through Accessibility, captured by number."""

    def windows(self, pid: int) -> list[WindowInfo]:
        import Quartz

        infos = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
        out = []
        for info in infos or []:
            if info.get("kCGWindowOwnerPID") != pid or info.get("kCGWindowLayer") != 0:
                continue
            b = info.get("kCGWindowBounds") or {}
            if b.get("Width", 0) < 50 or b.get("Height", 0) < 50:
                continue
            out.append(WindowInfo(int(info["kCGWindowNumber"]), str(info.get("kCGWindowName") or ""),
                                  (b["X"], b["Y"], b["Width"], b["Height"]), bool(info.get("kCGWindowIsOnscreen"))))
        return out

    def apps_in_front(self) -> list[int]:
        """The processes with a normal window on screen, frontmost window first (Quartz lists front to back)."""
        import Quartz

        infos = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
        pids = [int(i["kCGWindowOwnerPID"]) for i in infos or [] if i.get("kCGWindowLayer") == 0]
        return list(dict.fromkeys(pids))

    def focused(self, pid: int) -> int | None:
        from ApplicationServices import AXUIElementCreateApplication

        from wingman.perception import _ax, ax_window_number

        window = _ax(AXUIElementCreateApplication(pid), "AXFocusedWindow")
        return None if window is None else ax_window_number(window, pid)

    def content(self, pid: int, number: int) -> str:
        """What of his the window holds: "page" (a browser window: web pages), "document" (Accessibility names its
        document, or it shows text he typed: an untitled document), else "" (Calculator, a settings pane). Raises
        LookupError when the window cannot be matched to its number: it is then taken as his."""
        from AppKit import NSRunningApplication
        from ApplicationServices import AXUIElementCreateApplication

        from wingman.perception import BROWSER_BUNDLES, _ax, ax_window_number

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None and str(app.bundleIdentifier() or "") in BROWSER_BUNDLES:
            return "page"
        window = self._ax_window(pid, number)
        if window is None:
            raise LookupError(f"window {number} cannot be told apart")
        from ApplicationServices import AXUIElementCopyAttributeNames

        err, attrs = AXUIElementCopyAttributeNames(window, None)
        if err != 0 or "AXDocument" in (attrs or []):  # told by what it has, never by reading what it holds
            return "document"
        return "document" if _text_area_in(window, 8) else ""

    def role(self, pid: int, number: int) -> tuple[str, int | None]:
        """(kind, parent): "standard" (a document or app window), "dialog" (a panel: Save, Open, Get Info, a
        settings window that is not standard), or "sheet" with the number of the window it hangs from. Raises
        LookupError when the window cannot be found (it is then taken as his)."""
        from ApplicationServices import AXUIElementCreateApplication

        from wingman.perception import _ax, ax_window_number

        for window in _ax(AXUIElementCreateApplication(pid), "AXWindows") or []:
            parent = ax_window_number(window, pid)
            if parent == number:
                return ("standard" if _ax(window, "AXSubrole") == "AXStandardWindow" else "dialog"), None
            for child in _ax(window, "AXChildren") or []:
                if _ax(child, "AXRole") == "AXSheet" and ax_window_number(child, pid) == number:
                    return "sheet", parent
        raise LookupError(f"window {number} cannot be found")

    def _ax_window(self, pid: int, number: int):
        from ApplicationServices import AXUIElementCreateApplication

        from wingman.perception import _ax, ax_window_number

        return next((w for w in _ax(AXUIElementCreateApplication(pid), "AXWindows") or []
                     if ax_window_number(w, pid) == number), None)

    def bundle(self, pid: int) -> str:
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return str(app.bundleIdentifier() or "") if app is not None else ""

    def tabs(self, pid: int, number: int) -> list[Tab] | None:
        """The tabs of window `number` (a browser's tab strip: AXRadioButton or AXTab under an AXTabGroup), in
        order; None when the window cannot be found."""
        from wingman.perception import _ax

        window = self._ax_window(pid, number)
        if window is None:
            return None
        out, queue = [], [(window, 0)]
        while queue:
            el, depth = queue.pop(0)
            role = _ax(el, "AXRole")
            if role == "AXTabGroup":
                for t in _ax(el, "AXChildren") or []:
                    if _ax(t, "AXRole") in TAB_ROLES:
                        out.append(Tab(t, _ax(t, "AXValue") in (1, True), str(_ax(t, "AXTitle") or ""), _ax_box(t)))
            elif role != "AXWebArea" and depth < 10:
                queue.extend((c, depth + 1) for c in _ax(el, "AXChildren") or [])
        return out

    def off_screen(self, pid: int, number: int) -> str:
        """Why a window Quartz lists as not on screen is not: "minimised" (AXMinimized), "hidden" (its app is
        hidden), "space" (neither: on another Space), "" when it cannot be told."""
        from AppKit import NSRunningApplication
        from ApplicationServices import AXUIElementCreateApplication

        from wingman.perception import _ax, ax_window_number

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None and app.isHidden():
            return "hidden"
        window = next((w for w in _ax(AXUIElementCreateApplication(pid), "AXWindows") or []
                       if ax_window_number(w, pid) == number), None)
        if window is None:
            return ""  # Accessibility lists only the current Space's windows of some apps: cannot tell
        return "minimised" if _ax(window, "AXMinimized") else "space"

    def capture(self, pid: int, number: int) -> tuple[Image.Image, tuple] | None:
        """That window's pixels and (x, y, w, h), even when covered; None when it is not on screen or cannot be
        captured now."""
        import Quartz

        from wingman.pixels import CaptureError, window_image

        info = next((w for w in self.windows(pid) if w.number == number and w.on_screen), None)
        if info is None:
            return None
        try:
            raw = window_image(None, Quartz.kCGWindowListOptionIncludingWindow, number,
                               Quartz.kCGWindowImageBoundsIgnoreFraming, True)
        except CaptureError:
            return None
        if raw is None:
            return None
        img = Image.frombuffer("RGBA", (raw.width, raw.height), raw.data, "raw", "BGRA", raw.bytes_per_row, 1)
        return img.convert("RGB"), info.box



def _ax_box(el) -> tuple:
    from ApplicationServices import AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType

    from wingman.perception import _ax

    pos, size = _ax(el, "AXPosition"), _ax(el, "AXSize")
    if pos is None or size is None:
        return (0, 0, 0, 0)
    ok1, p = AXValueGetValue(pos, kAXValueCGPointType, None)
    ok2, s = AXValueGetValue(size, kAXValueCGSizeType, None)
    return (p.x, p.y, s.width, s.height) if ok1 and ok2 else (0, 0, 0, 0)


def _text_area_in(el, depth: int) -> bool:
    """A text area or web area somewhere in it (by role alone: its text is not read)."""
    from wingman.perception import _ax

    if _ax(el, "AXRole") in ("AXTextArea", "AXWebArea"):
        return True
    return depth > 0 and any(_text_area_in(c, depth - 1) for c in _ax(el, "AXChildren") or [])


@dataclass
class WorkingWindow:
    pid: int | None = None
    number: int | None = None      # None: not settled, or not known (no desktop to ask)
    title: str = ""
    start_windows: dict = field(default_factory=dict)  # pid -> the app's window numbers when the task first met it
    mine: set = field(default_factory=set)  # window numbers the task may use: adopted, opened, appeared after its action
    made: set = field(default_factory=set)  # window numbers of the windows the task made itself (a new window)
    came_from: list = field(default_factory=list)  # (number, title) of the windows a dialog of the task's covers
    his_tabs: list | None = None   # (position, element) of the tabs at its first read that are his; None: unread
    task_tab: tuple | None = None  # (position, element) of the tab the task works in
    names: tuple = ()              # what his request names (place.names): never refused, read when in front
    withheld: bool = False  # no window is settled (it is his and none of its own could be made): nothing is read
    his_tab_in_front: bool = False  # the last read of the working window found one of his tabs in front: withheld
    pointed: set = field(default_factory=set)    # windows he pointed at by an act (G1): changed without asking
    confirmed: set = field(default_factory=set)  # windows of his he said yes to changing, this task only
    refused: set = field(default_factory=set)    # windows of his he said no to: no change, not offered again
    appeared: set = field(default_factory=set)   # windows its own action opened (D5: in time, focused, no input)
    unsure: set = field(default_factory=set)     # windows that opened during the task that cannot be told for its
    loaded: set = field(default_factory=set)     # numbers of windows it made where its own page has loaded (D7)
    task_tabs: list = field(default_factory=list)  # elements of the tabs that are the task's (D5)
    strip_seen: set = field(default_factory=set)   # numbers of windows whose tab strip was located (D7)
    own_load: dict = field(default_factory=dict)   # number -> a tab of his was seen there when open_url's page loaded
    active: bool = False  # a task is running: a read with no process named is refused (D8)
    blank_titles: dict = field(default_factory=dict)  # number -> its front tab's title at the first read (D7)
    key_window: tuple | None = None  # (pid, number) of the window with the keyboard at the last read that could tell

    def own_tab(self, position: int, ref) -> None:
        """The tab at `position` (element `ref`) is the task's: the one it works in, never taken for his (D5)."""
        self.task_tab = (position, ref)
        if ref is not None and not any(r == ref for r in self.task_tabs):
            self.task_tabs.append(ref)

    def page_loaded(self, number: int | None) -> None:
        """open_url's page loaded in window `number`: in a window the task made, its next read takes every tab there
        for the task's unless a tab of his had been seen in it by now (browsers.load_in may set the URL of its blank
        tab, whose element the browser then replaces, or add a tab, while he uses the computer)."""
        if number is not None and number in self.made:
            self.own_load[number] = bool(self.his_tabs) if number == self.number else True

    def is_task_tab(self, position: int, ref) -> bool:
        if ref is not None:
            return any(r == ref for r in self.task_tabs)
        return self.task_tab is not None and self.task_tab[1] is None and self.task_tab[0] == position

    def number_for(self, pid: int | None) -> int | None:
        return self.number if pid is not None and pid == self.pid else None

    def is_his_tab(self, position: int, ref) -> bool:
        """A tab that was his at the first read: the same Accessibility element, else (no element) the same
        position."""
        for p, r in self.his_tabs or []:
            if (r == ref) if (r is not None and ref is not None) else p == position:
                return True
        return False

    # --- whose a window or tab is: every layer asks here. The answers differ in strictness on purpose:
    # usable (the task may read and act there: pinning, the guard on his pages, its title in a prompt) < changed
    # unasked (the gate, yours.py: only by an act) < own_picture (a picture off the Mac: also not a window he pointed
    # at, nor a browser window before its own page loaded). The sets are written where a window becomes the task's:
    # place.py (_adopt, _point_at_front, _find_new_place, _windows_appeared), engine_inputs ("use it"),
    # _pin_working, and the gate (confirmed, refused).

    def usable(self, number) -> bool:
        """The task may work in window `number`: adopted, opened by it, appeared after its action, or chosen."""
        return number in self.mine

    def is_his(self, pid: int | None, number) -> bool:
        """A window of his: there when the task first met the app, and not adopted or opened by the task."""
        return number in self.start_windows.get(pid, set()) and number not in self.mine

    def unsure_of(self, pid: int | None, number) -> bool:
        """A window that opened during the task that was not told for the task's (he may say "use it")."""
        return number in self.unsure or number not in self.start_windows.get(pid, {number})

    def changed_unasked(self, number, front) -> bool:
        """The gate lets changes in window `number` go unasked by an act of the task's or his: the task made it (unless
        the tab in front, front() -> (position, element) or None, is his), its own action opened it (a sheet of its
        window), or he pointed at it. A yes (confirmed) and EXEMPT_APPS are the gate's own (yours._exempt)."""
        if number in self.made and not self.his_tab(front(), new=True):
            return True
        return number in self.appeared or number in self.pointed

    def own_picture(self, number, browser: bool) -> str | None:
        """A picture of window `number` for a model off the Mac, as the task's own window (yours._cloud_window_why):
        "" it may go; a why not while a browser window it made still shows his start page; None: not its own (his
        or pointed at: only for an app he allowed)."""
        if number in self.made:
            if browser and number not in self.loaded:
                return "my new window has not loaded my page yet, and its start page shows things of yours"
            return ""
        return "" if number in self.appeared and not browser else None

    def his_tab(self, tab, title: str = "", said=(), new: bool = False) -> bool:
        """The tab `tab` ((position, element), or None: False) is his: one of his tabs (is_his_tab) that `said` (what
        his requests name) does not name. Reading (the guard, the pinned read, the Reactive keys) lets a tab he names
        be read; the gate passes no names (words never exempt) and new=True: a tab neither his nor the task's, once the
        task's tabs are known, is his too (it appeared since the last read)."""
        if tab is None:
            return False
        if self.is_his_tab(*tab):
            return not named(title, said)
        return new and (bool(self.task_tabs) or self.task_tab is not None) and not self.is_task_tab(*tab)


class PinnedObserver:
    """The observer, reading the working window by its number for the target app (another app: as before). A
    window that is no longer open raises LookupError: it is never swapped for another. Nothing of the target app is
    read while its window is withheld; a read of a browser's working window with one of his tabs in front comes back
    empty (working.his_tab_in_front), so nothing of that tab reaches a model or a file."""

    def __init__(self, inner, working: WorkingWindow):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "working", working)

    def observe(self, vision: bool, pid: int | None = None) -> Read:
        if self._refused(pid):
            return Read("", [], pid=pid)  # his window: not read while it waits for a window of its own
        n = self.working.number_for(pid)
        read = self._inner.observe(vision, pid) if n is None else self._inner.observe(vision, pid, window=n)
        return self._screen(read, n)

    def read_all(self, pid: int | None, **kwargs) -> Read:
        if self._refused(pid):
            return Read("", [], pid=pid)
        n = self.working.number_for(pid)
        return self._screen(self._inner.read_all(pid, **kwargs, **({"window": n} if n is not None else {})), n)

    def _refused(self, pid: int | None) -> bool:
        """Nothing is read of the app whose window is withheld; and with no process named (the reader would read
        whichever app is in front) nothing at all while anything is withheld or a task is active (D8)."""
        ww = self.working
        if pid is None:
            return ww.withheld or ww.active
        return ww.withheld and pid == ww.pid

    def _screen(self, read: Read, n: int | None) -> Read:
        ww = self.working
        if n is None or read is None or read.page is None or read.window != n:
            return read
        if n in ww.made and n not in ww.loaded:
            read = _before_its_page(read, ww, n)  # D7: a browser's new window shows his start page until then
        tabs = tabs_of(read)
        if not tabs:
            if ww.his_tabs:  # the tab strip did not make it into the read (cut short): which tab is in front is
                ww.his_tab_in_front = True  # not known, so the page is not read
                return Read(read.app, [], pid=read.pid, window=read.window, page=read.page)
            return read
        ww.strip_seen.add(n)
        front = next(((i, e) for i, e in enumerate(tabs) if e.value == "1"), None)
        if ww.own_load.pop(n, True) is False:  # the first read after its own page loaded in a window it made with
            ww.his_tabs = []                   # no tab of his ever seen there: every tab now is the task's
            for i, e in enumerate(tabs):
                ww.own_tab(i, e.ref)
        if ww.his_tabs is None:  # its first read: every tab but the one in front (the page he pointed at) is his
            ww.his_tabs = [(i, e.ref) for i, e in enumerate(tabs) if e.value != "1"]
            if front is not None:
                ww.own_tab(front[0], front[1].ref)
        elif not ww.task_tabs and ww.task_tab is None:  # the first read of a window the task made: its tabs
            for i, e in enumerate(tabs):
                ww.own_tab(i, e.ref)
        for i, e in enumerate(tabs):  # D5: a tab neither his at the first read nor the task's is one he opened since
            if not ww.is_his_tab(i, e.ref) and not ww.is_task_tab(i, e.ref):
                ww.his_tabs.append((i, e.ref))
        if front is not None and ww.his_tab((front[0], front[1].ref), _tab_title(front[1]), ww.names):
            ww.his_tab_in_front = True
            return Read(read.app, [], pid=read.pid, window=read.window, page=read.page)
        ww.his_tab_in_front = False
        if front is not None:
            ww.own_tab(front[0], front[1].ref)
        his = [e for i, e in enumerate(tabs) if ww.his_tab((i, e.ref), _tab_title(e), ww.names)]
        if his:  # his tabs' titles are his too: never in a prompt or a file; the tab itself stays (and is guarded)
            from dataclasses import replace

            ids = {id(e) for e in his}
            read.elements = [replace(e, label=HIS_TAB) if id(e) in ids else e for e in read.elements]
        return read

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def __setattr__(self, name, value):
        setattr(self._inner, name, value)


@dataclass
class Picture:
    """A capture of the working window for a model: masked when it leaves the Mac."""

    image: Image.Image
    geometry: Geometry      # image pixels -> screen points
    what: str               # in words: "the Google Chrome window"
    masked: int             # password fields blacked out
    read: Read | None       # the read of that window it was masked from (None: not needed, a local model)


# ---------------------------------------------------------------------------------------------- what he names

BOOKMARKS = re.compile(r"(?:bookmarks?|favou?rites)(?:\s+bar)?", re.IGNORECASE)


def bookmarks_bar(read: Read):
    """The box (x, y, w, h) of the browser's bookmarks or favourites bar in a read; None when its own bar was read and
    has none; False when the read holds none of the browser's own bar (it cannot be located)."""
    content = read.content if read.content is not None else len(read.elements)
    chrome = read.elements[content:]
    if not chrome:
        return False
    bar = next((e for e in chrome if e.role in ("AXToolbar", "AXGroup", "AXList")
                and BOOKMARKS.fullmatch((e.label or e.value or "").strip())), None)
    return (bar.x, bar.y, bar.w, bar.h) if bar is not None else None


def _before_its_page(read: Read, ww: "WorkingWindow", n: int) -> Read:
    """A window the task made, before its own page loaded: only the browser's own bar (the address field, its tabs),
    never the start page (his most-visited sites, account, bookmarks). Loaded once the tab in front shows another
    title than it first had there (the task navigated)."""
    tabs = tabs_of(read)
    front = next((e for e in tabs if e.value == "1"), None)
    title = _tab_title(front) if front is not None else ""
    first = ww.blank_titles.setdefault(n, title)
    if title and title != first:
        ww.loaded.add(n)
        return read
    content = read.content if read.content is not None else len(read.elements)
    bar = bookmarks_bar(read)
    keep = [e for e in read.elements[content:]
            if not (bar and _inside(bar, e.x + e.w / 2, e.y + e.h / 2)) and not BOOKMARKS.fullmatch(e.label or "")]
    return Read(read.app, keep, pid=read.pid, window=read.window, page=read.page, content=0)


def named(title: str, said) -> bool:
    """A page title one of his named pages means: the name as words of it ("YouTube" in "Lo-fi beats - YouTube")."""
    t = " ".join((title or "").lower().split())
    for name in said:
        want = " ".join(name.lower().split())
        if want and re.search(rf"(?<!\w){re.escape(want)}(?!\w)", t):
            return True
    return False


def tabs_of(read: Read) -> list[Element]:
    """The browser's tabs in a read (its own UI, after the page's elements)."""
    content = read.content if read.content is not None else len(read.elements)
    return [e for e in read.elements[content:] if e.role in TAB_ROLES and (e.label or e.value)]


def _tab_title(e: Element) -> str:
    return " ".join((e.label or "").split())


# ---------------------------------------------------------------------------------------------- the engine's part

class WorkingWindowParts:
    """Engine methods for the working window."""

    # --- pinning

    def _pin_working(self, why: str, opened: bool = False, consented: bool = False, pointed: bool = False) -> bool:
        """Pin the target app's window the task now works in: the window settled for it (_resolved_number: adopted
        or its own), else the app's focused window if the task may use it: one it opened or that appeared after its
        action, or (consented: he said resume to work in the window in front) any but one he said no to. A window
        of his that was there before the task, or one that cannot be told (R6), is never pinned by itself: the
        window is withheld and False returned. opened: the task itself opened it (a new window): none of its tabs
        are his. pointed: a harness pinned it (pin_target): pointed at (G1c). Resuming is never pointing."""
        ww, pid = self.working, self.target_pid
        number, title = self._resolved_number, self._resolved_title
        self._resolved_number = self._resolved_title = None
        settled = number is not None
        windows: list = []
        if pid is not None and self.desktop is not None:
            try:
                windows = self.desktop.windows(pid)
                ww.start_windows.setdefault(pid, {w.number for w in windows})
                if number is None:
                    number = self.desktop.focused(pid)
            except Exception:  # noqa: BLE001 - not known: taken as his below
                number = None
            if number in ww.refused or not settled and (number is None or (
                    not consented and ww.is_his(pid, number))):
                self._withhold_window(pid)
                return False
        info = next((w for w in windows if w.number == number), None)
        changed = (pid, number) != (ww.pid, ww.number)
        ww.pid, ww.number, ww.withheld = pid, number, False
        if self.desktop is not None:
            ww.title = (info.title if info is not None else "") or (title or "")
            if number is not None and (opened or settled or consented):
                ww.mine.add(number)
            if number is not None and pointed:
                ww.pointed.add(number)  # a harness pinned it (G1c); "resume" is not pointing
        else:
            ww.title = title or ww.title
            if pointed and pid is not None:
                ww.pointed.add(("app", pid))  # no window list (fakes): the harness pinned the app's window
        if changed:
            ww.his_tabs = [] if opened else None  # None: his tabs are the ones at its first read
            ww.task_tab, ww.his_tab_in_front, ww.task_tabs = None, False, []
        self.record_event({"event": "working_window", "why": why, "pid": pid, "number": number, "title": ww.title})
        self._sync_task_window()
        return True

    def _withhold_window(self, pid: int | None) -> None:
        """No window of the app is settled: nothing of it is read (PinnedObserver) or captured until one is."""
        ww = self.working
        if ww.pid != pid or ww.number is not None:
            ww.his_tabs = ww.task_tab = None
            ww.task_tabs = []
        ww.pid, ww.number, ww.title, ww.withheld = pid, None, "", True
        self._sync_task_window()

    def _sync_task_window(self) -> None:
        """The input driver's task window (lanes.Driver.set_task_window: where every real click, key and wheel step
        must go) is always the working window's number: set whenever it is pinned or moves to a window of the task's
        (a dialog, a new window, the page open_url opened) and back; withheld while no window is settled (no real
        input at all); cleared when the task ends. Without a desktop only a number open_url reported is known; else
        not known (the driver's rules for that)."""
        ww = self.working
        number, withheld = None, False
        if self.task_active and self.desktop is not None:
            # another app than the one whose window is pinned has no window settled either
            withheld = ww.withheld or ww.pid != self.target_pid or ww.number is None
            number = None if withheld else ww.number
        elif self.task_active:  # no desktop: only a number given by the task's own action (work_in_opened)
            number = ww.number if ww.pid == self.target_pid else None
        driver = getattr(getattr(self.runner, "executor", None), "driver", None)
        if driver is not None and hasattr(driver, "set_task_window"):
            driver.set_task_window(number, withheld=withheld)

    def _task_requests(self) -> list[str]:
        """What he asked in this task (the request, then corrections), not earlier tasks of the session."""
        task = self.skills.task
        said = [self._goal] if self._goal else []
        said += [r for r in (task.requests if task is not None else []) if r not in said]
        return said + list(self.typed)

    def _names_said(self) -> list[str]:
        """What his requests in this task name as a window, tab or file (place.names)."""
        from wingman.live.place import names

        return list(dict.fromkeys([n for r in self._task_requests() for n in names(r)] + list(self.working.names)))

    def _working_gone(self) -> str:
        """Why the working window cannot be worked in now ("" when it can): closed or minimised. A window of the
        task's own (a dialog) that closed hands back to the window it came from. With no window pinned and none
        withheld, the window in front is pinned now if the task may use it (announced), else it is said."""
        ww = self.working
        if self.desktop is None or ww.pid is None or not self.task_active or ww.withheld:
            return ""
        if ww.number is None:
            self._reestablish_target("its window is open now")
            return "could not be found" if ww.number is None and not ww.withheld else ""
        try:
            windows = self.desktop.windows(ww.pid)
        except Exception:  # noqa: BLE001 - cannot tell: the read says
            return ""
        info = next((w for w in windows if w.number == ww.number), None)
        if info is None:
            while ww.came_from:  # a dialog or window of the task's closed: back to the window it came from
                number, title = ww.came_from.pop()
                back = next((w for w in windows if w.number == number), None)
                if back is not None:
                    self._resolved_number = number
                    self._announce_target("back from the window it opened")
                    return "" if back.on_screen else self._working_gone()
            return "was closed"
        if not info.on_screen:
            try:
                how = self.desktop.off_screen(ww.pid, ww.number)
            except Exception:  # noqa: BLE001 - cannot tell which
                how = ""
            return {"minimised": "is minimised", "hidden": "is hidden (its app is hidden)",
                    "space": "is on another Space"}.get(how, "is minimised, hidden or on another Space")
        return ""

    def _ask_about_window(self, why: str) -> None:
        """The working window was closed or minimised: say so plainly and wait; resume works where he says then."""
        where = f" (“{_short(self.working.title)}”)" if self.working.title else ""
        line = (f"The window I was working in{where} {why}. Bring it back and say resume, or say resume to work in "
                "the window in front now.")
        self._asking = line
        self.recent.append(f"the window it worked in{where} {why}: waiting for the user")
        self._window_asked = True  # a resume now means the window in front
        self.log(f"🪟 {line}")
        self.events(self._say_event(line))
        self._status("paused", f"the window {why}")
        self.record_event({"event": "paused", "why": "window", "detail": why})
        self.control.paused.set()
        self._paused_announced = True

    def _ask_for_a_window(self, line: str, status: str) -> None:
        """No window of the app may be worked in (his, and none of its own appeared): one plain line, and it waits.
        Nothing of his window is named (it is not his request's)."""
        self._asking = line
        self.log(f"🪟 {line}")
        self.events(self._say_event(line))
        self._status("paused", status)
        self.record_event({"event": "paused", "why": "own window"})
        self._window_asked = True
        self.control.paused.set()
        self._paused_announced = True

    _asking = ""  # the last question it asked and waits on (waiting_question)

    @property
    def waiting_question(self) -> str:
        """The question the task is paused on, waiting for his answer ("" when it is not waiting on one)."""
        if self.task_active and self.control.paused.is_set() and self._window_asked:
            return self._asking
        return ""

    def _say_event(self, line: str):
        from wingman.live import events as ev

        return ev.Say(text=line, asking=True)

    def _working_title_now(self) -> str | None:
        """The pinned window's title as it is now (a tab that navigated has a new one); None when not known."""
        ww = self.working
        if self.desktop is None or ww.number is None or ww.pid is None:
            return None
        try:
            info = next((w for w in self.desktop.windows(ww.pid) if w.number == ww.number), None)
        except Exception:  # noqa: BLE001
            return None
        return info.title if info is not None and info.title else None

    # --- his tabs

    def _note_start_tabs(self, read: Read) -> None:
        """The working window's tabs at its first read: every one but the one in front is his (with a desktop the
        pinned observer notes them on every read; this is for an engine without one)."""
        ww = self.working
        if ww.his_tabs is not None or read is None or read.pid != ww.pid or read.page is None:
            return
        if ww.number is not None and read.window is not None and read.window != ww.number:
            return
        ww.his_tabs = [(i, e.ref) for i, e in enumerate(tabs_of(read)) if e.value != "1"]

    def _his_tab_selected(self, pid: int, number: int) -> bool:
        """One of his tabs (R5: by identity, unless his request names it) is the selected tab of window `number`
        now, read from the tab strip; a strip that cannot be read while he has tabs there counts as his (R6)."""
        ww = self.working
        if self.desktop is None or not ww.his_tabs or pid != ww.pid or number != ww.number:
            return False
        try:
            tabs = self.desktop.tabs(pid, number)
        except Exception:  # noqa: BLE001 - cannot tell: his
            tabs = None
        front = next(((i, t) for i, t in enumerate(tabs or []) if t.selected), None)
        if front is None:
            return True
        return ww.his_tab((front[0], front[1].ref), front[1].title, self._names_said())

    def _back_to_task_tab(self) -> bool:
        """One of his tabs is in front of the working window (he switched to it): said once, nothing of it read, and
        the task's own tab is selected again. False when that cannot be done (it then waits for him)."""
        ww, app = self.working, self._app_name() or "the browser"
        tab = None
        if ww.task_tab is not None and self.desktop is not None:
            try:
                tabs = self.desktop.tabs(ww.pid, ww.number) or []
            except Exception:  # noqa: BLE001
                tabs = []
            want_pos, want_ref = ww.task_tab
            tab = next((t for t in tabs if want_ref is not None and t.ref == want_ref), None)
            if tab is None and want_ref is None and want_pos < len(tabs):
                tab = tabs[want_pos]
        if tab is None:
            self._ask_for_a_window(f"One of your own tabs is in front in {app}, so I am not reading it, and I cannot "
                                   "find my tab. Switch to it and say resume.", "your own tab is in front")
            return False
        from wingman.runner import succeeded

        self.log(f"🛡  one of your own tabs is in front in {app}: not reading it; going back to my tab")
        x, y, w, h = tab.box
        el = Element(1, "AXRadioButton", tab.title, "0", x, y, w, h, ref=tab.ref)
        outcome = self.runner.run(Action("click", element=1),
                                  Read(app, [el], pid=ww.pid, window=ww.number, content=0, page=True))
        return succeeded(outcome)

    # --- the guard on his pages

    def _guard_pages(self, action: Action, target: Element | None, obs: Read) -> str:
        """Why an action would land on one of his pages ("" when it does not): another window of the app that the
        task may not use, one of the tabs that were his at the working window's first read (by identity), or a key
        that switches tabs while he has tabs there (unless his request names what it lands on). Acting in the working
        window's current page is always allowed."""
        ww = self.working
        if self.skills.task is None or ww.pid is None or obs.pid != ww.pid:
            return ""
        said = self._names_said()
        self._note_start_tabs(obs)
        keyless = action.kind in KEY_KINDS - {"key_up"} and (target is None or target.ref is None)
        if keyless and ww.withheld and self.desktop is not None and _keys(action.keys) not in NEW_PLACE_KEYS:
            # no window settled: a key with no element (posted, or an app menu's shortcut such as cmd+w) would go to
            # whichever window has the keyboard, his; only the new window or tab that makes its own place goes
            return ("Wait, or say which window to work in: I have not settled which window I am working in yet, so "
                    "I send no keys")
        if ww.number is not None and self.desktop is not None:
            landing = obs.window if obs.window is not None and obs.window != ww.number else None  # where it lands
            other = landing is not None
            if not other and action.element is None and action.x is not None and action.kind in POINTER_KINDS | {
                    "click_at"}:
                from wingman.runner import resolve

                # click_at is in screen points; another click's x, y are in its screenshot's pixels
                point = (float(action.x), float(action.y)) if action.kind == "click_at" else resolve(action, obs)[1]
                box = self._working_box()
                other = box is not None and point is not None and not _inside(box, *point)
            # a key with no element goes to the app's focused window; one aimed at an element of the working
            # window's read goes there (the input lanes make its window main first)
            if not other and keyless:
                focused = self._key_window(ww.pid, held=self._fast(action))
                if focused is None:
                    return NO_KEY_WINDOW
                other = focused != ww.number
                landing = focused
            if landing is not None and landing in ww.refused:
                return "you said no to changes in that window in this task"  # a no sticks at every layer
            if other and landing is not None and ww.usable(landing):
                other = False  # a window the task opened, or one that appeared after its action
            if other and landing is not None and not self._names_window(obs.pid, landing, said) and \
                    ww.unsure_of(ww.pid, landing):
                self._use_it = (ww.pid, landing)  # a window that opened during the task: he may say "use it" (G9)
                self._ask_for_a_window(UNSURE_WINDOW, "a window opened")
                return UNSURE_WINDOW
            if other and not self._names_window(obs.pid, landing, said):
                if keyless:
                    return ("Aim the keys at an element of my window, or wait until it is in front again: another "
                            f"of your windows has the keyboard, not the one I am working in (“{_short(ww.title)}”)")
                return f"that is another of your windows, not the one I am working in (“{_short(ww.title)}”)"
        tabs = tabs_of(obs)
        if (ww.his_tabs and action.kind == "key" and TAB_SWITCH_KEYS.fullmatch(_keys(action.keys))
                and any(ww.his_tab((i, e.ref), _tab_title(e), said) for i, e in enumerate(tabs))):
            return "switching tabs with keys could land on one of your own tabs; click the tab to work in"
        if ww.his_tabs and target is not None and target.role in TAB_ROLES and action.kind in POINTER_KINDS:
            at = next((i for i, e in enumerate(tabs) if e is target or (e.ref is not None and e.ref == target.ref)),
                      None)
            title = _tab_title(target)
            if at is not None and target.value != "1" and ww.his_tab((at, target.ref), title, said):
                if self.skills.setup_running():
                    return "that is one of your own tabs; work in the new tab"
                named_as = f" (“{_short(title)}”)" if title and title != HIS_TAB else ""
                return f"that is one of your own tabs{named_as}; I leave it alone"
        return ""

    def _working_box(self) -> tuple | None:
        ww = self.working
        try:
            info = next((w for w in self.desktop.windows(ww.pid) if w.number == ww.number), None)
        except Exception:  # noqa: BLE001
            return None
        return info.box if info is not None else None

    def _names_window(self, pid: int, number: int | None, said: list[str]) -> bool:
        """His request names window `number` (by its title): acting there is what he asked."""
        if number is None or self.desktop is None:
            return False
        try:
            info = next((w for w in self.desktop.windows(pid) if w.number == number), None)
        except Exception:  # noqa: BLE001
            return False
        return info is not None and named(info.title, said)


    # --- the one picture function

    def picture_for(self, profile, view: str = "window", read: Read | None = None, fp=None) -> Picture | None:
        """A capture of the working window for the model `profile`. For a model whose input leaves the Mac
        (leaves_mac): only the working window, never the whole screen; nothing while he is typing or any process
        holds secure input; its password fields masked from a read of that same window taken with the capture (the
        window's number checked at the read and at the capture); a plain line when nothing in it can be masked;
        None, with one plain line, when any of that cannot be done. A local model gets the window as captured (or
        the whole main display for view "screen"). read: a read of the window just taken (a look's), with fp the
        print (change.fingerprint) of a capture taken right after it: used for the mask only while the capture
        shows those same pixels; else a read is taken here, between two captures that must agree."""
        cloud = self.leaves_mac(profile)
        name = getattr(profile, "name", "") or getattr(profile, "model", "") or "the model"
        pid = read.pid if read is not None and read.pid is not None else self.target_pid
        if view == "screen" and not cloud:
            from wingman.live import screen_stream

            raw, w_pt, h_pt = screen_stream.grab_main_display()
            return Picture(raw, Geometry(raw.width, raw.height, w_pt, h_pt), "the whole screen", 0, read)
        if pid is None:
            return self._withhold(name, "there is no window to show") if cloud else None
        app = self._app_name() or "app"
        if not cloud:
            shot = self._grab_window(pid)
            if shot is None:
                return None
            img, (wx, wy, ww, wh) = shot
            return Picture(img, Geometry(img.width, img.height, ww, wh, wx, wy), f"the {app} window", 0, read)
        why = self._private_now(pid)
        if why:
            return self._withhold(name, why)
        shot = self._grab_window(pid)
        if shot is None:
            return self._withhold(name, "the window could not be captured, and the whole screen is never sent")
        if read is not None and not _same_pixels(fp, shot[0]):
            read = None  # the window changed since that read (a page scrolled): its fields may be elsewhere now
        if read is None:  # a read of the working window, and a capture after it showing the pixels before it
            try:
                read = self.observer.observe(vision=False, pid=pid)
            except Exception:  # noqa: BLE001 - nothing it can be masked from
                return self._withhold(name, "cannot read the window it captures to black out password fields")
            after = self._grab_window(pid)
            risky = self._read_risky(pid, read)  # every read counts for the next (a field seen once is remembered)
            if after is None or tuple(after[1]) != tuple(shot[1]) or (
                    not _same_pixels(_print(shot[0]), after[0]) and risky):
                return self._withhold(name, "the window changed while it was read, so a password field may be "
                                            "missed")
            shot = after
        if read.cut_short:
            return self._withhold(name, "the read of the window was cut short, so a password field may be missed")
        img, box = shot
        if not self._read_is_of(read, box):
            return self._withhold(name, "cannot read the window it captures to black out password fields")
        img = img.convert("RGB").copy()
        wx, wy, ww, wh = box
        geo = Geometry(img.width, img.height, ww, wh, wx, wy)
        from wingman.advisor import mask_secure

        masked = mask_secure(img, read.elements, geo)
        why = self._cloud_frame_why(pid, read, img, geo, box)
        if why:
            return self._withhold(name, why)
        said = self._pictures_said
        said.pop(name, None)
        if not read.elements and ("empty", name) not in said:
            said[("empty", name)] = True
            self.log(f"🔒 this window shows no accessibility information, so no password field can be blacked out in "
                     f"what is sent to {name}")
        return Picture(img, geo, f"the {app} window", masked, read)

    def _read_risky(self, pid: int, read: Read) -> bool:
        """Pixels that changed between the read and the capture hide a password field only where there may be one:
        the read (its page, not the browser's own bar), or the last read of this app's window, shows a text input, or
        the read is incomplete. A complete
        read with no text input (a canvas game repainting every frame) is not, and neither is anything once he chose
        cloud_pictures "always"."""
        page = read.elements[:read.content] if read.content is not None else read.elements  # not the address bar
        inputs = any(e.role in TEXT_INPUT_ROLES or getattr(e, "masked", False) for e in page)
        seen = getattr(self, "_inputs_seen", None)
        if seen is None:
            seen = self._inputs_seen = {}
        before, seen[pid] = seen.get(pid, False), inputs
        if getattr(self.s, "cloud_pictures", "ask") == "always":
            return False
        return inputs or before or bool(read.cut_short)

    def _mask_his_tabs(self, img, read: Read, geo: Geometry, box: tuple) -> str:
        """A window of his the task works in (he pointed at it) that holds tabs of his: the tab strip (the band from
        the top of its highest tab to the bottom of its lowest, the window's whole width) is blacked out on `img`, so
        no title of his reaches a model that leaves the Mac. Why not to send it at all ("" when it may go): one of
        his tabs is in front, or the strip cannot be located in the read."""
        ww = self.working
        if not ww.his_tabs:
            return ""
        if ww.his_tab_in_front:
            return "one of your own tabs is in front in that window"
        tabs = tabs_of(read)
        if not tabs:
            return "the window shows tabs of yours and their strip cannot be located to black it out"
        from PIL import ImageDraw

        top, bottom = min(e.y for e in tabs), max(e.y + e.h for e in tabs)
        x0, y0 = geo.to_image(box[0], top)
        x1, y1 = geo.to_image(box[0] + box[2], bottom)
        ImageDraw.Draw(img).rectangle([x0, y0 - 2, x1, y1 + 2], fill=(0, 0, 0))
        return ""

    def _read_is_of(self, read: Read, box: tuple) -> bool:
        """The read is of the window captured: the pinned window's number at the read and at the capture (with a
        desktop); else the app's focused window (what the reader reads) has the captured window's frame."""
        ww = self.working
        if self.desktop is not None:
            if ww.number is None or read.window != ww.number:
                return False
            return self._working_gone() == "" and self._working_box_is(box)
        from wingman.live.engine_parts import _same_box

        try:
            focused = self.window_frame(read.pid)
        except Exception:  # noqa: BLE001 - cannot tell
            return False
        return _same_box(focused, box)

    def _working_box_is(self, box: tuple) -> bool:
        from wingman.live.engine_parts import _same_box

        now = self._working_box()
        return now is not None and _same_box(now, box)

    def _private_now(self, pid: int) -> str:
        """Why nothing of the window may leave the Mac now ("" when it may): he is typing (a password being typed may
        not be in a field it can find), or any process holds secure input."""
        from wingman.live.engine_frames import _secure_why
        from wingman.live.engine_parts import TYPED_QUIET_S

        typed = getattr(self.control, "last_typed", None)
        if typed is not None and time.monotonic() - typed < TYPED_QUIET_S:
            return "you are typing"
        return _secure_why(self.secure_input_pid)

    def _withhold(self, name: str, why: str) -> None:
        if self._pictures_said.get(name) != why:
            self._pictures_said[name] = why
            self.log(f"🔒 not sending this window to {name}: {why}")
        return None


def _print(image):
    from wingman.live import change

    return change.fingerprint(image)


def _same_pixels(fp, image) -> bool:
    """A capture shows the pixels of print `fp` (none moved); False when it cannot be told."""
    from wingman.live import change

    moved = change.moving(fp, _print(image))
    return moved is not None and not moved.any()


def _keys(keys: str | None) -> str:
    """A key combination in one spelling: "Command+Option+Left" -> "cmd+opt+left"."""
    k = (keys or "").replace(" ", "").lower()
    for long, short in (("command", "cmd"), ("control", "ctrl"), ("option", "opt"), ("alt", "opt"), ("⌘", "cmd")):
        k = k.replace(long, short)
    return k


def _inside(box: tuple, x: float, y: float) -> bool:
    bx, by, bw, bh = box
    return bx <= x <= bx + bw and by <= y <= by + bh


def _short(text: str, n: int = 50) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"
