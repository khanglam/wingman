"""The text brain: the step model reading the app's element list as text (a screenshot only when that is not enough),
one Brain for the engine (engine.py) beside the Reactive model (fast).

    the engine's look (elements, what changed, maybe a screenshot) -> observe() -> the prompt (protocol.py) ->
    the model's reply, streamed (ClientBrain) -> each JSON line as it completes -> an event to the engine

Its own concerns stay here: the prompt and its stable prefix (read once by a model that caches it), the nudge and
warmer retry after a reply with a plan and no action, more room after a reply cut off at the output cap, up to
live_max_batch actions per reply and the rule that stops a reply (a second check line, a screen-replacing action,
the target gone or moved, something new on screen, one action not carried out), label-first targeting, the plan
check on a bare number, the screenshot decision, and find (a tool that reads the whole page).

The engine owns everything around it: acting (each action event is run through the ActionRunner and answered on the
event itself, before the next line is parsed), the claims of "done" (checked by the verifier), what happens after
a reply (settle, the ladder, the check that a look that needed an action got one), the target window, stop, pause
and take-over.
"""

from __future__ import annotations

import inspect
import re
import time
from dataclasses import dataclass, field

from wingman.actions import POINTER_KINDS, Action
from wingman.live.brains import BrainEvent, Observation
from wingman.live.protocol import (SCREEN_REPLACING_KINDS, Automate, Check, Find, Invalid, LiveContext, Look, React,
                                   Say, SkillCall, Unknown, lines, live_system_prompt, parse_line, step_elements)
from wingman.models import thinking_of
from wingman.perception import CHOICE_ROLES, TEXT_INPUT_ROLES, Element, Geometry, Observation as Read, draw_marks, \
    resize_to_width
from wingman.runner import NO_SCREENSHOT, resolve, succeeded

RETHINK = "rethink"    # pending work after a reply: ask the careful model for advice
REJECTED = "rejected"  # pending work after a reply: its "done" was not confirmed


@dataclass
class Reply:
    """How one reply ended, for the engine's after-reply step."""

    executed: int = 0
    done: bool = False
    pending: object = None        # SkillCall, Automate, a Check (a routine said it finished), RETHINK, REJECTED
    look: bool = False            # it asked for a screenshot
    found: bool = False           # it asked to find a text
    asked: bool = False           # it said something or asked you
    said: str = ""
    refused_repeat: bool = False
    wait_enabled: bool = False    # it pressed a disabled control
    last_action_at: float = 0.0
    failed_with: Exception | None = None
    dropped: int = 0              # later actions not run because one before them was not carried out
    cut: str = ""                 # a last line the output cap cut off (never run)
    gave_up: str = ""             # a question that kept needing your cursor: what it sees, said instead
    raw: list = field(default_factory=list)


