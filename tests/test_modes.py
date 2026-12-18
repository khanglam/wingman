"""The popover's mode switch, as the engine carries it out: Dry-run (decide and report, carry out nothing, learn
nothing), Background (the foreground lane off: what needs the real cursor or keyboard is refused and reported, no
window brought forward) and Drive (as before). Fakes only."""

import json

import pytest

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from test_lanes import FakeBackend
from test_target_window import Desktop, Windows, chrome
from wingman.actions import Action
from wingman.etiquette import UncoverPolicy
from wingman.executor import MacExecutor
from wingman.lanes import FOREGROUND, Driver, Refused, Target
from wingman.perception import Element, Observation
from wingman.prefs import Prefs
from wingman.runner import DRY_RUN, MODES, ActionRunner


def obs(*elements, pid=7):
    return Observation("App", [Element(i, role, label, "", 10 * i, 10, 20, 20) for i, (role, label) in
                               enumerate(elements, start=1)], pid=pid)


# ---------------------------------------------------------------- the runner


def test_dry_run_carries_out_nothing_and_says_what_it_would_have_asked():
    app = FakeApp()
    asked = []
    runner = ActionRunner(app, lambda d, r: asked.append(d) or True, "risky", None, log=lambda *_: None)
    runner.mode = "dry_run"
    assert runner.run(Action("click", element=1), obs(("AXButton", "Go"))) == DRY_RUN
    out = runner.run(Action("click", element=1), obs(("AXButton", "Send")))
    assert out.startswith("ok (dry run: not carried out; it would ask you first (") and out.endswith(")")
    assert app.log == [] and asked == []  # nothing ran, so there was nothing to allow
    assert runner.scroll_to(obs(("AXButton", "Go")).elements[0], obs(("AXButton", "Go"))) == DRY_RUN


def test_dry_run_keeps_every_guard():
    runner = ActionRunner(FakeApp(), lambda d, r: True, "risky", host_pid=7, log=lambda *_: None)
    runner.mode = "dry_run"
    assert runner.run(Action("click", element=1), obs(("AXButton", "Go"))).startswith("not done:")  # own console
    runner.host_pid = None
    runner.guard = lambda action, target, o: "that is the user's own page"
    assert runner.run(Action("click", element=1), obs(("AXButton", "Go"))) == "not done: that is the user's own page"
    assert runner.run(Action("click", element=9), obs(("AXButton", "Go"))).startswith("not done: element [9]")


def test_the_mode_reaches_the_driver_and_only_known_modes_are_taken():
    ex = MacExecutor(backend=FakeBackend(), watcher=lambda since: "")
    runner = ActionRunner(ex, lambda d, r: True, "risky", None, log=lambda *_: None)
    assert runner.mode == "drive" and set(MODES) == {"dry_run", "background", "drive"}
    runner.mode = "background"
    assert ex.driver.background_only is True
    runner.mode = "drive"
    assert ex.driver.background_only is False
    with pytest.raises(ValueError):
        runner.mode = "guide"


# ---------------------------------------------------------------- the lanes in Background mode


def background(target):
    backend = FakeBackend(target)
    driver = Driver(backend, on_foreground=lambda kind, method: backend.calls.append(("FOREGROUND", kind, method)))
    driver.background_only = True
    return driver, backend


def test_background_presses_in_the_background_and_refuses_a_click_only_the_cursor_can_do():
    driver, backend = background(Target(pid=7, ref="btn", role="AXButton", actions=("AXPress",), point=(5, 5)))
    assert driver.run("click", backend.target).method == "ax_press"
    canvas = Target(pid=7, ref="canvas", role="AXImage", size=(600, 400), point=(300, 200))
    driver, backend = background(canvas)
    out = driver.run("click", canvas)
    assert not out.ok and out.refused == "foreground" and "Background mode never uses your real cursor or keyboard" in out.detail
    assert not any(c[0] in ("FOREGROUND", "hid_click") for c in backend.calls)
    assert driver.click_at(canvas).refused == "foreground"
    assert driver.run("double_click", canvas).refused == "foreground"


