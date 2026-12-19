"""The window: window.html in a frosted, borderless bar at the top of the screen that grows while Wingman talks.
It never takes focus on its own (Khang's app stays active); clicking it lets him type. A menu-bar icon shows the state."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path

import objc
from AppKit import (NSAnimationContext, NSAppearance, NSApplication, NSApplicationActivationPolicyAccessory,
                    NSBackingStoreBuffered, NSColor, NSEvent, NSImage, NSMenu, NSMenuItem, NSPanel, NSScreen,
                    NSStatusBar, NSVisualEffectView)
from Foundation import NSURL, NSObject
from PyObjCTools import AppHelper

from wingman import lib
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

PAGE = Path(__file__).with_name("window.html")
STYLE = 1 << 7  # borderless, non-activating
WIDTH, RADIUS = 680, 18
STOP_KEY, STOP_MODS = 47, (1 << 18) | (1 << 19) | (1 << 20)  # control-option-command-period
# Modifier keys by keycode: (device mask, so left and right are told apart; name).
MODIFIERS = {59: (0x01, "left ⌃"), 56: (0x02, "left ⇧"), 60: (0x04, "right ⇧"), 55: (0x08, "left ⌘"),
             54: (0x10, "right ⌘"), 58: (0x20, "left ⌥"), 61: (0x40, "right ⌥"), 62: (0x2000, "right ⌃"),
             63: (0x800000, "fn")}
FKEYS = {122: 1, 120: 2, 99: 3, 118: 4, 96: 5, 97: 6, 98: 7, 100: 8, 101: 9, 109: 10, 103: 11, 111: 12, 105: 13,
         107: 14, 113: 15, 106: 16, 64: 17, 79: 18, 80: 19, 90: 20}
DEFAULT_TALK = {"kind": "modifier", "code": 61, "label": "right ⌥"}
DEFAULT_MODELS = ["openai/gpt-6.2-sol", "openai/gpt-5.4-mini"]
MOUSE_DOWN, MOUSE_UP = 25, 26  # other (not left or right) mouse button events


def talk_label(kind: str, code: int, chars: str = "") -> str:
    if kind == "modifier":
        return MODIFIERS[code][1]
    if kind == "mouse":
        return f"mouse {code + 1}"
    return f"F{FKEYS[code]}" if code in FKEYS else (chars.strip().upper() or f"key {code}")


def allowed(model: str) -> bool:
    """Khang's rule: never a Claude model through OpenRouter."""
    return "/" in model and not model.lower().startswith("anthropic/") and "claude" not in model.lower()
WHISPER = "mlx-community/whisper-large-v3-turbo"
DOTS = {"idle": "", "listening": " ◉", "working": " ●", "waiting": " ?", "cursor": " ◆", "watching": " ◎"}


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
            self.save()
        elif m["op"] == "drag" and getattr(self, "press", None) is not None:
            self.panel.performWindowDragWithEvent_(self.press)
            self.panel.saveFrameUsingName_("WingmanBar")
        elif m["op"] == "runs" and m.get("task"):
            folder = lib.HOME / "tasks" / str(m["task"])
            if folder.is_dir() and folder.parent == lib.HOME / "tasks":
                self.loop.runs(folder)
        elif m["op"] == "record":
            self.recording = True
        elif m["op"] == "send" and m.get("text"):
            self.loop.voice_last = False
            self.loop.send(str(m["text"]))
        elif m["op"] == "stop":
            self.loop.stop()

    @objc.python_method
    def save(self) -> None:
        s = self.settings
        s["models"] = list(dict.fromkeys(str(x).strip() for x in s.get("models") or [] if allowed(str(x).strip())))
        s["models"] = s["models"] or list(DEFAULT_MODELS)
        if s.get("model") not in s["models"]:
            s["model"] = s["models"][0]
        old = {"right_command": 54, "fn": 63}.get(s.get("talk_key"), 61) if isinstance(s.get("talk_key"), str) else 61
        if not isinstance(s.get("talk_key"), dict):
            s["talk_key"] = {"kind": "modifier", "code": old, "label": MODIFIERS[old][1]}
        s.setdefault("speak", True)
        s.setdefault("cloud_pictures", True)
        self.loop.model = s["model"]
        lib.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        lib.SETTINGS.write_text(json.dumps(s, indent=1))
        self.push({"kind": "settings", **s})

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
        self.save()
        tasks = lib.HOME / "tasks"
        names = sorted((p for p in tasks.iterdir() if p.is_dir()), key=lambda p: -p.stat().st_mtime) if tasks.exists() else []
        self.push({"kind": "tasks", "names": [p.name for p in names]})
        if names and not self.loop.folder:
            self.loop.runs(names[0])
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
        lib.close_opened()
        NSApplication.sharedApplication().terminate_(None)


