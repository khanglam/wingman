"""The gaps an independent review (r13) found in the gate, each asserted closed: a browser tab that cannot be told
keeps no yes (F2), Replace and Overwrite always confirm (F3), a no shuts the gate until a new task (F5), the card
shows what will be typed (F6), typing with no element is judged by the window with the keyboard (F7), tabs of his in
a window the task made (F9), "Use its window?" names the window (F10), and tests for mutants that survived (F11)."""

import time

import pytest

from test_changes_ask_first import _front_doc, _in_task, _obs
from test_working_window import TabRef, Windows, _his_chrome, multi_session, run, session
from wingman.actions import Action
from wingman.live.yours import NO_TASK, SHUT
from wingman.perception import Element
from wingman.safety import action_words, plain_question

DONE = [{"action": "done", "summary": "ok", "success": True}]


def _made(tmp_path, answer=True):
    sess, brain, logs, app, asked = _front_doc(tmp_path, request="Open TextEdit and write hi", answer=answer)
    assert sess.working.number == 2 and 2 in sess.working.made
    _in_task(sess)
    return sess, app, asked


# ---------------------------------------------------------------- F2: a tab that cannot be told keeps no yes

def test_a_yes_in_a_browser_whose_tab_in_front_cannot_be_told_is_not_kept_and_every_change_asks(tmp_path):
    """The reviewer's probe inverted: no tab strip could be read (Arc, a hidden strip, a read that fails), so the yes
    was stored as (window, None) and covered whatever tab came to the front."""
    chrome = Windows()
    chrome.window(1, "Docs", page=[("AXTextField", "Title", ""), ("AXButton", "Archive", "")])  # no tab strip
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "summarise this page")
    _in_task(sess)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    sess.runner.run(Action("type", element=1, text="x"), _obs(chrome, 1))
    assert len(asked) == 1 and sess.working.confirmed == set()
    sess.runner.run(Action("type", element=1, text="y"), _obs(chrome, 1))
    assert len(asked) == 2
    sess.working.confirmed.add((1, None))  # even if one were stored, it never matches
    assert sess._gate_question(Action("type", element=2, text="z"), None, _obs(chrome, 1))[0] != ""


def test_a_selected_tab_with_no_element_is_a_tab_that_cannot_be_told(tmp_path):
    from wingman.live.working_window import Tab

    chrome = Windows()
    chrome.window(1, "Docs", page=[("AXTextField", "Title", "")], tabs=["Docs"], selected="Docs")
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "summarise this page")
    _in_task(sess)
    sess.desktop.tabs = lambda pid, number: [Tab(None, True, "Docs", (0, 0, 90, 20))]  # no element to tell it by
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    sess.runner.run(Action("type", element=1, text="x"), _obs(chrome, 1))
    sess.runner.run(Action("type", element=1, text="y"), _obs(chrome, 1))
    assert len(asked) == 2 and sess.working.confirmed == set()


# ---------------------------------------------------------------- F3: replacing a file always confirms

@pytest.mark.parametrize("label", ["Replace", "Overwrite", "Replace All"])
def test_replace_or_overwrite_on_a_sheet_of_its_own_window_is_always_confirmed(tmp_path, label):
    sess, app, asked = _made(tmp_path, answer=False)
    obs = _obs(app, 2)  # a Save sheet's button, read as part of the window the task made
    obs.elements.append(Element(len(obs.elements) + 1, "AXButton", label, "", 10, 10, 50, 10, ref=object()))
    before = len(app.log)
    out = sess.runner.run(Action("click", element=len(obs.elements)), obs)
    assert asked == [f"I'm about to press “{label}” in TextEdit. OK?"] and app.log[before:] == [], out


# ---------------------------------------------------------------- F5: after a no the gate stays shut

