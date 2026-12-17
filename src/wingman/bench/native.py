"""Native-app benchmark tasks (Calculator, TextEdit): the harness sets the app up, reads the result itself, and
cleans up only what it created, and checks that it did.

The page tasks get their ground truth from the page's own reports. A native app cannot report, so here the harness
reads the app after the agent returns: Calculator's display through Accessibility (on macOS 27.2 it is the
AXStaticText labelled "Edit field", its value the number as shown, e.g. "4,042"; a second one, "Last Expression",
shows what was computed), TextEdit's document through AppleScript, by the id of the window set-up made for it.

Set-up and tear-down never touch what the user had. Set-up records whether it launched the app and the window ids
of the documents it created (launching TextEdit makes an "Untitled" document by itself, which is then set-up's too).
Tear-down closes only those windows, without saving, then checks that none of them still exists and that the app
is gone if set-up launched it, retries once, and raises TeardownIncomplete with what is left otherwise.

Facts behind this, established on macOS 27.2 TextEdit (2026-12-17):
- Running any AppleScript that uses TextEdit's terms launches TextEdit if it is not running, even inside an
  `if application id ... is running` guard (it launches to compile the script). So every TextEdit script here is
  only sent after a check in Python that TextEdit runs; otherwise a check or a tear-down would start TextEdit again.
- `close ... saving no` closes a document typed into through Accessibility, also while a save sheet is showing.
- `quit` with a modified untitled document open puts up a "Do you want to keep this new document?" sheet and does
  not return; afterwards TextEdit refused every quit ("User canceled", -128) even with no documents left. So
  tear-down quits only when no document at all is open, with a time limit.
- Names are not stable markers (a later document can be "Untitled 2" again); window ids are, until closed.
- NSRunningApplication intermittently reported TextEdit as not running while it ran (3 of 4 runs that typed into
  it); the old tear-down then returned early and left TextEdit open with the documents. Running is now asked of
  the process table (pgrep).
"""

from __future__ import annotations

import difflib
import os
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
PROCESS_NAMES = {CALCULATOR: "Calculator", TEXTEDIT: "TextEdit"}
QUIT_WAIT_STEPS = 25  # x 0.2 s


class TeardownIncomplete(RuntimeError):
    """Tear-down could not remove everything set-up created (after one retry). The message says what is left."""


class Mac:
    """Everything the native tasks do to the system, in one object the tests replace."""

    def running_pid(self, bundle: str) -> int | None:
        """Asked of the process table each time. NSRunningApplication was tried first and, in the harness's process,
        intermittently said TextEdit was not running while it was (seen in 3 of 4 runs that typed into it)."""
        out = subprocess.run(["pgrep", "-x", "-U", str(os.getuid()), PROCESS_NAMES[bundle]], capture_output=True,
                             text=True, timeout=10).stdout.split()
        return int(out[0]) if out else None

    def launch(self, bundle: str) -> None:
        subprocess.run(["open", "-b", bundle], check=True, capture_output=True, timeout=20)

    def activate(self, bundle: str) -> None:
        self.osa(f'tell application id "{bundle}" to activate')

    def quit(self, bundle: str) -> None:
        self.osa(f'tell application id "{bundle}" to quit', timeout=10)

    def osa(self, script: str, *args: str, timeout: float = 20) -> str:
        try:
            out = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"osascript did not answer within {timeout:g}s (a dialog may be open)") from None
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


def _wait_pid(mac: Mac, bundle: str, steps: int = 75) -> int:
    for _ in range(steps):
        pid = mac.running_pid(bundle)
        if pid is not None:
            return pid
        mac.sleep(0.2)
    raise RuntimeError(f"{bundle} did not start within {steps * 0.2:.0f}s")


def _quit_and_wait(mac: Mac, bundle: str) -> str:
    """Quit an app set-up launched; one retry. "" when it is gone, else what went wrong."""
    problem = ""
    for _ in range(2):
        if mac.running_pid(bundle) is None:
            return ""
        try:
            mac.quit(bundle)
        except RuntimeError as e:
            problem = str(e)
        for _ in range(QUIT_WAIT_STEPS):
            if mac.running_pid(bundle) is None:
                return ""
            mac.sleep(0.2)
    return f"it is still running after two quits{': ' + problem if problem else ''}"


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


def _calc_elements(mac: Mac, pid: int, steps: int = 25) -> list:
    els: list = []
    for _ in range(steps):
        els = mac.elements(pid)
        if read_display(els)[0] is not None:
            return els
        mac.sleep(0.2)
    return els


def calc_setup(ctx: dict, mac: Mac | None = None) -> str:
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
    return f"{'launched' if ctx['launched'] else 'reused the running'} Calculator, display {ctx['display_before']!r}"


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


def calc_teardown(ctx: dict, mac: Mac | None = None) -> str:
    """Quit Calculator if set-up launched it, and check it is gone; leave it running if it was running before."""
    mac = _mac(mac)
    running = mac.running_pid(CALCULATOR) is not None
    if not ctx.get("launched"):
        return "left Calculator running (it was running before)" if running else \
            "Calculator was running before and was quit during the run"
    if not running:
        return "Calculator (launched by set-up) was already closed"
    problem = _quit_and_wait(mac, CALCULATOR)
    if problem:
        raise TeardownIncomplete(f"Calculator (launched by set-up): {problem}")
    return "quit Calculator"


# ---------------------------------------------------------------- TextEdit

_WORDS = ("apple", "river", "green", "stone", "window", "paper", "music", "garden", "yellow", "bridge", "candle",
          "silver", "orange", "forest", "pencil", "summer", "ocean", "little", "cloud", "basket", "morning", "quiet")

