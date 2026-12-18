"""open_url: the page goes to the task's own browser process when it has one (two Chrome processes: his, and one
started with its own --user-data-dir for the task), in a new tab, and the engine works where a window was seen
showing it, never in a process guessed from the app's name (UAT round 1, bug 3). A bare address gets https://
(todos B8). Fakes only: no page is opened and no browser is read."""

import time

import pytest

from test_lanes import FakeBackend
from wingman.actions import Action
from wingman.browsers import Win, open_in, same_page, with_scheme
from wingman.executor import MacExecutor, Opened
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner

HIS, TEST = 63663, 3177  # his Chrome (macOS hands `open <url>` to it) and the task's Chrome


class FakeBrowsers:
    """Browser processes and their windows: {pid: [[title, address], ...]}, front window first. Each window has a
    number and a front tab (an id), as Accessibility shows them. `open` lands where LaunchServices would: the first
    handler process. A page arrives as a new tab in front of the front window, unless a test changes _new_tab."""

    def __init__(self, windows, browsers=(HIS, TEST), lag=0):
        self.ids = iter(range(1000, 100000))
        self.windows = {pid: [self._win(*w) for w in ws] for pid, ws in windows.items()}
        self.browsers, self.lag, self.sent, self.opened, self.reads = set(browsers), lag, [], [], 0

    def _win(self, title, address, tabs=1):
        return {"number": next(self.ids), "title": title, "address": address, "tabs": tabs, "tab": next(self.ids)}

    def is_browser(self, pid):
        return pid in self.browsers

    def permission(self, pid):
        return getattr(self, "allowed", "allowed")

    def handlers(self, url):
        return [p for p in self.windows if p in self.browsers]

    def _new_tab(self, pid, url):  # a new tab in front of its front window
        w = self.windows[pid][0]
        w.update(title=f"page at {url}", address=url, tabs=w["tabs"] + 1, tab=next(self.ids))

    def navigate(self, pid, url):  # the front tab itself goes to the page: no new tab
        self.windows[pid][0].update(title=f"page at {url}", address=url)

    def new_window(self, pid, url):
        self.windows[pid].insert(0, self._win(f"page at {url}", url))

    def send(self, pid, url):
        self.sent.append((pid, url))
        self._pending = (pid, url)

    def open(self, url, background):
        self.opened.append((url, background))
        self._pending = (self.handlers(url)[0], url)

    def shown(self, pid):
        self.reads += 1
        pending = getattr(self, "_pending", None)
        if pending is not None and self.reads > self.lag:
            self._new_tab(*pending)  # in the process it went to, whichever is read now
            self._pending = None
        return [Win(w["number"], w["title"], w["address"], w["tabs"], w["tab"]) for w in self.windows.get(pid, [])]


def clock():
    now = [0.0]

    def tick():
        return now[0]

    def sleep(s):
        now[0] += s

    return tick, sleep


def test_a_bare_address_gets_https_and_sites_match_across_www_and_redirects():
    assert with_scheme("humanbenchmark.com/tests/reactiontime") == "https://humanbenchmark.com/tests/reactiontime"
    assert with_scheme(" example.com ") == "https://example.com"
    assert with_scheme("localhost:8080/x") == "http://localhost:8080/x"
    assert with_scheme("http://a.b/c") == "http://a.b/c" and with_scheme("about:blank") == "about:blank"
    assert same_page("https://www.example.com/", "https://example.com")
    assert same_page("https://m.example.com/x?y", "https://example.com/z")
    assert not same_page("https://example.org/", "https://example.com") and not same_page("", "https://a.b")


