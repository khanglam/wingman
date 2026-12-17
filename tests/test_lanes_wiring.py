"""The input lanes wired into the engine: outcomes, the foreground etiquette, covered windows, the World's game and
widget API (held keys, pixels, select, adjust), the select action, and per-app capability memory. Fakes only."""

import time

import numpy as np
import pytest

from fakes import FakeApp, live_session, run_until_idle
from wingman.actions import Action, parse_action
from wingman.control import Control
from wingman.etiquette import ForegroundPolicy, UncoverPolicy, acting_marker, mac_executor
from wingman.lanes import BACKGROUND, FOREGROUND, Capability, Outcome, Target
from wingman.live.protocol import live_system_prompt
from wingman.memory import CapabilityStore
from wingman.perception import Element, Observation
from wingman.pixels import WindowFrame
from wingman.prompts import system_prompt
from wingman.routines import API_DOC, RoutineError, run_routine, validate
from wingman.runner import ActionRunner
from wingman.sims import SimClock
from wingman.world import Budget, PixelGrid

BUNDLE = "com.test.app"


class FakeDriver:
    def __init__(self):
        self.failed = []

    def mark_failed(self, bundle, kind, method):
        self.failed.append((bundle, kind, method))
        return Capability(bundle, kind, method, BACKGROUND, False, time.time())


class FakeBackend:
    def inspect(self, pid, ref, point):
        return Target(pid=pid, bundle=BUNDLE)


class LaneExecutor:
    """An executor with the lanes API, on top of a FakeApp's elements."""

    def __init__(self, app=None, lane=BACKGROUND, method="ax_press"):
        self.app = app or FakeApp()
        self.lane, self.method = lane, method
        self.calls = []
        self.caps = []
        self.loaded = None
        self.released = 0
        self.driver = FakeDriver()
        self.backend = FakeBackend()
        self.select_ok = True

    def execute(self, action, point, pid=None, ref=None):
        self.calls.append(("execute", action.kind, getattr(ref, "label", None)))
        if isinstance(ref, Element):
            self.app.execute(action, point, pid, ref)
        return Outcome(True, action.kind, self.method, self.lane, self.lane == FOREGROUND)

    def select_option(self, ref, option, pid=None):
        self.calls.append(("select", getattr(ref, "label", None), option))
        if self.select_ok and isinstance(ref, Element):
            ref.value = option
        return Outcome(self.select_ok, "select", "type_select", BACKGROUND, detail="" if self.select_ok else "nope")

    def adjust(self, ref, steps, pid=None):
        self.calls.append(("adjust", getattr(ref, "label", None), steps))
        return Outcome(True, "adjust", "ax_increment", BACKGROUND)

    def key_down(self, keys, pid=None, ref=None):
        self.calls.append(("key_down", keys))
        return Outcome(True, "key_down", "pid_keys", BACKGROUND)

    def key_up(self, keys, pid=None, ref=None):
        self.calls.append(("key_up", keys))
        return Outcome(True, "key_up", "pid_keys", BACKGROUND)

    def release_all_keys(self):
        self.released += 1

    def capabilities(self):
        return list(self.caps)

    def load_capabilities(self, caps):
        self.loaded = caps


def runner_for(executor, confirm=True, store=None):
    logs = []
    return ActionRunner(executor, lambda d, r: confirm, "risky", None, log=logs.append, capabilities=store), logs


def obs_with(*elements, app="Notes"):
    return Observation(app, list(elements), pid=7)


# ---------------------------------------------------------------- runner and executor outcome


def test_the_runner_says_when_your_cursor_was_used():
    button = Element(1, "AXButton", "Go", "", 0, 0, 20, 20)
    runner, logs = runner_for(LaneExecutor(lane=FOREGROUND, method="hid_click"))
    assert runner.run(Action("click", element=1), obs_with(button)) == "ok (used your cursor/keyboard: hid_click)"
    assert "    ✋ used your cursor/keyboard (hid_click)" in logs
    runner, logs = runner_for(LaneExecutor())
    assert runner.run(Action("click", element=1), obs_with(button)) == "ok" and logs == []


