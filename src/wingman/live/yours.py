"""What of his a task may change, and when it asks first (docs/working-window.md, "Changes").

The gate holds whatever the request said, because nothing in it is worked out from the request's words: before the
first change in a task to a window the task did not make itself (D5) and he did not point at by an act (his answer
to the where-question, "watch me", a harness's pin, a window titled with a name he gave in quotes or as a file
name), it asks once for that window: "I'm about to type into your open document in TextEdit. OK?". A yes covers
that window for this task only. A no refuses that window for changes for the rest of the task, and it asks where to
work instead (never offering that window again). Whatever cannot be told (the window list, which window, what it
holds, nothing settled) counts as his. Only a short list of tools (EXEMPT_APPS) holds nothing of his.

It sits in ActionRunner.run (runner.write_gate), and every action of every caller goes through that (tests/
test_no_bypass.py checks the source): the text brain, the Reactive Model, skills, scripts and macros (world.py), the
instant table, the engine's own actions. The one action it lets through unasked is the engine's own command for a
new window of its own (place._run_own), sent while nothing of his is the target.
"""

from __future__ import annotations

import re

from wingman.actions import POINTER_KINDS, Action
from wingman.perception import BROWSER_BUNDLES, TEXT_INPUT_ROLES, Element, Observation

# tools that hold nothing of his: changes there are not asked about (by bundle id; everything else is his content)
EXEMPT_APPS = frozenset({"com.apple.calculator", "com.apple.Dictionary", "com.apple.Chess"})
TAB_ROLES = {"AXRadioButton", "AXTab", "AXTabButton"}
# keys that only move, select, find, scroll or copy: they change nothing (every other key or shortcut is a change)
# (only shift with the arrows: cmd+down opens a file in Finder, opt+up moves a line in an editor, cmd+l makes an
# alias, cmd+1..9 changes a Finder window's view)
MOVE_KEYS = re.compile(
    r"(?:shift\+)?(?:up|down|left|right|arrow(?:up|down|left|right)|pageup|pagedown|page_up|page_down|home|end)|"
    r"cmd\+(?:shift\+)?(?:c|a|f|g)|cmd\+`")
# apps whose new window (its own cmd+n) still shows his things: a Finder window his files, a Terminal his shell, a
# new message sends as him; the gate asks there too
MADE_BUT_HIS = frozenset({"com.apple.finder", "com.apple.Terminal", "com.googlecode.iterm2", "com.apple.mail"})
MENU_ROLES = {"AXMenuItem", "AXMenuBarItem", "AXMenuButton"}
KEY_WORDS = {"cmd+v": "paste into", "cmd+s": "save", "cmd+w": "close", "cmd+q": "quit the app with",
             "cmd+z": "undo something in", "cmd+shift+z": "redo something in", "cmd+x": "cut from",
             "cmd+r": "reload", "cmd+[": "go back in", "cmd+]": "go forward in"}


def _keys(keys: str | None) -> str:
    k = (keys or "").replace(" ", "").lower()
    for long, short in (("command", "cmd"), ("control", "ctrl"), ("option", "opt"), ("alt", "opt"), ("⌘", "cmd")):
        k = k.replace(long, short)
    return k


def changes(action: Action, target: Element | None, task_tab=lambda el: False) -> str:
    """How `action` would change the window it lands in, as words for the question ("type into"), or "" when it
    changes nothing (scrolling, reading, copying, moving the caret, a link, a tab the task opened, focusing a text
    field). task_tab(element): the element is a tab the task opened."""
    kind = action.kind
    if kind == "type":
        return "type into"
    if kind in ("select", "adjust"):
        return "change a setting in"
    if kind in ("key", "key_down", "hold"):
        k = _keys(action.keys)
        if k and MOVE_KEYS.fullmatch(k):
            return ""
        return KEY_WORDS.get(k, f"press {action.keys or 'a key'} in")
    if kind in POINTER_KINDS | {"click_at"}:
        if target is None or kind == "click_at" or action.element is None:
            return "click in"  # a point: it may land on anything, whatever element the read shows there
        if target.role in TEXT_INPUT_ROLES or target.role == "AXLink":
            return ""  # focusing a field (typing after it is asked about), or following a link
        if target.role in TAB_ROLES and task_tab(target):
            return ""
        label = " ".join(x for x in (target.label, target.value) if x).strip()
        if label:
            return f"press “{label[:40]}” in"
        return f"click a {target.role.removeprefix('AX').lower() or 'control'} in"
    return ""


