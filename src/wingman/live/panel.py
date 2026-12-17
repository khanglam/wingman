"""The floating panel: Wingman's face, in the style of Skydive's top-centre bar.

  ┌───────────────────────────────────────────────────────────────────────────────┐
  │ ●  Thinking…                        [omni ▾] [Ask: risky ▾] (🎙)(■)(⌄)(×)    │  header
  │ ── Allow: click "Send"?  (it clicks Button "Send")          [Deny] [Allow] ── │  only when asking
  │ 🗣 open notes and make a note called groceries                                │  transcript
  │   ▶ open app Notes  (1.4s)                                                    │  (expandable)
  │ [ Type a request…  (or hold right ⌥ / the mic to talk)                    ]  │  input
  └───────────────────────────────────────────────────────────────────────────────┘

It is a non-activating panel: clicking or typing in it does not take focus away from the app Wingman is working
in. All methods named without a leading underscore are safe to call from any thread.
"""

from __future__ import annotations

import threading
from typing import Callable

import objc
import Quartz
from AppKit import (
    NSAppearance,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSAttributedString,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSImage,
    NSLevelIndicator,
    NSMakeRect,
    NSObject,
    NSPanel,
    NSPopUpButton,
    NSScreen,
    NSScrollView,
    NSStatusWindowLevel,
    NSTextField,
    NSTextView,
    NSView,
    NSVisualEffectView,
)
from PyObjCTools import AppHelper

WIDTH = 640
HEADER_H = 48
CONFIRM_H = 44
TRANSCRIPT_H = 180
INPUT_H = 44
PAD = 12

STATE_STYLE = {  # state -> (dot colour rgb, default text)
    "idle": ((0.55, 0.55, 0.6), "Hold right ⌥ to talk"),
    "listening": ((1.0, 0.27, 0.27), "Listening…"),
    "thinking": ((0.62, 0.45, 1.0), "Thinking…"),
    "acting": ((0.2, 0.85, 0.45), "Working…"),
    "watching": ((0.35, 0.7, 1.0), "Checking the result…"),
    "paused": ((1.0, 0.68, 0.15), "Paused, you took over"),
    "done": ((0.2, 0.85, 0.45), "Done"),
    "stopped": ((0.55, 0.55, 0.6), "Stopped"),
    "error": ((1.0, 0.27, 0.27), "Something went wrong"),
    "loading": ((0.62, 0.45, 1.0), "Loading model…"),
    "confirm": ((1.0, 0.68, 0.15), "Waiting for your OK"),
}
LINE_COLOURS = {"🗣": (1, 1, 1), "⌨️": (1, 1, 1), "💬": (0.75, 0.85, 1.0), "✅": (0.45, 0.95, 0.6),
                "🛑": (1, 0.6, 0.5), "❌": (1, 0.5, 0.5), "⏸": (1, 0.8, 0.4), "⏹": (1, 0.8, 0.4)}
ASK_MODES = [("Ask: risky", "risky"), ("Ask: always", "all"), ("Ask: never", "never")]


def rgb(r, g, b, a=1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a)


def symbol(name: str):
    return NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)


class KeyablePanel(NSPanel):
    """Borderless panels refuse keyboard focus by default; the text field needs it."""

    def canBecomeKeyWindow(self):
        return True

    def canBecomeMainWindow(self):
        return False


class HoldButton(NSButton):
    """Calls on_press when pressed and on_release when let go (NSButton's mouseDown blocks until mouse-up)."""

    def mouseDown_(self, event):
        if getattr(self, "on_press", None):
            self.on_press()
        objc.super(HoldButton, self).mouseDown_(event)
        if getattr(self, "on_release", None):
            self.on_release()


