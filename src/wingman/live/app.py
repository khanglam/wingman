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
from wingman.live.dictation import LiveWords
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
                  say: bool = False, ui_choice: str | None = None, notes: list[str] = ()) -> int:
    """The panel app, on settings from prefs.user_settings (Settings' models and roles already applied; `notes` are
    what loading them said, shown in the panel). ui_choice (--ui) wins over prefs, which win over the config file's
    `ui`: "popover" (the menu-bar item with the task timeline and the marker) or "pill". Both get the same wiring."""
    from wingman.live import panel as ui

    from wingman.model_list import can_fill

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
    models = [(name, p.provider == "mlx-omni") for name, p in sorted(s.models.items())
              if name not in prefs.hidden_models and can_fill(p, "reactive")]
    if kind == "pill":
        panel = ui.Panel.alloc().initWithModels_current_askMode_talkLabel_showTranscript_(
            models, profile.name, ask_mode, talk_key.label, prefs.show_transcript)
    else:
        from wingman.live.popover import Popover

        panel = Popover.alloc().initWithTalkLabel_(talk_key.label)
        panel._show_marker = marker_on
        panel.build(live=True)
    panel._ui = kind
    panel.set_mode(mode, locked=dry_run)
    speaker = Speaker(say or s.speak or prefs.speak_replies)
    panel._speak_replies = speaker.enabled
    watch_store = WatcherStore(s.home)

    def log(line: str) -> None:
        print(line, flush=True)
        panel.append(line)

    for note in notes:
        log(f"⚙️  {note}")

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
        from wingman.live.ongoing import load_state

        saved = load_state(s.home)
        if saved is not None:
            log(f"⏯  An unfinished long task: {saved.get('goal')}. Type “resume” to carry on with it.")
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
        words=LiveWords(panel.dictate, log) if hasattr(panel, "dictate") else None,
    )
    if ptt.words is not None:
        ptt.words.prepare_in_background()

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

    def apply_mode() -> None:
        new = "dry_run" if dry_run else prefs.mode
        runner.mode = new  # from the next action on, also mid-task
        panel.set_mode(new, locked=dry_run)

    def apply_roles() -> None:
        """The Careful brain / Coder changed in Settings: new clients, used from their next call."""
        deliberate, coder = role_clients(s, log)
        triager, verifier = checker_clients(s, log)

        def swap(sess):
            from wingman.live.skill_driver import stoppable

            k = sess.skills
            k.deliberate, k.coder = deliberate, coder or deliberate
            k.verifier = stoppable(verifier) or deliberate
            k.triager = stoppable(triager) or deliberate or coder
        with_session(swap)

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
        if "s" in session_box and session_box["s"].keep_awake is not None:
            session_box["s"].keep_awake.release()  # macOS would drop it with the process anyway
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
    panel.on_marker_toggled = marker_toggled
    panel.on_ui_choice = ui_chosen

    from wingman.live.settings_window import SettingsWindow

    actions = SettingsActions(s, prefs, runner, control, speaker, panel, dry_run, log)
    actions.on_role_live = switch_model
    actions.on_roles_changed = lambda: threading.Thread(target=apply_roles, name="wingman-roles", daemon=True).start()
    actions.on_mode = apply_mode
    actions.on_confirm = set_ask_mode
    actions.on_speak = speak_toggled
    actions.on_marker = marker_toggled
    actions.on_ui = ui_chosen
    actions.on_talk_preset = lambda name: use_talk_key(parse_talk_key(name))
    actions.on_record_talk_key = record_talk_key
    actions.on_quit = quit_all
    actions.task_running = lambda: any(getattr(x, "task_active", False) and x.brain.profile.local
                                       for x in [session_box.get("s")] if x is not None)
    settings_window = SettingsWindow.alloc().initWithActions_(actions)
    panel.on_settings = lambda: settings_window.show()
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


ROLE_WORDS = {"deliberate": "careful brain", "coder": "coder", "triage": "deciding", "verify": "checking"}


