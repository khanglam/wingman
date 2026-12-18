"""The decision point: what a message to the assistant is, decided once, before anything acts on it.

Five kinds: act (do something on the computer, the default), answer (only be told something), about_agent (a
question about the assistant itself), teach (show or tell it how things are done), control (nothing but stop, pause
or resume its task). An act may also be timed (a reaction test, an arcade game, a script), ongoing (no finish line)
or wait (do or tell something once something happens later; not supported yet).

The pipeline is table, then gate, then one model call:

    1. control words, as the whole message                        -> control           (no call)
    2. "watch me" / "let me show you" as the whole message,
       or a message that starts "remember", "next time", ...      -> teach             (no call)
    3. a bare acknowledgement ("ok", "thanks") during a task       -> act, a no-op      (no call)
    4. the instant table ("scroll down", "open amazon.com", ...)   -> act               (no call)
    5. a task is running                                           -> the call, always
    6. no task: the call only when the gate's word lists fire,     -> else act          (no call)

The word lists (WORDS below) decide only WHETHER to call the model, never the kind, except control words and instant
requests, which are unambiguous. A missed list costs a misread request; a false hit costs one call (~0.7 s).

ENGLISH ONLY: every list here is English. A message in another language finds none of them, so with no task it is
taken as act with no call (step 6), and during a task the model decides it.

Measured on qwen4 (docs/experiments.md, 2026-12-17; the set is tests/data/decide_cases.json): kinds 106/106, the
triage set 15/15, long tasks 23/24, corrections 16/16, median 0.72 s per call.

Standalone: nothing in the live loop calls this yet.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from typing import Iterable

from wingman.actions import ActionParseError, _extract_json
from wingman.lessons import explicit_lesson
from wingman.live import instant

KINDS = ("act", "answer", "about_agent", "teach", "control")
ATTRIBUTES = ("timed", "ongoing", "wait")

# The decision prompt (research prompt_v4). Its reply examples never show a key set to false ("timed": false): the
# model copies what the examples show, so an attribute is a key present only when it is true.
SYSTEM = """Sort what a user just said to an assistant that operates their Mac. You get what they said and the task the assistant is on (or the one before).
Reply with one JSON object and nothing else, such as {"kind": "act"} or {"kind": "act", "timed": true}.
"kind":
"act": the default. Do something on the computer: requests, polite ones too ("can you open X?", "could you try to get under 500 ms?", "show me how to export a PDF"), steering the task ("now click the blue one", "make it 5 instead", "try again"), and watching for the user ("watch me play and tell me who wins", "tell me when the download finishes").
"answer": they only want to be told something, about the screen or the world ("what does this error say?", "how many unread emails do I have?", "can you check what time my flight is?", "find out whether the shop is open").
"about_agent": a question about the assistant itself: what it is doing or stuck on, why it did something, whether it is looping, what it remembers.
"teach": teaching it how things are done: they will do it themselves for it to learn from ("let me show you", "watch me do it and learn from it"), a correction or tip that would still hold next time ("don't click that", "use the search box instead", "click as soon as it turns green"), or "remember ...". Not when they want a report on what they do ("watch me type and count my mistakes" is act).
"control": nothing but stop, pause, resume or cancel the assistant's task ("stop", "that's enough", "never mind"). If anything else is asked ("stop doing that and open Notes") or it names a thing to stop ("pause the video"), it is act.
For act, add only the keys that apply:
"timed": true: the screen must be answered within a second, faster than looking allows (a reaction test, whack-a-mole, catching falling things, an arcade game), or they ask for a script or automation. Turn-based games and forms are not timed.
"ongoing": true: no finish line: it goes on until they stop it or for a stretch of time ("grind until I stop you", "farm gold for 30 minutes", "keep doing this and get better at it"). Leave it out when something ends it: a win, a score, a count, a timer ("keep playing until you win", "farm 3 tomatoes and stop", "until you score under 200 ms").
"wait": true: they want to be told, or have something done, when something happens later."""
PROMPT_BUDGET = 2500  # chars of SYSTEM: the measured prompt is 2,328; a change that grows it past this is re-measured
LAST_ACTIONS = 4  # of the running task's actions, shown to the model


# ------------------------------------------------------------------------------------------------------- the table
# ONE table for everything decided or gated by words. The control words and the instant requests are live/instant.py's
# (CONTROL, TABLE, OPEN, VERB_LABEL), which the live loop uses as they are; the rest is here. English only.


@dataclass(frozen=True)
class Words:
    """The word lists. control/instant decide the kind; the others only decide whether to call the model."""

    # A bare acknowledgement during a task: nothing to do.
    ack: re.Pattern = re.compile(
        r"(?:yes|yeah|yep|no|ok(?:ay)?|good(?: job)?|great|nice|thanks?(?: you)?|cool|perfect)", re.I)
    # Mid-sentence teaching words. Not "watch me": "watch me play and tell me who wins" is a request; "watch me" as the
    # whole message is live/demonstration.py's START, matched in the table.
    teach: re.Pattern = re.compile(r"\b(show you|demonstrate|learn|teach|remember)\b", re.I)
    # A question about the assistant itself (matched after the polite start is removed).
    about_agent: re.Pattern = re.compile(
        r"\b(stuck|loop(?:ing)?|(?:why|what|how) (?:did|do|are|were|have) you|(?:did|do|have|are|were) you\b|"
        r"you(?:'re| are| were)\b|what(?: is it)? that you)", re.I)
    # A timed task or a program.
    timed: re.Pattern = re.compile(
        r"\b(scripts?|automat\w*|programs?|macros?|reaction|react|reflex\w*|timed|timer|countdown|arcade|whack\w*|"
        r"catch\w*|dodge|falling|as (?:fast|quickly) as|faster than|per second|within (?:a|one) second|"
        r"every \d+\s*(?:s|secs?|seconds?|minutes?|ms)|milli ?seconds?|\d+\s*ms|"
        r"every time|each time|as soon as|the moment|the instant)\b", re.I)
    # Something that goes on: a stretch of time, "until I stop you", "keep ...ing", "get better at". Also the guard on
    # the model's "ongoing": it is kept only when this matches.
    goes_on: re.Pattern = re.compile(
        r"\buntil (?:i|you'?re|you are|we|someone) (?:stop|say|tell|come back)|"
        r"\bfor (?:the next )?(?:\d+(?:\.\d+)?|an?|one|two|three|four|five|six|eight|ten|half an?|a couple of) ?"
        r"(?:hours?|hrs?|h|minutes?|mins?)\b|\bkeep (?:on |going|it up|\w+ing)\b|\bget(?:ting)? better\b|"
        r"\b(?:forever|indefinitely|endlessly|non-?stop|all (?:day|night|evening)|as long as you can)\b|"
        r"\b(?:grind\w*|farm(?:ing)?|level(?:ling|ing)? up)\b|\bwork out the best\b|\bimprove\b", re.I)
    # Something to wait for. "remind me to buy milk" is a task: the model decides.
    wait: re.Pattern = re.compile(
        r"\b(?:tell|let) me (?:know|when|once|if)\b|\b(?:notify|alert|remind|ping) me\b|\bwhenever\b|"
        r"\bkeep an eye\b|\bwatch (?:for|out)\b|\bmonitor\b|\bwhen(?:ever)? (?:a|an|the|it|my|new)\b.*"
        r"\b(?:arrives?|finish(?:es|ed)?|completes?|done|changes?|appears?|turns?|goes|comes?|replies|"
        r"is (?:green|red|ready|back))\b", re.I)
    # With a previous request: a follow-up the model must read with it.
    refers_back: re.Pattern = re.compile(
        r"\b(again|retry|redo|same|that|it|this|those|them|previous|last time|earlier|continue|"
        r"keep going|one more|another|instead)\b", re.I)


WORDS = Words()

WH = r"(?:what|which|who|whom|whose|where|when|why|how)"
# "do" starts a question only with a subject after it ("do you ...", "do any of these ..."); otherwise it is an order
# ("Do my taxes in TurboTax", "do the reaction test"). "does" and "did" are not orders.
DO_QUESTION = r"do\s+(?:you|i|we|they|he|she|people|anyone|someone|any|these|those)"
# Asks to be told something: a question, or finding something out ("check what time my flight is", "see if it passed").
ASKS = re.compile(rf"^(?:{WH}|is|are|was|were|does|did|{DO_QUESTION}|tell me|find out|"
                  rf"(?:check|see|find|look up|figure out|work out)\s+(?:{WH}|whether|if))\b", re.IGNORECASE)
POLITE_START = re.compile(r"^(?:(?:please|hey|ok|okay|so|now)[,\s]+|(?:can|could|would|will) you\s+)+", re.IGNORECASE)


def asks_question(text: str) -> bool:
    """The message asks to be told something ("what is ...", "can you tell me ..."). A polite request ("can you try
    X?", "could you open Y?") asks for something to be done, question mark or not."""
    return bool(ASKS.match(POLITE_START.sub("", " ".join(text.split()))))


# ---------------------------------------------------------------------------------------------------- the decision


@dataclass(frozen=True)
class Decision:
    """What a message is. timed/ongoing/wait only ever with act. why: what decided it (a table row, the gate's
    reason for the call, or that nothing called for one). called: the model was asked; seconds: how long it took.
    control: "stop" | "pause" | "resume" for a control word. noop: an acknowledgement during a task, nothing to do.
    lesson: for "remember ...", the lesson as said. shown: "watch me" (a demonstration starts). wait: the result
    says so; acting on it is not supported yet. handed_back: the step brain gave the message back (hand_back)."""

    kind: str
    timed: bool = False
    ongoing: bool = False
    wait: bool = False
    why: str = ""
    called: bool = False
    seconds: float = 0.0
    control: str = ""
    noop: bool = False
    lesson: str = ""
    shown: bool = False
    raw: str = ""
    handed_back: bool = False


def _starts_demonstration(text: str) -> bool:
    from wingman.live.demonstration import starts  # imported here: demonstration imports author, which imports this
    return starts(text)


def table(text: str, task: str = "") -> Decision | None:
    """Steps 1-4: the decision made from the words alone, or None. task: the running task ("" for none)."""
    n = instant.normalize(text)
    c = instant.control_intent(text)
    if c and (task or c != "resume"):
        return Decision("control", why=f"control word: {c}", control=c)
    if _starts_demonstration(text):
        return Decision("teach", why="watch me (the whole message)", shown=True)
    lesson = explicit_lesson(text)
    if lesson:
        return Decision("teach", why="remember ... (the start)", lesson=lesson)
    if task and WORDS.ack.fullmatch(n):
        return Decision("act", why="an acknowledgement", noop=True)
    if any(rule.match(n) for rule in instant.TABLE) or (
            instant.VERB_LABEL.fullmatch(n) and re.match(r"(?i)(click|press|tap|hit)\b", n)
            and not instant.TASKY.search(n) and len(n.split()) <= 6):
        return Decision("act", why="the instant table")
    m = instant.OPEN.fullmatch(n)
    if m and (instant.DOMAIN.fullmatch(m.group("name"))
              or (len(m.group("name").split()) <= 3 and not instant.TASKY.search(n))):
        return Decision("act", why="the instant table (open)")
    return None


def gate(text: str, task: str = "", previous: str = "") -> str:
    """Steps 5-6: why the model must be called (a short phrase), or "" (an ordinary request: act, no call).
    previous: the request before, when no task is running."""
    if task:
        return "a task is running"
    plain = POLITE_START.sub("", " ".join(text.split()))
    for why, rx in (("a timed task or a program", WORDS.timed), ("something that goes on", WORDS.goes_on),
                    ("something to wait for", WORDS.wait)):
        if rx.search(text):
            return why
    if asks_question(plain):
        return "a question"
    if previous and (WORDS.refers_back.search(plain) or len(plain.split()) <= 4):
        return "a follow-up to the previous request"
    if WORDS.teach.search(text):
        return "teaching words"
    if WORDS.about_agent.search(instant.POLITE.sub("", text)):
        return "about the assistant"
    return ""


def user_text(text: str, task: str = "", previous: str = "", last: Iterable[str] = ()) -> str:
    """The model's input: the running task and its last actions, or the previous request, then the message."""
    lines = []
    last = list(last)
    if task:
        lines.append(f"TASK RUNNING: {task}")
        if last:
            lines.append("ITS LAST ACTIONS:\n" + "\n".join(f"- {a}" for a in last[-LAST_ACTIONS:]))
    elif previous:
        lines.append(f"PREVIOUS REQUEST: {previous}")
    else:
        lines.append("TASK RUNNING: none")
    lines.append(f"THE USER SAID: {text}")
    return "\n".join(lines)


def _truthy(value) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() in ("true", "yes"))


