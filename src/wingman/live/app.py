"""Wires the panel, push-to-talk, the brain, the live session and the safety pieces together.

Threads: AppKit main thread (panel) · session thread (passes, actions) · input watcher · screen capture ·
push-to-talk mic · model loading when you switch brains.
"""

from __future__ import annotations

import threading

from wingman.author import checker_clients, deep_coder_client, role_clients
from wingman.config import Settings
from wingman.control import INPUT_MONITORING_OFF, Control
from wingman.etiquette import ForegroundPolicy, UncoverPolicy, mac_executor
from wingman.executor import DryRunExecutor
from wingman.live.brains import make_brain
from wingman.live.click_through import ClickThrough
from wingman.live.dictation import LiveWords
from wingman.live.ears import Ears
from wingman.live import events as ev
from wingman.live.log_text import LogFile, Renderers
from wingman.live.words import unmarked
from wingman.live.protocol import reactive_profile
from wingman.live.working_window import MacDesktop
from wingman.live.speech import Speaker
from wingman.live.ptt import PushToTalk
from wingman.live.screen_stream import ScreenStream
from wingman.live.engine import Engine, attach_engine
from wingman.memory import CapabilityStore, Memory
from wingman.perception import MacObserver, MacWindows, host_app_pid
from wingman.prefs import Prefs, panel_mode
from wingman.runner import ActionRunner
from wingman.skills import SkillStore
from wingman.world import WindowPixelSource
from wingman.talkkey import TALK_PRESETS, parse_talk_key


