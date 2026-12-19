"""The popover's views, built offscreen and fed events: never ordered front, no menu-bar item, no marker windows."""

import pytest

from wingman.live import events as e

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


def frames(view, cls):
    out = []
    for v in view.subviews():
        if isinstance(v, cls):
            out.append(v)
        out.extend(frames(v, cls))
    return out


def feed(p, *events):
    for ev in events:
        p.face.apply(ev)
    p.render(force=True)


def test_the_card_shows_the_steps_and_the_window_is_never_shown():
    p = build()
    feed(p, e.Model(role="text brain", name="qwen4", where="local"), e.TaskStart(request="search for Jev"),
         e.ActionStart(id=1, said="Clicking “Search”"), e.ActionEnd(id=1, said="Clicking “Search”", ok=True),
         e.Thought(text="the results are loading", now="results loading", next="check the results"))
    shown = texts(p.dynamic)
    assert "Search for Jev" in shown and "Clicked “Search”" in shown and "check the results" in shown
    assert "┊ the results are loading" in shown
    assert not p.window.isVisible() and p.marker is None and not p.chip.isHidden()


def test_no_chip_until_an_event_names_the_acting_model():
    p = build()
    p.render(force=True)
    assert p.chip.isHidden()


def test_the_panel_never_hides_from_capture():
    p = build()
    p.render(force=True)
    assert p.window.sharingType() != 0  # NSWindowSharingNone made it invisible in your own screenshots


def test_open_log_appears_once_the_run_folder_is_known(tmp_path):
    p = build()
    feed(p, e.TaskStart(request="open notes"))
    assert "Open log" not in " ".join(texts(p.dynamic))
    feed(p, e.RunDir(path=str(tmp_path)))
    assert p.face.card.log_path == str(tmp_path)


def test_the_confirm_question_and_the_dry_run_line_render_in_light_too():
    p = build(dark=False)
    p._mode = "dry_run"
    feed(p, e.TaskStart(request="send it"), e.Confirm(question="Allow clicking “Send”?", reason="it sends a message"))
    assert "Allow clicking “Send”?" in texts(p.dynamic)
    assert any(t.startswith("Dry run is on") for t in texts(p.dynamic))


def test_the_marker_keeps_only_states_that_tell_you_something():
    from wingman.live.marker import shown_marker
    from wingman.live.words import Marker

    assert shown_marker(Marker("thinking", "Thinking", None, True)).kind == "working"
    assert shown_marker(Marker("loading", "Loading", None, False)).kind == "working"
    assert shown_marker(Marker("paused", "Paused", (1, 2), True)).kind == "waiting"
    for kind in ("idle", "listening", "working", "waiting", "error", "done"):
        assert shown_marker(Marker(kind, "", None, False)).kind == kind


def test_a_row_fits_its_cap_and_opens_to_show_every_line():
    from wingman.live.popover import ROW_H, fit_row

    def measure(lines_needed):
        return lambda cap: 16.0 * (lines_needed if cap == 0 else min(cap, lines_needed))

    short = fit_row(2, False, measure(1))
    assert (short.lines, short.clipped, short.height) == (2, False, ROW_H)
    long = fit_row(4, False, measure(7))
    assert (long.text_h, long.lines, long.clipped) == (64, 4, True)
    assert fit_row(4, True, measure(7), detail_h=30).height == 112 + 6 + 30 + 6


def long_task(p):
    result = ('I could not find that by reading this page "Human Benchmark - High memory test", and the level is '
              'not shown anywhere on it, so I looked at the screen instead and it showed the start button only.')
    feed(p, e.TaskStart(request="In Chrome, can you try number memory on the Human Benchmark page and tell me my "
                                "best level"),
         e.ActionStart(id=1, said="Clicking “Start”"), e.ActionEnd(id=1, said="Clicking “Start”", ok=True),
         e.TaskEnd(outcome="failed", result=result, learned=("The level shows only after a round.",)))
    return result