def test_a_no_shuts_the_gate_itself_until_a_new_task_starts(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}], DONE],
                                               answer=False, request="add a line to this document")
    assert len(asked) == 1 and sess._gate_shut and not sess.task_active
    sess.task_active = True  # whatever says a task is on (a script still running, a queued decision)
    for action in (Action("key", keys="down"), Action("type", element=1, text="more"), Action("scroll", dy=-3)):
        assert sess.runner.run(action, _obs(app)) == f"not done: {SHUT}"
    assert len(asked) == 1 and app.log == []
    sess.task_active = False
    run(sess, "summarise this document")  # a new task: the gate opens again (and asks again)
    assert not sess._gate_shut


def test_no_answer_shuts_the_gate_too(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, answer=None)
    _in_task(sess)
    sess.runner.run(Action("type", element=1, text="hi"), _obs(app))
    assert sess._gate_shut and not sess.task_active


def test_with_no_task_running_the_gate_refuses_every_action(tmp_path):
    sess, app, asked = _made(tmp_path)
    sess.task_active = False
    sess.runner.guard = None  # the gate alone
    for obs, action in ((_obs(app, 1), Action("type", element=1, text="hi")), (_obs(app, 2), Action("key", keys="a"))):
        assert sess.runner.run(action, obs) == f"not done: {NO_TASK}"
    assert asked == []


# ---------------------------------------------------------------- F6: the card shows what will be typed

def test_the_gate_card_and_the_risky_card_show_the_text_to_be_typed(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, answer=False)
    _in_task(sess)
    sess.runner.run(Action("type", element=1, text="rm -rf ~"), _obs(app))
    assert asked == ["I'm about to type “rm -rf ~” into your open document in TextEdit. OK?"]
    sess, app, asked = _made(tmp_path / "made", answer=False)
    sess.runner.run(Action("type", element=1, text="rm -rf ~"), _obs(app, 2))  # risky text in its own window
    assert asked == ["I'm about to type “rm -rf ~” into TextEdit. OK?"]


def test_the_typed_text_is_on_one_line_shortened_and_never_a_password_fields():
    long = "word " * 40
    words = action_words(Action("type", element=1, text=long), None)
    quoted = words.removeprefix("type ").removesuffix(" into")
    assert quoted.startswith("“word word") and quoted.endswith("…”") and len(quoted) <= 62
    assert action_words(Action("type", element=1, text="one\ntwo"), None) == "type “one two” into"
    assert action_words(Action("type", text="one"), None) == "type into"  # no field known: it may be a password's
    secret = Element(1, "AXTextField", "Password", "", 0, 0, 1, 1, secure=True)
    assert action_words(Action("type", element=1, text="hunter"), secret) == "type into"
    assert plain_question(Action("type", element=1, text="ls"), None, "Terminal") == \
        "I'm about to type “ls” into Terminal. OK?"


# ---------------------------------------------------------------- F7: typing with no element

def test_typing_with_no_element_is_judged_by_the_window_with_the_keyboard(tmp_path):
    """The reviewer's probe inverted: typing with no element was judged by the window read (its own), not the one
    with the keyboard (his)."""
    sess, app, asked = _made(tmp_path, answer=False)
    app.focus = 1  # he clicked into his document
    question, pid, number = sess._gate_question(Action("type", text="hi"), None, _obs(app, 2))
    assert number == 1 and question == ("I'm about to type into your open document “Secret plan.txt” in "
                                        "TextEdit. OK?")
    sess.runner.guard = None  # the gate alone, without the guard behind it
    before = len(app.log)
    sess.runner.run(Action("type", text="hi"), _obs(app, 2))
    assert len(asked) == 1 and app.log[before:] == []
    sess2, app2, asked2 = _made(tmp_path / "own")
    app2.focus = 2
    assert sess2._gate_question(Action("type", text="hi"), None, _obs(app2, 2))[0] == ""


# ---------------------------------------------------------------- F9: tabs of his in a window the task made

def _made_browser(tmp_path, answer=True):
    chrome = _his_chrome()
    chrome.opens_tab = True
    sess, brain, logs = multi_session(tmp_path, [[{"action": "look"}], DONE], chrome)
    run(sess, "go to example.com and find the price")
    ww = sess.working
    assert ww.number == 2 and 2 in ww.made and ww.task_tabs
    _in_task(sess)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or answer
    return sess, chrome, asked


