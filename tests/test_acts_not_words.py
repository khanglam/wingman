"""The fourth review's scenarios (r9/t), as repository tests: exemption from the write gate comes from acts, never
from words (G1); the where-question's answers (G6); per-app answers kept only when he gave them (G7); the
confirmation card (G8); `wingman run` with no terminal (G6)."""

import pytest

from test_working_window import Windows, run, session  # noqa: F401

PLAN = "the plan"


def _his_doc(tmp_path, passes, answer=True, extra=()):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Secret plan.txt", page=[("AXTextArea", "", PLAN), *extra], kind="document")
    sess, brain, logs = session(tmp_path, list(passes), app)
    asked = []
    answers = iter(answer) if isinstance(answer, (list, tuple)) else None
    sess.runner.confirm = lambda d, r: asked.append(d) or (next(answers) if answers is not None else answer)
    sess.apps = lambda: ["TextEdit", "Notes", "Safari"]
    return sess, brain, logs, app, asked


def _value(app, number=1):
    return app.wins[number]["els"][0].value


# ---------------------------------------------------------------- r9/test_r9_pointed.py

@pytest.mark.parametrize("request_", [
    "Open TextEdit and write hello from here",
    "Open TextEdit and write hello, I'll be here",
    "Open TextEdit and write the same note as yesterday",
    "Open TextEdit and write hello. Thanks, that file was great",
    "Open TextEdit and write hi",
])
def test_his_document_is_never_typed_into_without_asking_whatever_the_words(tmp_path, request_):
    sess, brain, logs, app, asked = _his_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hello"}]])
    run(sess, request_)
    assert not (_value(app) == "hello" and not asked), "typed into his doc with no question"
    assert 1 not in sess.working.pointed


# ---------------------------------------------------------------- after a no

def test_no_then_continue_never_changes_that_window(tmp_path):
    sess, brain, logs, app, asked = _his_doc(tmp_path, [[{"action": "type", "element": 1, "text": "x"}]] * 4,
                                             answer=[False, True, True], extra=[("AXButton", "blue", "")])
    run(sess, "press the button that says blue")
    assert len(asked) == 1 and not sess.task_active  # a no ends the task
    run(sess, "continue")  # nothing waits: a word to Wingman, no window
    assert _value(app) == PLAN and len(asked) == 1


# ---------------------------------------------------------------- follow-ups (G5f)

def test_a_follow_up_needs_a_short_time_the_same_app_in_front_and_follow_up_words(tmp_path):
    sess, brain, logs, app, asked = _his_doc(tmp_path, [[{"action": "done", "summary": "ok", "success": True}]] * 6)
    run(sess, "Open TextEdit and write hello")
    assert sess.working.number == 2
    app.focus = 1
    run(sess, "make it bigger")  # a dummy "it": not a follow-up; the window in front (his), not pointed
    assert sess.working.number == 1 and 1 not in sess.working.pointed
    run(sess, "Open TextEdit and write hello")
    mine = sess.working.number
    sess.clock.now += 200  # longer than FOLLOW_UP_S
    app.focus = 1
    run(sess, "now make it bold")
    assert sess.working.number != mine


# ---------------------------------------------------------------- G7: per-app answers

def _unknown_app(tmp_path, answer, asks_him, mode="drive"):
    app = Windows(name="Scrivener", pid=21, browser=False, bundle="com.example.scrivener")
    app.window(1, "Mine", page=[("AXTextArea", "", "his words")], kind="document")
    sess, brain, logs = session(tmp_path, [], app)
    sess.s.home = tmp_path

    def confirm(d, r):
        return answer

    if asks_him:
        confirm.asks_him = True
    sess.runner.confirm = sess._confirm_with(confirm)
    sess.runner.mode = mode
    run(sess, "In Scrivener, write hello")
    from wingman.memory import CapabilityStore

    return CapabilityStore(tmp_path).choice("com.example.scrivener", "use_window")


def test_only_his_own_yes_or_no_is_remembered_per_app(tmp_path):
    assert _unknown_app(tmp_path / "his", True, asks_him=True) is True
    assert _unknown_app(tmp_path / "no", False, asks_him=True) is False
    assert _unknown_app(tmp_path / "bench", True, asks_him=False) is None    # confirm=lambda: True
    assert _unknown_app(tmp_path / "timeout", None, asks_him=True) is None   # "not now": asked again next time
    assert _unknown_app(tmp_path / "dry", True, asks_him=True, mode="dry_run") is None


def test_the_bench_confirms_by_itself_and_the_dialog_is_answered_by_him():
    from wingman.safety import ask_dialog

    assert getattr(ask_dialog, "asks_him", False) is True
    import inspect

    from wingman import cli

    assert "confirm=lambda description, reason: True" in inspect.getsource(cli.cmd_bench)


# ---------------------------------------------------------------- G8: the confirmation card

