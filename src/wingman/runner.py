"""Runs one action safely. Shared by the step agent and the live session so both get the same guards:
Wingman's own terminal is off limits, risky actions need your OK, and targets are resolved from what is on
screen right now."""

from __future__ import annotations

import os
from typing import Callable

from wingman.actions import POINTER_KINDS, Action
from wingman.perception import Element, Observation
from wingman.safety import needs_confirmation

HOST_BLOCKED_KINDS = POINTER_KINDS | {"type", "key", "scroll"}
PRESSABLE_ROLES = {"AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuBarItem", "AXTab",
                   "AXTabButton", "AXDisclosureTriangle", "AXPopUpButton", "AXMenuButton"}


class ActionRunner:
    def __init__(self, executor, confirm: Callable[[str, str], bool], confirm_mode: str,
                 host_pid: int | None = None, log: Callable[[str], None] = print):
        self.executor = executor
        self.confirm = confirm
        self.confirm_mode = confirm_mode
        self.host_pid = host_pid
        self.log = log

    def run(self, action: Action, obs: Observation, coord_scale: int = 0) -> str:
        """Execute `action` against `obs`. Returns a short outcome for the model's history."""
        if coord_scale and action.x is not None and obs.geometry is not None:
            action.x = action.x * obs.geometry.image_w / coord_scale
            action.y = action.y * obs.geometry.image_h / coord_scale
        own = obs.pid is not None and obs.pid in (self.host_pid, os.getpid())
        if own and action.kind in HOST_BLOCKED_KINDS:
            problem = (f"{obs.app} is Wingman's own console, input there is blocked; "
                       "bring the target app to the front first (open_app)")
            self.log(f"    🛡  {problem}")
            return f"not done: {problem}"
        target, point, problem = resolve(action, obs)
        if problem:
            self.log(f"    ⚠️  {problem}")
            return f"not done: {problem}"

        reason = needs_confirmation(action, target, self.confirm_mode)
        if reason:
            self.log(f"    ✋ asking you to confirm ({reason})")
            if not self.confirm(action.describe() + (f" on {target.line()}" if target else ""), reason):
                self.log("    🚫 denied")
                return "the user DENIED this action; do not retry it, choose another way or finish"

        try:
            if action.kind == "click" and target is not None and target.role in PRESSABLE_ROLES \
                    and target.ref is not None and self.executor.press_element(target.ref):
                return "ok"  # pressed through Accessibility: no pointer, no focus, works in the background
            self.executor.execute(action, point, pid=obs.pid, ref=target.ref if target else None)
            return "ok"
        except Exception as e:  # noqa: BLE001 - report to the model, keep going
            self.log(f"    ⚠️  action failed: {e}")
            return f"error: {e}"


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
        return None, None, "coordinates need a screenshot; this model has no vision, use element ids"
    point = obs.geometry.to_points(action.x, action.y)
    return obs.element_at(*point), point, None
