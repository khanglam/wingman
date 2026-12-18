import time

import pytest

from wingman.actions import parse_action
from wingman.control import ESC_KEYCODE, Control
from wingman.executor import parse_keys
from wingman.perception import Element
from wingman.safety import needs_confirmation


def el(label, role="AXButton"):
    return Element(1, role, label, "", 0, 0, 10, 10)


@pytest.mark.parametrize("label", ["Send", "Delete Message", "Place your order", "Move to Trash", "Submit"])
def test_clicking_risky_labels_needs_confirmation(label):
    assert needs_confirmation(parse_action('{"action":"click","element":1}'), el(label), "risky")


@pytest.mark.parametrize("label", ["Cancel", "Search", "Sender name", "Settings"])
def test_ordinary_clicks_pass(label):
    assert needs_confirmation(parse_action('{"action":"click","element":1}'), el(label), "risky") is None


def test_model_flag_keys_text_and_modes():
    assert needs_confirmation(parse_action('{"action":"key","keys":"cmd+l","risky":true}'), None, "risky")
    assert needs_confirmation(parse_action('{"action":"key","keys":"cmd+delete"}'), None, "risky")
    assert needs_confirmation(parse_action('{"action":"type","text":"sudo rm -rf /"}'), None, "risky")
    assert needs_confirmation(parse_action('{"action":"type","text":"hello"}'), None, "risky") is None
    assert needs_confirmation(parse_action('{"action":"type","text":"hello"}'), None, "all")
    assert needs_confirmation(parse_action('{"action":"click","element":1}'), el("Send"), "never") is None
    assert needs_confirmation(parse_action('{"action":"done","summary":"x"}'), None, "all") is None


@pytest.mark.parametrize("combo, code, mods", [
    ("cmd+l", 37, ["Command"]),
    ("cmd+shift+t", 17, ["Command", "Shift"]),
    ("return", 36, []),
    ("option+left", 123, ["Alternate"]),
    ("cmd++", 24, ["Command"]),
])
def test_parse_keys(combo, code, mods):
    assert parse_keys(combo) == (code, mods)


@pytest.mark.parametrize("combo", ["hyper+l", "cmd+banana", ""])
def test_parse_keys_rejects_unknown(combo):
    with pytest.raises(ValueError):
        parse_keys(combo)


def test_double_esc_kills_single_esc_does_not():
    c = Control()
    c.on_key(ESC_KEYCODE, tagged=False)
    assert not c.killed.is_set()
    c.on_key(ESC_KEYCODE, tagged=False)
    assert c.killed.is_set()


def test_slow_double_esc_does_not_kill(monkeypatch):
    c = Control()
    t = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: t[0])
    c.on_key(ESC_KEYCODE, False)
    t[0] += 1.5
    c.on_key(ESC_KEYCODE, False)
    assert not c.killed.is_set()


def test_agent_input_is_ignored_user_input_pauses():
    c = Control()
    c.on_pointer(False, (10, 10), tagged=True)
    c.on_key(0, tagged=True)
    assert not c.paused.is_set()
    c.on_pointer(False, (10, 10), tagged=False)
    assert c.paused.is_set()


def test_small_jitter_does_not_pause_but_a_real_move_does():
    c = Control()
    c.on_pointer(True, (100, 100), False)
    c.on_pointer(True, (103, 101), False)
    assert not c.paused.is_set()
    c.on_pointer(True, (140, 120), False)
    assert c.paused.is_set()


def test_untagged_events_that_wingmans_own_input_set_off_are_ignored():
    c = Control()
    c.mark_acting(5, at=(1, 1))
    c.on_pointer(True, (1, 1), tagged=False, delta=(0, 0))  # a mouse-moved at the point Wingman put the pointer
    c.on_pointer(True, (1, 1), tagged=False)
    c.on_key(0, tagged=False)
    assert not c.paused.is_set()
    c.on_key(ESC_KEYCODE, False)
    c.on_key(ESC_KEYCODE, False)
    assert c.killed.is_set()  # double-Esc always works


def test_live_mode_mouse_moves_while_thinking_do_not_pause():
    c = Control(moves_pause=False)
    c.on_pointer(True, (0, 0), False)
    c.on_pointer(True, (300, 300), False)
    assert not c.paused.is_set()
    assert c.user_idle_for() < 1
    assert c.wait_user_idle(quiet=0.6, timeout=0.2) is False  # just moved: not idle yet


