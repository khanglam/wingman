"""What the slow models are asked, and how their answers are read.

The reactive brain decides one step at a time while you watch. The models here run off that path: the coder
writes and repairs routines (routines.py), the deliberate model turns a run that worked into a reusable skill
and phrases lessons. They are often mid-size local models, so every prompt is short, explicit and ends with
the exact reply format; every parser accepts the usual sloppiness (fences, <think> blocks, prose around JSON).
"""

from __future__ import annotations

import inspect
import json
import re
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable, NamedTuple

from wingman.actions import ActionParseError, _extract_json
from wingman.models import leaves_mac
from wingman.routines import API_DOC, extract_code
from wingman.skills import slugify, snake
from wingman.world import Halt

ROUTINE_RULES = """Rules:
- Define def run(w): and put everything in it (helper functions are fine). Keep it short: under 80 lines.
- Read what elements show from el.text only. An element that shows nothing has el.text == "".
- Only test for texts that are on the screen now or that the request tells you. Never guess the wording of a
  message you have not seen. If you do not know what a later message will say, detect the state from the
  elements instead (e.g. no squares with text "" left, three equal marks in a line).
- A text on screen before you start may describe the idle state ("Press Start to begin"): never use it as the
  sign that something is running. After your first action, read the screen again and base the loop on that.
- Your program may start when the task is already under way or already finished: look at the screen first and
  carry on from what it shows; a missing start button is not a reason to give up if the thing is running.
- If the screen already shows a finished round or result when you start, that is from earlier: start a new one
  before you act.
- Re-read the screen (w.find / w.look / w.has_text) after EVERY action. Never assume an action worked.
- Decide every move from what the screen shows now. Element ids change between reads: find elements by role,
  text or position each time.
- Loop until the goal is visibly reached. Call w.done("...") only when the screen shows it, saying what it shows.
- Where someone else acts (an opponent, a page loading), call w.wait_change() or w.wait(0.5), then read again.
- When the screen has no element for what you need (a canvas, a game), read it with w.window() and w.pixels(),
  and act with keys (w.key, w.key_down / w.key_up). Keep such a loop lean: elements found once before it, pixels
  every round, the end text checked about once a second.
- Use w.note("...") to write down what you see at important points; it helps if the program has to be fixed.
- If the screen shows something unexpected, or nothing changes after a few tries, call w.fail("why").
  Never loop forever.
- Do the request and nothing more. Never type text the user did not give.
- Reply with ONE ```python block and nothing else."""

ROUTINE_EXAMPLE = '''Example for a different task ("click Next until the wizard says Finished"):
```python
def run(w):
    for _ in range(50):
        if w.has_text("Finished"):
            w.done("the wizard says Finished")
        buttons = w.find(role="Button", text="Next")
        if not buttons:
            w.fail("no Next button and no Finished text")
        w.click(buttons[0])
        w.wait_change()
    w.fail("still not Finished after 50 clicks")
```'''

WRITE_SYSTEM = f"""You write a small Python program that operates a Mac app. It runs on its own at machine speed
with no one watching, so it must read the screen itself and decide each move from what it sees.

The program gets `w`, the screen. Use only this API:

{API_DOC}

{ROUTINE_RULES}

{ROUTINE_EXAMPLE}"""

REPAIR_SYSTEM = WRITE_SYSTEM + """

You are fixing a program that did not reach the goal. Find the cause in the facts given: the problem, the texts
it looked for that never appeared, what it did, its notes and the screen. Change what caused the failure (do not
return the same program) and reply with the whole corrected program."""

IMPROVE_SYSTEM = WRITE_SYSTEM + """

You are improving a program that works: it reaches the goal and reports its score with w.score() (higher is
better). Make it score higher. Change ONE thing (how fast the loop runs, a timing, where it aims, when it reacts)
so its effect can be measured, and keep the rest as it is. Each run starts where the last one ended: if the screen
shows a finished game ("Play again", "Game over"), the program itself must press the button that starts a new
game. Keep calling w.score() once, before w.done(), with the number the screen shows.
Reply with one line "CHANGE: what you changed and why", then the whole program in one ```python block."""

SCORE_SYSTEM = """You read the score of a finished run off the screen. You get the request and the screen now.
Reply with one JSON object and nothing else: {"score": 12, "label": "catches"}, with the number exactly as the
screen shows it. If the screen shows no score, reply {"score": null}."""

GENERALIZE_SYSTEM = """You turn a recorded computer task into a reusable skill, or decide it is not reusable.
Reply with one JSON object and nothing else:
{"reusable": true, "name": "make_note", "description": "Create a note in Notes with a title", "params": {"title": "groceries"}}

- "reusable": false when the steps only worked because of what happened to be on screen: a game, a specific
  search result, a list position that changes, a one-off. true when replaying the same steps, with new values
  for the params, would do the same job again.
- "name": a short snake_case verb phrase.
- "description": one line, what the skill does.
- "params": the parts of the request a user would change next time, each with the exact value used in the
  steps (it must appear word for word in a step). {} if there are none."""

NAME_SYSTEM = """You name a saved automation so a user recognises it in a list.
Reply with one JSON object and nothing else:
{"name": "play_tictactoe_until_win", "description": "Plays tic-tac-toe as X and starts new games until it wins"}
- "name": a short snake_case verb phrase (2 to 5 words) saying what it does, not where (no app or window names).
- "description": one line, what it does."""

PHRASE_SYSTEM = """You turn facts observed in a finished computer-use run into short notes for the next run on the
same site or app. Reply with one JSON object and nothing else:
{"lessons": [{"fact": 1, "text": "On example.com, the 'AI Level' popup sets the difficulty"}]}
- One note per fact. Leave a fact out only if it would teach nothing next time. A text that shows success is worth
  a note: it tells the next run when it is done.
- Each note: one sentence under 25 words, starting with the fact's "On <site>," or "In <app>,". Copy every quoted
  label and text exactly, in single quotes. You may say what a control is for if the goal makes it plain.
- Only what the fact shows. No general advice (verify, confirm, make sure, take a screenshot, retry), nothing about
  scripts, routines or code."""

TOLD_SYSTEM = """An assistant is operating a Mac app for a user, and the user just said something to it. Decide whether
it teaches how to do things here: a correction or a tip that would still hold next time ("no, don't click that",
"use the search box instead", "that's wrong, the button is at the bottom", "wait for it to turn green first").
Or does it only steer this task: a new request, a redirect, stop, thanks, yes, or a value for this one task ("ok now
open Notes", "stop", "make it 5 instead", "try again", "good")?
Reply with one JSON object and nothing else:
{"teaches": true, "lesson": "On example.com, wait for the box to turn green before clicking"}  or  {"teaches": false}
- "lesson": what the user meant, as a rule for next time, one sentence starting with the given "On <site>," or
  "In <app>,". Use the assistant's last actions to say what "that" or "it" refers to. Keep the user's meaning and
  add nothing: no reason, consequence or "since ..." the user did not say."""