def voice(loop):
    """Hold the talk key (right Option by default) to talk: live words while held (Apple, on device), Whisper's transcript on release."""
    from wingman.voice.dictation import LiveWords
    from wingman.voice.ears import Ears
    from wingman.voice.ptt import PushToTalk

    loop.log.emit("status", text="Loading the voice model…")
    ears = Ears(WHISPER, log=lambda text: loop.log.emit("status", text="Voice ready"))
    ears.load_in_background()

    def before() -> str:
        return next((e["value"] for e in reversed(loop.log.events)
                     if e["kind"] == "state" and e["value"] != "listening"), "idle")

    def names() -> list[str]:
        tasks = lib.HOME / "tasks"
        found = {w.title() for p in tasks.iterdir() if p.is_dir() for w in p.name.split("-") if len(w) > 3} \
            if tasks.exists() else set()
        return sorted(found | {p.name.replace("-", " ").title() for p in tasks.iterdir() if p.is_dir()})[:60] \
            if tasks.exists() else []

    def words(kind: str, text: str) -> None:
        if kind == "words":
            loop.log.emit("heard", text=text, final=False)

    def heard(audio) -> None:
        def transcribe() -> None:
            text = ears.transcribe(audio, names())
            loop.log.emit("heard", text=text, final=True)
            loop.voice_last = True
            loop.log.emit("state", value=before())
            if text:
                loop.send(text)
        threading.Thread(target=transcribe, daemon=True).start()

    live = LiveWords(words, log=lambda text: loop.log.emit("status", text=text))
    live.names = names()
    live.prepare_in_background()

    def start() -> None:
        quiet()
        live.names = names()
        loop.log.emit("state", value="listening")

    last = [0.0]

    def level(value: float) -> None:
        if time.time() - last[0] > 0.066:  # about 15 a second, to the window only, never the log file
            last[0] = time.time()
            for listen in loop.log.listeners:
                listen({"kind": "level", "value": round(value, 2)})
    return PushToTalk(start, heard, on_level=level, words=live)


speaking: list = [None]


def speak(text: str) -> None:
    """Speak one line with the Mac's own voice; the talk key cuts it off."""
    quiet()
    speaking[0] = subprocess.Popen(["say", text[:600]])


def quiet() -> None:
    if speaking[0] is not None and speaking[0].poll() is None:
        speaking[0].terminate()


def missing_permissions() -> list[str]:
    """The macOS permissions Wingman needs that this app has not been given."""
    import ApplicationServices
    import Quartz
    from AVFoundation import AVCaptureDevice
    from Speech import SFSpeechRecognizer

    missing = []
    if not ApplicationServices.AXIsProcessTrusted():
        missing.append("Accessibility (to type, click and read windows)")
    if not Quartz.CGPreflightScreenCaptureAccess():
        missing.append("Screen Recording (to see windows)")
    if AVCaptureDevice.authorizationStatusForMediaType_("soun") != 3:
        missing.append("Microphone (for the talk key)")
    if SFSpeechRecognizer.authorizationStatus() == 0:
        SFSpeechRecognizer.requestAuthorization_(lambda status: None)  # macOS asks him once
    elif SFSpeechRecognizer.authorizationStatus() != 3:
        missing.append("Speech Recognition (for live words and spoken stop)")
    return missing


