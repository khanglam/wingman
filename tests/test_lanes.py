"""Lane decisions (lanes.py), the executor's use of them, and pixel helpers, with a fake backend: no real desktop."""

from contextlib import contextmanager

import numpy as np
import pytest

from wingman.actions import Action
from wingman.executor import KEYCODES, MacExecutor, char_key
from wingman.lanes import (BACKGROUND, FOREGROUND, Capability, Driver, HeldKeys, Target, plan, point_insensitive)
from wingman.pixels import WindowFrame, close, to_rgb


def SEEN(since):
    """The input watcher of a Mac with Input Monitoring: his input is seen."""
    return ""


class FakeBackend:
    def __init__(self, target=None, results=None, menu=None, items=()):
        self.target = target or Target()
        self.results = results or {}  # method name -> bool returned by perform/set_attr/key_target
        self.menu = menu
        self.items = list(items)
        self.calls = []
        self.in_foreground = False
        self.menus_open = 0
        # A tiny text field model: AXValue sets it; select-all keys then typing replaces it; typing alone appends.
        self.values = {}
        self.ignore_value_set = False  # an app that accepts AXValue but does not apply it
        self.stale_reads = False  # Chrome with a covered window: Accessibility keeps showing the old value
        self.posted_keys_ignored = False  # keys posted to the pid do nothing to the field (only real keys reach it)
        self._selected_all = False
        # A tiny scrolling model: keys/arrows/wheel move `scroll_pos` unless the view is at its end; keys posted to
        # the pid do nothing while the window is covered (Chrome defers them).
        self.scroll_pos = 0
        self.at_end = False
        self.window_covered = False
        self.element_visible = False
        self.becomes_visible = True

    def inspect(self, pid, ref, point, front=True):
        t = self.target
        t.pid, t.point = pid, point
        if ref is not None:
            t.ref = ref
        return t

    def perform(self, ref, action):
        self.calls.append(("perform", ref, action))
        ok = self.results.get(action, True)
        if ok and action == "AXPress" and ref in ("up", "down") and not self.at_end:
            self.scroll_pos += 1 if ref == "up" else -1
        if ok and action == "AXScrollToVisible" and self.becomes_visible:
            self.element_visible = True
        return ok

    def set_attr(self, ref, attr, value):
        self.calls.append(("set", attr, value))
        ok = self.results.get(attr, True)
        if ok and attr == "AXValue" and not self.ignore_value_set:
            self.values[ref] = value
        return ok

    def value(self, ref):
        if self.stale_reads:
            return "stale"
        return self.values.get(ref, self.target.value)

    @contextmanager
    def key_target(self, t):
        self.calls.append(("key_target", t.ref))
        try:
            yield self.results.get("key_target", True)
        finally:
            self.calls.append(("main_back", t.pid))

    def type_chars(self, pid, text):
        self.calls.append(("type", pid, text, self.in_foreground))
        if pid is not None and self.posted_keys_ignored:
            return
        ref = self.target.ref
        self.values[ref] = text if self._selected_all else (self.value(ref) or "") + text
        self._selected_all = False

    def key_event(self, pid, code, down, flags):
        self.calls.append(("key", pid, code, down, flags, self.in_foreground))
        moves = {KEYCODES["pagedown"]: -10, KEYCODES["pageup"]: 10, KEYCODES["down"]: -1, KEYCODES["up"]: 1}
        if down and code in moves and not self.at_end and not (pid is not None and self.window_covered):
            self.scroll_pos += moves[code]
        if pid is not None and self.posted_keys_ignored:
            return
        if down and flags & 0x100000 and code in (KEYCODES["down"], KEYCODES["a"]):
            self._selected_all = True
        elif down and code == KEYCODES["delete"] and self._selected_all:
            self.values[self.target.ref], self._selected_all = "", False

    def menu_item(self, pid, char, mods):
        self.calls.append(("menu_item", char, tuple(mods)))
        return self.menu

    def scroll_arrows(self, t):
        return self.results.get("arrows")

    def scroll_focus(self, t):
        return self.results.get("scroll_focus", "webarea")

    def hid_click(self, point, button, count, check=None):
        """MacBackend.hid_click's order: check("move") before the pointer moves, check("press") before each press."""
        if check is not None:
            check("move")
        for _ in range(count):
            if check is not None:
                check("press")
        self.calls.append(("hid_click", point, button, count, self.in_foreground))

    landed = ("", "")  # (why a real click would not land in the target window, what was not checked)

    def landing(self, point, t, window=None):
        self.calls.append(("landing", point, window))
        return self.landed

    ahead = ""  # why a real click will not land however the app is brought forward (before the activation)

    def landing_before(self, point, t, window=None):
        self.calls.append(("landing_before", point, window))
        return self.ahead

    keyed = ("", "")  # (why real keys would not go to the task's window, what was not checked)

    def key_landing(self, t, window=None):
        self.calls.append(("key_landing", t.pid, window))
        return self.keyed

    pid_keyed = ""  # why keys posted to the app with no element would not reach the task's window

    def pid_key_landing(self, t, window):
        self.calls.append(("pid_key_landing", t.pid, window))
        return self.pid_keyed

    def hid_wheel(self, point, dy):
        self.calls.append(("hid_wheel", point, dy, self.in_foreground))
        if not self.at_end:
            self.scroll_pos += dy

    def scroll_probe(self, t):
        return lambda: self.scroll_pos

    def covered(self, t):
        return self.window_covered

    def visible(self, t):
        return self.element_visible

    def frame_center(self, ref):
        return (50.0, 50.0)

    @contextmanager
    def foreground(self, t):
        self.calls.append(("foreground", t.pid))
        self.in_foreground = True
        try:
            yield
        finally:
            self.in_foreground = False

    def popup_items(self, ref, wait=1.0):
        return self.items

    def menu_open(self, pid):
        return False