SHOWN_SYSTEM = """A user just showed an assistant how to do something on their Mac by doing it themselves while the
assistant watched. You get where it happened, the task the assistant was on (if any), what the assistant had tried
before (its own actions, only context: never tell them as the user's), and the user's steps as recorded, each with
what changed after it. What they typed is not recorded, only what kind of thing it was ("typed an email address into
'Email'"); an address they typed is recorded as host and path. Reply with one JSON object and nothing else:
{"readback": "You pressed 'cmd+L', typed 'example.com/login' and pressed 'Return'. Next time I'll go to that address directly.", "lessons": ["In Safari, to open the login page, press 'cmd+L', type 'example.com/login' and press 'Return'"], "task": "open the example.com login page"}
- "readback": what you understood, said to the user in one or two short sentences: first what they did, in order,
  then what you will do next time. Name what they clicked, typed and pressed exactly as recorded, in single quotes;
  for typing recorded only as a kind of thing, say that kind ("an email address"), never guess the words.
- "lessons": one to three rules for next time, each one sentence under 25 words starting with the given "On <site>,"
  or "In <app>,". Copy every label, address and key exactly as recorded, in single quotes; for other typing name
  only the kind of thing and the field. Only what the steps show; no general advice (verify, confirm, make sure, retry), nothing about scripts or code.
- "task": what the steps get done, as a short request a user would type (imperative, under 10 words)."""

SHOWN_REPLY_SYSTEM = """An assistant just watched a user show it how to do something on their Mac and said back what it
understood. Then the user said something. Decide whether it is about that demonstration or the read-back (a
correction or a tip on how it is done: "no, I used the search box", "you also have to press Enter", "not that one,
the second Next button"), or something else: a new request, a question, thanks ("actually, open my calendar", "now
check my email", "great").
Reply with one JSON object and nothing else:
{"about_it": true, "lesson": "On example.com, use the search box instead of the address bar"}  or  {"about_it": false}
- "lesson": what the user meant, as a rule for next time, one sentence starting with the given "On <site>," or
  "In <app>,". Use the steps to say what "that" or "it" refers to. Keep the user's meaning and add nothing."""

SAME_POINT_SYSTEM = """A user gave an assistant two instructions about the same app, the second later. Is the second about
the same point as the first, so that it replaces it (even if it says the opposite)? Reply with one word: yes or no."""

SAME_SYSTEM = """Do these two notes about an app say the same thing (one could replace the other)? Reply with one word:
yes or no."""


RETHINK_SYSTEM = """An assistant operating a Mac app for a user is stuck: it keeps trying without getting closer to
what the user asked. Look at the request, the screen and what it tried, and say what is going wrong and what to
try instead. 1 to 3 short plain sentences, concrete (name the element, the key, or the order of steps). Reply
with the advice only: plain text, no JSON, no lists."""


VERIFY_SYSTEM = """You check whether an assistant operating a Mac really finished what the user asked. You get the
request, the screen now (one element per line, literal: value="" means the field is EMPTY, checkboxes say checked
or unchecked), what the assistant did, and what it claims.
Require evidence ON THE SCREEN for every part of the request: each field's value, a confirmation message after a
submit or send, the final state of a game. A claim, an action that was tried, or a plan is not evidence. If any
part has no on-screen evidence, answer false. If the request is to do something by pressing keys, clicking or
typing and WHAT THE PROGRAM DID shows none of that, answer false.
Reply with one JSON object and nothing else:
{"complete": false, "evidence": "the on-screen fact that shows it is done", "missing": "what is still not done"}"""

REVIEW_SYSTEM = """A program is operating a Mac app on its own to do what the user asked. It has been running for a
while. From what it has done and the screen now, judge: is it getting closer to what was asked? Playing on and
losing, or repeating the same thing with no result, is not getting closer. Reply with one JSON object and nothing
else: {"progressing": true, "why": "one short reason"}"""

TRIAGE_SYSTEM = """Classify a computer task. You get the task and, when known, the window it starts in.
Reply with one JSON object: {"kind": "steps", "reason": "...", "ready": true, "setup": ""}
"kind":
"steps": the default. Look at the screen, act, look again: forms, pages, messages, settings, turn-based games
(tic-tac-toe, chess, even "until you win"), and repeating something over a list.
"routine": rare. Only when the screen must be answered within a second or two, faster than looking allows (a
reaction test, an arcade game, anything timed), or the user asks for a script or automation in so many words.
"watch": the user asks to be told, or to have something done, when something happens later ("tell me when the
download finishes", "when a new email arrives, open it"). Doing something now is never "watch".
"answer": the user only asks to be told something, about what is on screen or otherwise ("what does this error
say?", "how many unread messages are there?"); nothing is to be done.
"ready" (for "routine"): true only if WINDOW NOW already shows the thing the routine acts on (the game, the test,
the list); false if it shows something else.
"setup": when not ready, one short goal that gets that thing on screen, ready to use, without touching what is
open now: in a browser, in a new tab (e.g. "open an online typing test in a new browser tab"). "" when ready.
"ongoing": true only when the task has no finish line: it goes on until the user stops it, or for a stretch of time
("grind until I stop you", "farm gold for 30 minutes", "keep doing this and get better at it"); false when it ends
once something is done or reached ("win one game", "fill in the form", "until you score under 200 ms"). "minutes": the time limit the user gave, else 0."""
TRIAGE_KINDS = ("steps", "routine", "watch", "answer")
TRIAGE_SCREEN = "WINDOW NOW"
TRIAGE_PREVIOUS = ("PREVIOUS REQUEST (asked before this task): {previous}\n"
                   'Also give "goal": the task restated so it stands alone; if it refers to the previous request '
                   '("try again", "do that again"), state that request in full. Otherwise the task as written.')


GOAL_CHARS = 400

