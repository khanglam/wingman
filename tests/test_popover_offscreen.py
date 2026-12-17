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


def test_a_row_fits_its_cap_and_opens_to_show_every_line():
    from wingman.live.popover import ROW_H, fit_row

    def measure(lines_needed):  # a fake label: 16 pt a line
        return lambda cap: 16.0 * (lines_needed if cap == 0 else min(cap, lines_needed))

    short = fit_row(2, False, measure(1))
    assert (short.lines, short.clipped, short.height) == (2, False, ROW_H)
    long = fit_row(4, False, measure(7))
    assert (long.text_h, long.lines, long.clipped, long.height) == (64, 4, True, 71)
    opened = fit_row(4, True, measure(7), detail_h=30)
    assert (opened.text_h, opened.lines, opened.clipped, opened.height) == (112, 0, True, 112 + 7 + 30 + 6)
    assert fit_row(2, True, measure(2)).height == fit_row(2, False, measure(2)).height  # nothing more to show


def frames(view, cls):
    out = []
    for v in view.subviews():
        if isinstance(v, cls):
            out.append(v)
        out.extend(frames(v, cls))
    return out


def long_task(p):
    said = ('I could not find that by reading this page "Human Benchmark - High memory test", and the level is '
            'not shown anywhere on it, so I looked at the screen instead and it showed the start button only')
    p.tl.event({"event": "task_start", "request": "In Chrome, can you try number memory on the Human Benchmark "
                                                  "page and tell me my best level"})
    p.tl.event({"event": "acting", "said": "Clicking “Start”"})
    p.tl.event({"event": "action", "said": "Clicking “Start”", "outcome": "ok", "run_s": 0.4})
    p.tl.log(f"💬 {said}")
    p.tl.event({"event": "task_end", "success": False, "message": f"🛑 {said}. It stopped after three tries."})
    return said


def test_long_lines_wrap_without_overlap_and_a_click_shows_the_rest():
    from wingman.live import drawing as d

    p = build()
    long_task(p)
    p.render(force=True)
    doc = next(v for v in frames(p.dynamic, AppKit.NSScrollView)).documentView()
    labels = sorted((v for v in frames(doc, AppKit.NSTextField) if v.frame().origin.x == 24),
                    key=lambda v: v.frame().origin.y)
    for a, b in zip(labels, labels[1:]):  # rows stacked, never overlapping
        assert a.frame().origin.y + a.frame().size.height <= b.frame().origin.y
    for v in labels:  # each label is as tall as its own cell needs for the lines it may show
        need = v.cell().cellSizeForBounds_(((0, 0), (v.frame().size.width, 10000))).height
        assert v.frame().size.height + 0.5 >= need
    end = labels[-1]
    assert end.maximumNumberOfLines() == 4 and str(end.stringValue()).startswith("Couldn't finish")
    title = next(v for v in frames(p.dynamic, AppKit.NSTextField) if str(v.stringValue()).startswith("In Chrome"))
    assert title.maximumNumberOfLines() == 2 and title.frame().size.height > 20

    end_row = p.tl.card.shown_rows()[-1]
    fit = p._fit(p._palette(), end_row, 360 - 2 * 14 - 20, p.clock())
    assert fit.clipped
    p._toggle_row(end_row)
    doc = next(v for v in frames(p.dynamic, AppKit.NSScrollView)).documentView()
    opened = max((v for v in frames(doc, AppKit.NSTextField) if v.frame().origin.x == 24),
                 key=lambda v: v.frame().origin.y)
    assert opened.maximumNumberOfLines() == 0
    assert opened.frame().size.height > end.frame().size.height
    assert d.text_height([(str(opened.stringValue()), d.font(13), (1, 1, 1, 1))], opened.frame().size.width) <= \
        opened.frame().size.height + 0.5


def test_a_long_title_wraps_to_two_lines_and_a_click_shows_it_all():
    p = build()
    long_task(p)
    p.render(force=True)

    def title():
        return next(v for v in frames(p.dynamic, AppKit.NSTextField) if str(v.stringValue()).startswith("In Chrome"))
    assert title().maximumNumberOfLines() == 2
    p._toggle_title(p.tl.card)
    assert title().maximumNumberOfLines() == 0
    p.tl.event({"event": "task_start", "request": "a new task with another long title " * 3})
    p.render(force=True)
    assert next(v for v in frames(p.dynamic, AppKit.NSTextField)
                if str(v.stringValue()).startswith("A new task")).maximumNumberOfLines() == 2