def test_clicks_go_through_the_executor_whose_driver_tries_ax_press_first():
    app = FakeApp()
    app.add("AXButton", "Go")
    ex = LaneExecutor(app)
    runner, _ = runner_for(ex)
    runner.run(Action("click", element=1), app.observe(False))
    assert ex.calls == [("execute", "click", "Go")]


def test_select_adjust_and_held_keys_are_routed_and_gated():
    pop = Element(1, "AXPopUpButton", "Plan", "Basic", 0, 0, 80, 20, ref="popup")
    ex = LaneExecutor()
    runner, _ = runner_for(ex)
    assert runner.run(Action("select", element=1, text="Premium"), obs_with(pop)) == "ok"
    assert runner.run(Action("adjust", element=1, dy=-2), obs_with(pop)) == "ok"
    assert runner.run(Action("key_down", keys="left"), obs_with(pop)) == "ok"
    assert runner.run(Action("key_up", keys="left"), obs_with(pop)) == "ok"
    assert [c[0] for c in ex.calls] == ["select", "adjust", "key_down", "key_up"]
    ex.select_ok = False
    assert runner.run(Action("select", element=1, text="Gold"), obs_with(pop)) == "error: could not select: nope"
    denied, _ = runner_for(LaneExecutor(), confirm=False)
    assert "DENIED" in denied.run(Action("select", element=1, text="Delete account"), obs_with(pop))
    plain, _ = runner_for(FakeApp())
    assert plain.run(Action("select", element=1, text="x"), obs_with(pop)) == "error: this executor cannot select"


def test_click_through_returns_the_outcome_and_passes_everything_else_on():
    from wingman.live.app import ClickThrough

    class Panel:
        def __init__(self):
            self.states = []

        def set_click_through(self, on):
            self.states.append(on)

    ex, panel = LaneExecutor(lane=FOREGROUND, method="hid_click"), Panel()
    wrapped = ClickThrough(ex, panel)
    out = wrapped.execute(Action("click"), (1, 2), pid=7, ref=None)
    assert out.took_over and panel.states == [True, False]
    assert wrapped.select_option is not None and wrapped.driver is ex.driver and wrapped.capabilities() == []
    wrapped.release_all_keys()
    assert ex.released == 1


def test_the_real_executor_is_wired_to_the_policy_and_a_short_acting_window():
    control = Control()
    policy = ForegroundPolicy(control)
    ex = mac_executor(control, policy)
    assert ex.driver.on_foreground == policy.before_foreground
    ex.backend._on_acting(0.25)
    assert control._acting_until - time.monotonic() <= 0.06
    marker = acting_marker(control, cap=0.05)
    marker(5)
    assert control._acting_until - time.monotonic() <= 0.06


# ---------------------------------------------------------------- capability memory


def test_capabilities_are_loaded_saved_and_a_silent_method_is_marked_failed(tmp_path):
    store = CapabilityStore(tmp_path)
    store.merge([Capability(BUNDLE, "click", "ax_press", BACKGROUND, True, 1.0)], {BUNDLE: "Notes"})
    field = Element(1, "AXTextField", "Name", "", 0, 0, 80, 20, ref="field")
    ex = LaneExecutor(method="ax_value")
    runner, logs = runner_for(ex, store=store)
    assert [(c.kind, c.method) for c in ex.loaded] == [("click", "ax_press")]
    ex.caps = [Capability(BUNDLE, "type", "ax_value", BACKGROUND, True, 2.0)]
    runner.run(Action("type", element=1, text="Ada"), obs_with(field))
    assert {(c.kind, c.method, c.ok) for c in store.load()} == {("click", "ax_press", True), ("type", "ax_value", True)}
    runner.effect(changed=False)
    assert ex.driver.failed == []  # one strike is not enough
    runner.run(Action("type", element=1, text="Ada"), obs_with(field))
    runner.effect(changed=False)
    assert ex.driver.failed == [(BUNDLE, "type", "ax_value")]
    assert ("type", "ax_value", False) in {(c.kind, c.method, c.ok) for c in store.load()}
    assert any("ax_value reported success for type but nothing changed" in l for l in logs)