# What makes a triage call worth its seconds: stepping is the default, so the call is made only when the request
# hints at one of the other outcomes. A false hint costs one call (the old behaviour); a missed one is caught by the
# step brain, which can still ask for a routine, a watcher or answer, and those lines are triaged then.
TRIAGE_HINTS = (
    ("a timed task or a program", re.compile(
        r"\b(scripts?|automat\w*|programs?|macros?|reaction|react|reflex\w*|timed|timer|countdown|arcade|whack\w*|"
        r"catch\w*|dodge|falling|as (?:fast|quickly) as|faster than|per second|within (?:a|one) second|"
        r"every \d+\s*(?:s|secs?|seconds?|minutes?|ms)|milli ?seconds?|\d+\s*ms)\b", re.IGNORECASE)),
    # A gate, not the decision: the triage call decides whether the task has no finish ("ongoing"). These are the
    # shapes such requests take (a stretch of time, "until I stop you", "keep ...ing", "get better at"); a request
    # without one is stepped with no call, as before.
    ("something that goes on", re.compile(
        r"\buntil (?:i|you'?re|you are|we|someone) (?:stop|say|tell|come back)|"
        r"\bfor (?:the next )?(?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|eight|ten|half an?|a couple of) ?"
        r"(?:hours?|hrs?|h|minutes?|mins?)\b|\bkeep (?:on |going|it up|\w+ing)\b|\bget(?:ting)? better\b|"
        r"\b(?:forever|indefinitely|endlessly|non-?stop|all (?:day|night|evening)|as long as you can)\b|"
        r"\b(?:grind\w*|farm(?:ing)?|level(?:ling|ing)? up)\b|\bwork out the best\b|\bimprove\b",
        re.IGNORECASE)),
    ("something to watch for", re.compile(
        r"\b(?:tell|let) me (?:know|when|once|if)\b|\b(?:notify|alert|remind|ping) me\b|\bwhenever\b|"
        r"\bkeep an eye\b|\bwatch (?:for|out)\b|\bmonitor\b|\bwhen(?:ever)? (?:a|an|the|it|my|new)\b.*"
        r"\b(?:arrives?|finish(?:es|ed)?|completes?|done|changes?|appears?|turns?|goes|comes?|is (?:green|red|ready|back))\b",
        re.IGNORECASE)),
)
WH = r"(?:what|which|who|whom|whose|where|when|why|how)"
# Asks to be told something: a question, or finding something out ("check what time my flight is", "see if it passed").
ASKS = re.compile(rf"^(?:{WH}|is|are|was|were|does|do|did|tell me|find out|"
                  rf"(?:check|see|find|look up|figure out|work out)\s+(?:{WH}|whether|if))\b", re.IGNORECASE)
POLITE_START = re.compile(r"^(?:(?:please|hey|ok|okay|so|now)[,\s]+|(?:can|could|would|will) you\s+)+", re.IGNORECASE)
REFERS_BACK = re.compile(r"\b(again|retry|redo|same|that|it|this|those|them|previous|last time|earlier|continue|"
                         r"keep going|one more|another|instead)\b", re.IGNORECASE)


def asks_question(request: str) -> bool:
    """The request asks to be told something ("what is ...", "can you tell me ..."). A polite request ("can you try
    X?", "could you open Y?", "please ... ?") asks for something to be done, question mark or not."""
    return bool(ASKS.match(POLITE_START.sub("", " ".join(request.split()))))


def triage_hint(request: str, previous: str = "") -> str:
    """Why this request needs the triage call (a short phrase), or "" when it reads as steps: no hint of a timed
    task, a watch, a question, or (with a previous request) a follow-up that triage must restate."""
    for why, rx in TRIAGE_HINTS:
        if rx.search(request):
            return why
    plain = POLITE_START.sub("", " ".join(request.split()))
    if asks_question(plain):
        return "a question"
    if previous and (REFERS_BACK.search(plain) or len(plain.split()) <= 4):
        return "a follow-up to the previous request"
    return ""


class Triage(NamedTuple):
    """Triage's verdict on a request. ready/setup matter for a routine: whether what it acts on is on screen now,
    and if not, the goal that puts it there first. ongoing: the task has no finish (live/ongoing.py); minutes: its
    time limit, 0 for none."""

    kind: str
    reason: str
    ready: bool = True
    setup: str = ""
    goal: str = ""  # the request restated to stand alone, when it followed an earlier one ("" = as written)
    ongoing: bool = False
    minutes: float = 0.0


class AuthorError(RuntimeError):
    """A slow model's reply could not be used."""


SCREEN_HEADER = 'SCREEN NOW (one element per line: [id] role text="..." x=.. y=..; text="" = shows no text):'


def screen_block(app: str, screen_text: str) -> str:
    return f"APP: {app or 'unknown'}\n{SCREEN_HEADER}\n{screen_text}"


CHANGING = re.compile(r"\d|press .{1,30} to (begin|start)|\b(ready|loading|waiting|start|score|level|time|left)\b",
                      re.IGNORECASE)


def changing_texts(screen_text: str, limit: int = 8) -> list[str]:
    """Texts on the screen that will probably change once things start: numbers, timers, scores, "Press ... to
    begin". A program must not wait for them to stay as they are."""
    texts = re.findall(r'(?:text|label|value)="([^"]+)"', screen_text)
    out = [t for t in dict.fromkeys(texts) if CHANGING.search(t) and len(t) > 2]
    return out[:limit]


LASTS = re.compile(r"\b(game|play|playing|until|timer|countdown|keep|as many|as long as|rounds?|levels?)\b",
                   re.IGNORECASE)
START_NAMES = ("Start", "Play again", "Restart", "New game")  # what a start button may read before and after a round
RUNS_A_WHILE = ("THIS RUNS FOR A WHILE: stay in your loop until the screen shows it has ended (a final score, a "
                "finished state), never earlier. A start button may be named differently before and after a round: "
                "try the names in order and use the first that exists:\n"
                f"    buttons = [b for n in {START_NAMES!r} for b in w.find(role=\"Button\", text=n)]")


FACTS_CHARS = 800  # what a fresh write is told of the last run's facts


def runs_a_while(request: str) -> bool:
    """The request describes something that goes on for a while: a game, a timer, "until ..."."""
    return bool(LASTS.search(request))


def suggested_texts(request: str) -> list[str]:
    """Texts the prompt for this request offers the coder as possibilities: the pre-run checks must not hold them
    against the program, as they do not hold the request's own texts against it."""
    return list(START_NAMES) if runs_a_while(request) else []


def write_routine_prompt(request: str, screen_text: str, app: str, tried: list[str], lessons: list[str],
                         note: str = "", observed: str = "", facts: str = "") -> str:
    """observed: what trying the first actions showed (scout.py); facts: what the last program's run found, for a
    fresh write after failures."""
    parts = [f"REQUEST: {request}", screen_block(app, screen_text)]
    if observed:
        parts.append(observed)
    changing = changing_texts(screen_text)
    if changing:
        parts.append("THESE TEXTS WILL PROBABLY CHANGE once you start (do not rely on them staying):\n"
                     + "\n".join(f'- "{t}"' for t in changing))
    if lessons:
        parts.append("LESSONS FROM EARLIER:\n" + "\n".join(f"- {l}" for l in lessons))
    if tried:
        parts.append("ALREADY TRIED, step by step (it did not finish the request):\n" + "\n".join(tried[-15:]))
    if note:
        parts.append(f"ABOUT YOUR LAST REPLY: {note}")
    if facts:
        parts.append(f"WHAT THE LAST PROGRAM'S RUN FOUND:\n{facts[:FACTS_CHARS]}")
    if runs_a_while(request):
        parts.append(RUNS_A_WHILE)
    parts.append("Write the program.")
    return "\n\n".join(parts)


