"""The menu-bar panel: the ask box and the task in progress, drawn from the one event stream (face.Face, no AppKit).
Settings live in their own window (settings_window.py): the gear opens it, and so does the menu-bar item's
right-click menu.

    ◆ Wingman   qwen4 · local ▾        ● Working  ⚙      drag the header to float it; the chip switches the model
    ╭────────────────────────────────────────────────╮
    │ (🎙) Ask Wingman to do something       Right ⌥ │
    ╰────────────────────────────────────────────────╯
    ╭ Search Wikipedia for Voyager 1      0:12 [■ Stop] ╮
    │ Safari · en.wikipedia.org                         │
    │ Now   the search box is empty                     │
    │ Next  type the query                              │
    │ ┊ the page shows the search field                 │
    │ ✓ Clicked “Search”                                │
    │ ╭ checking · gpt-4.1-mini ☁ cloud · 1.8 s ──────╮  │
    │ │ The article is open.                          │  │
    │ │ ▸ full reasoning                              │  │
    │ ╰───────────────────────────────────────────────╯  │
    │ ✅ Done: the Voyager 1 article is open.            │
    │                                       Open log ↗ │
    ╰───────────────────────────────────────────────────╯

One window, two presentations: attached under the menu-bar item (compact; a click elsewhere closes it), or detached
by dragging its header: a floating window resizable from its edges, with the flow filling its height, that stays
open. Size, place and which presentation are kept in prefs (on_place). The window is a non-activating panel: clicking
or typing in it never activates Wingman, so the app you were in stays in front.

Events from other threads are queued and drawn on the main thread at most every RENDER_EVERY_S (the newest state
wins), so drawing never holds up the session. Methods without a leading underscore are safe from any thread.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import objc
from AppKit import (NSApplication, NSBackingStoreBuffered, NSColor, NSCursor, NSEvent, NSGradient,
                    NSImage, NSImageSymbolConfiguration, NSMakeRect, NSMenu, NSMenuItem, NSObject, NSScreen,
                    NSScrollView, NSStatusBar, NSTextField, NSTimer, NSVariableStatusItemLength)
from PyObjCTools import AppHelper

from wingman.live import drawing as d
from wingman.live.drawing import BOLD, MEDIUM, SEMIBOLD, Canvas, Flipped, KeyablePanel, Tap, canvas, label
from wingman.live.events import Status
from wingman.live.face import FAILED, NOTE, OK, RUNNING, WAITING, Face, role_words
from wingman.live.words import duration, where_words

W = 380                   # the attached panel's width (a detached one has its own)
MIN_W, MIN_H = 320, 260   # the smallest a detached panel is resized to
PAD = 14
ROW_H = 22
MAX_FLOW_H = 300          # the attached panel's flow before it scrolls (the newest stays in view)
CARD_KEEP_S = 120.0       # a finished task stays on the card this long
REASONING_LINES = 30      # lines of a model's reasoning shown when opened (all of it is in agent.log)
ASK_Y = 46.0              # the ask box's top; the card starts under it
ASK_LINES = 4             # lines the ask box grows to; past that its newest lines stay in view
ASK_ANIM_S = 0.16
RENDER_EVERY_S = 0.1      # events arriving faster than this are drawn together
EDGE = 5.0                # a detached panel's resize margin
FADE_H = 12.0             # the flow's top edge fades over this height when rows are scrolled above it
HEADER_H = 40.0
SCROLLER_W = 10.0         # every row, box and bubble ends this far from the flow's right edge (the overlay scroller)

GLYPH = {OK: "done", FAILED: "failed", RUNNING: "active", WAITING: "waiting", NOTE: "note"}


@dataclass(frozen=True)
class RowFit:
    text_h: float
    lines: int
    clipped: bool
    height: float


def fit_row(cap: int, opened: bool, measure: Callable[[int], float], detail_h: float = 0.0) -> RowFit:
    """measure(lines): the label's height at that line cap (0: every line). An opened row shows all of it."""
    full, capped = measure(0), measure(cap)
    text_h = full if opened else capped
    height = max(ROW_H, text_h + 6) + (detail_h + 6 if opened and detail_h else 0)
    return RowFit(text_h, 0 if opened else cap, full > capped, height)


def newest_lines(text: str, settled: int, fits: Callable[[str], bool]) -> tuple[str, int]:
    """`text` as the ask box shows it, and how much of that is settled: all of it if it fits, else its end from a
    word on, after "…", as much as fits."""
    if fits(text):
        return text, settled
    starts = [m.start() for m in re.finditer(r"(?<=\s)\S", text)]
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if fits("…" + text[starts[mid]:]):
            hi = mid
        else:
            lo = mid + 1
    cut = starts[lo] if starts else 0
    return "…" + text[cut:], 1 + max(0, settled - cut)


def detached_frame(frame, screen) -> tuple[float, float, float, float]:
    """A remembered frame (x, y, w, h; bottom-left screen points) made to fit `screen` (x, y, w, h): at least the
    minimum size, at most the screen, and on it."""
    x, y, w, h = frame
    sx, sy, sw, sh = screen
    w, h = max(MIN_W, min(w, sw)), max(MIN_H, min(h, sh))
    return (max(sx, min(x, sx + sw - w)), max(sy, min(y, sy + sh - h)), w, h)


def first_whole(starts: list[float], total: float, view_h: float) -> float:
    """Where the flow is scrolled to show its newest rows: the first row start that leaves the end in view, so the
    top edge never cuts a row in half (the end of a row taller than the view, if nothing else fits)."""
    if total <= view_h:
        return 0.0
    return next((s for s in starts if s >= total - view_h), total - view_h)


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
    img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
        NSMakeRect((bounds.size.width - s.width) / 2, (bounds.size.height - s.height) / 2, s.width, s.height),
        NSMakeRect(0, 0, 0, 0), 2, 1.0, True, None)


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


class Grip(Canvas):
    """The header: dragging it moves the panel (and detaches an attached one)."""

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        self.owner._drag_begin()

    def mouseDragged_(self, event):
        self.owner._drag_move()

    def mouseUp_(self, event):
        self.owner._drag_end()


class Fade(Canvas):
    """The flow's top edge: rows scrolled above it fade out. Never takes a click."""

    def hitTest_(self, point):
        return None


