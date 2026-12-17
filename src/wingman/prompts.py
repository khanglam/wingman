"""Prompts. Kept short and explicit: small local models follow a tight format much better than a long essay."""

from __future__ import annotations

from wingman.perception import Observation

SYSTEM = """You are Wingman, an agent that operates a Mac to complete the user's goal.
Each turn you get the goal, the frontmost app, a numbered list of on-screen UI elements{vision_note}, and your recent steps.
Reply with exactly ONE flat JSON object and nothing else. "action" is always a string. Copy one of these shapes:

{{"thought": "the Send button is element 12", "action": "click", "element": 12}}
{{"thought": "...", "action": "click", "x": 640, "y": 300}}{coord_note}
{{"thought": "...", "action": "double_click", "element": 5}}
{{"thought": "...", "action": "right_click", "element": 5}}
{{"thought": "...", "action": "type", "text": "hello world", "element": 3}}   ("element" optional: clicked first; "\\n" = Return)
{{"thought": "...", "action": "key", "keys": "cmd+l"}}   (return, esc, tab, space, delete, up/down/left/right, cmd/shift/alt/ctrl+<key>)
{{"thought": "...", "action": "scroll", "dy": -5}}   (negative = down; optional "element" to scroll inside)
{{"thought": "...", "action": "open_app", "app": "Safari"}}
{{"thought": "...", "action": "open_url", "url": "https://example.com"}}
{{"thought": "...", "action": "wait", "seconds": 2}}
{{"thought": "...", "action": "ask_user", "question": "Which account?"}}   (only if you truly cannot proceed)
{{"thought": "...", "action": "done", "summary": "what was done", "success": true}}   (goal complete; or impossible: false)

Add "risky": true to any action that is hard to undo.

Rules:
- Prefer "element" ids over coordinates. Prefer keyboard shortcuts and open_app/open_url when they are faster.
- Check the screen to confirm your last step worked before moving on. If it did not, try something different.
- Set "risky": true for anything hard to undo: sending, deleting, buying, submitting, posting.
- Never enter passwords or payment details; ask_user instead.
- New instructions from the user override the original goal."""


def system_prompt(vision: bool, coord_scale: int = 0) -> str:
    if not vision:
        coord_note = "   (needs a screenshot: you have none, use element ids)"
    elif coord_scale:
        coord_note = f"   (x, y on a 0-{coord_scale} grid over the screenshot; 0,0 = top-left)"
    else:
        coord_note = "   (x, y = screenshot pixels)"
    return SYSTEM.format(vision_note=" and a screenshot with element ids drawn on it" if vision else "",
                         coord_note=coord_note)


def user_prompt(goal: str, obs: Observation, history: list[str], lessons: list[str], updates: list[str],
                max_elements: int) -> str:
    parts = [f"GOAL: {goal}"]
    if updates:
        parts.append("NEW INSTRUCTIONS FROM THE USER (most recent last):\n" + "\n".join(f"- {u}" for u in updates))
    if lessons:
        parts.append("LESSONS FROM PAST RUNS:\n" + "\n".join(f"- {l}" for l in lessons))
    parts.append(f"FRONTMOST APP: {obs.app or 'unknown'}")
    lines = [e.line() for e in obs.elements[:max_elements]]
    parts.append("UI ELEMENTS:\n" + ("\n".join(lines) if lines else "(none readable - rely on the screenshot)"))
    if obs.geometry:
        parts.append(f"SCREENSHOT: {obs.geometry.image_w}x{obs.geometry.image_h} px")
    parts.append("YOUR RECENT STEPS:\n" + ("\n".join(history) if history else "(none yet - this is the first step)"))
    parts.append("Reply with one JSON object.")
    return "\n\n".join(parts)


REFLECT_SYSTEM = """You review a finished computer-use run and write lessons that will help next time.
Reply with one JSON object: {"lessons": ["...", "..."]}  (0 to 3 lessons, each one short, concrete and reusable,
e.g. "In Safari, cmd+l focuses the address bar". No lessons about this specific goal's content.)"""


def reflect_prompt(goal: str, outcome: str, history: list[str]) -> str:
    return f"GOAL: {goal}\nOUTCOME: {outcome}\nSTEPS:\n" + "\n".join(history[-30:])