def repair_routine_prompt(request: str, code: str, problem: str, trace: list[str], screen_text: str,
                          app: str = "", notes: list[str] | None = None, grounding: str = "",
                          under_way: str = "", observed: str = "") -> str:
    numbered = "\n".join(f"{i:>3}| {line}" for i, line in enumerate(code.rstrip("\n").split("\n"), start=1))
    parts = [f"REQUEST: {request}", f"YOUR PROGRAM:\n{numbered}", f"PROBLEM: {problem}"]
    if under_way:
        parts.append(under_way)
    if grounding:
        parts.append(grounding)
    if observed:
        parts.append(observed)
    steps = [t for t in trace if not t.startswith("note: ")]
    if steps:
        parts.append("WHAT IT DID (last steps):\n" + "\n".join(steps[-20:]))
    if notes:
        parts.append("ITS NOTES (last):\n" + "\n".join(f"- {n[:200]}" for n in notes[-10:]))
    parts.append(screen_block(app, screen_text))
    if runs_a_while(request):
        parts.append(RUNS_A_WHILE)
    parts.append("Reply with the whole corrected program.")
    return "\n\n".join(parts)


def _code_from(reply: str) -> str:
    code = extract_code(reply)
    if "def run" not in code:
        raise AuthorError("the reply contained no `def run(w):` program")
    return code


class Interrupted(Halt):
    """A model call ended early because the session was told to stop (Esc Esc, the stop button, a new instruction,
    a timeout). A Halt, so it unwinds the task like any stop."""


def _takes_cancel(stream) -> bool:
    try:
        return "cancel" in inspect.signature(stream).parameters
    except (TypeError, ValueError):
        return False


class Overrun(AuthorError):
    """A coder call was aborted before its first line of code: it thought too long, or took too long."""


CODE_STARTED = re.compile(r"```|^\s*def run\(", re.MULTILINE)


@dataclass(frozen=True)
class CodeLimits:
    """Bounds on a coder call before its first line of code (0 = none). think_tokens counts the thinking the client
    reports while it streams (usage.thinking_tokens, live); a client that reports none is bounded by time only."""

    think_tokens: int = 0
    first_code_seconds: float = 0.0
    clock: Callable[[], float] = time.monotonic

    @property
    def active(self) -> bool:
        return self.think_tokens > 0 or self.first_code_seconds > 0


class Interruptible:
    """A model client whose calls end within a tenth of a second of a stop, whatever the model is doing. The call
    runs on a thread of its own; the caller waits in slices and leaves as soon as `stopped()` says so. A client
    that streams with a cancel event is called that way, so the connection is closed and a local server stops
    generating; any other client is left to finish on its own thread, unwaited for. `begin()` returns the
    stop test for one call (it may capture state at the start of the call). With `limits`, a call that has not
    started its code within them is cancelled the same way and raises Overrun."""

    POLL = 0.05

    def __init__(self, client, begin: Callable[[], Callable[[], bool]], limits: CodeLimits | None = None):
        self.inner = client
        self._begin = begin
        self.limits = limits

    def _over(self, limits: CodeLimits, started: float, before, text: str) -> str:
        """Why the call is over its limits before any code ("" if it is not)."""
        if CODE_STARTED.search(text):
            return ""
        usage = getattr(self.inner, "last_usage", None)
        thought = getattr(usage, "thinking_tokens", None) if usage is not before else None
        if limits.think_tokens and thought is not None and thought >= limits.think_tokens:
            return f"it thought for {thought} tokens without starting the program"
        waited = limits.clock() - started
        if limits.first_code_seconds and waited >= limits.first_code_seconds:
            return f"no line of code after {waited:.0f} s"
        return ""

    def __getattr__(self, name):  # profile, last_usage, ...: the client's
        return getattr(self.inner, name)

    def complete(self, system: str, text: str, image_jpeg: bytes | None = None, *, stable: str = "",
                 temperature: float | None = None) -> str:
        stopped = self._begin()
        if stopped():
            raise Interrupted("stopped before the model was asked")
        kwargs = {"temperature": temperature} if temperature is not None and _takes_temperature(
            self.inner.complete) else {}
        cancel, done, box = threading.Event(), threading.Event(), {}
        streams = hasattr(self.inner, "stream") and _takes_cancel(self.inner.stream)
        limits = self.limits if self.limits is not None and self.limits.active else None
        chunks: list[str] = []
        started, before = (limits.clock(), getattr(self.inner, "last_usage", None)) if limits else (0.0, None)

        def call() -> None:
            try:
                if streams:
                    for chunk in self.inner.stream(system, text, image_jpeg, cancel=cancel, stable=stable, **kwargs):
                        chunks.append(chunk)
                    box["reply"] = "".join(chunks)
                else:
                    box["reply"] = self.inner.complete(system, text, image_jpeg, **kwargs)
            except BaseException as e:  # noqa: BLE001 - handed to the caller
                box["error"] = e
            finally:
                done.set()

        threading.Thread(target=call, name="wingman-model-call", daemon=True).start()
        while not done.wait(self.POLL):
            if stopped():
                cancel.set()
                raise Interrupted("stopped while the model was answering")
            if limits is not None:
                why = self._over(limits, started, before, "".join(chunks))
                if why:
                    cancel.set()
                    raise Overrun(why)
                if CODE_STARTED.search("".join(chunks)):
                    limits = None  # the code has started: only a stop ends it now
        if "error" in box:
            raise box["error"]
        return box["reply"]


def _takes_temperature(complete) -> bool:
    try:
        params = inspect.signature(complete).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "temperature" or p.kind is p.VAR_KEYWORD for p in params)


def complete(client, system: str, text: str, temperature: float | None = None) -> str:
    """client.complete, at another temperature than the profile's when asked and the client takes one."""
    if temperature is not None and _takes_temperature(client.complete):
        return client.complete(system, text, temperature=temperature)
    return client.complete(system, text)


def write_routine(client, request: str, screen_text: str, app: str = "", tried: list[str] | None = None,
                  lessons: list[str] | None = None, note: str = "", temperature: float | None = None,
                  observed: str = "", facts: str = "") -> str:
    """note: what was wrong with the last reply, when there was no program to repair (it was cut off)."""
    reply = complete(client, WRITE_SYSTEM, write_routine_prompt(request, screen_text, app, tried or [], lessons or [],
                                                                note, observed, facts), temperature)
    return _code_from(reply)


def repair_routine(client, request: str, code: str, problem: str, trace: list[str], screen_text: str,
                   app: str = "", notes: list[str] | None = None, grounding: str = "",
                   temperature: float | None = None, under_way: str = "", observed: str = "") -> str:
    prompt = repair_routine_prompt(request, code, problem, trace, screen_text, app, notes, grounding, under_way,
                                   observed)
    reply = complete(client, REPAIR_SYSTEM, prompt, temperature)
    return _code_from(reply)