def test_the_page_goes_to_the_tasks_browser_process_not_the_one_macos_would_pick():
    browsers = FakeBrowsers({HIS: [["his thread - Google Chrome", "https://reddit.com/r/x"]],
                             TEST: [["Example Domain", "https://example.com/"]]}, lag=3)
    tick, sleep = clock()
    pid, win, how = open_in(browsers, "humanbenchmark.com", TEST, background=True, clock=tick, sleep=sleep)
    assert browsers.sent == [(TEST, "https://humanbenchmark.com")] and browsers.opened == []
    assert (pid, win.title, win.tabs) == (TEST, "page at https://humanbenchmark.com", 2)
    assert how == "sent to that browser process"
    assert browsers.windows[HIS][0]["title"] == "his thread - Google Chrome"  # his: untouched


def test_with_no_browser_yet_it_opens_as_before_and_finds_the_window_that_shows_it():
    browsers = FakeBrowsers({HIS: [["his thread", "https://reddit.com/"], ["Example Domain", "https://example.com/"]],
                             TEST: [["Example Domain", "https://example.com/"]]})
    tick, sleep = clock()
    browsers._new_tab = browsers.new_window
    pid, win, how = open_in(browsers, "https://example.com", 42, background=False, clock=tick, sleep=sleep)
    assert browsers.opened == [("https://example.com", False)] and browsers.sent == []
    # his window that already showed example.com is not taken for the new one; the new window is
    assert (pid, win.title, how) == (HIS, "page at https://example.com", "opened")


def test_a_window_of_his_that_already_showed_the_page_is_never_the_one_opened():
    """At the deadline, with the event ignored (or the browser navigating its current tab), an existing window that
    showed the site was returned as the receiver, and the engine acted in a tab that was already open: newness is the
    window's number or a new front tab with one more tab, never the address alone (UAT review, item 1)."""
    def switched(b, pid, url):  # he picks another of his tabs, one that shows the site: same count, another tab
        b.windows[pid][0].update(title="Gmail - another inbox", address="https://mail.google.com/mail/u/1", tab=5)

    def behind(b, pid, url):  # a tab opens behind the front one: one more tab, the same front tab
        b.windows[pid][0]["tabs"] += 1

    for arrives in (lambda b, pid, url: None, FakeBrowsers.navigate, switched, behind):
        browsers = FakeBrowsers({HIS: [["Inbox - Gmail", "https://mail.google.com/mail/u/0"],
                                       ["Example Domain", "https://example.com/"]]})
        browsers._new_tab = lambda pid, url, arrives=arrives: arrives(browsers, pid, url)
        tick, sleep = clock()
        with pytest.raises(RuntimeError, match="no new tab or window showed it within 8s"):
            open_in(browsers, "mail.google.com", HIS, background=True, clock=tick, sleep=sleep)
    browsers = FakeBrowsers({HIS: [["Inbox - Gmail", "https://mail.google.com/mail/u/0"],
                                   ["Example Domain", "https://example.com/"]]})
    browsers._new_tab = lambda pid, url: browsers.windows[pid][1].update(  # a new tab in his other window
        title="Gmail", address="https://mail.google.com/", tabs=2, tab=7)
    tick, sleep = clock()
    pid, win, _ = open_in(browsers, "mail.google.com", HIS, background=True, clock=tick, sleep=sleep)
    assert (win.title, win.number) == ("Gmail", browsers.windows[HIS][1]["number"])  # not his Inbox, first in line


def test_nothing_is_guessed_when_no_window_shows_the_page():
    browsers = FakeBrowsers({HIS: [["his thread", "https://reddit.com/"]], TEST: [["Example Domain", "https://example.com/"]]})
    browsers._new_tab = lambda pid, url: None  # it never shows up anywhere
    tick, sleep = clock()
    with pytest.raises(RuntimeError, match="no new tab or window showed it within 8s"):
        open_in(browsers, "https://humanbenchmark.com", None, background=True, clock=tick, sleep=sleep)


