"""What the live brain is told, and how its streamed output becomes actions while it is still being written.

The brain writes JSON Lines: one object per line. Each line is parsed and executed as soon as its newline
arrives, so the first action runs while the model is still writing the second.

A pass is mostly the model reading its prompt (measured: 1.7-2.5k tokens, 2-3.5 s; under 0.5 s when the prefix is
cached). So the system prompt is byte-identical on every pass for a given brain (it does not change with whether
this pass carries a screenshot), and the context puts what stays the same during a task first and what changes
last. Screenshots are sent only when the element list is not enough (live/session.py).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Iterable, Iterator

from wingman.actions import KINDS, SKILL_KINDS, Action, ActionParseError, parse_action

LIVE_SYSTEM = """You are Wingman, a live assistant that operates this Mac for the user while they watch.
You get a numbered list of on-screen UI elements{vision_note}. {audio_note}
Element lines are literal: [id] Role text="..." x=.. y=..; inputs, pop-ups and sliders show label="..." and
value="..." (value="" means EMPTY); checkboxes say checked or unchecked; greyed-out ones say disabled.

Write ONE JSON object per line, no other text. Each line is executed the moment you finish it.
{heard_rule}Next, compare the screen with what the user asked, in one line:
{{"check": "<what the screen shows now, relative to the request>", "complete": false}}
Set "complete": true ONLY if the request is fully satisfied right now (then write nothing else).
Then write ALWAYS at least one action (or a "say" line if you truly cannot help). Write only actions you can do
without seeing their result first (at most {max_batch}); you see the screen again right after they run.
No explanations and no thoughts: just the check line and the action lines. One reply is one look at the screen:
the check line comes first, a second check line ends the reply, and an action is never repeated in it.
If the app you need is not in front, start with open_app.

{{"action": "click", "element": 12}}
{{"action": "click", "x": 640, "y": 300}}{coord_note}
{{"action": "double_click", "element": 5}}
{{"action": "right_click", "element": 5}}
{{"action": "type", "text": "hello", "element": 3}}   (into a field: replaces what is in it; add "append": true to add
to it; "element" optional; "\\n" = Return)
{{"action": "key", "keys": "cmd+n"}}   (return, esc, tab, space, delete, arrows, cmd/shift/alt/ctrl+<key>)
{{"action": "select", "element": 7, "text": "Medium"}}   (choose an option in a pop-up menu or drop-down)
{{"action": "scroll", "dy": -5}}   (negative = down)
{{"action": "open_app", "app": "Notes"}}
{{"action": "open_url", "url": "https://example.com"}}
{{"action": "wait", "seconds": 1}}{look_line}
{{"action": "say", "text": "short reply to the user"}}   (answers, or a question if you are stuck)
{{"action": "done", "summary": "what you did", "success": true}}

Rules:
- Do exactly what the user asked and nothing more. NEVER invent content: only type text the user actually said
  (e.g. "make a groceries list" means create the list with its title, NOT make up items to put in it).
- The moment the request is satisfied, write a done line. Do not keep going "to be helpful". Look for on-screen
  messages that say it is complete (e.g. "won", "finished", "saved", "sent", "success") and finish when you see one.
- If an action changed nothing on screen, do not repeat it: the target is disabled, already done, or wrong.
- If finishing needs information the user did not give, do what you can, then say what you need and stop.
- Prefer element ids, keyboard shortcuts and open_app/open_url. Check the screen confirms your last actions worked.
- The newest thing the user said always wins. If they correct you, follow the correction.
- Add "risky": true to anything hard to undo (send, delete, buy, submit, post).
- Never type passwords or payment details.
- When the user's request is complete, write a done line.{extra_actions}"""

SKILL_ACTION = """
{"action": "skill", "name": "make_note", "args": {"title": "groceries"}}   runs one of SKILLS YOU KNOW at
  machine speed. Use it whenever one fits the request: it is much faster than single steps."""