def test_background_typing_and_scrolling_never_fall_back_to_the_real_keyboard_or_wheel():
    field = Target(pid=7, ref="f", role="AXTextField", value="old", web=False)
    driver, backend = background(field)
    backend.results["AXValue"] = False  # the field takes no value; select-all keys then typing would be next
    backend.results["key_target"] = False  # ... and it cannot be made the key target in the background
    out = driver.set_text(field, "new")
    assert out.refused == "foreground" and "hid_select_all" in out.detail
    assert not any(c[0] == "FOREGROUND" for c in backend.calls)
    page = Target(pid=7, ref="web", role="AXWebArea", web=True, point=(10, 10))
    driver, backend = background(page)
    backend.window_covered = True  # a covered page scrolls only with the real wheel
    out = driver.scroll(page, -5)
    assert out.refused == "foreground" and not any(c[0] == "FOREGROUND" for c in backend.calls)


def test_drive_still_uses_the_real_cursor_when_nothing_else_works():
    canvas = Target(pid=7, ref="canvas", role="AXImage", size=(600, 400), point=(300, 200))
    backend = FakeBackend(canvas)
    used = []
    out = Driver(backend, on_foreground=lambda kind, method: used.append(method)).run("click", canvas)
    assert out.ok and out.lane == FOREGROUND and used == ["hid_click"]


def test_the_runner_reports_a_refused_foreground_action_to_the_brain():
    canvas = Target(pid=7, ref="canvas", role="AXImage", size=(600, 400), point=(300, 200))
    ex = MacExecutor(backend=FakeBackend(canvas), watcher=lambda since: "")
    runner = ActionRunner(ex, lambda d, r: True, "risky", None, log=lambda *_: None)
    runner.mode = "background"
    view = Observation("Game", [Element(1, "AXImage", "board", "", 0, 0, 600, 400, ref="canvas")], pid=7)
    out = runner.run(Action("click", element=1), view)
    assert out.startswith("not done: Background mode never uses your real cursor or keyboard: do it another way")
    assert runner.refused == "foreground"
    with pytest.raises(Refused):
        ex.execute(Action("double_click", element=1), (300, 200), pid=7, ref="canvas")


def test_background_opens_apps_and_pages_without_bringing_them_forward(monkeypatch):
    ran = []
    from test_open_url import HIS, FakeBrowsers

    monkeypatch.setattr("wingman.executor.subprocess.run", lambda cmd, **kw: ran.append(cmd))
    browsers = FakeBrowsers({HIS: [["his thread", "https://reddit.com/"]]})
    ex = MacExecutor(backend=FakeBackend(), watcher=lambda since: "", browsers=browsers)
    ex.execute(Action("open_app", app="Notes"), None)
    ex.driver.background_only = True
    ex.execute(Action("open_app", app="Notes"), None)
    ex.execute(Action("open_url", url="https://example.com"), None)
    assert ran == [["open", "-a", "Notes"], ["open", "-g", "-a", "Notes"]]
    assert browsers.opened == [("https://example.com", True)]  # `open -g`


def test_background_only_warns_about_a_covered_window_and_never_raises_one():
    raised, said = [], []
    policy = UncoverPolicy("auto", covered=lambda pid: True, bring_forward=lambda pid: raised.append(pid) or True)
    policy.attach(said.append, lambda state, detail: None)
    assert policy.check(42, "Google Chrome", may_raise=False) is False
    assert raised == [] and "covered" in said[0]
    asked = []
    ask = UncoverPolicy("ask", covered=lambda pid: True, bring_forward=raised.append,
                        ask=lambda d, r: asked.append(d) or True)
    assert ask.check(42, may_raise=False) is False and asked == [] and raised == []


# ---------------------------------------------------------------- the session


def test_a_dry_run_task_ends_at_its_first_decision_with_nothing_done_or_learned(tmp_path):
    app = FakeApp()
    app.add("AXTextField", "Search")
    app.add("AXButton", "Go")
    sess, brain, logs = live_session(tmp_path, [[{"action": "type", "element": 1, "text": "Jev"},
                                                 {"action": "click", "element": 2}], [{"action": "done", "summary": "x"}]],
                                     app)
    sess.runner.mode = "dry_run"
    sess.submit_text("search for Jev")
    run_until_idle(sess)
    assert app.log == [] and len(brain.calls) == 1
    assert logs[-1] == "🧪 dry run: the next 2 steps shown above; nothing was carried out"
    assert not sess.task_active and sess.skills.memory.scores() == [] and sess.skills.skills.all() == []


