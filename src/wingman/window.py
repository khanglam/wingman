"""The window: panel.html in a frosted, borderless bar at the top of the screen that grows while Wingman talks.
It never takes focus on its own (Khang's app stays active); clicking it lets him type. A menu-bar icon shows the state."""

from __future__ import annotations

import json
import re
import tempfile
import threading
import time
from pathlib import Path

import objc
from AppKit import (
    NSAppearance,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSBackingStoreBuffered,
    NSColor,
    NSEvent,
    NSFont,
    NSImage,
    NSMenu,
    NSMenuItem,
    NSPanel,
    NSScreen,
    NSSquareStatusItemLength,
    NSStatusBar,
    NSTextField,
    NSVisualEffectView,
    NSWorkspace,
)
from Foundation import NSURL, NSObject
from PyObjCTools import AppHelper
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

from wingman import lib
from wingman.learning import practice
from wingman.voice import speech

PRIVACY_PANES = {
    "Accessibility": "Accessibility", "Screen Recording": "ScreenCapture",
    "Microphone": "Microphone", "Speech Recognition": "SpeechRecognition",
}

PAGE = Path(__file__).with_name("panel.html")
STYLE = 1 << 7  # borderless, non-activating
WIDTH, RADIUS = 236, 28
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



class Bar(NSPanel):
    def canBecomeKeyWindow(self):
        return True