def parse(reply: str, text: str) -> Decision:
    """The model's reply as a Decision. Anything unclear is act. Attributes are kept only with act, and "ongoing"
    only when the message has the shape of something that goes on (WORDS.goes_on): the model's word alone is not
    enough for a task with no finish."""
    reply = re.sub(r"<think>.*?</think>", "", reply or "", flags=re.S)
    try:
        data = _extract_json(reply)
    except ActionParseError:
        data = {}
    data = data if isinstance(data, dict) else {}
    kind = str(data.get("kind") or "").strip().lower().replace("-", "_").replace(" ", "_")
    kind = kind if kind in KINDS else "act"
    if kind != "act":
        return Decision(kind, raw=reply.strip()[:300])
    return Decision("act", timed=_truthy(data.get("timed")),
                    ongoing=_truthy(data.get("ongoing")) and bool(WORDS.goes_on.search(text)),
                    wait=_truthy(data.get("wait")), raw=reply.strip()[:300])


def decide(text: str, client=None, task: str = "", previous: str = "", last: Iterable[str] = ()) -> Decision:
    """The whole pipeline: table, gate, call. client: anything with complete(system, text) -> str; with None, a
    message that needs the call is taken as act (why says so). task: the running task ("" for none); previous: the
    request before (no task running); last: the running task's actions so far."""
    found = table(text, task)
    if found is not None:
        return found
    why = gate(text, task, previous)
    if not why:
        return Decision("act", why="no call needed")
    if client is None:
        return Decision("act", why=f"{why} (no model)")
    started = time.perf_counter()
    reply = client.complete(SYSTEM, user_text(text, task, previous, last))
    return replace(parse(reply, text), why=why, called=True, seconds=round(time.perf_counter() - started, 3))


