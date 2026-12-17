"""The popover's views, built offscreen and fed a task: never ordered front, no menu-bar item, no marker windows."""

import pytest

AppKit = pytest.importorskip("AppKit")


def build(dark=True):
    AppKit.NSApplication.sharedApplication().setActivationPolicy_(2)  # prohibited: nothing in the Dock or menu bar
    from wingman.live.popover import Popover

    p = Popover.alloc().initWithModels_current_askMode_talkLabel_showTranscript_(
        [("qwen4", False)], "qwen4", "risky", "Right ⌥", False)
    p.dark = dark
    p.build(live=False)
    return p


def texts(view):
    out = []
    for v in view.subviews():
        if isinstance(v, AppKit.NSTextField):
            out.append(str(v.stringValue()))
        out.extend(texts(v))
    return out


def test_the_card_shows_the_steps_and_the_window_is_never_shown():
    p = build()
    p.tl.event({"event": "task_start", "request": "search for Jev"})
    p.tl.event({"event": "acting", "said": "Clicking “Search”"})
    p.tl.event({"event": "action", "said": "Clicking “Search”", "outcome": "ok", "run_s": 0.2})
    p.tl.event({"event": "check", "text": "x", "next": "check the results", "complete": False})
    p.render(force=True)
    shown = texts(p.dynamic)
    assert "Search for Jev" in shown and "Clicked “Search”" in shown and "Check the results" in shown
    assert not p.window.isVisible() and p.marker is None and p.root.frame().size.height > 300


def test_the_confirm_question_and_the_mode_switch_render_in_light_too():
    p = build(dark=False)
    p._mode = "dry_run"
    p.tl.event({"event": "task_start", "request": "send it"})
    p.tl.event({"event": "acting", "said": "Clicking “Send”"})
    p.tl.ask("click", "it sends a message")
    p.render(force=True)
    assert "Allow clicking “Send”?" in texts(p.dynamic)
    assert str(p.mode_note.stringValue()).startswith("Shows the steps")
