"""The task's working window: the one window of the target app a task works in, pinned by its window number when the
task is established (and pinned again only when the target is announced: _announce_target, _reestablish_target).

- Both brains read and capture that window by number (PinnedObserver, Engine._grab_window, WindowFrames), never
  "whichever window of the app is focused". Closed, minimised or unreadable, the task says so and asks; it never
  moves to another window on its own.
- The guard on his pages works by identity: every other window of the app (by number), and the tabs that were in
  the working window when it first read it (by their titles then), except what his request names and tabs that
  appeared since (the task's own, or a title that is both his and the task's: never refused on a mere collision).
- One function (Engine.picture_for) makes every picture that may go to a model that leaves the Mac: only the working
  window, its password fields masked from a read of that same window taken with the capture, nothing while he is
  typing or any process holds secure input. Whether a picture leaves is decided by where the receiving model runs.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field

from PIL import Image

from wingman.actions import POINTER_KINDS, Action
from wingman.perception import Element, Geometry, Observation as Read

TAB_ROLES = {"AXRadioButton", "AXTab", "AXTabButton"}  # a browser's tabs (outside the page)
KEY_KINDS = {"key", "type", "key_down", "key_up", "hold"}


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

    def focused(self, pid: int) -> int | None:
        from ApplicationServices import AXUIElementCreateApplication

        from wingman.perception import _ax, ax_window_number

        window = _ax(AXUIElementCreateApplication(pid), "AXFocusedWindow")
        return None if window is None else ax_window_number(window, pid)

    def content(self, pid: int, number: int) -> str:
        """What of his the window holds: "page" (a browser window: web pages), "document" (Accessibility names its
        document, or it shows text he typed: an untitled document), else "" (Calculator, a settings pane)."""
        from AppKit import NSRunningApplication
        from ApplicationServices import AXUIElementCreateApplication

        from wingman.perception import BROWSER_BUNDLES, _ax, ax_window_number

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None and str(app.bundleIdentifier() or "") in BROWSER_BUNDLES:
            return "page"
        window = next((w for w in _ax(AXUIElementCreateApplication(pid), "AXWindows") or []
                       if ax_window_number(w, pid) == number), None)
        if window is None:
            return ""
        if str(_ax(window, "AXDocument") or ""):
            return "document"
        return "document" if _typed_text_in(window, 8) else ""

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


def _typed_text_in(el, depth: int) -> bool:
    from wingman.perception import _ax

    if _ax(el, "AXRole") == "AXTextArea" and str(_ax(el, "AXValue") or "").strip():
        return True
    return depth > 0 and any(_typed_text_in(c, depth - 1) for c in _ax(el, "AXChildren") or [])


@dataclass
class WorkingWindow:
    pid: int | None = None
    number: int | None = None      # None: not known (no desktop to ask, or it could not be told)
    title: str = ""
    start_windows: dict = field(default_factory=dict)  # pid -> the app's window numbers when the task first met it
    his_tabs: Counter | None = None  # the tabs in it at its first read (not the selected one), by title; None: unread
    withheld: bool = False  # its window is his and it could not open its own: nothing of the app is read

    def number_for(self, pid: int | None) -> int | None:
        return self.number if pid is not None and pid == self.pid else None


class PinnedObserver:
    """The observer, reading the working window by its number for the target app (another app: as before). A
    window that is no longer open raises LookupError: it is never swapped for another."""

    def __init__(self, inner, working: WorkingWindow):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "working", working)

    def observe(self, vision: bool, pid: int | None = None) -> Read:
        if self.working.withheld and pid is not None and pid == self.working.pid:
            return Read("", [], pid=pid)  # his window: not read while it waits for a window of its own
        n = self.working.number_for(pid)
        return self._inner.observe(vision, pid) if n is None else self._inner.observe(vision, pid, window=n)

    def read_all(self, pid: int | None, **kwargs) -> Read:
        if self.working.withheld and pid is not None and pid == self.working.pid:
            return Read("", [], pid=pid)
        n = self.working.number_for(pid)
        return self._inner.read_all(pid, **kwargs, **({"window": n} if n is not None else {}))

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

DETERMINERS = {"my", "the", "this", "that", "to", "your", "our", "his", "her", "in", "on", "at", "from", "of"}
NAMES_A_PAGE = re.compile(r"([\w][\w .:'&-]{0,80}?)\s+(?:tab|window|page)\b", re.IGNORECASE)
QUOTED = re.compile(r"[\"“']([^\"”']{2,80})[\"”']")


def names(requests: list[str]) -> list[str]:
    """What his requests name as a page: quoted titles, and the words before "tab", "window" or "page" ("switch to my
    YouTube tab" -> "YouTube")."""
    out = []
    for text in requests:
        out += [q.strip() for q in QUOTED.findall(text or "")]
        for m in NAMES_A_PAGE.finditer(text or ""):
            words = m.group(1).split()
            cut = max((i for i, w in enumerate(words) if w.lower() in DETERMINERS), default=None)
            words = words[cut + 1:] if cut is not None else words[-1:]
            if words:
                out.append(" ".join(words[-4:]))
    return [n for n in dict.fromkeys(out) if n]


FILE_NAME = re.compile(r"(?<![\w/])([\w][\w .-]{0,60}\.[A-Za-z0-9]{1,6})(?![\w])")
PAGE_NOUNS = r"(?:window|document|doc|page|tab|file|note|notes|text|draft|sheet|spreadsheet|email|message|one)"
REFERS = re.compile(rf"\b(?:this|the\s+current|the\s+front|the\s+frontmost|the\s+open|my\s+current)\s+(?:\w+\s+)?"
                    rf"{PAGE_NOUNS}\b", re.IGNORECASE)


def refers_to(title: str, requests: list[str]) -> bool:
    """His request means this window: it says "this" ("add a line to this document"), "the current / front window",
    or names the window (its title or part of it: "my notes.txt", "my YouTube tab")."""
    if any(REFERS.search(r or "") for r in requests):
        return True
    files = [m.strip() for r in requests for m in FILE_NAME.findall(r or "")]
    return named(title, names(requests) + [f.split()[-1] for f in files])


def named(title: str, said: list[str]) -> bool:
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

    def _pin_working(self, why: str, opened: bool = False) -> None:
        """Pin the target app's window the task now works in: the window _resolve_target chose, else the app's focused
        window. opened: the task itself opened it (a new tab or window), so none of its tabs are his."""
        ww, pid = self.working, self.target_pid
        number, title = self._resolved_number, self._resolved_title
        self._resolved_number = self._resolved_title = None
        if pid is not None and self.desktop is not None:
            try:
                windows = self.desktop.windows(pid)
                if number is None:
                    number = self.desktop.focused(pid)
                ww.start_windows.setdefault(pid, {w.number for w in windows})
            except Exception:  # noqa: BLE001 - not known: the brain is told when it looks
                windows, number = [], None
            info = next((w for w in windows if w.number == number), None)
            if info is not None and info.title:
                title = title or info.title
        changed = (pid, number) != (ww.pid, ww.number)
        ww.pid, ww.number, ww.withheld = pid, number, False
        ww.title = title or ww.title
        if changed:
            his = pid is not None and number is not None and number in ww.start_windows.get(pid, set())
            ww.his_tabs = None if (his or self.desktop is None) and not opened else Counter()
        self.record_event({"event": "working_window", "why": why, "pid": pid, "number": number, "title": ww.title})

    def _make_own_place(self, request_names_app: bool) -> None:
        """The window just pinned was there before the task and holds his content (a document, a web page): it is
        his. It is adopted only when his request refers to it ("this document", its title, "my notes.txt"). Else,
        for a request that names an app, the task opens its own place by the app's normal means (a new document or
        window, cmd+n; a new tab in a browser, cmd+t) and pins that; if it cannot, it says so and asks."""
        ww, pid = self.working, self.working.pid
        if (self.desktop is None or pid is None or ww.number is None or not request_names_app
                or ww.number not in ww.start_windows.get(pid, set())):
            return
        try:
            kind = self.desktop.content(pid, ww.number)
        except Exception:  # noqa: BLE001 - cannot tell: taken as his
            kind = "document"
        if not kind or refers_to(ww.title, self._task_requests()):
            return
        app = self._app_name() or "the app"
        try:
            before = {w.number for w in self.desktop.windows(pid)}
        except Exception:  # noqa: BLE001
            before = set()
        keys = "cmd+t" if kind == "page" else "cmd+n"
        mine = None
        from wingman.live import events as ev
        from wingman.runner import succeeded

        said = f"Opening a new {'tab' if kind == 'page' else 'window'} in {app} (yours stays as it is)"
        aid, acting = self.events.next_id(), self.clock()
        self.events(ev.ActionStart(id=aid, said=said, tool="key", target="", point=None, model="", by="instant"))
        outcome = "not done: it did not run"
        try:
            outcome = self.runner.run(Action("key", keys=keys), Read(app, [], pid=pid, window=ww.number))
        finally:
            self.events(ev.ActionEnd(id=aid, said=said, ok=succeeded(outcome), cause="" if succeeded(outcome) else
                                     outcome, outcome=outcome, seconds=round(self.clock() - acting, 3)))

        if succeeded(outcome):
            for _ in range(20):
                try:
                    now = self.desktop.windows(pid)
                except Exception:  # noqa: BLE001
                    now = []
                if kind == "page":
                    mine = ww.number  # a new tab in the same window: the tabs he had stay his (_note_start_tabs)
                    break
                new = [w.number for w in now if w.number not in before and w.on_screen]
                if len(new) == 1:
                    mine = new[0]
                    break
                self.sleep(0.1)
        if mine is None:
            where = f" (“{_short(ww.title)}”)" if ww.title else ""
            line = (f"The {app} window that is open{where} is yours, so I did not work in it, and I could not open a "
                    f"new one. Open one and say resume, or say resume to work in the window in front then.")
            self.log(f"🪟 {line}")
            self.events(self._say_event(line))
            self._status("paused", "waiting for a window of its own")
            self.record_event({"event": "paused", "why": "own window", "kept_off": ww.title})
            self.working.number, self.working.withheld = None, True
            self.control.paused.set()
            self._paused_announced = True
            return
        self._tabs_opened[pid] = self._tabs_opened.get(pid, 0) + 1
        if kind == "page":
            ww.his_tabs = None  # read at its first look: every tab but the new one, selected
            self.log(f"   (your {app} page stays as it is: working in a new tab)")
            return
        self.log(f"   (your {app} window{f' “{_short(ww.title)}”' if ww.title else ''} stays as it is: "
                 "working in a new one)")
        self._resolved_number = mine
        self._announce_target("its own new window", opened=True)

    def _task_requests(self) -> list[str]:
        """What he asked in this task (the request, then corrections), not earlier tasks of the session."""
        task = self.skills.task
        said = [self._goal] if self._goal else []
        said += [r for r in (task.requests if task is not None else []) if r not in said]
        return said + list(self.typed)

    def _windows_before(self, action: Action) -> set | None:
        """The target app's window numbers before an action that opens a window (cmd+n), else None."""
        if (self.desktop is None or self.working.pid is None or action.kind != "key"
                or (action.keys or "").replace(" ", "").lower() != "cmd+n"):
            return None
        try:
            return {w.number for w in self.desktop.windows(self.working.pid)}
        except Exception:  # noqa: BLE001
            return None

    def _after_new_window(self, action: Action, outcome: str, before: set | None) -> None:
        """It opened a window of its own (cmd+n, any app): once that window shows, it is where it works (announced).
        Waits up to 2 s for it; one new window only, else it stays where it was."""
        from wingman.runner import succeeded

        if before is None or not succeeded(outcome) or not self.task_active:
            return
        for _ in range(20):
            try:
                new = [w.number for w in self.desktop.windows(self.working.pid) if w.number not in before
                       and w.on_screen]
            except Exception:  # noqa: BLE001
                return
            if len(new) == 1:
                self._resolved_number = new[0]
                self._announce_target("opened", opened=True)
                return
            if len(new) > 1:
                return
            self.sleep(0.1)

    def _note_start_tabs(self, read: Read) -> None:
        """The working window's tabs as they are at its first read: his (the selected one is the page it works on)."""
        ww = self.working
        if ww.his_tabs is not None or read is None or read.pid != ww.pid or read.page is None:
            return
        if ww.number is not None and read.window is not None and read.window != ww.number:
            return
        ww.his_tabs = Counter(_tab_title(e) for e in tabs_of(read) if e.value != "1")

    def _working_gone(self) -> str:
        """Why the working window cannot be worked in now ("" when it can): closed or minimised. With no window
        pinned (the app had none open, or it could not be told), the window in front is pinned now if there is one
        (announced), else it is said."""
        ww = self.working
        if self.desktop is None or ww.pid is None or not self.task_active or ww.withheld:
            return ""
        if ww.number is None:
            self._reestablish_target("its window is open now")
            return "could not be found" if ww.number is None else ""
        try:
            info = next((w for w in self.desktop.windows(ww.pid) if w.number == ww.number), None)
        except Exception:  # noqa: BLE001 - cannot tell: the read says
            return ""
        if info is None:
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
        self.recent.append(f"the window it worked in{where} {why}: waiting for the user")
        self.log(f"🪟 {line}")
        self.events(self._say_event(line))
        self._status("paused", f"the window {why}")
        self.record_event({"event": "paused", "why": "window", "detail": why})
        self.control.paused.set()
        self._paused_announced = True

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

    # --- the guard on his pages

    def _guard_pages(self, action: Action, target: Element | None, obs: Read) -> str:
        """Why an action would land on one of his pages ("" when it does not): another window of the app, or one of
        the tabs that were in the working window when it began (unless his request names it, or a tab of that title
        has appeared since). Acting in the working window's current page is always allowed."""
        ww = self.working
        if self.skills.task is None or ww.pid is None or obs.pid != ww.pid:
            return ""
        said = names(self._task_requests())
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
            if not other and action.kind in KEY_KINDS and (target is None or target.ref is None):
                try:
                    focused = self.desktop.focused(ww.pid)
                except Exception:  # noqa: BLE001 - cannot tell where a key would go
                    focused = None
                other = focused is not None and focused != ww.number
                landing = focused if other else None
            if other and not self._names_window(obs.pid, landing, said):
                return f"that is another of your windows, not the one I am working in (“{_short(ww.title)}”)"
        self._note_start_tabs(obs)
        if (ww.his_tabs and target is not None and target.role in TAB_ROLES and action.kind in POINTER_KINDS
                and target in tabs_of(obs)):
            title = _tab_title(target)
            now = Counter(_tab_title(e) for e in tabs_of(obs))
            if ww.his_tabs.get(title, 0) >= now.get(title, 0) > 0 and target.value != "1" and not named(title, said):
                if self.skills.setup_running():
                    return "that is one of your own tabs; work in the new tab"
                return f"that is one of your own tabs (“{_short(title)}”); I leave it alone"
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
            if after is None or tuple(after[1]) != tuple(shot[1]) or not _same_pixels(
                    _print(shot[0]), after[0]):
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
        said = self._pictures_said
        said.pop(name, None)
        if not read.elements and ("empty", name) not in said:
            said[("empty", name)] = True
            self.log(f"🔒 this window shows no accessibility information, so no password field can be blacked out in "
                     f"what is sent to {name}")
        return Picture(img, geo, f"the {app} window", masked, read)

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


def _inside(box: tuple, x: float, y: float) -> bool:
    bx, by, bw, bh = box
    return bx <= x <= bx + bw and by <= y <= by + bh


def _short(text: str, n: int = 50) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"
