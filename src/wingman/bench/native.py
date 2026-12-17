"""Native-app benchmark tasks (Calculator, TextEdit): the harness sets the app up, reads the result itself, and
cleans up only what it created.

The page tasks get their ground truth from the page's own reports. A native app cannot report, so here the harness
reads the app after the agent returns: Calculator's display through Accessibility (on macOS 27.2 it is the
AXStaticText labelled "Edit field", its value the number as shown, e.g. "4,042"; a second one, "Last Expression",
shows what was computed), TextEdit's document through AppleScript (`text of document "<name>"`).

Set-up and tear-down never touch what the user had: set-up records whether it launched the app and which
documents it created (launching TextEdit makes an "Untitled" document by itself, which is then set-up's too);
tear-down closes only those documents, without saving, and quits an app only if set-up launched it and nothing
else is open in it. Calculator has no documents; set-up clears its display, which is the clean state the task
starts from.
"""

from __future__ import annotations

import difflib
import random
import re
import subprocess
import time
from decimal import Decimal, InvalidOperation

CALCULATOR = "com.apple.calculator"
TEXTEDIT = "com.apple.TextEdit"
DISPLAY_LABEL = "Edit field"
EXPRESSION_LABEL = "Last Expression"
CLEAR_LABELS = ("All Clear", "Clear")


class Mac:
    """Everything the native tasks do to the system, in one object the tests replace."""

    def running_pid(self, bundle: str) -> int | None:
        from AppKit import NSRunningApplication

        apps = [a for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle) if not a.isTerminated()]
        return int(apps[0].processIdentifier()) if apps else None

    def launch(self, bundle: str) -> None:
        subprocess.run(["open", "-b", bundle], check=True, capture_output=True, timeout=20)

    def activate(self, bundle: str) -> None:
        self.osa(f'tell application id "{bundle}" to activate')

    def quit(self, bundle: str) -> None:
        self.osa(f'tell application id "{bundle}" to quit')

    def osa(self, script: str, *args: str) -> str:
        out = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=20)
        if out.returncode != 0:
            raise RuntimeError(f"osascript failed: {out.stderr.strip()[:300]}")
        return out.stdout.strip()

    def elements(self, pid: int) -> list:
        """The app's Accessibility elements, or [] if that pid is not a running app (the observer would otherwise
        fall back to whatever app is in front)."""
        from wingman.perception import MacObserver

        obs = MacObserver().observe(vision=False, pid=pid)
        return obs.elements if obs.pid == pid else []

    def press(self, element) -> bool:
        from ApplicationServices import AXUIElementPerformAction

        return AXUIElementPerformAction(element.ref, "AXPress") == 0

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


MAC = Mac()


def _mac(mac: Mac | None) -> Mac:
    return mac or MAC  # looked up at call time, so tests can swap the module's MAC


def _wait_pid(mac: Mac, bundle: str, timeout: float = 15.0) -> int:
    deadline = time.monotonic() + timeout
    while (pid := mac.running_pid(bundle)) is None:
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{bundle} did not start within {timeout:.0f}s")
        mac.sleep(0.2)
    return pid


# ---------------------------------------------------------------- Calculator


def calc_expected(seed: int) -> dict:
    rng = random.Random(f"calc/{seed}")
    a, b = rng.randint(12, 99), rng.randint(12, 99)
    return {"a": a, "b": b, "answer": a * b}


def read_display(elements: list) -> tuple[str | None, str]:
    """(display text, last expression text) from Calculator's elements. The display is the "Edit field" static
    text; if a localized label hides it, the last static text that reads as a number."""
    texts = [e for e in elements if e.role == "AXStaticText"]
    display = next((e for e in texts if e.label == DISPLAY_LABEL), None)
    if display is None:
        display = next((e for e in reversed(texts) if parse_number(e.value) is not None), None)
    expression = next((e.value for e in texts if e.label == EXPRESSION_LABEL), "")
    return (display.value if display is not None else None), expression


def parse_number(text: str | None) -> Decimal | None:
    """ "4,042" / "4 042" / "4042.0" / "−12" -> Decimal. None for anything else (a truncated "1.3333…" too)."""
    if text is None:
        return None
    t = text.strip().replace("\u2212", "-").replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    t = t.replace(",", "")
    if not re.fullmatch(r"-?\d+(\.\d+)?", t):
        return None
    try:
        return Decimal(t)
    except InvalidOperation:
        return None


def _calc_elements(mac: Mac, pid: int, want_display: bool = True, timeout: float = 5.0) -> list:
    deadline = time.monotonic() + timeout
    while True:
        els = mac.elements(pid)
        if not want_display or read_display(els)[0] is not None or time.monotonic() >= deadline:
            return els
        mac.sleep(0.2)


