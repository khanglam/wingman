"""Wingman's face: a slim pill at the top centre of the screen, in the spirit of Skydive.

            ╭──────────────────────────────────────────────────────────╮
            │ ●  Ask Wingman…  · hold F13 to talk          ▁▃▅▃▁  ■  ⋯ │   the pill
            ╰──────────────────────────────────────────────────────────╯
                 “open notes and make a groceries list”                    captions: what you said,
                 Opening Notes                                             what it's doing; they fade
                                                                           (click-through window)
  ⋯ menu (SettingsMenu, shared with the popover): Model ▸ · Ask before ▸ · Mode ▸ · Talk key ▸ · Show transcript ·
  Speak replies · Interface ▸ · Quit
  Asking for your OK turns the pill amber:  ●  Allow clicking “Send”?        [Deny] [Allow ↩]

The pill is a non-activating panel: clicking or typing in it never takes focus away from the app Wingman is
working in. Methods without a leading underscore are safe to call from any thread.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

import objc
import Quartz
from AppKit import (
    NSAppearance,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSAttributedString,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSButton,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSImage,
    NSImageSymbolConfiguration,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSObject,
    NSPanel,
    NSScreen,
    NSScrollView,
    NSStatusWindowLevel,
    NSTextField,
    NSTextView,
    NSView,
)
from PyObjCTools import AppHelper

W = 580
PILL_H = 52
CAPTION_W = 520
CAPTION_LINE_H = 26
CAPTION_KEEP_S = 7.0
TRANSCRIPT_H = 260
GAP = 8

STATES = {  # state -> (orb colour, pulse?, default text)
    "idle": ((0.62, 0.62, 0.68), False, ""),
    "listening": ((1.0, 0.30, 0.32), True, "Listening…"),
    "thinking": ((0.66, 0.50, 1.0), True, "Thinking…"),
    "acting": ((0.25, 0.85, 0.50), False, "Working…"),
    "watching": ((0.36, 0.70, 1.0), True, "Checking…"),
    "paused": ((1.0, 0.70, 0.20), False, "Paused — you took over. Talk, type, or press ▶"),
    "done": ((0.25, 0.85, 0.50), False, ""),
    "stopped": ((0.62, 0.62, 0.68), False, ""),
    "error": ((1.0, 0.30, 0.32), False, ""),
    "loading": ((0.66, 0.50, 1.0), True, "Loading model…"),
    "confirm": ((1.0, 0.70, 0.20), False, ""),
}
BUSY = {"listening", "thinking", "acting", "watching", "loading", "paused"}
ASK_MODES = [("Risky actions only", "risky"), ("Every action", "all"), ("Never", "never")]
TALK_PRESETS = [("Right ⌥", "right_option"), ("F13", "f13"), ("Mouse 4", "mouse4"), ("Mouse 5", "mouse5")]
TRANSCRIPT_COLOURS = {"🗣": (1, 1, 1), "⌨️": (1, 1, 1), "💬": (0.72, 0.84, 1.0), "✅": (0.5, 0.95, 0.65),
                      "🛑": (1, 0.62, 0.55), "❌": (1, 0.5, 0.5), "⏸": (1, 0.8, 0.45), "⏹": (1, 0.8, 0.45)}


def rgb(r, g, b, a=1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a)


def symbol(name: str, size: float = 13, weight: float = 0.3):
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    return img.imageWithSymbolConfiguration_(NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, weight))


def frosted(frame, radius):
    """A solid near-black rounded surface. (A vibrancy material looked washed-out grey over white pages.)"""
    v = NSView.alloc().initWithFrame_(frame)
    v.setWantsLayer_(True)
    v.layer().setBackgroundColor_(Quartz.CGColorCreateSRGB(0.09, 0.09, 0.11, 0.96))
    v.layer().setCornerRadius_(radius)
    v.layer().setMasksToBounds_(True)
    v.layer().setBorderWidth_(0.5)
    v.layer().setBorderColor_(Quartz.CGColorCreateSRGB(1, 1, 1, 0.14))
    return v


class KeyablePanel(NSPanel):
    def canBecomeKeyWindow(self):
        return bool(getattr(self, "allows_key", False))

    def canBecomeMainWindow(self):
        return False


def floating_panel(frame, takes_keyboard=False):
    p = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, 0 | (1 << 7), NSBackingStoreBuffered, False)  # borderless | non-activating
    p.setLevel_(NSStatusWindowLevel)
    p.setOpaque_(False)
    p.setBackgroundColor_(NSColor.clearColor())
    p.setHasShadow_(True)
    p.setHidesOnDeactivate_(False)
    p.setCollectionBehavior_((1 << 0) | (1 << 8))  # all spaces | full-screen auxiliary
    p.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameVibrantDark"))
    p.allows_key = takes_keyboard
    return p


class HoldButton(NSButton):
    """on_press when pressed, on_release when let go (NSButton's mouseDown blocks until mouse-up)."""

    def mouseDown_(self, event):
        if getattr(self, "on_press", None):
            self.on_press()
        objc.super(HoldButton, self).mouseDown_(event)
        if getattr(self, "on_release", None):
            self.on_release()


class Waveform(NSView):
    """Five bars that follow the microphone level while you hold the talk key."""

    def initWithFrame_(self, frame):
        self = objc.super(Waveform, self).initWithFrame_(frame)
        if self is not None:
            self.levels = [0.0] * 5
        return self

    @objc.python_method
    def push(self, level):
        self.levels = self.levels[1:] + [level]
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        w, h = self.bounds().size.width, self.bounds().size.height
        bar_w, gap = 3.0, 3.0
        x = (w - (5 * bar_w + 4 * gap)) / 2
        rgb(1.0, 0.42, 0.42).set()
        for i, lv in enumerate(self.levels):
            bh = max(3.0, min(h, h * (0.25 + 0.75 * lv) * (1.0 - abs(i - 2) * 0.12)))
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(x + i * (bar_w + gap), (h - bh) / 2, bar_w, bh), 1.5, 1.5).fill()


