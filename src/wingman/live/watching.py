"""Watchers (watchers.py) plugged into a live session: "tell me when X happens" and "when X happens, do Y".

The session provides what a watcher needs: a read-only World on an app (its observer and pixels, and a runner
that refuses every action), whether the agent is busy (no check runs while it acts), how to tell you (a macOS
notification, spoken too when spoken replies are on), and how to hand "then do Y" to the agent (as if typed).
Creating a watcher means coder calls, so it runs on the learner thread and the task does not wait for it.
"""

from __future__ import annotations

from typing import Callable

from wingman.world import Budget, World


class _LooksOnly:
    """The runner of a watcher's World: a check can never act."""

    def run(self, action, obs, coord_scale: int = 0) -> str:
        return "not done: a watcher only looks"


def world_for(session) -> Callable[[str], World | None]:
    """world_for(app) for WatcherRunner/create_watcher: a read-only World on `app` (a name, or a pid as text; ""
    = the app the session works in). None when that app is not running."""
    def make(app: str) -> World | None:
        app = (app or "").strip()
        if not app:
            pid = session.target_pid
        elif app.isdigit():
            pid = int(app)
        else:
            pid = session._pid_for_app(app)
            if pid is None:
                return None
        return World(session.observer, _LooksOnly(), pid=pid, log=lambda line: None, pixels=session.pixels,
                     budget=Budget(max_actions=0, max_seconds=0, stall_actions=0, stall_seconds=0))
    return make


def start_watching(session, store, speak: Callable[[str], None] | None = None, notify=None):
    """The background runner for `store`'s watchers, wired to `session`. Returns it, started; stop() it on exit."""
    from wingman.watchers import WatcherRunner, make_notifier

    runner = WatcherRunner(store, world_for(session), notify or make_notifier(speak=speak), submit=session.submit_text,
                           busy=lambda: session.task_active or session.demo.active
                           or session.control.executing.is_set(), log=session.log)
    return runner.start()


def create_in_background(session, store, coder, when: str, then: str | None, app: str) -> None:
    """Have the coder write and test the check on the learner thread; say how it went when it is done."""
    from wingman.watchers import create_watcher

    def job() -> None:
        made = create_watcher(when, then, app, coder=coder, world_for=world_for(session), store=store,
                              log=session.log)
        if made.watcher is not None:
            session._status("idle", f"watching: {when}")
            if made.true_now:
                session.log("👀 it already looks true, so it will tell you on its first check")
        else:
            session.log(f"⚠️  could not set up the watch for “{when}”: {made.problem}")
            session.say(f"I could not set up that watch: {made.problem}")

    session.skills.learner.submit(f"setting up the watch “{when}”", job)