def improve_routine_prompt(request: str, code: str, scores: list[str], last_run: str, facts: str,
                           trace: list[str], notes: list[str], screen_text: str, app: str = "",
                           tried: list[str] | None = None) -> str:
    numbered = "\n".join(f"{i:>3}| {line}" for i, line in enumerate(code.rstrip("\n").split("\n"), start=1))
    parts = [f"REQUEST: {request}", f"YOUR PROGRAM:\n{numbered}",
             "ITS SCORES (oldest first):\n" + ("\n".join(scores) or "(none reported yet: call w.score())"),
             f"ITS LAST RUN: {last_run}"]
    if facts:
        parts.append(facts)
    if tried:
        parts.append("CHANGES ALREADY TRIED THAT DID NOT SCORE HIGHER:\n" + "\n".join(f"- {t}" for t in tried[-6:]))
    steps = [t for t in trace if not t.startswith("note: ")]
    if steps:
        parts.append("WHAT IT DID (last steps):\n" + "\n".join(steps[-15:]))
    if notes:
        parts.append("ITS NOTES (last):\n" + "\n".join(f"- {n[:200]}" for n in notes[-10:]))
    parts.append(screen_block(app, screen_text))
    parts.append('Change one thing and say what: reply with "CHANGE: ..." and the whole improved program.')
    return "\n\n".join(parts)


def improve_routine(client, request: str, code: str, scores: list[str], last_run: str, facts: str,
                    trace: list[str], notes: list[str], screen_text: str, app: str = "",
                    tried: list[str] | None = None) -> tuple[str, str]:
    """(program, what it changed) for a working routine that should score higher."""
    reply = client.complete(IMPROVE_SYSTEM, improve_routine_prompt(request, code, scores, last_run, facts, trace,
                                                                   notes, screen_text, app, tried))
    text = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    said = re.search(r"^\W*CHANGE\W*:\s*(.+)$", text, flags=re.MULTILINE | re.IGNORECASE)
    change = " ".join(said.group(1).split())[:200] if said else "(it did not say what it changed)"
    return _code_from(text), change


def read_score(client, request: str, screen_text: str, app: str = "") -> tuple[float, str] | None:
    """(value, label) of the score the screen shows, or None. A number that is not on the screen is refused: the
    model may only read one, never supply one."""
    reply = client.complete(SCORE_SYSTEM, f"REQUEST: {request}\n\n{screen_block(app, screen_text)}")
    data = _loose_json(re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL))
    value = data.get("score")
    if isinstance(value, str):
        value = value.strip().replace(",", "")
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    shown = {float(n.replace(",", "")) for n in re.findall(r"-?\d[\d,]*(?:\.\d+)?", screen_text)}
    if value not in shown:
        return None
    label = " ".join(str(data.get("label") or "score").split())[:40]
    return value, label


def _loose_json(reply: str) -> dict:
    try:
        data = _extract_json(reply)
    except ActionParseError:
        return {}
    return data if isinstance(data, dict) else {}


def _truthy(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1")
    return value is True or value == 1


def describe_step(step: dict) -> str:
    a = step["action"]
    what = {k: v for k, v in a.items() if k not in ("kind", "risky")}
    target = step.get("target")
    on = f' on {target["role"].removeprefix("AX")} "{target["label"]}"' if target else ""
    return f"{a['kind']} {json.dumps(what) if what else ''}{on}".replace("  ", " ").strip()


def generalize(client, request: str, app: str, steps: list[dict]) -> dict:
    """{"reusable", "name", "description", "params"} for a recorded run. Anything unclear reads as not reusable;
    parameters whose value does not appear in a step are dropped."""
    listing = "\n".join(f"{i}. {describe_step(s)}" for i, s in enumerate(steps, start=1))
    reply = client.complete(GENERALIZE_SYSTEM, f"REQUEST: {request}\nAPP: {app or 'unknown'}\nSTEPS:\n{listing}")
    data = _loose_json(reply)
    if not data:
        m = re.search(r'"?reusable"?\s*[:=]\s*"?(true|false)', reply, flags=re.IGNORECASE)
        data = {"reusable": bool(m and m.group(1).lower() == "true")}
    texts = [str(s["action"].get(k, "")) for s in steps for k in ("text", "url", "app")]
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    params = {slugify(str(k)): str(v) for k, v in params.items()
              if str(v).strip() and any(str(v) in t for t in texts)}
    name = slugify(str(data.get("name") or request))
    description = " ".join(str(data.get("description") or request).split())[:200]
    return {"reusable": _truthy(data.get("reusable")), "name": name, "description": description, "params": params}


def rethink(client, request: str, screen_text: str, history: list[str], check: str = "", app: str = "",
            failures: str = "", api: str = "") -> str:
    """Short advice for a stuck task: what is going wrong and what to try instead (at most 3 sentences, plain).
    api: the routine API, when the advice is for the next program (it may name only what the API has)."""
    parts = [f"REQUEST: {request}"]
    if api:
        parts.append("THE NEXT TRY IS A PROGRAM. Advise how to change it, using only this API (elements have no "
                     f"methods; act through w):\n{api}")
    if check:
        parts.append(f"ITS OWN LAST LOOK AT THE SCREEN: {check}")
    if failures:
        parts.append(f"WHY ITS PROGRAMS FAILED: {failures}")
    parts.append("WHAT IT TRIED (oldest first):\n" + ("\n".join(history[-20:]) or "(nothing yet)"))
    parts.append(screen_block(app, screen_text))
    reply = client.complete(RETHINK_SYSTEM, "\n\n".join(parts))
    text = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    text = re.sub(r"```\w*|```", "", text)
    if text.strip().startswith(("{", "[")):  # asked for plain text, got JSON: its advice, or its longest sentence
        try:
            text = prose_in(json.loads(text.strip()))
        except ValueError:
            pass
    text = " ".join(text.split()).strip().strip('"')
    text = re.sub(r"^(advice|answer)\s*:\s*", "", text, flags=re.IGNORECASE)
    sentences = re.split(r"(?<=[.!?])\s+", text)
    text = " ".join(sentences[:3])[:500]
    return text if plausible(text) else ""


NOTHING_DONE_YET = ("NOTHING HAS BEEN DONE YET IN THIS TASK: the screen may show the result of an earlier run")


def verify_completion(client, request: str, screen_text: str, history: list[str], claim: str = "",
                      app: str = "", activity: str = "", nothing_done: bool = False) -> dict:
    """{"complete", "evidence", "missing"}. Only an explicit true counts as complete. activity: what a program
    did, counted by Wingman ("the program pressed 0 keys, clicked 1 times ...")."""
    parts = [f"REQUEST: {request}", f"THE ASSISTANT CLAIMS: {claim or 'it is done'}"]
    if activity:
        parts.append(f"WHAT THE PROGRAM DID: {activity}")
    if nothing_done:
        parts.append(NOTHING_DONE_YET)
    parts += ["WHAT IT DID (oldest first):\n" + ("\n".join(history[-25:]) or "(nothing)"),
              screen_block(app, screen_text)]
    reply = client.complete(VERIFY_SYSTEM, "\n\n".join(parts))
    data = _loose_json(re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL))
    complete = data.get("complete") is True or (isinstance(data.get("complete"), str)
                                                 and data["complete"].strip().lower() == "true")
    evidence = " ".join(str(data.get("evidence") or "").split())[:1000]  # timeline.plain shortens it
    missing = " ".join(str(data.get("missing") or "").split())[:300]
    missing = missing if plausible(missing) else ""
    if not complete and not missing:
        missing = "no on-screen evidence that the request is complete"
    return {"complete": complete, "evidence": evidence, "missing": "" if complete else missing}


