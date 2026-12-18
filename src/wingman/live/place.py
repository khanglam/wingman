"""Where a task works, settled before anything of his is read, and how an app makes a place of the task's own
(docs/working-window.md).

- meant() (where.py): which window the request means; it fails toward asking ("ask"), and "front" needs positive
  evidence. A follow-up keeps the previous task's window ("again").
- OWN_PLACE: per app (bundle id), how the task gets a place of its own: "cmd+n" (a new document or window; for a
  browser a new window, never a tab in one of his windows), "main" (one main window over a library or a tool: it is adopted and said), or
  "ask:<why>" (it withholds and asks). An app not listed: it asks once whether to use its window (remembered per
  app), and never sends a New command there.
"""

from __future__ import annotations

import os

from wingman.live.where import FOLLOW_UP_S, Meant, app_in, app_named, meant, names  # noqa: F401
from wingman.live.yours import YoursParts
from wingman.perception import BROWSER_BUNDLES


def named_app(request: str, running, installed=()) -> str:
    """The app the request names (where.app_in: the one function for every caller)."""
    return app_in(request, running, installed)


# --- how an app makes a place of the task's own

MAIN = "main"
WINDOW_APPS = {"com.apple.Terminal", "com.googlecode.iterm2", "com.apple.finder"}  # cmd+n: a window, not a document
OWN_PLACE = {
    # documents in windows: a new one with cmd+n
    "com.apple.TextEdit": "cmd+n", "com.apple.ScriptEditor2": "cmd+n", "com.microsoft.Word": "cmd+n",
    "com.apple.mail": "cmd+n",  # a new message window: its main viewer shows his mail
    "com.microsoft.Excel": "cmd+n", "com.microsoft.Powerpoint": "cmd+n", "com.apple.Terminal": "cmd+n",
    "com.googlecode.iterm2": "cmd+n", "com.apple.finder": "cmd+n", "com.apple.Stickies": "cmd+n",
    # cmd+n is not "a new window" here, or it opens in his window
    "com.apple.Preview": "ask:Preview has no empty document of its own to open",
    "com.microsoft.VSCode": "ask:a new file there opens in your window, next to your files",
    "com.sublimetext.4": "ask:a new file there opens in your window, next to your files",
    "com.barebones.bbedit": "ask:a new document there opens in your window, next to your documents",
    "com.apple.dt.Xcode": "ask:a new file there asks for a template and a place to save it",
    "com.apple.iWork.Pages": "ask:a new document there starts with a template to choose",
    "com.apple.iWork.Numbers": "ask:a new spreadsheet there starts with a template to choose",
    "com.apple.iWork.Keynote": "ask:a new presentation there starts with a template to choose",
    # one main window over a library or a tool: adopted, and said
    "com.apple.calculator": MAIN, "com.apple.systempreferences": MAIN, "com.apple.Notes": MAIN,
    "com.apple.MobileSMS": MAIN, "com.apple.iCal": MAIN, "com.apple.reminders": MAIN,
    "com.apple.Music": MAIN, "com.apple.Photos": MAIN, "com.apple.podcasts": MAIN, "com.apple.AppStore": MAIN,
    "com.apple.Maps": MAIN, "com.apple.weather": MAIN, "com.apple.clock": MAIN, "com.apple.ActivityMonitor": MAIN,
    "com.apple.AddressBook": MAIN, "com.apple.FaceTime": MAIN, "com.apple.TV": MAIN, "com.apple.iBooksX": MAIN,
    "com.apple.Home": MAIN, "com.apple.shortcuts": MAIN, "com.tinyspeck.slackmacgap": MAIN, "com.hnc.Discord": MAIN,
    "ru.keepcoder.Telegram": MAIN, "net.whatsapp.WhatsApp": MAIN, "com.microsoft.teams2": MAIN,
    "us.zoom.xos": MAIN, "com.spotify.client": MAIN,
    # browsers: a new window of the task's own; its pages then open as tabs there (his windows are other windows)
    **{b: "cmd+n" for b in BROWSER_BUNDLES},
}


# what an adopted main window shows of his, said when it is adopted (D6); a tool's (Calculator) shows nothing of his
SHOWS = {"com.apple.Notes": "your notes", "com.apple.MobileSMS": "your conversations", "com.apple.iCal": "your calendar",
         "com.apple.reminders": "your reminders", "com.apple.Music": "your music library",
         "com.apple.Photos": "your photos", "com.apple.podcasts": "your podcasts",
         "com.apple.AddressBook": "your contacts", "com.apple.FaceTime": "your calls", "com.apple.TV": "your library",
         "com.apple.iBooksX": "your books", "com.apple.Home": "your home", "com.apple.shortcuts": "your shortcuts",
         "com.tinyspeck.slackmacgap": "your messages", "com.hnc.Discord": "your messages",
         "ru.keepcoder.Telegram": "your messages", "net.whatsapp.WhatsApp": "your messages",
         "com.microsoft.teams2": "your messages", "us.zoom.xos": "your meetings", "com.spotify.client": "your music"}


def title_is(title: str, said) -> bool:
    """The window's whole title is one of the names he gave (G1d): the name, its file name without the extension,
    or the title without the app's suffix (" - Google Chrome"); any case. Never a word of a longer title."""
    t = " ".join((title or "").lower().split())
    forms = {t, t.rsplit(" - ", 1)[0].strip(), t.rsplit(".", 1)[0].strip()}
    for name in said:
        n = " ".join(name.lower().split())
        if n and (n in forms or n.rsplit(".", 1)[0].strip() in forms and "." in n):
            return True
    return False


def own_place(bundle: str) -> str | None:
    """How app `bundle` gives the task a place of its own: "cmd+n", "main", "ask:<why>"; None for an app not in the
    table (it never sends a New command there: it asks once whether to use its window, D6)."""
    return OWN_PLACE.get(bundle)


# --- the engine's part

OWN_WAIT_S = 3.0      # a new window or tab asked for shows within this, or it is said
APPEAR_S = 1.0        # D5: a window or tab counts as the task's only if it appears this soon after its action ended
OWN_APPEAR_S = 2.0    # ... after the explicit own-place command (cmd+n)
LAUNCH_WAIT_S = 15.0  # an app launched shows its first window within this
SETTLE_WINDOWS_S = 1.0  # windows it restores at launch keep appearing for about this long
# actions after which a window of the task's may appear (polled for up to APPEAR_S): a press, a key, a choice
OPENS_WINDOWS = {"click", "double_click", "right_click", "click_at", "key", "key_down", "hold", "select"}


