"""B2: the where-question is asked only for an app name it does not know (with the closest name it knows); nothing
is read while it waits; a reply of any length is first taken as an answer, never run as a task of its own. Where a
task starts otherwise (the window in front, an app's window, the terminal Wingman runs in) and the two-app case."""

import pytest

from test_working_window import Windows, multi_session, run, session  # noqa: F401

PLAN = "his private note: call the bank"
DONE = [{"action": "done", "summary": "ok", "success": True}]


def _three_apps(tmp_path, passes=()):
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Secret plan.txt", page=[("AXTextArea", "", PLAN)], kind="document")
    notes = Windows(name="Notes", pid=20, browser=False, bundle="com.apple.Notes")
    notes.window(3, "Notes", page=[("AXTextArea", "", "his notes")], kind="document")
    chrome = Windows(name="Google Chrome", pid=42)
    chrome.window(7, "Inbox - Gmail", page=[("AXButton", "Compose", "")], tabs=["Inbox - Gmail"],
                  selected="Inbox - Gmail")
    sess, brain, logs = multi_session(tmp_path, list(passes) or [DONE] * 3, textedit, notes, chrome)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    return sess, brain, logs, textedit, notes, chrome, asked


def _said(logs):
    return [line[2:].strip() for line in logs if line.startswith(("🪟", "💬"))]


def test_an_app_it_does_not_know_is_asked_about_and_nothing_is_read(tmp_path):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open Flurble and write hi")
    assert _said(logs) == ["I don't know an app called “Flurble” on this Mac. Which app should I use?"]
    assert textedit.reads == [] and brain.calls == [] and sess.task_active


def test_a_typo_suggests_the_app_and_yes_takes_it(tmp_path):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open chrom")
    assert _said(logs) == ["I don't know an app called “chrom” on this Mac. Did you mean Chrome?"]
    run(sess, "yes")
    assert sess.working.pid == 42 and sess._place_asked is None


@pytest.mark.parametrize("answer", ["Notes", "notes app", "in Notes please", "write it in notes instead please",
                                    "use Notes for that"])
def test_an_app_name_anywhere_in_the_answer_is_the_answer(tmp_path, answer):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open Flurble and write a poem")
    run(sess, answer)
    assert sess.working.pid == 20 and sess._place_asked is None and sess._goal == "open Flurble and write a poem"


@pytest.mark.parametrize("answer", ["TextEdit please", "a new TextEdit document", "new one"])
def test_a_new_one_or_an_apps_name_for_making_something_is_its_own_new_document(tmp_path, answer):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open Flurble and write a poem")
    run(sess, answer)
    assert ("key", None, "cmd+n") in textedit.log and sess.working.number == 2 and textedit.wins[1]["els"][0].value \
        == PLAN


@pytest.mark.parametrize("answer", ["this one", "the window in front", "that one"])
def test_the_window_in_front_as_an_answer_is_adopted_not_pointed(tmp_path, answer):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open Flurble and write a poem")
    run(sess, answer)
    assert (sess.working.pid, sess.working.number) == (9, 1) and 1 not in sess.working.pointed


@pytest.mark.parametrize("answer", ["never mind", "no", "cancel", "stop", "forget it", "nope", "neither"])
def test_no_never_mind_cancel_or_stop_end_it_plainly(tmp_path, answer):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open Flurble and write a poem")
    run(sess, answer)
    assert not sess.task_active and _said(logs)[-1] == "OK, I won't do that." and textedit.reads == []


def test_the_panels_stop_while_it_asks_ends_it_plainly_never_as_esc_twice(tmp_path):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open Flurble and write a poem")
    sess.stop_task()
    from fakes import run_until_idle

    run_until_idle(sess)
    assert not sess.task_active and _said(logs)[-1] == "OK, I won't do that."
    assert not any("Esc" in line for line in logs)


@pytest.mark.parametrize("first", ["huh?", "yes", "resume", "whatever you think", "2"])
def test_a_reply_that_is_no_answer_asks_once_more_then_ends_never_running_it(tmp_path, first):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open Flurble and write a poem")
    run(sess, first)
    assert _said(logs)[-1] == "I didn't catch an app name. Which app should I use? Say its name, or “never mind”."
    assert sess.task_active and brain.calls == []
    run(sess, "please just scroll down and click the blue button")
    assert not sess.task_active and brain.calls == [] and textedit.log == [] and textedit.reads == []
    assert _said(logs)[-1].startswith("I'll leave that request: I couldn't tell which app you meant.")


def test_silence_leaves_the_question_waiting_without_asking_it_again(tmp_path):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, "open Flurble and write a poem")
    for _ in range(30):
        sess.tick(0)
    assert len(_said(logs)) == 1 and sess.task_active


@pytest.mark.parametrize("request_", ["write a poem about the ocean", "make the title bold", "click the blue button",
                                      "in Notes, add milk", "text Sam I'm late", "go to example.com"])
def test_nothing_else_asks_where(tmp_path, request_):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path)
    run(sess, request_)
    assert sess._place_asked is None and not any("Which app" in line or "Where should" in line for line in logs)


def test_a_request_that_creates_nothing_reads_the_window_in_front_and_asks_before_changing_it(tmp_path):
    sess, brain, logs, textedit, notes, chrome, asked = _three_apps(tmp_path, [
        [{"action": "type", "element": 1, "text": "x"}], DONE])
    run(sess, "make the title bold")
    assert (sess.working.pid, sess.working.number) == (9, 1)
    assert asked == ["I'm about to type “x” into your open document in TextEdit. OK?"]


