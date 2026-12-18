"""Tests for the third review's surviving mutants that matter (r8/h): each pins one rule the suite did not."""

import pytest

from test_working_window import CLOUD, Windows, multi_session, run, session  # noqa: F401
from wingman.actions import Action
from wingman.executor import Opened
from wingman.perception import Element, Observation


def _chrome_session(tmp_path, tabs=("A", "B"), selected="B"):
    app = Windows()
    app.window(1, "B", page=[("AXButton", "Go", "")], tabs=list(tabs), selected=selected)
    sess, brain, logs = session(tmp_path, [], app)
    return sess, app, logs


def test_p19_vs_code_is_asked_about_never_a_new_file_in_his_window(tmp_path):
    app = Windows(name="Visual Studio Code", pid=21, browser=False, bundle="com.microsoft.VSCode")
    app.window(1, "main.py", page=[("AXTextArea", "", "his code")], kind="document")
    sess, brain, logs = multi_session(tmp_path, [], app)
    run(sess, "In Visual Studio Code, write hello")
    assert [k for k, _, v in app.log if k == "key"] == [] and sess.working.withheld and app.reads == []
    assert any("a new file there opens in your window" in line for line in logs)


def test_p31_a_main_window_app_with_several_windows_and_none_focused_is_asked_about(tmp_path):
    app = Windows(name="Notes", pid=21, browser=False, bundle="com.apple.Notes")
    app.window(1, "Notes", page=[("AXTextArea", "", "his notes")], kind="document")
    app.window(2, "Shopping", page=[("AXTextArea", "", "his list")], kind="document")
    app.focus = None
    sess, brain, logs = multi_session(tmp_path, [], app)
    run(sess, "In Notes, add milk")
    assert sess.working.withheld and app.reads == []
    assert any("shows no window I can work in" in line or "I could not tell which Notes window is in front" in line
               for line in logs)


def test_p32_p36_a_new_tab_is_told_by_its_element_never_by_the_count_and_an_old_window_is_not_new(tmp_path):
    sess, app, logs = _chrome_session(tmp_path)
    before = sess._place_snapshot(app.pid)
    from test_working_window import TabRef

    app.wins[1]["tabs"].append(TabRef("C"))  # opened in the background: "B" is still the selected tab
    assert sess._new_tab_or_window(app.pid, before) is None
    app.wins[1]["tabs"], app.wins[1]["selected"] = [], None  # an old window showing no tabs is not a new one
    assert sess._new_tab_or_window(app.pid, before) is None


def test_p33_of_several_new_windows_none_counts(tmp_path):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "his", page=[("AXTextArea", "", "")], kind="document")
    sess, brain, logs = session(tmp_path, [], app)
    before = sess._place_snapshot(app.pid)
    app.window(2, "Untitled", page=[("AXTextArea", "", "")])
    app.window(3, "Untitled 2", page=[("AXTextArea", "", "")])
    for focus in (3, 1):  # focused or not, which one is the task's cannot be told (his input may have opened one)
        app.focus = focus
        assert sess._new_tab_or_window(app.pid, before) is None


def test_p34_p35_with_nothing_known_from_before_only_a_lone_window_with_a_lone_tab_counts(tmp_path):
    sess, app, logs = _chrome_session(tmp_path, tabs=("A",), selected="A")
    assert sess._new_tab_or_window(app.pid, {})[0] == 1
    app.window(2, "C", tabs=["C"], selected="C")  # two windows: restored ones may be his
    assert sess._new_tab_or_window(app.pid, {}) is None
    del app.wins[2]
    from test_working_window import TabRef

    app.wins[1]["tabs"].append(TabRef("D"))  # one window, two tabs
    app.wins[1]["selected"] = app.wins[1]["tabs"][0]
    assert sess._new_tab_or_window(app.pid, {}) is None


def test_p43_a_page_shown_in_another_window_of_the_same_browser_is_not_followed(tmp_path):
    sess, app, logs = _chrome_session(tmp_path)
    app.window(2, "Mine", tabs=["Mine"], selected="Mine")
    sess.task_active = True
    sess.target_pid = app.pid
    sess._adopt(2)
    sess._announce_target()
    assert sess.working.number == 2
    from test_working_window import TabRef

    before = sess._place_snapshot(app.pid, only=2)
    app.wins[2]["tabs"].append(TabRef("Something else"))  # a tab that shows in the working window meanwhile
    app.wins[2]["selected"] = app.wins[2]["tabs"][-1]
    assert sess._follow_page(Opened(True, "open_url", "", receiver=app.pid, number=1), before, "ok") is False
    assert any("the page opened in another window" in line for line in logs)
    assert not sess.working.is_task_tab(1, app.wins[2]["tabs"][-1])


