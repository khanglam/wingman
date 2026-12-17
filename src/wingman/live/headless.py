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
from wingman.live.watching import start_watching
from wingman.memory import CapabilityStore, Memory, RunLog
from wingman.skills import SkillStore
from wingman.watchers import WatcherStore

FRONT_TIMEOUT = 10.0
STOP_GRACE = 5.0


class HeadlessError(RuntimeError):
    pass


class HeadlessAgent:
    def __init__(self, settings: Settings, model: str | None = None, home: Path | None = None,
                 confirm: Callable[[str, str], bool] | None = None, log: Callable[[str], None] = print,
                 shots_dir: Path | None = None, learn_timeout: float = 120.0, *, brain=None, observer=None,
                 executor=None, screen=None, control=None, clients: tuple | None = None, checkers: tuple | None = None,
                 frontmost: Callable[[], tuple[str, int | None]] | None = None, uncover=None, pixels=None,
                 speak: bool = False, watch: bool = True,
                 clock: Callable[[], float] = time.monotonic, poll: float = 0.1):
        """confirm: answers "may I do this risky action?"; default: deny (nobody is watching). speak: short
        replies aloud. watch: run your watchers (watchers.py) while it is up. The other keyword-only arguments
        replace the real desktop pieces (tests pass fakes)."""
        from wingman.author import checker_clients, role_clients
        from wingman.etiquette import ForegroundPolicy, UncoverPolicy, mac_executor
        from wingman.live.session import LiveSession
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
        self.shots_dir = shots_dir
        self._shots = 0
        self._runs = 0
        self._frontmost = frontmost or _real_frontmost

        brain = brain or _load_brain(reactive_profile(settings.profile(settings.live_model), settings.live_max_tokens),
                                     log)
        self._owns_desktop = control is None
        if control is None:
            from wingman.control import Control

            control = Control(moves_pause=False, takeover_pauses=False)
            if not control.start():
                log("⚠️  Input Monitoring is off: Esc Esc won't stop a run.")
        host_pid = None
        foreground = ForegroundPolicy(control)
        confirm = confirm or (lambda description, reason: False)
        if self._owns_desktop:
            confirm = control.confirm_via(confirm)  # answering its dialog is not you taking over
        if executor is None:
            from wingman.perception import host_app_pid
            from wingman.world import WindowPixelSource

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
        if checkers is None:  # fakes given for the roles: the checks fall back to the deliberate one
            checkers = (None, None) if clients is not None else checker_clients(settings, log)
        runner = ActionRunner(executor, confirm, settings.confirm, host_pid, log,
                              capabilities=CapabilityStore(settings.home))
        run_log = None
        if shots_dir is not None:
            Path(shots_dir).mkdir(parents=True, exist_ok=True)
            run_log = RunLog(Path(shots_dir) / "passes.jsonl")
        self.control, self.screen = control, screen
        self.session = LiveSession(settings, brain, screen, observer, runner, control, log=self.log, run_log=run_log,
                                   clock=clock, on_status=self._on_status, skills=SkillStore(settings.home),
                                   memory=Memory(settings.home), deliberate=deliberate, coder=coder,
                                   foreground=foreground, uncover=uncover, pixels=pixels, triager=checkers[0],
                                   verifier=checkers[1], say=Speaker(speak or settings.speak),
                                   watchers=WatcherStore(settings.home) if watch else None)
        self.watching = start_watching(self.session, self.session.watchers, speak=self.session.say) if watch \
            else None
        if frontmost is not None:
            self.session._frontmost = frontmost
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self.session.run_forever, args=(self._stop,), name="wingman-session",
                                        daemon=True)
        self._thread.start()
        log(f"brain: {brain.profile.name} · deliberate: {_name(deliberate)} · coder: {_name(coder)}")

    @property
    def model_name(self) -> str:
        return self.session.brain.profile.name

    def set_model(self, name: str) -> None:
        """Another reactive brain from the next pass on (raises KeyError for an unknown profile)."""
        profile = self.s.profile(name)
        brain = _load_brain(reactive_profile(profile, self.s.live_max_tokens), self.log)
        self.s.live_model = name
        self.session.brain = brain  # between tasks: no pass is running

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
        self.session.run_log = RunLog(keep / "run.jsonl")
        try:
            result = self._run(request, timeout, app)
        finally:
            self.session.run_log, self._kept = previous_log, None
        _write_attempts(keep)
        return {**result, "kept": str(keep)}

    def _run(self, request: str, timeout: float, app: str | None) -> dict:
        self._runs += 1
        if app:
            self._wait_front(app)
        sess, driver = self.session, self.session.skills
        if not self._wait(lambda: not sess.task_active and sess.events.empty(), STOP_GRACE):
            raise HeadlessError("the previous task is still running")
        sess.new_conversation()
        store = driver.skills
        before_skills = {s.name for s in store.all()} if store is not None else set()
        before = driver.finished
        started = self.clock()
        sess.submit_text(request)
        timed_out = not self._wait(lambda: driver.finished > before, timeout)
        if timed_out:
            self.log(f"⏱  no result after {timeout:.0f}s: stopping the task")
            sess.stop_task()
            self._wait(lambda: driver.finished > before, STOP_GRACE)
        if not sess.wait_for_learning(self.learn_timeout):
            self.log("⚠️  learning did not finish in time; skills or lessons from this run may be missing")
        score = driver.last_score if driver.finished > before else None
        after_skills = {s.name for s in store.all()} if store is not None else set()
        score = score or {}
        return {
            "passes": score.get("passes", 0), "actions": score.get("actions", 0),
            "method": score.get("method", "none"), "skill": score.get("skill"),
            "used_skills": score.get("used_skills", []), "used_saved_skill": bool(score.get("used_skills")),
            "fast_path": score.get("fast_path", False), "skills_saved": sorted(after_skills - before_skills),
            "success": bool(score.get("success", False)), "timed_out": timed_out,
            "seconds": score.get("seconds", round(self.clock() - started, 2)), "models": score.get("models", {}),
        }

    def trial(self, skill, request: str = "", timeout: float = 900.0, app: str | None = None):
        """One verified run of a skill version for `wingman practice` (SkillDriver.trial), on the session's thread,
        in the app in front (with `app`: once that app is in front). Stopped at the timeout."""
        if app:
            self._wait_front(app)
        sess = self.session
        if not self._wait(lambda: not sess.task_active and sess.events.empty(), STOP_GRACE):
            raise HeadlessError("the previous task is still running")
        sess.new_conversation()

        def run():
            sess.aim()
            return sess.skills.trial(skill, request)

        future = sess.call(run)
        try:
            return future.result(timeout)
        except TimeoutError:
            self.log(f"⏱  no result after {timeout:.0f}s: stopping the run")
            sess.stop_task()
            try:
                return future.result(STOP_GRACE)
            except TimeoutError:
                raise HeadlessError("the run did not stop") from None

    def close(self) -> None:
        self.session.runner.release_keys()
        if self.watching is not None:
            self.watching.stop(timeout=1.0)
        self._stop.set()
        self._thread.join(timeout=2.0)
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

    def _on_status(self, state: str, detail: str) -> None:
        if self.shots_dir is None or state not in ("watching", "done", "stopped", "idle"):
            return
        from wingman.live.screen_stream import grab_main_display

        self._shots += 1
        img, _, _ = grab_main_display()
        img.resize((img.width // 2, img.height // 2)).save(Path(self.shots_dir) / f"{self._shots:03d}-{state}.jpg",
                                                           quality=70)


def _write_attempts(keep: Path) -> None:
    """Each routine attempt in the run log, as a readable file: its code, then how it ended and why."""
    import json

    path = keep / "run.jsonl"
    if not path.exists():
        return
    attempts = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("event") == "routine_attempt":
            attempts.append(record)
    if not attempts:
        return
    folder = keep / "routines"
    folder.mkdir(exist_ok=True)
    for i, a in enumerate(attempts, start=1):
        header = [f"# goal: {a.get('goal', '')}", f"# ended: {a.get('ended', '')}"]
        header += [f"# problem: {line}" for line in str(a.get("problem") or "").splitlines()]
        header += [f"# {line}" for line in str(a.get("facts") or "").splitlines()]
        header += [f"# actions: {a.get('actions', 0)}, seconds: {a.get('seconds', 0)}, "
                   f"model seconds: {a.get('model_seconds', 0)}"]
        if a.get("finish") is not None or a.get("output_tokens") is not None:
            header += [f"# coder call: finish {a.get('finish')}, tokens in {a.get('input_tokens')} / out "
                       f"{a.get('output_tokens')}, {a.get('call_seconds')} s"]
        (folder / f"attempt-{i:02d}.py").write_text("\n".join(header) + "\n\n" + (a.get("code") or "") + "\n")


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


def _load_brain(profile, log):
    from wingman.live.brains import make_brain

    brain = make_brain(profile, log)
    if hasattr(brain, "load"):
        brain.load()
    return brain


def _name(client) -> str:
    return getattr(getattr(client, "profile", None), "name", None) or "none"