def button(**kw):
    base = dict(pid=7, bundle="com.example", ref="btn", role="AXButton", actions=("AXPress", "AXShowMenu"),
                size=(80, 24), point=(10, 10))
    base.update(kw)
    return Target(**base)


# --- plan: which methods, in which order ---

def test_buttons_are_pressed_canvases_and_big_click_areas_need_a_real_click():
    assert plan("click", button()) == ["ax_press", "hid_click"]
    canvas = button(role="AXImage", actions=("AXShowMenu", "AXScrollToVisible"), size=(300, 150))
    assert plan("click", canvas) == ["hid_click"]
    clickable_div = button(role="AXGroup", size=(120, 40))
    assert plan("click", clickable_div)[0] == "ax_press"
    board = button(role="AXGroup", size=(600, 600))  # one element reading the click position
    assert plan("click", board) == ["hid_click"]
    assert point_insensitive(button(size=(900, 40)))  # a wide button is still a button


def test_clicking_a_text_field_focuses_it_in_the_background():
    assert plan("click", button(role="AXTextField", actions=())) == ["ax_focus", "hid_click"]


def test_double_click_has_no_background_form_and_right_click_uses_show_menu():
    assert plan("double_click", button()) == ["hid_click"]
    assert plan("right_click", button()) == ["ax_show_menu", "hid_click"]


@pytest.mark.parametrize("target, text, expected", [
    (button(role="AXTextField", value=""), "hi", ["ax_value", "ax_selected_text", "pid_keys", "hid_keys"]),
    (button(role="AXTextField", value="old"), "hi", ["ax_selected_text", "pid_keys", "hid_keys"]),
    (button(role="AXTextField", value="old", web=True), "hi", ["pid_keys", "hid_keys"]),
    (button(role="AXTextField", value=""), "two\nlines", ["pid_keys", "hid_keys"]),  # Return must be pressed
    (button(role="AXTextArea", value=""), "two\nlines", ["ax_value", "ax_selected_text", "pid_keys", "hid_keys"]),
    (Target(pid=7, point=(5, 5)), "hi", ["hid_keys"]),  # only a point: focusing it takes a real click
    (Target(pid=7), "hi", ["pid_keys", "hid_keys"]),  # into whatever has focus in the app
    (Target(point=(5, 5)), "hi", ["hid_keys"]),  # no target app known
])
def test_type_plan(target, text, expected):
    assert plan("type", target, text) == expected


def test_key_plan_shortcuts_go_through_the_menu():
    t = Target(pid=7)
    assert plan("key", t) == ["pid_keys", "hid_keys"]
    assert plan("key", t, mods=("Command",)) == ["ax_menu", "hid_keys"]
    assert plan("key", t, mods=("Shift",)) == ["pid_keys", "hid_keys"]
    assert plan("key", Target(), mods=("Command",)) == ["hid_keys"]


def test_scroll_plan_by_kind_of_app():
    assert plan("scroll", button(web=True)) == ["pid_scroll_keys", "hid_wheel"]
    assert plan("scroll", button(web=False)) == ["ax_scroll_bar", "hid_wheel"]
    assert plan("scroll", Target()) == ["hid_wheel"]


def test_memory_reorders_and_excludes_methods():
    t = button(role="AXTextField", value="")
    assert plan("type", t, "x", avoid={"ax_value"})[0] == "ax_selected_text"
    assert plan("type", t, "x", prefer="pid_keys")[0] == "pid_keys"
    assert plan("type", t, "x", prefer="ax_press") == plan("type", t, "x")  # inapplicable preference is ignored


# --- Driver: running the plan ---

def test_background_success_reports_lane_and_does_not_touch_foreground():
    fb = FakeBackend(button())
    seen = []
    d = Driver(fb, on_foreground=lambda kind, m: seen.append(m))
    o = d.run("click", fb.inspect(7, None, (10, 10)))
    assert (o.ok, o.method, o.lane, o.took_over) == (True, "ax_press", BACKGROUND, False)
    assert seen == [] and ("foreground", 7) not in fb.calls


def test_failed_press_falls_back_to_the_foreground_lane_and_announces_it():
    fb = FakeBackend(button(), results={"AXPress": False})
    seen = []
    d = Driver(fb, on_foreground=lambda kind, m: seen.append((kind, m)))
    o = d.run("click", fb.inspect(7, None, (10, 10)))
    assert (o.ok, o.method, o.lane, o.activated) == (True, "hid_click", FOREGROUND, True)
    assert seen == [("click", "hid_click")]
    assert ("hid_click", (10, 10), "left", 1, True) in fb.calls  # inside the foreground guard


def test_frontmost_target_is_not_reported_as_activated():
    fb = FakeBackend(button(role="AXImage", actions=(), frontmost=True))
    o = Driver(fb).run("click", fb.inspect(7, None, (3, 4)))
    assert o.lane == FOREGROUND and not o.activated


def test_typing_into_an_empty_field_sets_its_value():
    fb = FakeBackend(button(role="AXTextField", value=""))
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="hello")
    assert o.method == "ax_value" and ("set", "AXValue", "hello") in fb.calls


def test_keys_are_not_posted_when_the_target_window_cannot_be_made_main():
    fb = FakeBackend(button(role="AXTextField", value="old", web=True), results={"key_target": False})
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="hi", append=True)
    assert o.method == "hid_keys" and o.lane == FOREGROUND
    real = "".join(c[2] for c in fb.calls if c[0] == "type" and c[1] is None and c[3])  # one character at a time
    assert ("type", 7, "hi", False) not in fb.calls and real == "hi"