def run(loop) -> None:
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    bridge = Bridge.alloc().initWithLoop_(loop)
    bridge.settings = {"model": loop.model, "models": list(DEFAULT_MODELS), "talk_key": dict(DEFAULT_TALK)}
    if lib.SETTINGS.exists():
        bridge.settings.update(json.loads(lib.SETTINGS.read_text()))
    bridge.recording = False
    bridge.save()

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
    panel.setFrameUsingName_("WingmanBar")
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

    said = [""]
    from wingman.voice.stopword import StopWord
    stopword = StopWord(loop.stop, busy=lambda: ptt.holding)

    def listen(event: dict) -> None:
        if event["kind"] == "say" and bridge.settings.get("speak") and getattr(loop, "voice_last", False) \
                and event["text"] != said[0]:
            said[0] = event["text"]
            speak(event["text"])

        def on_main() -> None:
            bridge.push(event)
            if event["kind"] == "say" or event.get("value") == "listening":
                panel.orderFrontRegardless()
            if event["kind"] == "state" and event["value"] in ("working", "idle"):
                threading.Thread(target=stopword.begin if event["value"] == "working" else stopword.end,
                                 daemon=True).start()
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

    def record(e) -> bool:
        """While recording, the first key, modifier or extra mouse button pressed becomes the talk key."""
        t, kind = e.type(), None
        if t == 12 and e.keyCode() in MODIFIERS and e.modifierFlags() & MODIFIERS[e.keyCode()][0]:
            kind, code = "modifier", e.keyCode()
        elif t == 10 and e.keyCode() == 53:  # Esc cancels
            bridge.recording = False
            bridge.save()
            return True
        elif t == 10:
            kind, code = "key", e.keyCode()
        elif t == MOUSE_DOWN:
            kind, code = "mouse", e.buttonNumber()
        if kind is None:
            return False
        chars = e.charactersIgnoringModifiers() if t == 10 else ""
        bridge.recording = False
        bridge.settings["talk_key"] = {"kind": kind, "code": code, "label": talk_label(kind, code, chars or "")}
        bridge.save()
        return True

    def talk(e):
        if bridge.recording:
            return None if record(e) else e
        k, t = bridge.settings["talk_key"], e.type()
        if k["kind"] == "modifier" and t == 12 and e.keyCode() == k["code"]:
            ptt.press() if e.modifierFlags() & MODIFIERS[k["code"]][0] else ptt.release()
        elif k["kind"] == "key" and t in (10, 11) and e.keyCode() == k["code"]:
            if t == 11:
                ptt.release()
            elif not e.isARepeat():
                ptt.press()
        elif k["kind"] == "mouse" and t in (MOUSE_DOWN, MOUSE_UP) and e.buttonNumber() == k["code"]:
            ptt.press() if t == MOUSE_DOWN else ptt.release()
        return e
    def pressed(e):
        bridge.press = e  # the page asks to drag right after this press; the drag needs the press itself
        return e
    NSEvent.addLocalMonitorForEventsMatchingMask_handler_(1 << 1, pressed)

    mask = (1 << 10) | (1 << 11) | (1 << 12) | (1 << MOUSE_DOWN) | (1 << MOUSE_UP)
    NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, talk)
    NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, talk)

    loop.log.listeners.append(listen)
    missing = missing_permissions()
    if missing:
        loop.log.emit("say", text="Wingman is missing these macOS permissions: " + "; ".join(missing) +
                      ". Turn them on in System Settings › Privacy & Security, then restart Wingman.")
    threading.Thread(target=loop.serve, daemon=True).start()
    panel.orderFrontRegardless()
    AppHelper.runEventLoop(installInterrupt=True)
