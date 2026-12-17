"""Confirmation gate for actions that are hard to undo (send, delete, pay, ...).

Two signals: the model's own `risky` flag, and a heuristic on what the action targets or types. Small local
models under-report risk, so the heuristic is the floor, not the model.
"""

from __future__ import annotations

import re
import subprocess

from wingman.actions import POINTER_KINDS, Action
from wingman.perception import Element

RISKY_LABEL = re.compile(
    r"\b(send|delete|remove|erase|discard|trash|pay|purchase|buy|order|checkout|check out|submit|transfer|"
    r"publish|post|tweet|reply all|sign|agree|accept|confirm|approve|unsubscribe|uninstall|format|"
    r"empty trash|wipe|factory reset|reset password|revoke|merge|deploy|book|reserve)\b",
    re.IGNORECASE,
)
RISKY_KEYS = {"cmd+delete", "cmd+backspace", "cmd+shift+delete", "cmd+shift+backspace", "cmd+alt+shift+delete",
              "cmd+option+esc", "cmd+alt+esc", "cmd+q", "ctrl+cmd+q"}
RISKY_TEXT = re.compile(r"\b(rm\s+-[a-z]*[rf]|sudo|mkfs|dd\s+if=|shutdown|reboot|curl[^|]*\|\s*(ba)?sh|DROP\s+TABLE)\b",
                        re.IGNORECASE)


def needs_confirmation(action: Action, target: Element | None, mode: str) -> str | None:
    """A human-readable reason if `action` must be confirmed under `mode` ('risky' | 'all' | 'never')."""
    if mode == "never" or action.kind in ("done", "ask_user", "wait"):
        return None
    if mode == "all":
        return "every action needs confirmation (--confirm all)"
    if action.risky:
        return "the model flagged this action as risky"
    if action.kind in POINTER_KINDS | {"click_at"} and target is not None:
        label = f"{target.label} {target.value}"
        if m := RISKY_LABEL.search(label):
            return f"it clicks {target.role.removeprefix('AX')} \"{target.label or target.value}\" ({m.group(0)!r})"
    if action.kind == "select" and action.text and (m := RISKY_LABEL.search(action.text)):
        return f"it chooses \"{action.text}\" ({m.group(0)!r})"
    if action.kind == "key" and action.keys in RISKY_KEYS:
        return f"{action.keys} can delete or quit"
    if action.kind == "type" and action.text and (m := RISKY_TEXT.search(action.text)):
        return f"the text contains {m.group(0)!r}"
    return None


def ask_dialog(description: str, reason: str, timeout: int = 60) -> bool:
    """A native dialog that pops over whatever app is in front. Anything but 'Allow' (incl. timeout) denies."""
    msg = f"Wingman wants to: {description}\n\nWhy you're asked: {reason}"
    script = (
        'display dialog item 1 of argv with title "Wingman" buttons {"Deny", "Allow"} '
        f'default button "Deny" cancel button "Deny" with icon caution giving up after {timeout}'
    )
    r = subprocess.run(["osascript", "-e", f"on run argv\n{script}\nend run", msg], capture_output=True, text=True)
    return r.returncode == 0 and "button returned:Allow" in r.stdout and "gave up:true" not in r.stdout