class YoursParts:
    """Engine methods for the gate on changes to his windows and pictures of them off the Mac."""

    _own_cmd = None  # place._run_own: the engine's own new-window command being run (the gate lets it through)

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
            return ""  # a window its own action opened (a dialog of the task's)
        try:
            bundle = self.desktop.bundle(pid)
        except Exception:  # noqa: BLE001
            bundle = ""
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

    # --- the gate

    def _gate_question(self, action: Action, target: Element | None, obs: Observation) -> tuple[str, int | None,
                                                                                                int | None]:
        """(question, pid, window number) for a change that must be confirmed first; question "" when it may go
        unasked, "refused" when he said no to that window in this task."""
        verb = changes(action, target, lambda el: self.working.is_task_tab(-1, el.ref) if el.ref is not None
                       else False)
        if not verb:
            return "", None, None
        if self._own_cmd is action:
            return "", None, None  # the engine's own new window (place._run_own), with nothing of his the target
        ww = self.working
        pid = obs.pid if obs.pid is not None else self.target_pid
        withheld = ww.withheld and pid == ww.pid
        number = None
        if pid is not None and self.desktop is not None:
            number = obs.window if obs.window is not None else self._focused(pid) if withheld or pid != ww.pid \
                else ww.number
            if target is not None and target.role in MENU_ROLES:
                number = self._focused(pid)  # a menu acts on the app's key window, not the window that was read
        if number is not None and number in ww.refused:
            return "refused", pid, number
        if withheld:
            number = None  # nothing settled there: his, and a yes cannot be kept for a window
        if self.desktop is None and pid is not None:
            number = ("app", pid)  # no window list at all (fakes): the app's one window as given, by its process
            if number in ww.refused:
                return "refused", pid, number
        bundle = ""
        if pid is not None and self.desktop is not None:
            try:
                bundle = self.desktop.bundle(pid) or ""
            except Exception:  # noqa: BLE001 - cannot tell: his
                bundle = ""
        if bundle in EXEMPT_APPS:
            return "", pid, number
        made = ww.made if bundle not in MADE_BUT_HIS else set()
        if number is not None and number in made | ww.appeared | ww.pointed | ww.confirmed:
            return "", pid, number
        what = "window"
        if bundle in BROWSER_BUNDLES:
            what = "page"
        elif number is not None:
            try:
                kind = self.desktop.content(pid, number)
            except Exception:  # noqa: BLE001 - cannot be told apart: his document
                kind = "document"
            what = {"page": "page", "document": "document"}.get(kind, "window") if self.desktop is not None \
                else "window"
        app = next((n for n, p in (self.windows.running() if self.windows is not None else []) if p == pid),
                   "") or (obs.app if obs.pid == pid and obs.app else "") or "the app"
        return f"I'm about to {verb} your open {what} in {app}. OK?", pid, number

    def _write_gate(self, action: Action, target: Element | None, obs: Observation) -> str:
        """"" when `action` may go; else why not. Asks once per window of his (see the module's docstring)."""
        if not self.task_active:
            return ""
        question, pid, number = self._gate_question(action, target, obs)
        if not question:
            return ""
        ww = self.working
        if question == "refused":
            return "you said no to changes in that window in this task; say where to work instead"
        self.log(f"✋ {question}")
        answer = self.runner.confirm(question, "you did not point me at this window")
        if answer:
            if number is not None:
                ww.confirmed.add(number)  # this window, this task only (never carried into a follow-up)
            return ""
        self.record_event({"event": "refused", "action": action.describe(),
                           "why": "he said no to changing it" if answer is not None else "no answer"})
        if number is not None and answer is not None:
            ww.refused.add(number)  # for the rest of the task: not changed, not offered again (G1)
        self._withhold_window(pid)
        from wingman.live.where import Meant

        self._ask_where(Meant("ask"))
        if answer is None:
            return "no answer to whether I may change that window of yours; asked where to work instead"
        return "he said no to changing that window of his; asked him where to work instead"
