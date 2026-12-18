"""Runs one action safely. Shared by the step agent, the live session and skills so all get the same guards:
Wingman's own terminal is off limits, risky actions need your OK, and targets are resolved from what is on
screen right now.

The executor decides how (background lane first, your cursor and keyboard only when nothing else can do it, see
lanes.py) and reports it in an Outcome; the outcome string says when your cursor or keyboard was used. The
runner also keeps the executor's per-app knowledge of which input methods work (CapabilityStore), so it is not
relearned every session, and marks a method as not working there when it keeps reporting success to no effect.

Modes (the panel's switch, `mode`): "drive" uses the real cursor and keyboard when nothing in the background can do
an action, with the etiquette in etiquette.py; "background" never does (the driver refuses what would need them and
the brain hears why); "dry_run" decides and reports each action, guards and all, and carries out none.
"""

from __future__ import annotations

import os
import time
from typing import Callable

from wingman.actions import POINTER_KINDS, Action
from wingman.control import WATCHER_OFF
from wingman.lanes import Outcome, Refused
from wingman.perception import TEXT_INPUT_ROLES, Element, Observation
from wingman.safety import human_check, needs_confirmation, plain_question

HOST_BLOCKED_KINDS = POINTER_KINDS | {"type", "key", "scroll", "select", "adjust", "key_down", "key_up", "click_at"}
# Where "it said it worked but nothing changed" points at the method, not at a no-op target: text that did not go
# in, a scroll that did not move, an option that was not chosen. A click on a disabled button or an occupied
# square legitimately changes nothing, so clicks are never marked.
NO_EFFECT_SUSPECT_KINDS = {"type", "scroll", "select"}
NO_EFFECT_STRIKES = 2
MODES = ("dry_run", "background", "drive")
DRY_RUN = "ok (dry run: not carried out)"
# Coordinates are read against the screenshot of the same look; a look sent without one (vision = "auto" sends one
# only when the elements are not enough) has nothing to map them to. The session sends one on the next look.
NO_SCREENSHOT = "coordinates need a screenshot, and this look had none; use an element id, or look again"
# The one line said when an action would answer a human-verification check; the task stops there (runner.stop).
HUMAN_CHECK = "That is {what}: those are for you. Please do it yourself, then tell me to carry on."
# A link with no words: never a target by its id (ad pages are full of them; one led to an ad and a Cloudflare check).
UNLABELED = ("element [{id}] is a link with no label: I do not click unnamed links by id; if it really is the one, "
             "give its position (x, y) on purpose")
# Actions that go somewhere on purpose. A click is not one: if the site changes after a click, that was not asked for.
NAVIGATING_KINDS = {"open_url", "open_app"}
BACK_KEYS = "cmd+["


# After the watcher-off line (control.WATCHER_OFF) was said once in a task: what to do instead, and the short line.
# What to do comes first: the model's history keeps only the start of each line (protocol.RECENT_CHARS).
WATCHER_OFF_INSTEAD = ("Use elements (their ids) and keys in the background, which need no cursor, or ask the user to "
                       "do this step")
WATCHER_OFF_AGAIN = ("Use an element (its id) or keys in the background, or ask the user: the input watcher is off "
                     "(said above), so not with the real cursor or keys")


def succeeded(outcome: str) -> bool:
    return outcome == "ok" or outcome.startswith("ok ")


