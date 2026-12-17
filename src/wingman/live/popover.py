"""The menu-bar interface (ui = "popover", the default): a menu-bar item whose panel holds the ask box and the task
in progress with its live log. Settings live in their own window (settings_window.py): the gear opens it, and so
does the menu-bar item's right-click menu.

    ◆ Wingman                         ● Working  ⚙
    ╭────────────────────────────────────────────╮
    │ (🎙) Ask Wingman to do something   Right ⌥ │      typing here never takes focus from the app it works in
    ╰────────────────────────────────────────────╯
    ╭ Search for Jev                 0:08 [■ Stop] ╮
    │ ✓ Typed “search for Jev”                     │
    │ · the search box is empty                    │      the model's check line, quiet
    │ ✓ Clicked “Search field”              1.1 s  │
    │ ◌ Thinking                            1.2 s  │      live timers while something runs
    │ ○ Press Search                               │      the brain's stated next step
    │                                   Open log ↗ │      agent.log: the full technical detail
    ╰──────────────────────────────────────────────╯      (asking first: the question, [Deny] [Allow ↩])

The panel is a non-activating NSPanel, like the pill: clicking or typing in it never activates Wingman, so the app
you were in stays in front. What it shows comes from timeline.Timeline (no AppKit there); this file only draws it.
Methods without a leading underscore are safe to call from any thread.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

import objc
from AppKit import (NSApplication, NSAppearance, NSBackingStoreBuffered, NSColor, NSEvent, NSImage,
                    NSImageSymbolConfiguration, NSMakeRect, NSMenu, NSMenuItem, NSObject, NSScreen, NSScrollView,
                    NSStatusBar, NSTextField, NSTimer, NSVariableStatusItemLength)
from PyObjCTools import AppHelper

from wingman.live import drawing as d
from wingman.live.drawing import BOLD, MEDIUM, SEMIBOLD, Flipped, Tap, canvas, font, label
from wingman.live.panel import KeyablePanel
from wingman.live.timeline import ACTIVE, UPCOMING, WAITING, Timeline

W = 360
PAD = 14
ROW_H = 24
MAX_ROWS = 10             # log lines shown before it scrolls (the newest stays in view)
CARD_KEEP_S = 120.0       # a finished task stays on the card this long
DETAIL_LINES = 12         # lines of a model's thinking shown when its row is opened (all of it is in run.jsonl)
TOP = 96.0                # where the card starts, under the header and the ask box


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


def reveal(path: str) -> None:
    """Show a file in Finder (never opens or runs it)."""
    if path:
        subprocess.Popen(["open", "-R", path])


class Popover(NSObject):
    # ------------------------------------------------------------------ construction (main thread)

    def initWithTalkLabel_(self, talk_label):
        self = objc.super(Popover, self).init()
        if self is None:
            return None
        noop = lambda *a: None  # noqa: E731
        self.on_submit: Callable[[str], None] = noop
        self.on_stop: Callable[[], None] = noop
        self.on_resume: Callable[[], None] = noop
        self.on_talk_press: Callable[[], None] = noop
        self.on_talk_release: Callable[[], None] = noop
        self.on_settings: Callable[[], None] = noop
        self.on_quit: Callable[[], None] = noop
        self._talk_label = talk_label
        self._show_marker = True
        self._ui = "popover"
        self._mode = "drive"
        self.tl = Timeline()
        self.dark: bool | None = None  # None: follow the system's appearance
        self.clock: Callable[[], float] = time.time
        self.phase = 0.0  # drives the pulsing glyph (offscreen renders set it)
        self._open_rows: set = set()  # rows opened to show the model's thinking
        self._confirm_event: threading.Event | None = None
        self._confirm_answer = False
        self._recording_key = False
        self._is_key = False
        self._live = False
        self._rendered = None
        self._live_labels: list = []
        self._frame_cg = None
        self.marker = None
        self.window = None
        self.anchor = None
        return self

    @objc.python_method
    def build(self, live: bool = True) -> None:
        """Make the views. live: also the menu-bar item, the capture anchor, the marker and the timers (never in an
        offscreen render)."""
        self._live = live
        self.window = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, 200), 0 | (1 << 7), NSBackingStoreBuffered, False)  # borderless | non-activating
        self.window.setLevel_(25)  # NSStatusWindowLevel
        self.window.setOpaque_(False)
        self.window.setBackgroundColor_(NSColor.clearColor())
        self.window.setHasShadow_(True)
        self.window.setHidesOnDeactivate_(False)
        self.window.setCollectionBehavior_((1 << 0) | (1 << 8))
        # Not hidden from screen capture (NSWindowSharingNone made it invisible in your own screenshots); Wingman's
        # captures leave it out through the capture anchor below instead.
        self.window.allows_key = True
        self.window.setDelegate_(self)
        self.root = canvas(NSMakeRect(0, 0, W, 200), self._paint_root)
        self.window.setContentView_(self.root)
        self._build_fixed()
        self.dynamic = Flipped.alloc().initWithFrame_(NSMakeRect(0, TOP, W, 10))
        self.root.addSubview_(self.dynamic)
        self.render()
        if not live:
            return
        # Full-screen captures leave out everything from this window up (screen_stream.OWN_UI_ANCHOR): an invisible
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
        from wingman.live import screen_stream

        screen_stream.OWN_UI_ANCHOR = int(self.anchor.windowNumber())
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        button = self.status_item.button()
        button.setImage_(menu_bar_image())
        button.setTarget_(self)
        button.setAction_("statusClicked:")
        button.sendActionOn_((1 << 2) | (1 << 4))  # left and right mouse up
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

    # ------------------------------------------------------------------ the fixed part: header and ask box

    @objc.python_method
    def _build_fixed(self):
        r = self.root
        self.mark = canvas(NSMakeRect(PAD, 14, 18, 18), self._paint_mark)
        self.title = NSTextField.labelWithString_("")
        self.title.setFrame_(NSMakeRect(PAD + 24, 13, 120, 20))
        self.state_dot = canvas(NSMakeRect(0, 20, 7, 7), self._paint_state_dot)
        self.state_label = NSTextField.labelWithString_("")
        self.gear = canvas(NSMakeRect(W - PAD - 24, 11, 24, 24), self._paint_gear, Tap)
        self.gear.on_click = lambda: self.on_settings()
        self.gear.setToolTip_("Settings")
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
        for v in (self.mark, self.title, self.state_dot, self.state_label, self.gear, self.askbox, self.mic,
                  self.input, self.keycap):
            r.addSubview_(v)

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
        self.keycap.setToolTip_(f"Hold {self._talk_label} to talk")
        self.input.setFrame_(NSMakeRect(PAD + 44, 56, W - 2 * PAD - 44 - kw - 16, 20))
        self.input.setTextColor_(d.ns(p.ink))
        placeholder = "Waiting for your OK…" if self.tl.confirm else "Ask Wingman to do something"
        self.input.setPlaceholderAttributedString_(d.styled([(placeholder, font(14), p.ink3)]))
        for v in (self.mark, self.state_dot, self.gear, self.askbox, self.mic, self.keycap):
            v.setNeedsDisplay_(True)

    @objc.python_method
    def _paint_mark(self, view, b):
        d.draw_mark(9, 9, 17, self._palette().accent, outline=None, shine=False)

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

    # ------------------------------------------------------------------ the dynamic part: the task card

    @objc.python_method
    def render(self, force: bool = False) -> None:
        """Redraw. The card is rebuilt only when the timeline changed; timers update in place."""
        now = self.clock()
        p = self._palette()
        state, word = self.tl.header(now)
        self._style_fixed(p, state, word)
        key = (self.tl.version, frozenset(self._open_rows), p.dark, self._mode, state,
               self._card_shown(now) is not None)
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
        if self._mode == "dry_run":
            self.dynamic.addSubview_(label(NSMakeRect(PAD + 2, y, W - 2 * PAD, 16),
                                           [("Dry run is on: it shows what it would do and does nothing.",
                                             font(12), p.accent)]))
            y += 22
        card = self._card_shown(now)
        if card is not None or self.tl.confirm is not None:
            y += self._build_card(p, now, card, y)
        elif not y:
            self.dynamic.addSubview_(label(NSMakeRect(PAD + 2, y, W - 2 * PAD, 16),
                                           [(f"Type above, or hold {self._talk_label} and say what to do.",
                                             font(12), p.ink3)]))
            y += 20
        y += PAD - 2
        self.dynamic.setFrame_(NSMakeRect(0, TOP, W, y))
        self._resize(TOP + y)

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
                stop = canvas(NSMakeRect(right - stop_w, y, stop_w, 24), self._paint_stop, Tap)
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
            cw = d.text_width("00:00", font(13, 0, mono=True))
            self._clock_label = label(NSMakeRect(right - cw, y + 3, cw, 18),
                                      [(card.clock(now), font(13, 0, mono=True), p.ink2)], align=2)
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
                heights = [self._row_height(r, inner_w) for r in rows]
                total = sum(heights)
                newest = sum(heights[-MAX_ROWS:])
                view_h = min(total, max(newest, MAX_ROWS * ROW_H))
                scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(inner_x, y, inner_w, view_h))
                scroll.setDrawsBackground_(False)
                scroll.setBorderType_(0)
                scroll.setHasVerticalScroller_(total > view_h)
                scroll.setAutohidesScrollers_(True)
                scroll.setScrollerStyle_(1)  # overlay
                doc = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, inner_w, total))
                self._build_rows(p, now, doc, rows, heights, inner_w)
                scroll.setDocumentView_(doc)
                box.addSubview_(scroll)
                if total > view_h:  # the newest line stays in view
                    doc.scrollPoint_((0, total - view_h))
                y += view_h
            if card.log_path:
                lw = d.text_width("Open log ↗", font(11.5, MEDIUM)) + 8
                link = canvas(NSMakeRect(inner_x + inner_w - lw, y + 4, lw, 18),
                              lambda v, b: self._paint_link(v, b, "Open log"), Tap)
                link.on_click = lambda c=card: reveal(str(Path(c.log_path) / "agent.log"))
                link.setToolTip_("Show the detailed log (agent.log) in Finder")
                box.addSubview_(link)
                y += 22
        if self.tl.confirm is not None:
            y += 6 if card is not None else 0
            y += self._build_confirm(p, box, inner_x, y, inner_w)
        y += 10
        box.setFrame_(NSMakeRect(x, y0, w, y))
        return y

    @objc.python_method
    def _text_w(self, width, row=None, now=None) -> float:
        """The room for a line's words: the whole width unless it shows a duration or a live timer."""
        timed = row is None or row.live or bool(row.right(now if now is not None else self.clock()))
        return width - 24 - (50 if timed else 0)

    @objc.python_method
    def _lines(self, row) -> int:
        return 1 if row.state == UPCOMING else max(2, row.lines)

    @objc.python_method
    def _row_parts(self, p, row):
        quiet = row.kind in ("reason", "noted", "advisor")
        emphasis = row.state in (ACTIVE, WAITING)
        colour = p.ink3 if row.state == UPCOMING else (p.ink2 if quiet else p.ink)
        opener = ("▾ " if id(row) in self._open_rows else "▸ ") if row.detail else ""
        parts = [(opener + row.text, font(12.5 if quiet else 13, SEMIBOLD if emphasis else 0), colour)]
        if row.count > 1:
            parts.append((f"  ×{row.count}", font(12, MEDIUM), p.ink3))
        if row.note:
            parts.append(("   " + row.note, font(12), p.hold if row.warn else p.ink3))
        return parts

    @objc.python_method
    def _row_height(self, row, width) -> float:
        h = float(ROW_H)
        if self._lines(row) > 1:
            parts = self._row_parts(d.palette(True), row)
            h = max(h, d.text_height(parts, self._text_w(width, row), self._lines(row)) + 7)
        if row.detail and id(row) in self._open_rows:
            h += d.text_height([(row.detail, font(11.5), (0, 0, 0, 1))], width - 24, DETAIL_LINES) + 6
        return h

    @objc.python_method
    def _build_rows(self, p, now, doc, rows, heights, width) -> None:
        """The log lines into `doc` (flipped). A line whose model call left its thinking has a ▸ and opens on a
        click; a line about a rejected key opens Settings."""
        tops, y = [], 0.0
        for h in heights:
            tops.append(y)
            y += h
        if len(rows) > 1:
            doc.addSubview_(canvas(NSMakeRect(7.5, ROW_H / 2, 1, tops[-1]),
                                   lambda v, b: (d.ns(p.hairline_strong).set(),
                                                 d.rounded(0, 0, 1, b.size.height, 0).fill())))
        for row, top in zip(rows, tops):
            glyph = canvas(NSMakeRect(0, top + 4, 16, 16), lambda v, b, s=row.state: self._paint_glyph(v, b, s))
            doc.addSubview_(glyph)
            parts = self._row_parts(p, row)
            text_w, lines = self._text_w(width, row, now), self._lines(row)
            text_h = max(ROW_H - 6, d.text_height(parts, text_w, lines)) if lines > 1 else ROW_H - 6
            text_label = label(NSMakeRect(24, top + 3.5, text_w, text_h), parts, lines=lines)
            text_label.setToolTip_(row.text + (f" — {row.note}" if row.note else ""))
            doc.addSubview_(text_label)
            if row.detail or row.opens:
                tap = canvas(NSMakeRect(24, top, text_w, ROW_H), lambda v, b: None, Tap)
                tap.on_click = (lambda r=row: self._toggle_row(r)) if row.detail else (lambda: self.on_settings())
                doc.addSubview_(tap)
            if row.detail and id(row) in self._open_rows:
                dh = d.text_height([(row.detail, font(11.5), (0, 0, 0, 1))], width - 24, DETAIL_LINES)
                doc.addSubview_(label(NSMakeRect(24, top + max(ROW_H, text_h + 7), width - 24, dh),
                                      [(row.detail, font(11.5), p.ink2)], lines=DETAIL_LINES))
            right = row.right(now)
            right_colour = p.hold if row.state == WAITING else (p.accent if row.state == ACTIVE else p.ink3)
            r_label = label(NSMakeRect(width - 50, top + 4.5, 50, 16), [(right, font(11, 0, mono=True), right_colour)],
                            align=2)
            doc.addSubview_(r_label)
            if row.live and row.state in (ACTIVE, WAITING):
                self._live_labels.append(("row", r_label, row))
            if row.state == ACTIVE:
                self._live_labels.append(("glyph", glyph, row))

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
    def _paint_link(self, view, b, text):
        p = self._palette()
        d.styled([(text + " ↗", font(11.5, MEDIUM), p.accent)], align=2).drawInRect_(
            NSMakeRect(0, 1.5, b.size.width, 16))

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
        p = self._palette()
        for kind, view, obj in self._live_labels:
            if kind == "clock":
                view.setAttributedStringValue_(d.styled([(obj.clock(now), font(13, 0, mono=True), p.ink2)], align=2))
            elif kind == "row":
                colour = p.hold if obj.state == WAITING else p.accent
                view.setAttributedStringValue_(d.styled([(obj.right(now), font(11, 0, mono=True), colour)], align=2))
            else:
                view.setNeedsDisplay_(True)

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
        screen = button.window().screen() or NSScreen.mainScreen()
        vis = screen.visibleFrame()
        x = bw.origin.x + bw.size.width / 2 - W / 2
        x = max(vis.origin.x + 8, min(x, vis.origin.x + vis.size.width - W - 8))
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

    def statusClicked_(self, sender):
        event = NSApplication.sharedApplication().currentEvent()
        if event is not None and (event.type() == 4 or event.modifierFlags() & (1 << 18)):  # right-up or ctrl
            self._status_menu()
        elif self.window.isVisible():
            self._close()
        else:
            self._open()

    @objc.python_method
    def _status_menu(self):
        menu = NSMenu.alloc().init()
        for title, action in (("Settings…", "settingsClicked:"), (None, None), ("Quit Wingman", "quitClicked:")):
            if title is None:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
            item.setTarget_(self)
            menu.addItem_(item)
        self.status_item.popUpStatusItemMenu_(menu)

    def settingsClicked_(self, sender):
        self.on_settings()

    def quitClicked_(self, sender):
        self.on_quit()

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
    def _answer(self, ok):
        if self._confirm_event is not None:
            self._confirm_answer = ok
            self._confirm_event.set()

    @objc.python_method
    def begin_record_talk_key(self):
        self._recording_key = True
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
    def set_mode(self, mode: str, locked: bool = False) -> None:
        def apply():
            self._mode = mode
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