def test_the_ending_is_never_cut_and_rows_never_overlap():
    p = build()
    result = long_task(p)
    shown = texts(p.dynamic)
    assert any(result in t for t in shown) and any("The level shows only after a round." in t for t in shown)
    for v in frames(p.dynamic, AppKit.NSTextField):  # every label as tall as its own words need: nothing cut
        if v.maximumNumberOfLines() == 0:
            need = v.cell().cellSizeForBounds_(((0, 0), (v.frame().size.width, 10000))).height
            assert v.frame().size.height + 0.5 >= need


def test_a_long_title_wraps_to_two_lines_and_a_click_shows_it_all():
    p = build()
    long_task(p)

    def title():
        return next(v for v in frames(p.dynamic, AppKit.NSTextField) if str(v.stringValue()).startswith("In Chrome"))
    assert title().maximumNumberOfLines() == 2
    p._toggle_title(p.face.card)
    assert title().maximumNumberOfLines() == 0


def test_a_call_box_opens_to_show_what_the_model_wrote():
    p = build()
    feed(p, e.TaskStart(request="check it"),
         e.CallStart(id=1, role="checking", model="gpt-4.1-mini", cloud=True),
         e.Call(id=1, role="checking", model="gpt-4.1-mini", cloud=True, seconds=1.8, conclusion="It is done.",
                reasoning="The title reads Voyager 1."),
         e.CallStart(id=2, role="careful", model="qwen4", cloud=False),
         e.Call(id=2, role="careful", model="qwen4", cloud=False, seconds=0.4, conclusion="Fine."))
    shown = " ".join(texts(p.dynamic))
    assert "Result check · gpt-4.1-mini · ☁ cloud · 1.8\u00a0s" in shown
    assert "Planner Model (Slow), second look · qwen4 · local · 0.4\u00a0s" in shown
    assert shown.count("▸ Show reasoning") == 1 and "reasoning returned" not in shown.lower()  # none: nothing said
    assert "The title reads" not in shown
    p._toggle(id(p.face.rows[0]), p.face.rows[0])
    assert "The title reads Voyager 1." in texts(p.dynamic)


def test_a_detached_panel_fills_its_height_with_the_flow_and_keeps_its_place():
    p = build()
    placed = []
    p.on_place = lambda detached, frame: placed.append((detached, frame))
    feed(p, e.TaskStart(request="grind"), *[x for i in range(40) for x in (
        e.ActionStart(id=i, said=f"Clicking “Cell {i}”"), e.ActionEnd(id=i, said=f"Clicking “Cell {i}”", ok=True))])
    attached_h = p.window.frame().size.height
    p.detach((100, 100, 520, 900))
    scroll = frames(p.dynamic, AppKit.NSScrollView)[0]
    assert p.window.frame().size.width == 520 and scroll.frame().size.height > 600 > attached_h - 200
    p.set_frame(100, 100, 400, 500)
    assert frames(p.dynamic, AppKit.NSScrollView)[0].frame().size.height < 400
    p._remember_detached()
    assert placed[-1] == (True, [100, 100, 400, 500])
    p.attach()
    assert placed[-1][0] is False and p.window.frame().size.width == 380


def test_a_detached_frame_is_kept_on_screen_and_at_least_the_minimum():
    from wingman.live.popover import MIN_H, MIN_W, detached_frame

    assert detached_frame((5000, -50, 100, 100), (0, 0, 1440, 900)) == (1440 - MIN_W, 0, MIN_W, MIN_H)
    assert detached_frame((10, 10, 3000, 3000), (0, 0, 1440, 900)) == (0, 0, 1440, 900)


def test_the_text_size_scales_the_fonts():
    p = build()
    feed(p, e.TaskStart(request="open notes"))
    medium = p.f(13).pointSize()
    p.scale = 1.15
    p.render(force=True)
    assert abs(p.f(13).pointSize() - medium * 1.15) < 0.01


def test_events_from_other_threads_are_queued_and_applied_together():
    p = build()
    applied = []
    import wingman.live.popover as pop

    real = pop.AppHelper.callAfter
    pop.AppHelper.callAfter = lambda fn, *a: applied.append(fn)
    try:
        p.event(e.TaskStart(request="open notes"))
        for i in range(50):
            p.event(e.ActionEnd(id=i, said="Pressing Return", ok=True))
    finally:
        pop.AppHelper.callAfter = real
    assert len(applied) == 1 and len(p._events) == 51
    applied[0]()
    assert not p._events and p.face.rows[-1].count == 50