def test_a_dry_run_writes_no_routine_and_runs_no_saved_skill(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Go")
    coder = FakeModel([])
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "play"}]], app, coder=coder,
                                     triage="routine")
    sess.runner.mode = "dry_run"
    sess.submit_text("press go until it stops")
    run_until_idle(sess)
    assert coder.prompts == [] and app.log == []
    assert logs[-1].startswith("🧪 dry run: this needs a routine")


def test_an_instant_request_in_a_dry_run_says_what_it_would_do(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Go")
    sess, brain, logs = live_session(tmp_path, [], app)
    sess.runner.mode = "dry_run"
    sess.submit_text("press go")
    run_until_idle(sess)
    assert app.log == [] and brain.calls == []
    assert logs[-1] == "🧪 dry run: would be clicked “Go”, no model needed; nothing was carried out"


def test_background_does_not_raise_the_window_a_request_names(tmp_path):
    theirs, ours = chrome(42, "Reply"), chrome(43, "Submit")
    windows = Windows({42: ["Reddit"], 43: ["Wingman bench: Contact form"]}, {42: "Google Chrome", 43: "Google Chrome"})
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "label": "Submit"}],
                                                [{"action": "done", "summary": "x", "success": False}]],
                                     Desktop(theirs, theirs, ours))
    sess.windows = windows
    sess.runner.mode = "background"
    sess.submit_text('In the Chrome window titled "Wingman bench: Contact form", press Submit')
    run_until_idle(sess)
    assert windows.raised == [] and sess.target_pid == 43 and ours.log and not theirs.log
    assert any("Background mode: not bringing" in line for line in logs)


