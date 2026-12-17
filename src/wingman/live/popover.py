"""The menu-bar interface (ui = "popover", the default): a menu-bar item whose panel holds the ask box, the mode
switch, the task in progress as a step timeline, and the last few tasks. Its layout and interaction follow
Freefall's popover (MIT, github.com/walidboulanouar/freefall, PopoverView.swift); the marker, colours and words are Wingman's own.

    ◆ Wingman                         ● Working  ⚙
    ╭────────────────────────────────────────────╮
    │ (🎙) Ask Wingman to do something   Right ⌥ │      typing here never takes focus from the app it works in
    ╰────────────────────────────────────────────╯
    [ Dry-run | Background | Drive ]
    May borrow your cursor when needed. Move it to take over.
    ──────────────────────────────────────────────
    Now
    ╭ Search for Jev                 0:08 [■ Stop] ╮
    │ ✓ Typed "search for Jev"                     │
    │ ✓ Clicked "Search field"              1.1 s  │
    │ ◌ Thinking                            1.2 s  │      live timers while a model call runs
    │ ○ Press Search                               │      the brain's stated next step
    ╰──────────────────────────────────────────────╯      (asking first: the question, [Deny] [Allow ↩])
    ──────────────────────────────────────────────
    Recent
    ✓ Open notes                         4.0 s  2 m   click: its timeline

The panel is a non-activating NSPanel, like the pill: clicking or typing in it never activates Wingman, so the app
you were in stays in front. What it shows comes from timeline.Timeline (no AppKit there); this file only draws it.
Methods without a leading underscore are safe to call from any thread.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

import objc
from AppKit import (NSApplication, NSAppearance, NSBackingStoreBuffered, NSColor, NSEvent, NSImage,
                    NSImageSymbolConfiguration, NSMakeRect, NSObject, NSScreen, NSScrollView, NSStatusBar,
                    NSTextField, NSTextView, NSTimer, NSVariableStatusItemLength)
from PyObjCTools import AppHelper

from wingman.live import drawing as d
from wingman.live.drawing import BOLD, MEDIUM, SEMIBOLD, Flipped, Tap, canvas, font, label
from wingman.live.panel import KeyablePanel, SettingsMenu
from wingman.live.timeline import (ACTIVE, DONE, FAILED, MODES, UPCOMING, WAITING, Recent, Timeline, ago, duration,
                                   replay)

W = 360
PAD = 14
ROW_H = 24
MAX_ROWS = 9              # timeline rows shown before it scrolls (the newest stays in view)
RECENT_ROW_H = 26
MAX_RECENT_ROWS = 8       # rows of an expanded Recent task
TRANSCRIPT_H = 150
CARD_KEEP_S = 90.0
DETAIL_LINES = 12         # lines of a model's thinking shown when its row is opened (all of it is in run.jsonl)        # a finished task stays on the card this long (it is in Recent as well)


def symbol_image(name: str, size: float, colour, weight: float = 0.0):
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if img is None:
        return None
    config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, weight)
    config = config.configurationByApplyingConfiguration_(
        NSImageSymbolConfiguration.configurationWithPaletteColors_([colour]))
    return img.imageWithSymbolConfiguration_(config)


def draw_symbol(name: str, size: float, colour, bounds, weight: float = 0.0):
    img = symbol_image(name, size, colour, weight)
    if img is None:
        return
    s = img.size()
    x = (bounds.size.width - s.width) / 2
    y = (bounds.size.height - s.height) / 2
    img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
        NSMakeRect(x, y, s.width, s.height), NSMakeRect(0, 0, 0, 0), 2, 1.0, True, None)


def menu_bar_image():
    """The menu-bar item: the marker's outline, as a template image (macOS tints it)."""
    img = NSImage.alloc().initWithSize_((18, 18))
    img.lockFocus()
    path = d.diamond(9, 9, 13.5)
    path.setLineWidth_(1.6)
    NSColor.blackColor().set()
    path.stroke()
    d.circle(9, 9, 2.2).fill()
    img.unlockFocus()
    img.setTemplate_(True)
    return img