def run_panel_app(s: Settings, model: str | None, dry_run: bool, confirm_flag: str | None = None,
                  say: bool = False, notes: list[str] = ()) -> int:
    """The menu-bar popover app, on settings from prefs.user_settings (Settings' models and roles already applied;
    `notes` are what loading them said, shown in the panel)."""
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from PyObjCTools import AppHelper

    from wingman.live.drawing import TEXT_SCALE
    from wingman.live.popover import Popover

    prefs = Prefs.load(s.home)
    try:
        talk_key = parse_talk_key(prefs.talk_key)
    except ValueError:
        talk_key = parse_talk_key("right_option")
    ask_mode = confirm_flag or prefs.confirm or s.confirm
    chosen = model or (prefs.live_model if prefs.live_model in s.models else None) or s.live_model
    profile = s.profile(chosen)

    mode = panel_mode(s, prefs, dry_run)  # the config file's cursor use and Settings' together
    marker_on = s.marker if prefs.show_marker is None else prefs.show_marker

    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    panel = Popover.alloc().initWithTalkLabel_(talk_key.label)
    panel._show_marker = marker_on
    panel.scale = TEXT_SCALE.get(prefs.text_size, 1.0)
    panel.build(live=True)
    panel.restore_place(prefs.panel_detached, prefs.panel_frame)
    panel.set_mode(mode, locked=dry_run)

    def keep_place(detached: bool, frame) -> None:
        prefs.panel_detached, prefs.panel_frame = detached, frame
        prefs.save(s.home)

    panel.on_place = keep_place
    renderers = Renderers()  # the engine's one event stream -> the panel and agent.log
    log_file = LogFile()
    renderers.subscribe(panel.event)
    renderers.subscribe(log_file)
    speaker = Speaker(say or s.speak or prefs.speak_replies)
    panel._speak_replies = speaker.enabled

    def log(line: str) -> None:
        print(line, flush=True)
        log_file.note(line)  # what no event says (a pause, using your cursor, an error) is kept in agent.log

    for note in notes:
        log(f"⚙️  {note}")
    from wingman import net

    net.watch(log)  # before the first send to each cloud host: one line if its HTTPS is inspected on this network

    control = Control(moves_pause=False, takeover_pauses=False)
    control.set_talk_key(talk_key)
    if not control.start():
        off = "⚠️  " + INPUT_MONITORING_OFF.format(also=", takeover-pause and the talk key")
        renderers.publish(ev.Notice(what="input_monitoring", line=unmarked(off)))  # no engine yet: to the panel
        log(off)
    control.ui_owns = panel.ui_owns

    foreground = ForegroundPolicy(control)
    executor = DryRunExecutor(log) if dry_run else mac_executor(control, foreground)
    panel.last_typed = lambda: getattr(control, "last_typed", None)  # the card does not take a keystroke of his
    confirm = control.confirm_via(panel.ask_confirm)
    confirm.asks_him = True  # he answers the panel's card: his yes or no may be remembered (place._app_choice)
    click_through = ClickThrough(panel.set_click_through)  # Wingman's windows let its real-cursor actions through
    if hasattr(executor, "set_foreground_hooks"):  # the dry-run executor never uses the real cursor
        executor.set_foreground_hooks(click_through.engage, click_through.release)
    runner = ActionRunner(executor, confirm, ask_mode, host_app_pid(), log,
                          capabilities=CapabilityStore(s.home))
    runner.mode = mode
    uncover = UncoverPolicy(s.uncover_target, ask=confirm, foreground=foreground)

    screen = ScreenStream(fps=s.live_fps)
    screen.exclude_window_id = panel.capture_anchor()
    screen.start()

    ears = Ears(s.voice_model, log)
    ears.load_in_background()  # speech to text, ready before the first time you talk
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
        session = Engine(s, brain, screen, MacObserver(s.live_screenshot_width, s.max_elements), runner,
                         control, log=log, on_status=panel.set_status, ears=ears,
                         skills=SkillStore(s.home), memory=Memory(s.home), deliberate=deliberate, coder=coder,
                         coder_deep=deep_coder_client(s, log),
                         foreground=foreground, uncover=uncover, pixels=WindowPixelSource(), triager=triager,
                         verifier=verifier, say=speaker, windows=MacWindows(), desktop=MacDesktop(),
                         sink=renderers.publish)
        session.writes_agent_log = False  # agent.log is LogFile's: the events, plus the lines no event carries
        session.on_detail = log_file.note
        session_box["s"] = session
        if s.brain == "fast":
            attach_engine(session, s)
        panel.set_status("idle", "")
        log(f"Ready · brain: {profile.name} · hold {control.talk_key.label} to talk")
        from wingman.live.ongoing import load_state

        saved = load_state(s.home)
        if saved is not None:
            session.notice("unfinished_task", f"⏯  An unfinished long task: {saved.get('goal')}. Type “resume” to "
                           "carry on with it.")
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
        on_end=lambda a: with_session(lambda x: x.on_speech_end(a)),
        on_level=lambda lvl: panel.set_level(max(lvl, 0.02) if ptt.holding else 0.0),
        words=LiveWords(panel.dictate, log),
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

    def speak_toggled(on: bool) -> None:
        speaker.enabled = on
        prefs.speak_replies = on
        prefs.save(s.home)
        log(f"⚙️  speak replies: {'on' if on else 'off'}")

    def apply_mode() -> None:
        new = panel_mode(s, prefs, dry_run)  # a "never" in the config file still holds
        runner.mode = new  # from the next action on, also mid-task
        panel.set_mode(new, locked=dry_run)

    def apply_roles() -> None:
        """The Careful brain / Coder changed in Settings: new clients, used from their next call."""
        deliberate, coder = role_clients(s, log)
        triager, verifier = checker_clients(s, log)

        with_session(lambda sess: sess.set_roles(deliberate, coder, triager, verifier))

    def marker_toggled(on: bool) -> None:
        prefs.show_marker = on
        prefs.save(s.home)
        panel.set_marker(on)
        log(f"⚙️  marker: {'on' if on else 'off'}")

    def quit_all() -> None:
        runner.release_keys()
        if "s" in session_box and session_box["s"].keep_awake is not None:
            session_box["s"].keep_awake.release()  # macOS would drop it with the process anyway
        stop.set()
        screen.stop()
        control.stop()
        AppHelper.callAfter(lambda: NSApplication.sharedApplication().terminate_(None))

    panel.on_submit = lambda text: with_session(lambda x: x.submit_text(text))
    panel.on_stop = lambda: with_session(lambda x: x.stop_task())
    panel.on_resume = lambda: with_session(lambda x: x.resume())
    panel.on_talk_press = on_talk_press
    panel.on_talk_release = on_talk_release
    panel.on_quit = quit_all

    from wingman.live.settings_window import SettingsWindow

    actions = SettingsActions(s, prefs, runner, control, speaker, panel, dry_run, log)
    actions.on_role_live = switch_model
    actions.on_roles_changed = lambda: threading.Thread(target=apply_roles, name="wingman-roles", daemon=True).start()
    actions.on_mode = apply_mode
    actions.on_confirm = set_ask_mode
    actions.on_speak = speak_toggled
    actions.on_marker = marker_toggled
    actions.on_talk_preset = lambda name: use_talk_key(parse_talk_key(name))
    actions.on_record_talk_key = record_talk_key
    actions.on_quit = quit_all
    actions.task_running = lambda: any(getattr(x, "task_active", False) and x.brain.profile.local
                                       for x in [session_box.get("s")] if x is not None)
    settings_window = SettingsWindow.alloc().initWithActions_(actions)
    panel.on_settings = lambda: settings_window.show()
    panel.models = lambda: sorted(n for n in s.models if n not in prefs.hidden_models)
    panel.on_model = lambda name: actions.set_role("reactive", name)  # the chip: the same path as Settings
    control.on_talk_key = lambda down: on_talk_press() if down else on_talk_release()

    threading.Thread(target=boot, name="wingman-session", daemon=True).start()
    try:
        AppHelper.runEventLoop(installInterrupt=True)
    finally:
        stop.set()
    return 0