def test_the_panel_hears_every_step_through_on_event(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Go")
    sess, brain, logs = live_session(tmp_path, [[{"check": "go is there", "next": "then done"},
                                                 {"action": "click", "element": 1}],
                                                [{"action": "done", "summary": "x"}]], app)
    events = []
    sess.on_event = events.append
    sess.submit_text("push the go button")
    run_until_idle(sess)
    kinds = [e["event"] for e in events]
    for want in ("task_start", "pass_start", "model_start", "check", "acting", "action", "pass", "task_end"):
        assert want in kinds, want
    acting = next(e for e in events if e["event"] == "acting")
    action = next(e for e in events if e["event"] == "action")
    assert acting["said"] == action["said"] == "Clicking “Go”" and acting["point"] == (10.0, 10.0)
    assert next(e for e in events if e["event"] == "check")["next"] == "then done"


# ---------------------------------------------------------------- prefs


def test_cursor_use_dry_run_and_the_marker_are_remembered(tmp_path):
    assert Prefs.load(tmp_path).mode == "drive"
    Prefs(cursor="never", show_marker=False).save(tmp_path)
    p = Prefs.load(tmp_path)
    assert (p.mode, p.cursor, p.show_marker, p.notes) == ("background", "never", False, [])
    Prefs(cursor="never", dry_run=True).save(tmp_path)
    assert Prefs.load(tmp_path).mode == "dry_run"  # dry run wins over cursor use
    (tmp_path / "prefs.json").write_text('{"cursor": "guide", "ui": "window", "advisor_when": "x"}')
    p = Prefs.load(tmp_path)
    assert (p.mode, p.advisor_when) == ("background", "auto")  # never an unknown value; the old "ui" key is ignored
    assert "'guide'" in p.unreadable  # an unknown cursor use may have meant never: never, and said


def test_the_old_background_default_is_reset_once_and_said(tmp_path):
    (tmp_path / "prefs.json").write_text('{"mode": "background", "confirm": "never", "talk_key": "mouse:4"}')
    p = Prefs.load(tmp_path)
    assert p.mode == "drive" and p.cursor == "fallback" and p.confirm == "never" and p.talk_key == "mouse:4"
    assert len(p.notes) == 1 and "When nothing else works" in p.notes[0]
    p.save(tmp_path)
    saved = json.loads((tmp_path / "prefs.json").read_text())
    assert "mode" not in saved and "notes" not in saved and saved["cursor"] == "fallback"
    again = Prefs.load(tmp_path)
    assert again.notes == [] and again.mode == "drive"  # once only
    (tmp_path / "prefs.json").write_text('{"mode": "dry_run"}')
    assert Prefs.load(tmp_path).dry_run is True and Prefs.load(tmp_path).notes == []


def test_prefs_keep_keys_written_by_others_and_never_hold_a_key(tmp_path):
    (tmp_path / "prefs.json").write_text('{"something_new": 3}')
    Prefs(advisor_model="anthropic:claude-opus-5-5", advisor_view="window").save(tmp_path)
    saved = json.loads((tmp_path / "prefs.json").read_text())
    assert saved["something_new"] == 3
    assert (saved["advisor_model"], saved["advisor_when"], saved["advisor_view"], saved["advisor_enabled"]) == \
        ("anthropic:claude-opus-5-5", "auto", "window", True)
    assert not any("key" in k and "api" in k for k in saved)


def test_settings_of_removed_features_still_load_and_are_ignored(tmp_path):
    from wingman.config import RETIRED, load_settings

    (tmp_path / "c.toml").write_text('ui = "pill"\npractice_margin = 1.0\nscore_from_screen = true\n')
    s = load_settings(tmp_path / "c.toml")
    assert s.marker is True and not any(hasattr(s, k) for k in RETIRED)
    (tmp_path / "prefs.json").write_text('{"ui": "pill", "show_transcript": true, "cursor": "never", "live_model": '
                                         '"gemma3-gone", "hidden_models": ["gemma3-gone"], "models": {"omni": '
                                         '{"provider": "mlx-omni", "model": "x"}}}')
    assert Prefs.load(tmp_path).cursor == "never"
    (tmp_path / "c.toml").write_text(f'home = "{tmp_path}"\n[models.omni]\nprovider = "mlx-omni"\nmodel = "x"\n')
    from wingman.prefs import user_settings

    s, _, notes = user_settings(tmp_path / "c.toml")  # removed profiles: left out, said, the rest loads
    assert s.live_model == "qwen4" and "omni" not in s.models and len(notes) == 3


def test_a_refused_action_says_what_to_do_within_the_part_of_the_line_the_model_keeps():
    """The model's history keeps the first RECENT_CHARS of each line: "do it another way" was cut off after the
    method detail, so it saw only that the action needed the cursor (UAT round 1, bug 7)."""
    from wingman.live.protocol import LiveContext

    canvas = Target(pid=7, ref="canvas", role="AXImage", size=(600, 400), point=(300, 200))
    ex = MacExecutor(backend=FakeBackend(canvas), watcher=lambda since: "")
    runner = ActionRunner(ex, lambda d, r: True, "risky", None, log=lambda *_: None)
    runner.mode = "background"
    view = Observation("Google Chrome", [Element(1, "AXImage", "board", "", 0, 0, 600, 400, ref="canvas")], pid=7)
    out = runner.run(Action("key", keys="cmd+space"), view)
    line = f"[Google Chrome] Pressing cmd+space -> {out}"
    shown = LiveContext(recent=[line]).parts()["recent"]
    assert "do it another way" in shown, shown


def test_a_never_in_the_config_file_holds_in_the_panel_whatever_settings_toggles(tmp_path):
    """The panel's mode at start (app.py) and after each Settings change (apply_mode) once set cursor use from
    prefs.json alone: toggling cursor use or dry run dropped a config-file "never", and Settings showed "When nothing
    else works" while never was in force. Either source saying never wins, and Settings says where it comes from."""
    from wingman.config import load_settings
    from wingman.prefs import cursor_shown, panel_mode

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\ncursor = "never"\n')
    s = load_settings(config)
    prefs = Prefs()  # Settings: "When nothing else works"
    assert panel_mode(s, prefs, dry_run=False) == "background" and s.cursor == "never"
    prefs.dry_run = True
    assert panel_mode(s, prefs, dry_run=False) == "dry_run"
    prefs.dry_run = False
    assert panel_mode(s, prefs, dry_run=False) == "background" and s.cursor == "never"  # not dropped by the toggle
    prefs.cursor = "never"
    assert panel_mode(s, prefs, dry_run=False) == "background"
    prefs.cursor = "fallback"
    assert panel_mode(s, prefs, dry_run=False) == "background" and s.cursor == "never"
    value, where = cursor_shown(s, prefs)
    assert value == "never" and "config file" in where
    assert panel_mode(s, prefs, dry_run=True) == "dry_run"  # --dry-run still wins

    config.write_text(f'home = "{tmp_path}"\n')
    s = load_settings(config)
    assert panel_mode(s, Prefs(), dry_run=False) == "drive" and cursor_shown(s, Prefs()) == ("fallback", "")
    assert panel_mode(s, Prefs(cursor="never"), dry_run=False) == "background" and s.cursor == "never"
    assert panel_mode(s, Prefs(), dry_run=False) == "drive"  # Settings' own never can be undone in Settings
    assert cursor_shown(s, Prefs(cursor="never")) == ("never", "")


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"models": 3, "cursor": "fallback", "x": {}}', None])
def test_a_prefs_file_that_cannot_be_read_means_never_and_says_so(tmp_path, content):
    """A corrupt or unreadable prefs.json silently became "When nothing else works", whatever he had chosen, or
    raised out of load_settings."""
    from wingman.config import load_settings
    from wingman.prefs import cursor_shown

    path = tmp_path / "prefs.json"
    if content is None:
        path.write_text('{"cursor": "fallback"}')
        path.chmod(0)
    else:
        path.write_text(content)
    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    try:
        p = Prefs.load(tmp_path)
        if content is not None and content.startswith('{"models"'):  # a value of the wrong kind: the rest loads
            assert p.cursor == "fallback" and not p.unreadable
            return
        assert p.cursor == "never" and "could not be read" in p.unreadable and p.mode == "background"
        s = load_settings(config)
        assert s.cursor == "never" and any("could not be read" in n for n in s.load_notes)
        assert cursor_shown(s, p) == ("never", p.unreadable)
    finally:
        path.chmod(0o644)


