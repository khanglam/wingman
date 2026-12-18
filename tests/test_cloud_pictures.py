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

    def confirm(d, r):  # his own answer (the panel): remembered
        asked.append(d)
        return allow

    confirm.asks_him = True
    sess.runner.confirm = confirm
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
    run(sess, "open Chrome in a new window and search for cats")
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


# ---------------------------------------------------------------- G4: the Reactive frames, under the same rule


def _frame_state(sess, app):
    from types import SimpleNamespace

    from PIL import Image

    from wingman.live.frames import Shot

    read = sess.observer.observe(False, app.pid)
    st = SimpleNamespace(elements=SimpleNamespace(latest_read=lambda: read), pid=app.pid, private="",
                         brain=SimpleNamespace(provider="openai"))
    return st, Shot(Image.new("RGB", (800, 600), (250, 250, 250)), 0, 0, 800, 600, 1.0, 1.0, number=1)


def test_a_cloud_reactive_frame_of_his_window_goes_only_for_an_app_he_allowed(tmp_path):
    sess, app, logs, asked = _his_browser(tmp_path, allow=False)
    st, shot = _frame_state(sess, app)
    assert sess._cloud_shot(st, shot) is None
    assert any("you have not allowed pictures of your Google Chrome windows" in line for line in logs)


def test_a_cloud_reactive_frame_has_his_tab_strip_blacked_out(tmp_path):
    sess, app, logs, asked = _his_browser(tmp_path)
    st, shot = _frame_state(sess, app)
    out = sess._cloud_shot(st, shot)
    assert out is not None and out.image.getpixel((150, 15)) == (0, 0, 0)  # the strip
    assert out.image.getpixel((400, 300)) != (0, 0, 0) and shot.image.getpixel((150, 15)) != (0, 0, 0)
    app.tab_elements = lambda n: [Element(0, "AXButton", "Menu", "", 700, 5, 40, 20)]  # no strip in this read
    st, shot = _frame_state(sess, app)
    assert sess._cloud_shot(st, shot) is None


def test_a_cloud_reactive_frame_of_its_new_window_waits_for_its_own_page(tmp_path):
    chrome = Windows()
    chrome.window(1, "Inbox - Gmail", page=[("AXStaticText", "mail", "")], tabs=["Inbox - Gmail"],
                  selected="Inbox - Gmail")
    sess, brain, logs = session(tmp_path, [], chrome)
    run(sess, "open Chrome in a new window and search for cats")
    assert 2 in sess.working.made and 2 not in sess.working.loaded
    st, shot = _frame_state(sess, chrome)
    assert sess._cloud_shot(st, shot) is None
    assert any("has not loaded my page yet" in line for line in logs)


def test_the_frames_and_the_pictures_share_one_rule():
    import inspect

    from wingman.live import engine_frames, working_window

    assert "_cloud_frame_why" in inspect.getsource(engine_frames.FramesLoop._cloud_shot)
    assert "_cloud_frame_why" in inspect.getsource(working_window.WorkingWindowParts.picture_for)


def test_the_reactive_frames_path_applies_the_rule_before_a_frame_is_made(tmp_path):
    """_next_frame itself (not only _cloud_shot) withholds a cloud frame the rule refuses."""
    from types import SimpleNamespace

    from PIL import Image

    from wingman.live.frames import Shot

    sess, app, logs, asked = _his_browser(tmp_path, allow=False)
    read = sess.observer.observe(False, app.pid)
    white = Image.new("RGB", (800, 600), (255, 255, 255))
    frames = SimpleNamespace(next=lambda after, timeout: Shot(white, 0, 0, 800, 600, 1.0, 1.0, number=1))
    st = SimpleNamespace(frames=frames, last_shot=0.0, frame_count=0, diff=SimpleNamespace(update=lambda s: True,
                         shown=lambda: None), changed_since_ask=False, brain=SimpleNamespace(cloud=True,
                         provider="openai", watch=None), acted_at=None, settling=False, pid=app.pid, private="",
                         elements=SimpleNamespace(latest_read=lambda: read), title="Lo-fi beats")
    sess._panel = lambda st, force=False: None
    sess._may_ask = lambda st: True
    sess._private_ok = lambda st, fresh: True
    sess._read_with_capture = lambda *a: (True, [])
    sess._observation = lambda st, shot, masked: "obs"
    sess.k.gating = False
    assert sess._next_frame(st) is None
    assert any("you have not allowed pictures of your Google Chrome windows" in line for line in logs)


def test_a_cloud_frame_with_no_window_settled_or_no_read_goes_nowhere(tmp_path):
    sess, app, logs, asked = _his_browser(tmp_path)
    st, shot = _frame_state(sess, app)
    st.elements.latest_read = lambda: None  # no read to black the bookmarks bar out from
    assert sess._cloud_shot(st, shot) is None
    st, shot = _frame_state(sess, app)
    sess._withhold_window(app.pid)  # nothing settled: which window it is cannot be told
    assert sess._cloud_shot(st, shot) is None
    assert any("which window it is cannot be told" in line for line in logs)