def test_plain_key_goes_to_the_pid_and_shortcut_to_its_menu_item():
    fb = FakeBackend(Target(), menu="New item")
    d = Driver(fb)
    o = d.run("key", fb.inspect(7, None, None), keys="return")
    assert o.method == "pid_keys"
    assert [c[3] for c in fb.calls if c[0] == "key"] == [True, False]
    o = d.run("key", fb.inspect(7, None, None), keys="cmd+shift+n")
    assert o.method == "ax_menu" and ("menu_item", "N", ("Shift",)) in fb.calls
    assert ("perform", "New item", "AXPress") in fb.calls


def _inside_key_target(fb) -> bool:
    """Every key and character posted for an element came while its window was main (inside key_target), and the
    main window was put back each time."""
    depth, posted = 0, 0
    for c in fb.calls:
        depth += {"key_target": 1, "main_back": -1}.get(c[0], 0)
        if c[0] in ("key", "type"):
            posted += 1
            if depth <= 0:
                return False
    return depth == 0 and posted > 0


def _key(fb):
    return Driver(fb).run("key", fb.inspect(7, "field", None), keys="return")


def _type_by_keys(fb):
    fb.target.web = True  # no AXSelectedText in a web page: appending goes by keys
    return Driver(fb).run("type", fb.inspect(7, "field", None), text=" world", append=True)


def _select_all_keys(fb):
    fb.ignore_value_set = True
    return Driver(fb).run("type", fb.inspect(7, "field", None), text="world")


def _value_then_return(fb):
    return Driver(fb).run("type", fb.inspect(7, "field", None), text="example.com\n")


def _scroll_keys(fb):
    fb.target.web = True
    return Driver(fb).run("scroll", fb.inspect(7, None, (1, 1)), dy=-7)


def _select_by_typing(fb):
    fb.target.web, fb.target.role = True, "AXPopUpButton"
    return Driver(fb).select_option(fb.inspect(7, "sel", None), "Medium")


def _foreground_typing(fb):
    d = Driver(fb)
    d.avoid[("com.example", "type")] = {"ax_value", "select_all_keys"}  # learned: only the real keyboard works here
    fb.ignore_value_set = fb.posted_keys_ignored = True  # and indeed they do nothing (tried again, last)
    return d.run("type", fb.inspect(7, "field", None), text="world")


@pytest.mark.parametrize("act, method", [
    (_key, "pid_keys"), (_type_by_keys, "pid_keys"), (_select_all_keys, "select_all_keys"),
    (_value_then_return, "ax_value"), (_scroll_keys, "pid_scroll_keys"), (_select_by_typing, "type_select"),
    (_foreground_typing, "hid_select_all")])
def test_every_key_path_puts_the_main_window_back(act, method, quick_scroll):
    """Keys posted to an app go to its main window, so the element's window is made main for them; the window that
    was main (yours, in the same Chrome) is put back afterwards, on every path (docs/experiments.md)."""
    fb = FakeBackend(button(role="AXTextField", value="hello"))
    o = act(fb)
    assert (o.ok, o.method) == (True, method)
    assert _inside_key_target(fb)


def test_a_field_click_by_focus_puts_the_main_window_back():
    fb = FakeBackend(button(role="AXTextField", value="", actions=()))
    o = Driver(fb).run("click", fb.inspect(7, "field", (1, 1)))
    assert o.method == "ax_focus" and [c[0] for c in fb.calls] == ["key_target", "main_back"]


def test_a_key_is_not_posted_when_its_window_cannot_be_made_main():
    fb = FakeBackend(button(role="AXTextField", value="example.com"), results={"key_target": False})
    Driver(fb).run("key", fb.inspect(7, "field", None), keys="return")
    assert ("main_back", 7) in fb.calls and not any(c[0] == "key" and c[1] == 7 for c in fb.calls)


def test_shortcut_without_an_enabled_menu_item_uses_the_foreground():
    fb = FakeBackend(Target(), menu=None)
    o = Driver(fb).run("key", fb.inspect(7, None, None), keys="cmd+a")
    assert o.method == "hid_keys" and o.lane == FOREGROUND
    assert ("key", None, KEYCODES["a"], True, 0x100000, True) in fb.calls


@pytest.fixture
def quick_scroll(monkeypatch):
    monkeypatch.setattr("wingman.lanes.SCROLL_SETTLE_S", 0.01)
    monkeypatch.setattr("wingman.lanes.FOREGROUND_SETTLE_S", 0.01)


def keys_down(fb):
    return [c[2] for c in fb.calls if c[0] == "key" and c[3]]


def test_web_scroll_pages_and_lines_with_keys_and_checks_it_moved(quick_scroll):
    fb = FakeBackend(button(web=True))
    o = Driver(fb).run("scroll", fb.inspect(7, None, (1, 1)), dy=-7)
    assert (o.ok, o.method, o.lane, o.verified) == (True, "pid_scroll_keys", BACKGROUND, True)
    assert keys_down(fb) == [KEYCODES["pagedown"], KEYCODES["down"], KEYCODES["down"]]  # 5 lines = a page
    fb = FakeBackend(button(web=True))
    Driver(fb).run("scroll", fb.inspect(7, None, (1, 1)), dy=5)
    assert keys_down(fb) == [KEYCODES["pageup"]]