class TextBrain:
    """The step model as a Brain. Its model client is the engine's `brain` (a ClientBrain, or the advisor while it
    drives), read on every look, so a model picked in Settings or the advisor taking over applies at the next look."""

    provider = ""
    max_inflight = 1
    synchronous = True     # observe() runs the whole reply; each event is answered on the event before it returns
    source = "look"        # it is shown a look of the app after each reply has settled, not a stream of frames
    view = "window"
    px = 0
    tools = None           # every action of the step protocol (actions.KINDS)

    def __init__(self, engine):
        self.e = engine
        self._emit = lambda event: None
        self._busy = 0
        self.plan = ""         # the rest of its plan, from its last check line ("then 7, then Equals")
        self.nudge = ""        # its last reply had a plan and no action: the next look says so, sampled warmer
        self.found = ""        # what its find matched on the whole page, shown on the next look
        self.withheld = ""     # why this look's picture was withheld (picture_for), for the prompt on a canvas
        self.cut = False       # its last reply was cut off at the output cap: the next one gets more room
        self.look_next = False  # it asked for a screenshot
        self.full_next = False  # ... and for the browser's own UI too
        self.shot_next = False  # coordinates came on a look with no screenshot (or the advisor's point): show one
        self.last_stable: str | None = None  # the stable part of the last prompt: a change means a new prefix read
        self.visual: set = set()  # (pid, window) where it acted on a spot with no element: every look shows it

    # --- the Brain interface

    @property
    def client(self):
        return self.e.brain

    @property
    def profile(self):
        return self.client.profile

    @property
    def name(self) -> str:
        return getattr(self.profile, "name", "") or ""

    @property
    def cloud(self) -> bool:
        return self.e.leaves_mac(self.profile)

    def open(self, emit) -> None:
        self._emit = emit

    def inflight(self) -> int:
        return self._busy

    def close(self) -> None:
        pass

    def new_task(self) -> None:
        self.plan = self.nudge = ""
        self.visual = set()

    def new_instruction(self) -> None:
        self.plan = self.nudge = ""

    def observe(self, obs: Observation) -> None:
        self._busy = 1
        try:
            self._reply(obs)
        finally:
            self._busy = 0

    # --- the screenshot

    def wants_picture(self, read: Read, changed: bool | None) -> bool:
        """Text first: the element list is enough for most looks, and an image costs ~800 tokens of reading. A
        screenshot goes along when the list is poor (a canvas, custom UI), the last actions changed nothing, the
        brain asked to look, or it has acted on a spot with no element in this window (a board drawn on a page):
        then every look there carries one. settings.vision can force it on or off."""
        e, mode = self.e, self.e.s.vision
        if getattr(self.client, "always_looks", False):  # the advisor driving: it sees every look
            return True
        if not self.profile.vision or mode == "never":
            return False
        if mode == "always" or self.look_next or self.shot_next or changed is False:
            return True
        if (read.pid, e.target_title) in self.visual:
            return True
        return poor(read, e.s.vision_min_elements)

    def picture(self, read: Read, frame, fp=None):
        """The working window (never the whole screen while it can be captured) with the element ids drawn on it;
        sets read.geometry. Made by the engine's one picture function (picture_for), by the rules for where this
        model runs: for one that leaves the Mac, only the working window, its password fields masked from a read of
        that window taken with the capture, nothing while you are typing or the app holds secure input (said in one
        plain line, and the look goes without a screenshot); fp: the print of a capture taken right after the read
        (the look's), so a page that moved since is read again. A local model gets the whole-screen frame only when
        the window cannot be captured, and then it says so."""
        e = self.e
        own = getattr(self.client, "screenshot", None)
        if own is not None:  # the advisor driving: its own picture, by the same function
            return own(read)
        picture = e.picture_for(self.profile, read=read, fp=fp)
        name = getattr(self.profile, "name", "") or getattr(self.profile, "model", "") or "the model"
        self.withheld = e._pictures_said.get(name, "") if picture is None else ""
        if picture is not None:
            img = resize_to_width(picture.image, e.s.live_screenshot_width)
            g = picture.geometry
            read.geometry = Geometry(img.width, img.height, g.points_w, g.points_h, g.origin_x, g.origin_y)
            return draw_marks(img, read.elements, read.geometry)
        if frame is None or self.cloud:
            return None
        e.detail("(the window could not be captured: this look's screenshot is the main display)")
        img = resize_to_width(frame.image, e.s.live_screenshot_width)
        read.geometry = Geometry(img.width, img.height, frame.points_w, frame.points_h)
        return draw_marks(img, read.elements, read.geometry)

    # --- one reply

    def _context(self, obs: Observation) -> LiveContext:
        e, read = self.e, obs.read
        image = obs.frame.image if obs.frame is not None else None
        lessons, skills, advice = e.skills.context(read.app, read)
        extra = e.skills.extra_context(read, read.app)
        s = e.s
        withheld, self.withheld = self.withheld, ""
        return LiveContext(
            # the request is in the stable part from the first look on, so the second look does not re-read it
            requests=e.skills.shown_requests(list(e.requests) + list(e.typed)),
            recent=list(e.recent), app=read.app, window=_own_title(e, read),
            # a question is answered from the page's text: more of it, within about 2,000 tokens
            elements=step_elements(read, image is not None, s.step_max_controls,
                                   s.answer_max_text if obs.question else s.step_max_text,
                                   s.answer_text_chars if obs.question else s.step_text_chars),
            new_speech_text="; ".join(e.typed) if e.typed else None,
            screen_size=(read.geometry.image_w, read.geometry.image_h) if read.geometry else None,
            lessons=lessons, skills=skills, advice=advice, plan=self.plan, nudge=self.nudge, found=self.found,
            notes=extra.get("notes", []), strategy=extra.get("strategy", ""), ongoing=extra.get("ongoing", ""),
            tracked=extra.get("tracked", ""), shown=extra.get("shown", ""), owner=extra.get("owner", []),
            playbook=extra.get("playbook", ""),
            canvas=image is not None and poor(read, s.vision_min_elements),
            no_picture=withheld if image is None and withheld and poor(read, s.vision_min_elements) else "",
        )

    def _send(self, kind: str, obs: Observation, **kw) -> BrainEvent:
        """An event to the engine, answered on the event itself before this returns."""
        event = BrainEvent(kind, obs, decided=time.monotonic(), **kw)
        self._emit(event)
        return event

    def _reply(self, obs: Observation) -> None:
        e, read, t = self.e, obs.read, self.e._timing
        image = obs.frame.image if obs.frame is not None else None
        ctx = self._context(obs)
        profile = self.profile
        system = live_system_prompt(profile.vision, profile.coord_scale, e.s.live_max_batch, e.skills.has_skills,
                                    e.skills.can_automate, bool(e.s.reactive_model))
        r = Reply()
        started = e.clock()
        first_line_at = None
        checked = False
        done_here: dict = {}  # actions already run in this reply -> the app's state before they ran
        plan_said = ""        # the plan this reply's check line wrote, for the bare-number safety net
        failed = ""           # why an action of this reply was not carried out: the later ones are not run
        last_check = None
        found_now = False
        self.found = ""       # shown once, on this look
        last_target = None    # the element the last action of this reply went to, as planned
        r.last_action_at = started
        cut: list[str] = []
        stable = ctx.stable_text()
        stable_changed = stable != self.last_stable
        self.last_stable = stable
        prompt = None
        t["prompt_s"] = e._since_pass()
        e._notify({"event": "model_start", "pass": e._pass_no, "screenshot": image is not None})
        call = e.call_started("text brain", profile)
        try:
            prompt = ctx.render()
            for line in lines(self._timed(self._stream(system, ctx, image), t), cut=self._reply_cut,
                              on_cut=cut.append):
                if first_line_at is None:
                    first_line_at = e.clock() - started
                r.raw.append(line)
                if e._interrupted():
                    e.log(f"⏹  stopped mid-thought: {e._interrupt_reason()}")
                    break
                item = parse_line(line)
                if failed:  # one action was not carried out: everything after it in this reply rested on it
                    r.dropped += isinstance(item, (Action, Invalid, Unknown, SkillCall, Automate, React))
                    continue
                if isinstance(item, Check):
                    if checked or r.executed:
                        break  # re-evaluating without a new look: the rest waits for the next look
                    checked = True
                    t.setdefault("check_s", e._since_pass())
                    self.plan = item.next
                    plan_said = item.next or item.text  # what this reply itself says it will do next
                    last_check = item
                    verdict = self._send("thought", obs, text=item.text, raw=line,
                                         action=None, reply=item).outcome
                    if verdict == "no finish":
                        break
                    if verdict == "done":
                        r.done = True
                        break
                    if verdict == "rejected":
                        r.pending = REJECTED  # the rest was planned on a false "done"
                        break
                    if verdict == "verify":
                        r.pending = item  # a routine said it finished, the screen says otherwise: repair it
                        break
                elif isinstance(item, Invalid):
                    e.recent.append(f"{item.kind} -> not done: {item.error}")
                    failed = item.error
                elif isinstance(item, Unknown):
                    e.recent.append(f"{item.name} -> not done: that is not an action here (type into a field "
                                    "replaces what is in it)")
                    failed = f"{item.name} is not an action here"
                elif isinstance(item, Find):
                    self.found, found_now = self._find_on_page(item.text), True
                    e.log(f"🔍 find \"{item.text}\"")
                    break
                elif isinstance(item, Look):
                    r.look = True
                    self.full_next = item.full
                    break
                elif isinstance(item, (SkillCall, Automate, React)):
                    r.pending = item
                    break
                elif isinstance(item, Say):
                    self._send("say", obs, text=item.text, raw=line)
                    r.asked, r.said = True, item.text
                elif isinstance(item, Action):
                    if item.kind == "done":
                        verdict = self._send("propose_done", obs, action=item, text=item.summary or "",
                                             raw=line).outcome
                        if verdict == "no finish":
                            if not item.success:
                                r.pending = RETHINK  # it gave up: the ladder decides, not the end of a long task
                        elif verdict == "rejected":
                            r.pending = REJECTED
                        r.done = verdict in ("done", "ended")
                        break
                    if item.kind == "ask_user":
                        self._send("say", obs, text=item.question or "", raw=line, action=item)
                        r.asked = True
                        break
                    if r.executed >= e.s.live_max_batch:
                        e.rule_fired("batch_limit", item.describe())
                        break
                    relabelled, why_not = by_label(item, read)
                    if not why_not:
                        why_not = e.dead_scroll(item)
                    if (not why_not and not r.executed and item.element is not None and not item.label
                            and PLAN_TARGET.search(plan_said)):
                        why_not = plan_conflict(item, read, plan_said)
                        e.plan_checked(item, why_not)
                    if why_not:
                        e.recent.append(f"{item.kind} -> not done: {why_not}")
                        e.log(f"   (not done: {why_not})")
                        failed = why_not
                        continue
                    checked_at = e.clock()
                    if r.executed:  # the rest of the reply was planned on `read`: go on only while that holds
                        why, view = batch_broken(item, read, e.observer.observe(vision=False, pid=e.target_pid),
                                                 last_target)
                        if why:
                            e.stopped_reply(why)
                            break
                    else:
                        view = read
                        moved = self._target_moved(item, read)  # the model took seconds: is its target still there?
                        if moved:
                            e.recent.append(f"{friendly(item, read)} -> not done: {moved}; look again")
                            e.log(f"   (not done: {moved})")
                            e.record_event({"event": "stale_target", "action": item.describe(), "why": moved})
                            failed = moved
                            continue
                    repeat = e.refuse_repeat(item, read)  # the same action changed nothing twice: not a third time
                    if repeat:
                        e.skills.not_clean("a repeated action was refused")
                        r.refused_repeat = True
                        break  # the rest of this reply was written by the same plan
                    same = (item.kind, item.element, item.x, item.y, item.text, item.keys, item.app, item.url, item.dy)
                    replaces = item.kind in IDEMPOTENT_KINDS and item.element is not None and not item.append
                    if same in done_here and (replaces or (item.kind not in BLIND_KINDS
                                                           and done_here[same] == state(view))):
                        e.rule_fired("repeat_in_reply", item.describe())
                        e.log(f"   (dropped a repeat in the same reply: {item.describe()})")
                        e.skills.not_clean("a repeat in the same reply was dropped")
                        e.recent.append(f"{item.describe()} -> not done: a repeat in the same reply")  # the check sees it
                        continue
                    ev = self._send("action", obs, action=item, raw=line, text=relabelled,
                                    first_token=checked_at)
                    if ev.halt == "paused":
                        break
                    if ev.halt == "ended":  # the task ended in that action (a human-verification check)
                        r.done = True
                        break
                    done_here[same] = state(view)  # pressed again on purpose only once this has changed
                    last_target = resolve(item, read)[0]
                    r.executed += 1
                    r.last_action_at = e.clock()
                    if item.element is None and item.x is not None and item.kind in POINTER_KINDS:
                        self.visual.add((read.pid, e.target_title))  # a spot with no element: show it every look
                    if ev.outcome.startswith(f"not done: {NO_SCREENSHOT}"):
                        self.shot_next = profile.vision and e.s.vision != "never"
                    if ev.halt in ("automate", "rethink", "stop"):
                        r.pending = {"automate": Automate(""), "rethink": RETHINK}.get(ev.halt)
                        r.done = ev.halt == "stop"
                        break
                    if ev.halt == "gave up":  # a question that keeps needing your cursor: say what it sees
                        r.gave_up = ev.text
                    if not succeeded(ev.outcome):
                        r.wait_enabled = ev.halt == "disabled"
                        failed = ev.outcome
                        continue
                    if r.gave_up:
                        break
                    if item.kind in SCREEN_REPLACING_KINDS:
                        break  # the rest of the batch was planned against a screen that is now gone
        except Exception as ex:  # noqa: BLE001 - a failed reply must not kill the session: the engine decides
            r.failed_with = ex
        finally:
            t["model_s"] = round(t.get("_last_chunk", e.clock()) - started, 3)
            t["executed"] = r.executed
            usage = getattr(self.client, "client", None)
            e.call_ended(call, "\n".join(r.raw), thinking_of(usage) if usage is not None else "",
                         error=str(r.failed_with or ""), first_token_s=t.get("model_wait_s"))
            e.pass_record(started, first_line_at, r.executed, r.done, r.raw, prompt, ctx.token_estimate(system),
                          stable_changed, self.nudge)
        r.cut = cut[0] if cut else ""
        r.found = found_now
        if r.failed_with is None:
            self._after(read, last_check, r.executed or r.done or r.pending is not None or r.look or r.asked
                        or found_now)
            self.look_next = r.look or self.shot_next
            self.shot_next = False
            self.full_next = self.full_next and r.look
        self._send("answered", obs, reply=r)

    def _after(self, read: Read, check, acted: bool) -> None:
        """A reply with a plan and no action makes the next prompt say so (at temperature 0 the same prompt gets
        the same reply), naming the element when the plan names exactly one on screen."""
        usage = getattr(getattr(self.client, "client", None), "last_usage", None)
        self.cut = getattr(usage, "finish", None) == "length"
        if acted or check is None or check.complete:
            self.nudge = ""
            return
        plan = check.next or check.text
        self.nudge = ("YOUR LAST REPLY HAD NO ACTION LINE. Write the action for your plan now (your plan: "
                      f'{short_text(plan)}), or {{"action": "say", ...}} if you cannot.')
        target = plan_element(read, plan)
        if target is not None:
            self.nudge += (f' The element for it is [{target.id}] {target.role.removeprefix("AX")} '
                           f'"{(texts_of(target) or [""])[0][:40]}".')

    def looked_again(self) -> None:
        """A look that showed the same picture as the look it asked for: it already has the screenshot."""
        self.nudge = ("YOU ALREADY HAVE THE SCREENSHOT and the screen has not changed since your last look. Act on "
                      'it now (an action line, "x", "y" on the screenshot if nothing is listed), or say what is in '
                      "the way.")

    def _stream(self, system: str, ctx, image):
        """The reply. The stable part of the prompt goes separately when the client takes it, so it is read once and
        later looks resume from it (qwen4: first text 5.3 s -> 2.1 s, measured); else all as one text. After a reply
        with no action line the retry is sampled warmer (the reactive profile does not think, so
        retry_temperature is safe), and after a reply cut off at the output cap it gets twice the room."""
        e, brain = self.e, self.client
        kwargs = {}
        params = _params(brain.stream)
        if self.nudge and "temperature" in params and not brain.profile.think:
            kwargs["temperature"] = e.s.retry_temperature
        if self.cut and "max_tokens" in params:
            kwargs["max_tokens"] = max(brain.profile.max_tokens, 1) * 2
        stable = ctx.stable_text()
        if stable and _takes_stable(brain.stream):
            return brain.stream(system, ctx.volatile_text(), image, e.cancel, stable=stable, **kwargs)
        return brain.stream(system, ctx.render(), image, e.cancel, **kwargs)

    def _timed(self, chunks, t: dict):
        """The stream, noting when its first text arrived and its last."""
        e = self.e
        sent = e.clock()
        for chunk in chunks:
            now = e.clock()
            if chunk and "first_token_s" not in t:
                t["first_token_s"] = round(now - e._pass_at, 3)  # since the look began
                t["model_wait_s"] = round(now - sent, 3)  # since the request went out: reading the prompt
            t["_last_chunk"] = now
            yield chunk

    def _reply_cut(self) -> bool:
        usage = getattr(getattr(self.client, "client", None), "last_usage", None)
        return getattr(usage, "finish", None) == "length"

    def _target_moved(self, item: Action, read: Read) -> str:
        """Why the element an action targets is no longer the one the model read (gone, another role or text, moved
        more than STAYS_PUT), from a cheap read of just that element; "" if it is, or nothing can tell."""
        recheck = getattr(self.e.observer, "recheck", None)
        target = resolve(item, read)[0] if item.element is not None else None
        if recheck is None or target is None:
            return ""
        try:
            now = recheck(target)
        except Exception:  # noqa: BLE001 - cannot read it: the runner resolves it as before
            return ""
        what = f'[{target.id}] {target.role.removeprefix("AX")} "{short_text(shows(target) or "", 30)}"'
        if now is None:
            return f"{what} is gone since you looked"
        if now.role != target.role or shows(now) != shows(target):
            return f'{what} changed since you looked (now {now.role.removeprefix("AX")} "{short_text(shows(now), 30)}")'
        (x0, y0), (x1, y1) = target.center, now.center
        if abs(x1 - x0) > STAYS_PUT or abs(y1 - y0) > STAYS_PUT:
            return f"{what} moved since you looked"
        return ""

    def _find_on_page(self, text: str) -> str:
        """Every element on the page whose text contains `text`, from one read of the whole page (not the lines the
        element list shows), with the texts just before and after (a label and its value are often neighbours)."""
        e = self.e
        read_all = getattr(e.observer, "read_all", None)
        obs = read_all(e.target_pid) if read_all is not None else e.observer.observe(vision=False, pid=e.target_pid)
        els, want = obs.elements, text.lower()
        hits = [i for i, el in enumerate(els) if want in el.label.lower() or want in el.value.lower()]
        if not hits:
            return (f'FOUND ON THE PAGE for "{text}": nothing on the page contains it: if the page is not about '
                    "this, say so")

        def shown(el: Element, n: int) -> str:
            return short_text(" ".join(t for t in (el.label, el.value) if t), n)

        out = []
        for i in hits[:FIND_LIMIT]:
            line = f'- {els[i].role.removeprefix("AX")} "{shown(els[i], 100)}"'
            if i > 0 and shown(els[i - 1], 60):
                line += f' | before: "{shown(els[i - 1], 60)}"'
            if i + 1 < len(els) and shown(els[i + 1], 60):
                line += f' | after: "{shown(els[i + 1], 60)}"'
            out.append(line)
        more = f" ({FIND_LIMIT} of {len(hits)} shown)" if len(hits) > FIND_LIMIT else ""
        return f'FOUND ON THE PAGE for "{text}"{more}:\n' + "\n".join(out)