def calc_setup(ctx: dict, mac: Mac | None = None) -> None:
    mac = _mac(mac)
    pid = mac.running_pid(CALCULATOR)
    ctx["launched"] = pid is None
    if pid is None:
        mac.launch(CALCULATOR)
        pid = _wait_pid(mac, CALCULATOR)
    ctx["pid"] = pid
    for _ in range(3):  # "Clear" clears the entry, "All Clear" everything; the label changes as it clears
        els = _calc_elements(mac, pid)
        if read_display(els)[0] == "0" and not read_display(els)[1]:
            break
        button = next((e for label in CLEAR_LABELS for e in els if e.role == "AXButton" and e.label == label), None)
        if button is None:
            raise RuntimeError("Calculator has no Clear button on screen")
        mac.press(button)
        mac.sleep(0.2)
    ctx["display_before"] = read_display(_calc_elements(mac, pid))[0]
    mac.activate(CALCULATOR)


def calc_check(ctx: dict, mac: Mac | None = None) -> dict:
    mac = _mac(mac)
    pid = mac.running_pid(CALCULATOR)
    display, expression = read_display(_calc_elements(mac, pid)) if pid is not None else (None, "")
    value = parse_number(display)
    answer = Decimal(ctx["expected"]["answer"])
    correct = value is not None and value == answer
    return {"success": correct, "metrics": {
        "correct": correct, "display": display, "last_expression": expression, "expected": int(answer),
        "abs_error": float(abs(value - answer)) if value is not None else None,
        "app_running": pid is not None,
    }}


def calc_teardown(ctx: dict, mac: Mac | None = None) -> None:
    mac = _mac(mac)
    if ctx.get("launched") and mac.running_pid(CALCULATOR) is not None:
        mac.quit(CALCULATOR)


# ---------------------------------------------------------------- TextEdit

_WORDS = ("apple", "river", "green", "stone", "window", "paper", "music", "garden", "yellow", "bridge", "candle",
          "silver", "orange", "forest", "pencil", "summer", "ocean", "little", "cloud", "basket", "morning", "quiet")

NEW_DOCUMENT = f"""on run argv
tell application id "{TEXTEDIT}"
set d to make new document
return name of d
end tell
end run"""

DOCUMENT_NAMES = f"""on run argv
tell application id "{TEXTEDIT}"
set out to ""
repeat with d in (get every document)
set out to out & (name of d) & linefeed
end repeat
return out
end tell
end run"""

DOCUMENT_TEXT = f"""on run argv
tell application id "{TEXTEDIT}"
return text of document (item 1 of argv)
end tell
end run"""

CLOSE_DOCUMENT = f"""on run argv
tell application id "{TEXTEDIT}"
if exists document (item 1 of argv) then
close document (item 1 of argv) saving no
return "1"
end if
return "0"
end tell
end run"""


def textedit_expected(seed: int) -> dict:
    rng = random.Random(f"textedit/{seed}")
    line1 = " ".join(rng.sample(_WORDS, 4)).capitalize()
    line2 = " ".join(rng.sample(_WORDS, 5)).capitalize()
    return {"line1": line1, "line2": line2}


def _documents(mac: Mac) -> list[str]:
    return [n for n in mac.osa(DOCUMENT_NAMES).split("\n") if n]


def textedit_setup(ctx: dict, mac: Mac | None = None) -> None:
    mac = _mac(mac)
    ctx["launched"] = mac.running_pid(TEXTEDIT) is None
    ctx["created"] = []
    if ctx["launched"]:
        mac.launch(TEXTEDIT)
        _wait_pid(mac, TEXTEDIT)
        mac.sleep(1.0)  # TextEdit opens its own "Untitled" document as it starts
        ctx["created"] += _documents(mac)  # nobody else's: TextEdit was not running
    name = mac.osa(NEW_DOCUMENT)
    ctx["created"].append(name)
    ctx["document"] = name
    mac.activate(TEXTEDIT)


def normalise_text(text: str) -> str:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip("\n")


def textedit_check(ctx: dict, mac: Mac | None = None) -> dict:
    mac = _mac(mac)
    expected = f"{ctx['expected']['line1']}\n{ctx['expected']['line2']}"
    try:
        raw = mac.osa(DOCUMENT_TEXT, ctx["document"]) if mac.running_pid(TEXTEDIT) is not None else None
    except RuntimeError:
        raw = None  # the document was closed
    got = normalise_text(raw) if raw is not None else None
    exact = got == expected
    similarity = 1.0 if exact else round(difflib.SequenceMatcher(None, got or "", expected).ratio(), 3)
    return {"success": exact, "metrics": {
        "exact": exact, "similarity": similarity, "text": (got or "")[:500], "document_found": raw is not None,
        "document": ctx["document"],
    }}


def textedit_teardown(ctx: dict, mac: Mac | None = None) -> None:
    mac = _mac(mac)
    if mac.running_pid(TEXTEDIT) is None:
        return
    for name in ctx.get("created", []):
        mac.osa(CLOSE_DOCUMENT, name)
    if ctx.get("launched") and not _documents(mac):
        mac.quit(TEXTEDIT)

