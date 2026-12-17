"""The companion marker: a small diamond that shows where Wingman is and what it is doing.

     ◆                      idle: beside your cursor               listening: rings that follow your voice
     ◆ ● Working  ■         working: glides to what it acts on     thinking: a light shimmer
     ◆ ● Paused   ■         paused: amber and still                error: one shake, red, in plain words
     ◆ ● Done     ■         done: green, with a tick

It is an overlay that never takes input (the mark is click-through; only the small pill's stop button takes a
click, and Wingman's own clicks pass through it too), is left out of Wingman's screen captures (it sits above the
capture anchor and is never shared), and it only ever moves itself: it never moves your cursor. What it shows comes
from timeline.Timeline.marker(); its movement from timeline.marker_spot / glide. The painters are plain functions
so a state can be drawn offscreen.
"""

from __future__ import annotations

import math
import time

import objc
from AppKit import (NSApplication, NSBackingStoreBuffered, NSColor, NSEvent, NSMakeRect, NSObject, NSScreen,
                    NSTimer)

from wingman.live import drawing as d
from wingman.live.drawing import SEMIBOLD, Tap, canvas, font
from wingman.live.panel import KeyablePanel
from wingman.live.timeline import Marker, glide, marker_spot

MARK_BOX = 56.0      # the mark's window: room for the rings around the diamond
MARK_SIZE = 22.0     # the diamond, tip to tip
PILL_H = 28.0
SHAKE_S = 0.5
LEVEL = 101          # NSPopUpMenuWindowLevel: above the panel (and so above the capture anchor)


def paint_mark(p: d.Palette, view_size: float, kind: str, phase: float, level: float = 0.0,
               trail: list | None = None, shake_t: float | None = None) -> None:
    """Draw the marker for `kind` at the centre of a square view. phase: seconds (animations); level: the mic level
    while listening; trail: earlier centres (view coordinates) while it flies; shake_t: seconds since an error."""
    c = view_size / 2
    cx, cy = c, c
    if kind == "error" and shake_t is not None and shake_t < SHAKE_S:
        cx += math.sin(shake_t * 50) * 3.5 * (1 - shake_t / SHAKE_S)
    colour = {"paused": p.hold, "waiting": p.hold, "error": p.cutaway, "done": p.landed}.get(kind, p.accent)
    if kind == "listening":  # two rings that breathe with your voice
        for i in range(2):
            t = (phase * 0.9 + i * 0.5) % 1.0
            r = MARK_SIZE * 0.55 + t * (MARK_SIZE * 0.45 + 6 * level)
            ring = d.circle(cx, cy, r)
            ring.setLineWidth_(2.0)
            d.ns(colour, 0.55 * (1 - t)).set()
            ring.stroke()
    if trail:  # working: a short fading trail behind it as it flies
        for i, (tx, ty) in enumerate(trail):
            a = 0.10 + 0.25 * (i + 1) / len(trail)
            d.ns(colour, a).set()
            d.diamond(tx, ty, MARK_SIZE * (0.45 + 0.35 * (i + 1) / len(trail))).fill()
    for r, a in ((MARK_SIZE * 0.66, 0.06), (MARK_SIZE * 0.56, 0.10)):  # a faint glow, not a badge
        d.ns(colour, a).set()
        d.circle(cx, cy, r).fill()
    d.draw_mark(cx, cy, MARK_SIZE, colour)
    if kind == "thinking":  # a light band sweeping across
        from AppKit import NSGraphicsContext

        ctx = NSGraphicsContext.currentContext()
        ctx.saveGraphicsState()
        d.diamond(cx, cy, MARK_SIZE).addClip()
        x = cx - MARK_SIZE + ((phase * 0.8) % 1.0) * MARK_SIZE * 2
        band = d.rounded(x - 3, cy - MARK_SIZE, 6, MARK_SIZE * 2, 3)
        d.ns((1, 1, 1, 0.38)).set()
        band.fill()
        ctx.restoreGraphicsState()
    white = (1, 1, 1, 1)
    if kind in ("paused", "waiting"):
        for dx in (-2.6, 2.6):
            d.fill_rounded(NSMakeRect(cx + dx - 1.3, cy - 4, 2.6, 8), 1.2, white)
    elif kind == "error":
        d.fill_rounded(NSMakeRect(cx - 1.3, cy - 5.5, 2.6, 7), 1.2, white)
        d.ns(white).set()
        d.circle(cx, cy + 4.2, 1.5).fill()
    elif kind == "done":
        d.check(cx, cy + 0.5, 9, white, 2.0)


def pill_width(text: str, stop: bool = True) -> float:
    return 28 + d.text_width(text, font(13, SEMIBOLD)) + 8 + (30 if stop else 8)


def paint_pill(p: d.Palette, view, b, kind: str, text: str, stop: bool) -> None:
    """The label pill: a state dot, a few words, and a stop button (drawn by its own view)."""
    d.fill_rounded(b, b.size.height / 2, p.surface, p.hairline_strong, 0.5)
    d.ns(d.state_colour(p, kind)).set()
    d.circle(14 + 3.5, b.size.height / 2, 3.5).fill()
    room = b.size.width - 28 - (30 if stop else 8)
    d.styled([(text, font(13, SEMIBOLD), p.ink)]).drawInRect_(NSMakeRect(28, 5, room + 4, 18))


def paint_stop(p: d.Palette, view, b) -> None:
    d.fill_rounded(b, 6, p.raised if p.dark else p.sunken)
    d.fill_rounded(NSMakeRect(b.size.width / 2 - 3.5, b.size.height / 2 - 3.5, 7, 7), 1.5, p.ink)