class Bridge(NSObject, protocols=[objc.protocolNamed("NSApplicationDelegate")]):
    def initWithLoop_(self, loop):
        self = objc.super(Bridge, self).init()
        self.loop, self.ready = loop, False
        self.pending = []
        self.speaker = speech.Speaker(lib.HOME / "voices", loop.log.emit)
        self.caption_text = ""
        self.caption_panel = None
        self.local_cancel = None
        self.shutting_down = False
        return self

    def userContentController_didReceiveScriptMessage_(self, controller, message):
        m = message.body()
        if m["op"] == "size":
            self.size(float(m["w"]), float(m["h"]))
        elif m["op"] == "caption":
            self.caption_text = str(m.get("text", ""))
            self.update_caption()
        elif m["op"] == "privacy":
            pane = PRIVACY_PANES.get(str(m.get("name")))
            if pane:
                url = NSURL.URLWithString_(f"x-apple.systempreferences:com.apple.preference.security?Privacy_{pane}")
                NSWorkspace.sharedWorkspace().openURL_(url)
        elif m["op"] == "permissions":
            self.push({"kind": "permissions", "missing": missing_permissions()})
        elif m["op"] == "quit":
            self.quit_(None)
        elif m["op"] == "hide":
            self.speaker.stop()
            self.panel.orderOut_(None)
            self.update_caption()
        elif m["op"] == "preview_voice":
            self.speaker.speak(speech.PREVIEW, self.settings["voice"])
        elif m["op"] == "set":
            if m["key"] == "voice" or (m["key"] == "speak" and not m.get("value")):
                self.speaker.stop()
            self.settings[str(m["key"])] = m.get("value")
            self.save()
        elif m["op"] == "drag" and getattr(self, "press", None) is not None:
            self.panel.performWindowDragWithEvent_(self.press)
            self.panel.saveFrameUsingName_("WingmanDock")
            self.update_caption()
        elif m["op"] == "runs" and m.get("task"):
            folder = lib.HOME / "tasks" / str(m["task"])
            if folder.parent == lib.HOME / "tasks" and not folder.is_symlink() and folder.name != ".." and (folder / "README.md").is_file():
                self.loop.runs(folder)
        elif m["op"] == "apply":
            self.apply_skill({key: str(m[key]) for key in ("task", "skill", "active", "input")})
        elif m["op"] == "cancel_skill":
            if self.local_cancel is not None:
                self.local_cancel.set()
        elif m["op"] == "press":
            self.ptt.press()
        elif m["op"] == "release":
            self.ptt.release(cancel=bool(m.get("cancel")))
        elif m["op"] == "history":
            scope, key = str(m["scope"]), str(m["key"])
            rows = self.loop.memory.history(scope.removeprefix("task:"), key)
            self.push({"kind": "history", "scope": scope, "key": key, "rows": rows})
        elif m["op"] in ("memories", "forget", "correct"):
            if m["op"] in ("forget", "correct"):
                scope = str(m["scope"])
                task = None if scope == "global" else scope.removeprefix("task:")
                if m["op"] == "forget":
                    self.loop.memory.forget(str(m["key"]), task)
                else:
                    self.loop.memory.remember(str(m["key"]), str(m["value"]), task,
                                              source="correction", origin="panel", when=str(m["when"]))
            self.push({"kind": "memories", "entries": self.loop.memory.entries(detailed=True)})
        elif m["op"] == "record":
            self.recording = True
        elif m["op"] == "send" and m.get("text"):
            self.loop.voice_generation += 1
            self.loop.voice_last = False
            self.loop.send(str(m["text"]))
            self.cancel_voice()
        elif m["op"] == "stop":
            self.stop_(None)

    @objc.python_method
    def apply_skill(self, request):
        """Run the selected snapshot away from AppKit. Keep its input and result out of the model session."""
        if self.local_cancel is not None:
            return
        cancel = self.local_cancel = threading.Event()
        started = time.monotonic()

        def check():
            if cancel.is_set():
                raise InterruptedError("Stopped")

        def finish(result):
            self.local_cancel = None
            if cancel.is_set():
                result = {"error": "Stopped"}
            self.push(dict(kind="local_result", ms=round((time.monotonic() - started) * 1000), **result))

        def run():
            try:
                task = request["task"]
                if not task or task in (".", "..") or Path(task).name != task or not request["active"]:
                    raise ValueError("Select a saved skill in one task")
                report = practice(lib.HOME / "tasks" / task, action="apply", skill=request["skill"],
                                  input_json=request["input"], expected=request["active"], check=check)
                output = json.dumps(report["result"], ensure_ascii=False)
                if len(output) > 100000:
                    raise ValueError("Result too large for the panel")
                result = {"output": output}
            except Exception as error:
                result = {"error": str(error)}
            AppHelper.callAfter(finish, result)

        threading.Thread(target=run, daemon=True).start()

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
        voices = dict(speech.VOICES) if speech.available(self.speaker.folder) else {}
        voices["system"] = "Mac system voice"
        if s.get("voice") not in voices:
            s["voice"] = speech.DEFAULT if speech.DEFAULT in voices else "system"
        s.setdefault("cloud_pictures", True)
        self.loop.model = s["model"]
        lib.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=lib.SETTINGS.parent, mode="w", delete=False) as temp:
            json.dump(s, temp, indent=1)
        Path(temp.name).replace(lib.SETTINGS)
        self.push({"kind": "settings", **s, "voices": voices})

    @objc.python_method
    def size(self, w: float, h: float) -> None:
        """Anchor the controls at the upper right, even when the conversation opens."""
        f = self.panel.frame()
        screen = (self.panel.screen() or NSScreen.mainScreen()).visibleFrame()
        w = min(max(WIDTH, w), screen.size.width)
        h = min(max(56.0, h), screen.size.height)
        x = max(screen.origin.x, min(f.origin.x + f.size.width - w, screen.origin.x + screen.size.width - w))
        top = min(screen.origin.y + screen.size.height, max(f.origin.y + f.size.height, screen.origin.y + h))
        self.panel.contentView().layer().setCornerRadius_(RADIUS if w == WIDTH else 22)
        self.panel.setFrame_display_(((x, top - h), (w, h)), True)
        self.update_caption()

    @objc.python_method
    def update_caption(self):
        """A non-key sibling lets mouse events pass through the words to the desktop."""
        if not self.caption_text or not self.panel.isVisible():
            if self.caption_panel is not None:
                self.caption_panel.orderOut_(None)
            return
        if self.caption_panel is None:
            panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                ((0, 0), (312, 84)), STYLE, NSBackingStoreBuffered, False)
            panel.setOpaque_(False)
            panel.setBackgroundColor_(NSColor.clearColor())
            panel.setHidesOnDeactivate_(False)
            panel.setIgnoresMouseEvents_(True)
            panel.setLevel_(self.panel.level())
            panel.setCollectionBehavior_(self.panel.collectionBehavior())
            content = panel.contentView()
            content.setWantsLayer_(True)
            content.layer().setCornerRadius_(18)
            content.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.14, .97).CGColor())
            label = NSTextField.wrappingLabelWithString_("")
            label.setFont_(NSFont.systemFontOfSize_weight_(16, .23))
            label.setTextColor_(NSColor.whiteColor())
            label.setMaximumNumberOfLines_(3)
            label.setSelectable_(False)
            content.addSubview_(label)
            self.caption_panel, self.caption_label = panel, label
        label = self.caption_label
        label.setStringValue_(self.caption_text)
        height = min(64, label.sizeThatFits_((284, 1000)).height + 1)
        label.setFrame_(((14, 10), (284, height)))
        f = self.panel.frame()
        screen = (self.panel.screen() or NSScreen.mainScreen()).visibleFrame()
        x, y = f.origin.x - 322, f.origin.y + f.size.height - height - 20
        if x < screen.origin.x:
            x = min(f.origin.x + f.size.width + 10, screen.origin.x + screen.size.width - 312)
            if x < f.origin.x + f.size.width:
                y = f.origin.y - height - 30
        y = max(screen.origin.y, y)
        self.caption_panel.setFrame_display_(((x, y), (312, height + 20)), True)
        self.caption_panel.orderFrontRegardless()

    def webView_didFinishNavigation_(self, view, nav):
        self.ready = True
        screen = (self.panel.screen() or NSScreen.mainScreen()).visibleFrame()
        view.evaluateJavaScript_completionHandler_(f"window.wingman.limit({screen.size.height})", None)
        self.save()
        tasks = lib.HOME / "tasks"
        names = [p for p in tasks.iterdir() if not p.is_symlink() and (p / "README.md").is_file()] if tasks.exists() else []
        names.sort(key=lambda p: -p.stat().st_mtime)
        self.push({"kind": "tasks", "names": [p.name for p in names]})
        folder = self.loop.folder or (names[0] if names else None)
        if folder is not None:
            self.loop.runs(folder)
        for event in self.pending:
            self.push(event)
        self.pending.clear()

    @objc.python_method
    def push(self, event):
        if not self.ready:
            self.pending.append(event)
        else:
            self.view.evaluateJavaScript_completionHandler_(f"window.wingman.event({json.dumps(event)})", None)

    @objc.python_method
    def reveal(self):
        """An explicit launch should always give the user a visible place to type."""
        mouse = NSEvent.mouseLocation()
        screen = next((display for display in NSScreen.screens()
                       if display.frame().origin.x <= mouse.x < display.frame().origin.x + display.frame().size.width
                       and display.frame().origin.y <= mouse.y < display.frame().origin.y + display.frame().size.height),
                      NSScreen.mainScreen())
        visible = screen.visibleFrame()
        right = visible.origin.x + (visible.size.width + 480) / 2
        top = visible.origin.y + visible.size.height * .80
        self.panel.setFrameTopLeftPoint_((right - self.panel.frame().size.width, top))
        self.panel.orderFrontRegardless()
        self.panel.makeKeyWindow()
        self.panel.makeFirstResponder_(self.view)
        self.push({"kind": "reveal", "height": visible.size.height})

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, has_windows):
        self.reveal()
        return False

    def toggle_(self, sender):
        if self.panel.isVisible():
            self.panel.orderOut_(None)
        else:
            self.reveal()
        self.update_caption()

    @objc.python_method
    def cancel_voice(self):
        self.loop.voice_idle.set()
        self.loop.voice_last = False
        self.speaker.stop()
        if self.ptt.holding:
            self.ptt.release(cancel=True)
        else:
            self.loop.log.emit("voice", value="idle")

    def stop_(self, sender):
        if self.local_cancel is not None:
            self.local_cancel.set()
        self.loop.stop()
        self.cancel_voice()
        self.push({"kind": "stopped"})

    @objc.python_method
    def shutdown(self):
        if self.shutting_down:
            return
        self.shutting_down = True
        self.stop_(None)
        lib.close_opened()

    def applicationWillTerminate_(self, notification):
        self.shutdown()

    def quit_(self, sender):
        self.shutdown()
        NSApplication.sharedApplication().terminate_(None)


