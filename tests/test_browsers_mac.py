"""MacBrowsers' own code (the Mac side of open_url) with fake AppKit, Foundation, CoreServices and Accessibility
objects: which Apple Event is sent and how, how permission is read, which windows, tabs and addresses are read, and
the `open` command. Nothing reaches a browser or the system."""

import ctypes
import sys
import types

import pytest

from wingman.browsers import AE_TIMEOUT, CONSENT_NEEDED, EVENT_NOT_PERMITTED, SEND_TIMEOUT, MacBrowsers, Win, _code


class _Error:
    def __init__(self, code):
        self._code = code

    def code(self):
        return self._code

    def localizedDescription(self):
        return f"error {self._code}"


def _foundation(monkeypatch, error=None):
    sent = []

    class Event:
        def __init__(self, cls, eid, target):
            self.cls, self.eid, self.target, self.params = cls, eid, target, {}

        def setParamDescriptor_forKeyword_(self, desc, key):
            self.params[key] = desc

        def sendEventWithOptions_timeout_error_(self, options, timeout, err):
            sent.append((self, options, timeout))
            return None, (_Error(error) if error is not None else None)

    class Descriptor:
        @staticmethod
        def descriptorWithProcessIdentifier_(pid):
            return ("pid", pid)

        @staticmethod
        def appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(cls, eid, target, rid, tid):
            return Event(cls, eid, target)

        @staticmethod
        def descriptorWithString_(s):
            return ("text", s)

    monkeypatch.setitem(sys.modules, "Foundation", types.SimpleNamespace(NSAppleEventDescriptor=Descriptor))
    return sent


def test_send_addresses_the_get_url_event_to_that_process_with_a_short_wait_and_no_question(monkeypatch,
                                                                                         real_browser_code):
    sent = _foundation(monkeypatch)
    MacBrowsers().send(3177, "https://example.com")
    [(event, options, timeout)] = sent
    assert (event.cls, event.eid, event.target) == (_code("GURL"), _code("GURL"), ("pid", 3177))
    assert event.params == {_code("----"): ("text", "https://example.com")}
    assert options == 0x3 | 0x10 and timeout == SEND_TIMEOUT <= 2.0  # kAEWaitReply | kAENeverInteract
    _foundation(monkeypatch, AE_TIMEOUT)
    MacBrowsers().send(3177, "https://example.com")  # no reply in time is not an error: the windows tell
    for code, says in ((EVENT_NOT_PERMITTED, "Privacy & Security ▸ Automation"),
                       (CONSENT_NEEDED, "wingman doctor --ask-automation")):
        _foundation(monkeypatch, code)
        with pytest.raises(PermissionError, match=says):
            MacBrowsers().send(3177, "https://example.com")
    _foundation(monkeypatch, -600)
    with pytest.raises(RuntimeError, match="the browser did not take the address: error -600"):
        MacBrowsers().send(3177, "https://example.com")


def test_permission_is_read_without_asking_unless_asked(monkeypatch, real_browser_code):
    calls = []

    def lib(status):
        def create(kind, data, size, desc):
            calls.append(("create", kind, size))
            return 0

        def determine(desc, cls, eid, ask):
            calls.append(("determine", cls, eid, ask))
            return status

        def dispose(desc):
            calls.append(("dispose",))
            return 0

        return types.SimpleNamespace(AECreateDesc=create, AEDeterminePermissionToAutomateTarget=determine,
                                     AEDisposeDesc=dispose)

    for status, said in ((0, "allowed"), (EVENT_NOT_PERMITTED, "not allowed"), (CONSENT_NEEDED, "not asked"),
                         (-600, "unknown")):
        monkeypatch.setattr(ctypes, "CDLL", lambda path, status=status: lib(status))
        calls.clear()
        assert MacBrowsers().permission(3177) == said
        assert calls == [("create", _code("kpid"), 4), ("determine", _code("GURL"), _code("GURL"), 0), ("dispose",)]
    calls.clear()
    MacBrowsers().permission(3177, ask=True)
    assert calls[1] == ("determine", _code("GURL"), _code("GURL"), 1)


