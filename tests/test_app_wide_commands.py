"""F1: a command that acts on every window of the app (quit, Close All, Hide, Minimize All) lands on every window of
it, not only the one with the keyboard: it goes unasked only when every window of the app is the task's own (made,
pointed at, or exempt as a whole); otherwise one plain question naming the app. One that acts on other apps or the
whole Mac (Hide Others, Log Out, Restart, Shut Down) is always asked about. A window list that cannot be read asks.
This is the gate, not the risky list: it holds under --confirm never too."""

import pytest

from test_changes_ask_first import _front_doc, _in_task, _obs
from test_working_window import TabRef, Windows, run, session  # noqa: F401
from wingman.actions import Action
from wingman.live.yours import APP_WIDE_KEYS, BEYOND, MENU_WORDS, app_wide
from wingman.perception import Element

HIS_TOO = "which has windows of yours open. OK?"


def _made(tmp_path, answer=False, mode="risky"):
    """His TextEdit document (window 1) and the task's own new document (window 2), which has the keyboard."""
    sess, brain, logs, app, asked = _front_doc(tmp_path, request="Open TextEdit and write hi", answer=answer)
    assert sess.working.number == 2 and 2 in sess.working.made
    _in_task(sess)
    sess.runner.confirm_mode = mode
    app.focus = 2
    return sess, app, asked


def _menu(obs, label):
    obs.elements.append(Element(len(obs.elements) + 1, "AXMenuItem", label, "", 10, 10, 50, 10, ref=object()))
    return Action("click", element=len(obs.elements))


WIDE_KEYS = [("cmd+q", "quit"), ("cmd+opt+w", "close every window of"), ("cmd+alt+w", "close every window of"),
             ("opt+cmd+w", "close every window of"), ("cmd+h", "hide every window of"),
             ("cmd+option+m", "minimize every window of")]


@pytest.mark.parametrize("keys, words", WIDE_KEYS)
@pytest.mark.parametrize("mode", ["risky", "never"])
def test_an_app_wide_key_from_a_window_it_made_asks_when_he_has_other_windows_there(tmp_path, keys, words, mode):
    """The reviewer's r13 probe inverted: cmd+opt+w from the task's own window closed his window 1 too, unasked."""
    sess, app, asked = _made(tmp_path, mode=mode)
    before = len(app.log)
    out = sess.runner.run(Action("key", keys=keys), _obs(app, 2))
    assert asked == [f"I'm about to {words} TextEdit, {HIS_TOO}"], out
    assert len(asked[0]) < 200 and app.log[before:] == [] and not sess.task_active


@pytest.mark.parametrize("label, words", [("Quit TextEdit", "quit"), ("Close All", "close every window of"),
                                          ("Hide TextEdit", "hide every window of"),
                                          ("Minimize All", "minimize every window of")])
def test_an_app_wide_menu_item_from_a_window_it_made_asks(tmp_path, label, words):
    sess, app, asked = _made(tmp_path)
    obs = _obs(app, 2)
    before = len(app.log)
    out = sess.runner.run(_menu(obs, label), obs)
    assert asked == [f"I'm about to {words} TextEdit, {HIS_TOO}"], out
    assert app.log[before:] == []


@pytest.mark.parametrize("keys", ["cmd+q", "cmd+opt+w"])
def test_with_only_its_own_windows_open_an_app_wide_command_goes_unasked_under_confirm_never(tmp_path, keys):
    sess, app, asked = _made(tmp_path, mode="never")
    del app.wins[1]  # his document is closed: every window of the app is the task's
    before = len(app.log)
    out = sess.runner.run(Action("key", keys=keys), _obs(app, 2))
    assert asked == [] and app.log[before:] == [("key", None, keys)], out


def test_a_yes_to_one_of_his_windows_does_not_cover_an_app_wide_command_and_is_not_kept(tmp_path):
    sess, app, asked = _made(tmp_path, answer=True, mode="never")
    sess.working.confirmed.add(1)  # he said yes to his document: every window exempt
    out = sess.runner.run(Action("key", keys="cmd+h"), _obs(app, 2))
    assert asked == [] and ("key", None, "cmd+h") in app.log, out
    sess.working.confirmed.clear()
    sess.runner.run(Action("key", keys="cmd+q"), _obs(app, 2))
    sess.runner.run(Action("key", keys="cmd+q"), _obs(app, 2))
    assert len(asked) == 2  # a yes to an app-wide command is for that command only
    assert sess.working.confirmed == set()