def voice(loop, stop, quiet):
    """Hold the talk key (right Option by default) to talk: live words while held (Apple, on device), Whisper's transcript on release."""
    from wingman.voice.dictation import LiveWords
    from wingman.voice.ears import Ears
    from wingman.voice.ptt import PushToTalk

    def notice(text):
        loop.log.emit("voice_status", text=text)

    def warm():
        try:
            ears.load()
        except Exception as error:
            notice(f"Voice unavailable · {error}")

    notice("Loading voice model…")
    ears = Ears(WHISPER, log=lambda _: notice("Voice ready"))
    threading.Thread(target=warm, daemon=True).start()

    def names() -> list[str]:
        tasks = lib.HOME / "tasks"
        found = {w.title() for p in tasks.iterdir() if p.is_dir() for w in p.name.split("-") if len(w) > 3} \
            if tasks.exists() else set()
        return sorted(found | {p.name.replace("-", " ").title() for p in tasks.iterdir() if p.is_dir()})[:60] \
            if tasks.exists() else []

    def words(kind: str, text: str) -> None:
        if kind == "words" and ptt.capturing:
            loop.log.emit("heard", text=text, final=False)

    take_generation = None

    def heard(audio) -> None:
        generation = take_generation
        if generation != loop.voice_generation:
            return
        released = time.monotonic()
        loop.log.emit("voice", value="transcribing")

        def submit(text, error):
            # The main queue serializes this check and send with Stop and new key presses.
            if generation != loop.voice_generation:
                return
            loop.log.emit("heard", text=text, final=True, transcription_ms=round((time.monotonic() - released) * 1000))
            loop.log.emit("voice", value="idle")
            if not text:
                notice(error or "No speech detected · try again")
            elif re.fullmatch(r"stop[.!?,]*", text.strip(), re.I):
                stop()
            else:
                loop.voice_last = True
                loop.send(text)
            loop.voice_idle.set()

        def transcribe() -> None:
            try:
                text = ears.transcribe(audio, names())
            except Exception as error:
                AppHelper.callAfter(submit, "", f"Voice input failed · {error}")
            else:
                AppHelper.callAfter(submit, text, "")

        threading.Thread(target=transcribe, daemon=True).start()

    live = LiveWords(words, log=notice)
    live.names = names()
    live.prepare_in_background()

    def start() -> None:
        nonlocal take_generation
        loop.voice_generation += 1
        loop.voice_idle.clear()
        take_generation = loop.voice_generation
        loop.voice_last = False
        quiet()
        live.names = names()
        loop.log.emit("voice", value="listening")

    last = [0.0]

    def level(value: float) -> None:
        if time.time() - last[0] > 0.066:  # about 15 a second, to the window only, never the log file
            last[0] = time.time()
            for listen in loop.log.listeners:
                listen({"kind": "level", "value": round(value, 2)})

    def cancel() -> None:
        loop.voice_idle.set()
        loop.log.emit("voice", value="idle")

    ptt = PushToTalk(start, heard, on_level=level, words=live, on_cancel=cancel,
                     on_error=lambda message: notice(f"Microphone unavailable · {message}"))
    return ptt