def test_the_refusal_line_in_its_current_wording_is_told_to_you_in_plain_words():
    from wingman.lanes import NEEDS_CURSOR
    from wingman.live.words import reason

    assert reason("not done: " + NEEDS_CURSOR.format(how="key by hid_keys")) == (
        "it needs your cursor, and cursor use is set to Never in Settings")


# ---------------------------------------------------------------- one place decides background_only


def test_never_chosen_during_a_reactive_run_stays_never_when_the_run_ends():
    from test_engine import ColourBrain, engine, real_lane

    e, app, logs, records = engine(ColourBrain())
    real_lane(e)
    driver = e.runner.executor.driver
    assert e.runner.mode == "drive" and driver.background_only is False
    seen = []

    def stop():
        if not seen:
            e.runner.mode = "background"  # he picks "Never" in Settings mid-run
            seen.append(driver.background_only)
            return ""
        return "enough"

    e.run("Reaction test: press when it is green", 42, app="Google Chrome", title="Reaction - Google Chrome",
          should_stop=stop)
    assert seen == [True]
    assert e.runner.mode == "background" and driver.background_only is True  # not the stale False from the start
    e.runner.mode = "drive"  # and back to Drive outside a run: the foreground lane again
    assert driver.background_only is False


def test_drive_chosen_during_a_reactive_run_keeps_ordinary_actions_in_the_background():
    ex = MacExecutor(backend=FakeBackend(), watcher=lambda since: "")
    runner = ActionRunner(ex, lambda d, r: True, "risky", None, log=lambda *_: None)
    runner.mode = "background"
    runner.reactive_lane(True)
    runner.mode = "drive"
    assert ex.driver.background_only is True  # the run's own rule: the cursor is a switch
    runner.real_cursor_lane(True)
    assert ex.driver.background_only is False  # the engine's one real-cursor click
    runner.mode = "background"
    assert ex.driver.background_only is True  # Never wins even then
    runner.real_cursor_lane(False)
    runner.reactive_lane(False)
    assert ex.driver.background_only is True


def test_only_the_runner_writes_the_drivers_background_only():
    """The flag that keeps the real cursor and keyboard out is set in one place (ActionRunner._apply_lane, from the
    cursor setting in force); any other assignment could bring back a stale value. lanes.Driver only declares it."""
    import ast
    from pathlib import Path

    import wingman

    root = Path(wingman.__file__).parent
    found = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        scopes = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for inner in ast.walk(node):
                    scopes.setdefault(id(inner), node.name)
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                targets = [node.target]
            for t in targets:
                for sub in ast.walk(t):
                    if isinstance(sub, ast.Attribute) and sub.attr == "background_only":
                        found.append((path.relative_to(root).as_posix(), scopes.get(id(node), "")))
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "setattr" and len(node.args) > 1 and \
                    isinstance(node.args[1], ast.Constant) and node.args[1].value == "background_only":
                found.append((path.relative_to(root).as_posix(), "setattr"))
    assert sorted(found) == [("lanes.py", "__init__"), ("runner.py", "_apply_lane")]