class Panel(NSObject):
    # ------------------------------------------------------------------ construction (main thread)

    def initWithModels_current_askMode_talkLabel_showTranscript_(self, models, current, ask_mode, talk_label,
                                                                   show_transcript):
        self = objc.super(Panel, self).init()
        if self is None:
            return None
        noop = lambda *a: None  # noqa: E731
        self.on_submit: Callable[[str], None] = noop
        self.on_stop: Callable[[], None] = noop
        self.on_resume: Callable[[], None] = noop
        self.on_model: Callable[[str], None] = noop
        self.on_ask_mode: Callable[[str], None] = noop
        self.on_talk_press: Callable[[], None] = noop
        self.on_talk_release: Callable[[], None] = noop
        self.on_talk_key_preset: Callable[[str], None] = noop
        self.on_record_talk_key: Callable[[], None] = noop
        self.on_transcript_toggled: Callable[[bool], None] = noop
        self.on_speak_toggled: Callable[[bool], None] = noop
        self.on_quit: Callable[[], None] = noop
        self.on_mode: Callable[[str], None] = noop
        self.on_marker_toggled: Callable[[bool], None] = noop
        self.on_ui_choice: Callable[[str], None] = noop
        self._models, self._current_model, self._ask_mode = models, current, ask_mode
        self._mode = "drive"
        self._ui = "pill"
        self._show_marker = None  # None: the pill has no marker, so the menu does not offer it
        self.menu = SettingsMenu.alloc().initWithOwner_(self)
        self._talk_label = talk_label
        self._show_transcript = show_transcript
        self._speak_replies = False  # set by the app after construction, from prefs / --say
        self._state = "idle"
        self._confirm_event: threading.Event | None = None
        self._confirm_answer = False
        self._captions: list[tuple[float, str, tuple]] = []
        self._pill_cg = (0.0, 0.0, 0.0, 0.0)
        self._transcript_cg = None
        self._is_key = False
        self._build()
        return self

    @objc.python_method
    def _build(self):
        screen = NSScreen.mainScreen().visibleFrame()
        x = screen.origin.x + (screen.size.width - W) / 2
        top = screen.origin.y + screen.size.height - 10

        # the pill
        self.window = floating_panel(NSMakeRect(x, top - PILL_H, W, PILL_H), takes_keyboard=True)
        self.window.setMovableByWindowBackground_(True)
        self.window.setDelegate_(self)
        pill = frosted(NSMakeRect(0, 0, W, PILL_H), PILL_H / 2)
        self.window.setContentView_(pill)
        mid = PILL_H / 2

        self.orb = NSView.alloc().initWithFrame_(NSMakeRect(20, mid - 6, 12, 12))
        self.orb.setWantsLayer_(True)
        self.orb.layer().setCornerRadius_(6)
        self.orb.layer().setShadowOpacity_(0.9)
        self.orb.layer().setShadowRadius_(6)
        self.orb.layer().setShadowOffset_((0, 0))
        self.orb.layer().setMasksToBounds_(False)

        text_x, text_w = 44, W - 44 - 150
        self.status = NSTextField.labelWithString_("")
        self.status.setFont_(NSFont.systemFontOfSize_weight_(15, 0.23))
        self.status.setTextColor_(rgb(1, 1, 1, 0.92))
        self.status.setLineBreakMode_(4)
        self.status.setFrame_(NSMakeRect(text_x, mid - 10, text_w, 20))

        self.input = NSTextField.alloc().initWithFrame_(NSMakeRect(text_x - 2, mid - 11, text_w, 22))
        self.input.setBordered_(False)
        self.input.setBezeled_(False)
        self.input.setDrawsBackground_(False)
        self.input.setFocusRingType_(1)
        self.input.setFont_(NSFont.systemFontOfSize_(15))
        self.input.setTextColor_(NSColor.whiteColor())
        self.input.setTarget_(self)
        self.input.setAction_("submitted:")
        self.input.setDelegate_(self)

        self.wave = Waveform.alloc().initWithFrame_(NSMakeRect(0, 0, 44, 20))
        self.mic = self._icon("mic.fill", None, HoldButton)
        self.mic.on_press = lambda: self.on_talk_press()
        self.mic.on_release = lambda: self.on_talk_release()
        self.stop_btn = self._icon("stop.circle.fill", "stopClicked:", size=17)
        self.resume_btn = self._icon("play.circle.fill", "resumeClicked:", size=17)
        self.more_btn = self._icon("ellipsis", "moreClicked:", size=15)
        self.deny_btn = self._pill_button("Deny", "denyClicked:", (1, 1, 1, 0.14))
        self.allow_btn = self._pill_button("Allow  ↩", "allowClicked:", (0.24, 0.52, 1.0, 1.0))
        self.allow_btn.setKeyEquivalent_("\r")

        # status sits under the (transparent) input, so clicks always land in the text field
        for v in (self.orb, self.status, self.input, self.wave, self.mic, self.stop_btn, self.resume_btn,
                  self.more_btn, self.deny_btn, self.allow_btn):
            pill.addSubview_(v)

        # captions: a click-through window under the pill
        ch = 3 * CAPTION_LINE_H
        self.captions_win = floating_panel(NSMakeRect(x + (W - CAPTION_W) / 2, top - PILL_H - GAP - ch, CAPTION_W, ch))
        self.captions_win.setIgnoresMouseEvents_(True)
        self.captions_win.setHasShadow_(False)
        self.captions_view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, CAPTION_W, ch))
        self.captions_win.setContentView_(self.captions_view)

        # transcript (optional)
        self.transcript_win = floating_panel(NSMakeRect(x, top - PILL_H - GAP - TRANSCRIPT_H, W, TRANSCRIPT_H))
        tv_root = frosted(NSMakeRect(0, 0, W, TRANSCRIPT_H), 16)
        self.transcript_win.setContentView_(tv_root)
        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(10, 10, W - 20, TRANSCRIPT_H - 20))
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        scroll.setBorderType_(0)
        self.text = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, W - 20, TRANSCRIPT_H - 20))
        self.text.setEditable_(False)
        self.text.setDrawsBackground_(False)
        self.text.setTextContainerInset_((4, 4))
        self.text.setAutoresizingMask_(2)
        scroll.setDocumentView_(self.text)
        tv_root.addSubview_(scroll)

        self.window.orderFrontRegardless()
        self.window.addChildWindow_ordered_(self.captions_win, 1)
        self.captions_win.orderFrontRegardless()
        self._apply_state("idle", "")
        self._set_transcript_visible(self._show_transcript)

    @objc.python_method
    def _icon(self, name, action, cls=NSButton, size=14):
        b = cls.alloc().initWithFrame_(NSMakeRect(0, 0, 28, 28))
        b.setBordered_(False)
        b.setImage_(symbol(name, size))
        b.setContentTintColor_(rgb(1, 1, 1, 0.85))
        if action:
            b.setTarget_(self)
            b.setAction_(action)
        return b

    @objc.python_method
    def _pill_button(self, title, action, colour):
        b = NSButton.alloc().initWithFrame_(NSMakeRect(0, 0, 76, 28))
        b.setBordered_(False)
        b.setWantsLayer_(True)
        b.layer().setCornerRadius_(14)
        b.layer().setBackgroundColor_(Quartz.CGColorCreateSRGB(*colour))
        b.setAttributedTitle_(NSAttributedString.alloc().initWithString_attributes_(
            title, {NSForegroundColorAttributeName: NSColor.whiteColor(),
                    NSFontAttributeName: NSFont.systemFontOfSize_weight_(13, 0.3)}))
        b.setTarget_(self)
        b.setAction_(action)
        return b

    # ------------------------------------------------------------------ state rendering (main thread)

    @objc.python_method
    def _apply_state(self, state, detail):
        self._state = state
        colour, pulse, default = STATES.get(state, STATES["idle"])
        cg = Quartz.CGColorCreateSRGB(*colour, 1.0)
        layer = self.orb.layer()
        layer.setBackgroundColor_(cg)
        layer.setShadowColor_(cg)
        layer.removeAllAnimations()
        if pulse:
            anim = Quartz.CABasicAnimation.animationWithKeyPath_("opacity")
            anim.setFromValue_(1.0)
            anim.setToValue_(0.35)
            anim.setDuration_(0.7)
            anim.setAutoreverses_(True)
            anim.setRepeatCount_(1e9)
            layer.addAnimation_forKey_(anim, "pulse")

        confirming = state == "confirm"
        busy = state in BUSY
        text = detail or default
        self.input.setPlaceholderString_("" if (busy or confirming) else f"Ask Wingman…   ·   hold {self._talk_label} to talk")
        self.status.setStringValue_(text if (busy or confirming or state in ("done", "stopped", "error")) else "")
        self.status.setHidden_(bool(str(self.input.stringValue())) or not self.status.stringValue())
        self.input.setHidden_(confirming)
        if state in ("done", "stopped", "error") and text:
            AppHelper.callLater(4.0, self._fade_result, state)

        # right side: [mic|wave] [stop|resume] [⋯]   or   [Deny] [Allow] while asking
        mid = PILL_H / 2
        right = W - 14
        for b in (self.deny_btn, self.allow_btn):
            b.setHidden_(not confirming)
        if confirming:
            self.allow_btn.setFrame_(NSMakeRect(right - 80, mid - 14, 80, 28))
            self.deny_btn.setFrame_(NSMakeRect(right - 166, mid - 14, 76, 28))
            for b in (self.wave, self.mic, self.stop_btn, self.resume_btn, self.more_btn):
                b.setHidden_(True)
            self.status.setFrame_(NSMakeRect(44, mid - 10, W - 44 - 190, 20))
            return
        self.status.setFrame_(NSMakeRect(44, mid - 10, W - 44 - 150, 20))
        self.more_btn.setHidden_(False)
        self.more_btn.setFrame_(NSMakeRect(right - 28, mid - 14, 28, 28))
        right -= 30
        self.resume_btn.setHidden_(state != "paused")
        self.stop_btn.setHidden_(state not in ("listening", "thinking", "acting", "watching"))
        for b in (self.resume_btn, self.stop_btn):
            if not b.isHidden():
                b.setFrame_(NSMakeRect(right - 28, mid - 14, 28, 28))
                right -= 30
        listening = state == "listening"
        self.wave.setHidden_(not listening)
        self.mic.setHidden_(listening)
        if listening:
            self.wave.setFrame_(NSMakeRect(right - 44, mid - 10, 44, 20))
        else:
            self.mic.setFrame_(NSMakeRect(right - 28, mid - 14, 28, 28))

    @objc.python_method
    def _fade_result(self, state):
        if self._state == state:
            self._apply_state("idle", "")

    # ------------------------------------------------------------------ captions & transcript (main thread)

    @objc.python_method
    def _caption(self, text, colour):
        now = time.monotonic()
        self._captions = [c for c in self._captions if now - c[0] < CAPTION_KEEP_S][-2:] + [(now, text, colour)]
        self._render_captions()
        AppHelper.callLater(CAPTION_KEEP_S + 0.05, self._expire_captions)

    @objc.python_method
    def _expire_captions(self):
        now = time.monotonic()
        before = len(self._captions)
        self._captions = [c for c in self._captions if now - c[0] < CAPTION_KEEP_S]
        if len(self._captions) != before:
            self._render_captions()

    @objc.python_method
    def _render_captions(self):
        for v in list(self.captions_view.subviews()):
            v.removeFromSuperview()
        if self._show_transcript:
            return
        y = 3 * CAPTION_LINE_H
        for _, text, colour in self._captions:
            y -= CAPTION_LINE_H
            label = NSTextField.labelWithString_(text)
            label.setFont_(NSFont.systemFontOfSize_weight_(13, 0.2))
            label.setTextColor_(rgb(*colour))
            label.setLineBreakMode_(4)
            size = label.fittingSize()
            w = min(CAPTION_W - 8, size.width + 24)
            chip = NSView.alloc().initWithFrame_(NSMakeRect((CAPTION_W - w) / 2, y + 2, w, CAPTION_LINE_H - 4))
            chip.setWantsLayer_(True)
            chip.layer().setCornerRadius_((CAPTION_LINE_H - 4) / 2)
            chip.layer().setBackgroundColor_(Quartz.CGColorCreateSRGB(0.08, 0.08, 0.1, 0.8))
            label.setFrame_(NSMakeRect(12, (CAPTION_LINE_H - 4 - size.height) / 2, w - 24, size.height))
            chip.addSubview_(label)
            self.captions_view.addSubview_(chip)

    @objc.python_method
    def _append(self, line):
        stripped = line.strip()
        colour = next((c for p, c in TRANSCRIPT_COLOURS.items() if stripped.startswith(p)), (0.8, 0.8, 0.85))
        attrs = {NSForegroundColorAttributeName: rgb(*colour), NSFontAttributeName: NSFont.systemFontOfSize_(12.5)}
        storage = self.text.textStorage()
        storage.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(line + "\n", attrs))
        self.text.scrollRangeToVisible_((storage.length(), 0))
        caption = caption_for(stripped)
        if caption:
            self._caption(*caption)

    @objc.python_method
    def _set_transcript_visible(self, on):
        self._show_transcript = on
        if on:
            self.window.addChildWindow_ordered_(self.transcript_win, 1)
            self.transcript_win.orderFrontRegardless()
        else:
            if self.transcript_win.parentWindow():
                self.window.removeChildWindow_(self.transcript_win)
            self.transcript_win.orderOut_(None)
        self._render_captions()
        self._remember_frames()

    @objc.python_method
    def _remember_frames(self):
        main_h = NSScreen.screens()[0].frame().size.height

        def cg(win):
            f = win.frame()
            return (f.origin.x, main_h - (f.origin.y + f.size.height), f.size.width, f.size.height)

        self._pill_cg = cg(self.window)
        self._transcript_cg = cg(self.transcript_win) if self._show_transcript else None

    # ------------------------------------------------------------------ the ⋯ menu (main thread)

    def moreClicked_(self, sender):
        self.menu.popUp(sender)

    @objc.python_method
    def begin_record_talk_key(self):
        self._apply_state("confirm", "Press the key or mouse button to talk with…   (Esc cancels)")
        for b in (self.deny_btn, self.allow_btn):
            b.setHidden_(True)

    @objc.python_method
    def toggle_transcript(self):
        self._set_transcript_visible(not self._show_transcript)
        self.on_transcript_toggled(self._show_transcript)

    # ------------------------------------------------------------------ other actions (main thread)

    def submitted_(self, sender):
        text = str(self.input.stringValue()).strip()
        if text:
            self.input.setStringValue_("")
            self.on_submit(text)

    def controlTextDidChange_(self, note):
        self.status.setHidden_(bool(str(self.input.stringValue())) or not self.status.stringValue())

    def stopClicked_(self, sender):
        self.on_stop()

    def resumeClicked_(self, sender):
        self.on_resume()

    def allowClicked_(self, sender):
        self._answer(True)

    def denyClicked_(self, sender):
        self._answer(False)

    @objc.python_method
    def _answer(self, ok):
        if self._confirm_event is not None:
            self._confirm_answer = ok
            self._confirm_event.set()

    def windowDidMove_(self, note):
        self._remember_frames()

    def windowDidBecomeKey_(self, note):
        self._is_key = True

    def windowDidResignKey_(self, note):
        self._is_key = False

    # ------------------------------------------------------------------ thread-safe API

    @objc.python_method
    def ui_owns(self, pos=None) -> bool:
        """True if `pos` (CG coordinates) is on the pill or transcript, or (pos None) the pill has keyboard focus."""
        if pos is None:
            return self._is_key
        for r in (self._pill_cg, self._transcript_cg):
            if r and r[0] <= pos[0] <= r[0] + r[2] and r[1] <= pos[1] <= r[1] + r[3]:
                return True
        return False

    @objc.python_method
    def append(self, line: str) -> None:
        AppHelper.callAfter(self._append, line)

    @objc.python_method
    def set_status(self, state: str, detail: str = "") -> None:
        AppHelper.callAfter(self._apply_state, state, detail)

    @objc.python_method
    def set_level(self, level: float) -> None:
        AppHelper.callAfter(self.wave.push, level)

    @objc.python_method
    def set_talk_label(self, label: str) -> None:
        def apply():
            self._talk_label = label
            self._apply_state("idle", "")
        AppHelper.callAfter(apply)

    @objc.python_method
    def set_model(self, name: str) -> None:
        def apply():
            self._current_model = name
        AppHelper.callAfter(apply)

    @objc.python_method
    def event(self, record: dict) -> None:
        """The session's events (session.on_event): the pill shows status and log lines only."""

    @objc.python_method
    def set_mode(self, mode: str, locked: bool = False) -> None:
        def apply():
            self._mode = mode
        AppHelper.callAfter(apply)

    @objc.python_method
    def capture_anchor(self) -> int:
        """The window screen captures stop below (ScreenStream.exclude_window_id): Wingman's own UI is left out."""
        return int(self.window.windowNumber())

    @objc.python_method
    def set_click_through(self, on: bool) -> None:
        """While Wingman clicks, let its clicks pass through the pill to the app underneath. Blocks until applied."""
        self._on_main(lambda: self.window.setIgnoresMouseEvents_(on))

    @objc.python_method
    def ask_confirm(self, description: str, reason: str, timeout: float = 60.0) -> bool:
        """Turn the pill amber with Allow / Deny and wait. No answer within `timeout` means Deny."""
        ev = threading.Event()
        self._confirm_event, self._confirm_answer = ev, False

        def show():
            self._apply_state("confirm", f"Allow: {description}?")
            self.status.setToolTip_(reason)
            self.window.makeKeyAndOrderFront_(None)  # so Return = Allow

        AppHelper.callAfter(show)
        ev.wait(timeout)
        answer = self._confirm_answer
        self._confirm_event = None
        AppHelper.callAfter(lambda: self._apply_state("acting" if answer else "idle", ""))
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