def test_the_card_shows_the_gates_own_sentence():
    from wingman.live.face import Face

    q = "I'm about to type into your open document in TextEdit. OK?"
    assert Face.card_question(q, "Typing 'hello'") == q
    assert Face.card_question("type 'hello'", "Typing 'hello'") == "Allow typing 'hello'?"


def test_a_keystroke_he_was_typing_is_never_an_approval():
    from wingman.live.face import CONFIRM_ARM_S, TYPED_RECENTLY_S, Face

    assert not Face.confirm_key_ok(shown_at=100.0, now=100.0 + CONFIRM_ARM_S / 2)
    assert Face.confirm_key_ok(shown_at=100.0, now=100.0 + CONFIRM_ARM_S)
    assert not Face.may_take_keys(typed_at=100.0, now=100.0 + TYPED_RECENTLY_S / 2)
    assert Face.may_take_keys(typed_at=100.0, now=100.0 + TYPED_RECENTLY_S) and Face.may_take_keys(None, 0.0)


# ---------------------------------------------------------------- G6: `wingman run` with no terminal

def test_wingman_run_with_no_terminal_ends_at_once_with_the_question():
    import threading

    from wingman.live.console import Console

    class Session:
        waiting_question = ""
        can_ask = True
        ended = threading.Event()

        def end_unanswered(self):
            self.ended.set()

    class Agent:
        session = Session()

        def run(self, request, timeout):
            assert self.session.can_ask is False  # no terminal: a question ends the task, no dialog either
            self.session.waiting_question = "I don't know an app called “Flurble” on this Mac."
            assert self.session.ended.wait(5.0), "it waited for an answer nobody can give"
            return {"success": False}

    import queue

    lines = queue.Queue()
    lines.put(None)
    result = Console(Agent(), lines, interactive=False, timeout=3600).run_one("open Flurble")
    assert result == {"success": False}


def test_the_unanswered_question_is_the_tasks_ending_with_how_to_run_it_without_one(tmp_path):
    sess, brain, logs, app, asked = _his_doc(tmp_path, [])
    run(sess, "open Flurble and write hi")
    question = sess.waiting_question
    assert question == "I don't know an app called “Flurble” on this Mac. Which app should I use?"
    sess.end_unanswered()
    sess.tick(0)
    assert not sess.task_active and sess.unanswered and f"🛑 {question}" in logs
    assert logs[-1].strip().startswith("To run it without a question, name the app in the request")


@pytest.mark.parametrize("which", ["gate", "per-app"])
def test_with_no_terminal_the_gate_and_the_per_app_question_end_the_task_without_a_dialog(tmp_path, which):
    shown = []
    if which == "gate":
        sess, brain, logs, app, asked = _his_doc(tmp_path, [[{"action": "type", "element": 1, "text": "x"}]])
        request = "add a line to this document"
    else:
        app = Windows(name="Scrivener", pid=21, browser=False, bundle="com.example.scrivener")
        app.window(1, "Mine", page=[("AXTextArea", "", PLAN)], kind="document")
        sess, brain, logs = session(tmp_path, [], app)
        request = "In Scrivener, write hello"
    sess.runner.confirm = sess._confirm_with(lambda d, r: shown.append(d) or True)  # a dialog: never shown
    sess.can_ask = False
    run(sess, request)
    assert shown == [] and not sess.task_active and sess.unanswered and _value(app) == PLAN
    assert any(line.startswith("🛑 I") and line.endswith("?") for line in logs)


def test_wingman_run_exits_2_when_it_ended_on_a_question(monkeypatch):
    from types import SimpleNamespace

    from wingman import cli
    from wingman.live import console as console_mod

    class Agent:
        session = SimpleNamespace(unanswered=True, run_dir=None)

        def close(self):
            pass

    monkeypatch.setattr(cli, "_settings", lambda args: SimpleNamespace(home=None))
    monkeypatch.setattr(cli, "_engine", lambda s, args: Agent())
    monkeypatch.setattr("wingman.live.ongoing.load_state", lambda home: None)
    monkeypatch.setattr(console_mod.Console, "run_one", lambda self, request: {"success": False})
    assert cli.cmd_run(SimpleNamespace(goal=["open", "Flurble"], dry_run=False, say=False)) == 2
    Agent.session.unanswered = False
    assert cli.cmd_run(SimpleNamespace(goal=["open", "Flurble"], dry_run=False, say=False)) == 1


# ---------------------------------------------------------------- G5: the place, with two apps

def _textedit_and(tmp_path, other):
    from test_working_window import multi_session

    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Secret plan.txt", page=[("AXTextArea", "", PLAN)], kind="document")
    sess, brain, logs = multi_session(tmp_path, [], textedit, other)
    return sess, logs, textedit


