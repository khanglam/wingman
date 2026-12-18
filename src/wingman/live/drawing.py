"""Colours, the Wingman marker shape and small drawing helpers for the popover and the marker.

Everything is drawn in drawRect (no layer properties), so a view renders the same offscreen
(cacheDisplayInRect:toBitmapImageRep:) as on screen.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from AppKit import (NSAttributedString, NSBezierPath, NSColor, NSFont, NSFontAttributeName,
                    NSForegroundColorAttributeName, NSMakeRect, NSMutableParagraphStyle,
                    NSPanel, NSParagraphStyleAttributeName, NSTextField, NSView)

Colour = tuple  # (r, g, b, a), sRGB


class KeyablePanel(NSPanel):
    """A non-activating panel (the popover, its anchor, the marker) that takes the keyboard only when allowed."""

    def canBecomeKeyWindow(self):
        return bool(getattr(self, "allows_key", False))

    def canBecomeMainWindow(self):
        return False


@dataclass(frozen=True)
class Palette:
    dark: bool
    surface: Colour
    sunken: Colour
    raised: Colour        # the selected segment, keycaps, the Stop capsule
    ink: Colour
    ink2: Colour
    ink3: Colour
    hairline: Colour
    hairline_strong: Colour
    accent: Colour        # Wingman blue
    accent_soft: Colour
    hold: Colour          # amber: waiting for you, paused
    cutaway: Colour       # red: stop, failed, error, listening
    landed: Colour        # green: done


DARK = Palette(True, surface=(0.114, 0.118, 0.137, 1), sunken=(0.153, 0.157, 0.180, 1),
               raised=(0.212, 0.216, 0.243, 1), ink=(0.95, 0.95, 0.97, 1), ink2=(0.66, 0.67, 0.71, 1),
               ink3=(0.45, 0.46, 0.50, 1), hairline=(1, 1, 1, 0.07), hairline_strong=(1, 1, 1, 0.14),
               accent=(0.36, 0.56, 1.0, 1), accent_soft=(0.36, 0.56, 1.0, 0.20), hold=(0.98, 0.74, 0.25, 1),
               cutaway=(0.96, 0.36, 0.40, 1), landed=(0.30, 0.82, 0.52, 1))
LIGHT = Palette(False, surface=(1, 1, 1, 1), sunken=(0.949, 0.953, 0.961, 1), raised=(1, 1, 1, 1),
                ink=(0.11, 0.11, 0.13, 1), ink2=(0.42, 0.43, 0.47, 1), ink3=(0.62, 0.63, 0.66, 1),
                hairline=(0, 0, 0, 0.08), hairline_strong=(0, 0, 0, 0.14), accent=(0.17, 0.42, 0.94, 1),
                accent_soft=(0.17, 0.42, 0.94, 0.13), hold=(0.89, 0.62, 0.10, 1), cutaway=(0.88, 0.27, 0.31, 1),
                landed=(0.15, 0.65, 0.40, 1))


def palette(dark: bool) -> Palette:
    return DARK if dark else LIGHT


def ns(c: Colour, alpha: float | None = None):
    r, g, b, a = c
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a if alpha is None else alpha)


def with_alpha(c: Colour, a: float) -> Colour:
    return (c[0], c[1], c[2], a)


def state_colour(p: Palette, state: str) -> Colour:
    """The header dot and the marker, per state."""
    return {"idle": p.ink3, "loading": p.accent, "listening": p.cutaway, "thinking": p.accent,
            "working": p.accent, "waiting": p.hold, "paused": p.hold, "error": p.cutaway,
            "done": p.landed, "observing": p.accent}.get(state, p.ink3)


# ---------------------------------------------------------------- views


class Canvas(NSView):
    """A view that draws itself with a Python function painter(view, bounds). Top-left origin."""

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        painter = getattr(self, "painter", None)
        if painter is not None:
            painter(self, self.bounds())


class Tap(Canvas):
    """A custom-drawn control: on_click on mouse-up inside; on_press / on_release for push-to-talk. Takes the first
    click even when Wingman is not the active app (the panel never activates it)."""

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        if getattr(self, "on_press", None):
            self.on_press()

    def mouseUp_(self, event):
        if getattr(self, "on_release", None):
            self.on_release()
        point = self.convertPoint_fromView_(event.locationInWindow(), None)
        b = self.bounds()
        inside = 0 <= point.x <= b.size.width and 0 <= point.y <= b.size.height
        if inside and getattr(self, "on_click", None):
            self.on_click()


class Flipped(NSView):
    def isFlipped(self):
        return True


def canvas(frame, painter, cls=Canvas):
    v = cls.alloc().initWithFrame_(frame)
    v.painter = painter
    return v


# ---------------------------------------------------------------- shapes


def rounded(x, y, w, h, r):
    return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, w, h), r, r)


def fill_rounded(rect, r, fill: Colour | None, stroke: Colour | None = None, width: float = 0.5):
    x, y, w, h = rect.origin.x, rect.origin.y, rect.size.width, rect.size.height
    if fill is not None:
        ns(fill).set()
        rounded(x, y, w, h, r).fill()
    if stroke is not None:
        path = rounded(x + width / 2, y + width / 2, w - width, h - width, max(0.0, r - width / 2))
        path.setLineWidth_(width)
        ns(stroke).set()
        path.stroke()


def circle(cx, cy, r):
    return NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))


def diamond(cx, cy, size, radius=None):
    """Wingman's marker: a rounded diamond (a square on its point), `size` tall."""
    h = size / 2
    radius = size * 0.16 if radius is None else radius
    pts = [(cx, cy - h), (cx + h, cy), (cx, cy + h), (cx - h, cy)]
    path = NSBezierPath.bezierPath()
    mid = ((pts[3][0] + pts[0][0]) / 2, (pts[3][1] + pts[0][1]) / 2)
    path.moveToPoint_(mid)
    for i in range(4):
        corner, nxt = pts[i], pts[(i + 1) % 4]
        path.appendBezierPathWithArcFromPoint_toPoint_radius_(corner, nxt, radius)
    path.closePath()
    return path