def missing_permissions() -> list[str]:
    """The macOS permissions Wingman needs that this app has not been given."""
    import ApplicationServices
    import Quartz
    from AVFoundation import AVCaptureDevice
    from Speech import SFSpeechRecognizer

    missing = []
    if not ApplicationServices.AXIsProcessTrusted():
        missing.append("Accessibility")
    if not Quartz.CGPreflightScreenCaptureAccess():
        missing.append("Screen Recording")
    if AVCaptureDevice.authorizationStatusForMediaType_("soun") != 3:
        missing.append("Microphone")
    if SFSpeechRecognizer.authorizationStatus() != 3:
        missing.append("Speech Recognition")
    return missing


def install_status_item(bridge):
    """Keep a fixed-width menu item even as recording and task state change."""
    item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSSquareStatusItemLength)
    bridge.item = item
    item.setAutosaveName_("Wingman")
    button = item.button()
    icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_("sparkles", "Wingman")
    if icon is not None:
        icon.setTemplate_(True)
        button.setImage_(icon)
    else:
        button.setTitle_("✦")
    button.setAccessibilityLabel_("Wingman")
    button.setToolTip_("Wingman")
    menu = NSMenu.alloc().init()
    for title, action in (("Show or hide Wingman", "toggle:"), ("Stop (⌃⌥⌘.)", "stop:"), ("Quit Wingman", "quit:")):
        entry = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
        entry.setTarget_(bridge)
        menu.addItem_(entry)
    item.setMenu_(menu)
    item.setVisible_(True)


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
    w, h = min(WIDTH, screen.size.width), 56
    top = screen.origin.y + screen.size.height - 24
    frame = ((screen.origin.x + screen.size.width - w - 24, top - h), (w, h))
    panel = Bar.alloc().initWithContentRect_styleMask_backing_defer_(frame, STYLE, NSBackingStoreBuffered, False)
    panel.setFloatingPanel_(True)
    panel.setBecomesKeyOnlyIfNeeded_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setReleasedWhenClosed_(False)
    panel.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameVibrantDark"))
    panel.setOpaque_(False)
    panel.setBackgroundColor_(NSColor.clearColor())
    panel.setHasShadow_(True)
    panel.setFrameUsingName_("WingmanDock")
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
    app.setDelegate_(bridge)

    install_status_item(bridge)

    from wingman.voice.stopword import StopWord
    state, recording = "idle", "idle"

    def spoken_stop():
        if state in ("working", "cursor") and not ptt.holding and recording == "idle":
            bridge.stop_(None)

    stopword = StopWord(lambda: AppHelper.callAfter(spoken_stop),
                        busy=lambda: ptt.holding or recording != "idle",
                        log=lambda text: loop.log.emit("voice_status", text=text))
    mic_lock = threading.Lock()

    def update_stopword():
        with mic_lock:
            try:
                if state in ("working", "cursor"):
                    stopword.begin()
                else:
                    stopword.end()
            except Exception as error:
                loop.log.emit("voice_status", text=f"Spoken stop unavailable · {error}")

    def listen(event: dict) -> None:
        generation = loop.voice_generation

        def on_main() -> None:
            nonlocal state, recording
            kind = event["kind"]
            if kind == "preview" and (loop.halt.is_set() or generation != loop.voice_generation):
                return
            bridge.push(event)
            if kind == "say" and bridge.settings.get("speak") and getattr(loop, "voice_last", False) \
                    and generation == loop.voice_generation:
                bridge.speaker.speak(event["text"], bridge.settings["voice"])
            if kind == "say" or (kind == "voice" and event["value"] == "listening"):
                panel.orderFrontRegardless()
                bridge.update_caption()
            if kind == "state":
                state = event["value"]
                threading.Thread(target=update_stopword, daemon=True).start()
            elif kind == "voice":
                recording = event["value"]
            if kind in ("state", "voice"):
                activity = state if recording == "idle" else recording
                bridge.item.button().setToolTip_("Wingman · " + activity.capitalize())
        AppHelper.callAfter(on_main)

    def hotkey(e):
        if e.keyCode() == STOP_KEY and e.modifierFlags() & STOP_MODS == STOP_MODS:
            bridge.stop_(None)
            return None
        return e
    NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(1 << 10, hotkey)
    NSEvent.addLocalMonitorForEventsMatchingMask_handler_(1 << 10, hotkey)

    loop.log.listeners.append(listen)
    bridge.ptt = ptt = voice(loop, lambda: bridge.stop_(None), bridge.speaker.stop)
    if bridge.settings["speak"] and bridge.settings["voice"] != "system":
        bridge.speaker.prepare()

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

    from Speech import SFSpeechRecognizer

    def refresh_access():
        bridge.push({"kind": "permissions", "missing": missing_permissions()})

    refresh_access()
    if SFSpeechRecognizer.authorizationStatus() == 0:
        SFSpeechRecognizer.requestAuthorization_(lambda status: AppHelper.callAfter(refresh_access))
    threading.Thread(target=loop.serve, daemon=True).start()
    bridge.reveal()
    AppHelper.runEventLoop(installInterrupt=True)
