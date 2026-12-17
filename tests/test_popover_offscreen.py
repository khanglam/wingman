"""The popover's views, built offscreen and fed a task: never ordered front, no menu-bar item, no marker windows."""

import pytest

AppKit = pytest.importorskip("AppKit")


def build(dark=True):
    AppKit.NSApplication.sharedApplication().setActivationPolicy_(2)  # prohibited: nothing in the Dock or menu bar
    from wingman.live.popover import Popover

    p = Popover.alloc().initWithTalkLabel_("Right ⌥")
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
    assert not p.window.isVisible() and p.marker is None and p.root.frame().size.height > 200


def test_the_panel_has_no_mode_switch_recent_or_transcript_and_never_hides_from_capture():
    p = build()
    p.tl.status("idle")
    p.render(force=True)
    for gone in ("segments", "mode_note", "mode_track", "transcript"):
        assert not hasattr(p, gone)
    shown = " ".join(texts(p.root))
    assert "Recent" not in shown and "Background" not in shown and "Drive" not in shown
    assert p.window.sharingType() != 0  # NSWindowSharingNone made it invisible in your own screenshots


def test_open_log_appears_once_the_run_folder_is_known(tmp_path):
    p = build()
    p.tl.event({"event": "task_start", "request": "open notes"})
    p.render(force=True)
    assert p.tl.card.log_path == ""
    p.tl.event({"event": "run_dir", "path": str(tmp_path)})
    p.render(force=True)
    assert p.tl.card.log_path == str(tmp_path)


def test_the_confirm_question_and_the_dry_run_line_render_in_light_too():
    p = build(dark=False)
    p._mode = "dry_run"
    p.tl.event({"event": "task_start", "request": "send it"})
    p.tl.event({"event": "acting", "said": "Clicking “Send”"})
    p.tl.ask("click", "it sends a message")
    p.render(force=True)
    assert "Allow clicking “Send”?" in texts(p.dynamic)
    assert any(t.startswith("Dry run is on") for t in texts(p.dynamic))


def test_the_marker_keeps_only_states_that_tell_you_something():
    from wingman.live.marker import shown_marker
    from wingman.live.timeline import Marker

    assert shown_marker(Marker("thinking", "Thinking", None, True)).kind == "working"  # no shimmer state
    assert shown_marker(Marker("loading", "Loading", None, False)).kind == "working"
    assert shown_marker(Marker("paused", "Paused", (1, 2), True)).kind == "waiting"
    for kind in ("idle", "listening", "working", "waiting", "error", "done"):
        assert shown_marker(Marker(kind, "", None, False)).kind == kind
