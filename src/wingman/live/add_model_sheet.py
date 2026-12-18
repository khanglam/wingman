"""Settings ▸ Models ▸ Add model… (and Edit…): a sheet on the Settings window.

Provider, then the model: picked from what that provider lists or typed. A cloud provider's list is read (in the
background, with the saved key) only when he presses List models: opening the sheet or picking a provider contacts
nobody. The local Ollama's pulled models are read from this Mac; its cloud tags are looked up at ollama.com (retired
or not) only on List models too. Providers in prefs.hidden_providers are not offered.
Picking one fills in its name, whether it sees images (as the provider says) and thinking; each stays editable. For
Ollama on this Mac a tag that is not pulled yet can be pulled from here (Pull: checked against the registry, then
the disk space, then streamed with a progress bar; Stop ends it). What it decides comes from settings_model /
model_list / ollama_local (no AppKit there); Add goes through actions.add_model, and Save on a built-in or config
model through actions.edit_model (an override in prefs.json).
"""

from __future__ import annotations

import threading

import objc
from AppKit import (NSBackingStoreBuffered, NSButton, NSColor, NSComboBox, NSMakeRect, NSObject, NSPanel,
                    NSPopUpButton, NSProgressIndicator, NSTextField)
from PyObjCTools import AppHelper

from wingman import model_list, ollama_local
from wingman import settings_model as sm
from wingman.config import ModelProfile
from wingman.live.drawing import Flipped
from wingman.live.settings_window import Form, text

W, H = 600, 500
LABEL_W, X0 = 150, 20
CTRL_X = X0 + LABEL_W + 10
CTRL_W = W - CTRL_X - 30


