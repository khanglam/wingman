"""A live session without the panel: give it a request, get back what happened. For scripts and the benchmark.

Everything slow to set up (the brain, the input watcher, screen capture, the slow models) is built once; each
`run()` then starts a fresh conversation, hands the request over as if typed, waits for the task to end (or
stops it at the timeout), waits for background learning to finish, and returns the session's own record of the
task: how it was done, whether a saved skill was used, what it believed the outcome was.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable

from wingman.config import Settings
from wingman.live.protocol import reactive_profile
from wingman.live.speech import Speaker
from wingman.memory import CapabilityStore, Memory, RunLog
from wingman.runs import write_attempts as _write_attempts
from wingman.skills import SkillStore

FRONT_TIMEOUT = 10.0
STOP_GRACE = 5.0
FLUSH_S = 3.0  # s: on closing (a signal included), how long queued learning may still run
HANDOVER = 5.0  # s: how long a request may wait for the session to take it up


class HeadlessError(RuntimeError):
    pass


class HeadlessAgent:
    def __init__(self, settings: Settings, model: str | None = None, home: Path | None = None,
                 confirm: Callable[[str, str], bool] | None = None, log: Callable[[str], None] = print,
                 learn_timeout: float = 120.0, *, brain=None, observer=None,
                 executor=None, screen=None, control=None, clients: tuple | None = None, checkers: tuple | None = None,
                 frontmost: Callable[[], tuple[str, int | None]] | None = None, uncover=None, pixels=None,
                 speak: bool = False, deep=None, windows=None, reactive=None,
                 clock: Callable[[], float] = time.monotonic, poll: float = 0.1):
        """confirm: answers "may I do this risky action?"; default: deny (nobody is watching). speak: short
        replies aloud. The other keyword-only arguments replace the real desktop pieces (tests pass fakes)."""
        from wingman.author import checker_clients, deep_coder_client, role_clients
        from wingman.etiquette import ForegroundPolicy, UncoverPolicy, mac_executor
        from wingman.live.engine import Engine, attach_engine
        from wingman.runner import ActionRunner

        self.s = settings
        if model:
            settings.profile(model)
            settings.live_model = model
        if home is not None:
            settings.home = Path(home)
        self._user_log = log
        self._kept: Path | None = None  # while a run keeps its artifacts: their folder
        self.clock = clock
        self.poll = poll
        self.learn_timeout = learn_timeout
        self._runs = 0
        self._frontmost = frontmost or _real_frontmost

        if brain is None:
            from wingman.live.brains import make_brain

            brain = make_brain(reactive_profile(settings.profile(settings.live_model), settings.live_max_tokens))
        self._owns_desktop = control is None
        if control is None:
            from wingman.control import INPUT_MONITORING_OFF, Control

            control = Control(moves_pause=False, takeover_pauses=False)
            if not control.start():
                log("⚠️  " + INPUT_MONITORING_OFF.format(also=""))
        host_pid = None
        foreground = ForegroundPolicy(control)
        confirm = confirm or (lambda description, reason: False)
        if self._owns_desktop:
            confirm = control.confirm_via(confirm)  # answering its dialog is not you taking over
        desktop = None  # with fakes for the desktop: their one window, as given
        if executor is None:
            from wingman.live.working_window import MacDesktop
            from wingman.perception import MacWindows, host_app_pid
            from wingman.world import WindowPixelSource

            windows = windows or MacWindows()
            desktop = MacDesktop()  # each task's working window, pinned by number

            executor, host_pid = mac_executor(control, foreground), host_app_pid()
            uncover = uncover or UncoverPolicy(settings.uncover_target, ask=confirm, foreground=foreground)
            pixels = pixels or WindowPixelSource()
        if screen is None:
            from wingman.live.screen_stream import ScreenStream

            screen = ScreenStream(fps=settings.live_fps).start()
            problem = first_frame_problem(screen)
            if problem:
                raise HeadlessError(problem)
        if observer is None:
            from wingman.perception import MacObserver

            observer = MacObserver(settings.live_screenshot_width, settings.max_elements)
        deliberate, coder = clients if clients is not None else role_clients(settings, log)
        if deep is None and clients is None:  # fakes given for the roles: no deep coder unless given too
            deep = deep_coder_client(settings, log)
        if checkers is None:  # fakes given for the roles: the checks fall back to the deliberate one
            checkers = (None, None) if clients is not None else checker_clients(settings, log)
        runner = ActionRunner(executor, confirm, settings.confirm, host_pid, log,
                              capabilities=CapabilityStore(settings.home))
        self.control, self.screen = control, screen
        self.session = Engine(settings, brain, screen, observer, runner, control, log=self.log,
                              clock=clock, skills=SkillStore(settings.home),
                              memory=Memory(settings.home), deliberate=deliberate, coder=coder, coder_deep=deep,
                              windows=windows, desktop=desktop,
                              foreground=foreground, uncover=uncover, pixels=pixels, triager=checkers[0],
                              verifier=checkers[1], say=Speaker(speak or settings.speak))
        if frontmost is not None:
            self.session._frontmost = frontmost
        if settings.brain == "fast":
            attach_engine(self.session, settings, reactive)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self.session.run_forever, args=(self._stop,), name="wingman-session",
                                        daemon=True)
        self._thread.start()
        log(f"brain: {brain.profile.name} · deliberate: {_name(deliberate)} · coder: {_name(coder)}"
            + (f" (deep: {_name(deep)})" if deep is not None else ""))

    def runs_done(self) -> int:
        return self._runs

    def use_home(self, home: Path) -> None:
        """Learn into and read from another home from the next run on (a fresh one = nothing learned before)."""
        self.s.home = Path(home)
        self.session.skills.skills = SkillStore(self.s.home)
        self.session.skills.memory = Memory(self.s.home)

    def log(self, line: str) -> None:
        self._user_log(line)
        if self._kept is not None:
            try:
                with (self._kept / "agent.log").open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def run(self, request: str, timeout: float, app: str | None = None, keep: Path | None = None) -> dict:
        """Run one request to its end. With `app`, first wait for that app to be in front, so it is the one the
        session works in (the session targets the frontmost app when an instruction arrives). With `keep`, that
        folder gets the run's log lines (agent.log), its run log with every pass and routine attempt (run.jsonl)
        and each routine attempt's code (routines/)."""
        if keep is None:
            return self._run(request, timeout, app)
        keep = Path(keep)
        keep.mkdir(parents=True, exist_ok=True)
        previous_log, self._kept = self.session.run_log, keep
        pinned, self.session.pinned_log = self.session.pinned_log, True  # this folder, not one of its own
        self.session.run_log = RunLog(keep / "run.jsonl")
        try:
            result = self._run(request, timeout, app)
        except HeadlessError as e:  # said in the kept folder too, so it is not left empty
            self.log(f"⚠️  {e}")
            raise
        finally:
            self.session.run_log, self._kept, self.session.pinned_log = previous_log, None, pinned
        _write_attempts(keep)
        return {**result, "kept": str(keep)}

    def _run(self, request: str, timeout: float, app: str | None) -> dict:
        self._runs += 1
        if app:
            self._wait_front(app)
        sess, driver = self.session, self.session.skills
        if not self._wait(lambda: not sess.task_active and sess.inputs.empty(), STOP_GRACE):
            raise HeadlessError("the previous task is still running")
        pinned = sess.pin_target
        if app:  # the harness put this app's window in front for the run: it is pinned there (pointed, G1c)
            sess.pin_target = self._frontmost()[1]
        try:
            return self._run_pinned(request, timeout, sess, driver)
        finally:
            sess.pin_target = pinned

    def _run_pinned(self, request: str, timeout: float, sess, driver) -> dict:
        sess.new_conversation()
        store = driver.skills
        before_skills = {s.name for s in store.all()} if store is not None else set()
        before, taken, noted = driver.finished, sess.taken, driver.notes_only
        last_run = getattr(sess, "_run_no", 0)  # runs after this one are this request's
        started = self.clock()
        sess.submit_text(request)
        if not self._wait(lambda: sess.taken > taken or driver.notes_only > noted, HANDOVER):  # never report a
            # request nobody took up
            raise HeadlessError(f"the session did not take up the request within {HANDOVER:.0f}s: the previous task "
                                f"has not stopped (it is {sess.doing})")
        if driver.notes_only > noted and sess.taken == taken:  # only a note ("remember ..."): filed, nothing to run
            return {"passes": 0, "actions": 0, "method": "none", "skill": None, "used_skills": [],
                    "used_saved_skill": False, "fast_path": False, "skills_saved": [], "success": True,
                    "timed_out": False, "stopped": None, "seconds": round(self.clock() - started, 2), "models": {},
                    "dropped_actions": {}, "dropped_presses": 0, "spend": {}, "noted": driver.last_noted}
        timed_out = not self._wait(lambda: driver.finished > before, timeout)
        stopped = None
        if timed_out:
            self.log(f"⏱  no result after {timeout:.0f}s: stopping the task")
            sess.stop_task()
            stopped = self._wait(lambda: driver.finished > before and not sess.task_active, STOP_GRACE)
            if not stopped:
                self.log(f"⚠️  the task did not stop within {STOP_GRACE:.0f}s (it is {sess.doing})")
        if not sess.wait_for_learning(self.learn_timeout):
            self.log("⚠️  learning did not finish in time; skills or lessons from this run may be missing")
        score = driver.last_score if driver.finished > before else None
        after_skills = {s.name for s in store.all()} if store is not None else set()
        score = score or {}
        dropped = drops_of_runs(getattr(sess, "drops_by_run", {}), after=last_run)
        return {
            "passes": score.get("passes", 0), "actions": score.get("actions", 0),
            "method": score.get("method", "none"), "skill": score.get("skill"),
            "used_skills": score.get("used_skills", []), "used_saved_skill": bool(score.get("used_skills")),
            "fast_path": score.get("fast_path", False), "skills_saved": sorted(after_skills - before_skills),
            "success": bool(score.get("success", False)), "timed_out": timed_out, "stopped": stopped,
            "seconds": score.get("seconds", round(self.clock() - started, 2)), "models": score.get("models", {}),
            "dropped_actions": dropped, "dropped_presses": sum(dropped.get("key", {}).values()),
            "spend": dict(getattr(sess, "last_spend", None) or {}),  # the task's hosted spend (live/spend.py)
        }

    def stop(self) -> None:
        """End the task it is working on as finished: the bench calls it when the page reports the task finished, and
        that report is the task's confirmation (Engine.finish_task)."""
        self.session.finish_task("the page reported the task finished")

    def close(self) -> None:
        self.session.runner.release_keys()
        self.session.skills.flush(wait=FLUSH_S, why="Wingman was closed")  # a task cut short keeps what it confirmed
        if self.session.keep_awake is not None:
            self.session.keep_awake.release()
        self._stop.set()
        self._thread.join(timeout=2.0)
        if self.session.demo.active:  # never left watching your input
            self.session.demo.cancel("Wingman closed")
        if self._owns_desktop:
            self.control.stop()
        if hasattr(self.screen, "stop"):
            self.screen.stop()

    def _wait_front(self, app: str) -> None:
        if not self._wait(lambda: self._frontmost()[0].lower() == app.lower(), FRONT_TIMEOUT):
            name = self._frontmost()[0] or "nothing"
            raise HeadlessError(f"{app} did not come to the front within {FRONT_TIMEOUT:.0f}s ({name} is in front); "
                                "the request was not sent")

    def _wait(self, condition: Callable[[], bool], timeout: float) -> bool:
        deadline = self.clock() + timeout
        while not condition():
            if self.clock() >= deadline:
                return False
            time.sleep(self.poll)
        return True