def review_progress(client, request: str, elapsed: float, notes: list[str], activity: str, facts: str,
                    screen_text: str, app: str = "") -> dict | None:
    """{"progressing": bool, "why": str}, or None when the reply says nothing usable (the routine carries on)."""
    parts = [f"REQUEST: {request}", f"RUNNING FOR: {elapsed:.0f} s", f"WHAT THE PROGRAM DID: {activity}"]
    if notes:
        parts.append("ITS NOTES (last):\n" + "\n".join(f"- {n[:160]}" for n in notes[-6:]))
    if facts:
        parts.append(facts)
    parts.append(screen_block(app, screen_text))
    data = _loose_json(re.sub(r"<think>.*?</think>", "", client.complete(REVIEW_SYSTEM, "\n\n".join(parts)),
                              flags=re.DOTALL))
    value = data.get("progressing")
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        value = value.strip().lower() == "true"
    if not isinstance(value, bool):
        return None
    why = " ".join(str(data.get("why") or "").split())[:200]
    return {"progressing": value, "why": why if plausible(why) else ""}


PROSE_KEYS = ("advice", "why", "text", "answer", "reason", "missing", "content", "message")


def plausible(text: str) -> bool:
    """Reads as words a person could act on: a few words, mostly letters and spaces, no long unbroken token (an id
    such as "msg_bdrk2t3x7d6..." taken from a reply is not advice)."""
    words = text.split()
    if len(words) < 3 or max(len(w) for w in words) > 30:
        return False
    return sum(c.isalpha() or c.isspace() for c in text) >= 0.7 * len(text)


def prose_in(data) -> str:
    """The text a JSON reply carries: under a key such as advice / why / text / answer first, else its longest
    plausible string."""
    if isinstance(data, dict):
        for key in PROSE_KEYS:
            value = data.get(key)
            if isinstance(value, str) and plausible(value):
                return value
    return max((t for t in _strings_in(data) if plausible(t)), key=len, default="")


def _strings_in(data) -> list[str]:
    if isinstance(data, str):
        return [data]
    if isinstance(data, dict):
        return [s for v in data.values() for s in _strings_in(v)]
    if isinstance(data, list):
        return [s for v in data for s in _strings_in(v)]
    return []


def triage(client, request: str, screen: str = "", previous: str = "") -> Triage:
    """kind ("steps" | "routine" | "watch" | "answer"), reason, and for a routine judged against `screen` (the window
    it starts in), whether what it acts on is there (ready) and the goal that gets it there (setup). Anything
    unclear is "steps"; only an explicit "ready": false makes a routine not ready, and only with a screen to judge.
    previous: the last request and how it ended; then "goal" is the task restated to stand alone (read only then: a
    standalone request is kept in the user's own words)."""
    text = f"TASK: {request}"
    if previous:
        text += "\n\n" + TRIAGE_PREVIOUS.format(previous=previous)
    text += f"\n\n{TRIAGE_SCREEN}:\n{screen}" if screen else ""
    reply = client.complete(TRIAGE_SYSTEM, text)
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    data = _loose_json(reply)
    kind = str(data.get("kind") or "").strip().lower()
    if kind not in TRIAGE_KINDS:
        words = re.findall(r"\b(steps|routine|watch|answer)\b", reply.lower())
        kind = words[0] if len(set(words)) == 1 else "steps"
    reason = " ".join(str(data.get("reason") or "").split())[:160]
    goal = " ".join(str(data.get("goal") or "").split())[:GOAL_CHARS] if previous else ""
    goal = "" if goal.lower() == " ".join(request.split()).lower() else goal
    ongoing = _truthy(data.get("ongoing")) and kind in ("steps", "routine")
    if ongoing and kind == "routine" and not TRIAGE_HINTS[0][1].search(request):
        # The model calls most long grinding tasks "routine" (measured: 9 of 12); stepping is the design for
        # anything that is not timed, so a task with no finish is stepped unless the request reads as timed.
        kind = "steps"
    try:
        minutes = max(0.0, float(data.get("minutes") or 0)) if ongoing else 0.0
    except (TypeError, ValueError):
        minutes = 0.0
    minutes = minutes or (minutes_in(request) if ongoing else 0.0)
    said = data.get("ready")
    not_ready = said is False or (isinstance(said, str) and said.strip().lower() == "false")
    if kind != "routine" or not screen or not not_ready:
        return Triage(kind, reason, goal=goal, ongoing=ongoing, minutes=minutes)
    return Triage(kind, reason, False, " ".join(str(data.get("setup") or "").split())[:200], goal, ongoing, minutes)


DURATION = re.compile(r"\bfor (?:the next )?(\d+(?:\.\d+)?|an?|one|two|three|four|five|six|eight|ten|half an?) ?"
                      r"(hours?|hrs?|h|minutes?|mins?)\b", re.IGNORECASE)
WORD_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "ten": 10,
                "half a": 0.5, "half an": 0.5}


def minutes_in(request: str) -> float:
    """The time limit a request states ("for two hours" -> 120), else 0."""
    m = DURATION.search(request or "")
    if not m:
        return 0.0
    raw = m.group(1).lower()
    n = WORD_NUMBERS.get(raw)
    n = float(raw) if n is None else n
    return n * (60 if m.group(2).lower().startswith("h") else 1)


# ---------------------------------------------------------------------------------------------- long tasks

TRACK_SYSTEM = """An assistant is starting a long task on a Mac and must tell whether it is getting better at it. Pick
the numbers on screen that measure progress toward the goal (XP, gold, score, a level, items done): at most 3, the
most direct first.
You get the goal, the window's elements (one per line), and maybe a screenshot.
Reply with one JSON object and nothing else:
{"goal_kind": "grind xp", "track": [{"name": "XP", "label": "XP", "better": "up", "box": null}]}
- "goal_kind": 2 or 3 words, what kind of goal this is.
- "label": the word printed next to the number, copied exactly.
- "box": null when the number is in the elements. When it is only drawn in the screenshot (a game, a picture):
  [x0, y0, x1, y1] in screenshot pixels, tight around the label and its number.
- No number on screen measures it: "track": []."""

