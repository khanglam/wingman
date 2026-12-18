"""Windows that appear (docs/working-window.md): after the task's action, a new window is looked for at the next read
and before the next action, never waited for. The focused one, with no input of his since the action began, is where
the task works while it is open; it is the task's own only by A5 (test_changes_ask_first.py); any other is his."""

import time

import pytest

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


def test_windows_that_appear_cost_no_waiting(tmp_path):
    """C: four actions that may open a window add no time (the fake clock), and a dialog that shows only after the
    action is still found at the next read."""
    from wingman.actions import Action

    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Doc", page=[("AXTextArea", "", "")] + [("AXButton", f"B{i}", "") for i in range(3)],
               kind="document")
    sess, brain, logs = session(tmp_path, [], app)
    sess.pin_target = 9
    run(sess, "summarise this document")
    sess.task_active = True
    sess.skills._task()
    t0 = sess.clock()
    for action in (Action("click", element=2), Action("key", keys="down"), Action("key", keys="return"),
                   Action("click", element=3)):
        before = sess._before_action(action)
        sess.runner.run(action, app.observe(False, 9, window=1))
        sess._after_action(action, "ok", before)
    assert sess.clock() - t0 < 0.01
    _opens_dialog(app, sess)  # it shows a moment after the last click, before the next read
    sess._read_app()
    assert sess.working.number == 7 and 7 in sess.working.mine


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


def _typing_during_cmd_n(app, second=False):
    """He keeps using the Mac while it opens its own window (second: another new window appears too)."""
    real = app.execute

    def typed(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "key" and action.keys == "cmd+n":
            app.on_cmd_n()
            if second:
                app.window(5, "Untitled 2", page=[("AXTextArea", "", "")], kind="document")
        return out

    app.execute = typed


def _textedit():
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "notes.txt", page=[("AXTextArea", "", "his")], kind="document")
    return app


@pytest.mark.parametrize("browser", [False, True])
def test_its_own_new_window_is_taken_while_he_uses_the_keyboard(tmp_path, browser):
    """The one window that was not there before its own cmd+n is the task's, whatever he typed meanwhile (UAT: every
    browser task failed with the owner at the machine)."""
    from test_working_window import _his_chrome, multi_session

    app = _his_chrome() if browser else _textedit()
    if browser:
        app.opens_tab = True
    _typing_during_cmd_n(app)
    sess, brain, logs = multi_session(tmp_path, [[{"action": "done", "summary": "ok", "success": True}]], app)
    app.on_cmd_n = lambda: setattr(sess.control, "last_user_input", time.monotonic())
    run(sess, "go to example.com and find the price" if browser else "Open TextEdit and write hi")
    assert sess.working.number == 2 and 2 in sess.working.made, logs
    assert 1 not in app.reads
    assert not any("none appeared" in line or "You used the keyboard" in line for line in logs)


def test_two_new_windows_after_its_own_command_are_neither_taken(tmp_path):
    app = _textedit()
    _typing_during_cmd_n(app, second=True)
    sess, brain, logs = session(tmp_path, [], app)
    app.on_cmd_n = lambda: setattr(sess.control, "last_user_input", time.monotonic())
    run(sess, "Open TextEdit and write hi")
    assert sess.working.withheld and not {1, 2, 5} & set(app.reads)
    assert any("Several new windows appeared in TextEdit" in line for line in logs)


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


def test_a_save_panel_its_own_click_opens_over_his_window_is_worked_in_but_his(tmp_path):
    """A dialog its click opens is found at the next read and worked in; it is a panel over his window, so typing
    there asks (A5)."""
    passes = [[{"action": "click", "label": "Save"}], [{"action": "type", "element": 1, "text": "my name"}],
              [{"action": "done", "summary": "ok", "success": True}]]
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Draft", page=[("AXButton", "Save", ""), ("AXTextArea", "", "")], kind="document")
    real = app.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "click" and getattr(ref, "label", "") == "Save" and 7 not in app.wins:
            app.window(7, "Save", x=100, page=[("AXTextField", "Save As", "")], kind="", role="dialog")
            app.focus = 7
        return out

    app.execute = execute
    sess, brain, logs = session(tmp_path, passes, app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    sess.pin_target = 9  # his draft is pointed at by the harness: only the dialog's own status is in question
    run(sess, "save this document")
    assert sess.working.number == 7 and 7 not in sess.working.appeared
    assert asked == ["I'm about to type “my name” into your open window “Save” in TextEdit. OK?"]
    assert app.wins[7]["els"][0].value == "my name"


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
    line = "A window opened that I can't be sure is mine — to have me work in it, click it, then say “use it”."
    assert line in out and any(line in entry for entry in logs)
    assert not any("another of your windows has the keyboard" in entry for entry in logs)
    run(sess, "use it")
    assert sess.working.number == 7 and 7 in sess.working.pointed


@pytest.mark.parametrize("said", ["use it and add hi", "use it, then type hello", "ok use the other one", "it"])
def test_only_the_exact_forms_of_use_it_choose_the_window_that_opened(tmp_path, said):
    """M29: "use it" chooses the window only in its own exact forms; any other text is a correction, not a choice."""
    from wingman.actions import Action

    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Draft", page=[("AXButton", "Save", ""), ("AXTextArea", "", "")], kind="document")
    sess, brain, logs = session(tmp_path, [[{"action": "wait", "seconds": 0.1}]] * 3, app)
    run(sess, "summarise this document")
    sess.task_active = True
    sess.skills._task()
    app.window(7, "Export", x=100, page=[("AXTextField", "Name", "")], kind="document")
    app.focus = 7
    sess.runner.run(Action("key", keys="return"), app.observe(False, app.pid, window=1))
    assert sess._use_it == (9, 7)
    run(sess, said)
    assert 7 not in sess.working.pointed and sess.working.number != 7


def _tab_case(tmp_path, his_input=False):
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
    sess._after_action(Action("key", keys="cmd+t"), "ok", before)
    return sess, app, w["tabs"][-1]


def test_a_tab_that_appears_after_its_action_is_the_tasks_only_without_his_input(tmp_path):
    """A new tab is the task's only if he gave no input since its action began."""
    sess, app, tab = _tab_case(tmp_path / "ok")
    assert sess.working.is_task_tab(1, tab)
    sess, app, tab = _tab_case(tmp_path / "his", his_input=True)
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
    assert asked == ["I'm about to type “x” into your open document “Taxes 2026.rtf” in TextEdit. OK?"]
