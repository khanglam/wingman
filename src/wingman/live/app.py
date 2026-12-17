"""Wires the panel, push-to-talk, the brain, the live session and the safety pieces together.

Threads: AppKit main thread (panel) · session thread (passes, actions) · input watcher · screen capture ·
push-to-talk mic · model loading when you switch brains.
"""

from __future__ import annotations

import threading

from wingman.author import checker_clients, deep_coder_client, role_clients
from wingman.config import Settings
from wingman.control import Control
from wingman.etiquette import ForegroundPolicy, UncoverPolicy, mac_executor
from wingman.executor import DryRunExecutor
from wingman.live.brains import make_brain
from wingman.live.ears import Ears
from wingman.live.protocol import reactive_profile
from wingman.live.speech import Speaker
from wingman.live.watching import start_watching
from wingman.live.ptt import PushToTalk
from wingman.live.screen_stream import ScreenStream
from wingman.live.session import LiveSession
from wingman.memory import CapabilityStore, Memory
from wingman.perception import MacObserver, MacWindows, host_app_pid
from wingman.prefs import Prefs
from wingman.runner import ActionRunner
from wingman.skills import SkillStore
from wingman.watchers import WatcherStore
from wingman.world import WindowPixelSource
from wingman.talkkey import parse_talk_key


class ClickThrough:
    """Wraps an executor so the panel lets Wingman's clicks pass through to the app underneath. Everything else
    (select_option, key_down, capabilities, the driver, ...) goes straight to the executor."""

    def __init__(self, executor, panel):
        self.executor, self.panel = executor, panel

    def execute(self, action, point, pid=None, ref=None):
        self.panel.set_click_through(True)
        try:
            return self.executor.execute(action, point, pid=pid, ref=ref)
        finally:
            self.panel.set_click_through(False)

    def __getattr__(self, name):
        return getattr(self.executor, name)