def test_clicks_that_change_nothing_are_never_held_against_the_method():
    button = Element(1, "AXButton", "Occupied square", "", 0, 0, 20, 20)
    ex = LaneExecutor()
    runner, _ = runner_for(ex)
    for _ in range(5):
        runner.run(Action("click", element=1), obs_with(button))
        runner.effect(changed=False)
    assert ex.driver.failed == []


def test_a_change_in_between_resets_the_strikes():
    field = Element(1, "AXTextField", "Name", "", 0, 0, 80, 20)
    ex = LaneExecutor(method="ax_value")
    runner, _ = runner_for(ex)
    for changed in (False, True, False):
        runner.run(Action("type", element=1, text="x"), obs_with(field))
        runner.effect(changed)
    assert ex.driver.failed == []


def test_the_session_reports_no_change_to_the_runner(tmp_path):
    app = FakeApp(name="Notes")
    app.add("AXTextField", "Name")
    sess, brain, logs = live_session(tmp_path, [[{"action": "key", "keys": "tab"}], [{"action": "done", "summary": "x"}]],
                                     app)
    seen = []
    sess.runner.effect = seen.append
    sess.submit_text("press tab")
    run_until_idle(sess)
    assert seen == [False]


def test_wingman_apps_lists_methods_lessons_and_skills(tmp_path, capsys):
    from wingman.cli import main
    from wingman.memory import Memory
    from wingman.skills import Skill, SkillStore

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    assert main(["apps", "--config", str(config)]) == 0
    assert "nothing learned yet" in capsys.readouterr().out
    CapabilityStore(tmp_path).merge([Capability("com.google.Chrome", "click", "ax_press", BACKGROUND, True, 1.0),
                                     Capability("com.google.Chrome", "type", "ax_selected_text", BACKGROUND, False, 2.0)],
                                    {"com.google.Chrome": "Google Chrome"})
    Memory(tmp_path).add_lessons("Google Chrome", ["Squares are buttons"], True)
    SkillStore(tmp_path).save(Skill(name="win", kind="routine", app="Google Chrome", request="win"))
    Memory(tmp_path).add_lessons("Notes", ["cmd+n makes a note"], True)
    assert main(["apps", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert "Google Chrome  (com.google.Chrome)\n   works: click: ax_press\n   does nothing there: type: ax_selected_text\n" \
           "   1 lesson(s), 1 skill(s)" in out
    assert "Notes\n   works: -\n   1 lesson(s), 0 skill(s)" in out


# ---------------------------------------------------------------- foreground etiquette


class Ticker:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


def test_it_waits_for_a_quiet_moment_before_taking_the_cursor():
    control, clock = Control(), Ticker()
    control.last_user_input = time.monotonic()  # you are typing right now
    policy = ForegroundPolicy(control, quiet=1.5, max_wait=5.0, clock=clock, sleep=clock.sleep)
    logs, statuses = [], []
    policy.attach(logs.append, lambda s, d: statuses.append(d))
    quiet_after = {"at": 2.0}
    control.user_quiet_for = lambda: 10.0 if clock.now >= quiet_after["at"] else 0.1
    policy.before_foreground("click", "hid_click")
    assert 2.0 <= clock.now < 2.2 and logs == ["✋ using your cursor/keyboard for a moment (click: hid_click)"]
    assert statuses == ["using your cursor for a moment"] and control.guarding()


def test_it_goes_ahead_after_a_bounded_wait_and_says_so_then_stays_quiet_within_a_stretch():
    control, clock = Control(), Ticker()
    control.user_quiet_for = lambda: 0.0  # you never stop
    policy = ForegroundPolicy(control, max_wait=5.0, clock=clock, sleep=clock.sleep)
    logs = []
    policy.attach(logs.append, lambda s, d: None)
    policy.before_foreground("double_click", "hid_click")
    assert 5.0 <= clock.now < 5.1 and logs == ["✋ you kept working; using your cursor/keyboard anyway for one "
                                                "double_click (hid_click)"]
    policy.before_foreground("click", "hid_click")  # 20 Hz canvas loop: one announcement per stretch
    assert len(logs) == 1


def test_your_input_pauses_foreground_work_but_not_background_work():
    control = Control(moves_pause=False, takeover_pauses=False)  # live mode
    control.on_key(0, tagged=False)
    assert not control.paused.is_set() and control.user_quiet_for() < 1  # keys are tracked, nothing paused
    control.on_pointer(False, (5, 5), tagged=False)
    assert not control.paused.is_set()
    control.guard_foreground(3.0)
    control.on_key(0, tagged=False)
    assert control.paused.is_set()
    control.reset()
    control.on_pointer(True, (0, 0), tagged=False)
    control.on_pointer(True, (40, 0), tagged=False)
    assert control.paused.is_set()  # moving the mouse while it uses your cursor = taking over
    control.reset()
    control._guard_until = 0
    control.on_pointer(True, (0, 0), tagged=False)
    control.on_pointer(True, (400, 0), tagged=False)
    assert not control.paused.is_set()
    control.guard_foreground(3.0)
    control.on_key(0, tagged=True)
    assert not control.paused.is_set()  # the agent's own keys


def test_a_held_key_is_released_when_the_task_ends(tmp_path):
    app = FakeApp()
    ex = LaneExecutor(app)
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "ok"}]], app)
    sess.runner.executor = ex
    sess.submit_text("hi")
    run_until_idle(sess)
    assert ex.released == 1