class MarkerOverlay(NSObject):
    def initWithTimeline_(self, timeline):
        self = objc.super(MarkerOverlay, self).init()
        if self is None:
            return None
        self.tl = timeline
        self.on_stop = lambda: None
        self.enabled = False
        self.level = 0.0
        self.pos: tuple[float, float] | None = None  # the mark's centre, screen points, top-left origin
        self.trail: list[tuple[float, float]] = []
        self.shown = Marker("idle", "", None, False)
        self._error_at: float | None = None
        self._last_tick = time.monotonic()
        self._pill_cg = None
        self._through = False
        self._build()
        return self

    @objc.python_method
    def _panel(self, w, h):
        win = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, w, h), 0 | (1 << 7), NSBackingStoreBuffered, False)
        win.setLevel_(LEVEL)
        win.setOpaque_(False)
        win.setBackgroundColor_(NSColor.clearColor())
        win.setHasShadow_(False)
        win.setHidesOnDeactivate_(False)
        win.setCollectionBehavior_((1 << 0) | (1 << 4) | (1 << 8))  # all spaces | stationary | full-screen aux.
        win.setSharingType_(0)  # never in a screen capture
        win.allows_key = False
        return win

    @objc.python_method
    def _build(self):
        self.mark_win = self._panel(MARK_BOX, MARK_BOX)
        self.mark_win.setIgnoresMouseEvents_(True)  # never takes a click
        self.mark_view = canvas(NSMakeRect(0, 0, MARK_BOX, MARK_BOX), self._paint_mark)
        self.mark_win.setContentView_(self.mark_view)
        self.pill_win = self._panel(120, PILL_H)
        self.pill_view = canvas(NSMakeRect(0, 0, 120, PILL_H), self._paint_pill)
        self.stop_view = canvas(NSMakeRect(0, 5, 18, 18), lambda v, b: paint_stop(self._palette(), v, b), Tap)
        self.stop_view.on_click = lambda: self.on_stop()
        self.pill_view.addSubview_(self.stop_view)
        self.pill_win.setContentView_(self.pill_view)
        self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1 / 30, self, "tick:", None, True)

    @objc.python_method
    def _palette(self):
        name = NSApplication.sharedApplication().effectiveAppearance().bestMatchFromAppearancesWithNames_(
            ["NSAppearanceNameAqua", "NSAppearanceNameDarkAqua"])
        return d.palette(str(name) == "NSAppearanceNameDarkAqua")

    @objc.python_method
    def _paint_mark(self, view, b):
        origin = self._origin()
        trail = [(tx - origin[0], ty - origin[1]) for tx, ty in self.trail] if self.shown.kind == "working" else None
        shake = time.monotonic() - self._error_at if self._error_at is not None else None
        paint_mark(self._palette(), MARK_BOX, self.shown.kind, time.monotonic(), self.level, trail, shake)

    @objc.python_method
    def _paint_pill(self, view, b):
        paint_pill(self._palette(), view, b, self.shown.kind, self.shown.label, self.shown.stop)

    @objc.python_method
    def _origin(self):
        x, y = self.pos or (0.0, 0.0)
        return (x - MARK_BOX / 2, y - MARK_BOX / 2)

    # ------------------------------------------------------------------ main thread

    @objc.python_method
    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        if not on:
            self.mark_win.orderOut_(None)
            self.pill_win.orderOut_(None)
            self._pill_cg = None

    @objc.python_method
    def set_level(self, level: float) -> None:
        self.level = max(0.0, min(1.0, level))

    @objc.python_method
    def set_click_through(self, on: bool) -> None:
        self._through = on
        self.pill_win.setIgnoresMouseEvents_(on or not self.shown.stop)

    @objc.python_method
    def pill_rect_cg(self):
        return self._pill_cg

    def tick_(self, timer):
        now = time.monotonic()
        dt, self._last_tick = now - self._last_tick, now
        if not self.enabled:
            return
        m = self.tl.marker()
        if m.kind == "error" and self.shown.kind != "error":
            self._error_at = now
        self.shown = m
        main_h = NSScreen.screens()[0].frame().size.height
        mouse = NSEvent.mouseLocation()  # reads where your cursor is; never moves it
        target = marker_spot(m, (mouse.x, main_h - mouse.y))
        before = self.pos
        self.pos = target if self.pos is None else glide(self.pos, target, dt, rate=7.0 if m.point else 14.0)
        if m.kind == "working" and before is not None and before != self.pos:
            self.trail = (self.trail + [before])[-4:]
        elif self.trail:
            self.trail = self.trail[1:]
        x, y = self._origin()
        self.mark_win.setFrameOrigin_((x, main_h - y - MARK_BOX))
        if not self.mark_win.isVisible():
            self.mark_win.orderFrontRegardless()
        self.mark_view.setNeedsDisplay_(True)
        if m.label:
            w = pill_width(m.label, m.stop)
            px, py = self.pos[0] + MARK_SIZE / 2 + 8, self.pos[1] - PILL_H / 2
            self.pill_win.setFrame_display_(NSMakeRect(px, main_h - py - PILL_H, w, PILL_H), True)
            self.pill_view.setFrame_(NSMakeRect(0, 0, w, PILL_H))
            self.stop_view.setFrame_(NSMakeRect(w - 24, 5, 18, 18))
            self.stop_view.setHidden_(not m.stop)
            self.pill_win.setIgnoresMouseEvents_(self._through or not m.stop)
            self.pill_view.setNeedsDisplay_(True)
            if not self.pill_win.isVisible():
                self.pill_win.orderFrontRegardless()
            self._pill_cg = (px, py, w, PILL_H) if m.stop else None
        elif self.pill_win.isVisible():
            self.pill_win.orderOut_(None)
            self._pill_cg = None