def test_click_through_switches_the_panel_and_puts_it_back(monkeypatch):
    from wingman.live import own_windows

    monkeypatch.setattr(own_windows, "PASSIVE", set())
    p = build()
    p.window.setIgnoresMouseEvents_(False)
    p._click_through(True)
    assert p.window.ignoresMouseEvents() and int(p.window.windowNumber()) in own_windows.PASSIVE
    p._click_through(False)
    assert not p.window.ignoresMouseEvents() and int(p.window.windowNumber()) not in own_windows.PASSIVE


def test_the_ask_box_streams_the_words_you_say_then_gives_back_what_you_typed():
    p = build()
    now = [100.0]
    p.clock = lambda: now[0]
    p.input.setStringValue_("half-typed")
    p.face.dictation.listen(now[0])
    p.render()
    assert str(p.input.stringValue()) == "" and "Listening" in str(p.input.placeholderAttributedString().string())
    assert not p.input.isEditable()
    for text in ("In chrome open", "In chrome opened the human", "In chrome opened the human benchmark site"):
        p.face.dictation.words(text, now[0])
        p.render()
        assert str(p.input.stringValue()) == text
    shown = p.input.attributedStringValue()
    firm = shown.attribute_atIndex_effectiveRange_("NSColor", 0, None)[0]
    moving = shown.attribute_atIndex_effectiveRange_("NSColor", shown.length() - 1, None)[0]
    assert firm != moving  # "site" just arrived: lighter than the settled words
    p.face.dictation.release(now[0])
    p.face.dictation.final("In Chrome, open the Human Benchmark site.", now[0])
    p.render()
    assert str(p.input.stringValue()) == "In Chrome, open the Human Benchmark site."
    p.face.apply(e.TaskStart(request="In Chrome, open the Human Benchmark site.", ts=now[0]))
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
    assert (p.face.dictation.state, p.face.dictation.text) == ("released", "one two three") and not p._dictation_queue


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
    p.face.dictation.listen(100)
    p.face.dictation.words("In chrome open the human benchmark site and play the number memory test", 100)
    p.render()
    box, field, card = ask_layout(p)
    assert box > box0 and card - card0 == box - box0  # the card moves with the box's bottom edge
    assert field % one == 0 and one < field < 4 * one and box == field + 20
    long = " ".join(["and then keep playing the number memory test"] * 6)
    p.face.dictation.words(long, 100)
    p.render()
    box, field, card = ask_layout(p)
    assert abs(field - 4 * one) < 1
    shown = str(p.input.stringValue())
    assert shown.startswith("…") and long.endswith(shown[1:])  # the newest lines in view
    p.face.dictation.release(100)
    p.face.apply(e.TaskStart(request=long, ts=100))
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


def test_the_flow_starts_at_a_whole_row_under_the_card():
    from wingman.live.popover import first_whole

    starts = [0, 22, 44, 80, 102]  # the row at 44 is a tall one
    assert first_whole(starts, 124, 200) == 0          # it all fits
    assert first_whole(starts, 124, 60) == 80          # not 64: that would cut the tall row in half
    assert first_whole([0, 10], 300, 100) == 200       # one row taller than the view: its end
    p = build()
    feed(p, e.TaskStart(request="grind"), *[x for i in range(40) for x in (
        e.ActionStart(id=i, said=f"Clicking “Cell {i}”"), e.ActionEnd(id=i, said=f"Clicking “Cell {i}”", ok=True))])
    scroll = frames(p.dynamic, AppKit.NSScrollView)[0]
    top = scroll.contentView().bounds().origin.y
    assert top in p._row_tops.values()  # the first row shown is whole
    assert abs(scroll.documentView().frame().size.height - top - scroll.frame().size.height) < 0.5  # and the last