# ---------------------------------------------------------------- covered Chrome


def test_uncover_auto_brings_the_window_forward_once_per_task():
    raised = []
    policy = UncoverPolicy("auto", covered=lambda pid: True, bring_forward=lambda pid: raised.append(pid) or True)
    logs = []
    policy.attach(logs.append, lambda s, d: None)
    assert policy.check(42, "Google Chrome") and not policy.check(42, "Google Chrome")
    assert raised == [42] and "bringing Google Chrome forward" in logs[0]
    policy.new_task()
    assert policy.check(42, "Google Chrome") and raised == [42, 42]


def test_uncover_never_only_warns_and_ask_asks():
    statuses, raised = [], []
    never = UncoverPolicy("never", covered=lambda pid: True, bring_forward=raised.append)
    never.attach(lambda l: None, lambda s, d: statuses.append((s, d)))
    assert not never.check(42, "Google Chrome") and raised == []
    assert statuses == [("covered", "Google Chrome's window is covered: results may be stale")]
    asked = []
    ask = UncoverPolicy("ask", covered=lambda pid: True, bring_forward=lambda pid: raised.append(pid) or True,
                        ask=lambda d, r: asked.append(d) or True)
    assert ask.check(42, "Google Chrome") and asked == ["bring Google Chrome's window to the front"]
    assert not UncoverPolicy("auto", covered=lambda pid: False, bring_forward=raised.append).check(42)
    with pytest.raises(ValueError):
        UncoverPolicy("sometimes")


def test_the_session_checks_for_a_covered_window_before_each_pass(tmp_path):
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXButton", "Go")
    checked = []
    policy = UncoverPolicy("auto", covered=lambda pid: checked.append(pid) or False)
    sess, brain, logs = live_session(tmp_path, [[{"action": "key", "keys": "tab"}], [{"action": "done", "summary": "x"}]],
                                     app)
    sess.uncover = policy
    sess.submit_text("go")
    run_until_idle(sess)
    assert checked == [42, 42]


# ---------------------------------------------------------------- World: widgets, held keys, pixels