def test_a_visible_page_that_does_not_move_is_at_its_end_and_the_cursor_is_not_used(quick_scroll):
    fb = FakeBackend(button(web=True))
    fb.at_end = True
    seen = []
    o = Driver(fb, on_foreground=lambda k, m: seen.append(m)).run("scroll", fb.inspect(7, None, (1, 1)), dy=-5)
    assert (o.ok, o.verified, o.detail) == (False, False, "the page did not move; it is probably already at the bottom")
    assert seen == [] and not any(c[0] == "hid_wheel" for c in fb.calls)
    o = Driver(fb).run("scroll", fb.inspect(7, None, (1, 1)), dy=5)
    assert o.detail.endswith("already at the top")


def test_a_covered_page_falls_back_to_the_real_wheel_with_the_guard(quick_scroll):
    fb = FakeBackend(button(web=True))
    fb.window_covered = True
    seen = []
    o = Driver(fb, on_foreground=lambda k, m: seen.append(m)).run("scroll", fb.inspect(7, None, (1, 1)), dy=-2)
    assert (o.ok, o.method, o.lane, o.activated) == (True, "hid_wheel", FOREGROUND, True)
    assert seen == ["hid_wheel"] and [c[3] for c in fb.calls if c[0] == "hid_wheel"] == [True, True]
    assert keys_down(fb) == []  # no keys: Chrome would apply them later, on top of the wheel


def test_native_scroll_uses_the_scroll_bar_and_verifies(quick_scroll):
    fb = FakeBackend(button(web=False), results={"arrows": ("up", "down")})
    o = Driver(fb).run("scroll", fb.inspect(7, None, (1, 1)), dy=2)
    assert (o.method, o.verified) == ("ax_scroll_bar", True) and fb.calls.count(("perform", "up", "AXPress")) == 2
    fb = FakeBackend(button(web=False), results={"arrows": None})
    assert Driver(fb).run("scroll", fb.inspect(7, None, (1, 1)), dy=2).method == "hid_wheel"
    fb = FakeBackend(button(web=False), results={"arrows": ("up", "down")})
    fb.at_end = True
    o = Driver(fb).run("scroll", fb.inspect(7, None, (1, 1)), dy=-2)
    assert not o.ok and o.detail == "nothing moved; this view is probably already at the bottom, or it does not scroll"
    assert not any(c[0] == "hid_wheel" for c in fb.calls)  # the scroll bar reached it: no real wheel at the end


def test_scroll_to_an_element(quick_scroll):
    fb = FakeBackend(button(ref="m10"))
    o = Driver(fb).scroll_to(fb.inspect(7, "m10", None))
    assert (o.ok, o.method, o.verified) == (True, "ax_scroll_to_visible", True)
    assert Driver(fb).scroll_to(fb.inspect(7, "m10", None)).method == "already_visible"
    fb = FakeBackend(button(ref="m10"))
    fb.becomes_visible = False
    o = Driver(fb).scroll_to(fb.inspect(7, "m10", None))
    assert (o.ok, o.verified) == (False, False) and "still not visible" in o.detail
    assert MacExecutor(backend=FakeBackend(button(ref="x")), watcher=SEEN).scroll_to("x", pid=7).ok


def test_no_applicable_method_is_a_failure():
    o = Driver(FakeBackend()).run("click", Target())
    assert not o.ok and "no method" in o.detail


# --- held keys ---

def test_held_key_is_released_by_key_up_or_automatically():
    released = []
    now = [100.0]
    h = HeldKeys(lambda pid, code: released.append((pid, code)), max_hold=2.0, clock=lambda: now[0])
    h.down(7, 13)
    h.down(7, 0, hold=0.5)
    assert h.up(7, 13) and h.held() == [(7, 0)]
    now[0] += 0.6
    assert h.release_expired() == [(7, 0)] and released == [(7, 0)]
    h.down(None, 1)
    h.release_all()
    assert released[-1] == (None, 1) and h.held() == []


def test_driver_key_down_up_and_release_all():
    fb = FakeBackend(Target())
    d = Driver(fb)
    assert d.key_down(fb.inspect(7, None, None), "w").method == "pid_keys"
    assert d.held.held() == [(7, KEYCODES["w"])]
    d.release_all_keys()
    assert d.held.held() == [] and fb.calls[-1][:4] == ("key", 7, KEYCODES["w"], False)
    d.key_down(fb.inspect(7, None, None), "a")
    d.key_up(fb.inspect(7, None, None), "a")
    assert d.held.held() == []


# --- capability memory ---

def test_success_is_learned_and_round_trips():
    fb = FakeBackend(button())
    d = Driver(fb)
    d.run("click", fb.inspect(7, None, (1, 1)))
    [cap] = d.learned()
    assert (cap.bundle, cap.kind, cap.method, cap.lane, cap.ok) == \
        ("com.example", "click", "ax_press", BACKGROUND, True)
    assert Capability.from_dict(cap.to_dict()) == cap


def test_a_method_marked_failed_is_skipped_for_that_app():
    fb = FakeBackend(button(role="AXTextField", value=""))
    d = Driver(fb)
    bad = d.mark_failed("com.example", "type", "ax_value")
    assert not bad.ok
    assert d.run("type", fb.inspect(7, "f", None), text="x").method == "select_all_keys"
    assert d.run("type", fb.inspect(7, "f", None), text="x", append=True).method == "ax_selected_text"
    d2 = Driver(fb)
    d2.load([bad, Capability("com.example", "type", "pid_keys", BACKGROUND, True)])
    assert d2.run("type", fb.inspect(7, "f", None), text="x", append=True).method == "pid_keys"


# --- select / adjust ---