def test_the_executor_and_runner_report_where_the_page_went_and_the_engine_moves_there_only(monkeypatch):
    browsers = FakeBrowsers({HIS: [["his thread", "https://reddit.com/"]], TEST: [["Example Domain", "https://example.com/"]]})
    ex = MacExecutor(backend=FakeBackend(), browsers=browsers)
    ex.driver.background_only = True
    runner = ActionRunner(ex, lambda d, r: True, "never", None, lambda line: None)
    read = Observation("Google Chrome", [Element(1, "AXButton", "More", "", 0, 0, 10, 10)], pid=TEST, page=True)
    assert runner.run(Action("open_url", url="humanbenchmark.com"), read) == "ok"
    outcome = runner.last[2]
    assert isinstance(outcome, Opened) and outcome.receiver == TEST and browsers.sent[0][0] == TEST
    assert not any(pid == HIS for pid, _ in browsers.sent) and browsers.opened == []


def test_the_engine_works_where_the_page_was_seen_and_stays_put_when_it_was_not(tmp_path):
    from fakes import FakeApp, live_session, run_until_idle

    class Chrome(FakeApp):
        receiver = None

        def execute(self, action, point, pid=None, ref=None):
            super().execute(action, point, pid, ref)
            if action.kind == "open_url" and self.receiver is not None:
                return Opened(True, "open_url", "sent to that browser process", receiver=self.receiver)

    for receiver, expected in ((TEST, TEST), (None, HIS)):
        app = Chrome(name="Google Chrome", pid=HIS)
        app.receiver = receiver
        sess, brain, logs = live_session(tmp_path, [[{"action": "open_url", "url": "example.com"}],
                                                    [{"action": "done", "summary": "opened"}]], app)
        sess.submit_text("show me the example site")
        run_until_idle(sess)
        assert sess.target_pid == expected
        if receiver is None:  # never a process guessed from the app's name or the one in front
            assert any("no new window could be seen showing example.com: still working in" in l for l in logs)
        else:
            assert sum(l.startswith("🎯 working in") for l in logs) == 2  # at the start, and where the page went


def test_a_browser_that_starts_with_its_windows_restored_is_not_taken_on_its_address():
    """No browser was running: `open` starts one, and it restores his last session, one window of which shows the
    site. None of those windows was made by the action."""
    browsers = FakeBrowsers({}, browsers=(HIS,))
    browsers.handlers = lambda url: [HIS] if HIS in browsers.windows else []

    def launch(url, background):
        browsers.opened.append((url, background))
        browsers.windows[HIS] = [browsers._win("his thread", "https://reddit.com/"),
                                 browsers._win("Example Domain", "https://example.com/", tabs=3)]

    browsers.open = launch
    tick, sleep = clock()
    with pytest.raises(RuntimeError, match="could not tell which of its tabs or windows is new, so I am not working"):
        open_in(browsers, "https://example.com", None, background=True, clock=tick, sleep=sleep)


def test_a_page_that_sends_you_on_to_another_site_still_opened_and_its_final_address_is_recorded():
    """gmail.com goes on to mail.google.com, twitter.com to x.com: matching the address failed every time after 8 s
    although the page had opened, and the model's retry opened duplicates (UAT review, item 3). Success is the new tab
    the action made; the address it ends up on is recorded."""
    for asked, lands in (("gmail.com", "https://mail.google.com/mail/u/0/#inbox"), ("twitter.com", "https://x.com/home")):
        browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
        opened = browsers._new_tab
        browsers._new_tab = lambda pid, url, lands=lands, opened=opened: opened(pid, lands)
        tick, sleep = clock()
        pid, win, _ = open_in(browsers, asked, TEST, background=True, clock=tick, sleep=sleep)
        assert (pid, win.address, win.tabs) == (TEST, lands, 2) and tick() < 1


def test_a_new_tab_whose_address_is_not_readable_yet_is_waited_for_then_used_as_it_is():
    browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
    opened = browsers._new_tab
    browsers._new_tab = lambda pid, url: opened(pid, "")  # loading: no address yet, and it never comes
    tick, sleep = clock()
    pid, win, _ = open_in(browsers, "example.org", TEST, background=True, clock=tick, sleep=sleep)
    assert (pid, win.address, win.tabs) == (TEST, "", 2) and tick() >= 8