# ---------------------------------------------------------------------------------------------- helpers

def _params(fn) -> set[str]:
    try:
        return set(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        return set()


def _takes_stable(stream) -> bool:
    try:
        params = inspect.signature(stream).parameters
    except (TypeError, ValueError):
        return False
    return "stable" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def friendly(action: Action, obs: Read) -> str:
    """'click element [17]' -> 'Clicking “New Note”', for the panel's status line and captions."""
    el = obs.element(action.element) if action.element is not None else None
    if el is not None and (el.label or el.value):
        target = f"“{(el.label or el.value)[:40]}”"
    elif el is not None:
        target = f"the empty {el.role.removeprefix('AX').lower()} at {where(el, obs)}"
    else:
        target = f"at {action.x:.0f}, {action.y:.0f}" if action.x is not None else ""
    k = action.kind
    if k in ("click", "double_click", "right_click"):
        verb = {"click": "Clicking", "double_click": "Double-clicking", "right_click": "Right-clicking"}[k]
        return f"{verb} {target}".strip()
    if k == "type":
        text = action.text or ""
        return f"Typing “{text[:40]}{'…' if len(text) > 40 else ''}”"
    if k == "key":
        return f"Holding {action.keys} for {action.seconds:g} s" if action.seconds else f"Pressing {action.keys}"
    if k == "scroll":
        return "Scrolling " + ("down" if (action.dy or 0) < 0 else "up")
    if k == "open_app":
        return f"Opening {action.app}"
    if k == "open_url":
        return f"Opening {action.url}"
    if k == "wait":
        return f"Waiting {action.seconds or 1:g} s"
    return action.describe()



NO_CHANGE = " (but NOTHING changed"
# A reply carries several actions while the screen they were planned on still holds: before each further action
# the app is read again (the cheap Accessibility read) and the reply stops when the last action changed the element
# it acted on (a square became "X"), when this action's target is gone or has moved, or when something dialog-like
# appeared. A dialog brings a title, a message and a button or two; a key press or a typed field adds none, so more
# than DIALOG_NEW_ELEMENTS elements appearing or going counts as a new screen.
DIALOG_ROLES = {"AXSheet", "AXDialog", "AXSystemDialog", "AXPopover"}
DIALOG_NEW_ELEMENTS = 3
STAYS_PUT = 4.0  # points: a target found again farther than this from where it was has moved
INPUT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXPopUpButton", "AXCheckBox",
               "AXRadioButton", "AXSlider"}