# ---------------------------------------------------------------- the terminal Wingman runs in

def _terminal_in_front(tmp_path, passes, behind=True):
    term = Windows(name="Terminal", pid=77, browser=False, bundle="com.apple.Terminal")
    term.window(1, "wingman — zsh", page=[("AXTextArea", "", "$ wingman run")], kind="document")
    apps = [term]
    if behind:
        textedit = Windows(name="TextEdit", pid=9, browser=False)
        textedit.window(5, "Secret plan.txt", page=[("AXTextArea", "", PLAN)], kind="document")
        apps.append(textedit)
    sess, brain, logs = multi_session(tmp_path, passes, *apps)
    sess.runner.host_pid = 77
    sess.runner.confirm = lambda d, r: True
    return sess, brain, logs, apps


@pytest.mark.parametrize("request_", ["make the title bold", "click the blue button"])
def test_with_its_own_terminal_in_front_it_works_in_the_window_behind(tmp_path, request_):
    sess, brain, logs, apps = _terminal_in_front(tmp_path, [[{"action": "type", "element": 1, "text": "x"}], DONE])
    sess.target_pid = 77  # the app aimed at before: aim() never moves to its own terminal, so it may be anything
    run(sess, request_)
    term, textedit = apps
    assert (sess.working.pid, sess.working.number) == (9, 5) and term.reads == [] and textedit.reads


def test_with_its_own_terminal_in_front_an_older_app_aimed_at_is_not_taken_for_the_one_behind(tmp_path):
    term = Windows(name="Terminal", pid=77, browser=False, bundle="com.apple.Terminal")
    term.window(1, "wingman — zsh", page=[("AXTextArea", "", "$ wingman run")], kind="document")
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(5, "Secret plan.txt", page=[("AXTextArea", "", PLAN)], kind="document")
    notes = Windows(name="Notes", pid=20, browser=False, bundle="com.apple.Notes")
    notes.window(3, "Notes", page=[("AXTextArea", "", "his notes")], kind="document")
    sess, brain, logs = multi_session(tmp_path, [DONE], term, textedit, notes)
    sess.runner.host_pid = 77
    sess.target_pid = 20  # Notes was aimed at by an earlier task; aim() keeps it while its terminal is in front
    run(sess, "make the title bold")
    assert (sess.working.pid, sess.working.number) == (9, 5) and notes.reads == []


def test_with_only_its_own_terminal_it_says_so_plainly_and_never_runs_blind(tmp_path):
    sess, brain, logs, apps = _terminal_in_front(tmp_path, [[{"action": "type", "element": 1, "text": "x"}]],
                                                 behind=False)
    run(sess, "make the title bold")
    assert not sess.task_active and brain.calls == [] and apps[0].reads == []
    assert _said(logs)[-1].startswith("The only window in front is the terminal I'm running in")


def test_resume_never_runs_the_brain_without_a_window(tmp_path):
    """The usability review's terminal case: a resume that leaves no app to work in (the terminal Wingman runs in
    was in front) ends the task plainly instead of sending the model a prompt with no window."""
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(5, "Secret plan.txt", page=[("AXTextArea", "", PLAN)], kind="document")
    sess, brain, logs = session(tmp_path, [[{"action": "type", "element": 1, "text": "x"}]], textedit)
    sess.desktop.focused = lambda pid: None  # which window is in front cannot be told
    run(sess, "make the title bold")
    assert sess.control.paused.is_set() and sess.working.withheld
    sess.target_pid = None  # he typed resume in the terminal: no app of his to aim at
    run(sess, "resume")
    assert brain.calls == [] and textedit.reads == [] and not sess.task_active
    assert _said(logs)[-1].startswith("I have no window to work in, so I stopped.")


# ---------------------------------------------------------------- reading from one app, writing into another

@pytest.mark.parametrize("front", ["safari", "textedit"])
def test_copy_from_one_app_into_another_starts_in_the_sources_window_and_moves_to_the_other(tmp_path, front):
    """The usability review's test_copy_from, end to end: Safari's existing window is read (never a new empty one),
    then the brain opens Notes and types there, which asks (Notes' main window holds his notes)."""
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Secret plan.txt", page=[("AXTextArea", "", PLAN)], kind="document")
    safari = Windows(name="Safari", pid=31, bundle="com.apple.Safari")
    safari.window(2, "Pho Hoa - Maps", page=[("AXStaticText", "123 Main St", "")], tabs=["Pho Hoa"],
                  selected="Pho Hoa")
    notes = Windows(name="Notes", pid=20, browser=False, bundle="com.apple.Notes")
    notes.window(3, "Notes", page=[("AXTextArea", "", "his notes")], kind="document")
    apps = (safari, textedit, notes) if front == "safari" else (textedit, safari, notes)
    sess, brain, logs = multi_session(tmp_path, [[{"action": "open_app", "app": "Notes"}],
                                                 [{"action": "type", "element": 1, "text": "123 Main St"}], DONE],
                                      *apps)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    run(sess, "copy the address from Safari and paste it in Notes")
    assert ("key", None, "cmd+n") not in safari.log and 2 in safari.reads and textedit.reads == []
    assert "123 Main St" in brain.calls[0]["prompt"]
    assert ("type", "", "123 Main St") in notes.log and asked == ["I'm about to type “123 Main St” into your open document in "
                                                                  "Notes. OK?"]