CHECKPOINT_SYSTEM = """You keep the notebook and the strategy of an assistant that has been doing a long task on a Mac
for a while. The task has no finish: it should get better at it over time. You get the goal, the current strategy,
the numbers Wingman measured, what happened since the last checkpoint, the screen now and the notes for this place.
Reply with one JSON object and nothing else:
{"summary": "what happened since the last checkpoint, in one or two sentences",
 "notes": [{"text": "one fact about this place worth knowing next time", "tags": ["word"], "cites": ["exact words"]}],
 "confirm": ["id of a note this stretch showed true"],
 "retire": [{"id": "id of a note it showed wrong", "why": "what showed it"}],
 "strategy": "the new strategy in under 80 words, or empty to keep it",
 "now": "what it does now and why, one short sentence for the user"}
- A note states something observed. "cites": words or numbers copied exactly from WHAT HAPPENED or THE SCREEN that
  show it. No general advice (look, verify, retry), nothing about code. At most 3 notes.
- Change the strategy only when the numbers say so (the rate fell or stalled) or a note shows a better way. Make it
  concrete: where, what, in what order, when to do something else."""


@dataclass
class TrackPlan:
    goal_kind: str
    track: list  # [{"name", "label", "better", "box": [x0, y0, x1, y1] in screenshot pixels or None}]


def propose_tracking(client, goal: str, screen_text: str, app: str = "", image_jpeg: bytes | None = None,
                     asked: str = "") -> TrackPlan:
    """What to track for a long task, read off the screen. asked: what the user said to track, if anything."""
    parts = [f"GOAL: {goal}"]
    if asked:
        parts.append(f"THE USER ASKED TO TRACK: {asked}")
    parts.append(screen_block(app, screen_text))
    if image_jpeg is not None:
        parts.append("A SCREENSHOT OF THE WINDOW IS ATTACHED.")
    reply = client.complete(TRACK_SYSTEM, "\n\n".join(parts), image_jpeg) if image_jpeg is not None else \
        client.complete(TRACK_SYSTEM, "\n\n".join(parts))
    data = _loose_json(re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL))
    out = []
    for item in data.get("track") if isinstance(data.get("track"), list) else []:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        box = item.get("box")
        try:
            box = [float(v) for v in box] if isinstance(box, list) and len(box) == 4 else None
        except (TypeError, ValueError):
            box = None
        if box is not None and (box[2] <= box[0] or box[3] <= box[1]):
            box = None
        out.append({"name": " ".join(str(item["name"]).split())[:30],
                    "label": " ".join(str(item.get("label") or item["name"]).split())[:30],
                    "better": "down" if str(item.get("better") or "").lower() == "down" else "up", "box": box})
    kind = " ".join(str(data.get("goal_kind") or "").split())[:40]
    return TrackPlan(kind, out[:3])


def checkpoint_prompt(goal: str, strategy: str, numbers: str, happened: list[str], screen: str, notes: list[str],
                      app: str = "", told: list[str] | None = None) -> str:
    parts = [f"GOAL: {goal}", f"CURRENT STRATEGY: {strategy or '(none yet: write the first one)'}",
             f"NUMBERS (measured by Wingman):\n{numbers or '(nothing tracked)'}"]
    if told:
        parts.append("THE USER SAID:\n" + "\n".join(f"- {t}" for t in told[-5:]))
    parts.append("WHAT HAPPENED SINCE THE LAST CHECKPOINT:\n" + ("\n".join(happened[-40:]) or "(nothing)"))
    parts.append(f"THE SCREEN NOW:\nAPP: {app or 'unknown'}\n{screen}")
    parts.append("NOTES FOR THIS PLACE ([id] text):\n" + ("\n".join(notes) or "(none yet)"))
    return "\n\n".join(parts)


@dataclass
class Checkpoint:
    summary: str = ""
    notes: list = field(default_factory=list)    # [{"text", "tags", "cites"}]
    confirm: list = field(default_factory=list)  # ids
    retire: dict = field(default_factory=dict)   # id -> why
    strategy: str = ""
    now: str = ""


def checkpoint(client, prompt: str) -> Checkpoint:
    reply = client.complete(CHECKPOINT_SYSTEM, prompt)
    data = _loose_json(re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL))
    out = Checkpoint(summary=" ".join(str(data.get("summary") or "").split())[:400],
                     strategy=" ".join(str(data.get("strategy") or "").split())[:1000],
                     now=" ".join(str(data.get("now") or "").split())[:200])
    for n in data.get("notes") if isinstance(data.get("notes"), list) else []:
        if isinstance(n, dict) and str(n.get("text") or "").strip():
            cites = n.get("cites") if isinstance(n.get("cites"), list) else [n.get("cites")] if n.get("cites") else []
            tags = n.get("tags") if isinstance(n.get("tags"), list) else []
            out.notes.append({"text": " ".join(str(n["text"]).split())[:220],
                              "tags": [str(t)[:30] for t in tags][:6],
                              "cites": [" ".join(str(c).split())[:120] for c in cites if str(c).strip()][:4]})
    out.notes = out.notes[:3]
    out.confirm = [str(i).strip("[] ") for i in (data.get("confirm") if isinstance(data.get("confirm"), list) else [])
                   if str(i).strip()][:10]
    for r in data.get("retire") if isinstance(data.get("retire"), list) else []:
        if isinstance(r, dict) and r.get("id"):
            out.retire[str(r["id"]).strip("[] ")] = " ".join(str(r.get("why") or "").split())[:160]
        elif isinstance(r, str) and r.strip():
            out.retire[r.strip("[] ")] = ""
    return out


def name_skill(client, request: str, code: str = "") -> dict:
    """{"name", "description"} for a saved routine, or {} when the reply is unusable."""
    head = "\n".join(code.splitlines()[:40])
    text = f"REQUEST: {request}" + (f"\nPROGRAM (start):\n{head}" if head else "")
    reply = client.complete(NAME_SYSTEM, text)
    data = _loose_json(re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL))
    raw = str(data.get("name") or "").strip()
    if not raw:
        return {}
    name = snake(raw)
    if len(name.split("_")) > 6:
        name = "_".join(name.split("_")[:6])
    description = " ".join(str(data.get("description") or "").split())[:200]
    return {"name": name, "description": description}


def phrase_prompt(goal: str, outcome: str, facts: list[dict]) -> str:
    lines = [f"GOAL: {goal}", f"OUTCOME: {outcome}", "FACTS:"]
    for n, f in enumerate(facts, start=1):
        lines.append(f"{n}. {_single_quotes(f['template'])}")
        lines.extend(f"   seen: {_single_quotes(e)}" for e in f["events"][:3])
    return "\n".join(lines)


def _single_quotes(text: str) -> str:
    """“x” -> 'x': a model copying double quotes into a JSON string tends to leave them unescaped."""
    return re.sub(r"[“”]", "'", text)