def test_of_two_new_tabs_the_one_showing_the_page_is_taken():
    browsers = FakeBrowsers({TEST: [["one", "https://example.com/"]], HIS: [["two", "https://reddit.com/"]]})
    browsers.handlers = lambda url: [HIS, TEST]

    def two(pid, url):  # his own new tab elsewhere appears too, first in the list
        browsers.windows[HIS][0].update(title="his new tab", address="https://news.example.net/", tabs=2, tab=1)
        browsers.windows[TEST][0].update(title="the page", address=url, tabs=2, tab=2)

    browsers._new_tab = two
    tick, sleep = clock()
    pid, win, _ = open_in(browsers, "https://humanbenchmark.com", None, background=True, clock=tick, sleep=sleep)
    assert (pid, win.title) == (TEST, "the page")


def test_an_address_for_another_app_is_handed_to_it_and_its_new_window_is_where_the_task_goes():
    MAIL = 501
    browsers = FakeBrowsers({MAIL: [["Inbox", ""]]}, browsers=(HIS, TEST))
    browsers.handlers = lambda url: [MAIL]
    browsers._new_tab = browsers.new_window  # Mail shows a new message window
    tick, sleep = clock()
    pid, win, how = open_in(browsers, "mailto:someone@example.com", TEST, background=True, clock=tick, sleep=sleep)
    assert browsers.sent == [] and browsers.opened == [("mailto:someone@example.com", True)]
    assert (pid, win.title, how) == (MAIL, "page at mailto:someone@example.com", "opened")
    browsers = FakeBrowsers({MAIL: [["Inbox", ""]]})
    browsers.handlers = lambda url: [MAIL]
    browsers._new_tab = lambda pid, url: None  # it took it, and showed nothing new
    tick, sleep = clock()
    assert open_in(browsers, "mailto:someone@example.com", None, background=True, clock=tick, sleep=sleep) == (
        None, None, "handed mailto:someone@example.com to the app macOS opens it with; no new window of it was seen")


def test_an_address_handed_to_another_app_leaves_the_task_where_it_was_and_says_so(tmp_path):
    from fakes import FakeApp, live_session, run_until_idle

    class Chrome(FakeApp):
        def execute(self, action, point, pid=None, ref=None):
            super().execute(action, point, pid, ref)
            return Opened(True, "open_url", "handed mailto:a@b.c to Mail; no new window of it was seen")

    app = Chrome(name="Google Chrome", pid=HIS)
    sess, brain, logs = live_session(tmp_path, [[{"action": "open_url", "url": "mailto:a@b.c"}],
                                                [{"action": "done", "summary": "handed"}]], app)
    sess.submit_text("write to a@b.c")
    run_until_idle(sess)
    assert sess.target_pid == HIS
    assert any("(handed mailto:a@b.c to Mail; no new window of it was seen: still working in" in l for l in logs)


def test_a_browser_started_for_the_page_with_one_window_and_one_tab_showing_it_is_used():
    browsers = FakeBrowsers({}, browsers=(HIS,))
    browsers.handlers = lambda url: [HIS] if HIS in browsers.windows else []

    def launch(url, background):
        browsers.windows[HIS] = [browsers._win("Example Domain", "https://example.com/")]

    browsers.open = launch
    tick, sleep = clock()
    pid, win, _ = open_in(browsers, "https://example.com", None, background=True, clock=tick, sleep=sleep)
    assert (pid, win.title) == (HIS, "Example Domain")