def test_the_ask_box_streams_the_words_you_say_then_gives_back_what_you_typed():
    p = build()
    now = [100.0]
    p.clock = lambda: now[0]
    p.input.setStringValue_("half-typed")
    p.tl.dictation.listen(now[0])
    p.render()
    assert str(p.input.stringValue()) == "" and "Listening" in str(p.input.placeholderAttributedString().string())
    assert not p.input.isEditable()
    for text in ("In chrome open", "In chrome opened the human", "In chrome opened the human benchmark site"):
        p.tl.dictation.words(text, now[0])
        p.render()
        assert str(p.input.stringValue()) == text
    shown = p.input.attributedStringValue()
    firm = shown.attribute_atIndex_effectiveRange_("NSColor", 0, None)[0]
    moving = shown.attribute_atIndex_effectiveRange_("NSColor", shown.length() - 1, None)[0]
    assert firm != moving  # "site" just arrived: lighter than the settled words
    p.tl.dictation.release(now[0])
    p.tl.event({"event": "heard", "text": "In Chrome, open the Human Benchmark site."}, now[0])
    p.render()
    assert str(p.input.stringValue()) == "In Chrome, open the Human Benchmark site."
    p.tl.event({"event": "task_start", "request": "In Chrome, open the Human Benchmark site."}, now[0])
    p.render()
    assert str(p.input.stringValue()) == "half-typed" and p.input.isEditable()


def test_words_from_other_threads_are_coalesced_to_the_newest():
    p = build()
    applied = []
    import wingman.live.popover as pop

    real = pop.AppHelper.callAfter
    pop.AppHelper.callAfter = lambda fn, *a: applied.append(fn)
    try:
        p.dictate("listen")
        for text in ("one", "one two", "one two three"):
            p.dictate("words", text)
        p.dictate("release")
    finally:
        pop.AppHelper.callAfter = real
    assert len(applied) == 1 and p._dictation_queue == [("listen", ""), ("words", "one two three"), ("release", "")]
    applied[0]()
    assert (p.tl.dictation.state, p.tl.dictation.text) == ("released", "one two three") and not p._dictation_queue


def test_newest_lines_keeps_the_end_that_fits_from_a_word_on():
    from wingman.live.popover import newest_lines

    def fits(t):  # a fake box: 20 characters
        return len(t) <= 20
    assert newest_lines("open notes", 5, fits) == ("open notes", 5)
    text = "in chrome open the human benchmark site"
    shown, settled = newest_lines(text, len("in chrome open the human "), fits)
    assert shown == "…benchmark site" and settled == 1  # only the "…" stands for settled words
    shown, settled = newest_lines(text, len(text), fits)
    assert shown == "…benchmark site" and shown[settled:] == ""


def ask_layout(p):
    return p.askbox.frame().size.height, p.input.frame().size.height, p.dynamic.frame().origin.y


def test_the_ask_box_grows_with_your_words_up_to_four_lines_and_shrinks_after():
    p = build()
    p.clock = lambda: 100.0
    p.render()
    box0, field0, card0 = ask_layout(p)
    one = p._line_h()
    p.tl.dictation.listen(100)
    p.tl.dictation.words("In chrome open the human benchmark site and play the number memory test", 100)
    p.render()
    box, field, card = ask_layout(p)
    assert box > box0 and card - card0 == box - box0  # the card moves with the box's bottom edge
    assert field % one == 0 and one < field < 4 * one and box == field + 20
    long = " ".join(["and then keep playing the number memory test"] * 6)
    p.tl.dictation.words(long, 100)
    p.render()
    box, field, card = ask_layout(p)
    assert abs(field - 4 * one) < 1
    shown = str(p.input.stringValue())
    assert shown.startswith("…") and long.endswith(shown[1:])  # the newest lines in view
    p.tl.dictation.release(100)
    p.tl.event({"event": "task_start", "request": long}, 100)
    p.render()
    assert ask_layout(p)[:2] == (box0, field0)


def test_typed_text_wraps_and_the_box_shrinks_once_it_is_sent():
    p = build()
    p.render()
    box0 = p.askbox.frame().size.height
    p.input.setStringValue_("fill in the contact form with my name and my email and then press the submit button")
    p.controlTextDidChange_(None)
    assert p.askbox.frame().size.height > box0
    sent = []
    p.on_submit = sent.append
    p.submitted_(None)
    assert sent and p.askbox.frame().size.height == box0


def test_the_box_eases_to_its_new_height():
    import time

    p = build()
    p.render()

    class Timer:
        stopped = False

        def invalidate(self):
            Timer.stopped = True
    p._ask_timer = timer = Timer()
    p._ask_from, p._ask_goal, p._ask_at = 40.0, 108.0, time.monotonic()
    heights = []
    while not Timer.stopped:
        p.askStep_(timer)
        heights.append(p.askbox.frame().size.height)
        time.sleep(0.02)
    assert heights == sorted(heights) and heights[-1] == 108.0 and len(heights) > 3
    assert p.dynamic.frame().origin.y == 46 + 108 + 10 and p._ask_timer is None
