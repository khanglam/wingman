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


def _late(sess, app, number, after):
    """Window `number` shows in the window list only `after` seconds after it was made (a dialog's animation)."""
    windows, made = sess.desktop.windows, {}

    def listed(pid):
        out = windows(pid)
        for w in out:
            if w.number == number and number not in made:
                made[number] = sess.clock()
        return [w for w in out if w.number != number or sess.clock() - made[number] >= after]

    sess.desktop.windows = listed


def test_a_dialog_300_ms_after_its_own_click_is_the_tasks_and_changed_without_asking(tmp_path):
    """G9: after any action of the task's the app's windows are polled up to the bound: a dialog that shows 300 ms
    after its click is adopted (it is the task's: typing there asks nothing), not taken for his."""
    passes = [[{"action": "click", "label": "Save"}], [{"action": "type", "element": 1, "text": "my name"}],
              [{"action": "done", "summary": "ok", "success": True}]]
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Draft", page=[("AXButton", "Save", ""), ("AXTextArea", "", "")], kind="document")
    real = app.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "click" and getattr(ref, "label", "") == "Save" and 7 not in app.wins:
            app.window(7, "Save", x=100, page=[("AXTextField", "Save As", "")], kind="")  # a panel: no document
            app.focus = 7
        return out

    app.execute = execute
    sess, brain, logs = session(tmp_path, passes, app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    _late(sess, app, 7, 0.3)
    sess.pin_target = 9  # his draft is pointed at by the harness: only the dialog's own status is in question
    run(sess, "save this document")
    assert 7 in sess.working.appeared and sess.working.number == 7
    assert asked == [] and app.wins[7]["els"][0].value == "my name"


def test_a_window_that_shows_after_the_bound_is_said_truly_and_use_it_adopts_it(tmp_path):
    """G9: a window that opens later (or unfocused) is not the task's; a key meant for it says one true line, not
    "another of your windows has the keyboard", and "use it" adopts it."""
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Draft", page=[("AXButton", "Save", ""), ("AXTextArea", "", "")], kind="document")
    sess, brain, logs = session(tmp_path, [[{"action": "wait", "seconds": 0.1}]], app)
    run(sess, "summarise this document")
    from wingman.actions import Action

    sess.task_active = True
    sess.skills._task()
    app.window(7, "Export", x=100, page=[("AXTextField", "Name", "")], kind="document")
    app.focus = 7  # it opened after the bound: which action (or he) opened it is not known
    out = sess.runner.run(Action("key", keys="return"), app.observe(False, app.pid, window=1))
    line = "A window opened that I can't be sure is mine — say “use it” or point me at it."
    assert line in out and any(line in entry for entry in logs)
    assert not any("another of your windows has the keyboard" in entry for entry in logs)
    run(sess, "use it")
    assert sess.working.number == 7 and 7 in sess.working.pointed


def _tab_case(tmp_path, his_input=False, long_action=False):
    from test_working_window import TabRef
    from wingman.actions import Action

    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], tabs=["Reaction"], selected="Reaction")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, 'press Start in the "Reaction" window')
    sess.task_active = True
    sess.observer.observe(False, app.pid)  # its first read
    before = sess._before_action(Action("key", keys="cmd+t"))
    w = app.wins[1]
    w["tabs"].append(TabRef("New Tab"))
    w["selected"] = w["tabs"][-1]
    if his_input:
        sess.control.last_user_input = time.monotonic() + 1
    if long_action:
        sess.clock.now += 5.0
    sess._after_action(Action("key", keys="cmd+t"), "ok", before)
    return sess, app, w["tabs"][-1]


def test_a_tab_that_appears_after_its_action_is_the_tasks_only_without_his_input_and_in_time(tmp_path):
    """D5f: a new tab is the task's only if it came within the bound and he gave no input meanwhile."""
    sess, app, tab = _tab_case(tmp_path / "ok")
    assert sess.working.is_task_tab(1, tab)
    sess, app, tab = _tab_case(tmp_path / "his", his_input=True)
    assert not sess.working.is_task_tab(1, tab)
    sess, app, tab = _tab_case(tmp_path / "long", long_action=True)
    assert not sess.working.is_task_tab(1, tab)


def test_with_the_input_watcher_off_no_window_that_appears_is_the_tasks(tmp_path):
    """D5 fails closed: when his input cannot be seen, a new window may have been his."""
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Draft", page=[("AXButton", "Save", ""), ("AXTextArea", "", "")], kind="")
    real = app.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "click" and getattr(ref, "label", "") == "Save" and 7 not in app.wins:
            _opens_dialog(app, None)
        return out

    app.execute = execute
    sess, brain, logs = session(tmp_path, PASSES, app)
    sess.control.tap_ok = False
    run(sess, "save this document")
    assert 7 not in sess.working.mine and 7 not in sess.working.appeared


def test_a_document_its_own_action_opens_is_worked_in_but_asked_about(tmp_path):
    """His file opened by the task's own Return in an Open panel is not "made" by the task: its first change asks."""
    passes = [[{"action": "click", "label": "Open"}], [{"action": "type", "element": 1, "text": "x"}],
              [{"action": "done", "summary": "ok", "success": True}]]
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Open", page=[("AXButton", "Open", "")], kind="")
    real = app.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "click" and getattr(ref, "label", "") == "Open" and 7 not in app.wins:
            app.window(7, "Taxes 2026.rtf", page=[("AXTextArea", "", "his taxes")], kind="document")
            app.focus = 7
        return out

    app.execute = execute
    sess, brain, logs = session(tmp_path, passes, app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    sess.pin_target = 9
    run(sess, "open my file")
    assert 7 not in sess.working.appeared and app.wins[7]["els"][0].value == "his taxes"
    assert asked == ["I'm about to type into your open document in TextEdit. OK?"]