# ---------------------------------------------------------------------------------------------------- hand back
# The step brain may still be handed a question about the assistant or a teach request as a task (a missed gate, a
# model slip). Its first reply can say so with a "hand_back" key, {"hand_back": "about_agent"} or "teach", and the
# message is decided again as that kind, before anything was done.

HAND_BACK_KINDS = ("about_agent", "teach")
HAND_BACK_LINE = ('If what the user said is a question about you (what you are doing, why, whether you are stuck) or '
                  'teaches you how things are done rather than asks for them, reply only {"hand_back": "about_agent"} '
                  'or {"hand_back": "teach"}.')


def hand_back_kind(reply) -> str:
    """The kind a step brain's reply hands the message back as ("about_agent" | "teach"), or "" for none. reply: the
    reply's text or its parsed JSON object."""
    if isinstance(reply, str):
        try:
            reply = _extract_json(re.sub(r"<think>.*?</think>", "", reply, flags=re.S))
        except ActionParseError:
            return ""
    if not isinstance(reply, dict):
        return ""
    kind = str(reply.get("hand_back") or "").strip().lower().replace("-", "_").replace(" ", "_")
    return kind if kind in HAND_BACK_KINDS else ""


def hand_back(decision: Decision, kind: str) -> Decision:
    """The decision redone as `kind` ("about_agent" or "teach"), with act's attributes dropped. Only an act can be
    handed back: anything else was not given to the step brain as a task."""
    if kind not in HAND_BACK_KINDS:
        raise ValueError(f"cannot hand back as {kind!r}; one of {HAND_BACK_KINDS}")
    if decision.kind != "act":
        raise ValueError(f"only an act is handed back, not {decision.kind!r}")
    return Decision(kind, why=f"handed back by the step brain ({decision.why})", called=decision.called,
                    seconds=decision.seconds, raw=decision.raw, handed_back=True)
