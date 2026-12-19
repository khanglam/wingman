"""The window: window.html in a frosted, borderless bar at the top of the screen that grows while Wingman talks.
It never takes focus on its own (Khang's app stays active); clicking it lets him type. A menu-bar icon shows the state."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import objc
from AppKit import (NSAnimationContext, NSAppearance, NSApplication, NSApplicationActivationPolicyAccessory,
                    NSBackingStoreBuffered, NSColor, NSEvent, NSImage, NSMenu, NSMenuItem, NSPanel, NSScreen,
                    NSStatusBar, NSVisualEffectView)
from Foundation import NSURL, NSObject
from PyObjCTools import AppHelper
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

PAGE = Path(__file__).with_name("window.html")
STYLE = 1 << 7  # borderless, non-activating
WIDTH, RADIUS = 680, 18
STOP_KEY, STOP_MODS = 47, (1 << 18) | (1 << 19) | (1 << 20)  # control-option-command-period
TALK_KEYS = {"right_option": (61, 0x40), "right_command": (54, 0x10), "fn": (63, 0x800000)}  # keycode, device mask
MODELS = ["openai/gpt-6.3-astra", "openai/gpt-5.4-mini"]
SETTINGS = Path.home() / ".config" / "wingman" / "settings.json"
WHISPER = "mlx-community/whisper-large-v3-turbo"
DOTS = {"idle": "", "listening": " ◉", "working": " ●", "waiting": " ?", "cursor": " ◆"}


class Bar(NSPanel):
    def canBecomeKeyWindow(self):
        return True


class Bridge(NSObject):
    def initWithLoop_(self, loop):
        self = objc.super(Bridge, self).init()
        self.loop, self.ready = loop, False
        return self

    def userContentController_didReceiveScriptMessage_(self, controller, message):
        m = message.body()
        if m["op"] == "size":
            self.size(float(m["h"]))
        elif m["op"] == "hide":
            self.panel.orderOut_(None)
        elif m["op"] == "set":
            self.settings[str(m["key"])] = m.get("value")
            SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            SETTINGS.write_text(json.dumps(self.settings, indent=1))
            self.loop.model = self.settings["model"]
        elif m["op"] == "send" and m.get("text"):
            self.loop.send(str(m["text"]))
        elif m["op"] == "stop":
            self.loop.stop()

    @objc.python_method
    def size(self, h: float) -> None:
        """The page asks for its height; the bar keeps its top edge where it is."""
        f = self.panel.frame()
        top = f.origin.y + f.size.height
        h = max(56.0, min(h, NSScreen.mainScreen().visibleFrame().size.height * 0.8))
        if abs(h - f.size.height) < 1:
            return
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(0.18)
        self.panel.animator().setFrame_display_(((f.origin.x, top - h), (f.size.width, h)), True)
        NSAnimationContext.endGrouping()

    def webView_didFinishNavigation_(self, view, nav):
        self.ready = True
        self.push({"kind": "settings", **self.settings, "models": MODELS})
        for event in list(self.loop.log.events):
            self.push(event)
        view.evaluateJavaScript_completionHandler_("window.wingman.live()", None)

    @objc.python_method
    def push(self, event):
        if self.ready:
            self.view.evaluateJavaScript_completionHandler_(f"window.wingman.event({json.dumps(event)})", None)

    def toggle_(self, sender):
        if self.panel.isVisible():
            self.panel.orderOut_(None)
        else:
            self.panel.orderFrontRegardless()
            self.panel.makeKeyWindow()

    def stop_(self, sender):
        self.loop.stop()

    def quit_(self, sender):
        self.loop.stop()
        NSApplication.sharedApplication().terminate_(None)


def voice(loop):
    """Hold the talk key (right Option by default) to talk: live words while held (Apple, on device), Whisper's transcript on release."""
    from wingman.voice.dictation import LiveWords
    from wingman.voice.ears import Ears
    from wingman.voice.ptt import PushToTalk

    ears = Ears(WHISPER, log=lambda text: None)
    ears.load_in_background()

    def before() -> str:
        return next((e["value"] for e in reversed(loop.log.events)
                     if e["kind"] == "state" and e["value"] != "listening"), "idle")

    def words(kind: str, text: str) -> None:
        if kind == "words":
            loop.log.emit("heard", text=text, final=False)

    def heard(audio) -> None:
        def transcribe() -> None:
            text = ears.transcribe(audio)
            loop.log.emit("heard", text=text, final=True)
            loop.log.emit("state", value=before())
            if text:
                loop.send(text)
        threading.Thread(target=transcribe, daemon=True).start()

    live = LiveWords(words, log=lambda text: loop.log.emit("status", text=text))
    live.prepare_in_background()
    return PushToTalk(lambda: loop.log.emit("state", value="listening"), heard, words=live)


