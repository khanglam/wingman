"""The window reader's privacy edges on a fake Accessibility tree: the window asked for by number is the one read,
a read that stops early (time, depth) says so, a password field past the cap is still kept, and a window told apart
by title and frame only when exactly one matches."""

import ApplicationServices
import pytest

from wingman import perception
from wingman.perception import Element, MacObserver, match_window


class Node:
    def __init__(self, role, label="", number=None, children=(), **attrs):
        self.role, self.label, self.number = role, label, number
        self.attrs = {"AXRole": role, "AXChildren": list(children), **attrs}


@pytest.fixture
def tree(monkeypatch):
    def ax(el, attr):
        return el.attrs.get(attr)

    def make(el, role, eid, interactive):
        return Element(eid, role, el.label, "", 0, 0, 10, 10, interactive, el, secure=role == "AXSecureTextField")

    app = Node("AXApplication")
    monkeypatch.setattr(ApplicationServices, "AXUIElementCreateApplication", lambda pid: app, raising=False)
    monkeypatch.setattr(perception, "_ax", ax)
    monkeypatch.setattr(perception, "_make_element", make)
    monkeypatch.setattr(perception, "_enable_web_accessibility", lambda a, pid: False)
    monkeypatch.setattr(perception, "ax_window_number", lambda w, pid: w.number)
    monkeypatch.setattr(MacObserver, "_bundle", lambda self, pid: "")
    return app


def _read(observer, number=None):
    observer._content, observer._hidden, observer._page, observer._number, observer._cut = None, [], None, None, False
    return observer._elements(7, number), observer._cut


def test_a_read_by_number_reads_that_window_not_the_focused_one(tree):
    mine = Node("AXWindow", number=1, children=[Node("AXButton", "Start")])
    his = Node("AXWindow", number=2, children=[Node("AXButton", "Delete all")])
    tree.attrs.update(AXWindows=[mine, his], AXFocusedWindow=his)
    els, _ = _read(MacObserver(), 1)
    assert [e.label for e in els] == ["Start"]
    with pytest.raises(perception.WindowGone):
        _read(MacObserver(), 3)


def test_a_read_that_runs_out_of_time_or_depth_is_cut_short(tree):
    win = Node("AXWindow", number=1, children=[Node("AXButton", "Start")])
    tree.attrs.update(AXWindows=[win], AXFocusedWindow=win)
    assert _read(MacObserver())[1] is False
    assert _read(MacObserver(budget_s=-1.0))[1] is True  # out of time
    deep = Node("AXSecureTextField", "Password")
    for _ in range(45):
        deep = Node("AXGroup", children=[deep])
    tree.attrs.update(AXWindows=[Node("AXWindow", number=1, children=[deep])])
    tree.attrs["AXFocusedWindow"] = tree.attrs["AXWindows"][0]
    els, cut = _read(MacObserver())
    assert cut is True and not any(e.role == "AXSecureTextField" for e in els)  # below the depth: missed, and said


def test_a_password_field_past_the_cap_is_still_kept_for_masking(tree):
    win = Node("AXWindow", number=1, children=[Node("AXTextField", "a"), Node("AXSecureTextField", "Password")])
    tree.attrs.update(AXWindows=[win], AXFocusedWindow=win)
    els, _ = _read(MacObserver(max_elements=1))
    assert [e.label for e in els] == ["a", "Password"]


def test_a_window_is_told_by_title_and_frame_only_when_exactly_one_matches():
    box = {"X": 0, "Y": 0, "Width": 800, "Height": 600}
    assert match_window("Page - Google Chrome", (0, 0, 800, 600), [(5, "Page", box)]) == 5
    assert match_window("Page - Google Chrome", (0, 0, 800, 600), [(5, "Page", box), (6, "Page", box)]) is None
    assert match_window("Page", (0, 0, 800, 600), [(5, "Other", box)]) is None