MODE_TITLES = [("Dry-run: show the steps, do nothing", "dry_run"), ("Background: never use my cursor", "background"),
               ("Drive: may use my cursor", "drive")]
UI_TITLES = [("Menu-bar popover", "popover"), ("Slim pill", "pill")]


class SettingsMenu(NSObject):
    """The settings menu (the pill's ⋯, the popover's gear): model, ask before, mode, talk key, transcript, speech,
    the marker and the interface, quit. It reads and sets the owner's _fields and calls its on_* callbacks."""

    def initWithOwner_(self, owner):
        self = objc.super(SettingsMenu, self).init()
        if self is None:
            return None
        self.owner = owner
        return self

    @objc.python_method
    def popUp(self, sender):
        o = self.owner
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)

        def item(title, action, value=None, checked=False):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
            it.setTarget_(self)
            if value is not None:
                it.setRepresentedObject_(value)
            it.setState_(1 if checked else 0)
            return it

        def submenu(title, entries):
            parent = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, "")
            sub = NSMenu.alloc().init()
            for e in entries:
                sub.addItem_(e)
            parent.setSubmenu_(sub)
            menu.addItem_(parent)

        submenu("Model", [item(f"{n}   {'— hears audio directly' if hears else ''}".rstrip(), "modelPicked:", n,
                               n == o._current_model) for n, hears in o._models])
        submenu("Ask before", [item(t, "askPicked:", v, v == o._ask_mode) for t, v in ASK_MODES])
        submenu("Mode", [item(t, "modePicked:", v, v == o._mode) for t, v in MODE_TITLES])
        talk = [item(t, "talkPresetPicked:", v, t == o._talk_label) for t, v in TALK_PRESETS]
        if o._talk_label not in [t for t, _ in TALK_PRESETS]:
            talk.insert(0, item(o._talk_label, None, None, True))
        submenu(f"Talk key: {o._talk_label}",
                talk + [NSMenuItem.separatorItem(), item("Record a key or mouse button…", "recordTalkKey:")])
        menu.addItem_(NSMenuItem.separatorItem())
        menu.addItem_(item("Show transcript", "toggleTranscript:", None, o._show_transcript))
        menu.addItem_(item("Speak replies", "toggleSpeak:", None, o._speak_replies))
        if o._show_marker is not None:
            menu.addItem_(item("Show marker", "toggleMarker:", None, o._show_marker))
        submenu("Interface (next launch)", [item(t, "uiPicked:", v, v == o._ui) for t, v in UI_TITLES])
        menu.addItem_(NSMenuItem.separatorItem())
        menu.addItem_(item("Quit Wingman", "quitClicked:"))
        menu.popUpMenuPositioningItem_atLocation_inView_(None, (0, sender.bounds().size.height + 4)
                                                         if sender.isFlipped() else (0, -6), sender)

    def modelPicked_(self, it):
        self.owner._current_model = str(it.representedObject())
        self.owner.on_model(self.owner._current_model)

    def askPicked_(self, it):
        self.owner._ask_mode = str(it.representedObject())
        self.owner.on_ask_mode(self.owner._ask_mode)

    def modePicked_(self, it):
        self.owner.on_mode(str(it.representedObject()))

    def talkPresetPicked_(self, it):
        self.owner.on_talk_key_preset(str(it.representedObject()))

    def recordTalkKey_(self, it):
        self.owner.begin_record_talk_key()
        self.owner.on_record_talk_key()

    def toggleTranscript_(self, it):
        self.owner.toggle_transcript()

    def toggleSpeak_(self, it):
        self.owner._speak_replies = not self.owner._speak_replies
        self.owner.on_speak_toggled(self.owner._speak_replies)

    def toggleMarker_(self, it):
        self.owner.on_marker_toggled(not self.owner._show_marker)

    def uiPicked_(self, it):
        self.owner._ui = str(it.representedObject())
        self.owner.on_ui_choice(self.owner._ui)

    def quitClicked_(self, it):
        self.owner.on_quit()


def caption_for(line: str):
    """Which transcript lines become captions under the pill, and in what colour."""
    if line.startswith(("🗣", "⌨️")):
        return f"“{line.split(' ', 1)[-1].strip()}”", (1, 1, 1, 0.95)
    if line.startswith("▶"):
        return line[1:].split("  (")[0].strip(), (0.82, 0.86, 0.92, 0.95)
    if line.startswith("💬"):
        return line[1:].strip(), (0.72, 0.84, 1.0, 1.0)
    if line.startswith(("✅", "🛑", "❌", "⏹")):
        return line, (1, 1, 1, 0.9)
    return None


def start_app() -> None:
    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)


def run_app() -> None:
    AppHelper.runEventLoop(installInterrupt=True)


def quit_app() -> None:
    AppHelper.callAfter(lambda: NSApplication.sharedApplication().terminate_(None))