class Panel(NSObject):
    # ------------------------------------------------------------------ construction (main thread)

    def initWithModels_current_askMode_(self, models, current, ask_mode):
        self = objc.super(Panel, self).init()
        if self is None:
            return None
        self.on_submit: Callable[[str], None] = lambda text: None
        self.on_stop: Callable[[], None] = lambda: None
        self.on_resume: Callable[[], None] = lambda: None
        self.on_model: Callable[[str], None] = lambda name: None
        self.on_ask_mode: Callable[[str], None] = lambda mode: None
        self.on_talk_press: Callable[[], None] = lambda: None
        self.on_talk_release: Callable[[], None] = lambda: None
        self.on_quit: Callable[[], None] = lambda: None
        self._expanded = False  # opens on its own with the first activity
        self._confirming = False
        self._confirm_event: threading.Event | None = None
        self._confirm_answer = False
        self._frame_cg = (0.0, 0.0, 0.0, 0.0)  # x, y, w, h in CG (top-left) coordinates, for ui_owns()
        self._is_key = False
        self._build(models, current, ask_mode)
        return self

    @objc.python_method
    def _build(self, models, current, ask_mode):
        h = self._height()
        screen = NSScreen.mainScreen().visibleFrame()
        x = screen.origin.x + (screen.size.width - WIDTH) / 2
        y = screen.origin.y + screen.size.height - h - 10
        style = 0 | (1 << 7)  # borderless | non-activating panel
        p = KeyablePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(x, y, WIDTH, h), style, NSBackingStoreBuffered, False)
        p.setLevel_(NSStatusWindowLevel)
        p.setOpaque_(False)
        p.setBackgroundColor_(NSColor.clearColor())
        p.setHasShadow_(True)
        p.setHidesOnDeactivate_(False)
        p.setMovableByWindowBackground_(True)
        p.setCollectionBehavior_((1 << 0) | (1 << 8))  # all spaces | full-screen auxiliary
        p.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameVibrantDark"))
        p.setDelegate_(self)
        self.window = p

        fx = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, h))
        fx.setMaterial_(13)       # HUD window
        fx.setBlendingMode_(0)    # behind window
        fx.setState_(1)           # always active
        fx.setWantsLayer_(True)
        fx.layer().setCornerRadius_(18)
        fx.layer().setMasksToBounds_(True)
        fx.setAutoresizingMask_(2 | 16)
        p.setContentView_(fx)
        self.root = fx

        # header
        self.dot = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 10, 10))
        self.dot.setWantsLayer_(True)
        self.dot.layer().setCornerRadius_(5)
        self.status = self._label("", 14, bold=True)
        self.status.setLineBreakMode_(4)  # truncate tail
        self.model_popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 132, 26), False)
        self.model_popup.setControlSize_(1)
        self.model_popup.setFont_(NSFont.systemFontOfSize_(12))
        self.model_popup.setTarget_(self)
        self.model_popup.setAction_("modelChanged:")
        self.ask_popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 104, 26), False)
        self.ask_popup.setControlSize_(1)
        self.ask_popup.setFont_(NSFont.systemFontOfSize_(12))
        for title, _ in ASK_MODES:
            self.ask_popup.addItemWithTitle_(title)
        self.ask_popup.selectItemAtIndex_(next((i for i, (_, m) in enumerate(ASK_MODES) if m == ask_mode), 0))
        self.ask_popup.setTarget_(self)
        self.ask_popup.setAction_("askChanged:")
        self.level = NSLevelIndicator.alloc().initWithFrame_(NSMakeRect(0, 0, 44, 10))
        self.level.setLevelIndicatorStyle_(1)  # continuous capacity
        self.level.setMaxValue_(1.0)
        self.level.setHidden_(True)
        self.mic = self._icon_button("mic.fill", None, HoldButton)
        self.mic.on_press = lambda: self.on_talk_press()
        self.mic.on_release = lambda: self.on_talk_release()
        self.mic.setToolTip_("Hold to talk (or hold the right Option key)")
        self.stop_btn = self._icon_button("stop.fill", "stopClicked:")
        self.stop_btn.setToolTip_("Stop the current task (Esc Esc)")
        self.resume_btn = self._icon_button("play.fill", "resumeClicked:")
        self.resume_btn.setToolTip_("Continue")
        self.resume_btn.setHidden_(True)
        self.expand_btn = self._icon_button("chevron.up", "toggleExpand:")
        self.expand_btn.setToolTip_("Show or hide the transcript")
        self.close_btn = self._icon_button("xmark", "quitClicked:")
        self.close_btn.setToolTip_("Quit Wingman")

        # confirm row
        self.confirm_label = self._label("", 13)
        self.confirm_label.setLineBreakMode_(4)
        self.deny_btn = self._text_button("Deny", "denyClicked:")
        self.allow_btn = self._text_button("Allow", "allowClicked:")
        self.allow_btn.setKeyEquivalent_("\r")
        self.allow_btn.setBezelColor_(rgb(0.2, 0.55, 1.0))

        # transcript
        self.scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH - 2 * PAD, TRANSCRIPT_H))
        self.scroll.setHasVerticalScroller_(True)
        self.scroll.setDrawsBackground_(False)
        self.scroll.setBorderType_(0)
        self.text = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH - 2 * PAD, TRANSCRIPT_H))
        self.text.setEditable_(False)
        self.text.setDrawsBackground_(False)
        self.text.setTextContainerInset_((2, 4))
        self.text.setAutoresizingMask_(2)
        self.scroll.setDocumentView_(self.text)

        # input
        self.input = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH - 2 * PAD, 28))
        self.input.setPlaceholderString_("Type a request and press Return  ·  or hold right ⌥ / the mic to talk")
        self.input.setFont_(NSFont.systemFontOfSize_(13))
        self.input.setBezelStyle_(1)  # rounded
        self.input.setFocusRingType_(1)
        self.input.setTarget_(self)
        self.input.setAction_("submitted:")

        for v in (self.dot, self.status, self.model_popup, self.ask_popup, self.level, self.mic, self.stop_btn,
                  self.resume_btn, self.expand_btn, self.close_btn, self.confirm_label, self.deny_btn,
                  self.allow_btn, self.scroll, self.input):
            fx.addSubview_(v)

        self._fill_models(models, current)
        self._apply_status("idle", "")
        self._layout()
        p.orderFrontRegardless()
        self._remember_frame()

    @objc.python_method
    def _label(self, text, size, bold=False):
        f = NSTextField.labelWithString_(text)
        f.setFont_(NSFont.systemFontOfSize_weight_(size, 0.23 if bold else 0.0))
        f.setTextColor_(NSColor.whiteColor())
        return f

    @objc.python_method
    def _icon_button(self, name, action, cls=NSButton):
        b = cls.alloc().initWithFrame_(NSMakeRect(0, 0, 30, 28))
        b.setBezelStyle_(1)
        b.setBordered_(False)
        b.setImage_(symbol(name))
        b.setContentTintColor_(rgb(0.92, 0.92, 0.95))
        if action:
            b.setTarget_(self)
            b.setAction_(action)
        return b

    @objc.python_method
    def _text_button(self, title, action):
        b = NSButton.buttonWithTitle_target_action_(title, self, action)
        b.setControlSize_(1)
        return b

    @objc.python_method
    def _fill_models(self, models, current):
        self.model_popup.removeAllItems()
        for name, hears in models:
            self.model_popup.addItemWithTitle_(name if hears else f"{name} (type only)")
            self.model_popup.lastItem().setRepresentedObject_(name)
        names = [n for n, _ in models]
        if current in names:
            self.model_popup.selectItemAtIndex_(names.index(current))

    # ------------------------------------------------------------------ layout (main thread)

    @objc.python_method
    def _height(self):
        return HEADER_H + INPUT_H + (CONFIRM_H if self._confirming else 0) + (TRANSCRIPT_H if self._expanded else 0)

    @objc.python_method
    def _layout(self):
        h = self._height()
        frame = self.window.frame()
        top = frame.origin.y + frame.size.height
        self.window.setFrame_display_animate_(NSMakeRect(frame.origin.x, top - h, WIDTH, h), True, False)
        self.root.setFrame_(NSMakeRect(0, 0, WIDTH, h))

        y = h - HEADER_H  # header occupies [y, h]
        mid = y + HEADER_H / 2
        right = WIDTH - PAD
        for btn in (self.close_btn, self.expand_btn, self.stop_btn, self.resume_btn, self.mic):
            if btn.isHidden():
                continue
            right -= 30
            btn.setFrame_(NSMakeRect(right, mid - 14, 30, 28))
        if not self.level.isHidden():
            right -= 48
            self.level.setFrame_(NSMakeRect(right, mid - 5, 44, 10))
        right -= 108
        self.ask_popup.setFrame_(NSMakeRect(right, mid - 13, 104, 26))
        right -= 136
        self.model_popup.setFrame_(NSMakeRect(right, mid - 13, 132, 26))
        self.dot.setFrame_(NSMakeRect(PAD + 4, mid - 5, 10, 10))
        self.status.setFrame_(NSMakeRect(PAD + 22, mid - 10, right - PAD - 30, 20))

        y -= CONFIRM_H if self._confirming else 0
        for v in (self.confirm_label, self.deny_btn, self.allow_btn):
            v.setHidden_(not self._confirming)
        if self._confirming:
            cmid = y + CONFIRM_H / 2
            self.allow_btn.setFrame_(NSMakeRect(WIDTH - PAD - 72, cmid - 12, 72, 24))
            self.deny_btn.setFrame_(NSMakeRect(WIDTH - PAD - 150, cmid - 12, 72, 24))
            self.confirm_label.setFrame_(NSMakeRect(PAD + 4, cmid - 9, WIDTH - 2 * PAD - 160, 18))

        self.scroll.setHidden_(not self._expanded)
        if self._expanded:
            y -= TRANSCRIPT_H
            self.scroll.setFrame_(NSMakeRect(PAD, y, WIDTH - 2 * PAD, TRANSCRIPT_H))

        self.input.setFrame_(NSMakeRect(PAD, (INPUT_H - 28) / 2 + 2, WIDTH - 2 * PAD, 28))
        self.expand_btn.setImage_(symbol("chevron.up" if self._expanded else "chevron.down"))
        self._remember_frame()

    @objc.python_method
    def _remember_frame(self):
        f = self.window.frame()
        main_h = NSScreen.screens()[0].frame().size.height
        self._frame_cg = (f.origin.x, main_h - (f.origin.y + f.size.height), f.size.width, f.size.height)

    # ------------------------------------------------------------------ window delegate (main thread)

    def windowDidMove_(self, note):
        self._remember_frame()

    def windowDidBecomeKey_(self, note):
        self._is_key = True

    def windowDidResignKey_(self, note):
        self._is_key = False

    # ------------------------------------------------------------------ actions (main thread)

    def submitted_(self, sender):
        text = str(self.input.stringValue()).strip()
        if text:
            self.input.setStringValue_("")
            self.on_submit(text)

    def stopClicked_(self, sender):
        self.on_stop()

    def resumeClicked_(self, sender):
        self.on_resume()

    def toggleExpand_(self, sender):
        self._expanded = not self._expanded
        self._layout()

    def quitClicked_(self, sender):
        self.on_quit()

    def modelChanged_(self, sender):
        self.on_model(str(self.model_popup.selectedItem().representedObject()))

    def askChanged_(self, sender):
        self.on_ask_mode(ASK_MODES[self.ask_popup.indexOfSelectedItem()][1])

    def allowClicked_(self, sender):
        self._answer(True)

    def denyClicked_(self, sender):
        self._answer(False)

    @objc.python_method
    def _answer(self, ok):
        if self._confirm_event is not None:
            self._confirm_answer = ok
            self._confirm_event.set()

    # ------------------------------------------------------------------ thread-safe API

    @objc.python_method
    def ui_owns(self, pos=None) -> bool:
        """True if `pos` (CG coordinates) is on the panel, or (pos None) the panel has keyboard focus."""
        if pos is None:
            return self._is_key
        x, y, w, h = self._frame_cg
        return x <= pos[0] <= x + w and y <= pos[1] <= y + h

    @objc.python_method
    def append(self, line: str) -> None:
        AppHelper.callAfter(self._append, line)

    @objc.python_method
    def set_status(self, state: str, detail: str = "") -> None:
        AppHelper.callAfter(self._apply_status, state, detail)

    @objc.python_method
    def set_level(self, level: float) -> None:
        AppHelper.callAfter(self._apply_level, level)

    @objc.python_method
    def set_model(self, name: str) -> None:
        AppHelper.callAfter(self._select_model, name)

    @objc.python_method
    def set_click_through(self, on: bool) -> None:
        """While Wingman clicks, let its clicks pass through the panel to the app underneath. Blocks until applied."""
        self._on_main(lambda: self.window.setIgnoresMouseEvents_(on))

    @objc.python_method
    def ask_confirm(self, description: str, reason: str, timeout: float = 60.0) -> bool:
        """Show Allow / Deny in the panel and wait for an answer. No answer within `timeout` means Deny."""
        ev = threading.Event()
        self._confirm_event, self._confirm_answer = ev, False
        AppHelper.callAfter(self._show_confirm, description, reason)
        ev.wait(timeout)
        answer = self._confirm_answer
        self._confirm_event = None
        AppHelper.callAfter(self._hide_confirm)
        return answer

    # ------------------------------------------------------------------ main-thread helpers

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

    @objc.python_method
    def _append(self, line: str):
        if not self._expanded and not line.startswith(("🧠", "Ready")):
            self._expanded = True
            self._layout()
        colour = next((c for prefix, c in LINE_COLOURS.items() if line.lstrip().startswith(prefix)), (0.82, 0.82, 0.86))
        attrs = {NSForegroundColorAttributeName: rgb(*colour), NSFontAttributeName: NSFont.systemFontOfSize_(12.5)}
        storage = self.text.textStorage()
        storage.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(line + "\n", attrs))
        self.text.scrollRangeToVisible_((storage.length(), 0))

    @objc.python_method
    def _apply_status(self, state: str, detail: str):
        colour, default = STATE_STYLE.get(state, STATE_STYLE["idle"])
        self.dot.layer().setBackgroundColor_(Quartz.CGColorCreateSRGB(*colour, 1.0))
        text = detail if state in ("acting", "done", "stopped", "error") and detail else default
        if state == "thinking" and detail:
            text = f"{default} {detail}"
        self.status.setStringValue_(text[0].upper() + text[1:] if text else "")
        self.resume_btn.setHidden_(state != "paused")
        self.stop_btn.setHidden_(state in ("idle", "done", "stopped", "loading"))
        self._layout()

    @objc.python_method
    def _apply_level(self, level: float):
        holding = level > 0
        if self.level.isHidden() == holding:
            self.level.setHidden_(not holding)
            self.mic.setContentTintColor_(rgb(1.0, 0.3, 0.3) if holding else rgb(0.92, 0.92, 0.95))
            self._layout()
        self.level.setDoubleValue_(level)

    @objc.python_method
    def _select_model(self, name: str):
        for i in range(self.model_popup.numberOfItems()):
            if self.model_popup.itemAtIndex_(i).representedObject() == name:
                self.model_popup.selectItemAtIndex_(i)

    @objc.python_method
    def _show_confirm(self, description: str, reason: str):
        self._confirming = True
        self.confirm_label.setStringValue_(f"Allow: {description}?   ({reason})")
        self._apply_status("confirm", "")
        self.window.makeKeyAndOrderFront_(None)  # so Return = Allow
        self._layout()

    @objc.python_method
    def _hide_confirm(self):
        self._confirming = False
        self._layout()


def start_app() -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # no Dock icon, no menu bar


def run_app() -> None:
    AppHelper.runEventLoop(installInterrupt=True)


def quit_app() -> None:
    AppHelper.callAfter(lambda: NSApplication.sharedApplication().terminate_(None))