def test_select_in_a_web_page_types_the_option_name(monkeypatch):
    fb = FakeBackend(button(role="AXPopUpButton", web=True))
    d = Driver(fb)
    slept = []
    monkeypatch.setattr("wingman.lanes.time.sleep", slept.append)
    assert d.select_option(fb.inspect(7, "sel", None), "Medium").method == "type_select"
    d.select_option(fb.inspect(7, "sel", None), "Large")
    assert ("type", 7, "Medium", False) in fb.calls and ("type", 7, "Large", False) in fb.calls
    assert slept and slept[-1] > 0.9  # waited out the type-ahead window before the second selection


def test_select_in_a_native_pop_up_presses_the_matching_item_or_escapes():
    fb = FakeBackend(button(role="AXPopUpButton"), items=[("Regular", "r"), ("Bold", "b")])
    d = Driver(fb)
    assert d.select_option(fb.inspect(7, "pop", None), "bold").method == "ax_menu_pick"
    assert ("perform", "b", "AXPress") in fb.calls
    o = d.select_option(fb.inspect(7, "pop", None), "Italic")
    assert not o.ok and "Regular" in o.detail
    assert ("key", 7, KEYCODES["escape"], True, 0, False) in fb.calls


def test_adjust_needs_the_action():
    fb = FakeBackend(button(role="AXSlider", actions=("AXIncrement", "AXDecrement")))
    o = Driver(fb).adjust(fb.inspect(7, "s", None), -2)
    assert o.ok and fb.calls.count(("perform", "s", "AXDecrement")) == 2
    assert not Driver(fb).adjust(button(actions=()), 1).ok


# --- executor wiring ---

def test_executor_returns_the_outcome_and_raises_when_nothing_works():
    fb = FakeBackend(button())
    ex = MacExecutor(backend=fb, watcher=SEEN)
    o = ex.execute(Action("click", element=1), (10, 10), pid=7, ref="btn")
    assert o.method == "ax_press" and ex.last_outcome is o
    ex = MacExecutor(backend=FakeBackend(Target()), watcher=SEEN)
    with pytest.raises(RuntimeError):
        ex.execute(Action("click", element=1), None)


@pytest.mark.parametrize("ch, expected", [("a", (0, 0)), ("A", (0, 0x20000)), ("é", (14, 0)), (" ", (49, 0)),
                                          ("€", (0, 0))])
def test_char_key(ch, expected):
    assert char_key(ch) == expected


# --- pixels ---

def test_to_rgb_drops_row_padding_and_reorders_channels():
    w, h, bpr = 2, 2, 12  # 2 px * 4 bytes + 4 bytes padding per row
    raw = bytes([10, 20, 30, 255, 1, 2, 3, 255, 0, 0, 0, 0,
                 40, 50, 60, 255, 4, 5, 6, 255, 9, 9, 9, 9])
    rgb = to_rgb(raw, w, h, bpr)
    assert rgb.shape == (2, 2, 3)
    assert tuple(rgb[0, 0]) == (30, 20, 10) and tuple(rgb[1, 1]) == (6, 5, 4)


def test_window_frame_maps_points_to_pixels_at_2x():
    rgb = np.zeros((200, 400, 3), dtype=np.uint8)
    rgb[20:40, 100:120] = (255, 0, 0)
    f = WindowFrame(rgb, x=500, y=300, w=200, h=100, ts=0.0)
    assert f.scale == 2.0
    assert f.to_pixel(555, 315) == (110, 30) and f.to_point(110, 30) == (555, 315)
    assert f.pixel(555, 315) == (255, 0, 0) and f.pixel(501, 301) == (0, 0, 0)
    assert f.region(550, 310, 10, 10).shape == (20, 20, 3)
    assert close((234, 51, 35), (255, 0, 0), 60) and not close((0, 255, 0), (255, 0, 0))


# --- follow-up: bundle on outcomes, click_at, acting marks ---

def test_outcomes_carry_the_bundle_id():
    fb = FakeBackend(button())
    d = Driver(fb)
    assert d.run("click", fb.inspect(7, None, (1, 1))).bundle == "com.example"
    assert d.run("double_click", Target(bundle="com.x")).bundle == "com.x"  # failures too
    assert d.adjust(button(actions=("AXIncrement",)), 1).bundle == "com.example"


def test_click_at_always_uses_the_foreground_lane_with_the_guard():
    fb = FakeBackend(button())  # a pressable button under the point: still a real click when asked for one
    seen = []
    ex = MacExecutor(backend=fb, on_foreground=lambda kind, m: seen.append((kind, m)), watcher=SEEN)
    o = ex.click_at((10, 10), pid=7)
    assert (o.ok, o.method, o.lane, o.bundle) == (True, "hid_click", FOREGROUND, "com.example")
    assert seen == [("click", "hid_click")] and ("hid_click", (10, 10), "left", 1, True) in fb.calls
    assert ex.click_at((10, 10), pid=7, button="right").kind == "right_click"
    assert ex.click_at((10, 10), pid=7, count=2).kind == "double_click"


def test_click_at_refuses_a_point_outside_the_apps_windows():
    fb = FakeBackend(Target(bundle="com.example"))  # nothing of the app under the point
    o = MacExecutor(backend=fb, watcher=SEEN).click_at((5000, 5000), pid=7)
    assert not o.ok and "not inside" in o.detail and not any(c[0] == "hid_click" for c in fb.calls)