def test_a_tab_he_opens_in_a_window_the_task_made_is_his(tmp_path):
    sess, chrome, asked = _made_browser(tmp_path)
    w = chrome.wins[2]
    task_tab = w["selected"]
    click = Action("click", element=1)
    assert sess._gate_question(click, None, _obs(chrome, 2))[0] == ""  # its own tab in front
    w["tabs"].append(TabRef("Bank - Statement"))  # he opens a tab there (no read since)
    w["selected"] = w["tabs"][-1]
    assert sess._gate_question(click, None, _obs(chrome, 2))[0].startswith("I'm about to")
    w["selected"] = task_tab
    before = sess._place_snapshot(chrome.pid, only=2)  # one of the task's actions; he opens a tab meanwhile
    w["tabs"].append(TabRef("Inbox - Gmail"))
    w["selected"] = w["tabs"][-1]
    sess.control.last_user_input = time.monotonic() + 10
    sess._after_action(click, "ok", before)
    assert sess.working.is_his_tab(len(w["tabs"]) - 1, w["selected"])
    assert sess._gate_question(click, None, _obs(chrome, 2))[0].startswith("I'm about to")


def test_a_tab_of_his_in_front_of_a_window_it_made_asks_before_its_own_tabs_are_known(tmp_path):
    sess, chrome, asked = _made_browser(tmp_path)
    ww, w = sess.working, chrome.wins[2]
    ww.task_tabs, ww.task_tab = [], None  # nothing known of its own tabs yet
    ww.his_tabs.append((len(w["tabs"]) - 1, w["selected"]))  # the tab in front is one of his
    assert sess._gate_question(Action("click", element=1), None, _obs(chrome, 2))[0].startswith("I'm about to")


def test_in_a_window_it_made_a_tab_with_no_element_is_told_by_its_position(tmp_path):
    from wingman.live.working_window import Tab

    sess, chrome, asked = _made_browser(tmp_path)
    sess.desktop.tabs = lambda pid, number: [Tab(None, False, "", (0, 0, 90, 20)), Tab(None, True, "", (90, 0, 90, 20))]
    sess.working.his_tabs.append((1, None))  # the tab at position 1 is one he opened
    assert sess._gate_question(Action("click", element=1), None, _obs(chrome, 2))[0].startswith("I'm about to")


def test_reopening_a_closed_tab_always_asks_and_the_tab_it_brings_back_is_his(tmp_path):
    sess, chrome, asked = _made_browser(tmp_path)
    before = len(chrome.log)
    sess.runner.run(Action("key", keys="cmd+shift+t"), _obs(chrome, 2))  # in the window the task made
    assert asked == ["I'm about to press cmd+shift+t in Google Chrome. OK?"]
    assert ("key", None, "cmd+shift+t") in chrome.log[before:]
    w = chrome.wins[2]
    snap = sess._place_snapshot(chrome.pid, only=2)
    w["tabs"].append(TabRef("Bank - Statement"))  # what cmd+shift+t brought back, with no input of his
    w["selected"] = w["tabs"][-1]
    sess._after_action(Action("key", keys="cmd+shift+t"), "ok", snap)
    assert sess.working.is_his_tab(len(w["tabs"]) - 1, w["selected"])
    assert sess._gate_question(Action("click", element=1), None, _obs(chrome, 2))[0].startswith("I'm about to")
    sess.runner.run(Action("key", keys="cmd+shift+t"), _obs(chrome, 2))
    assert len(asked) == 2  # every time: a yes is never kept for it (a yes naming his tab covers that tab)
    sess.runner.run(Action("key", keys="cmd+shift+t"), _obs(chrome, 2))
    assert len(asked) == 3


# ---------------------------------------------------------------- F10: "Use its window?" names the window