# doing these twice to the same element with the same text changes nothing: a repeat is dropped (typing into the
# focus or appending adds the text again: a second line of the same words is a real step)
IDEMPOTENT_KINDS = {"type", "select"}
# a key, a scroll or typing into the focus acts on the page or the field, which the element list does not show: an
# unchanged list says nothing about them, so they are never dropped for "nothing changed" (runs 20261218-104655,
# -112345: a second line of the same words and a second press down were dropped)
BLIND_KINDS = {"key", "scroll", "type"}


def texts_of(el: Element) -> list[str]:
    """The texts that name an element: an input's label (its caption; its value is what is in it), else its label
    or value."""
    texts = [el.label] if el.role in INPUT_ROLES else [el.label, el.value]
    return [" ".join(t.split()) for t in texts if t and t.strip()]


def shows_text(el: Element, label: str) -> bool:
    want = " ".join(label.split()).lower()
    return any(t.lower() == want for t in texts_of(el))


# What each kind of action can act on: a label resolves to those first, so a form's caption and its field, which
# share a text, resolve to the field without asking for a number.
ACTS_ON = {"type": TEXT_INPUT_ROLES, "select": CHOICE_ROLES | {"AXComboBox", "AXList", "AXMenuButton"},
           "adjust": {"AXSlider", "AXIncrementor"}}


