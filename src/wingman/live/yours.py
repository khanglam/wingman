"""What of his a task may change, and when it asks first (docs/working-window.md, "The gate").

In a window that is his, every action is a change except reading, scrolling and waiting. Before the first change in
a task to a window it asks once for that window ("I'm about to type into your open document in TextEdit. OK?"),
unless the window is exempt. A window is exempt only by an act, never by words: the task made it (a window of its
own new-window command, a sheet of one, a panel-free window its action opened in an app where it has one); he chose
it answering Wingman's own question about it ("Use its window?", "use it"); "watch me"; a harness's pin; a short
list of tools (EXEMPT_APPS, standard windows only). A yes covers that window (in a browser: that window and the tab
in front) for this task. A no ends the task. Whatever cannot be told counts as his.

It sits in ActionRunner.run (runner.write_gate), and every action of every caller goes through that (tests/
test_no_bypass.py checks the source). The one action it lets through unasked is the engine's own command for a new
window of its own (place._run_own), sent while nothing of his is the target.
"""

from __future__ import annotations

import re

from wingman.actions import Action
from wingman.perception import Element, Observation
from wingman.safety import action_words, keys_of, needs_confirmation

# tools that hold nothing of his: changes in their standard windows are not asked about (by bundle id)
EXEMPT_APPS = frozenset({"com.apple.calculator", "com.apple.Dictionary", "com.apple.Chess"})
# apps whose new window of its own still shows his things: a Finder window his files, a Terminal his shell, a new
# message sends as him; a window the task opens there is never "made" (place._find_new_place)
MADE_BUT_HIS = frozenset({"com.apple.finder", "com.apple.Terminal", "com.googlecode.iterm2", "com.apple.mail"})
# what changes nothing: reading, scrolling, waiting (and actions that act in no window: the place rules cover them)
NOT_CHANGES = frozenset({"scroll", "wait", "look", "read", "done", "ask_user", "open_app", "open_url"})
KEY_KINDS = frozenset({"key", "key_down", "key_up", "hold"})
KEYLESS_KINDS = KEY_KINDS | {"type"}  # with no element: they land in the window that has the keyboard
HELD_KINDS = frozenset({"key_down", "key_up", "hold"})
# The one list of commands that act on every window of the app, not only the one with the keyboard: what each does,
# as words for the question. BEYOND: it acts on other apps or the whole Mac too, so it is always asked about.
BEYOND = "beyond"
APP_WIDE_KEYS = {frozenset({"cmd", "q"}): "quit", frozenset({"cmd", "opt", "w"}): "close every window of",
                 frozenset({"cmd", "h"}): "hide every window of",
                 frozenset({"cmd", "opt", "m"}): "minimize every window of",
                 frozenset({"cmd", "opt", "h"}): BEYOND}
APP_WIDE_MENU = re.compile(r"^(hide others|quit|close all|hide|minimize all|log out|restart|shut down)\b")
MENU_WORDS = {"hide others": BEYOND, "quit": "quit", "close all": "close every window of",
              "hide": "hide every window of", "minimize all": "minimize every window of", "log out": BEYOND,
              "restart": BEYOND, "shut down": BEYOND}
# keys that are a change wherever they land, asked about every time: reopening a closed tab brings back his tab
ALWAYS_ASK_KEYS = {frozenset({"cmd", "shift", "t"}): "reopen a tab you closed in"}
MENU_ROLES = {"AXMenuItem", "AXMenuBarItem", "AXMenuButton"}
FOCUS_TTL_S = 0.25  # which window has the keyboard (and its front tab) is read again after this, or after a decision
WHY_ASKED = "this window was open before I started, so it may hold your work"
NO_KEY_WINDOW = "I can't tell which window has the keyboard, so I'm not pressing keys there"
SHUT = "you said no (or did not answer) in this task, so I change nothing more until you ask for something new"
NO_TASK = "no task is running, so I change nothing"


def combo(keys: str | None) -> frozenset:
    return frozenset(keys_of(keys).split("+"))


