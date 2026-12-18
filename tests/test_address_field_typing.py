"""Typing into Chrome's address field after cmd+L (real runs `175909`, `180233`: "could not type: no method applies").

Cause: the field completes the typed text inline ("humanbenchmark.com/reaction" shows ".../reaction/test", the added
part selected), so every read-back differed; each mismatch was saved as "this method is broken in Chrome", and after
three of them set_text had no method left. Return was also pressed before the read-back, so the completed address
was the one opened. The real path below: ActionRunner -> MacExecutor -> lanes.Driver -> a fake Accessibility backend
that behaves like the address field (no mock of the executor)."""

from contextlib import contextmanager

from wingman.actions import Action
from wingman.executor import KEYCODES, MacExecutor
from wingman.lanes import Capability, Target
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner

SUGGESTIONS = {"humanbenchmark.com/reaction": "humanbenchmark.com/reaction/test",
               "humanbenchmark.com": "humanbenchmark.com/dashboard"}


class Omnibox:
    """The Accessibility backend of a Chrome window whose address field has focus after cmd+L."""

    def __init__(self, value="https://www.blossomup.com/iq"):
        self.shown, self.suggested, self.opened, self.selected_all = value, "", [], False
        self.real_keys = []

    def _complete(self):
        full = SUGGESTIONS.get(self.shown)
        self.suggested = full[len(self.shown):] if full else ""
        self.shown = full or self.shown

    def inspect(self, pid, ref, point, front=True):
        return Target(pid=pid, bundle="com.google.Chrome", ref=ref or "omnibox", role="AXTextField",
                      value=self.shown, enabled=True, value_settable=True, frontmost=False)

    def set_attr(self, ref, attr, value):
        if attr == "AXValue":
            self.shown = value
            self._complete()
        return True

    def value(self, ref):
        return self.shown

    @contextmanager
    def key_target(self, t):
        yield True

    @contextmanager
    def foreground(self, t):
        yield

    def perform(self, ref, action):
        return True

    def menu_item(self, pid, char, mods):
        return None

    def type_chars(self, pid, text):
        if pid is None:
            self.real_keys.append(text)
        base = "" if self.selected_all else self.shown[:len(self.shown) - len(self.suggested)]
        self.shown, self.selected_all = base + text, False
        self._complete()

    def key_event(self, pid, code, down, flags):
        if not down:
            return
        if code == KEYCODES["delete"] and self.suggested:
            self.shown, self.suggested = self.shown[:-len(self.suggested)], ""
        elif code == KEYCODES["return"]:
            self.opened.append(self.shown)
        elif flags & 0x100000 and code in (KEYCODES["a"], KEYCODES["down"]):
            self.selected_all = True


def setup(avoid=()):
    box = Omnibox()
    ex = MacExecutor(backend=box, watcher=lambda since: "")
    ex.load_capabilities([Capability("com.google.Chrome", "type", m, "background", False) for m in avoid])
    runner = ActionRunner(ex, lambda d, r: True, "risky", None, log=lambda *_: None)
    field = Element(12, "AXTextField", "Address and search bar", box.shown, 300, 20, 600, 28, ref="omnibox")
    obs = Observation("Google Chrome", [field], pid=901, page=True)
    runner.check_typing_with(lambda pid: Observation("Google Chrome", [Element(
        12, "AXTextField", "Address and search bar", box.shown, 300, 20, 600, 28, ref="omnibox")], pid=901, page=True))
    runner.sleep = lambda s: None
    return box, ex, runner, obs


def test_the_typed_address_is_opened_not_the_fields_own_completion():
    box, ex, runner, obs = setup()
    assert runner.run(Action("type", text="humanbenchmark.com/reaction\n", element=12), obs) == "ok"
    assert box.opened == ["humanbenchmark.com/reaction"]
    assert ex.last_outcome.verified is True and ex.driver.avoid == {}


def test_methods_saved_as_broken_by_the_old_bug_are_still_tried_before_your_keyboard():
    """The state the run reached: ax_value and select_all_keys saved as broken for Chrome, hid_select_all marked in
    the session. Before: "could not type: no method applies"."""
    box, ex, runner, obs = setup(avoid=("ax_value", "select_all_keys", "hid_select_all"))
    assert runner.run(Action("type", text="humanbenchmark.com", element=12), obs) == "ok"
    assert box.shown == "humanbenchmark.com" and box.real_keys == []  # the background method did it


def test_one_mismatch_is_not_saved_as_broken():
    box, ex, runner, obs = setup()
    SUGGESTIONS["reformat.me"] = "reformat.me"  # a field that shows something else for its own reasons
    box.set_attr = lambda ref, attr, value: setattr(box, "shown", value.upper()) or True
    box.type_chars = lambda pid, text: setattr(box, "shown", text.upper())
    try:
        out = runner.run(Action("type", text="reformat.me", element=12), obs)
        assert out.startswith("typed, but the field still shows")
        assert ("com.google.Chrome", "type") not in ex.driver.avoid  # not saved after one
        runner.run(Action("type", text="reformat.me", element=12), obs)
        assert ex.driver.avoid[("com.google.Chrome", "type")]  # twice in a row: it is
    finally:
        del SUGGESTIONS["reformat.me"]