def run_panel_app(s: Settings, model: str | None, dry_run: bool, confirm_flag: str | None = None,
                  say: bool = False, ui_choice: str | None = None) -> int:
    """The panel app. ui_choice (--ui) wins over prefs, which win over the config file's `ui`: "popover" (the
    menu-bar item with the task timeline and the marker) or "pill". Both get the same wiring below."""
    from wingman.live import panel as ui

    prefs = Prefs.load(s.home)
    try:
        talk_key = parse_talk_key(prefs.talk_key)
    except ValueError:
        talk_key = parse_talk_key("right_option")
    ask_mode = confirm_flag or prefs.confirm or s.confirm
    chosen = model or (prefs.live_model if prefs.live_model in s.models else None) or s.live_model
    profile = s.profile(chosen)

    kind = ui_choice or prefs.ui or s.ui
    mode = "dry_run" if dry_run else prefs.mode
    marker_on = s.marker if prefs.show_marker is None else prefs.show_marker

    ui.start_app()
    models = [(name, p.provider == "mlx-omni") for name, p in sorted(s.models.items())]
    if kind == "pill":
        panel = ui.Panel.alloc().initWithModels_current_askMode_talkLabel_showTranscript_(
            models, profile.name, ask_mode, talk_key.label, prefs.show_transcript)
    else:
        from wingman.live.popover import Popover

        panel = Popover.alloc().initWithModels_current_askMode_talkLabel_showTranscript_(
            models, profile.name, ask_mode, talk_key.label, prefs.show_transcript)
        panel._show_marker = marker_on
        panel.build(live=True, runs=s.home / "runs")
    panel._ui = kind
    panel.set_mode(mode, locked=dry_run)
    speaker = Speaker(say or s.speak or prefs.speak_replies)
    panel._speak_replies = speaker.enabled
    watch_store = WatcherStore(s.home)

    def log(line: str) -> None:
        print(line, flush=True)
        panel.append(line)

    control = Control(moves_pause=False, takeover_pauses=False)
    control.set_talk_key(talk_key)
    if not control.start():
        log("⚠️  Input Monitoring is off: Esc Esc, takeover-pause and the talk key won't work.")
    control.ui_owns = panel.ui_owns

    foreground = ForegroundPolicy(control)
    executor = DryRunExecutor(log) if dry_run else mac_executor(control, foreground)
    confirm = control.confirm_via(panel.ask_confirm)
    runner = ActionRunner(ClickThrough(executor, panel), confirm, ask_mode, host_app_pid(), log,
                          capabilities=CapabilityStore(s.home))
    runner.mode = mode
    uncover = UncoverPolicy(s.uncover_target, ask=confirm, foreground=foreground)

    screen = ScreenStream(fps=s.live_fps)
    screen.exclude_window_id = panel.capture_anchor()
    screen.start()

    ears = Ears(s.voice_model, log)
    ears.load_in_background()  # so every brain can hear you, not only omni
    session_box: dict = {}
    stop = threading.Event()

    def boot() -> None:
        panel.set_status("loading", "")
        brain = _load_brain(reactive_profile(profile, s.live_max_tokens), log)
        if brain is None:
            panel.set_status("error", f"could not load {profile.name}")
            return
        deliberate, coder = role_clients(s, log)
        triager, verifier = checker_clients(s, log)
        session = LiveSession(s, brain, screen, MacObserver(s.live_screenshot_width, s.max_elements), runner,
                              control, log=log, on_status=panel.set_status, ears=ears,
                              skills=SkillStore(s.home), memory=Memory(s.home), deliberate=deliberate, coder=coder,
                              coder_deep=deep_coder_client(s, log),
                              foreground=foreground, uncover=uncover, pixels=WindowPixelSource(), triager=triager,
                              verifier=verifier, say=speaker, watchers=watch_store, windows=MacWindows(),
                              on_event=panel.event)
        session_box["s"] = session
        session_box["watching"] = start_watching(session, watch_store, speak=speaker)
        panel.set_status("idle", "")
        log(f"Ready · brain: {profile.name} · hold {control.talk_key.label} to talk")
        session.run_forever(stop)

    def on_talk_press():
        sess = session_box.get("s")
        if sess is None:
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
        prefs.live_model = name
        prefs.save(s.home)

        def load():
            panel.set_status("loading", "")
            brain = _load_brain(reactive_profile(s.profile(name), s.live_max_tokens), log)
            if brain is None:
                panel.set_status("error", f"could not load {name}")
                return
            with_session(lambda x: x.set_brain(brain))

        threading.Thread(target=load, name="wingman-load", daemon=True).start()

    def set_ask_mode(mode: str) -> None:
        runner.confirm_mode = mode
        prefs.confirm = mode
        prefs.save(s.home)
        log(f"⚙️  ask before: {dict(risky='risky actions only', all='every action', never='never')[mode]}")

    def use_talk_key(key) -> None:
        control.set_talk_key(key)
        prefs.talk_key = key.to_str()
        prefs.save(s.home)
        panel.set_talk_label(key.label)
        log(f"⚙️  talk key: {key.label}")

    def record_talk_key() -> None:
        def got(key):
            if key is None:
                panel.set_status("idle", "")
            else:
                use_talk_key(key)
        control.record_talk_key(got)

    def transcript_toggled(on: bool) -> None:
        prefs.show_transcript = on
        prefs.save(s.home)

    def speak_toggled(on: bool) -> None:
        speaker.enabled = on
        prefs.speak_replies = on
        prefs.save(s.home)
        log(f"⚙️  speak replies: {'on' if on else 'off'}")

    def set_mode(new: str) -> None:
        if dry_run:
            log("⚙️  started with --dry-run: the mode stays Dry-run for this run")
            return
        runner.mode = new  # from the next action on, also mid-task
        prefs.mode = new
        prefs.save(s.home)
        panel.set_mode(new)
        log(f"⚙️  mode: {dict(dry_run='Dry-run', background='Background', drive='Drive')[new]}")

    def marker_toggled(on: bool) -> None:
        prefs.show_marker = on
        prefs.save(s.home)
        if hasattr(panel, "set_marker"):
            panel.set_marker(on)
        log(f"⚙️  marker: {'on' if on else 'off'}")

    def ui_chosen(choice: str) -> None:
        prefs.ui = choice
        prefs.save(s.home)
        log(f"⚙️  interface: {choice}, from the next launch")

    def quit_all() -> None:
        runner.release_keys()
        if "watching" in session_box:
            session_box["watching"].stop(timeout=1.0)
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
    panel.on_talk_key_preset = lambda name: use_talk_key(parse_talk_key(name))
    panel.on_record_talk_key = record_talk_key
    panel.on_transcript_toggled = transcript_toggled
    panel.on_speak_toggled = speak_toggled
    panel.on_mode = set_mode
    panel.on_marker_toggled = marker_toggled
    panel.on_ui_choice = ui_chosen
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