def test_only_hid_events_mark_acting(monkeypatch):
    import sys
    import types

    from wingman.executor import FOREGROUND_ACTING_S, MacBackend

    posted = []
    fake = types.SimpleNamespace(
        kCGEventSourceUserData=42, kCGHIDEventTap=0,
        CGEventSetIntegerValueField=lambda *a: None,
        CGEventPostToPid=lambda pid, e: posted.append(("pid", pid)),
        CGEventPost=lambda tap, e: posted.append(("hid", tap)))
    monkeypatch.setitem(sys.modules, "Quartz", fake)
    marks = []
    b = MacBackend(on_acting=marks.append)
    for _ in range(20):
        b._post(object(), 7)
    assert marks == [] and len(posted) == 20
    b._post(object(), None)
    assert marks == [FOREGROUND_ACTING_S] and FOREGROUND_ACTING_S <= 0.1


def test_held_keys_look_the_app_up_once_and_skip_the_frontmost_check():
    calls = []

    class Counting(FakeBackend):
        def inspect(self, pid, ref, point, front=True):
            calls.append(front)
            return super().inspect(pid, ref, point)

    ex = MacExecutor(backend=Counting(Target(bundle="com.game")), watcher=SEEN)
    for _ in range(5):
        assert ex.key_down("left", pid=7).bundle == "com.game"
        ex.key_up("left", pid=7)
    assert calls == [False]


# --- typing replaces a field's content ---

@pytest.fixture(autouse=True)
def quick_verify(monkeypatch):
    monkeypatch.setattr("wingman.lanes.VERIFY_S", 0.01)


def field(**kw):
    return button(ref="field", role="AXTextField", actions=("AXPress",), **kw)


def test_typing_twice_replaces_instead_of_doubling():
    fb = FakeBackend(field(value="prefilled"))
    d = Driver(fb)
    for _ in range(2):
        o = d.run("type", fb.inspect(7, "field", None), text="hello")
        assert (o.ok, o.method, o.lane, o.verified) == (True, "ax_value", BACKGROUND, True)
    assert fb.values["field"] == "hello"


def test_append_mode_keeps_the_keystroke_behaviour():
    fb = FakeBackend(field(value="hello"))
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text=" world", append=True)
    assert o.method == "ax_selected_text" and o.verified is None


def test_ignored_value_set_falls_back_to_select_all_and_keys():
    fb = FakeBackend(field(value="prefilled"))
    fb.ignore_value_set = True
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="hello")
    assert (o.method, o.lane, o.verified) == ("select_all_keys", BACKGROUND, True)
    keys = [(c[2], c[4]) for c in fb.calls if c[0] == "key" and c[3]]
    assert keys == [(KEYCODES["up"], 0x100000), (KEYCODES["down"], 0x100000 | 0x20000)]  # not cmd+a
    assert fb.values["field"] == "hello" and "ax_value: read back different" in o.detail


def test_foreground_select_all_is_the_last_resort_and_uses_cmd_a():
    fb = FakeBackend(field(value="prefilled"))
    fb.ignore_value_set = fb.posted_keys_ignored = True
    seen = []
    d = Driver(fb, on_foreground=lambda k, m: seen.append(m))
    d.avoid[("com.example", "type")] = {"select_all_keys"}
    o = d.run("type", fb.inspect(7, "field", None), text="hi")
    assert (o.method, o.lane, o.verified) == ("hid_select_all", FOREGROUND, True) and seen == ["hid_select_all"]
    assert ("key", None, KEYCODES["a"], True, 0x100000, True) in fb.calls


def test_web_read_back_that_lags_is_unknown_not_a_failure():
    fb = FakeBackend(field(value="prefilled", web=True))
    fb.stale_reads = True
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="hello")
    assert (o.ok, o.method, o.verified) == (True, "ax_value", None)
    assert not any(c[0] == "type" for c in fb.calls)  # no second, keystroke-based attempt


def test_native_mismatch_after_every_method_reports_unverified():
    fb = FakeBackend(field(value="prefilled"))
    fb.stale_reads = True
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="hello")
    assert o.ok and o.verified is False and o.method == "hid_select_all"


def test_trailing_return_is_pressed_after_the_content_is_set():
    fb = FakeBackend(field(value="old"))
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="hello\n")
    assert o.method == "ax_value" and fb.values["field"] == "hello" and o.verified is True
    assert ("key", 7, KEYCODES["return"], True, 0, False) in fb.calls


def test_secure_and_multiline_one_line_fields_keep_keystrokes():
    fb = FakeBackend(button(ref="pw", role="AXSecureTextField", actions=()))
    assert Driver(fb).run("type", fb.inspect(7, "pw", None), text="secret").method == "pid_keys"
    fb = FakeBackend(field(value=""))
    assert Driver(fb).run("type", fb.inspect(7, "field", None), text="a\nb").method == "pid_keys"


def test_empty_text_clears_the_field():
    fb = FakeBackend(field(value="x"))
    fb.ignore_value_set = True
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="")
    assert o.method == "select_all_keys"
    assert ("key", 7, KEYCODES["delete"], True, 0, False) in fb.calls


def test_executor_honours_append_and_set_text():
    fb = FakeBackend(field(value="hello"))
    ex = MacExecutor(backend=fb, watcher=SEEN)
    assert ex.set_text("field", "bye", pid=7).verified is True and fb.values["field"] == "bye"
    action = Action("type", text="!", element=1)
    action.append = True
    assert ex.execute(action, None, pid=7, ref="field").method == "ax_selected_text"


def test_a_field_that_cannot_be_focused_is_never_typed_into_blindly():
    fb = FakeBackend(field(value="prefilled"), results={"key_target": False})
    fb.ignore_value_set = True
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="hi")
    assert o.method == "ax_value" and o.verified is False  # reported, not retried by typing somewhere else
    assert not any(c[0] == "type" for c in fb.calls)


# --- disabled, read-only, dialog: refuse, never fall back to the real cursor ---

