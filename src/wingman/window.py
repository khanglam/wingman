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
TALK_KEYS = {"right_option": (61, 0x40), "right_command": (54, 0x10), "fn": (63, 0x800000)}  # keycode, device mask
MODELS = ["openai/gpt-6.3-astra", "openai/gpt-5.4-mini"]
SETTINGS = Path.home() / ".config" / "wingman" / "settings.json"
WHISPER = "mlx-community/whisper-large-v3-turbo"
DOTS = {"idle": "○", "listening": "◉", "working": "●", "waiting": "◐", "cursor": "◆"}


class Bridge(NSObject):
    def initWithLoop_(self, loop):
        self = objc.super(Bridge, self).init()
        self.loop, self.ready = loop, False
        return self

    def userContentController_didReceiveScriptMessage_(self, controller, message):
        m = message.body()
        if m["op"] == "collapse":
            self.collapse(bool(m.get("on")))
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
    def collapse(self, on: bool) -> None:
        f = self.panel.frame()
        if on and f.size.height > 60:
            self.full = f
            top = f.origin.y + f.size.height
            self.panel.setFrame_display_(((f.origin.x, top - 44 - 28), (f.size.width, 44 + 28)), True)
        elif not on and getattr(self, "full", None):
            self.panel.setFrame_display_(self.full, True)

    def webView_didFinishNavigation_(self, view, nav):
        self.ready = True
        self.push({"kind": "settings", **self.settings, "models": MODELS})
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

    screen = NSScreen.mainScreen().visibleFrame()
    w, h = 420, min(720, screen.size.height - 40)
    frame = ((screen.origin.x + screen.size.width - w - 16, screen.origin.y + screen.size.height - h - 16), (w, h))
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(frame, STYLE, NSBackingStoreBuffered, False)
    panel.setTitle_("Wingman")
    panel.setFloatingPanel_(True)
    panel.setBecomesKeyOnlyIfNeeded_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setReleasedWhenClosed_(False)
    panel.setFrameAutosaveName_("WingmanPanel")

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