WATCH_ACTION = """
{"action": "watch", "when": "the download finishes", "then": "open the file"}   ("then" optional) keeps an eye on
  the app and tells the user when it happens (or then does it). Use it when they ask to be told when something
  happens, or to do something when it happens."""
AUTOMATE_ACTION = """
{"action": "automate", "goal": "<the request>"}   has a program written that plays it out at machine speed.
  Use it when the request is a loop or a game: many similar steps whose details depend on what the screen shows."""

EARLY_SAFE_KINDS = {"open_app", "open_url", "wait"}  # allowed while the user is still talking (plus "say")
# What comes after these must be planned on the screen they produce, so a batch ends right after one.
SCREEN_REPLACING_KINDS = {"open_app", "open_url", "click", "double_click", "right_click"}


def live_system_prompt(vision: bool, hears_audio: bool, coord_scale: int, max_batch: int, skills: bool = False,
                       automate: bool = False, watch: bool = False) -> str:
    """vision: the brain can see screenshots at all (not: this pass has one), so the prompt stays the same."""
    if not vision:
        coord_note = "   (needs a screenshot: you have none, use element ids)"
    elif coord_scale:
        coord_note = f"   (only with a screenshot attached: x, y on a 0-{coord_scale} grid over it)"
    else:
        coord_note = "   (only with a screenshot attached: x, y = its pixels)"
    extra = "".join(text for text, on in ((SKILL_ACTION, skills), (AUTOMATE_ACTION, automate), (WATCH_ACTION, watch))
                    if on)
    heard_rule = ('First, if there is new speech from the user, write what they said:\n{"heard": "<their words>"}\n'
                  'Then:\n' if hears_audio else '')
    return LIVE_SYSTEM.format(
        heard_rule=heard_rule,
        vision_note=(", and a screenshot with the ids drawn on it when the list alone is not enough" if vision
                     else ""),
        look_line=('\n{"action": "look"}   (you need to see the screen: you get a screenshot on the next pass)'
                   if vision else "") + ('\n{"action": "look", "full": true}   (only when the request is about the '
                                         "browser itself: also lists its toolbar, bookmarks and menus)"),
        audio_note=("You also hear the user's newest speech as audio." if hears_audio
                    else "The user's newest words are given as text."),
        coord_note=coord_note,
        max_batch=max_batch,
        extra_actions=("\n\nMore actions:" + extra) if extra else "",
    )


@dataclass
class LiveContext:
    requests: list[str] = field(default_factory=list)  # what the user asked, oldest first (text)
    recent: list[str] = field(default_factory=list)    # what Wingman did recently, with outcomes
    app: str = ""
    elements: list[str] = field(default_factory=list)
    new_speech_text: str | None = None  # typed input, or speech for brains that cannot hear
    new_speech_audio: bool = False      # the user's newest speech is attached as audio
    speech_in_progress: bool = False
    screen_size: tuple[int, int] | None = None
    lessons: list[str] = field(default_factory=list)  # learned in earlier runs in this app
    skills: list[str] = field(default_factory=list)   # saved skills that may fit, one line each
    advice: list[str] = field(default_factory=list)   # a second opinion on what to do differently, when stuck

    def render(self) -> str:
        # What stays the same during a task first (a cached prefix), what changes from pass to pass last.
        parts = []
        if self.requests:
            parts.append("WHAT THE USER ASKED (oldest first):\n" + "\n".join(f"- {r}" for r in self.requests[-8:]))
        if self.lessons:
            parts.append("LESSONS FROM EARLIER:\n" + "\n".join(f"- {l}" for l in self.lessons))
        if self.skills:
            parts.append("SKILLS YOU KNOW:\n" + "\n".join(f"- {s}" for s in self.skills))
        if self.advice:
            parts.append("ADVICE (you were stuck; follow this now):\n" + "\n".join(f"- {a}" for a in self.advice))
        if self.new_speech_text:
            parts.append(f"NEW FROM THE USER: {self.new_speech_text}")
        if self.new_speech_audio and not self.speech_in_progress:
            parts.append('NEW SPEECH FROM THE USER IS ATTACHED AS AUDIO. Your first line must be {"heard": "<their exact words>"}.')
        if self.speech_in_progress:
            parts.append("The user is STILL SPEAKING. Only open_app / open_url / wait / say for now, if clearly useful.")
        parts.append(f"FRONTMOST APP: {self.app or 'unknown'}")
        parts.append("UI ELEMENTS:\n" + ("\n".join(self.elements) if self.elements else "(none readable)"))
        if self.screen_size:
            parts.append(f"SCREENSHOT: {self.screen_size[0]}x{self.screen_size[1]} px")
        parts.append("RECENTLY DONE:\n" + ("\n".join(self.recent[-10:]) if self.recent else "(nothing yet)"))
        return "\n\n".join(parts)


