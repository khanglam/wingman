"""Shortcuts and menu items are allowed by a short list (yours.ALLOWED_KEYS / ALLOWED_MENU), failing closed: any other
key with cmd, ctrl, opt or fn, and any other menu item, may act on every window of the app, other apps or the whole
Mac (quit, log out, merge all windows), so it asks one plain question every time, in every window (the task's own
too), under every confirm mode; a yes is not kept. This is the gate, not the risky list: it holds under --confirm
never too."""

import pytest

from test_changes_ask_first import _front_doc, _in_task, _obs
from test_gate_gaps import _made_browser
from test_working_window import TabRef, Windows, run, session  # noqa: F401
from wingman.actions import Action
from wingman.live.yours import asked_menu, asked_shortcut, key_spec
from wingman.perception import Element

HIS_TOO = "OK?"


def _made(tmp_path, answer=False, mode="risky"):
    """His TextEdit document (window 1) and the task's own new document (window 2), which has the keyboard."""
    sess, brain, logs, app, asked = _front_doc(tmp_path, request="Open TextEdit and write hi", answer=answer)
    assert sess.working.number == 2 and 2 in sess.working.made
    _in_task(sess)
    sess.runner.confirm_mode = mode
    app.focus = 2
    return sess, app, asked


def _menu(obs, label, role="AXMenuItem", text=None):
    obs.elements.append(Element(len(obs.elements) + 1, role, label, "", 10, 10, 50, 10, ref=object()))
    return Action("select" if text else "click", element=len(obs.elements), text=text)


def _asks(sess, action, obs):
    target = None if action.element is None else obs.elements[action.element - 1]
    return sess._gate_question(action, target, obs)[0]


ASKED_KEYS = ["cmd+q", "CMD+Q", "Command + Q", "q+cmd", "cmd+opt+w", "alt+cmd+w", "cmd+h", "cmd+option+m",
              "cmd+opt+h", "cmd+shift+q", "cmd+opt+shift+q", "fn+cmd+q", "ctrl+cmd+q", "cmd+shift+w", "cmd+shift+t",
              "cmd+n", "cmd+,", "cmd", "cmd+q+w", "cmd++q", ""]


@pytest.mark.parametrize("keys", ASKED_KEYS)
@pytest.mark.parametrize("kind", ["key", "key_down", "hold"])
def test_a_shortcut_off_the_list_asks_even_in_its_own_window_under_confirm_never(tmp_path, keys, kind):
    sess, app, asked = _made(tmp_path, mode="never")
    assert _asks(sess, Action(kind, keys=keys), _obs(app, 2)).startswith("I'm about to press "), keys


@pytest.mark.parametrize("keys", ["cmd+shift+q", "cmd+opt+shift+q", "cmd+q"])
def test_through_the_runner_it_is_asked_and_not_sent_on_a_no(tmp_path, keys):
    sess, app, asked = _made(tmp_path, mode="never")
    before = len(app.log)
    out = sess.runner.run(Action("key", keys=keys), _obs(app, 2))
    assert asked == [f"I'm about to press {key_spec(keys)} in TextEdit. OK?"], out
    assert len(asked[0]) < 200 and app.log[before:] == [] and not sess.task_active


def test_a_yes_is_for_that_press_only(tmp_path):
    sess, app, asked = _made(tmp_path, answer=True, mode="never")
    del app.wins[1]  # only its own windows: still asked, every time
    for _ in range(2):
        sess.runner.run(Action("key", keys="cmd+q"), _obs(app, 2))
    assert len(asked) == 2 and sess.working.confirmed == set()


@pytest.mark.parametrize("keys", ["cmd+c", "Command+V", "cmd+shift+z", "cmd+b", "cmd+s", "cmd+w", "cmd+t", "cmd+l",
                                  "cmd+return", "opt+left", "cmd+shift+down", "cmd++", "cmd+minus", "cmd+0", "return",
                                  "shift+down", "a"])
def test_allowed_shortcuts_and_plain_keys_go_unasked_in_its_own_window(tmp_path, keys):
    sess, app, asked = _made(tmp_path, mode="never")
    assert _asks(sess, Action("key", keys=keys), _obs(app, 2)) == "", keys


def test_typing_in_its_own_window_goes_unasked(tmp_path):
    sess, app, asked = _made(tmp_path, mode="never")
    assert _asks(sess, Action("type", text="hello"), _obs(app, 2)) == ""
    before = len(app.log)
    sess.runner.run(Action("key", keys="cmd+c"), _obs(app, 2))
    assert asked == [] and app.log[before:] == [("key", None, "cmd+c")]


def test_an_allowed_shortcut_in_his_window_still_asks_for_the_window(tmp_path):
    sess, app, asked = _made(tmp_path, mode="never")
    app.focus = 1
    assert "your open document" in _asks(sess, Action("key", keys="cmd+c"), _obs(app, 1))


@pytest.mark.parametrize("label", ["Quit TextEdit", "QUIT TEXTEDIT", "  quit  textedit", "Quit and Keep Windows",
                                   "Close All", "Hide TextEdit", "Hide Others", "Minimize All", "Log Out Someone…",
                                   "Shut Down…", "Restart…", "Merge All Windows", "Close Window", "Close Other Tabs",
                                   "Beenden", "Sichern", ""])