def test_use_its_window_names_the_window_when_the_app_has_several(tmp_path):
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Secret plan.txt", page=[("AXTextArea", "", "")], kind="document")
    stocks = Windows(name="Stocks", pid=90, browser=False, bundle="com.apple.stocks")
    stocks.window(2, "Apple   Inc.", page=[("AXButton", "Add", "")], kind="")
    stocks.window(3, "Watchlist", page=[("AXButton", "Add", "")], kind="")
    sess, brain, logs = multi_session(tmp_path, [DONE], textedit, stocks)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    run(sess, "in Stocks, add Apple")
    assert asked == ["I haven't worked in Stocks before. Use its window “Apple Inc.”?"]


# ---------------------------------------------------------------- F11: mutants that survived

def test_a_new_tab_in_a_window_of_his_does_not_make_the_window_the_tasks(tmp_path):
    """place._find_new_place: a new tab found in a window that was there before is not a window the task made (its
    other tabs are his): a change there still asks."""
    chrome = _his_chrome()
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "summarise this page")
    _in_task(sess)
    before = sess._place_snapshot(chrome.pid)
    w = chrome.wins[1]
    w["tabs"].append(TabRef("New Tab"))  # its own cmd+t, in his window
    w["selected"] = w["tabs"][-1]
    sess._find_new_place(chrome.pid, before, "ok")
    assert 1 not in sess.working.made and sess.working.his_tabs
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    assert sess._gate_question(Action("key", keys="cmd+w"), None, _obs(chrome, 1))[0] == (
        "I'm about to close your open page in Google Chrome. OK?")


def test_a_key_up_or_a_key_aimed_at_an_element_with_no_reference_lands_where_the_keyboard_is(tmp_path):
    sess, app, asked = _made(tmp_path)
    app.focus = 1  # his document has the keyboard
    obs = _obs(app, 2)
    assert sess._landing(Action("key_up", keys="space"), None, obs, app.pid) == 1
    loose = Element(99, "AXTextArea", "", "", 20, 40, 120, 20, ref=None)  # an element it cannot aim at
    assert sess._landing(Action("key", element=99, keys="return"), loose, obs, app.pid) == 1
    assert sess._landing(Action("type", element=99, text="hi"), loose, obs, app.pid) == 1
    app.focus = 2
    sess._forget_now()  # held keys take the focus read less than FOCUS_TTL_S ago
    assert sess._landing(Action("key_up", keys="space"), None, obs, app.pid) == 2


@pytest.mark.parametrize("case", ["pinned", "other app", "no process", "no new-document command", "not cmd+n"])
def test_only_its_own_new_window_command_while_nothing_is_settled_in_that_app_passes_unasked(tmp_path, case):
    """place._run_own lets the gate pass cmd+n only when it is a key, cmd+n, for a process, while that very app's
    window is withheld and the app's own new-document command is cmd+n; any other action it runs is asked about."""
    sess, brain, logs, app, asked = _front_doc(tmp_path, answer=False)
    _in_task(sess)
    sess.runner.guard = None  # the gate alone (the guard refuses some of these on its own)
    keys, pid = "cmd+n", app.pid
    if case == "other app":
        sess._withhold_window(77)
    elif case == "no process":
        sess._withhold_window(None)
        pid = None
    elif case == "no new-document command":
        sess._withhold_window(app.pid)
        app.bundle = "com.apple.Preview"
    elif case == "not cmd+n":
        sess._withhold_window(app.pid)
        keys = "cmd+t"
    before = len(app.log)
    sess._run_own(Action("key", keys=keys), "Opening", pid, "TextEdit")
    assert asked and app.log[before:] == [], case
    sess2, brain2, logs2, app2, asked2 = _front_doc(tmp_path / "own", answer=False)
    _in_task(sess2)
    sess2._withhold_window(app2.pid)
    sess2._run_own(Action("key", keys="cmd+n"), "Opening", app2.pid, "TextEdit")
    assert asked2 == [] and ("key", None, "cmd+n") in app2.log  # the one that passes