class AddModelSheet(NSObject):
    def initWithActions_name_local_done_(self, actions, name, local, done):
        """`name`: the model to edit, or None to add one. `local`: the local Ollama models already read by the
        Settings window (None: not yet). `done(message)` is called when the sheet closes."""
        self = objc.super(AddModelSheet, self).init()
        if self is None:
            return None
        self.actions, self.editing, self.done = actions, name, done
        self.found: dict[str, dict[str, model_list.Available]] = {}  # kind -> id -> model
        if local is not None:
            self.found["ollama"] = {m.id: m for m in local}
        self.problem: dict[str, str] = {}
        self.name_edited = name is not None
        self.pulling: threading.Event | None = None  # set to stop the pull under way
        self.checked: dict[str, bool | str | None] = {}  # model id -> the image check: None under way, True / False,
        #                                                    or why it could not be done
        profile = actions.settings.models.get(name) if name else None
        self.overriding = profile is not None and name not in actions.prefs.models  # a built-in or config model
        spec = model_list.editable(profile) if self.overriding else actions.prefs.models.get(name, {}) if name else {}
        offered = [k.id for k in model_list.offered(actions.prefs)]
        self.kind = model_list.kind_of(profile) if profile is not None else \
            ("ollama-cloud" if "ollama-cloud" in offered else offered[0] if offered else "ollama")
        self.provider_label = profile.provider if profile is not None else ""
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
        self.kind_options = [(k.id, k.label) for k in model_list.offered(self.actions.prefs)]
        if self.kind not in [k for k, _ in self.kind_options]:  # a local server, or a hidden provider being edited
            label = model_list.KINDS[self.kind].label if self.kind in model_list.KINDS else self.provider_label
            self.kind_options.insert(0, (self.kind, label))
        self.kind_menu = self._popup(f, "Provider", self.kind_options, self.kind, "kindPicked:")
        self.kind_menu.setEnabled_(not self.editing)
        self._label(f, "Model")
        self.model_box = NSComboBox.alloc().initWithFrame_(NSMakeRect(0, 0, CTRL_W - 78, 26))
        self.model_box.setCompletes_(True)
        self.model_box.setNumberOfVisibleItems_(14)
        self.model_box.setPlaceholderString_("pick from the list, or type a model id")
        self.model_box.setStringValue_(spec.get("model", ""))
        self.model_box.setDelegate_(self)
        f.add(self.model_box, CTRL_X, CTRL_W - 78, 26)
        self.pull_button = f.button("Pull", "pull", "pull:", CTRL_X + CTRL_W - 72, 72)
        f.y += 32
        self.bar = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(CTRL_X, f.y, CTRL_W, 12))
        self.bar.setIndeterminate_(False)
        self.bar.setHidden_(True)
        view.addSubview_(self.bar)
        f.y += 16
        self.list_button = f.button("List models", "list", "listModels:", CTRL_X + CTRL_W - 110, 110)
        f.y += 32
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
        self.think_menu = self._popup(f, "Thinking", self.think_options,
                                      spec.get("think") if self._ollama() else spec.get("effort"))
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
        self.ok_button = f.button("Save" if self.editing else "Add", "add", "add:", W - X0 - 92, 92)
        self.ok_button.setKeyEquivalent_("\r")
        self.window.setContentView_(view)
        self._refresh_notes()

    @objc.python_method
    def _ollama(self) -> bool:
        return self.kind in ("ollama", "ollama-cloud")

    @objc.python_method
    def start_with(self, tag: str):
        """Open on a model pulled into the local Ollama (the Add… of a row not in the list)."""
        self.kind = "ollama"
        self.kind_menu.selectItemAtIndex_([k for k, _ in self.kind_options].index("ollama"))
        self.think_options = sm.think_options(self.kind)
        self.model_box.setStringValue_(tag)
        self._list(self.kind)
        self._model_changed()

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
    def _list(self, kind: str, asked: bool = False):
        """Show `kind`'s list. Read now only for the local Ollama's pulled models (this Mac), or when he asked
        (`asked`: List models), which is the only time a provider is contacted."""
        if kind not in model_list.KINDS:
            return
        if not asked and (kind in self.found or kind in self.problem):
            self._show_list()
            return
        name = model_list.KINDS[kind].label.split(" (")[0]
        if not asked and kind != "ollama":
            self.model_box.removeAllItems()
            self.list_note.setStringValue_(f"Type a model id, or press List models to read {name}'s list (that "
                                           "contacts it, with your key).")
            return
        self.list_note.setStringValue_(f"Reading {name}'s model list…")
        base = next((p.base_url for p in self.actions.settings.models.values()
                     if p.provider == "ollama" and "localhost" in p.base_url), "") if kind == "ollama" else ""

        def work():
            found, problem = model_list.available(kind, base, cloud_lookups=asked)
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
        found = {k: m for k, m in self.found.get(self.kind, {}).items() if m.answers}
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
            self.vision_box.setState_(1 if guess["vision"] or self.checked.get(model) is True else 0)
            if found.vision is None and model not in self.checked:
                self._check_images(model)
            self._fill(self.think_menu, self.think_options, guess["think"])
            self.grid_box.setState_(1 if guess["grid"] else 0)
        if not self.name_edited:
            self.name_field.setStringValue_(model_list.default_name(model, self.kind, self.actions.settings.models)
                                            if model else "")
        self._refresh_notes()

    @objc.python_method
    def _refresh_notes(self):
        found = self._picked()
        self.pull_button.setHidden_(self.kind != "ollama")
        self.pull_button.setEnabled_(self.pulling is not None or (bool(self._model_id()) and found is None))
        if self.kind not in model_list.KINDS:
            self.vision_note.setStringValue_("")
            self.leaves_note.setStringValue_("")
            return
        check = self.checked.get(self._model_id(), "")
        self.vision_note.setStringValue_(
            "Checking whether it reads images (one tiny call)…" if check is None else
            "It named the colour of a test picture: it reads images." if check is True else
            "It did not read a test picture: text only." if check is False else
            f"Could not check ({check}); tick it yourself." if check else sm.vision_note(self.kind, found))
        self.leaves_note.setStringValue_(sm.sheet_note(self.kind, found, bool(self.vision_box.state())))

    @objc.python_method
    def _check_images(self, model: str):
        """The provider's list does not say whether the model reads images: one tiny call with the red test square
        finds out before Add (the same check as the Test button)."""
        self.checked[model] = None
        self.ok_button.setEnabled_(False)
        profile = ModelProfile(name=model, **model_list.entry(self.kind, model, True))

        def work():
            ok, words, sees = sm.test_model(profile)
            AppHelper.callAfter(self._checked, model, ok, words, sees)

        threading.Thread(target=work, name="wingman-image-check", daemon=True).start()

    @objc.python_method
    def _checked(self, model: str, ok: bool, words: str, sees):
        self.checked[model] = bool(sees) if ok else words
        self.ok_button.setEnabled_(self.pulling is None)
        if self._model_id() == model:
            if ok:
                self.vision_box.setState_(1 if sees else 0)
            self._refresh_notes()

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

    def listModels_(self, sender):
        self.found.pop(self.kind, None)
        self.problem.pop(self.kind, None)
        self._list(self.kind, asked=True)

    def cancel_(self, sender):
        if self.pulling is not None:
            self.pulling.set()
        self.done("")

    # ------------------------------------------------------------------ pulling (Ollama on this Mac)

    def pull_(self, sender):
        if self.pulling is not None:
            self.pulling.set()  # Stop
            return
        tag = self._model_id()
        self.pulling = threading.Event()
        cancel = self.pulling
        self.pull_button.setTitle_("Stop")
        self.ok_button.setEnabled_(False)
        self.error.setStringValue_("")
        self.list_note.setStringValue_(f"Checking {tag} in Ollama's library…")
        busy = self.actions.task_running()

        def work():
            size, problem = ollama_local.registry_size(tag)
            if size is None and problem.startswith("Ollama's library has no model"):
                AppHelper.callAfter(self._pulled, tag, problem)
                return
            problem = ollama_local.space_problem(size)
            if problem:
                AppHelper.callAfter(self._pulled, tag, problem)
                return
            if busy:
                AppHelper.callAfter(self.list_note.setStringValue_, "A task is running on a model on this Mac: "
                                    "the download and unpacking will slow it.")
            result = ollama_local.pull(tag, lambda p: AppHelper.callAfter(self._progress, p.completed, p.total,
                                                                           p.words()),
                                       cancel, self.actions.ollama_base)
            AppHelper.callAfter(self._pulled, tag, result)

        threading.Thread(target=work, name="wingman-ollama-pull", daemon=True).start()

    @objc.python_method
    def _progress(self, completed: int, total: int, words: str):
        self.bar.setHidden_(False)
        if total:
            self.bar.setMaxValue_(float(total))
            self.bar.setDoubleValue_(float(completed))
        self.list_note.setStringValue_(f"Pulling: {words}")

    @objc.python_method
    def _pulled(self, tag: str, problem: str):
        self.pulling = None
        self.pull_button.setTitle_("Pull")
        self.ok_button.setEnabled_(True)
        self.bar.setHidden_(True)
        if problem:
            self.list_note.setStringValue_("Pull stopped." if problem == "cancelled" else "")
            if problem != "cancelled":
                self.error.setStringValue_(problem)
            self._refresh_notes()
            return
        found, _ = model_list.available("ollama", self.actions.ollama_base)
        self.found["ollama"] = {m.id: m for m in found}
        self._show_list()
        self.model_box.setStringValue_(tag)
        self._model_changed()
        got = self._picked()
        size = f" ({sm.size_text(got.size)})" if got is not None else ""
        self.list_note.setStringValue_(f"Pulled {tag}{size}. Its details are filled in; Add puts it in the list.")

    def add_(self, sender):
        model = self._model_id()
        if self._picked() is not None and self._picked().unusable:
            self.error.setStringValue_(self._picked().unusable)
            return
        tokens = str(self.tokens_field.stringValue()).strip()
        if tokens and not tokens.isdigit():
            self.error.setStringValue_("Max reply tokens must be a whole number, or empty for the default.")
            return
        value = self.think_options[self.think_menu.indexOfSelectedItem()][0]
        ollama = self._ollama()
        vision, grid = bool(self.vision_box.state()), 1000 if self.grid_box.state() else 0
        name = str(self.name_field.stringValue()).strip() or model
        if self.overriding:
            base = self.actions.settings.models[name]
            values = {"model": model, "vision": vision, "think": value if ollama else base.think,
                      "effort": base.effort if ollama else value, "max_tokens": int(tokens or 0), "coord_scale": grid}
            problem = self.actions.edit_model(name, values)
            if problem:
                self.error.setStringValue_(problem)
                return
            self.done(f"Saved your edit of “{name}”. The config file is unchanged; Reset in its ⋯ menu undoes it.")
            return
        spec = model_list.entry(self.kind, model, vision, think=value if ollama else None,
                                effort=None if ollama else value, max_tokens=int(tokens or 0), coord_scale=grid,
                                found=self._picked())
        problem = self.actions.add_model(name, spec)
        if problem:
            self.error.setStringValue_(problem)
            return
        where = "on this Mac" if ModelProfile(name=name, **spec).local else "in the cloud"
        self.done(f"{'Saved' if self.editing else 'Added'} “{name}” (runs {where}). Pick it in a role above.")