class Popover(NSObject):
    # ------------------------------------------------------------------ construction (main thread)

    def initWithModels_current_askMode_talkLabel_showTranscript_(self, models, current, ask_mode, talk_label,
                                                                   show_transcript):
        self = objc.super(Popover, self).init()
        if self is None:
            return None
        noop = lambda *a: None  # noqa: E731
        self.on_submit: Callable[[str], None] = noop
        self.on_stop: Callable[[], None] = noop
        self.on_resume: Callable[[], None] = noop
        self.on_model: Callable[[str], None] = noop
        self.on_ask_mode: Callable[[str], None] = noop
        self.on_mode: Callable[[str], None] = noop
        self.on_talk_press: Callable[[], None] = noop
        self.on_talk_release: Callable[[], None] = noop
        self.on_talk_key_preset: Callable[[str], None] = noop
        self.on_record_talk_key: Callable[[], None] = noop
        self.on_transcript_toggled: Callable[[bool], None] = noop
        self.on_speak_toggled: Callable[[bool], None] = noop
        self.on_marker_toggled: Callable[[bool], None] = noop
        self.on_ui_choice: Callable[[str], None] = noop
        self.on_quit: Callable[[], None] = noop
        self._models, self._current_model, self._ask_mode = models, current, ask_mode
        self._talk_label = talk_label
        self._show_transcript = show_transcript
        self._speak_replies = False
        self._show_marker = True
        self._ui = "popover"
        self._mode = "drive"
        self._mode_locked = False  # started with --dry-run: the switch shows it and does not change it
        self.menu = SettingsMenu.alloc().initWithOwner_(self)
        self.tl = Timeline()
        self.dark: bool | None = None  # None: follow the system's appearance
        self.clock: Callable[[], float] = time.time
        self.phase = 0.0  # drives the pulsing glyph (offscreen renders set it)
        self._expanded: Recent | None = None
        self._open_rows: set = set()  # rows opened to show the model's thinking
        self._confirm_event: threading.Event | None = None
        self._confirm_answer = False
        self._recording_key = False
        self._is_key = False
        self._live = False
        self._rendered = (-1, None, None)
        self._live_labels: list = []
        self._frame_cg = None
        self.marker = None
        self.window = None
        return self

    @objc.python_method
    def build(self, live: bool = True, runs: Path | None = None) -> None:
        """Make the views. live: also the menu-bar item, the capture anchor, the marker and the timers (never in an
        offscreen render)."""
        self._live = live
        self.window = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, 400), 0 | (1 << 7), NSBackingStoreBuffered, False)  # borderless | non-activating
        self.window.setLevel_(25)  # NSStatusWindowLevel
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(NSColor.clearColor())
        self.window.setHasShadow_(True)
        self.window.setHidesOnDeactivate_(False)
        self.window.setCollectionBehavior_((1 << 0) | (1 << 8))
        self.window.setSharingType_(0)  # NSWindowSharingNone: never in a screen capture
        self.window.allows_key = True
        self.window.setDelegate_(self)
        self.root = canvas(NSMakeRect(0, 0, W, 400), self._paint_root)
        self.window.setContentView_(self.root)
        self._build_fixed()
        self.dynamic = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, W, 10))
        self.root.addSubview_(self.dynamic)
        self._build_transcript()
        if runs is not None:
            self.tl.load_recent(runs)
        self.render()
        if not live:
            return
        # Screen captures leave out everything from this window up (ScreenStream.exclude_window_id): an invisible
        # window at the panel's level, ordered in first, so the panel and the marker (higher) are always above it.
        self.anchor = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 1, 1), 0 | (1 << 7), NSBackingStoreBuffered, False)
        self.anchor.setLevel_(25)
        self.anchor.setOpaque_(False)
        self.anchor.setBackgroundColor_(NSColor.clearColor())
        self.anchor.setIgnoresMouseEvents_(True)
        self.anchor.setHasShadow_(False)
        self.anchor.setCollectionBehavior_((1 << 0) | (1 << 8))
        self.anchor.orderFrontRegardless()
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        button = self.status_item.button()
        button.setImage_(menu_bar_image())
        button.setTarget_(self)
        button.setAction_("toggle:")
        from wingman.live.marker import MarkerOverlay

        self.marker = MarkerOverlay.alloc().initWithTimeline_(self.tl)
        self.marker.on_stop = lambda: self.on_stop()
        self.marker.set_enabled(self._show_marker)
        NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(1 << 1, self._outside_click)  # left mouse down
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.25, self, "tick:", None, True)

    @objc.python_method
    def _palette(self):
        dark = self.dark
        if dark is None:
            app = NSApplication.sharedApplication()
            name = app.effectiveAppearance().bestMatchFromAppearancesWithNames_(["NSAppearanceNameAqua",
                                                                                 "NSAppearanceNameDarkAqua"])
            dark = str(name) == "NSAppearanceNameDarkAqua"
        return d.palette(dark)

    @objc.python_method
    def _paint_root(self, view, b):
        p = self._palette()
        d.fill_rounded(b, 12, p.surface, p.hairline_strong, 0.5)

    # ------------------------------------------------------------------ the fixed part: header, ask box, modes

    @objc.python_method
    def _build_fixed(self):
        r = self.root
        self.mark = canvas(NSMakeRect(PAD, 14, 18, 18), self._paint_mark)
        self.title = NSTextField.labelWithString_("")
        self.title.setFrame_(NSMakeRect(PAD + 24, 13, 120, 20))
        self.state_dot = canvas(NSMakeRect(0, 20, 7, 7), self._paint_state_dot)
        self.state_label = NSTextField.labelWithString_("")
        self.gear = canvas(NSMakeRect(W - PAD - 24, 11, 24, 24), self._paint_gear, Tap)
        self.gear.on_click = lambda: self.menu.popUp(self.gear)
        self.askbox = canvas(NSMakeRect(PAD, 46, W - 2 * PAD, 40), self._paint_askbox)
        self.mic = canvas(NSMakeRect(PAD + 6, 52, 28, 28), self._paint_mic, Tap)
        self.mic.on_press = lambda: self.on_talk_press()
        self.mic.on_release = lambda: self.on_talk_release()
        self.input = NSTextField.alloc().initWithFrame_(NSMakeRect(PAD + 42, 56, 200, 20))
        self.input.setBordered_(False)
        self.input.setBezeled_(False)
        self.input.setDrawsBackground_(False)
        self.input.setFocusRingType_(1)
        self.input.setFont_(font(14))
        self.input.setTarget_(self)
        self.input.setAction_("submitted:")
        self.input.setDelegate_(self)
        self.input.cell().setUsesSingleLineMode_(True)
        self.input.cell().setLineBreakMode_(4)
        self.keycap = canvas(NSMakeRect(0, 56, 60, 22), self._paint_keycap)
        self.segments = []
        for i, (mode, title, _) in enumerate(MODES):
            seg = canvas(NSMakeRect(0, 96, 10, 28), lambda v, b, m=mode, t=title: self._paint_segment(v, b, m, t),
                         Tap)
            seg.on_click = lambda m=mode: self._pick_mode(m)
            self.segments.append(seg)
        self.mode_track = canvas(NSMakeRect(PAD, 96, W - 2 * PAD, 28), self._paint_track)
        self.mode_note = NSTextField.labelWithString_("")
        self.mode_note.setFrame_(NSMakeRect(PAD - 2, 131, W - 2 * PAD + 4, 17))
        for v in (self.mark, self.title, self.state_dot, self.state_label, self.gear, self.askbox, self.mic,
                  self.input, self.keycap, self.mode_track, *self.segments, self.mode_note):
            r.addSubview_(v)
        track_w = W - 2 * PAD - 4
        for i, seg in enumerate(self.segments):
            seg.setFrame_(NSMakeRect(PAD + 2 + i * track_w / 3, 98, track_w / 3, 24))

    @objc.python_method
    def _style_fixed(self, p, state, word):
        self.title.setAttributedStringValue_(d.styled([("Wingman", font(14.5, BOLD), p.ink)]))
        f = font(12.5, MEDIUM)
        w = d.text_width(word, f) + 10  # the field's own inset
        right = W - PAD - 24 - 4
        self.state_label.setFrame_(NSMakeRect(right - w, 15, w, 17))
        self.state_label.setAttributedStringValue_(d.styled([(word, f, p.ink2)], align=2))
        self.state_dot.setFrame_(NSMakeRect(right - w - 6, 20.5, 7, 7))
        hint = self._talk_label if not self._recording_key else "press a key…"
        kw = d.text_width(hint, font(11.5, 0, mono=True)) + 14
        self.keycap.setFrame_(NSMakeRect(W - PAD - 8 - kw, 55, kw, 22))
        self.input.setFrame_(NSMakeRect(PAD + 44, 56, W - 2 * PAD - 44 - kw - 16, 20))
        self.input.setTextColor_(d.ns(p.ink))
        placeholder = "Waiting for your OK…" if self.tl.confirm else "Ask Wingman to do something"
        self.input.setPlaceholderAttributedString_(d.styled([(placeholder, font(14), p.ink3)]))
        note = next(n for m, _, n in MODES if m == self._mode)
        if self._mode_locked:
            note = "Started with --dry-run: nothing is carried out."
        self.mode_note.setAttributedStringValue_(d.styled([(note, font(12), p.ink2)]))
        for v in (self.mark, self.state_dot, self.gear, self.askbox, self.mic, self.keycap, self.mode_track,
                  *self.segments):
            v.setNeedsDisplay_(True)

    @objc.python_method
    def _paint_mark(self, view, b):
        p = self._palette()
        d.draw_mark(9, 9, 17, p.accent, outline=None)

    @objc.python_method
    def _paint_state_dot(self, view, b):
        p = self._palette()
        d.ns(d.state_colour(p, self.tl.header(self.clock())[0])).set()
        d.circle(3.5, 3.5, 3.5).fill()

    @objc.python_method
    def _paint_gear(self, view, b):
        draw_symbol("gearshape", 14, d.ns(self._palette().ink2), b)

    @objc.python_method
    def _paint_askbox(self, view, b):
        p = self._palette()
        d.fill_rounded(b, 10, p.sunken, p.hairline, 0.5)

    @objc.python_method
    def _paint_mic(self, view, b):
        p = self._palette()
        listening = self.tl.header(self.clock())[0] == "listening"
        ring = d.circle(14, 14, 13.4)
        if listening:
            d.ns(p.cutaway).set()
            ring.fill()
        else:
            ring.setLineWidth_(1.2)
            d.ns(p.accent).set()
            ring.stroke()
        draw_symbol("mic.fill", 12, d.ns((1, 1, 1, 1) if listening else p.accent), b, 0.3)

    @objc.python_method
    def _paint_keycap(self, view, b):
        p = self._palette()
        d.fill_rounded(b, 5, p.raised, p.hairline_strong, 0.5)
        hint = self._talk_label if not self._recording_key else "press a key…"
        s = d.styled([(hint, font(11.5, 0, mono=True), p.ink2)], align=1)
        s.drawInRect_(NSMakeRect(0, 3.5, b.size.width, 16))

    @objc.python_method
    def _paint_track(self, view, b):
        d.fill_rounded(b, 9, self._palette().sunken)

    @objc.python_method
    def _paint_segment(self, view, b, mode, title):
        p = self._palette()
        on = mode == self._mode
        if on:
            shadow = d.with_alpha((0, 0, 0, 1), 0.35 if p.dark else 0.08)
            d.fill_rounded(NSMakeRect(0, 1, b.size.width, b.size.height - 0.5), 7, shadow)
            d.fill_rounded(NSMakeRect(0, 0, b.size.width, b.size.height - 1), 7, p.raised)
        disabled = self._mode_locked and not on
        colour = p.ink3 if disabled else (p.ink if on else p.ink2)
        s = d.styled([(title, font(12.5, SEMIBOLD if on else 0), colour)], align=1)
        s.drawInRect_(NSMakeRect(0, 4, b.size.width, 17))

    # ------------------------------------------------------------------ the dynamic part: the card and Recent

    @objc.python_method
    def render(self, force: bool = False) -> None:
        """Redraw. The card and Recent are rebuilt only when the timeline changed; timers update in place."""
        now = self.clock()
        p = self._palette()
        state, word = self.tl.header(now)
        self._style_fixed(p, state, word)
        key = (self.tl.version, id(self._expanded), frozenset(self._open_rows), (p.dark, self._show_transcript, self._mode, state,
                                                     self._card_shown(now) is not None))
        if force or key != self._rendered:
            self._rendered = key
            self._rebuild(p, now)
        else:
            self._update_live(now)

    @objc.python_method
    def _card_shown(self, now):
        card = self.tl.card
        if card is None:
            return None
        if card.running or (card.ended is not None and now - card.ended <= CARD_KEEP_S):
            return card
        return None

    @objc.python_method
    def _rebuild(self, p, now):
        for v in list(self.dynamic.subviews()):
            v.removeFromSuperview()
        self._live_labels = []
        y = 0.0
        top = 160.0
        self.dynamic.addSubview_(canvas(NSMakeRect(0, y, W, 1), lambda v, b: self._hairline(b)))
        y += 12
        card = self._card_shown(now)
        if card is not None or self.tl.confirm is not None:
            caption = "Now" if card is None or card.running else "Last task"
            hidden = len(card.shown_rows()) - MAX_ROWS if card is not None and not self._open_rows else 0
            if hidden > 0:
                caption += f"  ·  {hidden} earlier step{'s' if hidden > 1 else ''} above"
            self.dynamic.addSubview_(label(NSMakeRect(PAD, y, W - 2 * PAD, 16), [(caption, font(11.5, MEDIUM), p.ink3)]))
            y += 22
            y += self._build_card(p, now, card, y) + 14
            self.dynamic.addSubview_(canvas(NSMakeRect(0, y, W, 1), lambda v, b: self._hairline(b)))
            y += 12
        y += self._build_recent(p, now, y)
        y += 6
        if self._show_transcript:
            self.transcript.setFrame_(NSMakeRect(PAD, top + y, W - 2 * PAD, TRANSCRIPT_H))
            self.transcript.setHidden_(False)
            y += TRANSCRIPT_H + 10
        else:
            self.transcript.setHidden_(True)
        self.dynamic.setFrame_(NSMakeRect(0, top, W, y))
        self._resize(top + y)

    @objc.python_method
    def _hairline(self, b):
        d.ns(self._palette().hairline_strong).set()
        d.rounded(0, 0, b.size.width, 0.5, 0).fill()

    @objc.python_method
    def _build_card(self, p, now, card, y0) -> float:
        """The task card at y0; returns its height."""
        x, w = PAD, W - 2 * PAD
        inner_x, inner_w = 10, w - 20
        box = canvas(NSMakeRect(x, y0, w, 10), lambda v, b: d.fill_rounded(b, 12, p.sunken))
        self.dynamic.addSubview_(box)
        y = 10.0
        if card is not None:
            right = inner_x + inner_w
            if card.running:
                stop_w = d.text_width("Stop", font(12.5, SEMIBOLD)) + 30
                stop = canvas(NSMakeRect(right - stop_w, y, stop_w, 24),
                              lambda v, b: self._paint_stop(v, b), Tap)
                stop.on_click = lambda: self.on_stop()
                box.addSubview_(stop)
                right -= stop_w + 8
                if self.tl.header(now)[0] == "paused":
                    res_w = d.text_width("Resume", font(12.5, SEMIBOLD)) + 30
                    resume = canvas(NSMakeRect(right - res_w, y, res_w, 24), self._paint_resume, Tap)
                    resume.on_click = lambda: self.on_resume()
                    box.addSubview_(resume)
                    right -= res_w + 8
            else:
                text, colour = {"done": ("Done", p.landed), "dry_run": ("Dry run", p.accent),
                                "waiting": ("Waiting", p.hold), "stopped": ("Stopped", p.ink2)}.get(
                    card.outcome, ("Not done", p.cutaway))
                tw = d.text_width(text, font(12, SEMIBOLD)) + 18
                chip = canvas(NSMakeRect(right - tw, y + 2, tw, 20),
                              lambda v, b, c=colour, t=text: self._paint_chip(v, b, c, t))
                box.addSubview_(chip)
                right -= tw + 8
            clock = card.clock(now)
            cw = d.text_width("00:00", font(13, 0, mono=True))
            self._clock_label = label(NSMakeRect(right - cw, y + 3, cw, 18), [(clock, font(13, 0, mono=True), p.ink2)],
                                      align=2)
            box.addSubview_(self._clock_label)
            self._live_labels.append(("clock", self._clock_label, card))
            box.addSubview_(label(NSMakeRect(inner_x, y + 2, right - cw - 8 - inner_x, 20),
                                  [(card.title, font(14, BOLD), p.ink)]))
            y += 28
            if card.where:
                box.addSubview_(label(NSMakeRect(inner_x, y - 2, inner_w, 15), [(card.where, font(11.5), p.ink3)]))
                y += 16
            y += 4
            rows = card.shown_rows()
            if rows:
                total = self._rows_height(rows, inner_w)
                opened = sum(self._detail_height(r, inner_w) for r in rows)  # an opened thought adds its own room
                view_h = min(total, MAX_ROWS * ROW_H + opened)
                scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(inner_x, y, inner_w, view_h))
                scroll.setDrawsBackground_(False)
                scroll.setBorderType_(0)
                scroll.setHasVerticalScroller_(False)  # it scrolls; the caption says how many rows are above
                scroll.setAutohidesScrollers_(True)
                scroll.setScrollerStyle_(1)  # overlay
                doc_w = inner_w
                doc = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, doc_w, total))
                self._build_rows(p, now, doc, rows, doc_w)
                scroll.setDocumentView_(doc)
                box.addSubview_(scroll)
                if total > view_h:  # the newest row stays in view
                    doc.scrollPoint_((0, total - view_h))
                y += view_h
        if self.tl.confirm is not None:
            y += 6 if card is not None else 0
            y += self._build_confirm(p, box, inner_x, y, inner_w)
        y += 10
        box.setFrame_(NSMakeRect(x, y0, w, y))
        return y

    @objc.python_method
    def _rows_height(self, rows, width) -> float:
        return sum(ROW_H + self._detail_height(r, width) for r in rows)

    @objc.python_method
    def _detail_height(self, row, width) -> float:
        if not row.detail or id(row) not in self._open_rows:
            return 0.0
        return d.text_height([(row.detail, font(11.5), (0, 0, 0, 1))], width - 24, DETAIL_LINES) + 6

    @objc.python_method
    def _build_rows(self, p, now, doc, rows, width) -> float:
        """The rows into `doc` (flipped), one ROW_H each, plus the thinking of the rows that are open; returns the
        height. A row whose model call left its thinking has a ▸ and opens on a click."""
        tops, y = [], 0.0
        for row in rows:
            tops.append(y)
            y += ROW_H + self._detail_height(row, width)
        if len(rows) > 1:
            doc.addSubview_(canvas(NSMakeRect(7.5, ROW_H / 2, 1, tops[-1]),
                                   lambda v, b: (d.ns(p.hairline_strong).set(), d.rounded(0, 0, 1, b.size.height,
                                                                                         0).fill())))
        for row, top in zip(rows, tops):
            glyph = canvas(NSMakeRect(0, top + 4, 16, 16), lambda v, b, s=row.state: self._paint_glyph(v, b, s))
            doc.addSubview_(glyph)
            right = row.right(now)
            emphasis = row.state in (ACTIVE, WAITING)
            reason = row.kind == "reason"
            colour = p.ink3 if row.state == UPCOMING else (p.ink2 if reason else p.ink)
            right_colour = p.hold if row.state == WAITING else (p.accent if row.state == ACTIVE else p.ink3)
            rw = 58
            opener = ""
            if row.detail:
                opener = "▾ " if id(row) in self._open_rows else "▸ "
            parts = [(opener + row.text, font(12.5 if reason else 13, SEMIBOLD if emphasis else 0), colour)]
            if row.note:
                parts.append(("   " + row.note, font(12), p.hold if row.warn else p.ink3))
            text_label = label(NSMakeRect(24, top + 3.5, width - 24 - rw - 4, 18), parts)
            text_label.setToolTip_(row.text + (f" — {row.note}" if row.note else ""))
            doc.addSubview_(text_label)
            if row.detail:
                tap = canvas(NSMakeRect(24, top, width - 24 - rw - 4, ROW_H), lambda v, b: None, Tap)
                tap.on_click = lambda r=row: self._toggle_row(r)
                doc.addSubview_(tap)
                if id(row) in self._open_rows:
                    h = self._detail_height(row, width) - 6
                    doc.addSubview_(label(NSMakeRect(24, top + ROW_H, width - 24, h),
                                          [(row.detail, font(11.5), p.ink2)], lines=DETAIL_LINES))
            r_label = label(NSMakeRect(width - rw, top + 4, rw, 17), [(right, font(12, 0, mono=True), right_colour)],
                            align=2)
            doc.addSubview_(r_label)
            if row.live and row.state in (ACTIVE, WAITING):
                self._live_labels.append(("row", r_label, row))
            if row.state == ACTIVE:
                self._live_labels.append(("glyph", glyph, row))
        return y

    @objc.python_method
    def _toggle_row(self, row):
        self._open_rows ^= {id(row)}
        self.render(force=True)

    @objc.python_method
    def _build_confirm(self, p, box, x, y0, w) -> float:
        question, reason = self.tl.confirm
        qparts = [(question, font(13, SEMIBOLD), p.ink)]
        qh = d.text_height(qparts, w - 20, 2)
        h = 10 + qh + (17 if reason else 0) + 8 + 28 + 10
        panel = canvas(NSMakeRect(x, y0, w, h),
                       lambda v, b: d.fill_rounded(b, 9, d.with_alpha(p.hold, 0.10), d.with_alpha(p.hold, 0.55), 1))
        box.addSubview_(panel)
        panel.addSubview_(label(NSMakeRect(10, 10, w - 20, qh), qparts, lines=2))
        y = 10 + qh
        if reason:
            panel.addSubview_(label(NSMakeRect(10, y, w - 20, 16), [(f"Asking first: {reason}", font(12), p.ink2)]))
            y += 17
        y += 8
        allow_w, deny_w = 84, 70
        allow = canvas(NSMakeRect(w - 10 - allow_w, y, allow_w, 28),
                       lambda v, b: self._paint_button(v, b, "Allow  ↩", True), Tap)
        deny = canvas(NSMakeRect(w - 10 - allow_w - 8 - deny_w, y, deny_w, 28),
                      lambda v, b: self._paint_button(v, b, "Deny", False), Tap)
        allow.on_click = lambda: self._answer(True)
        deny.on_click = lambda: self._answer(False)
        panel.addSubview_(allow)
        panel.addSubview_(deny)
        return h

    @objc.python_method
    def _build_recent(self, p, now, y0) -> float:
        y = y0
        self.dynamic.addSubview_(label(NSMakeRect(PAD, y, 200, 16), [("Recent", font(11.5, MEDIUM), p.ink3)]))
        y += 22
        if not self.tl.recent:
            self.dynamic.addSubview_(label(NSMakeRect(PAD, y + 4, W - 2 * PAD, 18),
                                           [("Nothing yet. Ask for something above.", font(12.5), p.ink2)]))
            return y + RECENT_ROW_H - y0
        for item in self.tl.recent:
            row = canvas(NSMakeRect(PAD - 6, y, W - 2 * PAD + 12, RECENT_ROW_H),
                         lambda v, b, it=item: self._paint_recent_bg(v, b, it), Tap)
            row.on_click = lambda it=item: self._toggle_recent(it)
            self.dynamic.addSubview_(row)
            glyph_state = DONE if item.ok else (WAITING if item.outcome == "waiting" else FAILED)
            row.addSubview_(canvas(NSMakeRect(6, 5, 16, 16), lambda v, b, s=glyph_state: self._paint_glyph(v, b, s)))
            when = ago(item.ended, now)
            aw = 40
            dw = 54
            rw = W - 2 * PAD + 12
            row.addSubview_(label(NSMakeRect(rw - 6 - aw, 5, aw, 16), [(when, font(11.5), p.ink3)], align=2))
            row.addSubview_(label(NSMakeRect(rw - 6 - aw - 4 - dw, 5, dw, 16),
                                  [(duration(item.seconds), font(12, 0, mono=True), p.ink3)], align=2))
            row.addSubview_(label(NSMakeRect(30, 4.5, rw - 30 - aw - dw - 20, 18), [(item.title, font(13), p.ink)]))
            y += RECENT_ROW_H
            if item is self._expanded:
                card = item.card or (replay(item.path) if item.path is not None else None)
                item.card = card
                rows = card.rows[-MAX_RECENT_ROWS:] if card is not None else []
                if not rows:
                    self.dynamic.addSubview_(label(NSMakeRect(PAD + 24, y, W - 2 * PAD - 24, 18),
                                                   [("No steps were recorded for this task.", font(12), p.ink3)]))
                    y += 22
                else:
                    total = self._rows_height(rows, W - 2 * PAD - 16)
                    doc = Flipped.alloc().initWithFrame_(NSMakeRect(PAD + 16, y, W - 2 * PAD - 16, total))
                    self._build_rows(p, now, doc, rows, W - 2 * PAD - 16)
                    self.dynamic.addSubview_(doc)
                    y += total + 6
        return y - y0

    @objc.python_method
    def _paint_recent_bg(self, view, b, item):
        if item is self._expanded:
            d.fill_rounded(b, 7, self._palette().sunken)

    @objc.python_method
    def _paint_glyph(self, view, b, state):
        d.draw_glyph(self._palette(), state, 8, 8, self.phase)

    @objc.python_method
    def _paint_stop(self, view, b):
        p = self._palette()
        d.fill_rounded(b, b.size.height / 2, p.raised if p.dark else p.surface, p.hairline_strong, 0.5)
        d.fill_rounded(NSMakeRect(10, 8.5, 7, 7), 1.5, p.cutaway)
        d.styled([("Stop", font(12.5, SEMIBOLD), p.ink)]).drawInRect_(NSMakeRect(22, 4, b.size.width - 22, 17))

    @objc.python_method
    def _paint_resume(self, view, b):
        p = self._palette()
        d.fill_rounded(b, b.size.height / 2, d.with_alpha(p.hold, 0.18), d.with_alpha(p.hold, 0.6), 0.5)
        path = d.NSBezierPath.bezierPath()
        path.moveToPoint_((10, 7.5))
        path.lineToPoint_((17, 12))
        path.lineToPoint_((10, 16.5))
        path.closePath()
        d.ns(p.hold).set()
        path.fill()
        d.styled([("Resume", font(12.5, SEMIBOLD), p.ink)]).drawInRect_(NSMakeRect(22, 4, b.size.width - 22, 17))

    @objc.python_method
    def _paint_chip(self, view, b, colour, text):
        d.fill_rounded(b, b.size.height / 2, d.with_alpha(colour, 0.16))
        d.styled([(text, font(12, SEMIBOLD), colour)], align=1).drawInRect_(NSMakeRect(0, 2.5, b.size.width, 16))

    @objc.python_method
    def _paint_button(self, view, b, text, primary):
        p = self._palette()
        if primary:
            d.fill_rounded(b, 7, p.accent)
            colour = (1, 1, 1, 1)
        else:
            d.fill_rounded(b, 7, p.raised if p.dark else p.surface, p.hairline_strong, 0.5)
            colour = p.ink
        d.styled([(text, font(12.5, SEMIBOLD), colour)], align=1).drawInRect_(NSMakeRect(0, 5.5, b.size.width, 17))

    @objc.python_method
    def _update_live(self, now):
        for kind, view, obj in self._live_labels:
            p = self._palette()
            if kind == "clock":
                view.setAttributedStringValue_(d.styled([(obj.clock(now), font(13, 0, mono=True), p.ink2)], align=2))
            elif kind == "row":
                colour = p.hold if obj.state == WAITING else p.accent
                view.setAttributedStringValue_(d.styled([(obj.right(now), font(12, 0, mono=True), colour)], align=2))
            else:
                view.setNeedsDisplay_(True)

    # ------------------------------------------------------------------ transcript (optional)

    @objc.python_method
    def _build_transcript(self):
        self.transcript = NSScrollView.alloc().initWithFrame_(NSMakeRect(PAD, 0, W - 2 * PAD, TRANSCRIPT_H))
        self.transcript.setHasVerticalScroller_(True)
        self.transcript.setDrawsBackground_(False)
        self.transcript.setBorderType_(0)
        self.text = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, W - 2 * PAD, TRANSCRIPT_H))
        self.text.setEditable_(False)
        self.text.setDrawsBackground_(False)
        self.text.setAutoresizingMask_(2)
        self.transcript.setDocumentView_(self.text)
        self.transcript.setHidden_(True)
        self.root.addSubview_(self.transcript)

    @objc.python_method
    def _append_transcript(self, line):
        p = self._palette()
        storage = self.text.textStorage()
        storage.appendAttributedString_(d.styled([(line + "\n", font(11.5), p.ink2)], truncate=False))
        self.text.scrollRangeToVisible_((storage.length(), 0))

    # ------------------------------------------------------------------ window placement

    @objc.python_method
    def _resize(self, height):
        screen = NSScreen.mainScreen().visibleFrame() if self._live else None
        if screen is not None:
            height = min(height, screen.size.height - 20)
        frame = self.window.frame()
        top = frame.origin.y + frame.size.height
        self.window.setFrame_display_(NSMakeRect(frame.origin.x, top - height, W, height), True)
        self.root.setFrame_(NSMakeRect(0, 0, W, height))
        self._remember_frame()

    @objc.python_method
    def _place_under_status_item(self):
        button = self.status_item.button()
        bw = button.window().frame()
        screen = NSScreen.mainScreen().visibleFrame()
        x = bw.origin.x + bw.size.width / 2 - W / 2
        x = max(screen.origin.x + 8, min(x, screen.origin.x + screen.size.width - W - 8))
        h = self.window.frame().size.height
        top = bw.origin.y - 6
        self.window.setFrame_display_(NSMakeRect(x, top - h, W, h), True)
        self._remember_frame()

    @objc.python_method
    def _remember_frame(self):
        if not self._live or self.window is None or not self.window.isVisible():
            self._frame_cg = None
            return
        main_h = NSScreen.screens()[0].frame().size.height
        f = self.window.frame()
        self._frame_cg = (f.origin.x, main_h - (f.origin.y + f.size.height), f.size.width, f.size.height)

    @objc.python_method
    def _open(self):
        self.render(force=True)
        self._place_under_status_item()
        self.window.makeKeyAndOrderFront_(None)  # key without activating Wingman: the app you are in stays in front
        self.window.makeFirstResponder_(self.input)
        self._remember_frame()

    @objc.python_method
    def _close(self):
        self.window.orderOut_(None)
        self._frame_cg = None

    def toggle_(self, sender):
        if self.window.isVisible():
            self._close()
        else:
            self._open()

    @objc.python_method
    def _outside_click(self, event):
        """A click in another app closes the panel, unless a task is running or it is asking you something."""
        if self.window.isVisible() and self.tl.confirm is None and not (self.tl.card and self.tl.card.running):
            self._close()

    # ------------------------------------------------------------------ actions (main thread)

    def submitted_(self, sender):
        text = str(self.input.stringValue()).strip()
        if not text and self._confirm_event is not None:  # Return answers the question: Allow
            self._answer(True)
        elif text:
            self.input.setStringValue_("")
            self.on_submit(text)

    def control_textView_doCommandBySelector_(self, control, view, selector):
        if selector == "cancelOperation:":  # Esc
            self._close()
            return True
        return False

    @objc.python_method
    def _pick_mode(self, mode):
        if self._mode_locked or mode == self._mode:
            return
        self.on_mode(mode)

    @objc.python_method
    def _toggle_recent(self, item):
        self._expanded = None if self._expanded is item else item
        self.render(force=True)

    @objc.python_method
    def _answer(self, ok):
        if self._confirm_event is not None:
            self._confirm_answer = ok
            self._confirm_event.set()

    @objc.python_method
    def begin_record_talk_key(self):
        self._recording_key = True
        self.render(force=True)

    @objc.python_method
    def toggle_transcript(self):
        self._show_transcript = not self._show_transcript
        self.on_transcript_toggled(self._show_transcript)
        self.render(force=True)

    def tick_(self, timer):
        self.phase = time.monotonic()
        if self.window.isVisible() and (self.tl.is_busy() or self._live_labels):
            self.render()
        elif self.tl.is_busy():
            self.tl.header(self.clock())  # lets a finished result fade

    def windowDidBecomeKey_(self, note):
        self._is_key = True

    def windowDidResignKey_(self, note):
        self._is_key = False

    # ------------------------------------------------------------------ thread-safe API (shared with the pill)

    @objc.python_method
    def ui_owns(self, pos=None) -> bool:
        """True if `pos` (CG coordinates) is on the panel or the marker's pill, or (pos None) the panel has keyboard
        focus: your clicks and typing there are not you taking over."""
        if pos is None:
            return self._is_key
        rects = [self._frame_cg, self.marker.pill_rect_cg() if self.marker is not None else None]
        return any(r and r[0] <= pos[0] <= r[0] + r[2] and r[1] <= pos[1] <= r[1] + r[3] for r in rects)

    @objc.python_method
    def capture_anchor(self) -> int:
        return int(self.anchor.windowNumber())

    @objc.python_method
    def append(self, line: str) -> None:
        def apply():
            self.tl.log(line, self.clock())
            if self._show_transcript:
                self._append_transcript(line)
            self.render()
        AppHelper.callAfter(apply)

    @objc.python_method
    def set_status(self, state: str, detail: str = "") -> None:
        def apply():
            self.tl.status(state, detail, self.clock())
            if state == "idle" and self._recording_key:
                self._recording_key = False
            self.render()
        AppHelper.callAfter(apply)

    @objc.python_method
    def event(self, record: dict) -> None:
        def apply():
            self.tl.event(record, self.clock())
            self.render()
        AppHelper.callAfter(apply)

    @objc.python_method
    def set_level(self, level: float) -> None:
        if self.marker is not None:
            self.marker.set_level(level)

    @objc.python_method
    def set_talk_label(self, label_text: str) -> None:
        def apply():
            self._talk_label = label_text
            self._recording_key = False
            self.render(force=True)
        AppHelper.callAfter(apply)

    @objc.python_method
    def set_model(self, name: str) -> None:
        def apply():
            self._current_model = name
        AppHelper.callAfter(apply)

    @objc.python_method
    def set_mode(self, mode: str, locked: bool = False) -> None:
        def apply():
            self._mode, self._mode_locked = mode, locked
            self.render(force=True)
        AppHelper.callAfter(apply)

    @objc.python_method
    def set_marker(self, on: bool) -> None:
        def apply():
            self._show_marker = on
            if self.marker is not None:
                self.marker.set_enabled(on)
        AppHelper.callAfter(apply)

    @objc.python_method
    def set_click_through(self, on: bool) -> None:
        """While Wingman clicks, its clicks pass through the panel and the marker's pill. Blocks until applied."""
        def apply():
            self.window.setIgnoresMouseEvents_(on)
            if self.marker is not None:
                self.marker.set_click_through(on)
        self._on_main(apply)

    @objc.python_method
    def ask_confirm(self, description: str, reason: str, timeout: float = 60.0) -> bool:
        """The card asks with Deny / Allow (the panel opens if it was closed) and waits. No answer within `timeout`
        means Deny."""
        ev = threading.Event()
        self._confirm_event, self._confirm_answer = ev, False

        def show():
            self.tl.ask(description, reason, self.clock())
            self.render(force=True)
            if self._live:
                if not self.window.isVisible():
                    self._open()
                self.window.makeKeyAndOrderFront_(None)  # so Return = Allow

        AppHelper.callAfter(show)
        ev.wait(timeout)
        answer = self._confirm_answer
        self._confirm_event = None
        AppHelper.callAfter(lambda: (self.tl.answered(answer, self.clock()), self.render(force=True)))
        return answer

    @objc.python_method
    def _on_main(self, fn):
        done = threading.Event()

        def run():
            try:
                fn()
            finally:
                done.set()

        AppHelper.callAfter(run)
        done.wait(1.0)


def appearance(dark: bool):
    return NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua" if dark else "NSAppearanceNameAqua")
