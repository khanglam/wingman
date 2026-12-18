"""The Settings window: a normal titled window with standard controls, in tabs.

    Models     one menu per role (Everyday brain, Careful brain, Coder, Deciding, Checking, Advisor) + Test, and
               the model list: Add model… (add_model_sheet.py), Edit…, Remove, Hide / Show
    API keys   Anthropic, OpenAI, OpenRouter, Ollama Cloud: a secure field, Save, Remove, where the key is
    Advisor    on/off, when to ask it, what it sees, and what leaves the Mac when it is used
    Behaviour  ask before, cursor use, dry run, talk key, speak replies, marker, panel text size, spending caps
    Memory     where it is stored, the notebook per place with its strategy page (Reset), the numbers a long task
               tracks, lessons (Forget), saved skills (Forget)
    History    the last tasks, each with its detailed log

What it lists comes from settings_model (no AppKit there); a change goes to the app through `actions` (app.py's
SettingsActions), which saves it and applies it. A saved key is never put back into its field.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import objc
from AppKit import (NSBackingStoreBuffered, NSButton, NSColor, NSFont, NSMakeRect, NSObject, NSPopUpButton,
                    NSScrollView, NSSecureTextField, NSTabView, NSTabViewItem, NSTextField, NSWindow)
from PyObjCTools import AppHelper

from wingman import model_list, secrets
from wingman import settings_model as sm
from wingman.live.drawing import Flipped
from wingman.live.words import ago, duration, recent_runs

WIN_W, WIN_H = 720, 760
LABEL_W = 200
X0 = 20
CTRL_X = X0 + LABEL_W + 10
CTRL_W = WIN_W - CTRL_X - 60


def text(s: str, size: float = 13, bold: bool = False, grey: bool = False, lines: int = 1, width: float = 400):
    f = NSTextField.wrappingLabelWithString_(s) if lines > 1 else NSTextField.labelWithString_(s)
    f.setFont_(NSFont.boldSystemFontOfSize_(size) if bold else NSFont.systemFontOfSize_(size))
    if grey:
        f.setTextColor_(NSColor.secondaryLabelColor())
    f.setSelectable_(False)
    if lines > 1:
        f.setMaximumNumberOfLines_(lines)
        f.setPreferredMaxLayoutWidth_(width)
    else:
        f.cell().setLineBreakMode_(4)
    return f


class Form:
    """Lays controls out top-down in a flipped view."""

    def __init__(self, view, target):
        self.view, self.target, self.y = view, target, 16.0

    def add(self, v, x, w, h):
        v.setFrame_(NSMakeRect(x, self.y, w, h))
        self.view.addSubview_(v)
        return v

    def section(self, title: str, note: str = ""):
        if self.y > 16:
            self.y += 10
        self.add(text(title, 13, bold=True), X0, WIN_W - 2 * X0, 18)
        self.y += 22
        if note:
            self.note(note, X0)

    def note(self, s: str, x: float = CTRL_X, lines: int = 3):
        w = WIN_W - x - 40
        f = text(s, 11.5, grey=True, lines=lines, width=w)
        h = max(15.0, f.sizeThatFits_((w, 1000)).height)
        self.add(f, x, w, h)
        self.y += h + 6
        return f

    def label(self, s: str):
        f = text(s + ":", 13)
        f.setAlignment_(2)
        self.add(f, X0, LABEL_W, 20)
        return f

    def popup(self, s: str, options: list[tuple[str, str]], current: str, ident: str, action: str = "picked:",
              width: float = CTRL_W):
        self.label(s)
        b = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, width, 26), False)
        for value, title in options:
            b.addItemWithTitle_(title)
            b.lastItem().setRepresentedObject_(value)
        values = [v for v, _ in options]
        b.selectItemAtIndex_(values.index(current) if current in values else 0)
        b.setIdentifier_(ident)
        b.setTarget_(self.target)
        b.setAction_(action)
        self.add(b, CTRL_X - 3, width, 26)
        self.y += 30
        return b

    def checkbox(self, title: str, on: bool, ident: str, enabled: bool = True):
        b = NSButton.checkboxWithTitle_target_action_(title, self.target, "toggled:")
        b.setState_(1 if on else 0)
        b.setIdentifier_(ident)
        b.setEnabled_(enabled)
        self.add(b, CTRL_X, CTRL_W + 40, 20)
        self.y += 26
        return b

    def button(self, title: str, ident: str, action: str, x: float, w: float = 0):
        b = NSButton.buttonWithTitle_target_action_(title, self.target, action)
        b.setIdentifier_(ident)
        w = w or b.fittingSize().width + 4
        b.setFrame_(NSMakeRect(x, self.y - 2, w, 28))
        self.view.addSubview_(b)
        return b


class SettingsWindow(NSObject):
    def initWithActions_(self, actions):
        self = objc.super(SettingsWindow, self).init()
        if self is None:
            return None
        self.actions = actions
        self.window = None
        self.local_models: list[model_list.Available] | None = None  # None: not read yet
        self.sheet = None  # the Add model sheet while it is open
        self.alert = None  # the Delete from disk confirmation while it is open
        self.show_removed = False  # the model list shows the models removed from it, to put back
        self._rows: dict = {}
        self.key_source = secrets.source
        self.clock = time.time
        self._fields: dict[str, object] = {}
        self._labels: dict[str, object] = {}
        return self

    # ------------------------------------------------------------------ building (main thread)

    @objc.python_method
    def build(self) -> None:
        if self.window is None:
            self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(0, 0, WIN_W, WIN_H), 1 | 2 | 4, NSBackingStoreBuffered, False)  # titled|closable|min
            self.window.setTitle_("Wingman Settings")
            self.window.setReleasedWhenClosed_(False)
            self.tabs = NSTabView.alloc().initWithFrame_(NSMakeRect(0, 0, WIN_W, WIN_H))
            self.window.setContentView_(self.tabs)
            self.window.center()
        selected = self.tabs.selectedTabViewItem()
        chosen = str(selected.identifier()) if selected is not None else "models"
        for item in list(self.tabs.tabViewItems()):
            self.tabs.removeTabViewItem_(item)
        self._fields, self._labels = {}, {}
        for ident, title, fill in (("models", "Models", self._models), ("list", "Model list", self._list_tab),
                                   ("keys", "API keys", self._keys),
                                   ("advisor", "Advisor", self._advisor), ("behaviour", "Behaviour", self._behaviour),
                                   ("memory", "Memory", self._memory), ("history", "History", self._history)):
            item = NSTabViewItem.alloc().initWithIdentifier_(ident)
            item.setLabel_(title)
            view = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, WIN_W - 20, WIN_H - 60))
            fill(Form(view, self))
            item.setView_(view)
            self.tabs.addTabViewItem_(item)
        self.tabs.selectTabViewItemWithIdentifier_(chosen)

    @objc.python_method
    def _models(self, f: Form):
        a = self.actions
        local = self.local_models or []
        f.section("Models", "Local models run on this Mac. Cloud models run at their provider, which then gets what "
                  "the role sends; they need its API key (API keys tab), except Ollama “-cloud” models, which go "
                  "through the Ollama app. Add, edit or pull models in the Model list tab."
                  + ("" if self.local_models is not None else
                                                " Looking for local Ollama models…"))
        for role, title, what in sm.ROLES:
            if role == "advisor":
                current = a.prefs.advisor_model
                options = sm.advisor_options(a.settings, a.prefs, current)
            else:
                current = sm.current_role(a.settings, role)
                options = sm.role_options(a.settings, a.prefs, role, local)
            f.popup(title, [(o.value, o.label) for o in options], current, f"role:{role}", width=CTRL_W - 70)
            f.y -= 30
            f.button("Test", f"test:{role}", "test:", CTRL_X + CTRL_W - 62, 62)
            f.y += 30
            chosen = next((o for o in options if o.value == current), options[0] if options else None)
            note = " ".join(w for w in (what, sm.role_note(role, chosen, self.key_source, local)) if w)
            self._labels[f"test:{role}"] = f.note(note, lines=5)

    @objc.python_method
    def _list_tab(self, f: Form):
        a = self.actions
        f.section("Model list", "What the role menus offer. Edit any of them: an edit of a built-in or config-file "
                  "model is kept in Settings (the config file is never rewritten) and Reset undoes it. The ⋯ menu has "
                  "the rest: its web page, Pull, Show in Finder and Delete from disk for models on this Mac, Remove "
                  "from the list.")
        f.y -= 4
        f.button("Add model…", "add_model", "addModel:", X0, 110)
        f.y += 34
        rows = sm.list_rows(a.settings, a.prefs, self.local_models or [])
        removed = sum(r.hidden for r in rows)
        self._model_list(f, [r for r in rows if self.show_removed or not r.hidden], removed)

    @objc.python_method
    def _model_list(self, f: Form, rows: list, removed: int):
        """One line per model, all alike: its label (cut in the middle when long, the whole of it as a tooltip),
        where it comes from, the main button (Edit…, or Add… for a pulled model not in the list) and a ⋯ menu with
        the rest. The pulled models not in the list come last, under their own heading; below, "Show removed models"
        when some were removed from the list (they come back with Put back)."""
        h = WIN_H - 60 - f.y - 72
        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(X0, f.y, WIN_W - 2 * X0 - 20, h))
        scroll.setHasVerticalScroller_(True)
        scroll.setBorderType_(2)
        scroll.setDrawsBackground_(False)
        width = WIN_W - 2 * X0 - 40
        label_w = width - 300
        doc = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
        y = 6.0
        self._rows = {row.name: row for row in rows}
        heading = False
        for row in rows:
            if not row.listed and not heading:
                heading = True
                head = text("Pulled into Ollama, not in the list", 11.5, bold=True, grey=True)
                head.setFrame_(NSMakeRect(10, y + 6, width - 20, 16))
                doc.addSubview_(head)
                y += 26
            t = text(row.label, 12.5, grey=row.hidden or not row.listed)
            t.cell().setLineBreakMode_(5)  # truncate in the middle
            t.setToolTip_(row.label)
            t.setFrame_(NSMakeRect(10, y + 3, label_w, 18))
            doc.addSubview_(t)
            tag = text(row.source + (", removed" if row.hidden else ""), 11, grey=True)
            tag.setToolTip_(row.source)
            tag.setFrame_(NSMakeRect(label_w + 16, y + 4, 118, 16))
            doc.addSubview_(tag)
            b = NSButton.buttonWithTitle_target_action_("Edit…" if row.listed else "Add…", self,
                                                         "editModel:" if row.listed else "addPulled:")
            b.setIdentifier_(f"model:{row.name}")
            b.setControlSize_(1)
            b.setFont_(NSFont.systemFontOfSize_(11))
            b.setFrame_(NSMakeRect(width - 128, y, 68, 24))
            if row.unusable:
                b.setEnabled_(False)
                b.setToolTip_(row.unusable)
            doc.addSubview_(b)
            menu = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(width - 56, y, 48, 24), True)
            menu.setControlSize_(1)
            menu.setFont_(NSFont.systemFontOfSize_(11))
            menu.addItemWithTitle_("⋯")
            for title, what in sm.row_actions(row):
                menu.addItemWithTitle_(title)
                menu.lastItem().setRepresentedObject_(f"{what}\t{row.name}")
            menu.setTarget_(self)
            menu.setAction_("rowMenu:")
            doc.addSubview_(menu)
            y += 28
        doc.setFrame_(NSMakeRect(0, 0, width, max(y + 4, h - 4)))
        scroll.setDocumentView_(doc)
        f.view.addSubview_(scroll)
        f.y += h + 6
        if removed:
            toggle = f.checkbox(f"Show removed models ({removed})", self.show_removed, "show_removed")
            toggle.setFrameOrigin_((X0, toggle.frame().origin.y))
        self._labels["model_list"] = f.note("", X0, lines=2)

    @objc.python_method
    def _keys(self, f: Form):
        f.section("API keys", "Kept in your macOS login Keychain (item “wingman”), never in a settings file or a "
                  "log, and never shown again here. Once saved they are used without asking.")
        for p in secrets.PROVIDERS.values():
            f.label(p.label)
            field = NSSecureTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 10, 24))
            saved = self.key_source(p.id) == "keychain"
            field.setPlaceholderString_("Saved — paste a new key to replace it" if saved else f"Paste your {p.label} key")
            field.setIdentifier_(f"keyfield:{p.id}")
            f.add(field, CTRL_X, CTRL_W - 150, 24)
            self._fields[p.id] = field
            f.button("Save", f"save:{p.id}", "saveKey:", CTRL_X + CTRL_W - 144, 70)
            remove = f.button("Remove", f"remove:{p.id}", "removeKey:", CTRL_X + CTRL_W - 72, 76)
            remove.setEnabled_(saved)
            f.y += 28
            self._labels[f"key:{p.id}"] = f.note(sm.key_status(p.id, self.key_source), lines=2)

    @objc.python_method
    def _advisor(self, f: Form):
        pr = self.actions.prefs
        f.section("Advisor", "A stronger cloud model that Wingman asks for advice when its own models are stuck. "
                  "Pick which one under Models.")
        f.checkbox("Use an advisor", pr.advisor_enabled, "advisor_enabled")
        f.popup("When to ask it", sm.ADVISOR_WHEN_LABELS, pr.advisor_when, "advisor_when")
        f.popup("What it sees", sm.ADVISOR_VIEW_LABELS, pr.advisor_view, "advisor_view")
        options = sm.advisor_options(self.actions.settings, pr, pr.advisor_model)
        chosen = next((o for o in options if o.value == pr.advisor_model), None)
        f.section("What leaves this Mac")
        f.note(sm.leaves_the_mac(pr.advisor_enabled, pr.advisor_when, pr.advisor_view, chosen,
                                 sm.cloud_roles(self.actions.settings, self.local_models or [])), X0, lines=6)

    @objc.python_method
    def _behaviour(self, f: Form):
        a = self.actions
        pr = a.prefs
        f.section("Behaviour")
        f.popup("Ask before", sm.CONFIRM_LABELS, a.confirm_mode, "confirm")
        from wingman.prefs import cursor_shown

        cursor, where = cursor_shown(a.settings, pr)  # the value in force, and a "never" from elsewhere
        f.popup("Use my cursor and keyboard", sm.CURSOR_LABELS, cursor, "cursor")
        if where:
            f.note(where)
        f.note("Most actions are done without your cursor. Some (a click on a game or a canvas) need it; with "
               "“Never” those are refused and it says what it could not do. Move the mouse to take over.")
        f.checkbox("Dry run: show what it would do, do nothing", a.dry_run, "dry_run", enabled=not a.dry_run_locked)
        if a.dry_run_locked:
            f.note("Started with --dry-run, so it stays on for this run.")
        talk = [(v, t) for t, v in a.talk_presets]
        if a.talk_label not in [t for t, _ in a.talk_presets]:
            talk.insert(0, ("", a.talk_label))
        current = next((v for v, t in talk if t == a.talk_label), "")
        f.popup("Talk key", talk, current, "talk_key", width=CTRL_W - 110)
        f.y -= 30
        f.button("Record…", "record_talk_key", "recordTalkKey:", CTRL_X + CTRL_W - 102, 102)
        f.y += 30
        f.checkbox("Speak replies aloud", a.speak, "speak")
        f.checkbox("Show the on-screen marker where it works", a.marker_on, "marker")
        f.popup("Panel text size", [("small", "Small"), ("medium", "Medium"), ("large", "Large")], pr.text_size,
                "text_size")
        f.section("Spending on hosted models")
        for name in sm.SPEND_CHOICES:
            current = float(getattr(a.settings, name))
            f.popup(sm.SPEND_LABELS[name], sm.spend_options(name, current), f"{current:g}", name)
        f.note(sm.spend_note(a.settings), lines=5)
        f.y += 14
        f.button("Quit Wingman", "quit", "quit:", X0)

    @objc.python_method
    def _memory(self, f: Form):
        home = Path(self.actions.settings.home)
        mem = sm.memory_view(home)
        notes = sum(p.get("notes", 0) for p in mem.places or [])
        f.section("Memory", f"Stored in {home}  ·  {len(mem.lessons)} lessons  ·  {notes} notes  ·  "
                  f"{len(mem.skills)} saved skills")
        f.y -= 4
        f.button("Reveal in Finder", "reveal_home", "revealHome:", X0)
        f.y += 34
        if mem.tracked:
            f.note("Long task in progress, tracking: " + ", ".join(mem.tracked), X0, lines=2)
        if mem.places:
            places = [("place", f"{p['app']}\t{p['site']}", p["words"]) for p in mem.places]
            self._list(f, places, "", "Reset", "resetPlace:", height=150)
            f.y += 160
        rows = [("lesson", l["id"], f"{l['where']}: {l['text']}"
                 + ("  (you showed this)" if l.get("shown") else "  (you said this)" if l["told"] else ""))
                for l in mem.lessons]
        rows += [("skill", k["name"], f"Skill “{k['name']}”" + (f": {k['description']}" if k["description"] else ""))
                 for k in mem.skills]
        self._list(f, rows, "Nothing learned yet.", "Forget", "forget:")

    @objc.python_method
    def _history(self, f: Form):
        home = Path(self.actions.settings.home)
        f.section("History", "The last tasks. “Log” shows a task's detailed log (agent.log) in Finder.")
        now = self.clock()
        rows = []
        for r in recent_runs(home / "runs", 25):
            mark = {"done": "✓", "dry_run": "✓", "waiting": "…"}.get(r.outcome, "✗")
            rows.append(("log", str(r.path.parent / "agent.log") if r.path else "",
                         f"{mark}  {r.title}   ·  {duration(r.seconds)}  ·  {ago(r.ended, now)}"))
        self._list(f, rows, "No tasks yet.", "Log", "openLog:")

    @objc.python_method
    def _list(self, f: Form, rows, empty: str, button: str, action: str, height: float = 0):
        h = height or WIN_H - 60 - f.y - 20
        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(X0, f.y, WIN_W - 2 * X0 - 20, h))
        scroll.setHasVerticalScroller_(True)
        scroll.setBorderType_(2)  # bezel
        scroll.setDrawsBackground_(False)
        width = WIN_W - 2 * X0 - 40
        doc = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
        inner = Form(doc, self)
        inner.y = 8
        if not rows:
            inner.add(text(empty, 12.5, grey=True), 10, width - 20, 18)
            inner.y += 24
        for kind, key, words in rows:
            t = text(words, 12.5, lines=2, width=width - 100)
            th = max(18.0, t.sizeThatFits_((width - 100, 100)).height)
            inner.add(t, 10, width - 100, th)
            b = NSButton.buttonWithTitle_target_action_(button, self, action)
            b.setIdentifier_(f"{kind}:{key}")
            b.setControlSize_(1)  # small
            b.setFont_(NSFont.systemFontOfSize_(11))
            b.setFrame_(NSMakeRect(width - 80, inner.y - 3, 72, 24))
            doc.addSubview_(b)
            if kind == "skill":  # what is in it: its steps or its program
                show = NSButton.buttonWithTitle_target_action_("Show", self, "showSkill:")
                show.setIdentifier_(f"skill:{key}")
                show.setControlSize_(1)
                show.setFont_(NSFont.systemFontOfSize_(11))
                show.setFrame_(NSMakeRect(width - 80, inner.y + 21, 72, 24))
                doc.addSubview_(show)
                th = max(th, 44.0)
            inner.y += th + 10
        doc.setFrame_(NSMakeRect(0, 0, width, max(inner.y, h - 4)))
        scroll.setDocumentView_(doc)
        f.view.addSubview_(scroll)

    # ------------------------------------------------------------------ showing (main thread)

    @objc.python_method
    def show(self) -> None:
        """Open (or bring forward) the window. It is a settings window, so it may take focus."""
        self.build()
        from AppKit import NSApplication

        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)
        self._read_local_models()

    @objc.python_method
    def _read_local_models(self):
        base = next((p.base_url for p in self.actions.settings.models.values()
                     if p.provider == "ollama" and "localhost" in p.base_url), "")

        def work():
            found, _ = model_list.available("ollama", base)
            AppHelper.callAfter(self._got_local_models, found)

        threading.Thread(target=work, name="wingman-ollama-list", daemon=True).start()

    @objc.python_method
    def _got_local_models(self, found):
        self.local_models = found
        if self.window is not None and self.window.isVisible():
            self.build()

    # ------------------------------------------------------------------ actions (main thread)

    def picked_(self, sender):
        ident, value = str(sender.identifier()), sender.selectedItem().representedObject()
        value = "" if value is None else str(value)
        if ident.startswith("role:"):
            self.actions.set_role(ident.split(":", 1)[1], value)
        else:
            self.actions.set_pref(ident, value)
        self.build()

    def toggled_(self, sender):
        if str(sender.identifier()) == "show_removed":
            self.show_removed = bool(sender.state())
        else:
            self.actions.set_pref(str(sender.identifier()), bool(sender.state()))
        self.build()

    def test_(self, sender):
        role = str(sender.identifier()).split(":", 1)[1]
        note = self._labels.get(f"test:{role}")
        if note is not None:
            note.setStringValue_("Testing…")
        sender.setEnabled_(False)

        def work():
            ok, message = self.actions.test(role)
            AppHelper.callAfter(self._tested, sender, note, ok, message)

        threading.Thread(target=work, name="wingman-test", daemon=True).start()

    @objc.python_method
    def _tested(self, button, note, ok, message):
        button.setEnabled_(True)
        if note is not None:
            note.setStringValue_(("✓ " if ok else "✗ ") + message)

    def saveKey_(self, sender):
        provider = str(sender.identifier()).split(":", 1)[1]
        field = self._fields[provider]
        key = str(field.stringValue()).strip()
        field.setStringValue_("")  # never kept in the field
        status = self._labels.get(f"key:{provider}")
        if not key:
            if status is not None:
                status.setStringValue_("Paste a key first.")
            return
        try:
            secrets.set(provider, key)
        except Exception as e:  # noqa: BLE001
            if status is not None:
                status.setStringValue_(f"Not saved: {secrets.redact(str(e))}")
            return
        self.actions.keys_changed(provider)
        self.build()

    def removeKey_(self, sender):
        provider = str(sender.identifier()).split(":", 1)[1]
        try:
            secrets.delete(provider)
        except Exception:  # noqa: BLE001
            pass
        self.actions.keys_changed(provider)
        self.build()

    def addModel_(self, sender):
        self._open_sheet(None)

    def editModel_(self, sender):
        self._open_sheet(str(sender.identifier()).partition(":")[2])

    @objc.python_method
    def _open_sheet(self, name: str | None, pulled: str = ""):
        from wingman.live.add_model_sheet import AddModelSheet

        self.sheet = AddModelSheet.alloc().initWithActions_name_local_done_(
            self.actions, name, self.local_models, self._sheet_closed)
        if pulled:
            self.sheet.start_with(pulled)
        self.window.beginSheet_completionHandler_(self.sheet.window, None)

    @objc.python_method
    def _sheet_closed(self, message: str):
        self.window.endSheet_(self.sheet.window)
        self.sheet = None
        self._read_local_models()  # a pull in the sheet changes what is on disk
        self.build()
        if message and "model_list" in self._labels:
            self._labels["model_list"].setStringValue_(message)

    def addPulled_(self, sender):
        self._open_sheet(None, pulled=str(sender.identifier()).partition(":")[2])

    def rowMenu_(self, sender):
        what, _, name = str(sender.selectedItem().representedObject() or "").partition("\t")
        row = self._rows.get(name)
        if row is None:
            return
        problem = ""
        if what == "page":
            from AppKit import NSURL, NSWorkspace

            NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(row.page))
        elif what == "finder":
            from wingman import ollama_local
            from wingman.live.popover import reveal

            path = ollama_local.manifest_path(row.tag)
            reveal(str(path or ollama_local.models_dir()))
            if path is None:
                problem = f"Its manifest is not where Ollama keeps them ({ollama_local.models_dir()}); showing that folder."
        elif what == "delete":
            self._confirm_delete(row)
            return
        elif what == "pull":
            self._open_sheet(name)
            self.sheet.pull_(None)
            return
        elif what in ("hide", "remove"):
            problem = self.actions.remove_model(name)
        elif what == "show":
            self.actions.unhide_model(name)
        elif what == "reset":
            self.actions.reset_model(name)
        self.build()
        self._labels["model_list"].setStringValue_(problem)

    @objc.python_method
    def _confirm_delete(self, row):
        """The Delete from disk sheet: names the model, its size, what deleting it frees and what uses it. Nothing is
        deleted unless Delete is clicked in it; while a role uses the model it only says so."""
        from AppKit import NSAlert

        plan = self.actions.delete_plan(row.tag, row.size)
        title, words = sm.delete_words(plan)
        alert = NSAlert.alloc().init()
        alert.setMessageText_(title)
        alert.setInformativeText_(words)
        if plan.blocked:
            alert.addButtonWithTitle_("OK")
        else:
            alert.addButtonWithTitle_("Delete").setHasDestructiveAction_(True)
            alert.addButtonWithTitle_("Cancel")
        self.alert = alert

        def answered(code):
            self.alert = None
            if code == 1000 and not plan.blocked:  # NSAlertFirstButtonReturn: Delete
                self._delete(row)
        alert.beginSheetModalForWindow_completionHandler_(self.window, answered)

    @objc.python_method
    def _delete(self, row):
        self._labels["model_list"].setStringValue_(f"Deleting {row.tag}…")

        def work():
            problem = self.actions.delete_local(row.tag, row.size)
            AppHelper.callAfter(self._deleted, row, problem)

        threading.Thread(target=work, name="wingman-ollama-delete", daemon=True).start()

    @objc.python_method
    def _deleted(self, row, problem):
        self._read_local_models()
        self.build()
        self._labels["model_list"].setStringValue_(problem or f"Deleted {row.tag} from this Mac.")

    def recordTalkKey_(self, sender):
        self.actions.record_talk_key()

    def revealHome_(self, sender):
        from wingman.live.popover import reveal

        reveal(str(Path(self.actions.settings.home) / "lessons.json")
               if (Path(self.actions.settings.home) / "lessons.json").exists() else str(self.actions.settings.home))

    def forget_(self, sender):
        kind, _, key = str(sender.identifier()).partition(":")
        home = Path(self.actions.settings.home)
        if kind == "lesson":
            sm.forget_lesson(home, key)
        elif kind == "skill":
            sm.forget_skill(home, key)
        self.build()

    def showSkill_(self, sender):
        """A saved skill's steps or program, readable, in a sheet (scrolls when it is long)."""
        from AppKit import NSAlert, NSTextView

        _, _, name = str(sender.identifier()).partition(":")
        words = sm.skill_words(Path(self.actions.settings.home), name)
        alert = NSAlert.alloc().init()
        alert.setMessageText_(f"Skill “{name}”")
        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, 520, 320))
        scroll.setHasVerticalScroller_(True)
        view = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, 500, 320))
        view.setEditable_(False)
        view.setFont_(NSFont.monospacedSystemFontOfSize_weight_(11, 0))
        view.setString_(words)
        scroll.setDocumentView_(view)
        alert.setAccessoryView_(scroll)
        alert.addButtonWithTitle_("OK")
        self.alert = alert

        def answered(code):
            self.alert = None
        alert.beginSheetModalForWindow_completionHandler_(self.window, answered)

    def resetPlace_(self, sender):
        _, _, key = str(sender.identifier()).partition(":")
        app, _, site = key.partition("\t")
        sm.reset_place(Path(self.actions.settings.home), app, site)
        self.build()

    def openLog_(self, sender):
        from wingman.live.popover import reveal

        reveal(str(sender.identifier()).partition(":")[2])

    def quit_(self, sender):
        self.actions.quit()
