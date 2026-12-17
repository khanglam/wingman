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
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator

from wingman.actions import KINDS, SKILL_KINDS, Action, ActionParseError, parse_action

LIVE_SYSTEM = """You are Wingman: you operate this Mac for the user while they watch.
You get their request and the app's elements: [id] Role text="..."; inputs show label="..." value="..."
(value="" means EMPTY); checkboxes say checked or unchecked; greyed ones say disabled.{vision_note} {audio_note}

JSON lines only. No explanations.
{heard_rule}First: {{"check": "<under 10 words: screen vs request>", "complete": false, "next": "<rest of plan>"}}
"complete": true ONLY when the screen shows it all done; then nothing else.
Then up to {max_batch} actions whose targets stay put (keys, fields); a screen change stops them.
A second check line ends the reply. Repeat an action only on purpose.

Name targets by their text ("label"); "element": N only if text is missing or shared:
{{"action": "click", "label": "Save"}}  (also double_click, right_click{coord_note})
{{"action": "type", "label": "Email", "text": "hi"}}  (replaces what is in it; add "append": true to add)
{{"action": "select", "label": "Plan", "text": "Basic"}}  {{"action": "key", "keys": "cmd+n"}}
{{"action": "open_app", "app": "Notes"}}  {{"action": "open_url", "url": "..."}}  {{"action": "wait", "seconds": 1}}
{{"action": "say", "text": "..."}}  {{"action": "find", "text": "launch"}}  (text on the page)
{{"action": "scroll", "dy": -5}}{extra_actions}{look_line}
{{"action": "done", "summary": "...", "success": true}}

Do exactly what was asked; never type anything the user did not say. Stop when the screen shows it is done. If an
action changed nothing, do not repeat it; never press a disabled one. Keys reach the app
without clicking a canvas first. Add "risky": true to send, delete, buy, submit. No passwords or
payment details."""

SKILL_ACTION = """
{"action": "skill", "name": "make_note", "args": {"title": "x"}}   (one of SKILLS YOU KNOW, when one fits)"""
WATCH_ACTION = """
{"action": "watch", "when": "it finishes", "then": "open it"}   ("tell me when ...")"""
AUTOMATE_ACTION = """
{"action": "automate", "goal": "<the request>"}   (a timed task: it must react within a second)"""

# A request phrased as a question: it asks to be told something.
QUESTION = re.compile(r"^\s*(what|which|who|whom|whose|where|when|why|how|is|are|was|were|does|do|did|can|could|"
                      r"will|would|should|tell me|show me|find out)\b", re.IGNORECASE)
EARLY_SAFE_KINDS = {"open_app", "open_url", "wait"}  # allowed while the user is still talking (plus "say")
# What comes after these must be planned on the screen they produce, so a batch ends right after one. Other
# actions go on while their targets stay put (live/session.py checks before each one).
SCREEN_REPLACING_KINDS = {"open_app", "open_url"}