def drops_of_runs(by_run: dict, after: int) -> dict:
    """A Reactive model's actions not acted on in the runs numbered above `after` ({kind: {reason: n}}, from
    Engine.drops_by_run): a late reply to an earlier request's run is counted there, never here."""
    out: dict = {}
    for run, kinds in list(by_run.items()):
        if run <= after:
            continue
        for kind, reasons in kinds.items():
            for why, n in reasons.items():
                out.setdefault(kind, {})[why] = out.get(kind, {}).get(why, 0) + n
    return out


def first_frame_problem(screen, timeout: float = 10.0, permitted=None) -> str:
    """"" once the screen stream delivers a frame (waiting twice), else why it did not, in words: the capture's own
    error, and the Screen Recording permission only when macOS says it is really off."""
    for _ in range(2):  # a transient failure at startup has been seen twice in a row, then never again
        if screen.wait_first_frame(timeout) is not None:
            return ""
    cause = getattr(screen, "last_error", "") or "the capture call returned nothing in time"
    message = f"no screen frames after {2 * timeout:.0f}s: {cause}"
    if not (permitted or _screen_recording_permitted)():
        message += (" (Screen Recording is off for this app: System Settings → Privacy & Security → "
                    "Screen Recording)")
    return message


def _screen_recording_permitted() -> bool:
    try:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:  # noqa: BLE001 - cannot tell: do not blame the permission
        return True


def _real_frontmost() -> tuple[str, int | None]:
    from wingman.perception import frontmost_app

    return frontmost_app()


def _name(client) -> str:
    return getattr(getattr(client, "profile", None), "name", None) or "none"