class PlaceParts(YoursParts):
    """Engine methods: where a task works, settled before anything of a window that was there before it is read
    (docs/working-window.md, R1-R4)."""

    def _front_window(self) -> tuple:
        """(pid, focused window number) of the app in front as he asks (aim): the window "this" points at."""
        pid = self.target_pid
        if pid is None or self.desktop is None:
            return pid, None
        try:
            return pid, self.desktop.focused(pid)
        except Exception:  # noqa: BLE001 - cannot tell
            return pid, None

    def _app_names(self) -> tuple[list[str], list[str]]:
        running = [n for n, p in self.windows.running() if p not in (self.runner.host_pid, os.getpid())] \
            if self.windows is not None else []
        try:
            installed = list(self.apps())
        except Exception:  # noqa: BLE001
            installed = []
        return running, installed

    _place_asked: dict | None = None     # the choices of the "where should I do this?" question it waits on
    _previous_place: dict | None = None  # G5f: the last task's request, place and end, for a follow-up
    _place_request = ""                    # the request whose decision the task's place is (a follow-up's: the one
    #                                        it follows)
    _meant: Meant | None = None
    _use_it: tuple | None = None           # G9: (pid, number) of a window that opened, which he may say "use it" to

    def _front_name(self) -> str:
        front_pid = self._front[0]
        return next((n for n, p in (self.windows.running() if self.windows is not None else []) if p == front_pid),
                    "") if front_pid is not None else ""

    def _follow_up_of(self) -> dict | None:
        """The previous task a follow-up may mean (G5f): ended within FOLLOW_UP_S, and its app still in front."""
        prev = self._previous_place
        if prev is None or self.clock() - prev["ended"] > FOLLOW_UP_S:
            return None
        return prev if prev["pid"] is not None and prev["pid"] == self._front[0] else None

    def _settle_start(self, text: str):
        """Decide where the task works before anything is read. The window in front, or one he names, is adopted
        (not pointed: changes there are confirmed first, yours.py); a follow-up keeps the previous task's window; a
        question that needs no window adopts none; else nothing is settled yet (withheld) and the returned function,
        run once TaskStart is out, makes the task's own place (it launches the app, opens a new document or window,
        or adopts the app's main window), or asks where."""
        running, installed = self._app_names()
        previous = self._follow_up_of()
        self._place_asked = None
        m = meant(text, running, installed, previous=previous["request"] if previous else "",
                  front_app=self._front_name())
        ww = self.working
        self._place_request = previous["request"] if m.kind == "again" else text  # whose decision this place is
        if m.kind == "again":  # the previous task's window, if it is still open; else its decision again
            if previous["number"] is not None and self._still_open(previous["pid"], previous["number"]):
                self.target_pid = previous["pid"]
                self._meant = previous["meant"]
                try:
                    ww.start_windows.setdefault(previous["pid"],
                                                {w.number for w in self.desktop.windows(previous["pid"])})
                except Exception:  # noqa: BLE001
                    pass
                self._adopt(previous["number"])  # its place only: never its made, pointed nor yes (he may have
                return None                     # typed there since)
            m = meant(previous["request"], running, installed, front_app=self._front_name())
        self._meant = m
        ww.names = m.names
        pid = self.target_pid
        front_pid, front_no = self._front
        if pid is not None:
            try:
                ww.start_windows.setdefault(pid, {w.number for w in self.desktop.windows(pid)})
            except Exception:  # noqa: BLE001
                pass
        if self._refusal:  # the window his request quotes is not open: it ends without reading anything
            self._withhold_window(pid)
            return None
        if m.kind == "none":  # a question that needs no window: none is adopted or read
            self._withhold_window(pid)
            self.recent.append("(this question needs no window: answer it from what you know, with done; to look "
                               "something up, open_url opens a window of my own)")
            return None
        if m.kind == "ask":
            self._withhold_window(pid)
            return lambda: self._ask_where(m)
        app_running = bool(m.app) and any(n.lower() == m.app.lower() for n in running)
        if m.kind in ("url", "own") and self._instant_opens(text):
            self._withhold_window(pid)  # "open <app or address>": the instant table opens it, then _retarget
            return None
        if m.why == "quit" and not app_running:  # "quit Safari" with no Safari: nothing to launch first
            self._withhold_window(pid)
            return lambda: self._end_task(f"💬 {m.app} isn't running.")
        if m.app and not app_running and m.kind not in ("url", "front"):
            self._withhold_window(pid)
            return lambda: self._launch_then_place(m.app)
        if m.kind == "front" and m.why == "front app" and not m.ui and self._is_browser(pid):
            self._withhold_window(pid)  # a browser in front named for a page: a window of its own, not his page
            return lambda: self._own_place_in(pid, making=True)
        if m.kind in ("front", "named"):
            number = self._resolved_number
            if number is None and m.kind == "named":
                number = self._window_named(pid, m.names)
            if number is None and (m.kind == "front" or not m.app):
                if pid != front_pid and front_pid is not None:  # "this" is what he looks at, not the app named:
                    pid = self.target_pid = front_pid           # that app gets its own place when it is opened
                if m.kind == "named":  # a name no window of the app has: his tab it names, or it asks (never front)
                    if front_no is not None and self._is_browser(pid):
                        self._withhold_window(pid)  # switched to (and pinned) before anything is read
                        return lambda: self._to_named_tab(pid, front_no, m.names, m.exact)
                    self._withhold_window(pid)
                    return lambda: self._ask_where(m)
                number = front_no
            if number is not None:
                self._adopt(number)
                if m.kind == "named" and self._titled_exactly(pid, number, m.exact):
                    ww.pointed.add(number)  # a window titled with the name he gave in quotes or as a file (G1d)
                return None
            if m.kind == "front":  # it cannot be told which window is in front (R6)
                self._withhold_window(pid)
                return lambda: self._ask_for_a_window(
                    f"I could not tell which {self._app_name() or 'app'} window is in front. Click the one you mean "
                    "and say resume.", "which window")
        if m.kind == "url" and not (m.app and self._is_browser(pid) and app_running):
            self._withhold_window(pid)
            return lambda: self._open_url_place(m.url or "", pid if self._is_browser(pid) else None)
        self._withhold_window(pid)
        return lambda: self._own_place_in(pid)

    def _titled_exactly(self, pid: int | None, number: int, exact) -> bool:
        if not exact or pid is None:
            return False
        try:
            return any(w.number == number and title_is(w.title, exact) for w in self.desktop.windows(pid))
        except Exception:  # noqa: BLE001
            return False

    def _still_open(self, pid: int | None, number: int) -> bool:
        if pid is None or self.desktop is None:
            return False
        try:
            return any(w.number == number for w in self.desktop.windows(pid))
        except Exception:  # noqa: BLE001
            return False

    # --- asking where (D1)

    def _ask_where(self, m) -> None:
        """Nothing says which window he means: one plain question with the concrete choices, and it waits; nothing
        is read meanwhile. The window in front is named by its app and kind only ("your open document"), never its
        title, and never offered when he said no to changing it. His answer (_answer_where) settles the place and
        the request goes on."""
        front_pid, front_no = self._front
        lead = f"I don't know an app called “{m.wanted}” on this Mac. " if m.wanted else ""
        try:
            in_front = self._frontmost()[1]
        except Exception:  # noqa: BLE001
            in_front = None
        own = (self.runner.host_pid, os.getpid())
        if (front_pid is not None and front_pid in own) or (front_pid is None and in_front in own):
            self._place_asked = {}
            self._ask_for_a_window(f"{lead}The window in front is the terminal I'm running in — tell me the app.",
                                   "where")
            return
        app = next((n for n, p in (self.windows.running() if self.windows is not None else []) if p == front_pid),
                   "") or "the app"
        try:
            bundle = self.desktop.bundle(front_pid) if front_pid is not None else ""
        except Exception:  # noqa: BLE001
            bundle = ""
        parts, choices = [], {}
        if front_pid is not None and own_place(bundle) == "cmd+n":
            noun = "window" if bundle in BROWSER_BUNDLES or bundle in WINDOW_APPS else "document"
            parts.append(f"in a new {app} {noun}")
            choices[str(len(parts))] = ("own", front_pid, None)
        if front_pid is not None and front_no is not None and front_no not in self.working.refused:
            parts.append(f"in the window in front ({app}: your open {self._what_it_holds(front_pid, front_no)})")
            choices[str(len(parts))] = ("front", front_pid, front_no)
        self._place_asked = choices
        if not parts:
            self._ask_for_a_window(f"{lead}Which app should I do this in? Tell me the app.", "where")
            return
        numbered = ", ".join(f"{i} – {p}" for i, p in enumerate(parts, 1))
        self._ask_for_a_window(f"{lead}Where should I do this? {numbered}, or tell me the app.", "where")

    def _what_it_holds(self, pid: int, number: int) -> str:
        """"page", "document" or "window": told from what the window has, never by reading what it holds."""
        if self._is_browser(pid):
            return "page"
        try:
            kind = self.desktop.content(pid, number)
        except Exception:  # noqa: BLE001
            kind = "document"
        return "document" if kind == "document" else "window"

    def _reask_where(self, why: str = "") -> None:
        """The where-question again, in one short line (a "resume", a "yes", a number it did not offer): it keeps
        waiting, and nothing is chosen for him."""
        choices = self._place_asked or {}
        options = " or ".join(f"{k}" for k in sorted(choices)) if choices else ""
        say = ("" if why else "Which one? ") + (f"Say {options}, or the app's name." if options else
                                                "Say the app's name.")
        self._ask_for_a_window(f"{why}{say}", "where")

    def _answer_where(self, text: str) -> bool:
        """His reply while the where-question waits (G6): a number it offered, "the window in front" / "this one",
        "a new one", an app's name, or "never mind" (the request ends). "yes" or a resume asks again briefly. False:
        it is not an answer but a new request, which replaces the waiting one (the caller starts it)."""
        import re

        from wingman.live.where import normalize

        choices = self._place_asked or {}
        said = normalize(text).lower().strip(" .!?")
        said = re.sub(r"^(?:(?:use|in|on|with|choose|pick|take)\s+)+|\s+(?:please|thanks|thank\s+you)$", "", said)
        said = re.sub(r"^(?:use|in|on)\s+", "", said).strip()
        if re.fullmatch(r"(?:never\s*mind|forget\s+(?:it|about\s+it)|cancel(?:\s+(?:it|that))?|no(?:pe)?(?:\s+thanks)?|"
                        r"don'?t(?:\s+bother)?|stop|nothing|none)", said):
            self._take_answer(text)
            self._end_task("💬 OK, I won't do that.")
            return True
        if re.fullmatch(r"(?:yes|yeah|yep|ok(?:ay)?|sure|fine|go\s+ahead|do\s+it|please)", said):
            self._take_answer(text)
            self._reask_where()
            return True
        pick = {"1": "1", "one": "1", "first": "1", "the first": "1", "the first one": "1", "number 1": "1",
                "2": "2", "two": "2", "second": "2", "the second": "2", "the second one": "2", "number 2": "2",
                "3": "3", "three": "3", "4": "4"}.get(said)
        by_kind = {c[0]: k for k, c in choices.items()}
        front_words = re.fullmatch(r"(?:the\s+)?(?:window\s+in\s+front|front(?:\s+(?:one|window))?|this(?:\s+one|"
                                   r"\s+window)?|here|that\s+one|in\s+front|current(?:\s+(?:one|window))?|"
                                   r"the\s+one\s+in\s+front)", said)
        new_words = re.fullmatch(r"(?:a\s+|the\s+)?new(?:\s+(?:one|window|document|doc|page))?", said)
        if pick is None and front_words:
            pick = by_kind.get("front") or "front-gone"
        if pick is None and new_words:
            pick = by_kind.get("own") or "own-gone"
        running, installed = self._app_names()
        app_said = re.sub(r"^(?:a\s+)?(?:new\s+)?|\s+(?:app|window|document|doc)$", "", said)
        app = app_named(app_said, running, installed) if pick is None else ""
        if pick is None and not app:
            from wingman.live.where import URL

            if len(said.split()) > 2 or URL.search(said):
                return False  # not an answer: a new request, which replaces the waiting one
            self._take_answer(text)  # a word or two: meant as an app it does not know
            self._reask_where(f"I don't know an app called “{normalize(text)}”. ")
            return True
        self._take_answer(text)
        if pick is not None and pick not in choices:
            if pick == "front-gone":
                why = "I won't use the window in front: you said no to changing it. " \
                    if self._front[1] in self.working.refused else "There is no window in front to use. "
            else:
                why = "That isn't one of the choices. "
            self._reask_where(why)
            return True
        self._place_asked = None
        choice = choices.get(pick or "")
        if choice is not None and choice[0] == "front":
            _, pid, number = choice
            if not self._still_open(pid, number):
                self._place_asked = {k: c for k, c in choices.items() if c[0] != "front"}
                self._ask_for_a_window("That window is closed now. Tell me the app.", "where")
                return True
            self.target_pid = pid
            try:
                self.working.start_windows.setdefault(pid, {w.number for w in self.desktop.windows(pid)})
            except Exception:  # noqa: BLE001
                pass
            self._adopt(number)
            self.working.pointed.add(number)  # he chose it in answer to the question: pointed (G1a)
            self._announce_target("you chose the window in front")
            return True
        if choice is not None and choice[0] == "own":
            self.target_pid = choice[1]
            self._withhold_window(choice[1])
            self._announce_target()
            self._own_place_in(choice[1], making=True)
            return True
        making = bool(re.search(r"\bnew\b", said)) or None
        if not any(n.lower() == app.lower() for n in running):
            self._withhold_window(self.target_pid)
            self._launch_then_place(app)
            return True
        pid = self._pid_for_app(app)
        self.target_pid = pid
        self._withhold_window(pid)
        self._announce_target()
        self._own_place_in(pid, making=making)
        return True

    def _take_answer(self, text: str) -> None:
        """His reply is an answer about where, not a correction for the model, nor new input cutting its waits."""
        self._said_seen = self._said_count
        if self.typed and self.typed[-1] == text:
            self.typed.pop()
        self.control.reset()
        self._paused_announced, self._window_asked, self._want_full = False, False, True

    def _instant_opens(self, text: str) -> bool:
        from wingman.live import instant

        try:
            hit = instant.match(text, None, self.apps) if instant.candidate(text) else None
        except Exception:  # noqa: BLE001
            hit = None
        return hit is not None and hit.kind.startswith("open")

    def _adopt(self, number: int) -> None:
        self._resolved_number = number
        self.working.mine.add(number)

    def _focused(self, pid: int | None) -> int | None:
        if pid is None:
            return None
        try:
            return self.desktop.focused(pid)
        except Exception:  # noqa: BLE001
            return None

    def _is_browser(self, pid: int | None) -> bool:
        if pid is None or self.desktop is None:
            return False
        try:
            return self.desktop.bundle(pid) in BROWSER_BUNDLES
        except Exception:  # noqa: BLE001
            return False

    def _window_named(self, pid: int | None, said) -> int | None:
        """The one window of the app whose title his request names; with several, the focused one among them."""
        from wingman.live.working_window import named

        if pid is None or not said:
            return None
        try:
            hits = [w.number for w in self.desktop.windows(pid) if named(w.title, said)]
            focused = self.desktop.focused(pid) if len(hits) > 1 else None
        except Exception:  # noqa: BLE001
            return None
        return hits[0] if len(hits) == 1 else focused if focused in hits else None

    # --- making its own place

    def _run_own(self, action, said: str, pid: int | None, app: str) -> str:
        """One action of the engine's own (launching, a new window or tab), through the ActionRunner and its checks,
        with its ActionStart / ActionEnd."""
        from wingman.live import events as ev
        from wingman.perception import Observation as Read
        from wingman.runner import succeeded

        aid, acting = self.events.next_id(), self.clock()
        self.events(ev.ActionStart(id=aid, said=said, tool=action.kind, target="", point=None, model="",
                                   by="instant"))
        outcome = "not done: it did not run"
        own = action.kind == "key" and (action.keys or "").replace(" ", "").lower() == "cmd+n" and pid is not None \
            and self.working.withheld and self.working.pid == pid and self._own_place_command(pid)
        try:
            self._own_cmd = action if own else None  # the gate lets exactly this one through (yours.py)
            outcome = self.runner.run(action, Read(app, [], pid=pid))
        finally:
            self._own_cmd = None
            self.events(ev.ActionEnd(id=aid, said=said, ok=succeeded(outcome), cause="" if succeeded(outcome) else
                                     outcome, outcome=outcome, seconds=round(self.clock() - acting, 3)))
        return outcome

    def _holds_nothing(self, pid: int, number: int) -> bool:
        """The window shows no document (a dialog, a sheet, a panel); cannot be told: it may hold his."""
        try:
            return self.desktop.content(pid, number) == ""
        except Exception:  # noqa: BLE001
            return False

    def _own_place_command(self, pid: int) -> bool:
        """cmd+n is this app's command for a new document or window of the task's own (OWN_PLACE), which adds
        nothing to his library and changes none of his windows."""
        try:
            return own_place(self.desktop.bundle(pid)) == "cmd+n"
        except Exception:  # noqa: BLE001 - cannot tell: not let through
            return False

    def _launch_then_place(self, app: str) -> None:
        """The app his request names is not running: it is launched, its first window waited for (F14), and the
        windows it shows by itself at launch are his (restored documents); then its own place is made."""
        from wingman.actions import Action
        from wingman.runner import succeeded

        outcome = self._run_own(Action("open_app", app=app), f"Opening {app}", None, app)
        if not succeeded(outcome) or not self.task_active:
            return
        pid, deadline = None, self.clock() + LAUNCH_WAIT_S
        while pid is None and self.clock() < deadline and not self._input_waiting():
            pid = self._pid_for_app(app)
            if pid is None:
                self.sleep(0.2)
        if pid is None:
            if self._input_waiting():
                self._stopped_waiting(f"for {app} to start")
                return
            self._ask_for_a_window(f"I opened {app}, but it did not start. Open it and say resume.", "launching")
            return
        self.target_pid = pid
        self._withhold_window(pid)  # nothing of it is read until its own place is made
        numbers = self._windows_appearing(pid, deadline)
        if self._input_waiting():
            self._stopped_waiting(f"for {app}'s first window")
            return
        self.working.start_windows[pid] = numbers  # shown at launch, not after an action of its own: his
        self._own_place_in(pid, launched=True)

    def _on_screen(self, pid: int, number: int) -> bool:
        try:
            return any(w.number == number and w.on_screen for w in self.desktop.windows(pid))
        except Exception:  # noqa: BLE001 - cannot tell: not used
            return False

    def _input_waiting(self) -> bool:
        """A wait of its own (a launch, a new window or tab) stops between polls when he stopped the task or typed or
        said something meanwhile (not the panel's resume or model menu): the engine's thread takes it next (a typed
        "stop" too)."""
        return self.control.killed.is_set() or self._said_count > self._said_seen

    def _stopped_waiting(self, what: str) -> None:
        """A wait of its own was cut short by his input: said in one line, and the task waits for him (nothing of a
        window of his is used meanwhile: still withheld)."""
        if self.control.killed.is_set():
            return
        self._ask_for_a_window(f"I stopped waiting {what} to take what you said. Say resume to work in the window in "
                               "front, or say which window to use.", "waiting for you")

    def _windows_appearing(self, pid: int, deadline: float) -> set:
        """The app's window numbers once its first window shows and no more appear for SETTLE_WINDOWS_S (or the
        deadline passes)."""
        seen, quiet_from = set(), None
        while self.clock() < deadline and not self._input_waiting():
            try:
                now = {w.number for w in self.desktop.windows(pid)}
            except Exception:  # noqa: BLE001
                now = set()
            if now != seen:
                seen, quiet_from = now, self.clock()
            elif seen and self.clock() - quiet_from >= SETTLE_WINDOWS_S:
                break
            self.sleep(0.2)
        return seen

    def _own_place_in(self, pid: int | None, launched: bool = False, making: bool | None = None) -> None:
        """The task's own place in app `pid` by the app's own means (OWN_PLACE): for a request that makes something
        (making; by default the request's creation intent), a new document or window, waited for until it is seen
        (R3); else the app's main window, adopted and said (a browser still gets a new window of its own unless the
        request acts on what it shows or quits it); or it says why it cannot and waits. An adopted window is not
        pointed: the first change there is confirmed (yours.py)."""
        from wingman.actions import Action

        app = self._app_name() or "the app"
        if pid is None:
            self._ask_for_a_window("There is no app to work in. Open one and say resume.", "no app")
            return
        try:
            bundle = self.desktop.bundle(pid)
            windows = [w for w in self.desktop.windows(pid) if w.on_screen]
        except Exception:  # noqa: BLE001
            bundle, windows = "", []
        m = self._meant
        if making is None:
            making = m.creates if m is not None else True
        how = own_place(bundle)
        if not making and how is not None and how != MAIN:
            browser_page = bundle in BROWSER_BUNDLES and not (m is not None and (m.ui or m.why == "quit"))
            how = how if browser_page else MAIN  # its main window: never a new document for a non-making request
        focused = self._focused(pid)
        if how is None:  # not in the table (D6): no "New" command (it may make an item in his library); asked once
            use = self._app_choice(bundle, app, "use_window", f"I haven't worked in {app} before. Use its window?")
            if not use:
                self._ask_for_a_window(f"You told me not to work in {app}'s window. Point me at a window and say "
                                       "resume, or tell me another app.", "waiting for a window of its own")
                return
            how = MAIN
        if how == MAIN:
            number = focused if focused is not None else (windows[0].number if len(windows) == 1 else None)
            if number is None or number in self.working.refused:
                self._ask_for_a_window(f"{app} shows no window I can work in. Open its window and say resume.",
                                       "no window")
                return
            self._adopt(number)
            whose = f"{app}'" if app.endswith("s") else f"{app}'s"
            if own_place(bundle) == MAIN or bundle not in OWN_PLACE:
                shows = SHOWS.get(bundle) or ("" if bundle in OWN_PLACE else "whatever it shows of yours")
                line = (f"Working in {whose} main window; it shows {shows}." if shows else
                        f"Working in {whose} main window: it is the only one it has.")
            else:
                line = f"Working in your {app} window in front; I'll ask before changing anything in it."
            self.log(f"🪟 {line}")
            from wingman.live import events as ev

            self.events(ev.Say(text=line))
            self._announce_target("its main window")
            return
        if how.startswith("ask:"):
            self._ask_for_a_window(f"I do not work in your {app} windows unless you point at one, and I cannot open a "
                                   f"new one of my own here: {how[4:]}. Open a new one and say resume, or say which "
                                   "window to use.", "waiting for a window of its own")
            return
        said = f"Opening a new window in {app} (yours stay as they are)"
        before = self._place_snapshot(pid)
        outcome = self._run_own(Action("key", keys="cmd+n"), said, pid, app)
        self._find_new_place(pid, before, outcome, launched)

    def _open_url_place(self, url: str, pid: int | None) -> None:
        """A web address: in a running browser, a new window of the task's own first (cmd+n, R3), then the page in a
        tab there (open_url goes to the browser's most recent window: that one; it must be seen there). No browser
        running: open_url launches one, and only a lone new tab in a lone window can be told for the task's (R2)."""
        from wingman.actions import Action

        if pid is not None and not self._is_browser(pid):
            pid = None
        if pid is not None:
            self._own_place_in(pid)
            if self.working.withheld or self.working.pid != pid or not self.task_active:
                return  # no window of its own appeared: it said so and waits
            if not url:  # a site named with no address: its own new window is the place
                return
            self._open_in_working(url, f"Opening {url} in my window")
            return
        if not url:
            self._ask_for_a_window("Which address should I open? Say it and I will open it in a window of my own.",
                                   "address")
            return
        before = self._browsers_snapshot()
        # the one thing that opens it: open_url (browsers.open_in), in a new tab of the task's browser; here the tab
        # is only found
        outcome = self._run_own(Action("open_url", url=url), f"Opening {url}", pid, "")
        opened = self._url_opened()
        pid = opened.receiver if opened is not None else None  # the process seen showing the page, never a guess
        ww = self.working
        if ww.number is not None and not ww.withheld and ww.pid is not None and pid != ww.pid and pid is not None:
            self._follow_page(opened, {}, outcome)  # its own window was made in another process: not followed
            return
        if pid is not None and ww.pid == pid and ww.number is not None and not ww.withheld:
            self._follow_page(opened, before.get(pid) or {}, outcome)  # a running browser: its own window was made
            return
        if pid in (self.runner.host_pid, os.getpid()) or not self._is_browser(pid):
            pid = None
        if pid is not None:
            self.target_pid = pid
            self._withhold_window(pid)
        self._find_new_place(pid, before.get(pid) or {}, outcome, launched=pid not in before, opened=opened)

    def _url_browser(self, action, obs) -> int | None:
        """The running browser an open_url will go to, as the executor decides (the target app when it is a browser,
        else the task's browser, else the one that handles the address); None when none is running or it cannot be
        told."""
        ex = getattr(self.runner, "executor", None)
        if obs.pid is not None and self._is_browser(obs.pid):
            return obs.pid
        task_browser = getattr(ex, "task_browser", None)
        if task_browser is not None:
            return task_browser
        browsers = getattr(ex, "browsers", None)
        try:
            handlers = browsers.handlers(action.url or "") if browsers is not None else []
        except Exception:  # noqa: BLE001 - cannot tell
            handlers = []
        running = [p for _, p in (self.windows.running() if self.windows is not None else [])]
        found = next((p for p in handlers if p in running and self._is_browser(p)), None)
        if found is None and browsers is None:  # where addresses go cannot be asked: the one browser running
            alone = [p for p in running if self._is_browser(p)]
            found = alone[0] if len(alone) == 1 else None
        return found

    def _window_for_url(self, action, obs) -> str:
        """Before an open_url (any brain, mid-task): its page must land in a window of the task's. In a running
        browser where the task has no window yet, a new window of its own is made first (R3), so the page opens there
        (the browser's most recent window), never as a tab in one of his windows. "" when it may go; else why not."""
        if self.desktop is None or self._settling_url:
            return ""
        pid = self._url_browser(action, obs)
        ww = self.working
        if pid is None or (ww.pid == pid and ww.number is not None and not ww.withheld):
            return ""
        self._settling_url = True
        try:
            self.target_pid = pid
            self._withhold_window(pid)
            self._own_place_in(pid)
        finally:
            self._settling_url = False
        if ww.withheld or ww.pid != pid:
            return "wait until I have a window of my own in the browser: the page was not opened in one of yours"
        return ""

    def _open_in_working(self, url: str, said: str) -> None:
        """Open `url` with the task's own window pinned in its browser: the page must show in that window (a new tab
        there, found by identity, or the window open_url names); anywhere else it is not followed (_follow_page)."""
        from wingman.actions import Action

        ww = self.working
        before = self._place_snapshot(ww.pid)
        outcome = self._run_own(Action("open_url", url=url), said, ww.pid, "")
        self._follow_page(self._url_opened(), before, outcome)

    def _follow_page(self, opened, before: dict, outcome: str) -> bool:
        """After open_url with a working window in a browser: the page counts only where the working window is (the
        process and window open_url saw it in, else a new tab of the working window seen by identity); a page that
        appeared in another window (one of his) is not followed, and that is said. True if it is in the working
        window."""
        from wingman.runner import succeeded

        ww = self.working
        if not succeeded(outcome):
            return False
        pid, number = (opened.receiver, opened.number) if opened is not None else (ww.pid, None)
        if ww.number is not None and not ww.withheld and pid == ww.pid and number in (None, ww.number):
            found = None
            for _ in range(int(OWN_WAIT_S / 0.1)):
                found = self._new_tab_or_window(ww.pid, before, only=ww.number)
                if found is not None or self._input_waiting():
                    break
                self.sleep(0.1)
            if found is not None and self._his_input_since(before):
                found = None  # he did something meanwhile: the tab may be his (D5)
            if found is not None or number == ww.number:
                if found is not None and found[1] is not None:
                    ww.own_tab(*found[1])  # a tab of the task's (in its own window none is his)
                    self._tabs_opened[ww.pid] = self._tabs_opened.get(ww.pid, 0) + 1
                self._resolved_number = ww.number  # the same window: never re-pinned from the focused one
                ww.loaded.add(ww.number)  # its own page is there now (D7)
                self._announce_target("the page it opened")
                return True
            if self._input_waiting():
                self._stopped_waiting("for the page in my window")
                return False
        where = "in another window, not the one I am working in" if pid == ww.pid else "in another app"
        line = (f"Say resume to carry on in my window: the page opened {where}, so I did not follow it there "
                "(your windows stay as they are).")
        self.log(f"🪟 {line}")
        self.recent.append(f"the page opened {where}: not followed")
        return False

    def _place_snapshot(self, pid: int | None, only: int | None = None) -> dict:
        """The app's window numbers and each window's tabs (by element; only window `only`'s when given), before
        an action that may open one."""
        if pid is None or self.desktop is None:
            return {}
        try:
            windows = self.desktop.windows(pid)
        except Exception:  # noqa: BLE001
            return {}
        import time

        tabs = {}
        if self._is_browser(pid):
            for w in windows if only is None else [w for w in windows if w.number == only]:
                try:
                    tabs[w.number] = [t.ref for t in self.desktop.tabs(pid, w.number) or []]
                except Exception:  # noqa: BLE001
                    tabs[w.number] = []
        return {"windows": {w.number for w in windows}, "tabs": tabs, "t0": time.monotonic(), "c0": self.clock()}

    def _his_input_since(self, before: dict) -> bool:
        """He typed, clicked or moved the mouse since the snapshot `before` was taken (D5)."""
        unobserved = getattr(self.control, "unobserved", None)
        if unobserved is not None and unobserved(before.get("t0", 0.0)):
            return True  # his input cannot be seen (the watcher is off): it may have been his
        return getattr(self.control, "last_user_input", 0.0) >= before.get("t0", float("inf"))

    def _new_tab_or_window(self, pid: int, before: dict, only: int | None = None) -> tuple | None:
        """(window number, its new selected tab or None): a window not there before, or a selected tab that was not
        in that window before (by element, never by title); None when none shows (yet). only: a new tab in that
        window only."""
        try:
            windows = [w for w in self.desktop.windows(pid) if w.on_screen]
        except Exception:  # noqa: BLE001
            return None
        if "windows" not in before:  # nothing known from before (a browser launched by the address): only one
            if len(windows) != 1 or not self._is_browser(pid):  # window holding one tab can be told to be the
                return None                                      # task's; restored windows and tabs are his
            try:
                tabs = self.desktop.tabs(pid, windows[0].number) or []
            except Exception:  # noqa: BLE001
                tabs = []
            if len(tabs) == 1 and tabs[0].selected:
                return windows[0].number, (0, tabs[0].ref), []
            return None
        new = [w.number for w in windows if w.number not in before.get("windows", set())]
        if only is not None:
            new, windows = [], [w for w in windows if w.number == only]
        if len(new) > 1:
            focused = self._focused(pid)
            new = [focused] if focused in new else []
        browser = self._is_browser(pid)
        for number in new or [w.number for w in windows if browser]:
            if not browser:
                return number, None, []
            try:
                tabs = self.desktop.tabs(pid, number) or []
            except Exception:  # noqa: BLE001
                tabs = []
            had = before.get("tabs", {}).get(number, [])
            fresh = [t for t in tabs if t.selected and not any(t.ref == r for r in had)]
            if fresh:
                return number, (tabs.index(fresh[0]), fresh[0].ref), [
                    (i, t.ref) for i, t in enumerate(tabs) if t is not fresh[0]]
            if number in new and not tabs:
                return number, None, []
        return None

    def _app_choice(self, bundle: str, app: str, key: str, question: str) -> bool:
        """What he said for this app (memory.CapabilityStore, per app under the home folder), asked once through the
        confirmation he answers and remembered; shown and forgotten with the app's input methods (`wingman memory`)."""
        from wingman.memory import CapabilityStore

        store = getattr(self.runner, "capabilities", None)
        if store is None and getattr(self.s, "home", None) is not None:
            store = CapabilityStore(self.s.home)
        said = store.choice(bundle, key) if store is not None else None
        if said is None:
            self.log(f"✋ {question}")
            confirm = self.runner.confirm
            answer = confirm(question, "it decides what of yours I may see in this app")
            # only his own yes or no is remembered (G7): never a timeout ("not now": asked again next time), nor an
            # answer from a run whose confirmations answer themselves (the bench, a dry run, tests)
            if (store is not None and answer is not None and getattr(confirm, "asks_him", False)
                    and getattr(self.runner, "mode", "drive") != "dry_run"):
                store.set_choice(bundle, app, key, bool(answer))
            said = bool(answer)
        return said

    def _find_new_place(self, pid: int | None, before: dict, outcome: str, launched: bool = False,
                        opened=None) -> None:
        """Wait until the new window or tab the task asked for is seen (bounded), and work there; else say so in one
        line and wait (R3). opened: open_url's outcome (executor.Opened), which already saw the page appear: when the
        new tab cannot be told apart here, the window it names is worked in (work_in_opened)."""
        from wingman.runner import succeeded

        app = self._app_name() or "the app"
        found = None
        if pid is not None and succeeded(outcome):
            deadline = self.clock() + (LAUNCH_WAIT_S if launched else OWN_APPEAR_S)
            while (found is None and self.clock() < deadline and self.task_active
                   and not self._input_waiting()):
                found = self._new_tab_or_window(pid, before)
                if found is None:
                    self.sleep(0.1)
        if found is None and self._input_waiting():
            self._stopped_waiting("for my new window or tab")
            return
        if found is not None and self._his_input_since(before):
            self._ask_for_a_window(f"You used the keyboard or mouse while I opened my window in {app}, so I cannot "
                                   "tell the new window is mine and I did not use it. Say resume to work in the window "
                                   "in front, or say which window to use.", "waiting for a window of its own")
            return
        if found is None and opened is not None and opened.number is not None and pid is not None \
                and opened.receiver == pid and self._on_screen(pid, opened.number):
            self.work_in_opened(opened.number, opened.window)  # the window open_url saw showing the page
            return
        if found is None:
            self._ask_for_a_window(f"I asked {app} for a new window or tab of my own and none appeared, so I did not "
                                   "work in yours. Open one and say resume, or say which window to use.",
                                   "waiting for a window of its own")
            return
        number, tab = found[0], found[1]
        ww = self.working
        ww.mine.add(number)
        self._tabs_opened[pid] = self._tabs_opened.get(pid, 0) + 1
        self._resolved_number = number
        self._announce_target("its own new tab" if tab is not None else "its own new window", opened=tab is None)
        new_window = tab is None or "windows" not in before or number not in before["windows"]
        if new_window:
            ww.made.add(number)  # a window the task made: none of its tabs is ever his
            if opened is not None:
                ww.loaded.add(number)  # the page open_url opened shows in it
        if tab is not None:
            ww.his_tabs = [] if number in ww.made else found[2]  # else every other tab is his
            ww.own_tab(*tab)
        if new_window:
            self.log(f"   (your {app} windows stay as they are: working in a new one)")
        else:
            self.log(f"   (your {app} tabs stay as they are: working in a new tab)")

    def _to_named_tab(self, pid: int, number: int, said, exact=()) -> None:  # pinned only once switched
        """His request names one of his tabs ("my YouTube tab"): it is selected (by the tab strip alone, nothing of
        a page read) and the task works there; not found, it says so and waits."""
        from wingman.actions import Action
        from wingman.live.working_window import named
        from wingman.perception import Element, Observation as Read
        from wingman.runner import succeeded

        app = self._app_name() or "the browser"
        try:
            tabs = self.desktop.tabs(pid, number) or []
        except Exception:  # noqa: BLE001
            tabs = []
        hits = [(i, t) for i, t in enumerate(tabs) if named(t.title, said)]
        if len(hits) != 1:
            self._ask_for_a_window(f"I could not find {'that tab' if not hits else 'which of those tabs you mean'} in "
                                   f"{app}. Switch to it and say resume.", "which tab")
            return
        i, tab = hits[0]
        if not tab.selected:
            x, y, w, h = tab.box
            el = Element(1, "AXRadioButton", tab.title, "0", x, y, w, h, ref=tab.ref)
            outcome = self.runner.run(Action("click", element=1),
                                      Read(app, [el], pid=pid, window=number, content=0, page=True))
            if not succeeded(outcome):
                self._ask_for_a_window(f"I could not switch to that tab in {app}. Switch to it and say resume.",
                                       "which tab")
                return
        self._adopt(number)
        if title_is(tab.title, exact):
            self.working.pointed.add(number)  # a tab titled with the name he gave in quotes (G1d)
        self._announce_target("the tab you named")
        self.working.own_tab(i, tab.ref)
        self.working.his_tabs = [(j, t.ref) for j, t in enumerate(tabs) if j != i]

    def _point_at_front(self, why: str) -> None:
        """He points at the window in front (he showed it how there): that window becomes the working window,
        announced; one that cannot be told is not (R6)."""
        self.aim()
        pid = self.target_pid
        number = self._focused(pid) if self.desktop is not None else None
        if self.desktop is not None and number is None:
            self._withhold_window(pid)
            self._ask_for_a_window(f"I could not tell which {self._app_name() or 'app'} window you are in. Click it "
                                   "and say resume.", "which window")
            return
        if number is not None:
            self._adopt(number)
            self.working.pointed.add(number)  # he showed it there: pointing (D4)
        self._announce_target(why)

    @staticmethod
    def window_context(pid: int) -> tuple[str, str, str]:
        from wingman.perception import window_context

        return window_context(pid)

    def _front_place(self, pid: int) -> tuple[str, str]:
        """(app, site) of the app's window in front, for a lesson: from its name, its title and (a browser) its page's
        address, never a read of what the window holds (D8)."""
        from wingman.lessons import host_of, site_of

        app = next((n for n, p in (self.windows.running() if self.windows is not None else []) if p == pid), "") \
            or self._app_name()
        if self._is_browser(pid):
            return app, host_of(self.window_context(pid)[2])
        titles = self.windows.titles(pid)[:1] if self.windows is not None else []
        return app, site_of(None, titles[0] if titles else "")

    def _read_front(self, pid: int):
        """A read of the app's focused window, not the pinned one: for what he points at by being there ("remember
        ...", what he shows it)."""
        return getattr(self.observer, "_inner", self.observer).observe(vision=False, pid=pid)

    # --- windows that appear during the task (R4)

    def _before_action(self, action) -> dict | None:
        """What may change with one of the task's actions, taken before it: for open_url, every running browser's
        windows and tabs; for open_app, the apps running; else the target app's windows (and the working window's
        tabs)."""
        ww = self.working
        if self.desktop is None or action.kind == "wait":
            return None
        if action.kind == "open_url":
            return {"browsers": self._browsers_snapshot()}
        if action.kind == "open_app":
            return {"running": {n.lower() for n in self._app_names()[0]}}
        if ww.pid is None or ww.withheld:
            return None
        return self._place_snapshot(ww.pid, only=ww.number)

    def _browsers_snapshot(self) -> dict:
        """pid -> _place_snapshot, for every running browser."""
        out = {}
        for _, pid in (self.windows.running() if self.windows is not None else []):
            if self._is_browser(pid):
                out[pid] = self._place_snapshot(pid)
        return out

    def _after_action(self, action, outcome: str, before: dict | None) -> None:
        """A window of the app that appeared after the task's action is the task's (a dialog, a sheet, a compose
        window, a new document) only if (D5) it appeared within APPEAR_S of the action's end (OWN_APPEAR_S after
        cmd+n), he gave no input between the action's start and then, and it is the focused one: then it is where
        the task works while it is open (said once), and the window it came from is kept to go back to. After any
        action that can open a window, the app's windows are polled until one such window shows or the bound
        passes (a dialog 300 ms after a click is the task's). Any other new window is not the task's: not read,
        captured or acted in, and noted as one it cannot be sure of (said if an action meets it). A long action
        (typing a long text) does not widen the interval: what is new when it ends may have appeared at any time
        during it. A tab that appeared in the working window is the task's on the same terms; else his."""
        from wingman.runner import succeeded

        ww = self.working
        if (before is None or "windows" not in before or not succeeded(outcome) or not self.task_active
                or ww.pid is None):
            return
        own_cmd = action.kind == "key" and (action.keys or "").replace(" ", "").lower() == "cmd+n"
        bound = OWN_APPEAR_S if own_cmd else APPEAR_S
        may_open = action.kind in OPENS_WINDOWS
        ended = self.clock()
        his_input = lambda: self._his_input_since(before)  # noqa: E731
        long_action = ended - before.get("c0", ended) > bound
        stale: set = set()
        mine, first, new = None, True, []
        while True:
            try:
                windows = [w for w in self.desktop.windows(ww.pid) if w.on_screen]
            except Exception:  # noqa: BLE001
                return
            new = [w for w in windows if w.number not in before.get("windows", set()) and w.number not in stale]
            if first and long_action:
                stale, new = {w.number for w in new}, []  # there when a long action ended: when it came is not known
            first = False
            if his_input():
                ww.unsure.update(w.number for w in new)
                return  # he did something meanwhile: what appeared may be his
            focused = self._focused(ww.pid)
            mine = next((w for w in new if w.number == focused), None)
            if mine is not None or not may_open or self.clock() - ended >= bound or not self.task_active:
                break
            self.sleep(0.1)  # a window its action opens may show a moment later
        ww.unsure.update(stale)
        if mine is not None and mine.number != ww.number:
            ww.mine.add(mine.number)
            if self._holds_nothing(ww.pid, mine.number):
                ww.appeared.add(mine.number)  # the task made it (D5), and it shows no document: changed unasked
            #  a window holding a document (his file the action opened) is worked in, but asked about first
            if ww.number is not None:
                ww.came_from.append((ww.number, ww.title))
            self._resolved_number = mine.number
            what = f"the “{mine.title}” window" if mine.title else "the window it opened"
            self.log(f"   (working in {what} while it is open)")
            self._announce_target("a window it opened", opened=True)
            return
        ww.unsure.update(w.number for w in new)
        if ww.number is not None and ww.his_tabs is not None and ww.number in before.get("tabs", {}):
            try:
                tabs = self.desktop.tabs(ww.pid, ww.number) or []
            except Exception:  # noqa: BLE001
                tabs = []
            had = before["tabs"][ww.number]
            fresh = [(i, t.ref) for i, t in enumerate(tabs) if t.selected and not any(t.ref == r for r in had)]
            if fresh and not long_action and not his_input():
                ww.own_tab(*fresh[0])