# Every TextEdit script below is sent only while TextEdit runs (see the module doc): _te() checks that first.

NEW_DOCUMENT = f"""on run argv
tell application id "{TEXTEDIT}"
set d to make new document
repeat with w in (get every window)
if (document of w) is d then return ((id of w) as text) & tab & (name of d)
end repeat
error "no window for the new document"
end tell
end run"""

# Every window that shows a document: "id<TAB>name" lines.
DOCUMENT_WINDOWS = f"""on run argv
tell application id "{TEXTEDIT}"
set out to ""
repeat with w in (get every window)
try
set d to document of w
if d is not missing value then set out to out & ((id of w) as text) & tab & (name of d) & linefeed
end try
end repeat
return out
end tell
end run"""

WINDOW_TEXT = f"""on run argv
tell application id "{TEXTEDIT}"
return text of document of window id ((item 1 of argv) as integer)
end tell
end run"""

CLOSE_WINDOW = f"""on run argv
tell application id "{TEXTEDIT}"
set wid to (item 1 of argv) as integer
if exists window id wid then
close window id wid saving no
return "1"
end if
return "0"
end tell
end run"""


class NotRunning(RuntimeError):
    pass


def _te(mac: Mac, script: str, *args: str) -> str:
    if mac.running_pid(TEXTEDIT) is None:
        raise NotRunning("TextEdit is not running")
    return mac.osa(script, *args)


def _windows(mac: Mac) -> dict[str, str]:
    """window id -> document name, for every window that shows a document."""
    out = {}
    for line in _te(mac, DOCUMENT_WINDOWS).split("\n"):
        if "\t" in line:
            wid, name = line.split("\t", 1)
            out[wid.strip()] = name
    return out


def textedit_expected(seed: int) -> dict:
    rng = random.Random(f"textedit/{seed}")
    line1 = " ".join(rng.sample(_WORDS, 4)).capitalize()
    line2 = " ".join(rng.sample(_WORDS, 5)).capitalize()
    return {"line1": line1, "line2": line2}


def textedit_setup(ctx: dict, mac: Mac | None = None) -> str:
    mac = _mac(mac)
    ctx["launched"] = mac.running_pid(TEXTEDIT) is None
    ctx["created"] = {}  # window id -> document name
    if ctx["launched"]:
        mac.launch(TEXTEDIT)
        _wait_pid(mac, TEXTEDIT)
        mac.sleep(1.0)  # TextEdit opens its own "Untitled" document as it starts
        ctx["created"].update(_windows(mac))  # nobody else's: TextEdit was not running
    wid, name = _te(mac, NEW_DOCUMENT).split("\t", 1)
    ctx["created"][wid] = name
    ctx["window"], ctx["document"] = wid, name
    mac.activate(TEXTEDIT)
    made = ", ".join(f"{n} (window {w})" for w, n in ctx["created"].items())
    return f"{'launched' if ctx['launched'] else 'reused the running'} TextEdit, created {made}; the task's: {name}"


def normalise_text(text: str) -> str:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip("\n")


def textedit_check(ctx: dict, mac: Mac | None = None) -> dict:
    """Read the task's document by its window id; one retry, and the error kept if the read fails."""
    mac = _mac(mac)
    expected = f"{ctx['expected']['line1']}\n{ctx['expected']['line2']}"
    raw, error = None, ""
    for attempt in range(2):
        try:
            if ctx["window"] not in _windows(mac):
                error = "the task's document window is gone"
                break
            raw, error = _te(mac, WINDOW_TEXT, ctx["window"]), ""
            break
        except RuntimeError as e:  # NotRunning included
            error = str(e)
            if isinstance(e, NotRunning):
                break
            mac.sleep(0.5)
    got = normalise_text(raw) if raw is not None else None
    exact = got == expected
    similarity = 1.0 if exact else round(difflib.SequenceMatcher(None, got or "", expected).ratio(), 3)
    return {"success": exact, "metrics": {
        "exact": exact, "similarity": similarity, "text": (got or "")[:500], "document_found": raw is not None,
        "document": ctx["document"], "read_error": error,
    }}


def textedit_teardown(ctx: dict, mac: Mac | None = None) -> str:
    """Close the windows set-up created (by id, without saving), check they are gone, quit TextEdit if set-up
    launched it and no document is left; one retry. Raises TeardownIncomplete with what is left."""
    mac = _mac(mac)
    created: dict = ctx.get("created", {})
    if mac.running_pid(TEXTEDIT) is None:
        return "TextEdit is not running; nothing to close"
    closed, problems = 0, []
    for _ in range(2):
        try:
            left = [w for w in created if w in _windows(mac)]
            for wid in left:
                closed += _te(mac, CLOSE_WINDOW, wid) == "1"
            left = [w for w in created if w in _windows(mac)]
        except NotRunning:
            left = []
        except RuntimeError as e:
            problems.append(str(e))
            left = list(created)
        if not left:
            break
        mac.sleep(0.5)
    if left:
        problems.append("still open: " + ", ".join(f"{created[w]} (window {w})" for w in left))
    note = f"closed {closed} document{'s' if closed != 1 else ''}"
    if ctx.get("launched") and not left:
        try:
            others = list(_windows(mac).values())
        except NotRunning:
            others = []
        if others:
            problems.append(f"did not quit TextEdit (launched by set-up): other documents are open: {', '.join(others)}")
        else:
            problem = _quit_and_wait(mac, TEXTEDIT)
            if problem:
                problems.append(f"TextEdit (launched by set-up): {problem}")
            else:
                note += ", quit TextEdit"
    elif not ctx.get("launched"):
        note += ", left TextEdit running (it was running before)"
    if problems:
        raise TeardownIncomplete(f"{note}; " + "; ".join(problems))
    return note