def live_system_prompt(vision: bool, hears_audio: bool, coord_scale: int, max_batch: int, skills: bool = False,
                       automate: bool = False, watch: bool = False) -> str:
    """vision: the brain can see screenshots at all (not: this pass has one), so the prompt stays the same."""
    if not vision:
        coord_note = ""
    elif coord_scale:
        coord_note = f'; "x", "y" on a 0-{coord_scale} grid of a screenshot'
    else:
        coord_note = '; "x", "y" in screenshot pixels'
    extra = "".join(text for text, on in ((SKILL_ACTION, skills), (AUTOMATE_ACTION, automate), (WATCH_ACTION, watch))
                    if on)
    heard_rule = ('New speech? Write it down first: {"heard": "<their words>"}\n' if hears_audio else '')
    return LIVE_SYSTEM.format(
        heard_rule=heard_rule,
        vision_note=" Sometimes also a screenshot." if vision else "",
        look_line=('\n{"action": "look"}   (a screenshot next time; "full": true adds the browser\'s own toolbar)'
                   if vision else '\n{"action": "look", "full": true}   (adds the browser\'s own toolbar and menus)'),
        audio_note=("You also hear the user's newest speech as audio." if hears_audio
                    else "The user's newest words are given as text."),
        coord_note=coord_note,
        max_batch=max_batch,
        extra_actions=extra,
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
    plan: str = ""                                     # the rest of its plan, from its last check line
    nudge: str = ""                                    # its last reply planned but did not act: say so
    found: str = ""                                    # what its last find matched on the whole page
    notes: list[str] = field(default_factory=list)     # notebook entries retrieved for this screen (notebook.py)
    strategy: str = ""                                 # a long task's strategy page (strategy.py)
    ongoing: str = ""                                  # a long task's rule: it has no finish (live/ongoing.py)
    tracked: str = ""                                  # a long task's tracked numbers now ("TRACKED: XP 1240 ...")
    canvas: bool = False                               # the screen has (almost) no readable elements

    def render(self) -> str:
        return "\n\n".join(p for p in self.parts().values() if p)

    def parts(self) -> dict[str, str]:
        """The prompt in named parts. "stable" (the request, lessons, skills, advice) stays byte-identical while
        none of those change, so a brain can read it once and resume from it on later passes; the rest ("new":
        what the user just said, then the screen, the elements and what was done) changes every pass."""
        stable = []
        if self.requests:
            stable.append("WHAT THE USER ASKED (oldest first):\n" + "\n".join(f"- {r}" for r in self.requests[-8:]))
        if self.ongoing:
            stable.append(self.ongoing)
        if self.strategy:
            stable.append(self.strategy)
        if self.lessons:
            stable.append("LESSONS FROM EARLIER:\n" + "\n".join(f"- {l}" for l in self.lessons[:STEP_LESSONS]))
        if self.notes:
            stable.append("NOTES FOR THIS PLACE (from earlier; most relevant first):\n"
                          + "\n".join(f"- {n}" for n in self.notes))
        if self.skills:
            stable.append("SKILLS YOU KNOW:\n" + "\n".join(f"- {s}" for s in self.skills[:STEP_SKILLS]))
        if self.advice:
            stable.append("ADVICE (you were stuck; follow this now):\n" + "\n".join(f"- {a}" for a in self.advice))
        new = []
        if self.new_speech_text:
            new.append(f"NEW FROM THE USER: {self.new_speech_text}")
        if self.new_speech_audio and not self.speech_in_progress:
            new.append('NEW SPEECH FROM THE USER IS ATTACHED AS AUDIO. Your first line must be {"heard": "<their '
                       'exact words>"}.')
        if self.speech_in_progress:
            new.append("The user is STILL SPEAKING. Only open_app / open_url / wait / say for now, if clearly useful.")
        screen = [f"FRONTMOST APP: {self.app or 'unknown'}"]
        if self.screen_size:
            screen.append(f"SCREENSHOT: {self.screen_size[0]}x{self.screen_size[1]} px")
        if self.canvas and self.screen_size:
            screen.append(CANVAS_HINT)
        if self.tracked:
            screen.append(self.tracked)
        recent = [_short(r, RECENT_CHARS) for r in self.recent[-STEP_RECENT:]]
        return {"stable": "\n\n".join(stable), "new": "\n\n".join(new), "screen": "\n\n".join(screen),
                "elements": "UI ELEMENTS:\n" + ("\n".join(self.elements) if self.elements else "(none readable)"),
                "recent": "WHAT YOU DID (most recent last):\n" + ("\n".join(recent) if recent else "(nothing yet)"),
                "plan": f"YOUR PLAN FROM THE LAST LOOK: {_short(self.plan, 200)}" if self.plan else "",
                "nudge": self.nudge, "found": self.found}

    def stable_text(self) -> str:
        return self.parts()["stable"]

    def volatile_text(self) -> str:
        """Everything after the stable part, joined as render() joins it."""
        return "\n\n".join(p for name, p in self.parts().items() if name != "stable" and p)

    def token_estimate(self, system: str = "") -> dict[str, int]:
        """About how many tokens each part costs (4 characters a token): every token is read again on each pass
        by a model whose cache only helps when the whole prompt repeats (Qwen4 on Ollama, ~1.1 ms a token)."""
        sizes = {name: len(text) // 4 for name, text in self.parts().items()}
        sizes["system"] = len(system) // 4
        sizes["total"] = sum(sizes.values())
        return sizes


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
    next: str = ""  # the rest of its plan


@dataclass
class Unknown:
    """An action name that is not in the vocabulary (e.g. "triple_click"): reported back, not silently dropped."""

    name: str


@dataclass
class Invalid:
    """A known action written so that it cannot be carried out ("element": [6, 7]): reported back with why."""

    kind: str
    error: str


@dataclass
class Find:
    """Look for a text anywhere on the page, beyond the lines the element list shows; answered on the next pass."""

    text: str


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
    asked: bool = False  # the brain's own line asked for it (not the ladder): its kind is checked first


@dataclass
class Watch:
    when: str
    then: str | None = None


STEP_RECENT, RECENT_CHARS = 6, 140  # the last few actions, one short line each
# Only on a screen with (almost) no readable elements, in the per-pass part, so the system prompt stays the same
CANVAS_HINT = ('NO READABLE ELEMENTS HERE: act on the screenshot ("x", "y") or with keys; to hold a key: '
               '{"action": "key", "keys": "right", "hold": 0.5}')
STEP_LESSONS = STEP_SKILLS = 4
STEP_LESS_ROLES = {"AXMenuBarItem", "AXMenuItem"}


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def step_elements(obs, with_image: bool, max_controls: int = 120, max_text: int = 40, text_chars: int = 60,
                  max_other: int = 12) -> list[str]:
    """The element lines one step is given, by relevance rather than a flat cap: every control inside the page or
    window first (inputs, buttons, links, in reading order, up to max_controls), static text shortened to
    text_chars and capped at max_text lines, then the few controls around it (browser controls, menus). Images
    that show no text are left out, and so are positions without a screenshot (they matter only with one, or for
    an element that shows no text)."""
    content = obs.content if obs.content is not None else len(obs.elements)
    inside, around = obs.elements[:content], obs.elements[content:]
    named = {e.label.strip().lower() for e in inside if e.interactive and e.label}
    chosen, controls, texts = [], 0, 0
    for e in inside:
        shows = bool(e.label or e.value)
        if e.role == "AXImage" and not shows:
            continue
        if not e.interactive and (e.label or e.value).strip().lower() in named:
            continue  # a field's own caption, already in the field's label
        if e.interactive and e.role not in STEP_LESS_ROLES:
            if controls < max_controls:
                chosen.append((e, 70))
                controls += 1
        elif texts < max_text:
            chosen.append((e, text_chars))
            texts += 1
    chosen += [(e, 40) for e in around[:max_other] if e.label or e.value]
    return [e.line(obs.geometry, coords=with_image or not (e.label or e.value), clip=clip) for e, clip in chosen]


def reactive_profile(profile, max_tokens: int):
    """The reactive brain's profile with its output capped (a rambling reply costs seconds), unless it thinks
    first: thinking tokens count against the same cap."""
    from dataclasses import replace

    if not max_tokens or profile.think:
        return profile
    return replace(profile, max_tokens=min(profile.max_tokens, max_tokens))


def lines(chunks: Iterable[str], cut: Callable[[], bool] | None = None,
          on_cut: Callable[[str], None] | None = None) -> Iterator[str]:
    """Reassemble streamed text chunks into complete lines, yielding each as soon as its newline arrives. The text
    after the last newline is yielded when the stream ends, unless `cut()` says the reply stopped at its output cap:
    then that line is unfinished (a number cut short is still a number) and goes to `on_cut` instead."""
    buf = ""
    for chunk in chunks:
        buf += chunk
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            if line.strip():
                yield line.strip()
    if buf.strip():
        if cut is not None and cut():
            if on_cut is not None:
                on_cut(buf.strip())
            return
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
        return Check(str(data["check"]).strip(), data.get("complete") is True,
                     " ".join(str(data.get("next") or "").split())[:200])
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
    if isinstance(data, dict) and data.get("action") == "find" and str(data.get("text") or "").strip():
        return Find(" ".join(str(data["text"]).split())[:80])
    if isinstance(data, dict) and data.get("action") == "automate":
        return Automate(" ".join(str(data.get("goal") or "").split()), asked=True)
    try:
        return parse_action(line)
    except ActionParseError as e:
        kind = data.get("action") if isinstance(data, dict) else None
        known = KINDS | SKILL_KINDS | {"say", "skill", "automate", "watch", "look", "find"}
        if isinstance(kind, str) and kind.strip() and kind.strip().lower() not in known:
            return Unknown(kind.strip()[:40])
        if isinstance(kind, str) and kind.strip().lower() in KINDS:
            return Invalid(kind.strip().lower(), str(e))
        return None