def test_now_and_next_wrap_whole_and_the_newest_check_line_is_not_repeated():
    p = build()
    nxt = "type 49, then press the equals button, then read the display and compare it with the expected 1,813"
    feed(p, e.TaskStart(request="work out 37 times 49"),
         e.Thought(text="Calculator shows 37 ×.", now="Calculator shows 37 ×.", next="enter 49"),
         e.Thought(text="Calculator shows 37 × 4.", now="Calculator shows 37 × 4.", next=nxt))
    shown = texts(p.dynamic)
    assert nxt in shown and "┊ Calculator shows 37 ×." in shown
    assert "┊ Calculator shows 37 × 4." not in shown and "Calculator shows 37 × 4." in shown  # once, as "Now"
    label_ = next(v for v in frames(p.dynamic, AppKit.NSTextField) if str(v.stringValue()) == nxt)
    need = label_.cell().cellSizeForBounds_(((0, 0), (label_.frame().size.width, 10000))).height
    assert label_.maximumNumberOfLines() == 0 and label_.frame().size.height + 0.5 >= need  # no "…"


def test_his_words_during_a_task_are_bubbles_on_the_right():
    from wingman.live.popover import SCROLLER_W

    p = build()
    feed(p, e.TaskStart(request="play the reaction test"),
         e.User(text="wait for it to turn green first", spoken=True, as_="correction"))
    bubble = next(v for v in frames(p.dynamic, AppKit.NSTextField)
                  if str(v.stringValue()) == "💬 wait for it to turn green first")
    box = bubble.superview()
    doc_w = box.superview().frame().size.width
    assert box.frame().origin.x + box.frame().size.width == doc_w - SCROLLER_W > box.frame().origin.x > 0


def test_a_done_ending_is_plain_words_and_opens_to_what_the_check_saw():
    p = build()
    feed(p, e.TaskStart(request="work out 37 times 49"),
         e.Thought(text="Calculator shows 1,813 for 37×49.", now="Calculator shows 1,813 for 37×49.", complete=True),
         e.TaskEnd(outcome="done", result='StaticText label="Input" value="1,813"'))
    shown = " ".join(texts(p.dynamic))
    assert "✓ Done: Calculator shows 1,813 for 37×49." in shown and "▸ Show what the check saw" in shown
    assert 'label="Input"' not in shown
    p._toggle(id(p.face.card.ending))
    assert 'StaticText label="Input" value="1,813"' in texts(p.dynamic)


def test_the_cost_line_and_the_cap_line_render_on_the_card():
    line = ("⏸  Paused: hosted models reached today's cap ($10.00: $10.02 spent today). Wait until midnight, raise "
            "the cap in Settings ▸ Behaviour, or carry on with a local model and say resume.")
    p = build()
    feed(p, e.Model(role="reactive model", name="gpt-4.1-mini", where="cloud"), e.TaskStart(request="keep playing"),
         e.Budget(hour=1.2, day=10.02, per_hour=0.3, hourly_cap=5, soft_target=0.5, daily_cap=10, state="paused",
                  cap="daily", line=line, task_cost=1.02))
    shown = texts(p.dynamic)
    assert "$1.02 this task · $10.02 of $10.00 today" in shown
    assert line.replace("⏸  ", "") in shown
    assert not p.window.isVisible()
    p = build()
    feed(p, e.Model(role="text brain", name="qwen4", where="local"), e.TaskStart(request="open calculator"),
         e.Budget(hour=0, day=1.0, per_hour=0, hourly_cap=5, soft_target=0.5, daily_cap=10, state="ok"))
    assert not any("this task" in t for t in texts(p.dynamic))  # a local-only task: no cost line


def test_float_the_panel_fills_the_screen_and_keeps_that_place():
    p = build()
    placed = []
    p.on_place = lambda detached, frame: placed.append((detached, frame))
    p.detachClicked_(None)
    vis = (p.window.screen() or AppKit.NSScreen.mainScreen()).visibleFrame()
    f = p.window.frame()
    assert p.detached and (f.size.width, f.size.height) == (vis.size.width, vis.size.height)
    assert placed[-1] == (True, [vis.origin.x, vis.origin.y, vis.size.width, vis.size.height])