def test_live_mode_mouse_moves_while_executing_pause_and_clicks_always_pause():
    c = Control(moves_pause=False)
    c.executing.set()
    c.on_pointer(True, (0, 0), False)
    c.on_pointer(True, (300, 300), False)
    assert c.paused.is_set()
    c2 = Control(moves_pause=False)
    c2.on_pointer(False, (5, 5), False)
    assert c2.paused.is_set()


def test_wait_user_idle_returns_once_still():
    c = Control(moves_pause=False)
    c.last_user_move = time.monotonic() - 1.0
    assert c.wait_user_idle(quiet=0.6, timeout=0.1) is True


def test_answering_wingmans_own_dialog_is_not_a_takeover():
    c = Control(moves_pause=False)

    def dialog(description, reason):
        c.on_pointer(False, (10, 10), tagged=False)  # the user clicks "Allow"
        c.on_key(36, tagged=False)
        return True

    assert c.confirm_via(dialog)("click Send", "risky") is True
    assert not c.paused.is_set()


def test_right_option_is_push_to_talk_and_input_on_the_panel_is_not_a_takeover():
    c = Control(moves_pause=False)
    talk = []
    c.on_talk_key = talk.append
    c.on_flags(61, 0x40, False)
    c.on_flags(61, 0x40, False)       # repeat while held: ignored
    c.on_flags(58, 0x40 | 0x20, False)  # left Option pressed too: ignored
    c.on_flags(58, 0x40, False)
    c.on_flags(61, 0x20, False)       # right released while left still held: still a release
    assert talk == [True, False]
    c.ui_owns = lambda pos=None: True
    c.on_pointer(False, (5, 5), False)
    c.on_key(0, False)
    assert not c.paused.is_set()


def test_f13_as_talk_key_is_swallowed_and_not_a_takeover():
    from wingman.talkkey import parse_talk_key

    c = Control(moves_pause=False)
    talk = []
    c.on_talk_key = talk.append
    c.set_talk_key(parse_talk_key("f13"))
    assert c.on_key_down(105, False, False) is True
    assert c.on_key_down(105, True, False) is True   # auto-repeat: swallowed, no second press
    assert c.on_key_up(105, False) is True
    assert talk == [True, False] and not c.paused.is_set()
    assert c.on_key_down(0, False, False) is False   # other keys pass through (and count as typing)
    assert c.paused.is_set()


def test_mouse5_as_talk_key_and_other_buttons_still_pause():
    from wingman.talkkey import parse_talk_key

    c = Control(moves_pause=False)
    talk = []
    c.on_talk_key = talk.append
    c.set_talk_key(parse_talk_key("mouse5"))
    assert c.on_mouse_button(4, True, (0, 0), False) is True
    assert c.on_mouse_button(4, False, (0, 0), False) is True
    assert talk == [True, False] and not c.paused.is_set()
    assert c.on_mouse_button(2, True, (0, 0), False) is False
    assert c.paused.is_set()


def test_record_a_new_talk_key():
    from wingman.talkkey import TalkKey

    c = Control()
    got = []
    c.record_talk_key(got.append)
    assert c.on_mouse_button(4, True, (0, 0), False) is True
    c.record_talk_key(got.append)
    c.on_key_down(105, False, False)
    c.record_talk_key(got.append)
    c.on_flags(54, 0x10, False)
    c.record_talk_key(got.append)
    c.on_key_down(53, False, False)  # Esc cancels
    assert got == [TalkKey("mouse", 4), TalkKey("key", 105), TalkKey("modifier", 54), None]
    assert [k.label for k in got[:3]] == ["Mouse 5", "F13", "Right ⌘"]


def test_parse_talk_key():
    from wingman.talkkey import TalkKey, parse_talk_key

    assert parse_talk_key("key:105") == TalkKey("key", 105)
    assert parse_talk_key("Right_Option") == TalkKey("modifier", 61)
    with pytest.raises(ValueError):
        parse_talk_key("modifier:0")
    with pytest.raises(ValueError):
        parse_talk_key("banana")