def test_from_an_app_that_is_not_a_browser_the_page_opens_in_a_new_tab_and_the_task_goes_only_there(tmp_path):
    """The task works in TextEdit: the page goes through `open` to whichever browser macOS chose, his. The task may
    work only in the tab the action made, verified new; when that cannot be told (a window whose number cannot be
    read), the action fails with one plain line and the task does not move (UAT review, item 2). The browser its
    page went to is the task's browser for its later pages, even after it moved on to another app."""
    EDITOR = 42
    browsers = FakeBrowsers({HIS: [["Example Domain", "https://example.com/"]]}, browsers=(HIS,))
    ex = MacExecutor(backend=FakeBackend(), browsers=browsers)
    ex.driver.background_only = True
    runner = ActionRunner(ex, lambda d, r: True, "never", None, lambda line: None)
    editor = Observation("TextEdit", [Element(1, "AXTextArea", "", "", 0, 0, 10, 10)], pid=EDITOR)
    assert runner.run(Action("open_url", url="example.com"), editor) == "ok"
    outcome = runner.last[2]
    assert browsers.opened == [("https://example.com", True)] and browsers.sent == []
    assert (outcome.receiver, outcome.number) == (HIS, browsers.windows[HIS][0]["number"])
    assert outcome.address == "https://example.com" and browsers.windows[HIS][0]["tabs"] == 2
    assert runner.run(Action("open_url", url="example.org"), editor) == "ok"  # back in TextEdit: the same browser
    assert browsers.sent == [(HIS, "https://example.org")] and len(browsers.opened) == 1
    ex.forget_task()  # the next task starts without one
    assert runner.run(Action("open_url", url="example.net"), editor) == "ok"
    assert len(browsers.opened) == 2

    browsers = FakeBrowsers({HIS: [["his thread", "https://reddit.com/"]]}, browsers=(HIS,))
    real_shown = browsers.shown
    browsers.shown = lambda pid: [w._replace(number=None) for w in real_shown(pid)]  # numbers cannot be read
    tick, sleep = clock()
    with pytest.raises(RuntimeError, match="could not tell which of its tabs or windows is new"):
        open_in(browsers, "example.com", None, True, clock=tick, sleep=sleep)


def test_a_page_that_could_not_be_placed_leaves_the_task_where_it_was_and_the_task_end_forgets_its_browser(tmp_path):
    from fakes import FakeApp, live_session, run_until_idle

    class Editor(FakeApp):
        forgot = 0

        def execute(self, action, point, pid=None, ref=None):
            if action.kind == "open_url":
                raise RuntimeError("opened https://example.com in Safari, but I could not tell which of its tabs or "
                                   "windows is new, so I am not working in any of them")
            return super().execute(action, point, pid, ref)

        def forget_task(self):
            self.forgot += 1

    app = Editor(name="TextEdit", pid=42)
    sess, brain, logs = live_session(tmp_path, [[{"action": "open_url", "url": "example.com"}],
                                                [{"action": "done", "summary": "stopped"}]], app)
    sess.submit_text("show me example.com")
    run_until_idle(sess)
    assert sess.target_pid == 42 and app.forgot == 1
    assert any("could not tell which of its tabs or windows is new" in l for l in logs)


@pytest.mark.parametrize("restored", [[("Example Domain", "https://example.com/", 3)],  # his tabs and the page's
                                      [("his thread", "https://reddit.com/", 1)]])  # his one restored tab
def test_a_browser_started_with_anything_but_one_window_of_one_tab_showing_the_page_is_not_used(restored):
    browsers = FakeBrowsers({}, browsers=(HIS,))
    browsers.handlers = lambda url: [HIS] if HIS in browsers.windows else []
    browsers.open = lambda url, background: browsers.windows.__setitem__(HIS, [browsers._win(*w) for w in restored])
    tick, sleep = clock()
    with pytest.raises(RuntimeError, match="could not tell which"):
        open_in(browsers, "https://example.com", None, background=True, clock=tick, sleep=sleep)