class SettingsActions:
    """What the Settings window reads and changes: the prefs (saved at once) and the running pieces they steer."""

    def __init__(self, s: Settings, prefs: Prefs, runner, control, speaker, panel, dry_run_locked: bool, log):
        from wingman.live.panel import TALK_PRESETS

        self.settings, self.prefs, self.runner, self.control = s, prefs, runner, control
        self.speaker, self.panel, self.dry_run_locked, self.log = speaker, panel, dry_run_locked, log
        self.talk_presets = TALK_PRESETS
        noop = lambda *a: None  # noqa: E731
        self.on_role_live = self.on_roles_changed = self.on_mode = self.on_confirm = noop
        self.on_speak = self.on_marker = self.on_ui = self.on_talk_preset = noop
        self.on_record_talk_key = self.on_quit = noop
        self.task_running = lambda: False  # a task is running on a model on this Mac (pulling would slow it)

    # what the window shows
    @property
    def confirm_mode(self) -> str:
        return self.runner.confirm_mode

    @property
    def dry_run(self) -> bool:
        return self.runner.mode == "dry_run"

    @property
    def talk_label(self) -> str:
        return self.control.talk_key.label

    @property
    def speak(self) -> bool:
        return self.speaker.enabled

    @property
    def marker_on(self) -> bool:
        return bool(getattr(self.panel, "_show_marker", False))

    # what it changes
    def set_role(self, role: str, value: str) -> None:
        from wingman.settings_model import ROLE_SETTING, SAME_AS

        if role == "advisor":
            self.prefs.advisor_model = value
            self.prefs.save(self.settings.home)
            self.log(f"⚙️  advisor: {value or 'none'}")
            return
        if not (value in self.settings.models or (value == "" and role in SAME_AS)):
            return
        if role == "reactive":
            self.on_role_live(value)  # saves prefs.live_model and loads the brain
            return
        setattr(self.prefs, ROLE_SETTING[role], value)
        setattr(self.settings, ROLE_SETTING[role], value)
        self.prefs.save(self.settings.home)
        self.log(f"⚙️  {ROLE_WORDS[role]}: {value or SAME_AS[role].lower()}")
        self.on_roles_changed()

    def add_model(self, name: str, spec: dict) -> str:
        """Add a model to the list, or change one added in Settings. "" or what is wrong. A changed model that fills
        a role is used from its next call (the Everyday brain is reloaded)."""
        from wingman import model_list

        replacing = name in self.prefs.models
        problem = model_list.add(self.settings, self.prefs, name, spec)
        if problem:
            return problem
        self.prefs.save(self.settings.home)
        self.log(f"⚙️  model {'changed' if replacing else 'added'}: {name} ({spec.get('provider')} {spec.get('model')})")
        if replacing:
            self._reload_users(name)
        return ""

    def remove_model(self, name: str) -> str:
        """Remove a model added in Settings, or hide a built-in / config one. "" or why it cannot be (in use)."""
        from wingman import model_list

        added = name in self.prefs.models
        problem = model_list.remove(self.settings, self.prefs, name)
        if problem:
            return problem
        self.prefs.save(self.settings.home)
        self.log(f"⚙️  model {'removed' if added else 'hidden'}: {name}")
        return ""

    def unhide_model(self, name: str) -> None:
        from wingman import model_list

        model_list.unhide(self.prefs, name)
        self.prefs.save(self.settings.home)

    def edit_model(self, name: str, values: dict) -> str:
        """Edit a built-in or config model (an override kept in prefs). "" or what is wrong."""
        from wingman import model_list

        problem = model_list.edit(self.settings, self.prefs, name, values)
        if problem:
            return problem
        self.prefs.save(self.settings.home)
        self.log(f"⚙️  model edited: {name}")
        self._reload_users(name)
        return ""

    def reset_model(self, name: str) -> None:
        from wingman import model_list

        model_list.reset(self.settings, self.prefs, name)
        self.prefs.save(self.settings.home)
        self.log(f"⚙️  model reset to the config file: {name}")
        self._reload_users(name)

    @property
    def ollama_base(self) -> str:
        return next((p.base_url for p in self.settings.models.values()
                     if p.provider == "ollama" and "localhost" in p.base_url), "http://localhost:11434")

    def delete_plan(self, tag: str, size: int):
        from wingman import ollama_local

        return ollama_local.plan_delete(tag, size, self.settings, self.prefs)

    def delete_local(self, tag: str, size: int) -> str:
        """Delete a local Ollama model from disk (after the confirmation sheet). "" or what went wrong; refused while
        a role uses it."""
        from wingman import ollama_local
        from wingman.settings_model import delete_words

        plan = self.delete_plan(tag, size)
        if plan.blocked:
            return delete_words(plan)[1]
        problem = ollama_local.delete(tag, self.ollama_base)
        if not problem:
            self.log(f"⚙️  deleted from disk: {tag}")
        return problem

    def _reload_users(self, name: str) -> None:
        s = self.settings
        if s.live_model == name:
            self.on_role_live(name)
        if name in (s.deliberate_model, s.coder_model, s.triage_model, s.verify_model):
            self.on_roles_changed()

    def set_pref(self, name: str, value) -> None:
        p = self.prefs
        if name in ("advisor_enabled", "advisor_when", "advisor_view"):
            setattr(p, name, value)
            p.save(self.settings.home)
        elif name == "cursor":
            p.cursor = value
            p.save(self.settings.home)
            self.on_mode()
            self.log(f"⚙️  use my cursor and keyboard: {'never' if value == 'never' else 'when nothing else works'}")
        elif name == "dry_run" and not self.dry_run_locked:
            p.dry_run = bool(value)
            p.save(self.settings.home)
            self.on_mode()
            self.log(f"⚙️  dry run: {'on' if value else 'off'}")
        elif name == "confirm":
            self.on_confirm(value)
        elif name == "speak":
            self.on_speak(bool(value))
        elif name == "marker":
            self.on_marker(bool(value))
        elif name == "ui":
            self.on_ui(value)
        elif name == "talk_key" and value:
            self.on_talk_preset(value)

    def test(self, role: str) -> tuple[bool, str]:
        from wingman.settings_model import current_role, test_advisor, test_model

        if role == "advisor":
            name = self.prefs.advisor_model
            if not name:
                return False, "No advisor model is chosen."
            if name not in self.settings.models:  # a "provider:model" preset: the list's entry for it, if any
                from wingman import advisor

                preset = advisor.profile_for(name, self.settings)
                name = next((n for n, p in self.settings.models.items() if preset is not None
                             and (p.key_provider, p.model) == (preset.key_provider, preset.model)), name)
                if name not in self.settings.models:
                    return test_advisor(name, self.settings)
        else:
            name = current_role(self.settings, role)
            if not name:
                role = "reactive" if role == "triage" else "deliberate"
                name = current_role(self.settings, role)
        profile = self.settings.models.get(name)
        if profile is None:
            return False, "No model is chosen for this role."
        if profile.provider == "mlx-omni":
            return False, "This model runs only inside the live session; it cannot be tested here."
        ok, words, sees = test_model(profile)
        if sees and not profile.vision:
            self.set_sees_images(name)
            words += " “Sees images” is now on for it."
        return ok, words

    def set_sees_images(self, name: str) -> None:
        """The Test found that a model entered as text only reads images: its entry says so from now on (an added
        model's own entry, else an edit of the built-in / config one)."""
        from wingman import model_list

        s, prefs = self.settings, self.prefs
        if name in prefs.models:
            model_list.add(s, prefs, name, {**prefs.models[name], "vision": True})
        else:
            model_list.edit(s, prefs, name, {**model_list.editable(s.models[name]), "vision": True})
        prefs.save(s.home)
        self.log(f"⚙️  {name} sees images (found by the Test)")

    def keys_changed(self, provider: str) -> None:
        from wingman import secrets

        self.log(f"⚙️  {secrets.PROVIDERS[provider].label} key: {'saved' if secrets.has(provider) else 'removed'}")

    def record_talk_key(self) -> None:
        self.panel.begin_record_talk_key()
        self.on_record_talk_key()

    def quit(self) -> None:
        self.on_quit()