@dataclass
class Heard:
    text: str


@dataclass
class Say:
    text: str


@dataclass
class Check:
    text: str
    complete: bool


@dataclass
class Unknown:
    """An action name that is not in the vocabulary (e.g. "triple_click"): reported back, not silently dropped."""

    name: str


@dataclass
class Look:
    """The brain wants a screenshot on the next pass; full: also the browser's own toolbar, bookmarks and menus."""

    full: bool = False


@dataclass
class SkillCall:
    name: str
    args: dict


@dataclass
class Automate:
    goal: str


@dataclass
class Watch:
    when: str
    then: str | None = None


def reactive_profile(profile, max_tokens: int):
    """The reactive brain's profile with its output capped (a rambling reply costs seconds), unless it thinks
    first: thinking tokens count against the same cap."""
    from dataclasses import replace

    if not max_tokens or profile.think:
        return profile
    return replace(profile, max_tokens=min(profile.max_tokens, max_tokens))


def lines(chunks: Iterable[str]) -> Iterator[str]:
    """Reassemble streamed text chunks into complete lines, yielding each as soon as its newline arrives."""
    buf = ""
    for chunk in chunks:
        buf += chunk
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            if line.strip():
                yield line.strip()
    if buf.strip():
        yield buf.strip()


def parse_line(line: str) -> Action | Heard | Say | Check | SkillCall | Automate | Look | Watch | None:
    """One streamed line -> an action, a transcript, a reply to the user, or None (noise, fences, prose)."""
    line = line.strip().strip(",")
    if not line.startswith("{"):
        return None
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    if isinstance(data, dict) and "heard" in data and "action" not in data:
        return Heard(str(data["heard"]).strip())
    if isinstance(data, dict) and "check" in data and "action" not in data:
        return Check(str(data["check"]).strip(), data.get("complete") is True)
    if isinstance(data, dict) and data.get("action") == "say":
        return Say(str(data.get("text", "")).strip())
    if isinstance(data, dict) and data.get("action") == "skill" and data.get("name"):
        args = data.get("args") if isinstance(data.get("args"), dict) else {}
        return SkillCall(str(data["name"]).strip(), {str(k): v for k, v in args.items()})
    if isinstance(data, dict) and data.get("action") == "watch" and str(data.get("when") or "").strip():
        then = " ".join(str(data.get("then") or "").split())
        return Watch(" ".join(str(data["when"]).split()), then or None)
    if isinstance(data, dict) and data.get("action") == "look":
        return Look(data.get("full") is True)
    if isinstance(data, dict) and data.get("action") == "automate":
        return Automate(" ".join(str(data.get("goal") or "").split()))
    try:
        return parse_action(line)
    except ActionParseError:
        kind = data.get("action") if isinstance(data, dict) else None
        known = KINDS | SKILL_KINDS | {"say", "skill", "automate", "watch", "look"}
        if isinstance(kind, str) and kind.strip() and kind.strip().lower() not in known:
            return Unknown(kind.strip()[:40])
        return None