def test_this_mac_private_addresses_and_dev_servers_get_http_and_a_bare_word_is_not_an_address():
    """localhost:3000 became https://localhost:3000 (a dev server serves http), and "reddit" became https://reddit
    (UAT review, item 8)."""
    for given, wanted in (("localhost:3000", "http://localhost:3000"), ("127.0.0.1:8000/x", "http://127.0.0.1:8000/x"),
                          ("10.0.0.5:8080", "http://10.0.0.5:8080"), ("192.168.1.20/admin", "http://192.168.1.20/admin"),
                          ("172.20.0.3", "http://172.20.0.3"), ("printer.local/x", "http://printer.local/x"),
                          ("[::1]:8080/", "http://[::1]:8080/"), ("devbox:8080", "http://devbox:8080"),
                          ("localhost", "http://localhost"), ("example.com:8443/a", "https://example.com:8443/a"),
                          ("8.8.8.8", "https://8.8.8.8"), ("chrome://settings", "chrome://settings")):
        assert with_scheme(given) == wanted, given
    for word in ("reddit", "calculator", "/tmp"):
        with pytest.raises(ValueError, match="is not a web address"):
            with_scheme(word)


def test_a_page_inside_the_browser_goes_to_the_tasks_browser_and_never_through_open():
    for page in ("chrome://settings", "about:blank"):
        browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
        tick, sleep = clock()
        pid, win, how = open_in(browsers, page, TEST, background=True, clock=tick, sleep=sleep)
        assert browsers.sent == [(TEST, page)] and browsers.opened == [] and (pid, win.address) == (TEST, page)
        browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
        with pytest.raises(RuntimeError, match="is a page inside a browser: it opens only in the task's browser"):
            open_in(browsers, page, None, background=True, clock=tick, sleep=sleep)
        assert browsers.opened == []
    browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
    browsers._new_tab = lambda pid, url: None
    with pytest.raises(RuntimeError, match="no new tab or window showed it"):  # not "handed to" another app
        open_in(browsers, "about:blank", TEST, background=True, clock=tick, sleep=sleep)


@pytest.mark.parametrize("state, says", [("not asked", "wingman doctor --ask-automation"),
                                         ("not allowed", "Privacy & Security ▸ Automation")])
def test_no_page_is_sent_mid_task_before_macos_allows_it_and_the_line_says_how(state, says):
    """The send waited up to 60 s with interaction allowed, so macOS's consent question could appear in the middle of
    a task, and Esc Esc could not end the wait (UAT review, item 5)."""
    browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
    browsers.allowed = state
    tick, sleep = clock()
    with pytest.raises(PermissionError, match=says):
        open_in(browsers, "example.org", TEST, background=True, clock=tick, sleep=sleep)
    assert browsers.sent == []


def test_a_stop_ends_the_send_and_the_wait_and_a_page_that_arrives_late_is_used_on_the_next_try():
    import threading

    browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
    stop, sending = threading.Event(), threading.Event()
    real_send = browsers.send

    def hung(pid, url):  # the browser does not answer: the send would wait out its timeout
        sending.set()
        real_send(pid, url)
        browsers._pending = None  # nothing shows yet
        time.sleep(1.0)

    browsers.send = hung
    threading.Timer(0.0, lambda: sending.wait(1) and stop.set()).start()
    late, began = {}, time.monotonic()
    tick, sleep = clock()
    with pytest.raises(RuntimeError, match="stopped before a new tab or window showed"):
        open_in(browsers, "example.org", TEST, background=True, clock=tick, sleep=sleep, stopped=stop.is_set,
                late=late)
    assert time.monotonic() - began < 0.5 and (TEST, "https://example.org") in late
    browsers.send = real_send
    open_in(browsers, "example.net", TEST, background=True, clock=tick, sleep=sleep, late=late)  # another page
    browsers.windows[TEST].append(browsers._win("Example Domain", "https://example.org/"))  # it arrives: a stray
    sent = len(browsers.sent)
    pid, win, how = open_in(browsers, "example.org", TEST, background=True, clock=tick, sleep=sleep, late=late)
    assert (pid, win.address, how) == (TEST, "https://example.org/", "it had opened after the last try")
    assert late == {} and len(browsers.sent) == sent  # not sent again: no duplicate tab

    browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
    browsers._new_tab = lambda pid, url: None
    late = {}
    with pytest.raises(RuntimeError, match="if it shows later, asking for it again uses that tab"):
        open_in(browsers, "example.org", TEST, background=True, clock=tick, sleep=sleep, late=late)
    assert (TEST, "https://example.org") in late  # given up on after the deadline: remembered too


