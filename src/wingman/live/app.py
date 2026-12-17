"""Wires the panel, push-to-talk, the brain, the live session and the safety pieces together.

Threads: AppKit main thread (panel) · session thread (passes, actions) · input watcher · screen capture ·
push-to-talk mic · model loading when you switch brains.
"""

from __future__ import annotations

import threading
import time

from wingman.config import Settings
from wingman.control import Control
from wingman.executor import DryRunExecutor, MacExecutor
from wingman.live.brains import make_brain
from wingman.live.ptt import PushToTalk
from wingman.live.screen_stream import ScreenStream
from wingman.live.session import LiveSession
from wingman.memory import RunLog
from wingman.perception import MacObserver, host_app_pid
from wingman.runner import ActionRunner


class ClickThrough:
    """Wraps an executor so the panel lets Wingman's clicks pass through to the app underneath."""

    def __init__(self, executor, panel):
        self.executor, self.panel = executor, panel

    def execute(self, action, point):
        self.panel.set_click_through(True)
        try:
            self.executor.execute(action, point)
        finally:
            self.panel.set_click_through(False)

    def press_element(self, ref):
        return self.executor.press_element(ref)


def run_panel_app(s: Settings, model: str | None, dry_run: bool) -> int:
    from wingman.live import panel as ui

    ui.start_app()
    profile = s.profile(model or s.live_model)
    models = [(name, p.provider == "mlx-omni") for name, p in sorted(s.models.items())]
    panel = ui.Panel.alloc().initWithModels_current_askMode_(models, profile.name, s.confirm)

    def log(line: str) -> None:
        print(line, flush=True)
        panel.append(line)

    control = Control(moves_pause=False)
    if not control.start():
        log("⚠️  Input Monitoring is off: Esc Esc, takeover-pause and right-Option talk won't work.")
    control.ui_owns = panel.ui_owns

    executor = DryRunExecutor(log) if dry_run else MacExecutor(on_acting=control.mark_acting)
    runner = ActionRunner(ClickThrough(executor, panel), control.confirm_via(panel.ask_confirm), s.confirm,
                          host_app_pid(), log)

    screen = ScreenStream(fps=s.live_fps)
    screen.exclude_window_id = int(panel.window.windowNumber())
    screen.start()

    (s.home / "live").mkdir(parents=True, exist_ok=True)
    run_log = RunLog(s.home / "live" / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl")

    session_box: dict = {}
    stop = threading.Event()

    def boot() -> None:
        panel.set_status("loading", "")
        brain = _load_brain(profile, log)
        if brain is None:
            panel.set_status("error", f"could not load {profile.name}")
            return
        session = LiveSession(s, brain, screen, MacObserver(s.live_screenshot_width, s.max_elements), runner,
                              control, log=log, run_log=run_log, on_status=panel.set_status)
        session_box["s"] = session
        panel.set_status("idle", "")
        log(f"Ready · brain: {profile.name}" + ("" if brain.hears_audio else " (type only)"))
        session.run_forever(stop)

    def on_talk_press():
        sess = session_box.get("s")
        if sess is None:
            return
        if not sess.brain.hears_audio:
            log(f"🙉 {sess.brain.profile.name} can't hear; type instead, or pick an audio model (omni)")
            return
        panel.set_status("listening", "")
        ptt.press()

    def on_talk_release():
        if ptt.holding:
            ptt.release()
            panel.set_status("thinking", "")

    def with_session(fn):
        sess = session_box.get("s")
        if sess is not None:
            fn(sess)

    ptt = PushToTalk(
        on_start=lambda: with_session(lambda x: x.on_speech_start()),
        on_partial=lambda a: with_session(lambda x: x.on_speech_partial(a)),
        on_end=lambda a: with_session(lambda x: x.on_speech_end(a)),
        on_level=lambda lvl: panel.set_level(max(lvl, 0.02) if ptt.holding else 0.0),
    )

    def switch_model(name: str) -> None:
        def load():
            panel.set_status("loading", "")
            brain = _load_brain(s.profile(name), log)
            if brain is None:
                panel.set_status("error", f"could not load {name}")
                return
            with_session(lambda x: x.set_brain(brain))

        threading.Thread(target=load, name="wingman-load", daemon=True).start()

    def set_ask_mode(mode: str) -> None:
        runner.confirm_mode = mode
        log(f"⚙️  ask before: {dict(risky='risky actions', all='every action', never='nothing')[mode]}")

    def quit_all() -> None:
        stop.set()
        screen.stop()
        control.stop()
        ui.quit_app()

    panel.on_submit = lambda text: with_session(lambda x: x.submit_text(text))
    panel.on_stop = lambda: with_session(lambda x: x.stop_task())
    panel.on_resume = lambda: with_session(lambda x: x.resume())
    panel.on_model = switch_model
    panel.on_ask_mode = set_ask_mode
    panel.on_talk_press = on_talk_press
    panel.on_talk_release = on_talk_release
    panel.on_quit = quit_all
    control.on_talk_key = lambda down: on_talk_press() if down else on_talk_release()

    threading.Thread(target=boot, name="wingman-session", daemon=True).start()
    try:
        ui.run_app()
    finally:
        stop.set()
    return 0


def _load_brain(profile, log):
    try:
        brain = make_brain(profile, log)
        if hasattr(brain, "load"):
            brain.load()
        return brain
    except Exception as e:  # noqa: BLE001 - shown in the panel; the session keeps its previous brain
        log(f"❌ could not load {profile.name}: {e}")
        return None
