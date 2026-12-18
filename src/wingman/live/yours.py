"""What of his a task may change, and when it asks first (docs/working-window.md D4).

The backstop that holds whatever the request said: the first action of a task that would change a window that was
open before the task and holds his content (typing, setting a value, an editing key or button, paste, save, send)
goes only if he pointed at that window (a window noun, "here", a name, choosing it when asked, a harness pin) or
says yes once to the question "I'm about to type into your open document in TextEdit. OK?". A no withholds the
window and asks where to work instead. It sits in ActionRunner.run (runner.write_gate), so every caller (text brain,
Reactive Model, skills and scripts, the instant table) goes through it.
"""

from __future__ import annotations

import re

from wingman.actions import POINTER_KINDS, Action
from wingman.perception import TEXT_INPUT_ROLES, Element, Observation

# keys that move, select, find, copy or open: they change nothing of his
NAV_KEYS = re.compile(
    r"(?:(?:shift\+|opt\+|alt\+|cmd\+|ctrl\+)*(?:up|down|left|right|arrow\w*|pageup|pagedown|page_up|page_down|home|end"
    r"|tab|escape|esc|f\d+)|cmd\+(?:shift\+)?(?:f|g|c|a|t|n|l|r|\[|\]|\{|\}|[1-9]|=|\+|-|0|`)|ctrl\+(?:shift\+)?tab)")
EDIT_LABEL = re.compile(
    r"\b(?:send|delete|remove|erase|discard|trash|pay|purchase|buy|order|checkout|check out|submit|transfer|publish|"
    r"post|tweet|reply|forward|sign|agree|accept|confirm|approve|unsubscribe|uninstall|format|empty|wipe|reset|"
    r"revoke|merge|deploy|book|reserve|save|paste|cut|clear|undo|redo|bold|italic|underline|insert|replace|rename|"
    r"move|archive|apply|ok|done|create|add|new|close|don't save|upload|attach|share|update|edit|mark|flag|block|"
    r"mute|leave|join|install|download|print|export|import|sync|restore|overwrite)\b", re.IGNORECASE)


def _keys(keys: str | None) -> str:
    k = (keys or "").replace(" ", "").lower()
    for long, short in (("command", "cmd"), ("control", "ctrl"), ("option", "opt"), ("alt", "opt"), ("⌘", "cmd")):
        k = k.replace(long, short)
    return k


def changes(action: Action, target: Element | None) -> str:
    """How `action` would change the window it lands in, as words for the question ("type into"), or "" when it
    changes nothing of his (a scroll, a move, a find, a click on a link or into a field)."""
    kind = action.kind
    if kind == "type":
        return "type into"
    if kind in ("select", "adjust"):
        return "change a setting in"
    if kind in ("key", "key_down", "hold"):
        k = _keys(action.keys)
        if not k or NAV_KEYS.fullmatch(k):
            return ""
        return {"cmd+v": "paste into", "cmd+s": "save", "cmd+w": "close", "cmd+z": "undo something in",
                "cmd+x": "cut from"}.get(k, f"press {action.keys} in")
    if kind in POINTER_KINDS | {"click_at"}:
        if target is None:
            return "click in"  # a point it cannot tell: it may edit (a canvas, a cell)
        if target.role in TEXT_INPUT_ROLES:
            return ""  # into a field: typing after it is asked about
        label = " ".join(x for x in (target.label, target.value) if x)
        if EDIT_LABEL.search(label):
            return f"press “{label[:40]}” in"
    return ""


class YoursParts:
    """Engine methods for the backstop on changes to his windows (D4) and pictures of them off the Mac (D7)."""

    def _cloud_window_why(self, pid: int, read) -> str:
        """Why a picture of the working window must not go to a model off the Mac ("" when it may), D7. A window of
        his (open before the task): only for an app he allowed (asked once, remembered per app), and in a browser
        only once its tab strip was located (to black it out). A window the task made: only once its own page has
        loaded (a new browser window shows his start page)."""
        ww = self.working
        number = ww.number
        if number is None or self.desktop is None:
            return ""
        browser = self._is_browser(pid)
        if number in ww.made:
            if browser and number not in ww.loaded:
                return "my new window has not loaded my page yet, and its start page shows things of yours"
            return ""
        if number not in ww.start_windows.get(pid, set()):
            return ""  # appeared after its own action: the task's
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

    def _write_gate(self, action: Action, target: Element | None, obs: Observation) -> str:
        """"" when `action` may go; else why not (he said no). Asks once per window of his that he did not point
        at, through the confirmation he answers for risky actions."""
        if self.desktop is None or not self.task_active:
            return ""
        verb = changes(action, target)
        if not verb:
            return ""
        ww = self.working
        pid = obs.pid if obs.pid is not None else self.target_pid
        if pid is None or (ww.withheld and pid == ww.pid):
            return ""  # nothing settled there: the guard sends nothing at all
        number = obs.window if obs.window is not None else ww.number if pid == ww.pid else self._focused(pid)
        existing = ww.start_windows.get(pid)
        if existing is None:
            try:
                existing = ww.start_windows[pid] = {w.number for w in self.desktop.windows(pid)}
            except Exception:  # noqa: BLE001 - cannot tell: taken as his
                existing = None
        if number is not None and existing is not None and (number not in existing or number in ww.made):
            return ""  # a window the task made, or one that appeared after its action
        if number is not None and (number in ww.pointed or number in ww.confirmed):
            return ""
        try:
            kind = self.desktop.content(pid, number) if number is not None else "document"
        except Exception:  # noqa: BLE001 - cannot be told apart: taken as his
            kind = "document"
        if kind == "":
            return ""  # a tool's window (Calculator): nothing of his in it
        app = next((n for n, p in (self.windows.running() if self.windows is not None else []) if p == pid),
                   "") or "the app"
        what = {"page": "page", "document": "document"}.get(kind, "window")
        question = f"I'm about to {verb} your open {what} in {app}. OK?"
        self.log(f"✋ {question}")
        if self.runner.confirm(question, "your request did not point at this window"):
            if number is not None:
                ww.confirmed.add(number)
            return ""
        self.record_event({"event": "refused", "action": action.describe(), "why": "he said no to changing it"})
        self._withhold_window(pid)
        from wingman.live.where import Meant

        self._ask_where(Meant("ask"))
        return "he said no to changing that window of his; asked him where to work instead"