def _load_brain(profile, log):
    try:
        return make_brain(profile)
    except Exception as e:  # noqa: BLE001 - shown in the panel; the session keeps its previous brain
        log(f"❌ could not load {profile.name}: {e}")
        return None


ROLE_WORDS = {"deliberate": "careful brain", "coder": "coder", "triage": "deciding", "verify": "checking"}


class SettingsActions:
    """What the Settings window reads and changes: the prefs (saved at once) and the running pieces they steer."""

    def __init__(self, s: Settings, prefs: Prefs, runner, control, speaker, panel, dry_run_locked: bool, log):
        self.settings, self.prefs, self.runner, self.control = s, prefs, runner, control
        self.speaker, self.panel, self.dry_run_locked, self.log = speaker, panel, dry_run_locked, log
        self.talk_presets = TALK_PRESETS
        noop = lambda *a: None  # noqa: E731
        self.on_role_live = self.on_roles_changed = self.on_mode = self.on_confirm = noop
        self.on_speak = self.on_marker = self.on_talk_preset = noop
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
            p.cursor, p.unreadable = value, ""  # chosen now: what the file could not say is said
            p.save(self.settings.home)
            self.on_mode()
            from wingman.config import cursor_source

            where = cursor_source(self.settings.config_cursor or "fallback", p.cursor)
            self.log(f"⚙️  use my cursor and keyboard: "
                     + (f"never ({where})" if where else "when nothing else works"))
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
        elif name == "talk_key" and value:
            self.on_talk_preset(value)
        elif name == "text_size":
            p.text_size = value
            p.save(self.settings.home)
            self.panel.set_text_size(value)
        elif name in ("spend_hourly_cap", "spend_soft_target", "spend_daily_cap"):
            self.set_spend_cap(name, value)

    def set_spend_cap(self, name: str, value) -> None:
        """A spend cap chosen in Settings (his action: the only way a cap changes): saved, and the ledger uses it at
        once. A cap out of the usual order is kept, with a warning line."""
        from wingman.config import spend_cap_notes
        from wingman.live import spend

        s = self.settings
        try:
            amount = float(value)
            caps = {k: getattr(s, k) for k in ("spend_hourly_cap", "spend_soft_target", "spend_daily_cap")}
            caps[name] = amount
            odd = spend_cap_notes(caps["spend_hourly_cap"], caps["spend_soft_target"], caps["spend_daily_cap"])
        except (TypeError, ValueError) as e:
            self.log(f"⚠️  spend cap not changed: {e}")
            return
        setattr(s, name, amount)
        setattr(self.prefs, name, amount)
        self.prefs.save(s.home)
        spend.ledger().set_caps(s.spend_hourly_cap, s.spend_soft_target, s.spend_daily_cap)
        label = {"spend_hourly_cap": "hourly spend cap", "spend_soft_target": "spend target per hour",
                 "spend_daily_cap": "daily spend cap"}[name]
        self.log(f"⚙️  {label}: ${amount:.2f}")
        for note in odd:
            self.log(f"⚠️  {note}")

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