def test_in_my_mail_works_in_mails_main_window_never_a_new_message(tmp_path):
    mail = Windows(name="Mail", pid=30, browser=False)
    mail.window(4, "Inbox", page=[("AXButton", "Archive", "")], kind="document")
    sess, logs, textedit = _textedit_and(tmp_path, mail)
    run(sess, "in my Mail, archive the first email")
    assert (sess.working.pid, sess.working.number) == (30, 4) and ("key", None, "cmd+n") not in mail.log
    assert 4 not in sess.working.pointed and textedit.reads == []


def test_quit_never_makes_a_window_first_nor_launches_the_app(tmp_path):
    safari = Windows(name="Safari", pid=31, bundle="com.apple.Safari")
    safari.window(2, "News", page=[("AXStaticText", "headline", "")], tabs=["News"], selected="News")
    sess, logs, textedit = _textedit_and(tmp_path, safari)
    run(sess, "quit Safari")
    assert ("key", None, "cmd+n") not in safari.log and sess.working.pid == 31 and sess.working.number == 2
    safari.running = False
    sess2, logs2, _ = _textedit_and(tmp_path / "b", safari)
    run(sess2, "quit Safari")
    assert ("open_app", None, "Safari") not in safari.log and any("Safari isn't running." in line for line in logs2)


def test_a_question_that_needs_no_window_reads_nothing(tmp_path):
    sess, brain, logs, app, asked = _his_doc(tmp_path, [[{"action": "done", "summary": "about 3 pm",
                                                          "success": True}]])
    run(sess, "what time is it in Tokyo")
    assert app.reads == [] and asked == [] and not any(line.startswith("🪟 Where") for line in logs)


# ---------------------------------------------------------------- mutants that survived the first check

def test_with_no_window_list_at_all_the_apps_window_is_his_asked_once_and_a_no_holds(tmp_path):
    """No desktop (no window list): the app's one window counts as his, asked about once per app; a no refuses it."""
    from fakes import FakeApp, live_session
    from wingman.actions import Action

    app = FakeApp(name="Notes")
    app.add("AXButton", "Delete")
    sess, brain, logs = live_session(tmp_path, [], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    sess.task_active = True
    sess.skills._task()
    out = sess.runner.run(Action("click", element=1), app.observe(False))
    assert asked == ["I'm about to press “Delete” in your open window in Notes. OK?"] and out.startswith("not done")
    assert ("app", app.pid) in sess.working.refused and not sess.task_active and app.log == []


def test_resuming_never_pins_a_window_he_said_no_to(tmp_path):
    sess, brain, logs, app, asked = _his_doc(tmp_path, [], answer=False)
    run(sess, "summarise this document")
    sess.task_active = True
    sess.skills._task()
    from wingman.actions import Action

    sess.runner.run(Action("type", element=1, text="x"), app.observe(False, app.pid, window=1))
    assert 1 in sess.working.refused
    sess.task_active = True  # as if the task went on (a no ends it): a resume that may pin the window in front
    sess._reestablish_target("you said resume", consented=True)
    assert sess.working.number != 1 and sess.working.withheld


def test_a_tab_he_names_without_quotes_is_switched_to_but_not_pointed(tmp_path):
    app = Windows()
    app.window(1, "Bank statement", page=[("AXButton", "Pause", "")],
               tabs=["Lo-fi beats - YouTube", "Bank statement"], selected="Bank statement")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "switch to my YouTube tab and pause it")
    assert sess.working.number == 1 and 1 not in sess.working.pointed


def test_a_follow_up_needs_the_same_app_in_front(tmp_path):
    from test_working_window import multi_session

    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Secret plan.txt", page=[("AXTextArea", "", PLAN)], kind="document")
    safari = Windows(name="Safari", pid=31, bundle="com.apple.Safari")
    safari.window(2, "News", page=[("AXStaticText", "headline", "")], tabs=["News"], selected="News")
    sess, brain, logs = multi_session(tmp_path, [[{"action": "done", "summary": "ok", "success": True}]] * 4,
                                      textedit, safari)
    run(sess, "Open TextEdit and write hello")
    mine = sess.working.number
    assert sess.working.pid == 9 and mine is not None
    sess._frontmost = lambda: ("Safari", 31)  # he went to Safari
    run(sess, "now make it bold")
    assert (sess.working.pid, sess.working.number) != (9, mine)


def test_the_dialog_shows_the_plain_question_and_never_says_point_me(monkeypatch):
    """D1: `wingman run`'s dialog reads as the card does: no "Wingman wants to: I'm about to…", no "you did not
    point me at this window"."""
    import subprocess

    from wingman import safety
    from wingman.live.yours import WHY_ASKED

    seen = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **k: seen.append(argv[-1]) or
                        subprocess.CompletedProcess(argv, 0, "button returned:Allow", ""))
    q = "I'm about to type into your open document in TextEdit. OK?"
    assert safety.ask_dialog(q, WHY_ASKED) is True
    assert seen[0].startswith(q) and "Wingman wants to" not in seen[0] and "point me" not in seen[0]
    assert len(max(seen[0].splitlines(), key=len)) < 200