class FakePixels:
    """A window at (100, 50), 200x100 points, captured at 2x; `paint` changes what it shows."""

    def __init__(self):
        self.rgb = np.zeros((200, 400, 3), dtype=np.uint8)
        self.rgb[:, :] = (255, 255, 255)
        self.grabs = 0

    def paint(self, x, y, w, h, color):  # screen points
        self.rgb[int((y - 50) * 2):int((y - 50 + h) * 2), int((x - 100) * 2):int((x - 100 + w) * 2)] = color

    def window(self, pid):
        return (100.0, 50.0, 200.0, 100.0)

    def grab(self, pid, region=None):
        self.grabs += 1
        full = WindowFrame(self.rgb.copy(), 100, 50, 200, 100, 0.0)
        if region is None:
            return full
        x, y, w, h = region
        return WindowFrame(full.region(x, y, w, h).copy(), x, y, w, h, 0.0)


def pixel_world(app=None, budget=None, pixels=None):
    app = app or FakeApp(name="Google Chrome", pid=42)
    ex = LaneExecutor(app)
    runner = ActionRunner(ex, lambda d, r: True, "risky", None, log=lambda *_: None)
    from wingman.world import World

    clock = SimClock()
    return World(app, runner, pid=app.pid, budget=budget or Budget(), clock=clock, sleep=clock.sleep,
                 log=lambda *_: None, pixels=pixels or FakePixels()), ex


def test_pixels_window_and_grid_lookups_with_a_colour_tolerance():
    w, _ = pixel_world()
    w._pixels.paint(150, 70, 10, 10, (234, 51, 35))  # "red" as the built-in display shows it
    r = run_routine('''
def run(w):
    x, y, ww, hh = w.window()
    grid = w.pixels(x, y, ww, hh)
    w.note(f"{grid.width}x{grid.height} {w.pixel(155, 75)} {grid.at(155, 75)} {w.pixel(105, 55)}")
    w.done(str((len(grid.find_color((255, 0, 0))), grid.box((255, 0, 0)))))
''', w)
    assert r.success and r.summary == "(100, (150.0, 70.0, 10.0, 10.0))"
    assert w.notes == ["200x100 (234, 51, 35) (234, 51, 35) (255, 255, 255)"]


def test_a_big_area_is_sampled_coarser_and_the_grid_has_no_way_out():
    frame_src = FakePixels()
    w, _ = pixel_world(pixels=frame_src)
    grid = w.pixels(100, 50, 200, 100)
    assert isinstance(grid, PixelGrid) and isinstance(grid.rows, tuple) and isinstance(grid.rows[0][0], tuple)
    assert type(grid.rows[0][0][0]) is int
    import wingman.world as world_module

    old = world_module.MAX_GRID_CELLS
    world_module.MAX_GRID_CELLS = 2000
    try:
        coarse = w.pixels(100, 50, 200, 100)
    finally:
        world_module.MAX_GRID_CELLS = old
    assert coarse.step == 4.0 and coarse.width == 50 and coarse.height == 25
    for code in ("def run(w):\n    w.pixels(0, 0, 1, 1).__class__\n",
                 "def run(w):\n    w.pixels(0, 0, 1, 1).find_color.__func__\n"):
        with pytest.raises(RoutineError):
            validate(code)


def test_changed_pixels_are_progress_for_the_stall_watchdog_unchanged_ones_are_not():
    pixels = FakePixels()
    w, ex = pixel_world(budget=Budget(stall_actions=5), pixels=pixels)
    moving = {"x": 100}

    def step():
        moving["x"] += 2
        pixels.rgb[:, :] = (255, 255, 255)
        pixels.paint(moving["x"], 60, 5, 5, (0, 200, 0))

    code = '''
def run(w):
    for i in range(30):
        w.key_down("left")
        w.pixels(100, 50, 200, 100)
        w.key_up("left")
    w.done("played")
'''
    w._pixels = type("Moving", (), {"window": pixels.window,
                                    "grab": lambda self, pid, region=None: (step(), pixels.grab(pid, region))[1]})()
    assert run_routine(code, w).success
    still, _ = pixel_world(budget=Budget(stall_actions=5))
    r = run_routine(code, still)
    assert not r.halted and r.error.startswith("stalled: nothing on screen changed for 5 actions")