def test_p44_an_address_with_the_task_working_in_another_app_still_gets_its_own_browser_window(tmp_path):
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Mine", page=[("AXTextArea", "", "")], kind="document")
    chrome = Windows()
    chrome.window(1, "Inbox", page=[("AXButton", "Compose", "")], tabs=["Inbox"], selected="Inbox")
    sess, brain, logs = multi_session(tmp_path, [], textedit, chrome)
    sess.task_active = True
    sess.target_pid = textedit.pid
    sess._adopt(1)
    sess._announce_target()
    assert sess._window_for_url(Action("open_url", url="https://example.com"),
                                Observation("Google Chrome", [], pid=chrome.pid)) == ""
    assert ("key", None, "cmd+n") in chrome.log and sess.working.pid == chrome.pid and sess.working.number == 2


def test_w2_w5_a_withheld_app_and_his_tab_in_front_read_as_nothing(tmp_path):
    sess, app, logs = _chrome_session(tmp_path)
    sess._withhold_window(app.pid)
    assert sess.observer.read_all(app.pid).elements == []  # W2
    sess.target_pid = app.pid
    sess._adopt(1)
    sess._announce_target()
    sess.observer.observe(False, app.pid)  # first read: "A" is his
    app.wins[1]["selected"] = app.wins[1]["tabs"][0]
    assert sess.observer.observe(False, app.pid).elements == []  # W5


def test_w15_w16_no_real_input_goes_while_the_pinned_window_is_another_apps_or_not_known(tmp_path):
    sess, app, logs = _chrome_session(tmp_path)
    calls = []

    class Driver:
        def set_task_window(self, number, withheld=False):
            calls.append((number, withheld))

    sess.runner.executor.driver = Driver()
    sess.task_active = True
    sess.target_pid = app.pid
    sess._adopt(1)
    sess._announce_target()
    assert calls[-1] == (1, False)
    sess.target_pid = 999  # the task moved to another app, nothing settled there yet
    sess._sync_task_window()
    assert calls[-1] == (None, True)  # W16
    sess.target_pid = app.pid
    sess.working.number = None  # pinned, but which window is not known
    sess._sync_task_window()
    assert calls[-1] == (None, True)  # W15


@pytest.mark.parametrize("keys", ["cmd+1", "cmd+9", "ctrl+tab", "cmd+shift+]"])
def test_w18_tab_number_keys_are_refused_while_he_has_tabs_there(tmp_path, keys):
    sess, app, logs = _chrome_session(tmp_path)
    sess.task_active = True
    sess.target_pid = app.pid
    sess._adopt(1)
    sess._announce_target()
    sess.skills._task()
    obs = sess.observer.observe(False, app.pid)
    assert "switching tabs with keys" in sess._guard_pages(Action("key", keys=keys), None, obs)


def test_w27_a_looks_read_without_the_tab_strip_is_never_sent_with_his_tabs_there(tmp_path):
    from wingman.live.working_window import _print

    sess, app, logs = _chrome_session(tmp_path)
    sess.target_pid = app.pid
    sess._adopt(1)
    sess._announce_target()
    sess.observer.observe(False, app.pid)  # his tab "A" known
    img, _ = sess._grab_window(app.pid)
    read = Observation("Google Chrome", [Element(1, "AXButton", "Go", "", 20, 40, 120, 20),
                                         Element(2, "AXToolbar", "Bookmarks", "", 0, 30, 800, 20)],
                       pid=app.pid, window=1, page=True, content=1)  # the strip is not in it
    assert sess.picture_for(CLOUD, read=read, fp=_print(img)) is None
    assert any("their strip cannot be located" in line for line in logs)


# --- D8


def test_a_harness_pin_counts_as_pointing_and_its_window_is_read(tmp_path):
    app = Windows(name="Reaction", pid=9, browser=False)
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], kind="document")
    sess, brain, logs = session(tmp_path, [[{"action": "click", "label": "Start"}]], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    sess.pin_target = app.pid  # the reaction bench
    run(sess, "press start when it turns green")
    assert not sess.working.withheld and sess.working.number == 1 and 1 in sess.working.pointed
    assert app.reads and ("click", "Start", None) in app.log and asked == []


def test_nothing_is_read_with_no_process_named_once_a_task_is_active(tmp_path):
    app = Windows(name="Terminal", pid=77, browser=False, bundle="com.apple.Terminal")
    app.window(1, "zsh", page=[("AXTextArea", "", "his shell")], kind="document")
    sess, brain, logs = session(tmp_path, [], app)
    sess.working.active = True
    assert sess.observer.observe(False, None).elements == [] and app.reads == []
    sess.working.active = False
    sess.working.withheld = True
    assert sess.observer.observe(False, None).elements == [] and app.reads == []


def test_remember_naming_no_place_is_for_every_app_and_reads_nothing_of_the_page_in_front(tmp_path):
    sess, app, logs = _chrome_session(tmp_path)
    sess.window_context = lambda pid: ("Google Chrome", "B", "https://www.example.com/x")
    noted = []
    sess.skills._noted = lambda app_, site, lesson, text, *a: noted.append((app_, site))
    assert sess.skills.remember("remember to use the search box")
    assert noted == [("*", "")] and app.reads == []  # not the site in front; and its page is never read (D8)
    assert sess.skills.remember("remember to use the search box on example.com")
    assert noted[-1] == ("*", "example.com") and app.reads == []