def matching(obs: Read, label: str) -> list[Element]:
    """The elements whose text matches a label: exact first, then any case, then a text that starts with it."""
    want = " ".join(label.split())
    named = [(e, texts_of(e)) for e in obs.elements]
    for match in (lambda t: t == want, lambda t: t.lower() == want.lower(),
                  lambda t: t.lower().startswith(want.lower())):
        hits = [e for e, texts in named if any(match(t) for t in texts)]
        if hits:
            return hits
    return []


def captioned(obs: Read, caption: Element, roles: set) -> Element | None:
    """The control a caption names when the control has no label of its own: on the same row to its right, or
    directly below it, nearest first."""
    cx, cy = caption.center
    best, best_d = None, None
    for e in obs.elements:
        if e.role not in roles or e.label.strip():
            continue
        ex, ey = e.center
        same_row = abs(ey - cy) <= max(caption.h, e.h) / 2 and e.x >= caption.x
        below = 0 <= e.y - (caption.y + caption.h) <= 60 and e.x < caption.x + caption.w and caption.x < e.x + e.w
        if same_row or below:
            d = (ex - cx) ** 2 + (ey - cy) ** 2
            if best_d is None or d < best_d:
                best, best_d = e, d
    return best


def labelled(obs: Read, label: str, kind: str = "click") -> list[Element]:
    """The elements a label names for this kind of action: those it can act on (fields for type, pop-ups for
    select, pressable elements for a click) before anything else; through a caption to an unlabelled control."""
    hits = matching(obs, label)
    roles = ACTS_ON.get(kind)
    if roles is None:  # click and its kin: pressable before static text
        pressable = [e for e in hits if e.interactive]
        return pressable or hits
    fitting = [e for e in hits if e.role in roles]
    if fitting:
        return fitting
    through = [c for c in (captioned(obs, h, roles) for h in hits) if c is not None]
    return list({c.id: c for c in through}.values()) or hits