def test_held_keys_are_released_when_the_routine_ends_however_it_ends():
    w, ex = pixel_world()
    r = run_routine("def run(w):\n    w.key_down('left')\n    w.key_down('space')\n    raise ValueError('boom')\n", w)
    assert "ValueError" in r.error
    assert [c for c in ex.calls if c[0] == "key_up"] == [("key_up", "left"), ("key_up", "space")] and w.held == []
    w, ex = pixel_world()
    r = run_routine("def run(w):\n    w.key_down('left')\n    w.key_up('left')\n    w.done('ok')\n", w)
    assert [c for c in ex.calls if c[0].startswith("key")] == [("key_down", "left"), ("key_up", "left")]


def test_select_and_adjust_through_the_world():
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXPopUpButton", "Plan", value="Basic")
    app.add("AXSlider", "Volume", value="3")
    w, ex = pixel_world(app)
    r = run_routine('''
def run(w):
    w.select(w.find(text="Plan")[0], "Premium")
    w.adjust(w.find(role="Slider")[0], -2)
    w.done(w.find(text="Plan")[0].value)
''', w)
    assert r.success and r.summary == "Premium"
    assert ("select", "Plan", "Premium") in ex.calls and ("adjust", "Volume", -2) in ex.calls


def test_api_doc_and_author_prompt_cover_games_and_widgets():
    for line in ("w.select(el,", "w.adjust(el,", "w.key_down(", "w.window()", "w.pixel(x, y)", "w.pixels(x, y, w, h)",
                 "(234, 51, 35)", "tol=60"):
        assert line in API_DOC, line
    from wingman import author

    assert "no element for what you need (a canvas, a game), read it with w.window() and w.pixels()" in author.WRITE_SYSTEM


# ---------------------------------------------------------------- the select action


def test_select_action_is_parsed_and_documented():
    a = parse_action('{"action": "select", "element": 4, "text": "Medium"}')
    assert (a.kind, a.element, a.text) == ("select", 4, "Medium")
    from wingman.actions import ActionParseError

    with pytest.raises(ActionParseError):
        parse_action('{"action": "select", "text": "Medium"}')
    with pytest.raises(ActionParseError):
        parse_action('{"action": "key_down", "keys": "left"}')  # skill-only kinds are not offered to models
    assert '"action": "select"' in live_system_prompt(True, False, 0, 3) and '"action": "select"' in system_prompt(True)


def test_a_select_step_is_recorded_as_a_macro_and_replayed(tmp_path):
    from wingman.skills import SkillStore

    app = FakeApp(name="Settings")
    app.add("AXPopUpButton", "Plan", value="Basic")
    app.add("AXButton", "Save", handler=lambda a, action: setattr(a.elements[0], "label", "Plan (saved)"))
    sess, brain, logs = live_session(tmp_path, [
        [{"action": "select", "element": 1, "text": "Premium"}],
        [{"action": "click", "element": 2}],
        [{"check": "saved", "complete": True}],
        [{"check": "saved", "complete": True}],
    ], app)
    ex = LaneExecutor(app)
    sess.runner.executor = ex
    sess.submit_text("switch to the premium plan")
    run_until_idle(sess)
    skill = SkillStore(tmp_path).all()[0]
    assert skill.steps[0] == {"action": {"kind": "select", "text": "Premium"},
                              "target": {"role": "AXPopUpButton", "label": "Plan", "index": 0}}
    app.elements[0].label, app.elements[0].value = "Plan", "Basic"
    ex.calls.clear()
    sess.submit_text("switch to the premium plan")
    run_until_idle(sess)
    assert ex.calls[0] == ("select", "Plan", "Premium") and len(brain.calls) == 4
