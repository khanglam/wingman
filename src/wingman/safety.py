"""Confirmation gate for actions that are hard to undo (send, delete, pay, ...), and the human-verification check
(human_check) that no action may answer.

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


# Human-verification challenges (CAPTCHA, Cloudflare Turnstile, hCaptcha, reCAPTCHA, press-and-hold checks): these
# are for the person, never done by Wingman. Recognised by the frame the element is in (the challenge providers'
# iframes), by its words, or by a checkbox whose words are about being human.
CHALLENGE_FRAMES = ("challenges.cloudflare.com", "hcaptcha.com", "recaptcha.net", "google.com/recaptcha",
                    "arkoselabs.com", "funcaptcha.com", "captcha-delivery.com", "px-cloud.net")
CHALLENGE_WORDS = re.compile(
    r"verify (that )?you are (a )?human|confirm (that )?you are (a )?human|are you (a )?(human|robot)|"
    r"i'?m not a robot|i am not a robot|\b(re|h)?captcha\b|"
    r"human verification|verify you'?re human|prove you'?re human", re.IGNORECASE)
HUMAN_CHECKBOX = re.compile(r"\b(human|robot)\b", re.IGNORECASE)
CHALLENGE_KINDS = POINTER_KINDS | {"click_at", "type", "key", "select", "key_down", "key_up"}


def _challenge_frame(url: str) -> str:
    """The challenge provider a frame's address belongs to, or ""."""
    u = (url or "").lower().split("://", 1)[-1]
    host = u.split("/", 1)[0]
    for pattern in CHALLENGE_FRAMES:
        if "/" in pattern:
            if u.startswith(pattern) or u.startswith("www." + pattern):
                return pattern
        elif host == pattern or host.endswith("." + pattern):
            return pattern
    return ""


def human_check(action: Action, target: Element | None, frame_url: str = "") -> str:
    """What makes `action` a human-verification challenge ("" when it is not): its target lies in a challenge
    provider's frame (`frame_url`: the address of the web area the target is in), says it is one, or is a checkbox
    about being human. Every brain's actions go through ActionRunner, which refuses these and stops the task."""
    if action.kind not in CHALLENGE_KINDS or target is None:
        return ""
    if provider := _challenge_frame(frame_url):
        return f"a human-verification check from {provider}"
    words = f"{target.label} {target.value}"
    if m := CHALLENGE_WORDS.search(words):
        return f"a human-verification check (“{m.group(0)}”)"
    if target.role in ("AXCheckBox", "AXSwitch") and HUMAN_CHECKBOX.search(words):
        return f"a human-verification check (“{(target.label or target.value).strip()[:60]}”)"
    return ""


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


def ask_dialog(description: str, reason: str, timeout: int = 60) -> bool | None:
    """A native dialog that pops over whatever app is in front. Anything but 'Allow' denies; no answer within
    `timeout` is None (not now: never remembered as his answer)."""
    msg = f"Wingman wants to: {description}\n\nWhy you're asked: {reason}"
    script = (
        'display dialog item 1 of argv with title "Wingman" buttons {"Deny", "Allow"} '
        f'default button "Deny" cancel button "Deny" with icon caution giving up after {timeout}'
    )
    r = subprocess.run(["osascript", "-e", f"on run argv\n{script}\nend run", msg], capture_output=True, text=True)
    if "gave up:true" in r.stdout:
        return None
    return r.returncode == 0 and "button returned:Allow" in r.stdout


ask_dialog.asks_him = True  # a person answers it: his yes or no may be remembered (place._app_choice)