def app_wide(action: Action, target: Element | None) -> str:
    """What `action` does to every window of its app, as words for the question ("quit", "close every window of"),
    BEYOND when it acts on other apps or the whole Mac too, or "" when it is not one of APP_WIDE_KEYS / APP_WIDE_MENU
    (a key with no element, or a menu item by its label)."""
    if action.kind in KEY_KINDS:  # a shortcut acts on the app whatever element it is aimed at
        return APP_WIDE_KEYS.get(combo(action.keys), "")
    if target is not None and target.role in MENU_ROLES and action.kind not in NOT_CHANGES:
        m = APP_WIDE_MENU.match(" ".join((target.label or "").split()).lower())
        return MENU_WORDS[m.group(1)] if m else ""
    return ""


def changes(action: Action, target: Element | None) -> str:
    """How `action` would change the window it lands in, as words for the question ("type into"), or "" when it
    changes nothing: only reading, scrolling (AXScrollToVisible too: runner.scroll_to sends a scroll) and waiting."""
    return "" if action.kind in NOT_CHANGES else action_words(action, target)


class YoursParts:
    """Engine methods for the gate on changes to his windows and pictures of them off the Mac."""

    _own_cmd = None  # place._run_own: the engine's own new-window command being run (the gate lets it through)
    _gate_shut = False  # he said no, or a question went unanswered: nothing more acts until a new task starts
    _bare_run = False  # a Reactive decision of a run with no task (engine_frames._run_decision; tests only)

    # --- pictures for models off the Mac (D7): one function for the text brain's pictures and the Reactive frames

    def _cloud_frame_why(self, pid: int | None, read, img, geo, box: tuple) -> str:
        """Why a picture of the working window must not go to a model off the Mac ("" when it may); when it may,
        `img` has the tab strip of a window with his tabs and the bookmarks bar blacked out. engine_frames (the
        Reactive frames) and working_window.picture_for both call this, so the rules are the same."""
        if read is None and self._is_browser(pid):
            return "there is no read of the window to black out the bookmarks bar"
        return (self._cloud_window_why(pid, read) or self._mask_his_tabs(img, read, geo, box)
                or self._mask_bookmarks(img, read, geo, box))

    def _cloud_window_why(self, pid: int | None, read) -> str:
        """Why a picture of the working window must not go to a model off the Mac ("" when it may). A window the
        task made: once its own page has loaded (a new browser window shows his start page). Any other window
        (his, pointed at or not, or one that cannot be told): only for an app he allowed (asked once, remembered per
        app), and in a browser only once its tab strip was located (to black it out)."""
        ww = self.working
        if self.desktop is None:
            return ""
        number = ww.number if pid == ww.pid and not ww.withheld else None
        if pid is None or number is None:
            return "which window it is cannot be told, and the whole screen is never sent"
        browser = self._is_browser(pid)
        if number in ww.made:
            if browser and number not in ww.loaded:
                return "my new window has not loaded my page yet, and its start page shows things of yours"
            return ""
        if number in ww.appeared and not browser:
            return ""  # a window the task made (a dialog of its own window)
        bundle = self._bundle(pid)
        app = self._app_name() or "the app"
        if not self._app_choice(bundle, app, "cloud_view", f"May I send pictures of your {app} windows to models "
                                f"that run off this Mac? I'll remember this for {app}."):
            return f"you have not allowed pictures of your {app} windows for models off this Mac"
        if browser and number not in ww.strip_seen:
            return "its tab strip was never located, so the titles of your tabs could not be blacked out"
        return ""

    def _mask_bookmarks(self, img, read, geo, box: tuple) -> str:
        """A browser window's bookmarks bar blacked out on `img` (D7); why not to send at all when the browser's own
        bar is not in the read ("" when it may go)."""
        from wingman.live.working_window import bookmarks_bar

        if read is None or read.page is None:
            return ""
        bar = bookmarks_bar(read)
        if bar is False:
            return "the browser's own bar is not in the read, so your bookmarks could not be blacked out"
        if bar:
            from PIL import ImageDraw

            x0, y0 = geo.to_image(box[0], bar[1])
            x1, y1 = geo.to_image(box[0] + box[2], bar[1] + bar[3])
            ImageDraw.Draw(img).rectangle([x0, y0 - 2, x1, y1 + 2], fill=(0, 0, 0))
        return ""

    # --- what is true now, read at most every FOCUS_TTL_S (held keys at a game's rate do no read per key)

    def _now(self, what: tuple, read, fresh: bool = False):
        """read(), or (not fresh) its answer from less than FOCUS_TTL_S ago; None when it raises (cannot be told).
        Only held keys take the answer from before: every other action reads afresh."""
        seen = self.__dict__.setdefault("_seen", {})
        hit, now = seen.get(what), self.clock()
        if not fresh and hit is not None and now - hit[1] < FOCUS_TTL_S:
            return hit[0]
        try:
            value = read()
        except Exception:  # noqa: BLE001 - cannot be told
            value = None
        seen[what] = (value, now)
        return value

    def _forget_now(self) -> None:
        """A decision changed (a yes, a no, a window of the task's own opened): everything is read again."""
        self.__dict__["_seen"] = {}

    def _bundle(self, pid: int | None) -> str:
        if pid is None or self.desktop is None:
            return ""
        return self._now(("bundle", pid), lambda: self.desktop.bundle(pid)) or ""

    def _key_window(self, pid: int | None, held: bool = False) -> int | None:
        """The window of app `pid` that has the keyboard now; None when it cannot be told. For held keys only, a
        focus that cannot be read is the window focused at the last read that could, if that one is exempt."""
        if pid is None or self.desktop is None:
            return None
        ww = self.working
        number = self._now(("focused", pid), lambda: self.desktop.focused(pid), fresh=not held)
        if number is not None:
            ww.key_window = (pid, number)
            return number
        last = ww.key_window
        if held and last is not None and last[0] == pid and last[1] not in ww.refused and self._exempt(pid, last[1],
                                                                                                    held):
            return last[1]
        return None

    def _front_of(self, pid: int | None, number, held: bool = False) -> tuple | None:
        """(position, element) of the selected tab in browser window `number` (None: not a browser, or no tab strip
        read, or none selected; the element is None when the tab has none: then a yes cannot be kept for it)."""
        if not self._is_browser(pid) or not isinstance(number, int):
            return None
        tabs = self._now(("tabs", pid, number), lambda: self.desktop.tabs(pid, number), fresh=not held) or []
        return next(((i, t.ref) for i, t in enumerate(tabs) if t.selected), None)

    def _front_tab(self, pid: int | None, number, held: bool = False) -> object:
        """The selected tab's element in browser window `number` (None: not a browser, or cannot be told)."""
        front = self._front_of(pid, number, held)
        return front[1] if front is not None else None

    def _yes_key(self, pid: int | None, number, held: bool = False) -> object:
        """What a yes covers: the window; in a browser the window and the tab in front (A4). None in a browser whose
        tab in front cannot be told: no yes is kept for it, so every change there asks."""
        if not self._is_browser(pid):
            return number
        tab = self._front_tab(pid, number, held)
        return (number, tab) if tab is not None else None

    def _standard(self, pid: int, number) -> bool:
        """A standard window (not a sheet, dialog or panel); cannot be told: not."""
        role = self._now(("role", pid, number), lambda: self.desktop.role(pid, number))
        return bool(role) and role[0] == "standard"

    def _exempt(self, pid: int | None, number, held: bool = False) -> bool:
        """Changes in window `number` of app `pid` go unasked: the task made it, he pointed at it by an act, he said
        yes to it (in a browser: with this tab in front), or it is a standard window of an exempt tool."""
        ww = self.working
        if number in ww.made and not self._his_tab_in_made(pid, number, held):
            return True
        if number in ww.appeared or number in ww.pointed:
            return True
        if self._yes_key(pid, number, held) in ww.confirmed:  # None (a tab not told) is never stored
            return True
        if self.desktop is None:
            return False
        return self._bundle(pid) in EXEMPT_APPS and self._standard(pid, number)

    def _his_tab_in_made(self, pid: int | None, number, held: bool = False) -> bool:
        """In a browser window the task made and works in, the tab in front is his: one he opened there or that its
        cmd+shift+t brought back (his_tabs), or one neither his nor the task's once the task's tabs are known (it
        appeared since the last read). A tab with no element is told by its position; no tab strip read leaves the
        window the task's."""
        ww = self.working
        if number != ww.number or not self._is_browser(pid):
            return False
        front = self._front_of(pid, number, held)
        if front is None:
            return False
        if ww.is_his_tab(*front):
            return True
        known = bool(ww.task_tabs) or ww.task_tab is not None
        return known and not ww.is_task_tab(*front)

    def _wholly_exempt(self, pid: int | None, number) -> bool:
        """Window `number` may be changed as a whole (an app-wide command): exempt, and in a browser, not by a yes
        (a yes covers one tab) and with no tab of his in it."""
        ww = self.working
        if not self._is_browser(pid):
            return self._exempt(pid, number)
        if number not in ww.made and number not in ww.appeared and number not in ww.pointed:
            return False
        return number != ww.number or ww.his_tabs == []

    # --- the gate

    def _fast(self, action: Action) -> bool:
        """Held keys (key_down, key_up, hold repeats): at a game's rate, so read at most every FOCUS_TTL_S. Every
        other action (a Reactive run's clicks and keys too) reads afresh."""
        return action.kind in HELD_KINDS

    def _landing(self, action: Action, target: Element | None, obs: Observation, pid: int | None):
        """The window `action` lands in: for a key or typing with no element, or a menu item, the window with the
        keyboard at the moment of acting (A3); else the window that was read. None: cannot be told."""
        ww = self.working
        if self.desktop is None:
            return ("app", pid) if pid is not None else None  # no window list at all (fakes): the app's one window
        if (action.kind in KEYLESS_KINDS and (target is None or target.ref is None)) or (
                target is not None and target.role in MENU_ROLES):
            return self._key_window(pid, held=self._fast(action))
        if ww.withheld and pid == ww.pid:
            return None  # nothing settled there: his, and a yes cannot be kept for a window
        if obs.window is not None:
            return obs.window
        return ww.number if pid == ww.pid else self._key_window(pid)

    def _gate_question(self, action: Action, target: Element | None, obs: Observation) -> tuple[str, int | None,
                                                                                                object]:
        """(question, pid, window) for a change that must be confirmed first; question "" when it may go unasked,
        "refused" when he said no to that window in this task."""
        verb = changes(action, target)
        if not verb or self._own_cmd is action:
            return "", None, None
        ww = self.working
        pid = obs.pid if obs.pid is not None else self.target_pid
        if action.kind in KEY_KINDS and (always := ALWAYS_ASK_KEYS.get(combo(action.keys))):
            return f"I'm about to {always} {self._app_of(pid, obs)}. OK?", pid, None
        if wide := app_wide(action, target):
            return self._wide_question(wide, pid, obs)
        number = self._landing(action, target, obs, pid)
        if number is not None and number in ww.refused:
            return "refused", pid, number
        if number is not None and self._exempt(pid, number, held=self._fast(action)):
            return "", pid, number
        return f"I'm about to {verb} your open {self._what(pid, number)} in {self._app_of(pid, obs)}. OK?", pid, number

    def _wide_question(self, wide: str, pid: int | None, obs: Observation) -> tuple[str, int | None, object]:
        """An app-wide command lands on every window of the app: unasked only when every one is the task's own (or
        exempt as a whole); a window list that cannot be read, or a command that acts beyond the app, asks."""
        ww, app = self.working, self._app_of(pid, obs)
        if wide == BEYOND:
            return (f"I'm about to do something that acts on your other apps too, from {app}, and they may hold your "
                    "work. OK?"), pid, None
        try:
            numbers = [w.number for w in self.desktop.windows(pid)] if pid is not None else []
        except Exception:  # noqa: BLE001 - cannot be told: asked
            numbers = []
        if any(n in ww.refused for n in numbers):
            return "refused", pid, None
        if numbers and all(self._wholly_exempt(pid, n) for n in numbers):
            return "", pid, None
        if not numbers:
            return f"I'm about to {wide} {app}, and I can't tell which of its windows are yours. OK?", pid, None
        return f"I'm about to {wide} {app}, which has windows of yours open. OK?", pid, None

    def _what(self, pid: int | None, number) -> str:
        """"page", "document" or "window" (told by what it has, never by reading it), with its title when the app has
        several windows: "document “Budget.txt”"."""
        if self._is_browser(pid):
            what = "page"
        elif isinstance(number, int) and self.desktop is not None:
            try:
                what = "document" if self.desktop.content(pid, number) == "document" else "window"
            except Exception:  # noqa: BLE001 - cannot be told apart: his document
                what = "document"
        else:
            what = "window"
        if not isinstance(number, int) or self.desktop is None:
            return what
        try:
            windows = self.desktop.windows(pid)
        except Exception:  # noqa: BLE001
            return what
        title = next((w.title for w in windows if w.number == number), "")
        return f"{what} “{' '.join(title.split())[:60]}”" if len(windows) > 1 and title else what

    def _app_of(self, pid: int | None, obs: Observation | None = None) -> str:
        return next((n for n, p in (self.windows.running() if self.windows is not None else []) if p == pid),
                    "") or (obs.app if obs is not None and obs.pid == pid and obs.app else "") or "the app"

    def _write_gate(self, action: Action, target: Element | None, obs: Observation) -> str:
        """"" when `action` may go; else why not. Asks once per window of his (see the module's docstring); a no ends
        the task with one plain sentence. When the risky-label confirmation would ask about the same action, this
        one card answers both (runner.gate_asked)."""
        if self._gate_shut:
            return SHUT
        if not self.task_active:
            return "" if self._bare_run else NO_TASK
        question, pid, number = self._gate_question(action, target, obs)
        if not question:
            return ""
        ww = self.working
        if question == "refused":
            return "you said no to changes in that window in this task"
        risky = needs_confirmation(action, target, getattr(self.runner, "confirm_mode", "risky"))
        asked_tab = self._front_tab(pid, number)
        self.log(f"✋ {question}")
        answer = self.runner.confirm(question, WHY_ASKED + (f"; and {risky}" if risky else ""))
        self._forget_now()
        if answer and self.task_active:
            self.runner.gate_asked = True
            if number is not None and not (self._is_browser(pid) and asked_tab is None):
                ww.confirmed.add((number, asked_tab) if self._is_browser(pid) else number)  # a tab not told: none
            if self._front_tab(pid, number) != asked_tab:
                return "the tab in front changed while I asked; I'll ask about that tab before changing anything there"
            return ""
        self._gate_shut = True  # the gate itself refuses what comes after (a queued decision, a running script)
        self.record_event({"event": "refused", "action": action.describe(),
                           "why": "he said no to changing it" if answer is not None else "no answer"})
        if number is not None and answer is not None:
            ww.refused.add(number)  # for the rest of the task, at every layer (the guard too)
        if self.task_active:
            self._end_task(f"💬 {self._nothing_changed(pid, number, answer)}")
        return "he said no to changing that window of his; nothing was changed"

    def _nothing_changed(self, pid: int | None, number, answer) -> str:
        """The task's ending after a no (or no answer) at the gate: nothing was changed, and where it applies, that
        he can ask for it in a new document."""
        from wingman.live.place import own_place

        start = "OK, I didn't change" if answer is not None else "I didn't get an answer, so I didn't change"
        line = f"{start} anything in your open {self._what(pid, number)} in {self._app_of(pid)}."
        if own_place(self._bundle(pid)) == "cmd+n":
            line += " You can ask me to do it in a new document instead."
        return line