class ActionRunner:
    def __init__(self, executor, confirm: Callable[[str, str], bool], confirm_mode: str,
                 host_pid: int | None = None, log: Callable[[str], None] = print, capabilities=None):
        """capabilities: a memory.CapabilityStore; loaded into the executor now, kept up to date after actions."""
        self.executor = executor
        self.confirm = confirm
        self.confirm_mode = confirm_mode
        self.host_pid = host_pid
        self.log = log
        self.capabilities = capabilities
        self.last: tuple[int | None, str, Outcome | None] | None = None  # (pid, app, outcome) of the last action
        self._strikes: dict[tuple[str, str, str], int] = {}
        self._saved: list | None = None
        self._observe: Callable[[int | None], Observation] | None = None  # for checking that typed text landed
        self.sleep: Callable[[float], None] = time.sleep
        # A last say before an action runs: (action, its target, the read it was planned on) -> why it must not run,
        # or "". The live session uses it to keep a task that had to set itself up off the user's own page.
        self.guard: Callable[[Action, Element | None, Observation], str] | None = None
        # After the guard, for an action that is carried out: why it must not go ("" when it may). The live session
        # asks him once before the first change to a window of his his request did not point at (live/yours.py).
        self.write_gate: Callable[[Action, Element | None, Observation], str] | None = None
        # The question the write gate would ask about an action, without asking ("" for none): a dry run says it.
        self.gate_asked = False  # the write gate asked about the action now running, and he said yes
        self.gate_question: Callable[[Action, Element | None, Observation], str] | None = None
        self._mode = "drive"
        self._reactive = False      # a Reactive run is on: ordinary actions stay on the background lane
        self._real_cursor = False   # the engine is making one click with the real cursor now
        self.detail: Callable[[str], None] = log  # how an action was done (the session sends it to agent.log only)
        self._typed: tuple[int | None, Element] | None = None  # (pid, field) when the last action typed into a field
        # Stops the task (the live app: the same as Esc Esc), with the line said: a human-verification check.
        self.stop: Callable[[str], None] | None = None
        # The address of the web area an element lies in (its frame: an iframe has its own), "" when unknown.
        self.frame_url: Callable[[Element], str] = _frame_url
        # After a click in a browser: (pid, the site before, what was clicked), checked against the next read.
        self._clicked: tuple[int | None, str, str] | None = None
        self._said: str = ""  # the last refusal logged: the same line again is not repeated
        self._noted: str = ""  # the last note on what a real click's check could not check (said when it changes)
        self._watcher_said = False  # the input watcher being off was said in this task (new_task)
        if capabilities is not None and hasattr(executor, "load_capabilities"):
            executor.load_capabilities(capabilities.load())
            self._saved = self._snapshot()

    @property
    def mode(self) -> str:
        return self._mode

    @mode.setter
    def mode(self, value: str) -> None:
        """Switch between MODES. Background mode is enforced where the lanes are chosen: the executor's driver."""
        if value not in MODES:
            raise ValueError(f"mode must be one of {MODES}, got {value!r}")
        self._mode = value
        self._apply_lane()

    def reactive_lane(self, on: bool) -> None:
        """A Reactive run starts (on) or ends: during it ordinary actions stay on the background lane, and the real
        cursor is only used through real_cursor_lane."""
        self._reactive = bool(on)
        self._apply_lane()

    def real_cursor_lane(self, on: bool) -> None:
        """The engine's one real-cursor click starts (on) or ends. Cursor use "Never" (Background mode) still wins."""
        self._real_cursor = bool(on)
        self._apply_lane()

    def _apply_lane(self) -> None:
        """The one place that sets the driver's background_only, from the current cursor setting (mode) and what the
        engine is doing now; nothing else writes it (tests/test_modes.py checks), so no saved copy can bring back a
        stale value."""
        driver = getattr(self.executor, "driver", None)
        if driver is not None and hasattr(driver, "background_only"):
            driver.background_only = self._mode == "background" or (self._reactive and not self._real_cursor)

    def run(self, action: Action, obs: Observation, coord_scale: int = 0) -> str:
        """Execute `action` against `obs`. Returns a short outcome for the model's history."""
        moved = self.notice(obs, action)
        if moved and action.kind not in NAVIGATING_KINDS:
            return f"not done: {moved}"  # planned on a page it was not meant to reach
        if coord_scale and action.x is not None and obs.geometry is not None:
            action.x = action.x * obs.geometry.image_w / coord_scale
            action.y = action.y * obs.geometry.image_h / coord_scale
        own = obs.pid is not None and obs.pid in (self.host_pid, os.getpid())
        if own and action.kind in HOST_BLOCKED_KINDS:
            problem = (f"{obs.app} is Wingman's own console, input there is blocked; "
                       "bring the target app to the front first (open_app)")
            self.log(f"    🛡  {problem}")
            return f"not done: {problem}"
        if action.kind == "click_at":  # a skill's click at a screen point (points, like el.x): no screenshot involved
            point = (float(action.x), float(action.y))
            target, problem = obs.element_at(*point), None
        else:
            target, point, problem = resolve(action, obs)
        if action.kind == "key" and "+" not in (action.keys or "") and target is None and not problem:
            target = self._typed_field(obs)  # a plain key (Return, Tab, down), not an app's shortcut
        if not problem and action.element is None and point is not None:
            problem = _browser_chrome_at(obs, point, target)
        if not problem and (challenge := self._human_check(action, target, obs)):
            line = HUMAN_CHECK.format(what=challenge)
            self.log(f"🛑 {line}")
            if self.stop is not None:
                self.stop(line)
            return f"not done: {challenge}; stop and ask the user to do it (never answer these yourself)"
        if (not problem and action.element is not None and target is not None and target.role == "AXLink"
                and action.kind in POINTER_KINDS and not (target.label or target.value).strip()):
            problem = UNLABELED.format(id=target.id)
        if not problem and self.guard is not None:
            problem = self.guard(action, target, obs) or None
        if problem:
            self.log(f"    ⚠️  {problem}")
            return f"not done: {problem}"

        reason = needs_confirmation(action, target, self.confirm_mode)
        if self._mode == "dry_run":  # every check above ran; nothing is carried out, so there is nothing to allow
            gate = self.gate_question(action, target, obs) if self.gate_question is not None else ""
            if gate == "refused":
                gate = "you said no to changes in that window"
            ask = f"; it would ask you first: {gate}" if gate else ""
            ask += f"; it would ask you first ({reason})" if reason else ""
            self.log(f"    🧪 dry run: would {action.describe()}" + (f" on {target.line()}" if target else "") + ask)
            self.last = None
            return DRY_RUN[:-1] + ask + ")"
        self.gate_asked = False  # the write gate's card, when it asks, answers the confirmation below too
        if self.write_gate is not None and (problem := self.write_gate(action, target, obs)):
            self.log(f"    🛡  {problem}")
            return f"not done: {problem}"
        if reason and not self.gate_asked:
            self.log(f"    ✋ asking you to confirm ({reason})")
            if not self.confirm(plain_question(action, target, obs.app), reason):
                self.log("    🚫 denied")
                return "the user DENIED this action; do not retry it, choose another way or finish"

        if action.kind != "wait":
            typed = action.kind == "type" and target is not None and target.role in TEXT_INPUT_ROLES
            self._typed = (obs.pid, target) if typed else None
        try:
            result = self._execute(action, target, point, obs.pid)
        except Refused as e:  # nothing was tried: wait or do something else, not an input method that failed
            self.last = (obs.pid, obs.app, e.outcome)
            if e.outcome.refused == "watcher" and str(e) == WATCHER_OFF:  # the long line once per task
                if self._watcher_said:
                    return f"not done: {WATCHER_OFF_AGAIN}"
                self._watcher_said = True
                self.log(f"    ⏸  not done: {e}")
                return f"not done: {WATCHER_OFF_INSTEAD}. {e}"
            self._say_once(f"    ⏸  not done: {e}")  # a Reactive model may be refused like this many times a second
            return f"not done: {e}"
        except Exception as e:  # noqa: BLE001 - report to the model, keep going
            self.last = None  # nothing to judge: the previous action's method must not take the blame
            self.log(f"    ⚠️  action failed: {e}")
            return f"error: {e}"
        self._said = ""
        outcome = result if isinstance(result, Outcome) else None
        self.last = (obs.pid, obs.app, outcome)
        if action.kind in POINTER_KINDS | {"click_at"} and (site := _site(obs)):
            what = (target.label or target.value or target.role.removeprefix("AX")) if target is not None else \
                "a point"
            self._clicked = (obs.pid, site, what[:60])
        self._save_capabilities(obs)
        problem = self._typed_check(action, target, obs, outcome)
        if problem:
            self.log(f"    ⚠️  {problem}")
            return problem
        if outcome is not None and outcome.took_over:
            self.detail(f"    ✋ used your cursor/keyboard ({outcome.method})")
            return f"ok (used your cursor/keyboard: {outcome.method})"
        return "ok"

    def notice(self, obs: Observation, action: Action | None = None) -> str:
        """A read after a click: did the click take the browser to another site? Then say so in one line and go Back
        (unless the next action navigates on purpose anyway), and return the line ("" when nothing moved). Called
        with every action; a loop may also call it with each new read to notice it sooner."""
        clicked, self._clicked = self._clicked, None
        if clicked is None or clicked[0] != obs.pid or obs.page is None:
            return ""
        now = _site(obs)
        if not now or _same_site(now, clicked[1]):
            if not now:
                self._clicked = clicked  # the address is not readable yet (a load): look at the next read
            return ""
        line = (f"clicking “{clicked[2]}” took the page from {clicked[1]} to {now}, and no action asked to go "
                "there")
        if action is not None and action.kind in NAVIGATING_KINDS:
            self.log(f"↩️  {line}")
            return line
        undone = self._back(obs)
        line += "; I went Back" if undone else "; going Back did not work"
        self.log(f"↩️  {line}")
        return line + ". Pick an element with a clear label on the page you meant"

    def new_task(self) -> None:
        """A task begins: what is said once per task is said again, and the input driver's back-off is over."""
        self._watcher_said = False
        driver = getattr(self.executor, "driver", None)
        if driver is not None and hasattr(driver, "new_task"):
            driver.new_task()

    def forget_click(self) -> None:
        """The last click is not checked against later reads (notice): the task ended, or you took over and may
        have gone elsewhere since, so a site change is not that click's doing."""
        self._clicked = None

    def _back(self, obs: Observation) -> bool:
        """Back, as an action like any other: through every check of run (Wingman's own console, a human check, the
        guard on your own pages, confirmation), so undoing a click never does what an action could not."""
        if self._mode == "dry_run":
            return False
        last, typed = self.last, self._typed  # what the action being checked did stays its own (effect, ActionEnd)
        try:
            return succeeded(self.run(Action("key", keys=BACK_KEYS), obs))
        finally:
            self.last, self._typed = last, typed

    def _human_check(self, action: Action, target: Element | None, obs: Observation) -> str:
        frame = ""
        if target is not None and obs.page is not None and target.ref is not None:
            try:
                frame = self.frame_url(target)
            except Exception:  # noqa: BLE001 - unknown frame: the words still count
                frame = ""
        return human_check(action, target, frame)

    def scroll_to(self, target: Element, obs: Observation) -> str:
        """Bring an element into view (the instant "find"), under the same guards as a scroll: never in Wingman's own
        console, and not on the user's own page while a task sets itself up."""
        action = Action("scroll", element=target.id)
        if obs.pid is not None and obs.pid in (self.host_pid, os.getpid()):
            return f"not done: {obs.app} is Wingman's own console"
        problem = self.guard(action, target, obs) if self.guard is not None else ""
        if problem:
            return f"not done: {problem}"
        if self._mode == "dry_run":
            self.log(f"    🧪 dry run: would scroll {target.line()} into view")
            return DRY_RUN
        if not hasattr(self.executor, "scroll_to"):
            return "not done: this executor cannot scroll to an element"
        try:
            result = self.executor.scroll_to(target.ref, pid=obs.pid)
        except Exception as e:  # noqa: BLE001 - reported, not raised
            return f"error: {e}"
        if isinstance(result, Outcome):
            self.last = (obs.pid, obs.app, result)
            return "ok" if result.ok else f"not done: {result.detail}"
        return "ok"

    def _say_once(self, line: str) -> None:
        """Log `line` unless it is the line logged last (cleared by an action carried out)."""
        if line != self._said:
            self._said = line
            self.log(line)

    def _note(self, line: str) -> None:
        if line != self._noted:
            self._noted = line
            self.log(f"    🖱 {line}")

    def _execute(self, action: Action, target: Element | None, point, pid: int | None):
        ref = target.ref if target else None
        k, ex = action.kind, self.executor
        driver = getattr(ex, "driver", None)
        if driver is not None and hasattr(driver, "on_note"):  # what a real click's check could not check
            driver.on_note = self._note
        if k == "click_at":
            if not hasattr(ex, "click_at"):
                raise RuntimeError("this executor cannot click at a point")
            result = ex.click_at(point, pid, action.button, action.count)
            if isinstance(result, Outcome) and result.refused:
                raise Refused(result)
            if isinstance(result, Outcome) and not result.ok:
                raise RuntimeError(f"could not click there: {result.detail}")
            return result
        if k in ("select", "adjust", "key_down", "key_up"):
            method = "select_option" if k == "select" else k
            if not hasattr(ex, method):
                raise RuntimeError(f"this executor cannot {k}")
            if k == "select":
                result = ex.select_option(ref, action.text or "", pid=pid)
            elif k == "adjust":
                result = ex.adjust(ref, action.dy or 0, pid=pid)
            else:
                result = getattr(ex, k)(action.keys or "", pid=pid, ref=ref)
            if isinstance(result, Outcome) and result.refused:
                raise Refused(result)
            if isinstance(result, Outcome) and not result.ok:
                raise RuntimeError(f"could not {k}: {result.detail}")
            return result
        if k == "key" and action.seconds and hasattr(ex, "key_down") and hasattr(ex, "key_up"):
            return self._hold(action, pid, ref)
        return ex.execute(action, point, pid=pid, ref=ref)

    def _hold(self, action: Action, pid: int | None, ref):
        """A key held down for action.seconds (released however the wait ends; lanes.HeldKeys releases it anyway
        after MAX_HOLD_S)."""
        ex = self.executor
        down = ex.key_down(action.keys or "", pid=pid, ref=ref)
        if isinstance(down, Outcome) and down.refused:
            raise Refused(down)
        if isinstance(down, Outcome) and not down.ok:
            raise RuntimeError(f"could not hold {action.keys}: {down.detail}")
        try:
            self.sleep(action.seconds or 0.0)
        finally:
            up = ex.key_up(action.keys or "", pid=pid, ref=ref)
        return down if isinstance(down, Outcome) else up

    def _typed_field(self, obs: Observation) -> Element | None:
        """The field the previous action typed into, as `obs` shows it: a key pressed right after typing is meant for
        that field (Return in an address bar), wherever the keyboard focus is. Setting a field's AXValue does not
        focus it, and keys posted to the app go to its focused element: in Chrome, Return after typing a URL into
        the address bar while the page had focus navigated 0 times in 6, and 6 in 6 aimed at the bar
        (docs/experiments.md, "Return after typing into the address bar")."""
        if self._typed is None or self._typed[0] != obs.pid:
            return None
        return _same_field(obs.elements, self._typed[1])

    @property
    def refused(self) -> str:
        """Why the last action was not attempted ("disabled", "read-only", "dialog"), or ""."""
        outcome = self.last[2] if self.last else None
        return getattr(outcome, "refused", "") or ""

    def check_typing_with(self, observe: Callable[[int | None], Observation]) -> None:
        """Read the app again after typing into a field, to confirm the text landed there."""
        self._observe = observe

    def _typed_check(self, action: Action, target: Element | None, obs: Observation,
                     outcome: Outcome | None) -> str | None:
        """After typing into a field: does the field now show the text? A method can report success and type into
        nothing (or into another window); the brain and the no-change logic must hear the truth."""
        if (action.kind != "type" or target is None or not action.text or target.role not in TEXT_INPUT_ROLES
                or getattr(target, "masked", target.role == "AXSecureTextField") or "\n" in action.text):
            return None
        verified = getattr(outcome, "verified", None)
        if verified is True:
            if outcome is not None:
                self._strikes.pop((outcome.bundle, "type", outcome.method), None)
            return None  # the executor read the field back and it holds the text
        field = None
        if self._observe is not None:
            self.sleep(0.1)
            try:
                after = self._observe(obs.pid)
            except Exception:  # noqa: BLE001 - cannot read it: go by the executor's verdict
                after = None
            field = _same_field(after.elements, target) if after else None
        if verified is None:
            if field is None or " ".join(action.text.split()).lower() in " ".join(field.value.split()).lower():
                return None  # nothing to compare (e.g. a new page), or it is there
        if outcome is not None and outcome.method and (bundle := outcome.bundle):
            # One mismatch is not saved as "broken in this app": a field can differ for its own reasons (a suggestion
            # it added, a page that reformats it). Saved after NO_EFFECT_STRIKES in a row, as for "no effect".
            key = (bundle, "type", outcome.method)
            self._strikes[key] = self._strikes.get(key, 0) + 1
            driver = getattr(self.executor, "driver", None)
            if driver is not None and self._strikes[key] >= NO_EFFECT_STRIKES:
                del self._strikes[key]
                cap = driver.mark_failed(bundle, "type", outcome.method)
                if self.capabilities is not None:
                    self.capabilities.merge([cap], {bundle: obs.app})
                    self._saved = self._snapshot()
        if field is None:
            return "typed, but the field does not show the text"
        shown = field.value if len(field.value) <= 60 else field.value[:59] + "…"
        return f"typed, but the field still shows {shown!r}"

    def release_keys(self) -> None:
        """Let go of every key a skill is holding down (stop, Esc Esc, end of a task)."""
        if hasattr(self.executor, "release_all_keys"):
            try:
                self.executor.release_all_keys()
            except Exception as e:  # noqa: BLE001 - never block a stop
                self.log(f"⚠️  could not release held keys: {e}")

    # ------------------------------------------------------------------ what works in which app

    def effect(self, changed: bool) -> None:
        """The session's verdict on the last action: did the app change? A method that reported success but did
        nothing, NO_EFFECT_STRIKES times in a row in the same app, is marked as not working there."""
        if self.last is None or self.last[2] is None:
            return
        pid, app, o = self.last
        if not o.ok or o.kind not in NO_EFFECT_SUSPECT_KINDS or not o.method or not o.bundle:
            return
        bundle = o.bundle
        key = (bundle, o.kind, o.method)
        if changed:
            self._strikes.pop(key, None)
            return
        self._strikes[key] = self._strikes.get(key, 0) + 1
        driver = getattr(self.executor, "driver", None)
        if self._strikes[key] < NO_EFFECT_STRIKES or driver is None:
            return
        del self._strikes[key]
        cap = driver.mark_failed(bundle, o.kind, o.method)
        self.log(f"📝 {app}: {o.method} reported success for {o.kind} but nothing changed; another way next time")
        if self.capabilities is not None:
            self.capabilities.merge([cap], {bundle: app})
            self._saved = self._snapshot()

    def _snapshot(self) -> list:
        caps = self.executor.capabilities() if hasattr(self.executor, "capabilities") else []
        return sorted((c.bundle, c.kind, c.method, c.ok) for c in caps)

    def _save_capabilities(self, obs: Observation) -> None:
        if self.capabilities is None or not hasattr(self.executor, "capabilities"):
            return
        now = self._snapshot()
        if now == self._saved:
            return
        bundle = self.last[2].bundle if self.last and self.last[2] is not None else ""
        try:
            self.capabilities.merge(self.executor.capabilities(), {bundle: obs.app} if bundle else {})
            self._saved = now
        except OSError as e:
            self.log(f"⚠️  could not save what works in {obs.app}: {e}")