class _El:
    def __init__(self, role, children=(), **attrs):
        self.attrs = {"AXRole": role, "AXChildren": list(children), **attrs}


def test_shown_reads_each_windows_number_title_address_tab_count_and_front_tab(monkeypatch, real_browser_code):
    from wingman import perception

    tabs = [_El("AXRadioButton", AXValue=0), _El("AXRadioButton", AXValue=1), _El("AXRadioButton", AXValue=0)]
    strip = _El("AXTabGroup", [*tabs, _El("AXButton", AXTitle="New Tab")])
    chrome_area = _El("AXWebArea", AXURL="https://mail.google.com/mail/u/0")
    chrome = _El("AXWindow", [_El("AXGroup", [strip]), _El("AXGroup", [_El("AXGroup", [chrome_area])])],
                 AXTitle="Inbox - Gmail", number=4101)
    single_area = _El("AXWebArea", AXURL="https://example.com/")
    single = _El("AXWindow", [_El("AXScrollArea", [single_area])], AXTitle="Example Domain", number=4102)
    blank = _El("AXWindow", [], AXTitle="", number=None)
    app = _El("AXApplication", AXWindows=[chrome, single, blank])
    monkeypatch.setattr(perception, "_app_element", lambda pid, deadline=None: app if pid == 3177 else None)
    monkeypatch.setattr(perception, "_ax", lambda el, attr: el.attrs.get(attr) if el is not None else None)
    monkeypatch.setattr(perception, "_timed", lambda el, deadline=None: el)
    monkeypatch.setattr(perception, "_url_of", lambda area: area.attrs["AXURL"])
    monkeypatch.setattr(perception, "window_number", lambda window: window.attrs["number"])
    assert MacBrowsers().shown(3177) == [Win(4101, "Inbox - Gmail", "https://mail.google.com/mail/u/0", 3, tabs[1]),
                                         Win(4102, "Example Domain", "https://example.com/", 1, single_area),
                                         Win(None, "", "", 1, None)]


def test_is_browser_is_any_app_macos_offers_for_a_web_address(monkeypatch, real_browser_code):
    class Path:
        def __init__(self, p):
            self.p = p

        def path(self):
            return self.p

    apps = {3177: types.SimpleNamespace(bundleURL=lambda: Path("/Applications/Google Chrome.app")),
            42: types.SimpleNamespace(bundleURL=lambda: Path("/System/Applications/TextEdit.app")),
            7: types.SimpleNamespace(bundleURL=lambda: None)}
    asked = []

    class Workspace:
        @staticmethod
        def sharedWorkspace():
            return Workspace

        @staticmethod
        def URLsForApplicationsToOpenURL_(url):
            asked.append(url)
            return [Path("/Applications/Safari.app"), Path("/Applications/Google Chrome.app")]

    fake = types.SimpleNamespace(
        NSURL=types.SimpleNamespace(URLWithString_=lambda s: s), NSWorkspace=Workspace,
        NSRunningApplication=types.SimpleNamespace(runningApplicationWithProcessIdentifier_=apps.get))
    monkeypatch.setitem(sys.modules, "AppKit", fake)
    b = MacBrowsers()
    assert (b.is_browser(3177), b.is_browser(42), b.is_browser(7), b.is_browser(99)) == (True, False, False, False)
    assert set(asked) == {"https://a.b"}


def test_open_runs_open_and_in_background_mode_with_g(monkeypatch, real_browser_code):
    import subprocess

    ran = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: ran.append((cmd, kw)))
    MacBrowsers().open("mailto:a@b.c", background=True)
    MacBrowsers().open("https://example.com", background=False)
    assert [c for c, _ in ran] == [["open", "-g", "mailto:a@b.c"], ["open", "https://example.com"]]
    assert all(kw.get("check") for _, kw in ran)  # a failed `open` is an error, not silence
