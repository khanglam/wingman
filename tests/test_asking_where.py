"""D1/D2: when a request does not say where, Wingman asks one question and reads nothing until he answers; his
answer settles the place and the request goes on; a follow-up keeps the previous task's window."""

from test_working_window import Windows, multi_session, run, session  # noqa: F401

QUESTION = ("Where should I do this? 1 – in a new TextEdit document, 2 – in the window in front (TextEdit: your open "
            "document), or tell me the app.")


def _his_textedit(tmp_path, passes=()):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Secret plan.txt", page=[("AXTextArea", "", "his private note: call the bank")], kind="document")
    sess, brain, logs = session(tmp_path, list(passes), app)
    return sess, brain, logs, app


def asked(logs):
    return [line[2:].strip() for line in logs if line.startswith("🪟")]


def test_a_request_that_does_not_say_where_asks_and_reads_nothing(tmp_path):
    sess, brain, logs, app = _his_textedit(tmp_path)
    run(sess, "make a new note saying hi")
    assert asked(logs) == [QUESTION]
    assert app.reads == [] and brain.calls == [] and app.log == [] and sess.working.withheld
    assert sess.control.paused.is_set() and "Secret plan" not in "\n".join(logs)


def test_answer_1_makes_its_own_document_and_the_request_goes_on_unretyped(tmp_path):
    sess, brain, logs, app = _his_textedit(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]])
    run(sess, "make a new note saying hi")
    run(sess, "1")
    assert app.log[0] == ("key", None, "cmd+n") and sess.working.number == 2
    assert app.wins[2]["els"][0].value == "hi" and app.wins[1]["els"][0].value == "his private note: call the bank"
    assert 1 not in app.reads and brain.calls and brain.calls[0]["prompt"].count("make a new note saying hi")
    assert "1" not in sess.typed


def test_answer_2_or_the_window_in_front_adopts_it_as_pointed_at(tmp_path):
    for answer in ("2", "the window in front", "this one"):
        sess, brain, logs, app = _his_textedit(tmp_path / answer.replace(" ", "_"))
        run(sess, "make a new note saying hi")
        run(sess, answer)
        assert sess.working.number == 1 and 1 in sess.working.pointed and ("key", None, "cmd+n") not in app.log


def test_answer_with_an_apps_name_works_there_and_nonsense_is_asked_again(tmp_path):
    sess, brain, logs, app = _his_textedit(tmp_path)
    run(sess, "make a new note saying hi")
    run(sess, "Flurble")
    assert asked(logs)[-1] == "I don't know an app called “Flurble”. Say 1 or 2, or the app's name."
    assert app.reads == [] and sess.working.withheld
    run(sess, "text edit")
    assert app.log[0] == ("key", None, "cmd+n") and sess.working.number == 2


def test_open_an_app_that_is_not_installed_asks_instead_of_using_the_window_in_front(tmp_path):
    sess, brain, logs, app = _his_textedit(tmp_path)
    sess.apps = lambda: ["TextEdit", "Safari"]
    run(sess, "open Brave and search for cats")
    assert asked(logs) == ["I don't know an app called “Brave” on this Mac. " + QUESTION]
    assert app.reads == [] and app.log == []


def test_the_owners_wordings_that_were_taken_for_his_window_never_touch_it(tmp_path):
    for i, request in enumerate(["Please do this: open TextEdit and write hello", "Open Text Edit and write hello",
                                 "make a new note saying hi", "try again", "summarize my Slack messages",
                                 "abre Notas y escribe hola", "Note: buy milk",
                                 "Open TextEdit and write hello from here", "open TextEdit and write hello. Thanks, "
                                 "that file was great"]):
        sess, brain, logs, app = _his_textedit(tmp_path / str(i), [[{"action": "type", "element": 1, "text": "x"}]])
        sess.apps = lambda: ["TextEdit", "Notes", "Messages", "Mail", "Slack"]
        run(sess, request)
        assert 1 not in app.reads and app.wins[1]["els"][0].value == "his private note: call the bank", request
        assert sess.working.number != 1, request


def test_the_terminal_wingman_runs_in_is_said_as_such(tmp_path):
    app = Windows(name="Terminal", pid=77, browser=False, bundle="com.apple.Terminal")
    app.window(1, "wingman — zsh", page=[("AXTextArea", "", "$ wingman run")], kind="document")
    sess, brain, logs = session(tmp_path, [], app)
    sess.runner.host_pid = 77
    run(sess, "write a poem")
    assert asked(logs) == ["The window in front is the terminal I'm running in — tell me the app."]
    assert app.reads == []


def test_a_follow_up_keeps_the_previous_tasks_window_and_never_the_front_one(tmp_path):
    sess, brain, logs, app = _his_textedit(tmp_path, [[{"action": "done", "summary": "ok", "success": True}]] * 3)
    run(sess, "Open TextEdit and write hello")
    assert sess.working.number == 2 and not sess.task_active
    app.focus = 1  # he went back to his own document
    run(sess, "now make it bold")
    assert sess.working.number == 2 and 1 not in app.reads and app.log.count(("key", None, "cmd+n")) == 1
    del app.wins[2]  # gone: the previous request's decision again (its own new document)
    app.focus = 1
    run(sess, "try again")
    assert app.log.count(("key", None, "cmd+n")) == 2 and sess.working.number in app.wins and 1 not in app.reads


def test_a_request_that_creates_nothing_reads_the_window_in_front_and_asks_before_changing_it(tmp_path):
    """G5b: "check my email" names no app and makes nothing: the window in front is read (not pointed), and the first
    change there is asked about; a no leaves his document as it was."""
    sess, brain, logs, app = _his_textedit(tmp_path, [[{"action": "type", "element": 1, "text": "x"}]])
    questions = []
    sess.runner.confirm = lambda d, r: questions.append(d) or False
    run(sess, "check my email")
    assert sess.working.number is None or 1 not in sess.working.pointed
    assert questions == ["I'm about to type into your open document in TextEdit. OK?"]
    assert app.wins[1]["els"][0].value == "his private note: call the bank"