def test_the_engine_gives_the_executor_its_stop_and_the_executor_keeps_late_pages_per_task(tmp_path):
    from fakes import FakeApp, live_session

    class Chrome(FakeApp):
        stopped = None

    app = Chrome(name="Google Chrome", pid=TEST)
    sess, _, _ = live_session(tmp_path, [], app)
    assert app.stopped is not None and not app.stopped()
    sess.cancel.set()
    assert app.stopped()  # Esc Esc / stop ends open_url's wait

    browsers = FakeBrowsers({TEST: [["Example Domain", "https://example.com/"]]})
    browsers._new_tab = lambda pid, url: None
    ex = MacExecutor(backend=FakeBackend(), browsers=browsers)
    ex.driver.background_only = True
    ex.stopped = lambda: True  # stopped while it waits for the tab
    with pytest.raises(RuntimeError, match="stopped before a new tab or window showed"):
        ex.execute(Action("open_url", url="example.org"), None, pid=TEST)
    assert (TEST, "https://example.org") in ex._late
    ex.forget_task()
    assert ex._late == {}


def test_the_engine_works_in_the_window_the_page_appeared_in_not_the_one_with_focus(tmp_path):
    """Opened.window was found and then thrown away: _retarget took the process only, and the announce pinned that
    app's focused window, which may be his (UAT review, item 7)."""
    from fakes import FakeApp, live_session, run_until_idle

    class Chrome(FakeApp):
        def execute(self, action, point, pid=None, ref=None):
            super().execute(action, point, pid, ref)
            if action.kind == "open_url":
                return Opened(True, "open_url", "sent to that browser process", receiver=TEST, window="Gmail",
                              number=777, address="https://mail.google.com/")

    app = Chrome(name="Google Chrome", pid=HIS)
    sess, brain, logs = live_session(tmp_path, [[{"action": "open_url", "url": "gmail.com"}]], app)
    pins = []

    class Driver:  # the input driver's task window (Engine._sync_task_window: the working window's number)
        def set_task_window(self, number, withheld=False):
            pins.append(number)

    app.driver = Driver()
    sess.submit_text("open my mail")
    sess.tick(0)
    assert (sess.target_pid, sess.target_title, sess.working.number) == (TEST, "Gmail", 777)
    assert pins[-1] == 777 and any(l == "🎯 working in the new tab: Gmail" for l in logs)
    run_until_idle(sess)


def test_the_engine_never_moves_into_wingmans_own_process(tmp_path):
    """A page whose receiver is Wingman itself (its own process, or the app hosting it) is never where the task
    goes (engine_task._retarget)."""
    import os

    from fakes import FakeApp, live_session, run_until_idle

    for own in (os.getpid(), 5150):
        class Chrome(FakeApp):
            def execute(self, action, point, pid=None, ref=None, own=own):
                super().execute(action, point, pid, ref)
                if action.kind == "open_url":
                    return Opened(True, "open_url", "opened", receiver=own, window="Wingman", number=9)

        app = Chrome(name="Google Chrome", pid=HIS)
        sess, brain, logs = live_session(tmp_path, [[{"action": "open_url", "url": "example.com"}],
                                                    [{"action": "done", "summary": "x"}]], app)
        sess.runner.host_pid = 5150
        sess.submit_text("show me example.com")
        run_until_idle(sess)
        assert sess.target_pid == HIS
        assert any("no new window could be seen showing example.com: still working in" in l for l in logs)