def test_a_disabled_button_is_refused_without_pressing_or_taking_the_cursor():
    fb = FakeBackend(button(enabled=False))
    seen = []
    o = Driver(fb, on_foreground=lambda k, m: seen.append(m)).run("click", fb.inspect(7, None, (10, 10)))
    assert (o.ok, o.refused) == (False, "disabled")
    assert o.detail == "that button is disabled right now; wait until it is enabled, or do something else"
    assert fb.calls == [] and seen == []


def test_enabled_unknown_or_non_control_roles_are_not_refused():
    fb = FakeBackend(button(enabled=None))
    assert Driver(fb).run("click", fb.inspect(7, None, (1, 1))).method == "ax_press"
    canvas = button(role="AXImage", actions=(), size=(480, 360), enabled=False)  # not a control: still clickable
    fb = FakeBackend(canvas)
    assert Driver(fb).run("click", fb.inspect(7, None, (1, 1))).method == "hid_click"


def test_a_learned_real_click_does_not_make_buttons_use_the_cursor():
    fb = FakeBackend(button(role="AXImage", actions=("AXShowMenu",), size=(480, 360)))
    d = Driver(fb)
    assert d.run("click", fb.inspect(7, None, (5, 5))).method == "hid_click"  # the canvas
    fb.target = button()
    assert d.run("click", fb.inspect(7, None, (5, 5))).method == "ax_press"  # the Start button


@pytest.mark.parametrize("append", [False, True])
def test_a_read_only_field_is_refused_in_both_type_modes(append):
    fb = FakeBackend(field(value="fixed", value_settable=False))
    o = Driver(fb).run("type", fb.inspect(7, "field", None), text="new", append=append)
    assert (o.ok, o.refused, o.detail) == (False, "read-only", "that field is read-only; its text cannot be changed")
    assert fb.calls == []


def test_a_disabled_field_select_and_slider_are_refused():
    fb = FakeBackend(field(value="x", enabled=False))
    assert MacExecutor(backend=fb, watcher=SEEN).set_text("field", "y", pid=7).refused == "disabled"
    fb = FakeBackend(button(role="AXPopUpButton", web=True, enabled=False))
    o = Driver(fb).select_option(fb.inspect(7, "sel", None), "B")
    assert o.refused == "disabled" and o.detail.startswith("that menu is disabled") and fb.calls == []
    fb = FakeBackend(button(role="AXSlider", actions=("AXIncrement",), enabled=False))
    assert Driver(fb).adjust(fb.inspect(7, "s", None), 1).refused == "disabled"


def test_an_element_under_a_dialog_sheet_is_refused():
    fb = FakeBackend(button(under_sheet=True))
    o = Driver(fb).run("click", fb.inspect(7, None, (1, 1)))
    assert (o.refused, o.detail) == ("dialog", "a dialog is open over that window; answer or close the dialog first")
    assert fb.calls == []


def test_executor_raises_with_the_refusal_text_for_the_runner():
    from wingman.lanes import Refused

    ex = MacExecutor(backend=FakeBackend(button(enabled=False)), watcher=SEEN)
    with pytest.raises(Refused) as info:
        ex.execute(Action("click", element=1), (1, 1), pid=7, ref="btn")
    assert str(info.value) == "that button is disabled right now; wait until it is enabled, or do something else"
    assert info.value.outcome.refused == "disabled" and isinstance(info.value, RuntimeError)


class FakeWindows:
    """The Accessibility side of one app with windows "U" (yours), "G" (the agent's) and "W": which one is main."""

    def __init__(self, main):
        self.main, self.raised = main, []

    def ax(self, el, attr):
        return {"AXMainWindow": self.main, "AXWindow": "G", "AXMain": el == self.main, "AXFocused": True}.get(attr)

    def perform(self, el, action):
        self.raised.append(el)
        return True

    def set_attr(self, el, attr, value):
        if attr == "AXMain":
            self.main = el
        return True


@pytest.mark.parametrize("main_before, user_picks, main_after, raised", [
    ("U", None, "U", ["U"]),  # your window comes back in front after the key
    ("U", "W", "W", []),      # you chose another window meanwhile: that one stays
    ("G", None, "G", []),     # the agent's window was main already: nothing to put back
])
def test_key_target_puts_your_main_window_back_unless_you_chose_another(monkeypatch, main_before, user_picks,
                                                                       main_after, raised):
    from wingman import executor
    from wingman.executor import MacBackend

    app = FakeWindows(main_before)
    monkeypatch.setattr(executor, "_ax", app.ax)
    monkeypatch.setattr(executor, "AXApp", lambda pid: "app")
    monkeypatch.setattr(executor.time, "sleep", lambda s: None)
    backend = MacBackend()
    monkeypatch.setattr(backend, "perform", app.perform)
    monkeypatch.setattr(backend, "set_attr", app.set_attr)
    with backend.key_target(Target(pid=7, ref="field")) as ok:
        assert ok and app.main == "G"
        if user_picks:
            app.main = user_picks
        app.raised.clear()
    assert app.main == main_after and app.raised == raised


# --- keys posted to the app's process reach only the task's window


def _keys_driver(target=None, window=10, withheld=False):
    from wingman.lanes import Driver

    fb = FakeBackend(target or Target(pid=7, bundle="com.example"))
    d = Driver(fb)
    d.watcher = SEEN
    d.background_only = True
    d.set_task_window(None if withheld else window, withheld=withheld)
    return d, fb


def _posted(fb):
    return [c for c in fb.calls if c[0] in ("key", "type") and c[1] is not None]


