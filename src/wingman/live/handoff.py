"""A real-time phase inside a step task: the Planner hands the working window to the Reactive model and takes it back.

The Planner writes {"action": "react", "instruction": ..., "keys": [...], "until": ..., "seconds": N}. The engine's one
loop (Engine.run) then runs the Reactive model on the task's working window with that instruction and only those
keys, supervised by supervise.Supervisor in phase mode (its looks every check_s judge `until`). The phase ends at the
cap, when a look sees `until`, when the supervisor gives up, or on a stop / new input; keys are released and the step
loop gets one line in its history. The Reactive model is loaded on the first phase and stays loaded for the task.
"""

from __future__ import annotations

from wingman.live.protocol import React
from wingman.live.supervise import Supervisor

WHY = {"cap": "the {cap:g} s cap was reached", "stopped": "you stopped it", "new input": "you said something new",
       "paused": "you took over", "ended": "the task ended", "cursor": "you took the cursor back"}


def react_phase(e, item: React) -> int:
    """Run one phase; returns the Reactive model's actions in it."""
    from wingman.live.reactive import make_reactive_model, phase_keys, use_keys
    from wingman.perception import app_name_for

    if e.target_pid is None:
        e.recent.append("react -> not done: no window to work in")
        return 0
    try:
        if e.reactive is None:  # first use in this session: made here, loaded by Engine.run (_open_brain), kept
            e.attach_reactive(make_reactive_model(e.s))
    except Exception as ex:  # noqa: BLE001 - no fast model: the Planner carries on step by step
        e.recent.append(f"react -> not done: the fast model could not start ({ex}); carry on step by step")
        return 0
    brain, keys = e.reactive, phase_keys(item.keys)
    sup = Supervisor(e, e.task_no)
    sup.phase, sup.instruction, sup.until = True, item.instruction, item.until
    e._sup, e._phase_keys = sup, keys
    use_keys(brain, keys)
    started = e.clock()
    e.record({"event": "react_phase", "stage": "start", "instruction": item.instruction, "keys": list(keys),
              "until": item.until, "seconds": item.seconds})
    e.log(f"⚡ real-time phase ({item.seconds:g} s max): {item.instruction}" + (f" · keys {', '.join(keys)}"
                                                                                if keys else ""))

    def stop() -> str:
        if sup.ended:
            return "supervisor"
        return "cap" if e.clock() - started >= item.seconds else ""

    reason = ""
    try:
        reason = e.run(item.instruction, e.target_pid, app=app_name_for(e.target_pid) or "", title=e.target_title,
                       should_stop=stop, brain=brain)
    except Exception as ex:  # noqa: BLE001 - a phase that cannot run ends with the reason; the Planner decides
        reason = f"it could not run: {ex}"
    finally:
        use_keys(brain, ())
        e._phase_keys, e._sup = (), None
        e.runner.release_keys()
    why = sup.ended or (WHY["cap"].format(cap=item.seconds) if reason == "cap" else
                        WHY.get(reason, reason or "it stopped"))
    line = (f"real-time phase ended after {e.clock() - started:.0f} s: {why} "
            f"({sup.actions} actions by the fast model)")
    e.recent.append(line)
    e.log(f"⚡ {line}")
    e.record({"event": "react_phase", "stage": "end", "reason": reason, "why": why, "actions": sup.actions})
    return sup.actions