def run(loop) -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    bridge = Bridge.alloc().initWithLoop_(loop)
    bridge.settings = {"model": loop.model, "talk_key": "right_option", "speak": False}
    if SETTINGS.exists():
        bridge.settings.update(json.loads(SETTINGS.read_text()))
    loop.model = bridge.settings["model"]
    if bridge.settings["talk_key"] not in TALK_KEYS:
        bridge.settings["talk_key"] = "right_option"

    screen = NSScreen.mainScreen().visibleFrame()
    w, h = WIDTH, 56
    top = screen.origin.y + screen.size.height * 0.78
    frame = ((screen.origin.x + (screen.size.width - w) / 2, top - h), (w, h))
    panel = Bar.alloc().initWithContentRect_styleMask_backing_defer_(frame, STYLE, NSBackingStoreBuffered, False)
    panel.setFloatingPanel_(True)
    panel.setBecomesKeyOnlyIfNeeded_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setReleasedWhenClosed_(False)
    panel.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameVibrantDark"))
    panel.setOpaque_(False)
    panel.setBackgroundColor_(NSColor.clearColor())
    panel.setHasShadow_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setCollectionBehavior_((1 << 0) | (1 << 8))  # every Space, beside full-screen apps

    glass = NSVisualEffectView.alloc().initWithFrame_(((0, 0), (w, h)))
    glass.setMaterial_(13)  # HUD window
    glass.setBlendingMode_(0)  # behind window
    glass.setState_(1)  # always active
    glass.setWantsLayer_(True)
    glass.layer().setCornerRadius_(RADIUS)
    glass.layer().setMasksToBounds_(True)
    glass.setAutoresizingMask_(2 | 16)
    panel.setContentView_(glass)

    config = WKWebViewConfiguration.alloc().init()
    controller = WKUserContentController.alloc().init()
    controller.addScriptMessageHandler_name_(bridge, "wingman")
    config.setUserContentController_(controller)
    view = WKWebView.alloc().initWithFrame_configuration_(((0, 0), (w, h)), config)
    view.setValue_forKey_(False, "drawsBackground")
    view.setAutoresizingMask_(2 | 16)
    view.setNavigationDelegate_(bridge)
    glass.addSubview_(view)
    view.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(str(PAGE)),
                                              NSURL.fileURLWithPath_(str(PAGE.parent)))
    bridge.view, bridge.panel = view, panel

    item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
    icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_("sparkle", "Wingman")
    icon.setTemplate_(True)
    item.button().setImage_(icon)
    menu = NSMenu.alloc().init()
    for title, action in (("Show or hide window", "toggle:"), ("Stop (⌃⌥⌘.)", "stop:"), ("Quit Wingman", "quit:")):
        entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
        entry.setTarget_(bridge)
        menu.addItem_(entry)
    item.setMenu_(menu)
    bridge.item = item

    def listen(event: dict) -> None:
        def on_main() -> None:
            bridge.push(event)
            if event["kind"] == "say" or event.get("value") == "listening":
                panel.orderFrontRegardless()
            if event["kind"] == "state":
                item.button().setTitle_(DOTS.get(event["value"], ""))
        AppHelper.callAfter(on_main)

    def hotkey(e):
        if e.keyCode() == STOP_KEY and e.modifierFlags() & STOP_MODS == STOP_MODS:
            loop.stop()
            return None
        return e
    NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(1 << 10, hotkey)
    NSEvent.addLocalMonitorForEventsMatchingMask_handler_(1 << 10, hotkey)

    ptt = voice(loop)

    def talk(e):
        code, mask = TALK_KEYS.get(bridge.settings["talk_key"], TALK_KEYS["right_option"])
        if e.keyCode() == code:
            ptt.press() if e.modifierFlags() & mask else ptt.release()
        return e
    NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(1 << 12, talk)
    NSEvent.addLocalMonitorForEventsMatchingMask_handler_(1 << 12, talk)

    loop.log.listeners.append(listen)
    threading.Thread(target=loop.serve, daemon=True).start()
    panel.orderFrontRegardless()
    AppHelper.runEventLoop(installInterrupt=True)