def test_keys_posted_with_no_element_go_only_while_the_task_window_has_the_keyboard():
    d, fb = _keys_driver()
    assert d.run("key", d.b.target, keys="down").ok and len(_posted(fb)) == 2
    assert ("pid_key_landing", 7, 10) in fb.calls
    fb.calls.clear()
    fb.pid_keyed = "another window of the app has the keyboard, not the window I am working in, so I sent no keys"
    for kind, kw in (("key", {"keys": "down"}), ("type", {"text": "hi"}), ("key_down", {"keys": "left"})):
        out = d.run(kind, Target(pid=7, bundle="com.example"), **kw)
        assert not out.ok and out.refused == "window" and "another window" in out.detail, kind
    assert _posted(fb) == []
    assert d.run("key_up", Target(pid=7), keys="left").ok and len(_posted(fb)) == 1  # a release always goes


def test_keys_aimed_at_an_element_are_made_main_first_and_not_checked_but_a_held_key_is():
    d, fb = _keys_driver(button(role="AXTextField", actions=()))
    fb.pid_keyed = "another window has the keyboard"
    assert d.run("key", button(role="AXTextField", actions=()), keys="return").ok  # key_target: its window main
    out = d.key_down(button(role="AXTextField", actions=()), "left")  # posted with no window made main
    assert out.refused == "window"


def test_with_no_working_window_settled_no_key_is_posted_and_a_scroll_with_no_element_neither():
    from wingman.lanes import NO_WINDOW_KEYS

    d, fb = _keys_driver(withheld=True)
    out = d.run("key", Target(pid=7, bundle="com.example"), keys="space")
    assert out.refused == "window" and out.detail == NO_WINDOW_KEYS and _posted(fb) == []
    out = d.scroll(Target(pid=7, web=True), -5)
    assert out.refused == "window" and _posted(fb) == []
    d2, fb2 = _keys_driver()
    fb2.pid_keyed = "another window has the keyboard"
    assert d2.scroll(Target(pid=7, web=True), -5).refused == "window" and _posted(fb2) == []
    fb2.pid_keyed = ""
    assert d2.scroll(Target(pid=7, web=True), -5).ok


# --- releases go at once to where the press went; real typing is checked per character


def test_a_held_real_key_is_released_at_once_even_when_the_foreground_lane_would_refuse():
    d, fb = _driver_real(Target(pid=7, bundle="com.example"))
    assert d.key_down(Target(pid=7, bundle="com.example"), "left").ok  # posting to the app did not work: real key
    assert d.held.held() == [(None, KEYCODES["left"])]
    d.last_moment = lambda stage="": "you used the mouse or keyboard"  # anything that would refuse a press now
    d.set_task_window(None, withheld=True)
    fb.calls.clear()
    out = d.key_up(Target(pid=7, bundle="com.example"), "left")
    assert out.ok and out.lane == FOREGROUND
    assert [c for c in fb.calls if c[0] == "key"] == [("key", None, KEYCODES["left"], False, 0, False)]  # not to pid
    assert d.held.held() == []


def test_a_held_key_posted_to_the_app_is_released_to_the_app():
    d, fb = _driver_real(Target(pid=7, bundle="com.example"), posted=True)
    assert d.key_down(Target(pid=7), "left").ok
    fb.calls.clear()
    assert d.key_up(Target(pid=7), "left").ok
    assert [c for c in fb.calls if c[0] == "key"] == [("key", 7, KEYCODES["left"], False, 0, False)]


def test_real_typing_is_checked_before_each_character_and_says_exactly_what_it_typed():
    d, fb = _driver_real(Target(pid=7, bundle="com.example"))
    fb.keyed = ("", "")
    checks = []

    def key_landing(t, window=None):
        checks.append(1)
        return ("another app has the keyboard", "") if len(checks) == 4 else ("", "")

    fb.key_landing = key_landing
    out = d.run("type", Target(pid=7, bundle="com.example"), text="hello", only=("hid_keys",))
    assert not out.ok and "typed 3 of 5 characters ('hel')" in out.detail and "another app" in out.detail
    assert "".join(c[2] for c in fb.calls if c[0] == "type" and c[1] is None) == "hel"


def _driver_real(target, posted=False):
    """A driver whose posted keys do nothing (posted=False: only the real keyboard reaches the app)."""
    from wingman.lanes import Driver

    fb = FakeBackend(target)
    d = Driver(fb)
    d.watcher = SEEN
    if not posted:
        d.avoid[("com.example", "key_down")] = {"pid_keys"}
        d.avoid[("com.example", "type")] = {"pid_keys"}
    return d, fb


def test_replacing_a_fields_text_with_the_real_keyboard_says_how_much_it_typed_when_stopped():
    t = button(role="AXTextField", actions=(), value="old", pid=None)
    fb = FakeBackend(t, results={"AXValue": False})
    d = Driver(fb)
    d.watcher = SEEN
    checks = []

    def key_landing(t, window=None):
        checks.append(1)  # cmd+a, then one check per character
        return ("you used the keyboard", "") if len(checks) == 3 else ("", "")

    fb.key_landing = key_landing
    out = d.set_text(t, "hello")
    assert not out.ok and "typed 1 of 5 characters ('h')" in out.detail


def test_a_menu_shortcut_goes_only_while_the_task_window_has_the_keyboard():
    d, fb = _keys_driver()
    fb.menu = "item"
    assert d.run("key", Target(pid=7, bundle="com.example"), keys="cmd+w").ok  # File ▸ Close of the task's window
    fb.calls.clear()
    fb.pid_keyed = "another window of the app has the keyboard"
    out = d.run("key", Target(pid=7, bundle="com.example"), keys="cmd+w")
    assert out.refused == "window" and not any(c[0] == "perform" for c in fb.calls)  # his window is not closed