def role_word(text: str) -> str:
    return "".join(text.split()).lower().removeprefix("ax")


def by_role(obs: Read, label: str, kind: str) -> list[Element]:
    """The elements a label names by their role when no text shows it: an empty text area has no label or value,
    so the model calls it "TextArea". For type, the window's one text input when the label names nothing."""
    want = role_word(label)
    hits = [e for e in obs.elements if role_word(e.role) == want]
    if not hits and kind == "type":
        inputs = [e for e in obs.elements if e.role in TEXT_INPUT_ROLES and e.enabled]
        hits = inputs if len(inputs) == 1 else []
    return hits


def by_label(item: Action, obs: Read) -> tuple[str, str]:
    """Point at a target by its text ("label"), the number only where text cannot do it: small models confuse
    neighbouring numbers. Returns (a note for WHAT YOU DID when the number was overruled, why it was not done);
    the action's element is set to the element the label names."""
    if not item.label or item.kind not in POINTER_KINDS | {"type", "select", "adjust"}:
        return "", ""
    named = obs.element(item.element) if item.element is not None else None
    hits = labelled(obs, item.label, item.kind)
    if not hits and (hits := by_role(obs, item.label, item.kind)) and item.kind == "type":
        # a document named by its role ("TextArea"): writing in it adds lines, never replaces what is there
        item.append = item.append or all(e.role == "AXTextArea" for e in hits)
    if named is not None and any(e.id == named.id for e in hits):
        return "", ""  # the number agrees with the label, or picks one of several that show it
    was = f'element {item.element} is "{(texts_of(named) or [""])[0][:40]}"' if named is not None else ""
    if len(hits) == 1:
        number, item.element = item.element, hits[0].id
        return (f" (you wrote element {number}, which is \"{(texts_of(named) or [''])[0][:40]}\")"
                if named is not None else ""), ""
    if not hits:
        return "", f'{was}, not "{item.label}"' if was else f'no element shows "{item.label}"'
    ids = ", ".join(f"[{e.id}]" for e in hits[:6])
    many = f'{len(hits)} elements show "{item.label}" ({ids}): add "element"'
    return "", f'{was}, not "{item.label}"; {many}' if was else many


