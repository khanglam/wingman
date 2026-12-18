"""D7: pictures for a model that leaves the Mac fail closed. A window of his: only for an app he allowed (asked
once, remembered), with its tab strip located and blacked out, never with his tab in front. A window the task made:
nothing of it until its own page has loaded (a new browser window shows his start page); the bookmarks bar blacked
out, or nothing sent when it cannot be located."""

from test_working_window import CLOUD, Windows, _black_at, multi_session, run, session  # noqa: F401
from wingman.perception import Element


def _his_browser(tmp_path, allow=True):
    app = Windows()
    app.window(1, "Lo-fi beats", page=[("AXButton", "Play", "")], tabs=["Lo-fi beats", "Bank - Statement"],
               selected="Lo-fi beats")
    sess, brain, logs = session(tmp_path, [], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or allow
    sess.s.home = tmp_path
    sess.target_pid = app.pid
    sess._adopt(1)
    sess._announce_target()
    return sess, app, logs, asked


def test_a_picture_is_withheld_while_his_tab_is_in_front(tmp_path):
    sess, app, logs, asked = _his_browser(tmp_path)
    sess.observer.observe(False, app.pid)  # the first read: his tab is the one not in front
    assert sess.picture_for(CLOUD) is not None
    app.wins[1]["selected"] = app.wins[1]["tabs"][1]  # he switched to his bank tab
    assert sess.picture_for(CLOUD) is None
    assert any("one of your own tabs is in front" in line for line in logs)


def test_a_picture_is_withheld_when_the_tab_strip_is_not_in_the_read(tmp_path):
    sess, app, logs, asked = _his_browser(tmp_path)
    sess.observer.observe(False, app.pid)
    tabs = app.tab_elements
    app.tab_elements = lambda n: []  # this read came without its strip
    assert sess.picture_for(CLOUD) is None
    app.tab_elements = tabs
    assert sess.picture_for(CLOUD) is not None


def test_a_browser_window_of_his_whose_strip_was_never_located_is_withheld(tmp_path):
    sess, app, logs, asked = _his_browser(tmp_path)
    app.tab_elements = lambda n: [Element(0, "AXButton", "Menu", "", 700, 5, 40, 20)]  # vertical tabs: no strip
    assert sess.picture_for(CLOUD) is None
    assert any("its tab strip was never located" in line for line in logs)


def test_a_window_of_his_goes_only_for_an_app_he_allowed_asked_once(tmp_path):
    sess, app, logs, asked = _his_browser(tmp_path, allow=False)
    sess.observer.observe(False, app.pid)
    assert sess.picture_for(CLOUD) is None and sess.picture_for(CLOUD) is None
    assert asked == ["May I send pictures of your Google Chrome windows to models that run off this Mac? I'll "
                     "remember this for Google Chrome."]
    assert any("you have not allowed pictures of your Google Chrome windows" in line for line in logs)


def test_its_own_new_browser_window_shows_nothing_until_its_page_loads(tmp_path):
    chrome = Windows()
    chrome.window(1, "Inbox - Gmail", page=[("AXStaticText", "Your bank statement", "")], tabs=["Inbox - Gmail"],
                  selected="Inbox - Gmail")
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "open Chrome and search for cats")
    assert sess.working.number == 2 and 2 in sess.working.made
    chrome.wins[2]["els"] = [Element(0, "AXLink", "his most visited: bank.example", "", 20, 40, 120, 20)]
    read = sess.observer.observe(False, chrome.pid)
    assert all("bank" not in e.label for e in read.elements) and read.elements  # the tab strip only
    assert sess.picture_for(CLOUD) is None
    chrome.wins[2]["tabs"][0].title = "cats - Search"  # it navigated: its own page now
    chrome.wins[2]["els"] = [Element(0, "AXLink", "Cats", "", 20, 40, 120, 20)]
    assert any(e.label == "Cats" for e in sess.observer.observe(False, chrome.pid).elements)
    assert sess.picture_for(CLOUD) is not None


def test_the_bookmarks_bar_is_blacked_out_and_nothing_goes_when_the_browsers_bar_is_not_read(tmp_path):
    sess, app, logs, asked = _his_browser(tmp_path)
    tabs = app.tab_elements
    app.tab_elements = lambda n: tabs(n) + [Element(0, "AXToolbar", "Bookmarks", "", 0, 30, 800, 20)]
    sess.observer.observe(False, app.pid)
    picture = sess.picture_for(CLOUD)
    assert picture is not None and _black_at(picture, 400, 40) and not _black_at(picture, 80, 70)
    from wingman.live.working_window import bookmarks_bar
    from wingman.perception import Observation

    assert bookmarks_bar(Observation("x", [Element(1, "AXButton", "Play", "", 0, 0, 1, 1)], content=1)) is False


def test_nothing_goes_when_the_browsers_own_bar_is_not_in_the_read(tmp_path):
    chrome = Windows()
    chrome.window(1, "Inbox - Gmail", page=[("AXStaticText", "mail", "")], tabs=["Inbox - Gmail"],
                  selected="Inbox - Gmail")
    chrome.opens_tab = True
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "go to example.com")
    assert sess.working.number == 2 and 2 in sess.working.loaded
    assert sess.picture_for(CLOUD) is not None
    chrome.tab_elements = lambda n: []  # this read came without any of the browser's own bar
    assert sess.picture_for(CLOUD) is None
    assert any("your bookmarks could not be blacked out" in line for line in logs)