def check(cx, cy, s, colour: Colour, width: float):
    path = NSBezierPath.bezierPath()
    path.moveToPoint_((cx - s * 0.45, cy + s * 0.02))
    path.lineToPoint_((cx - s * 0.12, cy + s * 0.33))
    path.lineToPoint_((cx + s * 0.48, cy - s * 0.32))
    path.setLineWidth_(width)
    path.setLineCapStyle_(1)
    path.setLineJoinStyle_(1)
    ns(colour).set()
    path.stroke()


def cross(cx, cy, s, colour: Colour, width: float):
    path = NSBezierPath.bezierPath()
    for (x0, y0), (x1, y1) in (((-1, -1), (1, 1)), ((-1, 1), (1, -1))):
        path.moveToPoint_((cx + x0 * s / 2, cy + y0 * s / 2))
        path.lineToPoint_((cx + x1 * s / 2, cy + y1 * s / 2))
    path.setLineWidth_(width)
    path.setLineCapStyle_(1)
    ns(colour).set()
    path.stroke()


def draw_glyph(p: Palette, state: str, cx: float, cy: float, phase: float = 0.0, size: float = 16.0):
    """A step's state: done ✓, in progress ⋯ (three pulsing dots), waiting (amber ring), upcoming (hollow), failed
    ✗, note (a small dot)."""
    r = size / 2
    if state == "done":
        ns(p.accent_soft).set()
        circle(cx, cy, r).fill()
        check(cx, cy, size * 0.42, p.accent, 1.6)
    elif state == "active":  # ⋯ in progress: three dots that pulse in turn
        ns(p.accent_soft).set()
        circle(cx, cy, r).fill()
        for i, dx in enumerate((-3.6, 0.0, 3.6)):
            ns(p.accent, 0.45 + 0.55 * max(0.0, math.cos(phase * 5 - i * 0.9))).set()
            circle(cx + dx, cy, 1.4).fill()
    elif state == "waiting":
        ring = circle(cx, cy, r - 2)
        ring.setLineWidth_(2)
        ns(p.hold).set()
        ring.stroke()
    elif state == "upcoming":
        ring = circle(cx, cy, r - 1.5)
        ring.setLineWidth_(1)
        ns(p.ink3).set()
        ring.stroke()
    elif state == "failed":
        ns(p.cutaway, 0.16).set()
        circle(cx, cy, r).fill()
        cross(cx, cy, size * 0.36, p.cutaway, 1.6)
    else:  # note
        ns(p.ink3).set()
        circle(cx, cy, 2.5).fill()