def test_a_menu_item_off_the_list_asks_in_its_own_window(tmp_path, label):
    sess, app, asked = _made(tmp_path, mode="never")
    obs = _obs(app, 2)
    assert _asks(sess, _menu(obs, label), obs).startswith("I'm about to choose “"), label


def test_the_german_quit_item_is_asked_through_the_runner(tmp_path):
    sess, app, asked = _made(tmp_path, mode="never")
    obs = _obs(app, 2)
    before = len(app.log)
    sess.runner.run(_menu(obs, "Beenden"), obs)
    assert asked == ["I'm about to choose “Beenden” from a menu in TextEdit. OK?"] and app.log[before:] == []


@pytest.mark.parametrize("mode", ["risky", "never"])
def test_select_on_a_menu_bar_item_is_judged_by_the_item_it_chooses(tmp_path, mode):
    sess, app, asked = _made(tmp_path, mode=mode)
    obs = _obs(app, 2)
    before = len(app.log)
    sess.runner.run(_menu(obs, "TextEdit", role="AXMenuBarItem", text="Quit TextEdit"), obs)
    assert asked == ["I'm about to choose “Quit TextEdit” from a menu in TextEdit. OK?"] and app.log[before:] == []
    assert _asks(sess, _menu(obs, "Edit", role="AXMenuBarItem", text="Copy"), obs) == ""
    assert _asks(sess, _menu(obs, "Edit", role="AXMenuBarItem"), obs) == ""  # a click only opens its menu


@pytest.mark.parametrize("label", ["Copy", "paste", "Select All", "Find…", "Zoom In", "Close"])
def test_allowed_menu_items_go_unasked_in_its_own_window(tmp_path, label):
    sess, app, asked = _made(tmp_path, mode="never")
    obs = _obs(app, 2)
    assert _asks(sess, _menu(obs, label), obs) == "", label


def _his_tab_behind(tmp_path):
    sess, chrome, asked = _made_browser(tmp_path)
    w = chrome.wins[2]
    w["tabs"].append(TabRef("Statement"))
    sess.working.his_tabs.append((len(w["tabs"]) - 1, w["tabs"][-1]))  # his tab, not in front
    sess.runner.confirm_mode = "never"
    return sess, chrome


@pytest.mark.parametrize("how", ["cmd+w", "cmd+shift+w", "Close", "Close Window", "Close Other Tabs", "Close All"])
def test_closing_in_its_browser_window_with_a_tab_of_his_behind_asks(tmp_path, how):
    sess, chrome = _his_tab_behind(tmp_path)
    obs = _obs(chrome, 2)
    action = Action("key", keys=how) if how.startswith("cmd") else _menu(obs, how)
    assert _asks(sess, action, obs).startswith("I'm about to")


def test_closing_its_own_tab_with_no_tab_of_his_goes_unasked(tmp_path):
    sess, chrome, asked = _made_browser(tmp_path)
    assert _asks(sess, Action("key", keys="cmd+w"), _obs(chrome, 2)) == ""


@pytest.mark.parametrize("kind", ["key", "key_down", "hold"])
def test_a_tab_reopened_by_cmd_shift_t_is_his(tmp_path, kind):
    sess, chrome, asked = _made_browser(tmp_path)
    w = chrome.wins[2]
    snap = sess._place_snapshot(chrome.pid, only=2)
    w["tabs"].append(TabRef("Statement"))
    w["selected"] = w["tabs"][-1]
    sess._after_action(Action(kind, keys="cmd+shift+t"), "ok", snap)
    assert _asks(sess, Action("click", element=1), _obs(chrome, 2)).startswith("I'm about to")


def test_in_a_browser_window_he_pointed_at_and_said_yes_to_quitting_still_asks(tmp_path):
    chrome = Windows()
    chrome.window(1, "Inbox", page=[("AXButton", "Archive", "")], tabs=["Docs", "Inbox - Gmail"], selected="Docs")
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "summarise this page")
    _in_task(sess)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    sess.working.confirmed.add((1, chrome.wins[1]["selected"]))
    sess.working.pointed.add(1)
    sess.runner.run(Action("key", keys="cmd+q"), _obs(chrome, 1))
    assert asked == ["I'm about to press cmd+q in Google Chrome. OK?"] and chrome.log == []


def test_the_gate_never_logs_what_it_types_and_a_card_with_no_field_does_not_show_it(tmp_path):
    from wingman.safety import action_words

    sess, brain, logs, app, asked = _front_doc(tmp_path, answer=False)
    _in_task(sess)
    sess.runner.run(Action("type", element=1, text="Kept out of the log"), _obs(app, 1))
    assert asked and "Kept out of the log" in asked[0] and not any("Kept out of the log" in line for line in logs)
    assert action_words(Action("type", text="Not shown"), None) == "type into"


def test_key_specs_are_read_one_way():
    assert key_spec("Option + Command+Left") == "cmd+opt+left" == key_spec("left+alt+cmd")
    assert key_spec("cmd++") == "cmd+=" == key_spec("cmd+plus") and key_spec("cmd+q+w") is None
    assert asked_shortcut("cmd+c") == "" and asked_shortcut("Cmd+Shift+Q") == "cmd+shift+q"
    assert asked_menu(Action("click", element=1), Element(1, "AXButton", "Quit", "", 0, 0, 1, 1)) == ""