class Edge(Canvas):
    """A detached panel's resize margin: `edges` is a set of "l", "r", "t", "b"."""

    def acceptsFirstMouse_(self, event):
        return True

    def resetCursorRects(self):
        cursor = NSCursor.resizeLeftRightCursor() if self.edges & {"l", "r"} and not self.edges & {"t", "b"} else \
            NSCursor.resizeUpDownCursor() if not self.edges & {"l", "r"} else NSCursor.crosshairCursor()
        self.addCursorRect_cursor_(self.bounds(), cursor)

    def mouseDown_(self, event):
        self.owner._resize_begin(self.edges)

    def mouseDragged_(self, event):
        self.owner._resize_move()

    def mouseUp_(self, event):
        self.owner._resize_end()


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
        self.on_place: Callable[[bool, list | None], None] = noop     # (detached, [x, y, w, h]) to keep in prefs
        self.models: Callable[[], list[str]] = lambda: []             # the chip's menu
        self.on_model: Callable[[str], None] = noop                   # a model picked from it
        self._talk_label = talk_label
        self._show_marker = True
        self._mode = "drive"
        self.face = Face()
        self.dark: bool | None = None  # None: follow the system's appearance
        self.clock: Callable[[], float] = time.time
        self.phase = 0.0
        self.scale = 1.0
        self.detached = False
        self._frame_detached: tuple | None = None
        self._open_rows: set = set()      # rows (by id()) opened to show every line and the full reasoning
        self._open_title = None
        self._keep_in_view = None
        self._lock = threading.Lock()
        self._events: list = []           # from the session thread, drawn on the main thread
        self._drawn_at = 0.0
        self._draw_pending = False
        self._dictation_queue: list[tuple[str, str]] = []
        self._dictation_key = None
        self._typed_before = ""
        self._typing_before = False
        self._field_w = 200.0
        self._ask_h = self._ask_from = 40.0
        self._ask_goal = 0.0
        self._ask_at = 0.0
        self._ask_timer = None
        self._confirm_event: threading.Event | None = None
        self._confirm_answer = False
        self._confirm_shown_at = 0.0
        self.last_typed = lambda: None  # when he last typed (control.last_typed), set by the app
        self._recording_key = False
        self._is_key = False
        self._live = False
        self._rendered = None
        self._live_views: list = []
        self._frame_cg = None
        self._drag = None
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
        self.window.setLevel_(25)  # NSStatusWindowLevel: above the capture anchor, attached or detached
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
        self.dynamic = Flipped.alloc().initWithFrame_(NSMakeRect(0, self._top(), W, 10))
        self.root.addSubview_(self.dynamic)
        self.edges = []
        for edges in ("l", "r", "t", "b", "lb", "rb", "lt", "rt"):
            v = canvas(NSMakeRect(0, 0, 1, 1), lambda v, b: None, Edge)
            v.edges, v.owner = set(edges), self
            self.edges.append(v)
            self.root.addSubview_(v)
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
        from wingman.live import own_windows, screen_stream

        screen_stream.OWN_UI_ANCHOR = int(self.anchor.windowNumber())
        own_windows.set_passive(self.anchor.windowNumber(), True)  # never takes a click: not in the way of one
        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        button = self.status_item.button()
        button.setImage_(menu_bar_image())
        button.setTarget_(self)
        button.setAction_("statusClicked:")
        button.sendActionOn_((1 << 2) | (1 << 4))  # left and right mouse up
        from wingman.live.marker import MarkerOverlay

        self.marker = MarkerOverlay.alloc().initWithFace_(self.face)
        self.marker.on_stop = lambda: self.on_stop()
        self.marker.set_enabled(self._show_marker)
        NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(1 << 1, self._outside_click)  # left mouse down
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            0.25, self, "tick:", None, True)

    @objc.python_method
    def f(self, size: float, weight: float = 0.0, mono: bool = False):
        """A font at the panel's text size."""
        return d.font(size * self.scale, weight, mono)

    @objc.python_method
    def _palette(self):
        dark = self.dark
        if dark is None:
            name = NSApplication.sharedApplication().effectiveAppearance().bestMatchFromAppearancesWithNames_(
                ["NSAppearanceNameAqua", "NSAppearanceNameDarkAqua"])
            dark = str(name) == "NSAppearanceNameDarkAqua"
        return d.palette(dark)

    @objc.python_method
    def _paint_root(self, view, b):
        p = self._palette()
        d.fill_rounded(b, 12, p.surface, p.hairline_strong, 0.5)

    @property
    def w(self) -> float:
        return float(self.window.frame().size.width) if self.window is not None else W

    # ------------------------------------------------------------------ the fixed part: header and ask box

    @objc.python_method
    def _build_fixed(self):
        r = self.root
        self.grip = canvas(NSMakeRect(0, 0, W, HEADER_H), lambda v, b: None, Grip)
        self.grip.owner = self
        self.grip.setToolTip_("Drag to float the panel on its own")
        self.mark = canvas(NSMakeRect(PAD, 14, 18, 18), self._paint_mark)
        self.title = NSTextField.labelWithString_("")
        self.chip = canvas(NSMakeRect(0, 12, 10, 22), self._paint_chip_model, Tap)
        self.chip.on_click = self._chip_menu
        self.state_dot = canvas(NSMakeRect(0, 20, 7, 7), self._paint_state_dot)
        self.state_label = NSTextField.labelWithString_("")
        self.gear = canvas(NSMakeRect(0, 11, 24, 24), self._paint_gear, Tap)
        self.gear.on_click = lambda: self.on_settings()
        self.gear.setToolTip_("Settings")
        self.askbox = canvas(NSMakeRect(PAD, ASK_Y, W - 2 * PAD, 40), self._paint_askbox)
        self.mic = canvas(NSMakeRect(PAD + 6, 52, 28, 28), self._paint_mic, Tap)
        self.mic.on_press = lambda: self.on_talk_press()
        self.mic.on_release = lambda: self.on_talk_release()
        self.input = NSTextField.alloc().initWithFrame_(NSMakeRect(PAD + 42, 56, 200, 20))
        self.input.setBordered_(False)
        self.input.setBezeled_(False)
        self.input.setDrawsBackground_(False)
        self.input.setFocusRingType_(1)
        self.input.setTarget_(self)
        self.input.setAction_("submitted:")
        self.input.setDelegate_(self)
        self.input.cell().setUsesSingleLineMode_(False)
        self.input.cell().setWraps_(True)
        self.input.cell().setScrollable_(False)
        self.input.cell().setLineBreakMode_(0)
        self.input.setMaximumNumberOfLines_(0)
        self.keycap = canvas(NSMakeRect(0, 56, 60, 22), self._paint_keycap)
        for v in (self.grip, self.mark, self.title, self.chip, self.state_dot, self.state_label, self.gear,
                  self.askbox, self.mic, self.input, self.keycap):
            r.addSubview_(v)

    @objc.python_method
    def _style_fixed(self, p, state, word):
        w = self.w
        self.grip.setFrame_(NSMakeRect(0, 0, w, HEADER_H))
        self.title.setFrame_(NSMakeRect(PAD + 24, 13, 80, 20))
        self.title.setAttributedStringValue_(d.styled([("Wingman", self.f(14.5, BOLD), p.ink)]))
        tw = d.text_width("Wingman", self.f(14.5, BOLD)) + 6
        self.gear.setFrame_(NSMakeRect(w - PAD - 24, 11, 24, 24))
        f = self.f(12.5, MEDIUM)
        ww = d.text_width(word, f) + 10
        right = w - PAD - 24 - 4
        self.state_label.setFrame_(NSMakeRect(right - ww, 15, ww, 17))
        self.state_label.setAttributedStringValue_(d.styled([(word, f, p.ink2)], align=2))
        self.state_dot.setFrame_(NSMakeRect(right - ww - 6, 20.5, 7, 7))
        chip = self.face.chip
        need = d.text_width(chip.text, self.f(11.5, MEDIUM)) + 28 if chip is not None else 0
        room = right - ww - 14 - (PAD + 24 + tw)
        squeezed = need > room  # the chip is never cut: the name "Wingman" gives way (the mark stays)
        self.title.setHidden_(squeezed)
        if squeezed:
            tw = 0
            room = right - ww - 14 - (PAD + 24)
        if chip is None:
            self.chip.setHidden_(True)
        else:
            cw = min(room, need)
            self.chip.setFrame_(NSMakeRect(PAD + 24 + tw, 12, cw, 22))
            self.chip.setHidden_(False)
            where = "runs on this Mac" if chip.where == "local" else "runs in the cloud: what it is sent leaves this Mac"
            self.chip.setToolTip_(f"{role_words(chip.role) if chip.role else 'The working model'}: {chip.name}, "
                                  f"{where}. Click to switch.")
        self.title.setFrame_(NSMakeRect(PAD + 24, 13, tw, 20))
        hint = self._talk_label if not self._recording_key else "press a key…"
        kw = d.text_width(hint, self.f(11.5, 0, mono=True)) + 14
        self.keycap.setFrame_(NSMakeRect(w - PAD - 8 - kw, 55, kw, 22))
        self.keycap.setToolTip_(f"Hold {self._talk_label} to talk")
        self._field_w = w - 2 * PAD - 44 - kw - 16
        self.input.setFont_(self.f(14))
        self.input.setTextColor_(d.ns(p.ink))
        placeholder = "Waiting for your OK…" if self.face.confirm else \
            "Listening…" if self.face.dictation.state == "listening" else "Ask Wingman to do something"
        self.input.setPlaceholderAttributedString_(d.styled([(placeholder, self.f(14), p.ink3)]))
        for v in (self.mark, self.state_dot, self.gear, self.askbox, self.mic, self.keycap, self.chip):
            v.setNeedsDisplay_(True)

    @objc.python_method
    def _paint_mark(self, view, b):
        d.draw_mark(9, 9, 17, self._palette().accent, outline=None, shine=False)

    @objc.python_method
    def _paint_chip_model(self, view, b):
        p, chip = self._palette(), self.face.chip
        if chip is None:
            return
        cloud = chip.where == "cloud"
        tint = p.hold if cloud else p.ink2
        d.fill_rounded(b, b.size.height / 2, d.with_alpha(tint, 0.14), d.with_alpha(tint, 0.35), 0.5)
        d.styled([(chip.text, self.f(11.5, MEDIUM), p.ink)]).drawInRect_(
            NSMakeRect(8, (b.size.height - 15 * self.scale) / 2 - 1, b.size.width - 24, 17 * self.scale))
        img = symbol_image("chevron.down", 6.5 * self.scale, d.ns(p.ink2), 0.4)  # the menu's mark (a "▾" read as "·")
        if img is not None:
            s = img.size()
            img.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
                NSMakeRect(b.size.width - 7 - s.width, (b.size.height - s.height) / 2, s.width, s.height),
                NSMakeRect(0, 0, 0, 0), 2, 1.0, True, None)

    @objc.python_method
    def _paint_state_dot(self, view, b):
        d.ns(d.state_colour(self._palette(), self.face.header(self.clock())[0])).set()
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
        listening = self.face.header(self.clock())[0] == "listening"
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
        d.styled([(hint, self.f(11.5, 0, mono=True), p.ink2)], align=1).drawInRect_(
            NSMakeRect(0, 3.5, b.size.width, 16))

    @objc.python_method
    def _chip_menu(self):
        """The chip's menu: the models Settings offers for the acting role, the current one checked. A pick goes
        through the same path as Settings (on_model)."""
        names = self.models()
        if not names or not self._live:
            return
        menu = NSMenu.alloc().init()
        current = self.face.chip.name if self.face.chip else ""
        for name in names:
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(name, "modelPicked:", "")
            item.setTarget_(self)
            item.setRepresentedObject_(name)
            item.setState_(1 if name == current else 0)
            menu.addItem_(item)
        menu.popUpMenuPositioningItem_atLocation_inView_(None, (0, self.chip.frame().size.height + 4), self.chip)

    def modelPicked_(self, sender):
        self.on_model(str(sender.representedObject()))

    # ------------------------------------------------------------------ the dynamic part

    @objc.python_method
    def render(self, force: bool = False) -> None:
        """Redraw. The card is rebuilt only when what it shows changed; the clock and live glyphs update in place."""
        self._drawn_at = time.monotonic()
        now = self.clock()
        p = self._palette()
        state, word = self.face.header(now)
        self._style_fixed(p, state, word)
        self._show_dictation(p, now)
        self._layout_ask(p)
        key = (self.face.version, frozenset(self._open_rows), self._open_title is self.face.card, p.dark, self._mode,
               state, self._card_shown(now) is not None, self.scale, self.detached, round(self.w),
               round(self.window.frame().size.height) if self.detached else 0)
        if force or key != self._rendered:
            self._rendered = key
            self._rebuild(p, now)
        else:
            self._update_live(now)
        self._place_edges()

    @objc.python_method
    def _show_dictation(self, p, now):
        dic = self.face.dictation
        key = (dic.state, dic.text, dic.settled, p.dark, self.scale) if dic.visible(now) else None
        if key == self._dictation_key:
            return
        if key is None:
            self.input.setEditable_(True)
            self.input.setStringValue_(self._typed_before)
            if self._typing_before:
                self.window.makeFirstResponder_(self.input)
            self._typed_before, self._typing_before = "", False
        else:
            if self._dictation_key is None:
                self._typed_before = str(self.input.stringValue())
                self._typing_before = self.input.currentEditor() is not None
                if self._typing_before:
                    self.window.makeFirstResponder_(None)
                self.input.setEditable_(False)
            f, most = self.f(14), self._line_h() * ASK_LINES
            text, settled = newest_lines(dic.text, dic.settled,
                                         lambda t: d.text_height([(t, f, p.ink)], self._field_w) <= most + 0.5)
            self.input.setAttributedStringValue_(d.styled(
                [(text[:settled], f, p.ink), (text[settled:], f, p.ink2)], truncate=False))
        self._dictation_key = key

    @objc.python_method
    def _line_h(self) -> float:
        return d.text_height([("Ag", self.f(14), (0, 0, 0, 1))], self._field_w, 1)

    @objc.python_method
    def _top(self) -> float:
        return ASK_Y + self._ask_h + 10

    @objc.python_method
    def _layout_ask(self, p=None) -> None:
        p = p or self._palette()
        one = self._line_h()
        text = str(self.input.stringValue())
        need = d.text_height([(text, self.f(14), p.ink)], self._field_w) if text else one
        goal = min(max(one, need), one * ASK_LINES) + 20
        if abs(goal - self._ask_goal) < 0.5:
            if self._ask_timer is None and self.input.frame().size.width != self._field_w:
                self._place_ask()
            return
        self._ask_goal, self._ask_from, self._ask_at = goal, self._ask_h, time.monotonic()
        if not (self._live and self.window.isVisible()):
            self._ask_h = goal
            self._place_ask()
        elif self._ask_timer is None:
            self._ask_timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                1 / 60, self, "askStep:", None, True)

    def askStep_(self, timer):
        t = min(1.0, (time.monotonic() - self._ask_at) / ASK_ANIM_S)
        self._ask_h = self._ask_from + (self._ask_goal - self._ask_from) * (1 - (1 - t) ** 3)
        self._place_ask()
        if t >= 1.0:
            timer.invalidate()
            self._ask_timer = None

    @objc.python_method
    def _place_ask(self) -> None:
        h, w = self._ask_h, self.w
        self.askbox.setFrame_(NSMakeRect(PAD, ASK_Y, w - 2 * PAD, h))
        self.input.setFrame_(NSMakeRect(PAD + 44, ASK_Y + 10, self._field_w, h - 20))
        if self.detached:
            self._rendered = None  # the flow fills what is left: lay it out again
            return
        dyn = self.dynamic.frame().size.height
        self.dynamic.setFrame_(NSMakeRect(0, self._top(), w, dyn))
        self._resize(self._top() + dyn)

    @objc.python_method
    def _card_shown(self, now):
        card = self.face.card
        if card is None:
            return None
        if card.running or self.detached or (card.ended is not None and now - card.ended <= CARD_KEEP_S):
            return card
        return None

    @objc.python_method
    def _rebuild(self, p, now):
        for v in list(self.dynamic.subviews()):
            v.removeFromSuperview()
        self._live_views = []
        w = self.w
        y = 0.0
        if self._mode == "dry_run":
            self.dynamic.addSubview_(label(NSMakeRect(PAD + 2, y, w - 2 * PAD, 18), [
                ("Dry run is on: it shows what it would do and does nothing.", self.f(12), p.accent)]))
            y += 22
        card = self._card_shown(now)
        if card is not None or self.face.confirm is not None:
            y += self._build_card(p, now, card, y)
        elif not y:
            if self.face.idle_notice:  # the engine's line with no task running (Input Monitoring off, ...)
                parts = [(self.face.idle_notice, self.f(12), p.ink2)]
                h = d.text_height(parts, w - 2 * PAD, 0)
                self.dynamic.addSubview_(label(NSMakeRect(PAD + 2, y, w - 2 * PAD, h), parts, lines=0))
                y += h + 6
            self.dynamic.addSubview_(label(NSMakeRect(PAD + 2, y, w - 2 * PAD, 18), [
                (f"Type above, or hold {self._talk_label} and say what to do.", self.f(12), p.ink3)]))
            y += 20
        y += PAD - 2
        if self.detached:
            y = max(y, self.window.frame().size.height - self._top())
        self.dynamic.setFrame_(NSMakeRect(0, self._top(), w, y))
        if not self.detached:
            self._resize(self._top() + y)

    # --- the card

    @objc.python_method
    def _build_card(self, p, now, card, y0) -> float:
        """The task card at y0; returns its height. The flow fills a detached panel's height."""
        x, w = PAD, self.w - 2 * PAD
        ix, iw = 10, w - 20
        box = canvas(NSMakeRect(x, y0, w, 10), lambda v, b: d.fill_rounded(b, 12, p.sunken))
        self.dynamic.addSubview_(box)
        head, tail = [], []  # builder(parent, y) -> its height: above and below the flow
        flow = False
        if card is not None:
            head.append(lambda v, y: self._build_title(p, now, card, v, ix, iw, y))
            if card.where:
                head.append(lambda v, y: self._add(v, ix, y - 2, iw, [(card.where, self.f(11.5), p.ink3)], 0) + 2)
            for name, text in (("Now", card.now), ("Next", card.next)):
                if text:
                    head.append(lambda v, y, n=name, t=text: self._labelled(p, v, ix, iw, y, n, t))
            if card.strategy:
                head.append(lambda v, y: self._labelled(p, v, ix, iw, y, "Strategy", card.strategy, cap=3,
                                                        key=card))
            if card.numbers:
                nums = "  ·  ".join(f"{k} {v}" for k, v in card.numbers.items())
                head.append(lambda v, y: self._labelled(p, v, ix, iw, y, "Numbers", nums))
            cost = self.face.cost_line()
            if cost:
                head.append(lambda v, y: self._labelled(p, v, ix, iw, y, "Cost", cost))
            capped = self.face.budget_line()
            if capped is not None:
                head.append(lambda v, y: self._build_budget(p, v, ix, iw, y, *capped))
            flow = bool(self.face.shown_rows() or self.face.summaries)
            if card.ending is not None:
                tail.append(lambda v, y: self._build_ending(p, v, ix, iw, y, card.ending))
            if card.log_path:
                tail.append(lambda v, y: self._build_log_link(p, v, ix, iw, y, card))
        if self.face.confirm is not None:
            tail.append(lambda v, y: self._build_confirm(p, v, ix, y + 4, iw) + 4)
        y = 10.0
        for build in head:
            y += build(box, y)
        tail_views_at = y
        if flow:
            y += 4
            doc, total, starts = self._build_flow(p, now, iw)
            below = 0.0
            if self.detached:  # the flow fills the window: what goes under it is measured first, in a scratch view
                probe = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, w, 10))
                below = sum(build(probe, 0.0) for build in tail)
                room = self.window.frame().size.height - self._top() - y0 - y - below - 20 - (PAD - 2)
                view_h = max(ROW_H * 3, room)
            else:
                view_h = min(total, MAX_FLOW_H)
            offset = first_whole(starts, total, view_h)  # the top edge starts at a row, never half of one
            if not self.detached:
                view_h = total - offset
            scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(ix, y, iw, view_h))
            scroll.setDrawsBackground_(False)
            scroll.setBorderType_(0)
            scroll.setHasVerticalScroller_(total > view_h)
            scroll.setAutohidesScrollers_(True)
            scroll.setScrollerStyle_(1)
            scroll.setDocumentView_(doc)
            box.addSubview_(scroll)
            kept = self._keep_in_view
            self._keep_in_view = None
            if kept is not None and kept in self._row_tops:
                doc.scrollPoint_((0, min(self._row_tops[kept], max(0.0, total - view_h))))
            elif offset:
                doc.scrollPoint_((0, offset))
            if total > view_h:  # rows scrolled away above fade out instead of ending in a cut line
                box.addSubview_(canvas(NSMakeRect(ix, y, iw, FADE_H), lambda v, b: self._paint_fade(v, b), Fade))
            y += view_h + 4
            tail_views_at = y
        y = tail_views_at
        for build in tail:
            y += build(box, y)
        y += 8
        box.setFrame_(NSMakeRect(x, y0, w, y))
        return y

    @objc.python_method
    def _add(self, parent, x, y, w, parts, lines=0) -> float:
        """A label of `parts` at (x, y), as tall as its words need (lines 0: all of them). Returns its height."""
        h = d.text_height(parts, w, lines)
        parent.addSubview_(label(NSMakeRect(x, y, w, h), parts, lines=lines))
        return h

    @objc.python_method
    def _labelled(self, p, box, x, w, y, name, text, cap=0, key=None) -> float:
        """'Now   the search box is empty': a small name, then the model's words as written, wrapped."""
        nw = 58 * self.scale
        box.addSubview_(label(NSMakeRect(x, y + 1, nw, 16), [(name, self.f(11, SEMIBOLD), p.ink3)]))
        parts = [(" ".join(text.split()), self.f(12.5), p.ink2)]
        opened = cap and id(key) in self._open_rows
        h = self._add(box, x + nw, y, w - nw, parts, 0 if opened or not cap else cap)
        if cap and d.text_height(parts, w - nw, 0) > h + 0.5 or opened:
            tap = canvas(NSMakeRect(x + nw, y, w - nw, h), lambda v, b: None, Tap)
            tap.on_click = lambda k=key: self._toggle(id(k))
            tap.setToolTip_(text)
            box.addSubview_(tap)
        return h + 4

    @objc.python_method
    def _build_title(self, p, now, card, box, x, w, y) -> float:
        right = x + w
        if card.running:
            stop_w = d.text_width("Stop", self.f(12.5, SEMIBOLD)) + 30
            stop = canvas(NSMakeRect(right - stop_w, y, stop_w, 24), self._paint_stop, Tap)
            stop.on_click = lambda: self.on_stop()
            box.addSubview_(stop)
            right -= stop_w + 8
            if self.face.header(now)[0] in ("paused", "observing"):
                res_w = d.text_width("Resume", self.f(12.5, SEMIBOLD)) + 30
                resume = canvas(NSMakeRect(right - res_w, y, res_w, 24), self._paint_resume, Tap)
                resume.on_click = lambda: self.on_resume()
                box.addSubview_(resume)
                right -= res_w + 8
        cw = d.text_width("0:00:00" if card.seconds(now) >= 3600 else "00:00", self.f(13, 0, mono=True)) + 8
        clock = label(NSMakeRect(right - cw, y + 3, cw, 18), [(card.clock(now), self.f(13, 0, mono=True), p.ink2)],
                      align=2)
        box.addSubview_(clock)
        self._live_views.append(("clock", clock, card))
        tw = right - cw - 8 - x
        parts = [(card.title, self.f(14, BOLD), p.ink)]
        tfit = fit_row(2, self._open_title is card, lambda lines: d.text_height(parts, tw, lines))
        th = max(20.0, tfit.text_h)
        box.addSubview_(label(NSMakeRect(x, y + 2, tw, th), parts, lines=tfit.lines))
        if tfit.clipped:
            tap = canvas(NSMakeRect(x, y, tw, th + 4), lambda v, b: None, Tap)
            tap.on_click = lambda c=card: self._toggle_title(c)
            tap.setToolTip_(card.title)
            box.addSubview_(tap)
        return max(28.0, th + 8)

    # --- the flow

    @objc.python_method
    def _build_flow(self, p, now, width):
        """The flow's rows into a flipped document view; returns (view, its height, where each row starts)."""
        doc = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, width, 10))
        self._row_tops = {}
        starts, y = [], 0.0
        for s in self.face.summaries:
            starts.append(y)
            y += self._add(doc, 2, y + 2, width - 4, [("⋯ " + s.text, self.f(11.5), p.ink3)]) + 6
        for row in self.face.shown_rows():
            starts.append(y)
            self._row_tops[id(row)] = y
            y += self._build_row(p, now, doc, row, width, y)
        doc.setFrame_(NSMakeRect(0, 0, width, max(y, 1.0)))
        return doc, y, starts

    @objc.python_method
    def _build_row(self, p, now, doc, row, width, y) -> float:
        if row.kind == "thought":
            h = self._add(doc, 4, y + 2, width - 8, [("┊ " + row.text, self.f(11.5), p.ink3)])
            return h + 5
        if row.kind == "call":
            return self._build_call(p, doc, row, width, y)
        if row.kind == "you":
            return self._build_bubble(p, doc, row, width, y)
        glyph = canvas(NSMakeRect(0, y + 3, 16, 16), lambda v, b, s=GLYPH[row.state]: self._paint_glyph(v, b, s))
        doc.addSubview_(glyph)
        if row.state == RUNNING:
            self._live_views.append(("glyph", glyph, row))
        quiet = row.kind in ("checkpoint", "note")
        colour = p.ink2 if quiet else p.ink
        if row.kind == "said":
            colour = p.hold if row.state == WAITING else p.ink
        text = ("⚑ " if row.kind == "checkpoint" else "") + row.text
        parts = [(text, self.f(12.5 if quiet else 13, SEMIBOLD if row.state == RUNNING else 0), colour)]
        if row.count > 1:
            parts.append((f"  ({row.count}×)", self.f(12, MEDIUM), p.ink3))
        if row.cause:
            parts.append(("   " + row.cause, self.f(12), p.cutaway if row.state == FAILED else p.ink3))
        tags = []
        if row.cursor:
            tags.append(("your cursor", p.hold))
        if row.model:
            tags.append((row.model, p.ink2))
        tags_w = sum(d.text_width(t, self.f(10.5, MEDIUM)) + 14 for t, _ in tags)
        right = width - SCROLLER_W
        tw = right - 22 - tags_w - (6 if tags else 0)
        h = d.text_height(parts, tw, 0)
        lab = label(NSMakeRect(22, y + 2, tw, h), parts, lines=0)
        lab.setToolTip_(row.hover())
        doc.addSubview_(lab)
        tx = right - tags_w
        for text_, colour_ in tags:
            tw_ = d.text_width(text_, self.f(10.5, MEDIUM)) + 12
            doc.addSubview_(canvas(NSMakeRect(tx, y + 3, tw_, 17),
                                   lambda v, b, t=text_, c=colour_: self._paint_tag(v, b, t, c)))
            tx += tw_ + 2
        return max(ROW_H, h + 6)

    @objc.python_method
    def _build_call(self, p, doc, row, width, y) -> float:
        """A model call that is not the acting model's: a tinted box with role · model · cloud mark · duration,
        its conclusion, and its reasoning behind "▸ Show reasoning" (nothing when it returned none)."""
        width -= SCROLLER_W
        inner = width - 20
        tint = p.cutaway if row.state == FAILED else p.accent
        head = [(f"{row.role} · {row.model} · ", self.f(11.5, SEMIBOLD), p.ink2)]
        head.append((where_words(row.cloud), self.f(11.5, SEMIBOLD), p.hold if row.cloud else p.ink3))
        took = duration(row.seconds).replace(" ", "\u00a0") if row.seconds is not None else ""  # "3.3 s" never splits
        head.append((f" · {took}" if took and row.state != RUNNING else " · ⋯",
                     self.f(11.5), p.ink3))
        lines = [(head, 0)]
        if row.conclusion:
            lines.append(([(row.conclusion, self.f(12.5), p.ink)], 0))
        opened = id(row) in self._open_rows
        if row.state != RUNNING and row.reasoning:
            lines.append(([("▾ Hide reasoning" if opened else "▸ Show reasoning", self.f(11.5, MEDIUM),
                            p.accent)], 0))
            if opened:
                lines.append(([(row.reasoning.strip(), self.f(11.5), p.ink2)], REASONING_LINES))
        heights = [d.text_height(parts, inner, cap) for parts, cap in lines]
        h = sum(heights) + 2 * (len(lines) - 1) + 14
        box = canvas(NSMakeRect(0, y + 2, width, h),
                     lambda v, b: d.fill_rounded(b, 8, d.with_alpha(tint, 0.08), d.with_alpha(tint, 0.25), 0.5))
        doc.addSubview_(box)
        cy = 7.0
        for (parts, cap), lh in zip(lines, heights):
            box.addSubview_(label(NSMakeRect(10, cy, inner, lh), parts, lines=cap))
            cy += lh + 2
        if row.reasoning and row.state != RUNNING:
            tap = canvas(NSMakeRect(0, 0, width, h), lambda v, b: None, Tap)
            tap.on_click = lambda r=row: self._toggle(id(r), r)
            tap.setToolTip_("Show the model's reasoning" if not opened else "Hide the model's reasoning")
            box.addSubview_(tap)
        return h + 6

    @objc.python_method
    def _build_bubble(self, p, doc, row, width, y) -> float:
        width -= SCROLLER_W
        parts = [("💬 " + row.text, self.f(12.5), p.ink)]
        most = width * 0.82
        tw = min(most, d.text_width(parts[0][0], parts[0][1]) + 8)
        h = d.text_height(parts, tw, 0)
        bw = tw + 20
        bubble = canvas(NSMakeRect(width - bw, y + 2, bw, h + 10),
                        lambda v, b: d.fill_rounded(b, 10, p.accent_soft))
        bubble.addSubview_(label(NSMakeRect(10, 5, tw, h), parts, lines=0))
        doc.addSubview_(bubble)
        return h + 16

    @objc.python_method
    def _build_ending(self, p, box, x, w, y, ending) -> float:
        """The task's end: highlighted, the result whole, then what it learned."""
        tint = p.landed if ending.ok else {"waiting": p.hold, "your_turn": p.hold, "stopped": p.ink3}.get(
            ending.outcome, p.cutaway)
        inner = w - 20
        lines = [[(f"{ending.mark} {ending.words}", self.f(13, BOLD), p.ink),
                  (f": {ending.result}" if ending.result else "", self.f(13), p.ink)]]
        lines += [[("Learned: ", self.f(12, SEMIBOLD), p.ink2), (x_, self.f(12), p.ink2)] for x_ in ending.learned]
        opened = id(ending) in self._open_rows
        if ending.evidence:  # what the result check saw, as it wrote it: opens on a click
            lines.append([("▾ Hide what the check saw" if opened else "▸ Show what the check saw",
                           self.f(11.5, MEDIUM), p.accent)])
            if opened:
                lines.append([(ending.evidence, self.f(11.5, 0, mono=True), p.ink2)])
        heights = [d.text_height(parts, inner, 0) for parts in lines]
        h = sum(heights) + 3 * (len(lines) - 1) + 16
        panel = canvas(NSMakeRect(x, y + 4, w, h),
                       lambda v, b: d.fill_rounded(b, 9, d.with_alpha(tint, 0.13), d.with_alpha(tint, 0.5), 1))
        box.addSubview_(panel)
        cy = 8.0
        for parts, lh in zip(lines, heights):
            panel.addSubview_(label(NSMakeRect(10, cy, inner, lh), parts, lines=0))
            cy += lh + 3
        if ending.evidence:
            tap = canvas(NSMakeRect(0, 0, w, h), lambda v, b: None, Tap)
            tap.on_click = lambda e=ending: self._toggle(id(e))
            tap.setToolTip_("Show what the result check saw" if not opened else "Hide what the result check saw")
            panel.addSubview_(tap)
        return h + 8

    @objc.python_method
    def _build_budget(self, p, box, x, w, y, first, rest) -> float:
        """At the soft target or a hard cap: its one plain line, tinted like a wait ("Paused: hosted models reached
        today's cap … say resume.")."""
        inner = w - 20
        parts = [(first, self.f(12, SEMIBOLD), p.ink), (rest, self.f(12), p.ink2)]
        h = d.text_height(parts, inner, 0) + 12
        panel = canvas(NSMakeRect(x, y + 2, w, h),
                       lambda v, b: d.fill_rounded(b, 9, d.with_alpha(p.hold, 0.13), d.with_alpha(p.hold, 0.5), 1))
        box.addSubview_(panel)
        panel.addSubview_(label(NSMakeRect(10, 6, inner, h - 12), parts, lines=0))
        return h + 6

    @objc.python_method
    def _build_log_link(self, p, box, x, w, y, card) -> float:
        lw = d.text_width("Open log ↗", self.f(11.5, MEDIUM)) + 8
        link = canvas(NSMakeRect(x + w - lw, y + 4, lw, 18), lambda v, b: self._paint_link(v, b, "Open log"), Tap)
        link.on_click = lambda c=card: reveal(str(Path(c.log_path) / "agent.log"))
        link.setToolTip_("Show this task's log in Finder")
        box.addSubview_(link)
        return 24

    @objc.python_method
    def _toggle_title(self, card):
        self._open_title = None if self._open_title is card else card
        self.render(force=True)

    @objc.python_method
    def _toggle(self, key, row=None):
        self._open_rows ^= {key}
        self._keep_in_view = id(row) if row is not None else None
        self.render(force=True)

    @objc.python_method
    def _build_confirm(self, p, box, x, y0, w) -> float:
        question, reason = self.face.confirm
        qparts = [(question, self.f(13, SEMIBOLD), p.ink)]
        qh = d.text_height(qparts, w - 20, 0)
        rparts = [(f"Asking first: {reason}", self.f(12), p.ink2)]
        rh = d.text_height(rparts, w - 20, 0) if reason else 0
        h = 10 + qh + (rh + 2 if reason else 0) + 8 + 28 + 10
        panel = canvas(NSMakeRect(x, y0, w, h),
                       lambda v, b: d.fill_rounded(b, 9, d.with_alpha(p.hold, 0.10), d.with_alpha(p.hold, 0.55), 1))
        box.addSubview_(panel)
        panel.addSubview_(label(NSMakeRect(10, 10, w - 20, qh), qparts, lines=0))
        y = 10 + qh
        if reason:
            panel.addSubview_(label(NSMakeRect(10, y + 2, w - 20, rh), rparts, lines=0))
            y += rh + 2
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

    # --- painters

    @objc.python_method
    def _paint_glyph(self, view, b, state):
        d.draw_glyph(self._palette(), state, 8, 8, self.phase)

    @objc.python_method
    def _paint_fade(self, view, b):
        c = self._palette().sunken
        NSGradient.alloc().initWithStartingColor_endingColor_(d.ns(c), d.ns(c, 0.0)).drawInRect_angle_(b, 90)

    @objc.python_method
    def _paint_tag(self, view, b, text, colour):
        d.fill_rounded(b, b.size.height / 2, d.with_alpha(colour, 0.14))
        d.styled([(text, self.f(10.5, MEDIUM), colour)], align=1).drawInRect_(NSMakeRect(0, 1.5, b.size.width, 14))

    @objc.python_method
    def _paint_stop(self, view, b):
        p = self._palette()
        d.fill_rounded(b, b.size.height / 2, p.raised if p.dark else p.surface, p.hairline_strong, 0.5)
        d.fill_rounded(NSMakeRect(10, 8.5, 7, 7), 1.5, p.cutaway)
        d.styled([("Stop", self.f(12.5, SEMIBOLD), p.ink)]).drawInRect_(NSMakeRect(22, 4, b.size.width - 22, 17))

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
        d.styled([("Resume", self.f(12.5, SEMIBOLD), p.ink)]).drawInRect_(NSMakeRect(22, 4, b.size.width - 22, 17))

    @objc.python_method
    def _paint_link(self, view, b, text):
        p = self._palette()
        d.styled([(text + " ↗", self.f(11.5, MEDIUM), p.accent)], align=2).drawInRect_(
            NSMakeRect(0, 1.5, b.size.width, 16))

    @objc.python_method
    def _paint_button(self, view, b, text, primary):
        p = self._palette()
        if primary:
            d.fill_rounded(b, 7, p.accent)
            colour = (1, 1, 1, 1)
        else:
            d.fill_rounded(b, 7, p.raised if p.dark else p.surface, p.hairline_strong, 0.5)
            colour = p.ink
        d.styled([(text, self.f(12.5, SEMIBOLD), colour)], align=1).drawInRect_(NSMakeRect(0, 5.5, b.size.width, 17))

    @objc.python_method
    def _update_live(self, now):
        p = self._palette()
        for kind, view, obj in self._live_views:
            if kind == "clock":
                view.setAttributedStringValue_(d.styled([(obj.clock(now), self.f(13, 0, mono=True), p.ink2)],
                                                        align=2))
            else:
                view.setNeedsDisplay_(True)

    # ------------------------------------------------------------------ window: attached or detached

    @objc.python_method
    def _resize(self, height):
        """An attached panel's height follows its content, hanging from its top edge."""
        screen = NSScreen.mainScreen().visibleFrame() if self._live else None
        if screen is not None:
            height = min(height, screen.size.height - 20)
        frame = self.window.frame()
        top = frame.origin.y + frame.size.height
        self.window.setFrame_display_(NSMakeRect(frame.origin.x, top - height, W, height), True)
        self.root.setFrame_(NSMakeRect(0, 0, W, height))
        self._remember_frame()

    @objc.python_method
    def _place_edges(self):
        w, h = self.w, self.window.frame().size.height
        e = EDGE
        rects = {"l": (0, e, e, h - 2 * e), "r": (w - e, e, e, h - 2 * e), "t": (e, 0, w - 2 * e, e),
                 "b": (e, h - e, w - 2 * e, e), "lt": (0, 0, e, e), "rt": (w - e, 0, e, e), "lb": (0, h - e, e, e),
                 "rb": (w - e, h - e, e, e)}
        for v in self.edges:  # the root is flipped: "t" is at y 0
            v.setFrame_(NSMakeRect(*rects["".join(sorted(v.edges, key="lrtb".index))]))
            v.setHidden_(not self.detached)
            self.window.invalidateCursorRectsForView_(v)

    @objc.python_method
    def set_frame(self, x: float, y: float, w: float, h: float) -> None:
        """A detached panel's frame (bottom-left screen points); everything is laid out again for it."""
        self.window.setFrame_display_(NSMakeRect(x, y, w, h), True)
        self.root.setFrame_(NSMakeRect(0, 0, w, h))
        self._frame_detached = (x, y, w, h)
        self.render(force=True)
        self._remember_frame()

    @objc.python_method
    def detach(self, frame=None) -> None:
        """Float on its own: at `frame` (x, y, w, h) or where it is, at least the minimum size."""
        self.detached = True
        f = self.window.frame()
        frame = frame or (f.origin.x, f.origin.y, max(f.size.width, W), max(f.size.height, 420))
        if self._live:
            vis = (self.window.screen() or NSScreen.mainScreen()).visibleFrame()
            frame = detached_frame(frame, (vis.origin.x, vis.origin.y, vis.size.width, vis.size.height))
        self.set_frame(*frame)

    @objc.python_method
    def float_full(self) -> None:
        """"Float the panel": detached, filling the screen it is on (menu bar and Dock left visible). Dragging its
        header still floats it at its own size."""
        vis = (self.window.screen() or NSScreen.mainScreen()).visibleFrame()
        self.detach((vis.origin.x, vis.origin.y, vis.size.width, vis.size.height))
        self._remember_detached()

    @objc.python_method
    def attach(self) -> None:
        self.detached = False
        f = self.window.frame()
        self.window.setFrame_display_(NSMakeRect(f.origin.x, f.origin.y, W, f.size.height), True)
        self.render(force=True)
        if self._live:
            self._place_under_status_item()
        self.on_place(False, list(self._frame_detached) if self._frame_detached else None)

    @objc.python_method
    def restore_place(self, detached: bool, frame) -> None:
        """From prefs at start: a detached panel comes back where it was (shown when the menu-bar item is clicked)."""
        self._frame_detached = tuple(frame) if frame else None
        if detached:
            self.detach(self._frame_detached)

    @objc.python_method
    def _drag_begin(self):
        m = NSEvent.mouseLocation()
        f = self.window.frame()
        self._drag = (m.x, m.y, f.origin.x, f.origin.y, False)

    @objc.python_method
    def _drag_move(self):
        if self._drag is None:
            return
        mx, my, fx, fy, moved = self._drag
        m = NSEvent.mouseLocation()
        dx, dy = m.x - mx, m.y - my
        if not moved and abs(dx) + abs(dy) < 4:
            return
        if not self.detached:
            self.detach()
            f = self.window.frame()
            fy = f.origin.y  # a taller frame keeps its top under the pointer
            mx, my = m.x - dx, m.y - dy
        self._drag = (mx, my, fx, fy, True)
        self.window.setFrameOrigin_((fx + dx, fy + dy))

    @objc.python_method
    def _drag_end(self):
        if self._drag is not None and self._drag[4]:
            self._remember_detached()
        self._drag = None

    @objc.python_method
    def _resize_begin(self, edges):
        m = NSEvent.mouseLocation()
        f = self.window.frame()
        self._drag = (m.x, m.y, (f.origin.x, f.origin.y, f.size.width, f.size.height), edges)

    @objc.python_method
    def _resize_move(self):
        if self._drag is None or len(self._drag) != 4:
            return
        mx, my, (x, y, w, h), edges = self._drag
        m = NSEvent.mouseLocation()
        dx, dy = m.x - mx, m.y - my
        if "r" in edges:
            w = max(MIN_W, w + dx)
        if "l" in edges:
            nw = max(MIN_W, w - dx)
            x, w = x + w - nw, nw
        if "t" in edges:
            h = max(MIN_H, h + dy)
        if "b" in edges:
            nh = max(MIN_H, h - dy)
            y, h = y + h - nh, nh
        self.set_frame(x, y, w, h)

    @objc.python_method
    def _resize_end(self):
        self._drag = None
        self._remember_detached()

    @objc.python_method
    def _remember_detached(self):
        f = self.window.frame()
        self._frame_detached = (f.origin.x, f.origin.y, f.size.width, f.size.height)
        self.on_place(True, [round(v, 1) for v in self._frame_detached])

    @objc.python_method
    def _place_under_status_item(self):
        button = self.status_item.button()
        bw = button.window().frame()
        screen = button.window().screen() or NSScreen.mainScreen()
        vis = screen.visibleFrame()
        x = bw.origin.x + bw.size.width / 2 - W / 2
        x = max(vis.origin.x + 8, min(x, vis.origin.x + vis.size.width - W - 8))
        h = self.window.frame().size.height
        self.window.setFrame_display_(NSMakeRect(x, bw.origin.y - 6 - h, W, h), True)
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
        if self.detached:
            self.window.orderFrontRegardless()
        else:
            self._place_under_status_item()
        self.window.makeKeyAndOrderFront_(None)  # key without activating Wingman: the app you are in stays in front
        self.window.makeFirstResponder_(self.input)
        self._remember_frame()

    @objc.python_method
    def _close(self):
        self.window.orderOut_(None)
        self._frame_cg = None

    def statusClicked_(self, sender):
        """Left click: open or close an attached panel; a detached one comes forward if hidden, and is attached
        again if shown. Right click (or ctrl): the menu."""
        event = NSApplication.sharedApplication().currentEvent()
        if event is not None and (event.type() == 4 or event.modifierFlags() & (1 << 18)):
            self._status_menu()
        elif self.detached and self.window.isVisible():
            self.attach()
            self._open()
        elif self.window.isVisible():
            self._close()
        else:
            self._open()

    @objc.python_method
    def _status_menu(self):
        menu = NSMenu.alloc().init()
        place = ("Attach to the menu bar", "attachClicked:") if self.detached else ("Float the panel", "detachClicked:")
        for title, action in (place, ("Settings…", "settingsClicked:"), (None, None), ("Quit Wingman", "quitClicked:")):
            if title is None:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
            item.setTarget_(self)
            menu.addItem_(item)
        self.status_item.popUpStatusItemMenu_(menu)

    def attachClicked_(self, sender):
        self.attach()
        self._open()

    def detachClicked_(self, sender):
        self.float_full()
        self._open()

    def settingsClicked_(self, sender):
        self.on_settings()

    def quitClicked_(self, sender):
        self.on_quit()

    @objc.python_method
    def _outside_click(self, event):
        """A click in another app closes an attached panel, unless a task runs or it asks you something. A detached
        panel stays."""
        if self.detached:
            return
        if self.window.isVisible() and self.face.confirm is None and not (self.face.card and self.face.card.running):
            self._close()

    # ------------------------------------------------------------------ actions (main thread)

    def submitted_(self, sender):
        if self._dictation_key is not None:
            return
        text = str(self.input.stringValue()).strip()
        if not text and self._confirm_event is not None:
            if self.face.confirm_key_ok(self._confirm_shown_at, time.monotonic()):
                self._answer(True)  # Return, pressed on purpose after the card had armed
        elif text:
            self.input.setStringValue_("")
            self._layout_ask()
            self.on_submit(text)

    def controlTextDidChange_(self, note):
        self._layout_ask()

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
        if self.window.isVisible() and (self.face.is_busy() or self._live_views or self._dictation_key is not None):
            self.render()

    def windowDidBecomeKey_(self, note):
        self._is_key = True

    def windowDidResignKey_(self, note):
        self._is_key = False

    # ------------------------------------------------------------------ thread-safe API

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
    def event(self, ev) -> None:
        """One event of the stream (log_text.Renderers' subscriber), from any thread. Queued; the main thread
        applies everything queued at once and draws at most every RENDER_EVERY_S."""
        with self._lock:
            pending = bool(self._events)
            self._events.append(ev)
        if not pending:
            AppHelper.callAfter(self._apply_events)

    @objc.python_method
    def _apply_events(self) -> None:
        with self._lock:
            queue, self._events = self._events, []
        for ev in queue:
            try:
                self.face.apply(ev)
            except Exception:  # noqa: BLE001 - one odd event must not lose the rest of the batch
                pass
        self._draw_soon()

    @objc.python_method
    def _draw_soon(self) -> None:
        wait = RENDER_EVERY_S - (time.monotonic() - self._drawn_at)
        if wait <= 0 or not self._live:
            self.render()
        elif not self._draw_pending:
            self._draw_pending = True

            def later():
                self._draw_pending = False
                self.render()
            AppHelper.callLater(wait, later)

    @objc.python_method
    def set_status(self, state: str, detail: str = "") -> None:
        """A status the app itself sets (loading a model, listening): drawn like the stream's own."""
        ev = Status(state=state, detail=detail)

        def apply():
            if state == "idle" and self._recording_key:
                self._recording_key = False
        AppHelper.callAfter(apply)
        self.event(ev)

    @objc.python_method
    def dictate(self, kind: str, text: str = "") -> None:
        """dictation.LiveWords' on_change: "listen", "words" or "release", coalesced to the newest words."""
        with self._lock:
            queue = self._dictation_queue
            pending = bool(queue)
            if kind == "words" and queue and queue[-1][0] == "words":
                queue[-1] = (kind, text)
            else:
                queue.append((kind, text))
        if not pending:
            AppHelper.callAfter(self._apply_dictation)

    @objc.python_method
    def _apply_dictation(self) -> None:
        with self._lock:
            queue, self._dictation_queue = self._dictation_queue, []
        now, dic = self.clock(), self.face.dictation
        for kind, text in queue:
            if kind == "listen":
                dic.listen(now)
            elif kind == "words":
                dic.words(text, now)
            else:
                dic.release(now)
        self.render()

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
    def set_text_size(self, size: str) -> None:
        def apply():
            self.scale = d.TEXT_SCALE.get(size, 1.0)
            self._ask_goal = 0.0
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
        """While Wingman uses the real cursor, its clicks pass through the panel and the marker's pill (not Settings
        or a dialog: a click under those is refused, docs/real-cursor-checklist.md). Blocks until applied
        (click_through.ClickThrough calls it around each real-cursor action)."""
        self._on_main(lambda: self._click_through(on))

    @objc.python_method
    def _click_through(self, on: bool) -> None:
        from wingman.live import own_windows

        self.window.setIgnoresMouseEvents_(on)
        own_windows.set_passive(self.window.windowNumber(), on)  # a real click through it reaches the window below
        if self.marker is not None:
            self.marker.set_click_through(on)

    @objc.python_method
    def ask_confirm(self, description: str, reason: str, timeout: float = 60.0) -> bool | None:
        """The card asks with Deny / Allow (the panel opens if it was closed) and waits. It shows the question as
        asked (the gate's own sentence). It never turns a keystroke he was typing into an approval: the panel is not
        made key if he typed in the last few seconds, and Return counts only after a short arming delay. No answer
        within `timeout` is None: Deny for now, never remembered as his answer."""
        ev = threading.Event()
        self._confirm_event, self._confirm_answer = ev, False
        self._confirm_shown_at = time.monotonic()

        def show():
            acting = next((r for r in reversed(self.face.rows) if r.kind == "action" and r.state == RUNNING), None)
            self.face.ask(self.face.card_question(description, acting.text if acting is not None else ""), reason)
            self.render(force=True)
            self._confirm_shown_at = time.monotonic()
            if self._live:
                if not self.window.isVisible():
                    self._open()
                if self.face.may_take_keys(self.last_typed(), time.monotonic()):
                    self.window.makeKeyAndOrderFront_(None)  # Return = Allow, once armed
                else:
                    self.window.orderFront_(None)  # he is typing elsewhere: a click answers it

        AppHelper.callAfter(show)
        answered = ev.wait(timeout)
        answer = self._confirm_answer if answered else None
        self._confirm_event = None
        AppHelper.callAfter(lambda: (self.face.answered(bool(answer)), self.render(force=True)))
        return answer

    @objc.python_method
    def _on_main(self, fn):
        if threading.current_thread() is threading.main_thread():
            fn()
            return
        done = threading.Event()

        def run():
            try:
                fn()
            finally:
                done.set()

        AppHelper.callAfter(run)
        done.wait(1.0)