# The narrow safety net for a bare number (no label): the reply's own plan names its next target ("Click 4, then
# Equals") and the number points at another element. Only a single short token (digits or one word) after
# click / press / tap / choose, only when exactly one element shows it, only for the reply's first action.
PLAN_TARGET = re.compile(r"\b(?:click|press|tap|choose)\s+(?:on\s+)?(?:the\s+)?[\"'“‘]?([A-Za-z0-9]+)[\"'”’]?"
                         r"(?=[\s,.;:!]|$)", re.IGNORECASE)


def plan_element(obs: Read, plan: str) -> Element | None:
    """The one element on screen that a plan's "click X" names, or None."""
    m = PLAN_TARGET.search(plan or "")
    if m is None:
        return None
    showing = [e for e in obs.elements if shows_text(e, m.group(1))]
    return showing[0] if len(showing) == 1 else None


def short_text(text: str, n: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def plan_conflict(item: Action, obs: Read, plan: str) -> str:
    """Why a bare element number contradicts the plan the same reply just wrote, or ""."""
    if item.label or item.element is None or item.kind not in POINTER_KINDS or not plan:
        return ""
    m = PLAN_TARGET.search(plan)
    named = obs.element(item.element)
    if m is None or named is None:
        return ""
    token = m.group(1)
    showing = [e for e in obs.elements if shows_text(e, token)]
    if len(showing) != 1 or showing[0].id == named.id or shows_text(named, token):
        return ""
    return (f'you wrote element {item.element}, which is "{(texts_of(named) or [""])[0][:40]}", but your plan says '
            f"{token}: give the label")


def state(obs: Read) -> tuple:
    return tuple((e.role, e.label, e.value) for e in obs.elements)


def shows(el: Element) -> str:
    """What identifies an element by its text: its label, or its value where the value is not something the user
    sets (an input's value changes when it is typed into, a square's when it is played)."""
    return el.label or ("" if el.role in INPUT_ROLES else el.value)


def found_again(view: Read, el: Element) -> Element | None:
    """`el` (from the planning read) on a newer read: same role and text, at the same place. Twins without text
    (empty squares) shift order as they fill in, so place decides, not order or id."""
    cx, cy = el.center
    twins = [e for e in view.elements if e.role == el.role and shows(e) == shows(el)]
    near = min(twins, key=lambda e: (e.center[0] - cx) ** 2 + (e.center[1] - cy) ** 2, default=None)
    if near is None or abs(near.center[0] - cx) > STAYS_PUT or abs(near.center[1] - cy) > STAYS_PUT:
        return None
    return near


def batch_broken(item: Action, planned: Read, view: Read, last_target: Element | None
                  ) -> tuple[str, Read]:
    """Why the next action of a reply must wait for a fresh look ("" if it can go ahead), and the read it was
    judged on."""
    appeared = {e.role for e in view.elements} - {e.role for e in planned.elements}
    if appeared & DIALOG_ROLES or abs(len(view.elements) - len(planned.elements)) > DIALOG_NEW_ELEMENTS:
        return "something new appeared on screen", view
    if last_target is not None and found_again(view, last_target) is None:
        return "the last action changed what it acted on", view
    if item.element is not None:
        target = planned.element(item.element)  # None: never on screen, which the runner reports as not done
        if target is not None and found_again(view, target) is None:
            return f"[{item.element}] is no longer where it was", view
    return "", view


def poor(obs: Read, min_elements: int) -> bool:
    """(Almost) nothing readable inside the window or page: a canvas, a game."""
    content = obs.content if obs.content is not None else \
        sum(1 for e in obs.elements if e.role not in ("AXMenuBarItem", "AXMenuItem"))
    return content < min_elements


def where(el, obs: Read) -> str:
    if obs.geometry is None:
        return "its spot"
    x, y = obs.geometry.to_image(*el.center)
    return f"{x:.0f},{y:.0f}"


FIND_LIMIT = 12  # matches a find shows


def _own_title(e, read) -> str:
    """The title of the window the task works in, when it is one of its own (never a title of his windows)."""
    ww = getattr(e, "working", None)
    if ww is None or ww.number is None or ww.pid != read.pid or ww.number not in ww.mine:
        return ""
    return ww.title or ""