def draw_mark(cx: float, cy: float, size: float, fill: Colour, outline: Colour | None = (1, 1, 1, 0.92),
              shine: bool = True):
    """The marker shape, filled, with a thin light outline and a soft highlight."""
    path = diamond(cx, cy, size)
    ns(fill).set()
    path.fill()
    if shine:
        ns((1, 1, 1, 0.22)).set()
        diamond(cx - size * 0.08, cy - size * 0.12, size * 0.34, size * 0.06).fill()
    if outline is not None:
        path.setLineWidth_(max(1.0, size / 16))
        ns(outline).set()
        path.stroke()


# ---------------------------------------------------------------- text


TEXT_SCALE = {"small": 0.9, "medium": 1.0, "large": 1.15}  # the panel's text size (Settings ▸ Behaviour)


def font(size: float, weight: float = 0.0, mono: bool = False):
    if mono:
        return NSFont.monospacedSystemFontOfSize_weight_(size, weight)
    return NSFont.systemFontOfSize_weight_(size, weight)


SEMIBOLD, BOLD, MEDIUM = 0.3, 0.4, 0.23


def styled(parts: list[tuple[str, object, Colour]], align: int = 0, truncate: bool = True):
    """An attributed string from (text, font, colour) parts, one line truncated at the tail."""
    para = NSMutableParagraphStyle.alloc().init()
    para.setLineBreakMode_(4 if truncate else 0)
    para.setAlignment_(align)
    out = NSAttributedString.alloc().initWithString_("").mutableCopy()
    for text, f, colour in parts:
        out.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
            text, {NSFontAttributeName: f, NSForegroundColorAttributeName: ns(colour),
                   NSParagraphStyleAttributeName: para}))
    return out


def label(frame, parts, align: int = 0, lines: int = 1):
    """A non-editable text field showing `parts` (see styled); lines > 1 wraps up to that many lines, 0 as many as
    it takes."""
    field = NSTextField.labelWithString_("")
    field.setFrame_(frame)
    field.setAttributedStringValue_(styled(parts, align, truncate=lines == 1))
    field.setMaximumNumberOfLines_(lines)
    field.cell().setLineBreakMode_(4 if lines == 1 else 0)
    field.cell().setTruncatesLastVisibleLine_(True)
    field.setSelectable_(False)
    field.setDrawsBackground_(False)
    field.setBezeled_(False)
    return field


def text_width(text: str, f) -> float:
    return float(NSAttributedString.alloc().initWithString_attributes_(text, {NSFontAttributeName: f}).size().width)


def text_height(parts, width: float, lines: int = 0) -> float:
    """The height label(…, lines=lines) needs to show `parts` at `width` (lines 0: as many as it takes). Measured
    by the label's own cell, so its padding is counted the way it is drawn."""
    field = label(((0, 0), (width, 0)), parts, lines=lines)
    return float(math.ceil(field.cell().cellSizeForBounds_(((0, 0), (width, 10000))).height))

