"""The window: window.html in a panel that never takes focus on its own, and a menu-bar icon with the state."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import objc
from AppKit import (NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered, NSEvent,
                    NSMenu, NSMenuItem, NSPanel, NSScreen, NSStatusBar)
from Foundation import NSURL, NSObject
from PyObjCTools import AppHelper
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

PAGE = Path(__file__).with_name("window.html")
STYLE = 1 | 2 | 8 | (1 << 7)  # titled, closable, resizable, non-activating
STOP_KEY, STOP_MODS = 47, (1 << 18) | (1 << 19) | (1 << 20)  # control-option-command-period
TALK_KEY, TALK_MASK = 61, 0x40  # right Option and its device mask
WHISPER = "mlx-community/whisper-large-v3-turbo"
DOTS = {"idle": "○", "listening": "◉", "working": "●", "waiting": "◐", "cursor": "◆"}


class Bridge(NSObject):
    def initWithLoop_(self, loop):
        self = objc.super(Bridge, self).init()
        self.loop, self.ready = loop, False
        return self

    def userContentController_didReceiveScriptMessage_(self, controller, message):
        m = message.body()
        if m["op"] == "send" and m.get("text"):
            self.loop.send(str(m["text"]))
        elif m["op"] == "stop":
            self.loop.stop()

    def webView_didFinishNavigation_(self, view, nav):
        self.ready = True
        for event in list(self.loop.log.events):
            self.push(event)

    @objc.python_method
    def push(self, event):
        if self.ready:
            self.view.evaluateJavaScript_completionHandler_(f"window.wingman.event({json.dumps(event)})", None)

    def toggle_(self, sender):
        self.panel.orderOut_(None) if self.panel.isVisible() else self.panel.orderFrontRegardless()

    def stop_(self, sender):
        self.loop.stop()

    def quit_(self, sender):
        self.loop.stop()
        NSApplication.sharedApplication().terminate_(None)


def voice(loop):
    """Hold right Option to talk: live words while held (Apple, on device), Whisper's transcript on release."""
    from wingman.voice.dictation import LiveWords
    from wingman.voice.ears import Ears
    from wingman.voice.ptt import PushToTalk

    ears = Ears(WHISPER, log=lambda text: loop.log.emit("status", text=text))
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

    screen = NSScreen.mainScreen().visibleFrame()
    w, h = 420, min(720, screen.size.height - 40)
    frame = ((screen.origin.x + screen.size.width - w - 16, screen.origin.y + screen.size.height - h - 16), (w, h))
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(frame, STYLE, NSBackingStoreBuffered, False)
    panel.setTitle_("Wingman")
    panel.setFloatingPanel_(True)
    panel.setBecomesKeyOnlyIfNeeded_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setReleasedWhenClosed_(False)

    config = WKWebViewConfiguration.alloc().init()
    controller = WKUserContentController.alloc().init()
    controller.addScriptMessageHandler_name_(bridge, "wingman")
    config.setUserContentController_(controller)
    view = WKWebView.alloc().initWithFrame_configuration_(((0, 0), (w, h)), config)
    view.setNavigationDelegate_(bridge)
    panel.setContentView_(view)
    view.loadFileURL_allowingReadAccessToURL_(NSURL.fileURLWithPath_(str(PAGE)),
                                              NSURL.fileURLWithPath_(str(PAGE.parent)))
    bridge.view, bridge.panel = view, panel

    item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
    item.button().setTitle_("W " + DOTS["idle"])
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
            if event["kind"] == "state":
                item.button().setTitle_("W " + DOTS.get(event["value"], "●"))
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
        if e.keyCode() == TALK_KEY:
            ptt.press() if e.modifierFlags() & TALK_MASK else ptt.release()
        return e
    NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(1 << 12, talk)
    NSEvent.addLocalMonitorForEventsMatchingMask_handler_(1 << 12, talk)

    loop.log.listeners.append(listen)
    threading.Thread(target=loop.serve, daemon=True).start()
    panel.orderFrontRegardless()
    AppHelper.runEventLoop(installInterrupt=True)
