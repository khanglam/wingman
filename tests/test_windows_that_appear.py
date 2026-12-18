"""D5: a window or tab that appears counts as the task's only if it appeared within a short bound after the task's
own action ended, with no input of his in between, and (a window) is the focused one; else it is his."""

import time

from test_working_window import Windows, run, session  # noqa: F401


def _doc_with_save(tmp_path, passes, on_click=None, request="save this document"):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Draft", page=[("AXButton", "Save", ""), ("AXTextArea", "", "")], kind="")
    real = app.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "click" and getattr(ref, "label", "") == "Save" and 7 not in app.wins:
            (on_click or _opens_dialog)(app, sess)
        return out

    app.execute = execute
    sess, brain, logs = session(tmp_path, passes, app)
    run(sess, request)
    return sess, brain, logs, app


def _opens_dialog(app, sess, focus=True):
    app.window(7, "Save", x=100, page=[("AXTextField", "Save As", "his other file name")])
    if focus:
        app.focus = 7


PASSES = [[{"action": "click", "label": "Save"}], [{"action": "wait", "seconds": 0.1}]]


def test_a_dialog_right_after_its_own_click_with_no_input_of_his_is_the_tasks(tmp_path):
    sess, brain, logs, app = _doc_with_save(tmp_path, PASSES)
    assert 7 in sess.working.mine and sess.working.number == 7


def test_a_window_that_appears_after_his_own_input_is_his(tmp_path):
    def he_clicked(app, sess):
        sess.control.last_user_input = time.monotonic()  # he clicked something himself meanwhile
        _opens_dialog(app, sess)

    sess, brain, logs, app = _doc_with_save(tmp_path, PASSES, he_clicked)
    assert 7 not in sess.working.mine and sess.working.number != 7 and 7 not in app.reads


def test_a_new_window_that_is_not_the_focused_one_is_his(tmp_path):
    sess, brain, logs, app = _doc_with_save(tmp_path, PASSES, lambda a, s: _opens_dialog(a, s, focus=False))
    assert 7 not in sess.working.mine and 7 not in app.reads


def test_a_long_action_does_not_widen_the_interval(tmp_path):
    def slow(app, sess):  # the click took 3 s; the window appeared some time during it
        _opens_dialog(app, sess)
        sess.clock.now += 3.0

    sess, brain, logs, app = _doc_with_save(tmp_path, PASSES, slow)
    assert 7 not in sess.working.mine and 7 not in app.reads


def test_a_window_that_shows_after_the_bound_of_its_own_command_is_not_taken(tmp_path):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "notes.txt", page=[("AXTextArea", "", "his")], kind="document")
    real, shows = app.execute, {}

    def late(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "key" and action.keys == "cmd+n":
            shows["at"] = sess.clock() + 2.5  # it shows only after the 2 s bound
        return out

    app.execute = late
    sess, brain, logs = session(tmp_path, [], app)
    windows = sess.desktop.windows
    sess.desktop.windows = lambda pid: [w for w in windows(pid) if w.number != 2 or sess.clock() >= shows["at"]]
    run(sess, "Open TextEdit and write hi")
    assert sess.working.number is None and sess.working.withheld and 2 not in app.reads
    assert any("none appeared, so I did not work in yours" in line for line in logs)


def test_its_own_new_window_is_not_taken_when_he_used_the_keyboard_meanwhile(tmp_path):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "notes.txt", page=[("AXTextArea", "", "his")], kind="document")
    real = app.execute

    def typed(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "key" and action.keys == "cmd+n":
            sess.control.last_user_input = time.monotonic()
        return out

    app.execute = typed
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "Open TextEdit and write hi")
    assert sess.working.withheld and 2 not in app.reads and 1 not in app.reads
    assert any("You used the keyboard or mouse while I opened my window" in line for line in logs)


def test_a_tab_he_opens_later_in_its_window_is_his_and_never_read(tmp_path):
    from test_working_window import TabRef

    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], tabs=["Reaction"], selected="Reaction")

    def he_opens_a_tab(n):
        if n == 1:
            w = app.wins[1]
            w["tabs"].append(TabRef("Bank - Statement"))  # he opened his bank in a new tab there
        if n == 2:
            app.wins[1]["selected"] = app.wins[1]["tabs"][-1]  # and switched to it

    passes = [[{"action": "wait", "seconds": 0.1}], [{"action": "wait", "seconds": 0.1}],
              [{"action": "wait", "seconds": 0.1}]]
    sess, brain, logs = session(tmp_path, passes, app)
    brain.on_pass = he_opens_a_tab
    run(sess, "press Start on the reaction page")
    assert all("Bank" not in c["prompt"] for c in brain.calls)
    assert len(sess.working.his_tabs) == 1 and sess.working.is_his_tab(1, app.wins[1]["tabs"][1])


def test_an_address_with_another_app_in_front_gets_its_own_browser_window_first(tmp_path):
    """D8 (the reviewer's test_gap): TextEdit in front, Chrome running with his tabs: the page opens in a new window
    of the task's, never as a tab in his window."""
    from test_working_window import _his_chrome, multi_session

    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Secret plan.txt", page=[("AXTextArea", "", "the plan")], kind="document")
    chrome = _his_chrome()
    chrome.opens_tab = True
    sess, brain, logs = multi_session(tmp_path, [[{"action": "look"}]], textedit, chrome)
    run(sess, "go to example.com and find the price")
    keys = [(k, v) for k, _, v in chrome.log]
    assert keys[:2] == [("key", "cmd+n"), ("open_url", "https://example.com")]
    assert [t.title for t in chrome.wins[1]["tabs"]] == ["Inbox - Gmail", "Bank - Statement"]
    assert sess.working.pid == chrome.pid and sess.working.number == 2 and 2 in sess.working.made
    assert 1 not in chrome.reads and textedit.reads == []