def _site(obs: Observation) -> str:
    from wingman.lessons import site_of

    return site_of(obs) if obs.page is not None else ""


def _same_site(a: str, b: str) -> bool:
    """One site: equal, or one a subdomain of the other (www. is already dropped)."""
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def _frame_url(el: Element) -> str:
    """The address of the web area (page or iframe) an element lies in, from Accessibility; "" when it has none."""
    from wingman.perception import LIGHT_READ_TIMEOUT_S, _url_of, _web_area_above

    area = _web_area_above(el.ref, time.monotonic() + LIGHT_READ_TIMEOUT_S)
    return _url_of(area) if area is not None else ""


def _same_field(elements: list[Element], field: Element) -> Element | None:
    """`field` in a later read: the element with its role and label nearest to where it was."""
    twins = [e for e in elements if e.role == field.role and e.label == field.label]
    cx, cy = field.center
    return min(twins, key=lambda e: (e.center[0] - cx) ** 2 + (e.center[1] - cy) ** 2, default=None)


def _browser_chrome_at(obs: Observation, point: tuple[float, float], target: Element | None) -> str | None:
    """A point click on the browser's own UI that was left out of the list (bookmarks, extensions, profile): not
    the page the request is about, so refused."""
    hits = [e for e in getattr(obs, "hidden", []) if e.contains(*point)]
    hit = min(hits, key=lambda e: e.w * e.h, default=None)
    if hit is None or (target is not None and target.w * target.h < hit.w * hit.h):
        return None
    what = f'{hit.role.removeprefix("AX")} "{hit.label or hit.value}"'
    return (f"that point is the browser's own {what}, not the page; I only act in the page unless the request is "
            'about the browser itself (then look with {"action": "look", "full": true})')


def resolve(action: Action, obs: Observation) -> tuple[Element | None, tuple[float, float] | None, str | None]:
    """Find the element and screen point (in points) an action targets."""
    if not action.targets_screen:
        return None, None, None
    if action.element is not None:
        el = obs.element(action.element)
        if el is None:
            return None, None, f"element [{action.element}] is not on screen now"
        return el, el.center, None
    if obs.geometry is None:
        return None, None, NO_SCREENSHOT
    point = obs.geometry.to_points(action.x, action.y)
    return obs.element_at(*point), point, None