def phrase_lessons(client, goal: str, outcome: str, facts: list[dict]) -> dict[int, str]:
    """fact number (1-based) -> the model's phrasing of it. Facts it leaves out get none; the caller checks each
    phrasing (lessons.rejection) and falls back to the fact's own template."""
    reply = client.complete(PHRASE_SYSTEM, phrase_prompt(goal, outcome, facts))
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    items = _loose_json(reply).get("lessons")
    if not isinstance(items, list):
        m = re.search(r"\[.*\]", reply, flags=re.DOTALL)
        try:
            items = json.loads(m.group(0)) if m else []
        except json.JSONDecodeError:
            items = []
    out: dict[int, str] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("fact"))
        except (TypeError, ValueError):
            continue
        text = " ".join(str(item.get("text") or "").split()).strip('"')
        if 1 <= n <= len(facts) and text and n not in out:
            out[n] = text
    return out


def told_prompt(said: str, where: str, goal: str, last_actions: list[str], check: str) -> str:
    lines = [f"WHERE: {where}", f"THE TASK: {goal or '(none)'}"]
    if check:
        lines.append(f"WHAT THE ASSISTANT SAW LAST: {check}")
    lines.append("ITS LAST ACTIONS:\n" + ("\n".join(f"- {a}" for a in last_actions[-4:]) or "- (none yet)"))
    lines.append(f"THE USER SAID: {said}")
    return "\n".join(lines)


def told_lesson(client, said: str, where: str, goal: str, last_actions: list[str], check: str = "") -> str:
    """The lesson in something the user said mid-task, or "" when it only steers this task."""
    reply = client.complete(TOLD_SYSTEM, told_prompt(said, where, goal, last_actions, check))
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    data = _loose_json(reply)
    if not _truthy(data.get("teaches")):
        return ""
    return " ".join(str(data.get("lesson") or "").split()).strip('"')[:300]


def local_only(client) -> None:
    """Raise ValueError when `client` would send its prompt off this Mac (models.leaves_mac)."""
    if leaves_mac(client):
        raise ValueError("what you showed is only worded by a model on this Mac")


def shown_prompt(where: str, goal: str, before: list[str], steps: list[str], said: list[str]) -> str:
    lines = [f"WHERE: {where}", f"THE TASK: {goal or '(none: the user showed it unprompted)'}"]
    if before:
        lines.append("WHAT THE ASSISTANT HAD TRIED BEFORE (not the user's steps):\n"
                     + "\n".join(f"- {_single_quotes(a)}" for a in before[-3:]))
    lines.append("THE USER'S STEPS:\n" + "\n".join(_single_quotes(s) for s in steps))
    if said:
        lines.append("WHAT THE USER SAID WHILE SHOWING:\n" + "\n".join(f"- {s}" for s in said))
    return "\n".join(lines)


def understand_shown(client, where: str, goal: str, before: list[str], steps: list[str],
                     said: list[str] | None = None) -> dict:
    """{"readback", "lessons", "task"} worded by the model from a recorded demonstration, each "" or [] when the reply
    has none. The caller checks every text against what was recorded (live/demonstration.understood). What you showed
    never leaves the Mac: a client that would send it off raises ValueError (local_only)."""
    local_only(client)
    reply = client.complete(SHOWN_SYSTEM, shown_prompt(where, goal, before, steps, said or []))
    data = _loose_json(re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL))
    lessons = data.get("lessons") if isinstance(data.get("lessons"), list) else []
    return {"readback": " ".join(str(data.get("readback") or "").split()),
            "lessons": [" ".join(str(l).split()).strip('"') for l in lessons if isinstance(l, str) and l.strip()][:3],
            "task": " ".join(str(data.get("task") or "").split()).strip(" .\"'")[:120]}


def shown_reply(client, said: str, where: str, readback: str, steps: list[str]) -> str:
    """The lesson in a reply to a demonstration's read-back, or "" when the reply is not about the demonstration.
    Local clients only, like understand_shown."""
    local_only(client)
    text = "\n".join([f"WHERE: {where}", "THE USER'S STEPS:\n" + "\n".join(_single_quotes(s) for s in steps[-8:]),
                      f"THE ASSISTANT SAID IT UNDERSTOOD: {readback}", f"THEN THE USER SAID: {said}"])
    reply = client.complete(SHOWN_REPLY_SYSTEM, text)
    data = _loose_json(re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL))
    if not _truthy(data.get("about_it")):
        return ""
    return " ".join(str(data.get("lesson") or "").split()).strip('"')[:300]


def same_meaning(client, a: str, b: str, system: str | None = None) -> bool:
    reply = client.complete(system or SAME_SYSTEM, f"1. {a}\n2. {b}")
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL).lower()
    m = re.search(r"\b(yes|no|true|false)\b", reply)  # local models wrap it: {"answer": "yes"}
    return bool(m) and m.group(1) in ("yes", "true")


def checker_clients(settings, log: Callable[[str], None] = print, factory: Callable | None = None):
    """(triage, verify) clients: the short judgment calls. None for a role that cannot be filled; the session then
    falls back to the deliberate model."""
    from wingman.models import ModelError, make_client

    factory = factory or make_client
    out = []
    for role in ("triage", "verify"):
        try:
            profile = settings.role_profile(role)
            cap = settings.triage_max_tokens if role == "triage" else settings.verify_max_tokens
            out.append(factory(replace(profile, max_tokens=min(profile.max_tokens, cap))))
        except (ModelError, KeyError, RuntimeError) as e:
            log(f"(no separate {role} model: {e}; the deliberate model does it)")
            out.append(None)
    return out[0], out[1]


def role_clients(settings, log: Callable[[str], None] = print, factory: Callable | None = None):
    """(deliberate, coder) clients for the live session, or None for a role that cannot be filled (e.g. a
    live-only profile). The coder writes code, not JSON, and needs room for a whole program."""
    from wingman.models import ModelError, make_client

    factory = factory or make_client
    clients = []
    for role in ("deliberate", "coder"):
        try:
            profile = settings.role_profile(role)
            if role == "coder":
                profile = replace(profile, json_mode=False, max_tokens=max(profile.max_tokens, 2048))
            else:
                profile = replace(profile, max_tokens=min(profile.max_tokens, settings.deliberate_max_tokens))
            clients.append(factory(profile))
        except (ModelError, KeyError, RuntimeError) as e:
            loses = "skills will not be named or lessons written" if role == "deliberate" else "routines are off"
            log(f"⚠️  no {role} model ({e}); {loses}")
            clients.append(None)
    return clients[0], clients[1]


def deep_coder_client(settings, log: Callable[[str], None] = print, factory: Callable | None = None):
    """The deep coder (settings.coder_deep_model): one attempt now and then, after fast ones failed. None if unset or
    it cannot be made."""
    from wingman.models import ModelError, make_client

    profile = settings.deep_coder_profile()
    if profile is None:
        return None
    try:
        return (factory or make_client)(replace(profile, json_mode=False, max_tokens=max(profile.max_tokens, 2048)))
    except (ModelError, KeyError, RuntimeError) as e:
        log(f"⚠️  no deep coder ({e}); only the fast coder writes routines")
        return None


def thinks(client) -> bool:
    """The client's profile thinks before it answers (think on, or a level)."""
    think = getattr(getattr(client, "profile", None), "think", None)
    return think not in (None, False)
