"""Settings ▸ Models ▸ Add model… (and Edit…): a sheet on the Settings window.

Provider, then the model: picked from what that provider lists (read in the background with the saved key) or typed.
Picking one fills in its name, whether it sees images (as the provider says) and thinking; each stays editable. What
it decides comes from settings_model / model_list (no AppKit there); Add goes through actions.add_model, which
saves it to prefs.json.
"""

from __future__ import annotations

import threading

import objc
from AppKit import (NSBackingStoreBuffered, NSButton, NSColor, NSComboBox, NSMakeRect, NSObject, NSPanel,
                    NSPopUpButton, NSTextField)
from PyObjCTools import AppHelper

from wingman import model_list
from wingman import settings_model as sm
from wingman.config import ModelProfile
from wingman.live.drawing import Flipped
from wingman.live.settings_window import Form, text

W, H = 600, 440
LABEL_W, X0 = 150, 20
CTRL_X = X0 + LABEL_W + 10
CTRL_W = W - CTRL_X - 30


class AddModelSheet(NSObject):
    def initWithActions_name_local_done_(self, actions, name, local, done):
        """`name`: the model added in Settings to edit, or None to add one. `local`: the local Ollama models already
        read by the Settings window (None: not yet). `done(message)` is called when the sheet closes."""
        self = objc.super(AddModelSheet, self).init()
        if self is None:
            return None
        self.actions, self.editing, self.done = actions, name, done
        self.found: dict[str, dict[str, model_list.Available]] = {}  # kind -> id -> model
        if local is not None:
            self.found["ollama"] = {m.id: m for m in local}
        self.problem: dict[str, str] = {}
        self.name_edited = name is not None
        spec = actions.prefs.models.get(name, {}) if name else {}
        profile = actions.settings.models.get(name) if name else None
        self.kind = model_list.kind_of(profile) if profile is not None else "ollama-cloud"
        self.window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, H), 1, NSBackingStoreBuffered, False)
        self.window.setTitle_("Edit model" if name else "Add model")
        self.window.setReleasedWhenClosed_(False)
        self._build(spec, name or "")
        self._list(self.kind)
        return self

    # ------------------------------------------------------------------ building

    @objc.python_method
    def _build(self, spec: dict, name: str):
        view = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
        f = Form(view, self)
        f.add(text("Edit model" if self.editing else "Add a model", 15, bold=True), X0, W - 2 * X0, 20)
        f.y += 30
        self.kind_options = [(k.id, k.label) for k in model_list.KINDS.values()]
        self.kind_menu = self._popup(f, "Provider", self.kind_options, self.kind, "kindPicked:")
        self.kind_menu.setEnabled_(not self.editing)
        self._label(f, "Model")
        self.model_box = NSComboBox.alloc().initWithFrame_(NSMakeRect(0, 0, CTRL_W, 26))
        self.model_box.setCompletes_(True)
        self.model_box.setNumberOfVisibleItems_(14)
        self.model_box.setPlaceholderString_("pick from the list, or type a model id")
        self.model_box.setStringValue_(spec.get("model", ""))
        self.model_box.setDelegate_(self)
        f.add(self.model_box, CTRL_X, CTRL_W, 26)
        f.y += 30
        self.list_note = self._note(f, "")
        self._label(f, "Name")
        self.name_field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, CTRL_W, 24))
        self.name_field.setStringValue_(name)
        self.name_field.setPlaceholderString_("what the menus show")
        self.name_field.setEnabled_(not self.editing)
        self.name_field.setDelegate_(self)
        f.add(self.name_field, CTRL_X, CTRL_W, 24)
        f.y += 32
        self.vision_box = NSButton.checkboxWithTitle_target_action_("Sees images", self, "visionToggled:")
        self.vision_box.setState_(1 if spec.get("vision", True) else 0)
        f.add(self.vision_box, CTRL_X, CTRL_W, 20)
        f.y += 22
        self.vision_note = self._note(f, "", lines=1)
        self.think_options = sm.think_options(self.kind)
        self.think_menu = self._popup(f, "Thinking", self.think_options, spec.get("think", spec.get("effort")))
        self.grid_box = NSButton.checkboxWithTitle_target_action_(
            "Gives click points on a 0–1000 grid (Qwen-VL models)", None, None)
        self.grid_box.setState_(1 if spec.get("coord_scale") == 1000 else 0)
        f.add(self.grid_box, CTRL_X, CTRL_W, 20)
        f.y += 28
        self._label(f, "Max reply tokens")
        self.tokens_field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 120, 24))
        self.tokens_field.setPlaceholderString_("default")
        if spec.get("max_tokens"):
            self.tokens_field.setStringValue_(str(spec["max_tokens"]))
        f.add(self.tokens_field, CTRL_X, 120, 24)
        f.y += 34
        self.leaves_note = self._note(f, "", x=X0, lines=3)
        self.error = text("", 12, lines=2, width=W - 2 * X0)
        self.error.setTextColor_(NSColor.systemRedColor())
        self.error.setFrame_(NSMakeRect(X0, H - 92, W - 2 * X0, 34))
        view.addSubview_(self.error)
        f.y = H - 48
        cancel = f.button("Cancel", "cancel", "cancel:", W - X0 - 190, 90)
        cancel.setKeyEquivalent_("\x1b")
        ok = f.button("Save" if self.editing else "Add", "add", "add:", W - X0 - 92, 92)
        ok.setKeyEquivalent_("\r")
        self.window.setContentView_(view)
        self._refresh_notes()

    @objc.python_method
    def _label(self, f: Form, s: str):
        label = text(s + ":", 13)
        label.setAlignment_(2)
        f.add(label, X0, LABEL_W, 20)

    @objc.python_method
    def _popup(self, f: Form, s: str, options: list, current, action: str | None = None):
        self._label(f, s)
        b = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, CTRL_W, 26), False)
        self._fill(b, options, current)
        if action:
            b.setTarget_(self)
            b.setAction_(action)
        f.add(b, CTRL_X - 3, CTRL_W, 26)
        f.y += 32
        return b

    @objc.python_method
    def _fill(self, b, options: list, current):
        """Fill a menu; values may be None / False / "low", told apart by type too (False == 0 == None is not)."""
        b.removeAllItems()
        for _, title in options:
            b.addItemWithTitle_(title)
        b.selectItemAtIndex_(next((i for i, (v, _) in enumerate(options)
                                   if v == current and type(v) is type(current)), 0))

    @objc.python_method
    def _note(self, f: Form, s: str, x: float = CTRL_X, lines: int = 2):
        w = W - x - 30
        note = text(s, 11.5, grey=True, lines=lines, width=w)
        f.add(note, x, w, 15 * lines)
        f.y += 15 * lines + 6
        return note

    # ------------------------------------------------------------------ the provider's list (background)

    @objc.python_method
    def _list(self, kind: str):
        if kind in self.found or kind in self.problem:
            self._show_list()
            return
        self.list_note.setStringValue_(f"Reading {model_list.KINDS[kind].label.split(' (')[0]}'s model list…")
        base = next((p.base_url for p in self.actions.settings.models.values()
                     if p.provider == "ollama" and "localhost" in p.base_url), "") if kind == "ollama" else ""

        def work():
            found, problem = model_list.available(kind, base)
            AppHelper.callAfter(self._listed, kind, found, problem)

        threading.Thread(target=work, name="wingman-model-list", daemon=True).start()

    @objc.python_method
    def _listed(self, kind: str, found: list, problem: str):
        if problem:
            self.problem[kind] = problem
        else:
            self.found[kind] = {m.id: m for m in found}
        if kind == self.kind:
            self._show_list()

    @objc.python_method
    def _show_list(self):
        found = self.found.get(self.kind, {})
        self.model_box.removeAllItems()
        self.model_box.addItemsWithObjectValues_([self._item(m) for m in found.values()])
        if self.kind in self.problem:
            self.list_note.setStringValue_(self.problem[self.kind])
        else:
            n = len(found)
            self.list_note.setStringValue_(f"{n} model{'s' if n != 1 else ''} listed. Type to filter, or type any id."
                                           if n else "No models listed; type a model id.")
        self._refresh_notes()

    @objc.python_method
    def _item(self, m: model_list.Available) -> str:
        """A list entry: the id, then what it is (stripped again when it is picked)."""
        bits = ["cloud" if m.cloud else sm.size_text(m.size)] if self.kind == "ollama" else []
        if m.retired:
            return f"{m.id}   — retired by Ollama"
        if m.vision:
            bits.append("sees images")
        return f"{m.id}   — {', '.join(bits)}" if bits else m.id

    @objc.python_method
    def _picked(self) -> model_list.Available | None:
        return self.found.get(self.kind, {}).get(self._model_id())

    @objc.python_method
    def _model_id(self) -> str:
        return str(self.model_box.stringValue()).split("   — ")[0].strip()

    # ------------------------------------------------------------------ reacting

    @objc.python_method
    def _model_changed(self):
        model = self._model_id()
        found = self._picked()
        if found is not None and not self.editing:
            guess = sm.suggested(self.kind, found)
            self.vision_box.setState_(1 if guess["vision"] else 0)
            self._fill(self.think_menu, self.think_options, guess["think"])
            self.grid_box.setState_(1 if guess["grid"] else 0)
        if not self.name_edited:
            self.name_field.setStringValue_(model_list.default_name(model, self.kind, self.actions.settings.models)
                                            if model else "")
        self._refresh_notes()

    @objc.python_method
    def _refresh_notes(self):
        found = self._picked()
        self.vision_note.setStringValue_(sm.vision_note(self.kind, found))
        self.leaves_note.setStringValue_(sm.sheet_note(self.kind, found, bool(self.vision_box.state())))

    def comboBoxSelectionDidChange_(self, note):
        AppHelper.callAfter(self._after_pick)

    @objc.python_method
    def _after_pick(self):
        self.model_box.setStringValue_(self._model_id())
        self._model_changed()

    def controlTextDidChange_(self, note):
        if note.object() is self.name_field:
            self.name_edited = bool(str(self.name_field.stringValue()).strip())
        else:
            self._model_changed()

    def visionToggled_(self, sender):
        self._refresh_notes()

    def kindPicked_(self, sender):
        self.kind = self.kind_options[sender.indexOfSelectedItem()][0]
        self.think_options = sm.think_options(self.kind)
        self._fill(self.think_menu, self.think_options, None)
        self.model_box.setStringValue_("")
        self._model_changed()
        self._list(self.kind)

    # ------------------------------------------------------------------ closing

    def cancel_(self, sender):
        self.done("")

    def add_(self, sender):
        model = self._model_id()
        if self._picked() is not None and self._picked().retired:
            self.error.setStringValue_(self._picked().retired)
            return
        tokens = str(self.tokens_field.stringValue()).strip()
        if tokens and not tokens.isdigit():
            self.error.setStringValue_("Max reply tokens must be a whole number, or empty for the default.")
            return
        value = self.think_options[self.think_menu.indexOfSelectedItem()][0]
        ollama = self.kind in ("ollama", "ollama-cloud")
        spec = model_list.entry(self.kind, model, bool(self.vision_box.state()), think=value if ollama else None,
                                effort=None if ollama else value, max_tokens=int(tokens or 0),
                                coord_scale=1000 if self.grid_box.state() else 0, found=self._picked())
        name = str(self.name_field.stringValue()).strip() or model
        problem = self.actions.add_model(name, spec)
        if problem:
            self.error.setStringValue_(problem)
            return
        where = "on this Mac" if ModelProfile(name=name, **spec).local else "in the cloud"
        self.done(f"{'Saved' if self.editing else 'Added'} “{name}” (runs {where}). Pick it in a role above.")