def test_a_window_list_that_cannot_be_read_asks(tmp_path):
    sess, app, asked = _made(tmp_path, mode="never")
    del app.wins[1]

    def fails(pid):
        raise RuntimeError("no answer")
    sess.desktop.windows = fails
    out = sess.runner.run(Action("key", keys="cmd+q"), _obs(app, 2))
    assert asked == ["I'm about to quit TextEdit, and I can't tell which of its windows are yours. OK?"], out


@pytest.mark.parametrize("how", ["cmd+opt+h", "Hide Others", "Log Out Someone…", "Restart…", "Shut Down…"])
def test_a_command_that_acts_beyond_the_app_is_always_asked_about(tmp_path, how):
    sess, app, asked = _made(tmp_path, mode="never")
    del app.wins[1]  # every window of TextEdit is the task's: still asked (it acts on his other apps)
    obs = _obs(app, 2)
    action = Action("key", keys=how) if how.startswith("cmd") else _menu(obs, how)
    before = len(app.log)
    sess.runner.run(action, obs)
    assert asked == ["I'm about to do something that acts on your other apps too, from TextEdit, and they may hold "
                     "your work. OK?"]
    assert app.log[before:] == []


def test_in_a_browser_a_yes_for_one_tab_never_covers_quitting(tmp_path):
    chrome = Windows()
    chrome.window(1, "Inbox", page=[("AXButton", "Archive", "")], tabs=["Docs", "Inbox - Gmail"], selected="Docs")
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "summarise this page")
    _in_task(sess)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    sess.working.confirmed.add((1, chrome.wins[1]["selected"]))  # a yes with Docs in front: his Gmail tab is not
    sess.runner.run(Action("key", keys="cmd+q"), _obs(chrome, 1))
    assert asked == [f"I'm about to quit Google Chrome, {HIS_TOO}"] and chrome.log == []


def test_in_a_browser_window_he_pointed_at_quitting_asks_while_it_has_tabs_of_his(tmp_path):
    chrome = Windows()
    chrome.window(1, "Docs", page=[("AXButton", "Archive", "")], tabs=["Docs", "Inbox - Gmail"], selected="Docs")
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "summarise this page")
    _in_task(sess)
    sess.working.pointed.add(1)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    sess.runner.run(Action("key", keys="cmd+q"), _obs(chrome, 1))
    assert sess.working.his_tabs and asked == [f"I'm about to quit Google Chrome, {HIS_TOO}"] and chrome.log == []


def test_an_app_wide_command_is_refused_when_he_said_no_to_one_of_its_windows(tmp_path):
    sess, app, asked = _made(tmp_path, mode="never")
    sess.working.refused.add(1)
    out = sess.runner.run(Action("key", keys="cmd+q"), _obs(app, 2))
    assert out.startswith("not done: you said no") and asked == [] and ("key", None, "cmd+q") not in app.log


def test_the_app_wide_commands_are_one_list():
    """Every key and menu label of the list is judged app-wide by the one function the gate uses, and nothing else."""
    for combo in APP_WIDE_KEYS:
        keys = "+".join(sorted(combo, key=lambda k: k != "cmd"))
        assert app_wide(Action("key", keys=keys), None) == APP_WIDE_KEYS[combo]
    for label, words in MENU_WORDS.items():
        item = Element(1, "AXMenuItem", label.title(), "", 0, 0, 1, 1, ref=object())
        assert app_wide(Action("click", element=1), item) == words
    assert app_wide(Action("key", keys="cmd+w"), None) == "" and app_wide(Action("key", keys="cmd+opt+q"), None) == ""
    assert app_wide(Action("click", element=1), Element(1, "AXButton", "Quit", "", 0, 0, 1, 1)) == ""
    assert app_wide(Action("click", element=1), Element(1, "AXMenuItem", "Quitting time", "", 0, 0, 1, 1)) == ""
    assert BEYOND in MENU_WORDS.values()
