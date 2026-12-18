"""The reactive-model engine (live/engine.py) and its brains (live/reactive.py), with fakes only: no screen, no
network, no model."""

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from fakes import FakeApp
from wingman.actions import Action
from wingman.config import Settings
from wingman.control import Control
from wingman.live import reactive as fb
from wingman.live.engine import (BrainEvent, Engine, FrameDiff, Knobs, Observation, RequestBrain, Shot, Spend,
                                 view_of)
from wingman.models import Usage
from wingman.perception import Element
from wingman.perception import Observation as Read
from wingman.runner import ActionRunner

RED, GREEN = (200, 30, 40), (40, 200, 60)


def page(colour, w=200, h=120):
    img = Image.new("RGB", (w, h), (240, 240, 240))
    img.paste(Image.new("RGB", (100, 60), colour), (50, 30))
    return img


class Frames:
    """A window whose box turns green `green_after` seconds in, and back to red right after a press (as the page
    does); frames every `period` seconds."""

    def __init__(self, green_after=0.15, period=0.01, app=None):
        self.t0 = time.monotonic()
        self.green_after, self.period, self.app = green_after, period, app
        self.visible, self.stale = True, False
        self.green_at = self.t0 + green_after
        self.presses_seen = 0

    def colour(self):
        if self.app is not None and len(self.app.log) > self.presses_seen:  # a press: red again, a new wait
            self.presses_seen = len(self.app.log)
            self.green_at = time.monotonic() + self.green_after
        return GREEN if time.monotonic() >= self.green_at else RED

    def next(self, after, timeout):
        time.sleep(self.period)
        now = time.monotonic()
        return Shot(page(self.colour()), 100, 50, 200, 120, now, time.time(), self.stale)

    def stop(self):
        pass


class ColourBrain(RequestBrain):
    """A fake reactive model: presses when the centre of the frame is green."""

    name, provider, cloud, profile, view, px = "fake", "local", False, None, "window", 256

    def __init__(self, delay=0.02, max_inflight=1, cloud=False, profile=None):
        super().__init__()
        self.delay, self.max_inflight, self.cloud, self.profile = delay, max_inflight, cloud, profile
        self.seen: list[Observation] = []

    def decide(self, obs):
        self.seen.append(obs)
        time.sleep(self.delay)
        img = obs.frame.image
        r, g, b = img.getpixel((img.width // 2, img.height // 2))
        word = "press" if g > r else "wait"
        ev = fb.parse(word, obs, "space")
        ev.first_token = time.monotonic()
        ev.usage = Usage(input_tokens=80, output_tokens=1) if self.cloud else None
        return ev


def engine(brain, app=None, knobs=None, control=None, read="ok", logs=None, records=None, task=True):
    app = app or FakeApp(name="Google Chrome", pid=42)
    runner = ActionRunner(app, lambda d, r: True, "risky", None, log=lambda *_: None)
    reader = None
    if read == "ok":
        reader = lambda pid: Read("Google Chrome", [], pid=pid)  # noqa: E731
    elif callable(read):
        reader = read
    logs = logs if logs is not None else []
    records = records if records is not None else []
    from fakes import ScriptedBrain

    s = Settings(home=None, brain="fast")  # no run folder: nothing is written
    e = Engine(s, ScriptedBrain([]), None, app, runner, control or Control(), log=logs.append,
               on_event=records.append, reactive=brain, knobs=knobs or Knobs(fps=100, max_hz=100), read=reader,
               frames_for=lambda pid, title, fps: Frames(app=app), key_window=lambda pid: "Reaction - Google Chrome")
    if read is None:
        e.read = None  # no reader of the window at all
    e.task_active = task  # a Reactive run acts inside a task: the gate refuses a change with none
    return e, app, logs, records


def real_lane(e):
    """The engine's runner on the real executor and driver (lanes.Driver, MacExecutor) over a fake backend whose
    window list says every click lands in the target window, as a real-cursor click needs. Returns the backend."""
    from test_lanes import FakeBackend, button

    from wingman.executor import MacExecutor

    fb = FakeBackend(button())
    e.runner.executor = MacExecutor(backend=fb, watcher=e.control.unobserved)
    e.runner.mode = "drive"
    return fb


def clicked(fb) -> list:
    """The points the fake backend clicked with the real cursor."""
    return [c[1] for c in fb.calls if c[0] == "hid_click"]


def run_until(e, n_actions, timeout=5.0, **kw):
    deadline = time.monotonic() + timeout
    app = kw.pop("app")
    kw.setdefault("title", "Reaction - Google Chrome")
    return e.run("Reaction test: press when it is green", 42, app="Google Chrome",
                 should_stop=lambda: "enough" if len(app.log) >= n_actions else
                 ("timeout" if time.monotonic() > deadline else ""), **kw)


def test_the_engine_presses_on_green_through_the_runner_and_never_on_red():
    brain = ColourBrain()
    e, app, logs, records = engine(brain)
    why = run_until(e, 3, app=app)
    assert why == "enough"
    assert app.log[:3] == [("key", None, "space")] * 3  # posted through the runner (its guards), as keys
    pressed = [r for r in records if r.get("event") == "action"]
    assert len(pressed) >= 3 and all(r["timing"]["decided_ms"] >= r["timing"]["sent_ms"] >= 0 for r in pressed)
    end = [r for r in records if r.get("event") == "reactive" and r.get("stage") == "end"][0]
    assert end["actions"] >= 3 and end["frames"] > 0 and end["reason"] == "enough"
    # no press was decided on a red frame
    assert all(t["action"] != "key" or t.get("dropped") for t in e.trace if t["raw"] == "wait")


def test_answers_about_frames_from_before_the_last_action_are_dropped():
    """With requests in flight, a frame captured before a press must not cause a second press (a false start)."""
    brain = ColourBrain(delay=0.05, max_inflight=3)
    e, app, logs, records = engine(brain, knobs=Knobs(fps=100, max_hz=100, overlap=3))
    run_until(e, 4, app=app)
    pressed_frames = [t for t in e.trace if t["action"] == "key" and not t.get("dropped")]
    acted = sorted(r for r in (t.get("acted") for t in pressed_frames) if r)
    for t in pressed_frames:  # every press acted on came from a frame captured after the previous press
        earlier = [a for a in acted if a < t["acted"]]
        assert not earlier or t["captured"] > max(earlier)


def test_overlap_applies_only_in_a_timed_phase_and_the_settings_bound_it():
    brain = ColourBrain(max_inflight=3)
    e, *_ = engine(brain, knobs=Knobs(overlap=3))
    from wingman.live.engine import _TaskState

    st = _TaskState("g", 1, "a", time.monotonic())
    assert e.overlap(st) == 1  # no action yet: not timed
    st.last_action = time.monotonic()
    assert e.overlap(st) == 3
    st.last_action = time.monotonic() - 10
    assert e.overlap(st) == 1
    with pytest.raises(ValueError):
        s = Settings()
        s.reactive_overlap = 4
        s.validate()


def test_gating_asks_only_when_the_frame_changed():
    brain = ColourBrain()
    e, app, *_ = engine(brain, knobs=Knobs(fps=100, max_hz=100, gating=True))
    run_until(e, 2, app=app)
    gated = len(brain.seen)
    brain2 = ColourBrain()
    e2, app2, *_ = engine(brain2, knobs=Knobs(fps=100, max_hz=100, gating=False))
    run_until(e2, 2, app=app2)
    assert gated < len(brain2.seen)


def test_the_polling_cap_limits_requests():
    brain = ColourBrain(delay=0.0)
    e, app, *_ = engine(brain, knobs=Knobs(fps=100, max_hz=5))
    t = time.monotonic()
    e.run("g", 42, should_stop=lambda: "t" if time.monotonic() - t > 0.6 else "")
    assert len(brain.seen) <= 5


def test_stop_word_esc_esc_and_pause_end_the_run():
    for event, want in (("killed", "stopped"), ("paused", "paused")):
        c = Control()
        getattr(c, event).set()
        e, app, *_ = engine(ColourBrain(), control=c)
        assert e.run("g", 42) == want
    e, app, *_ = engine(ColourBrain())
    assert e.run("g", 42, should_stop=lambda: "new input") == "new input"


def test_it_idles_while_the_window_is_covered():
    e, app, logs, _ = engine(ColourBrain())
    frames = Frames(app=app)
    frames.stale = True
    e.frames_for = lambda pid, title, fps: frames
    t = time.monotonic()
    e.run("g", 42, should_stop=lambda: "t" if time.monotonic() - t > 0.3 else "")
    assert any("covered" in line for line in logs) and not e.reactive.seen


# --- what leaves the Mac


def cloud_brain():
    return ColourBrain(cloud=True, profile=fb.OpenAIReactive().profile)


def test_a_cloud_brain_is_announced_once_and_its_actions_carry_the_cloud_mark():
    brain = cloud_brain()
    brain.provider, brain.name = "OpenAI", "gpt-4.1-mini"
    e, app, logs, records = engine(brain)
    run_until(e, 1, app=app)
    run_until(e, 2, app=app)
    assert sum("Live mode: sending this window to OpenAI (gpt-4.1-mini)" in line for line in logs) == 1
    assert all(r["said"].startswith("☁ ") for r in records if r.get("event") == "action")


def test_password_fields_are_blacked_out_before_a_frame_is_sent():
    pw = Element(1, "AXSecureTextField", "Password", "", 110, 60, 40, 20, secure=True)
    brain = cloud_brain()
    e, app, *_ = engine(brain, read=lambda pid: Read("Google Chrome", [pw], pid=pid))
    run_until(e, 1, app=app, timeout=1.0)
    img = brain.seen[0].frame.image
    g = brain.seen[0].frame.geometry
    x, y = g.to_image(130, 70)
    assert img.getpixel((int(x), int(y))) == (0, 0, 0)


def test_a_cloud_brain_is_sent_nothing_without_a_fresh_read_of_the_window():
    def broken(pid):
        raise RuntimeError("no Accessibility")

    for kw, said in (({"read": None}, "cannot read the window"), ({"read": broken}, "cannot read the window")):
        brain = cloud_brain()
        e, app, logs, _ = engine(brain, task=False, **kw)
        t = time.monotonic()
        e.run("g", 42, should_stop=lambda: "t" if time.monotonic() - t > 0.3 else "")
        assert not brain.seen and any(said in line for line in logs)


def test_a_cloud_brain_is_sent_nothing_when_the_read_was_of_another_window():
    """The reader reads the app's focused window; masking a frame of the watched window from a read of another
    window (two Chrome windows) would leave its password fields visible: nothing is sent."""
    brain = cloud_brain()
    e, app, logs, _ = engine(brain)
    e.key_window = lambda pid: "My mail - Google Chrome"  # the focused window is not the one captured
    t = time.monotonic()
    e.run("g", 42, title="Reaction - Google Chrome", should_stop=lambda: "t" if time.monotonic() - t > 0.3 else "")
    assert not brain.seen and any("cannot read the window it captures" in line for line in logs)


def test_an_inspected_connection_is_refused_unless_allowed_for_that_host():
    with pytest.raises(fb.InspectedConnection):
        fb.OpenAIReactive(tls_inspected=lambda host: True).check_connection()
    fb.OpenAIReactive(tls_inspected=lambda host: True, allowed_inspected=["api.openai.com"]).check_connection()
    fb.OpenAIReactive(tls_inspected=lambda host: False).check_connection()


# --- spend


def test_spend_is_metered_at_list_price_and_the_hard_cap_pauses_with_one_line():
    profile = fb.OpenAIReactive().profile
    sp = Spend(profile)
    cost = sp.charge(Usage(input_tokens=1_000_000, output_tokens=1_000_000))
    assert cost == pytest.approx(0.40 + 1.60)
    brain = cloud_brain()
    e, app, logs, records = engine(brain, knobs=Knobs(fps=100, max_hz=100))
    e.spend.set_caps(hourly=0.0008, soft=0.0001, daily=10)  # room for a few calls past one reserve (0.0006)
    why = run_until(e, 50, app=app)
    assert why == "budget"
    assert sum("Paused: hosted models reached the hourly cap" in line for line in logs) == 1
    assert e.spend.last_hour() <= 0.0008
    end = [r for r in records if r.get("stage") == "end"][0]
    assert end["cost"] > 0 and end["calls"] >= 1


def test_near_the_soft_target_it_lowers_overlap_then_the_rate():
    brain = cloud_brain()
    brain.max_inflight = 3
    e, app, logs, _ = engine(brain, knobs=Knobs(overlap=3, max_hz=8))
    e.spend.set_caps(hourly=5, soft=0.01, daily=10)
    from wingman.live.engine import _TaskState

    st = _TaskState("g", 1, "a", time.monotonic())
    st.last_action = time.monotonic()
    assert e.overlap(st) == 3
    e.spend.charge(Usage(input_tokens=2000, output_tokens=0), profile=brain.profile)  # $0.0008 in seconds: >> $0.01/h
    assert e.overlap(st) == 1
    st.diff = FrameDiff()
    assert e.max_hz(st) < 8
    assert any("near the spend target" in line for line in logs)


# --- the real cursor


def test_a_click_with_no_element_needs_the_real_cursor_switch():
    e, app, *_ = engine(ColourBrain())
    from wingman.live.engine import _TaskState

    st = _TaskState("g", 42, "Chrome", time.monotonic())
    out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Chrome", [], pid=42), None)
    assert "real-cursor switch is off" in out and not app.log


def test_with_the_switch_on_it_says_so_once_and_gives_the_cursor_back_when_you_move():
    c = Control()
    c.tap_ok = True  # the input watcher is running
    logs, records = [], []
    e, app, *_ = engine(ColourBrain(), control=c, knobs=Knobs(real_cursor=True), logs=logs, records=records)
    real_lane(e)
    from wingman.live.engine import _TaskState

    st = _TaskState("g", 42, "Chrome", time.monotonic())
    e._cursor_click(st, Action("click_at", x=10, y=10), Read("Chrome", [], pid=42), None)
    e._cursor_click(st, Action("click_at", x=12, y=10), Read("Chrome", [], pid=42), None)
    assert sum("Using your cursor" in line for line in logs) == 1
    c.last_user_input = time.monotonic() + 1  # you moved
    assert e._stop_reason(st, lambda: "") == "cursor"
    assert e.cursor_revoked and any("Gave your cursor back" in line for line in logs)
    assert [r["stage"] for r in records if r.get("event") == "cursor"] == ["take", "give_back"]
    out = e._cursor_click(st, Action("click_at", x=10, y=10), Read("Chrome", [], pid=42), None)
    assert "took your cursor back" in out  # never on its own: only after you say resume


# --- frames


def test_frame_diff_finds_the_changed_region_and_masks_cells_that_always_change():
    d = FrameDiff()
    a = Shot(page(RED, 320, 200), 0, 0, 320, 200, 0, 0)
    d.update(a)
    d.shown()
    b = Shot(page(GREEN, 320, 200), 0, 0, 320, 200, 0, 0)
    assert d.update(b)
    x, y, w, h = d.region(b)
    assert x <= 50 and y <= 30 and x + w >= 150 and y + h >= 90 and w < 200
    d2 = FrameDiff()
    for i in range(40):  # a corner that flickers every frame (a spinner)
        img = page(RED, 320, 200)
        img.paste(Image.new("RGB", (20, 20), (0, 0, 0) if i % 2 else (255, 255, 255)), (300, 180))
        d2.update(Shot(img, 0, 0, 320, 200, 0, 0))
        d2.shown()
    assert d2.always()[-1, -1] and not d2.always()[5, 10]


def test_view_crops_scales_and_maps_back_to_screen_points():
    shot = Shot(page(GREEN, 400, 200), 100, 50, 400, 200, 0, 0)
    img, geo = view_of(shot, (150, 80, 200, 100), 128)
    assert max(img.size) == 128
    assert geo.to_points(0, 0) == pytest.approx((150, 80))
    assert geo.to_points(img.width, img.height) == pytest.approx((350, 180))


# --- answers


def obs_with_frame():
    shot = Shot(page(GREEN, 400, 200), 100, 50, 400, 200, 0, 0)
    img, geo = view_of(shot, None, 256)
    from wingman.live.engine import Frame

    return Observation("g", frame=Frame(1, img, geo, 0, 0, True, False))


def test_answers_map_to_engine_actions_and_positions_by_mode():
    o = obs_with_frame()
    clicks = fb.offered(True)
    assert fb.parse("press", o, "space").action.keys == "space"
    assert fb.parse("wait", o, "space").action.kind == "wait"
    assert fb.parse("maybe", o, "space").action.kind == "wait"
    assert fb.parse("done", o, "space", words=frozenset({"press", "wait", "done"})).kind == "propose_done"
    assert fb.parse("click 12", o, "space", "element", clicks).action.element == 12
    at = fb.parse("click 500 500", o, "space", "grounding", clicks).action
    assert at.kind == "click_at" and (at.x, at.y) == pytest.approx((300, 150))
    assert fb.point_of("click 3", o.frame, "pixel_mark", marks=[(3, (10.0, 20.0))]) == (10.0, 20.0)
    assert fb.point_of("click 3", o.frame, "pixel_mark") is None


def test_the_instruction_is_short_and_task_driven():
    text = fb.instruction("Reaction test: press when it says GO.", "space")
    assert text == "Look at the screen. Reaction test: press when it says GO. Reply with exactly one word: `press` or `wait`."


def test_the_cloud_brain_acts_on_the_first_word_and_meters_the_whole_call():
    class Client:
        last_usage = None

        def stream(self, system, text, image=None, **kw):
            self.last_usage = Usage(input_tokens=84, output_tokens=1)
            yield "press"
            yield ""

    brain = fb.OpenAIReactive(client=Client())
    got = []
    brain._emit = got.append
    end = brain.decide(obs_with_frame())
    assert got[0].action.kind == "key" and got[0].first_token is not None
    assert end.kind == "usage" and end.usage.input_tokens == 84


def test_the_local_brain_refuses_a_model_that_is_not_downloaded(monkeypatch):
    monkeypatch.setattr(fb, "local_path", lambda repo: None)
    pytest.importorskip("mlx_vlm")
    with pytest.raises(RuntimeError, match="doctor --get-reactive-model"):
        fb.LocalReactive("holo").warm()


def test_settings_and_flags_pick_the_reactive_model():
    from wingman.cli import build_parser, _settings

    args = build_parser().parse_args(["run", "--brain", "fast", "--reactive-model", "openai", "x"])
    args.config = None
    s = _settings(args)
    assert s.brain == "fast" and s.reactive_model == "openai"
    assert isinstance(fb.make_reactive_model(s), fb.OpenAIReactive)
    s.reactive_model = "lfm"
    assert fb.make_reactive_model(s).repo == "mlx-community/LFM2.5-VL-450M-8bit"


class OneWindow:
    """perception.MacWindows for one Chrome window."""

    def running(self):
        return [("Google Chrome", 42)]

    def titles(self, pid):
        return ["Reaction - Google Chrome"] if pid == 42 else []

    def raise_window(self, pid, title):
        return True


def test_brain_fast_runs_a_task_end_to_end_in_the_live_session(tmp_path):
    """`--brain fast`: the session keeps the run folder, the target and stop handling; the engine does the work."""
    import json

    from fakes import FakeScreen, ScriptedBrain
    from wingman.live.headless import HeadlessAgent

    app = FakeApp(name="Google Chrome", pid=42)
    s = Settings(home=tmp_path, brain="fast", reactive_max_actions=3)
    brain = cloud_brain()
    a = HeadlessAgent(s, log=lambda line: None, brain=ScriptedBrain([]), observer=app, executor=app,
                      screen=FakeScreen(), control=Control(), clients=(None, None),
                      frontmost=lambda: ("Google Chrome", 42), poll=0.005, reactive=brain, windows=OneWindow())
    a.session.engine.frames_for = lambda pid, title, fps: Frames(app=app)
    a.session.engine.key_window = lambda pid: "Reaction - Google Chrome"
    a.session.engine.k.fps = a.session.engine.k.max_hz = 100
    try:
        result = a.run("Reaction test: press when it is green", timeout=10, app="Google Chrome")  # pinned
    finally:
        a.close()
    assert not result["timed_out"]
    assert [x[0] for x in app.log] == ["key"] * 3
    records = [json.loads(line) for line in next(tmp_path.glob("runs/*/run.jsonl")).read_text().splitlines()]
    end = [r for r in records if r.get("event") == "reactive" and r.get("stage") == "end"][0]
    assert end["actions"] == 3 and end["cost"] > 0 and end["reason"] == "actions"
    assert records[-1]["event"] == "task_end"


def test_frames_come_from_the_window_on_any_display_with_points_mapped_there():
    """docs/todos.md B1: a window on a second display left of and above the main one (negative coordinates), captured
    at 2 pixels per point, is mapped to its own screen points: crops, regions and clicks land on that display."""
    from wingman.live.engine import Frame, WindowFrames
    from wingman.pixels import WindowFrame

    class SecondDisplayWindow:  # the window at (-1700, -900) on a Retina display left of and above the main one
        def grab(self):
            img = np.asarray(page(GREEN, 800, 480))  # 400 x 240 points at 2x
            return WindowFrame(img, -1700.0, -900.0, 400.0, 240.0, time.monotonic())

    class Stream:
        def __init__(self, fps, grab):
            self.grab = grab

        def start(self):
            pass

        def stop(self):
            pass

    frames = WindowFrames(1, fps=10, pixels=SecondDisplayWindow(), stream=Stream(10, None))
    frames._grab()
    shot = frames.next(0.0, 0.1)
    assert (shot.x, shot.y, shot.image.size) == (-1700.0, -900.0, (400, 240))  # scaled to points
    img, geo = view_of(shot, None, 256)
    assert geo.to_points(0, 0) == pytest.approx((-1700, -900))
    assert geo.to_points(img.width, img.height) == pytest.approx((-1300, -660))
    o = Observation("g", frame=Frame(1, img, geo, 0, 0, True, False))
    at = fb.parse("click 500 500", o, "space", "grounding", fb.offered(True)).action
    assert (at.x, at.y) == pytest.approx((-1500, -780))  # the window's centre, on the second display
    d = FrameDiff()
    d.update(shot)
    d.shown()
    red = Shot(page(RED, 400, 240), -1700, -900, 400, 240, 0, 0)
    d.update(red)
    x, y, w, h = d.region(red)
    assert -1700 <= x < -1600 and -900 <= y < -850 and x + w <= -1300


# ------------------------------------------------------------------------------- S1 review fixes (items 1-6)

def test_only_what_the_prompt_offered_is_acted_on():
    """Review item 5: "press" is always the set key; click, done and element ids are not offered without the switch;
    a lone number is no point; OpenAI with the real-cursor switch reads "click X Y" on the 0-1000 grid."""
    o = obs_with_frame()
    for text in ("press cmd+q", "Press escape", "press tab", "`Press enter`"):
        ev = fb.parse(text, o, "space")
        assert ev.action.kind == "key" and ev.action.keys == "space"
    for text in ("click 1", "click 500 500", "done"):
        ev = fb.parse(text, o, "space")
        assert ev.kind == "action" and ev.action.kind == "wait" and ev.invalid
    lone = fb.parse("click 12", o, "space", "grounding", fb.offered(True))
    assert lone.action.kind == "wait" and lone.invalid
    off_grid = fb.parse("click 1500 20", o, "space", "grounding", fb.offered(True))
    assert off_grid.action.kind == "wait" and off_grid.invalid
    b = fb.OpenAIReactive(clicks=True)
    assert b.pointing == "grounding" and b.tools == {"key", "click_at"}
    assert fb.OpenAIReactive().tools == {"key"} and fb.LocalReactive("lfm").tools == {"key"}


def test_the_engine_refuses_an_action_kind_its_brain_was_not_offered():
    class Clicker(ColourBrain):
        tools = frozenset({"key"})

        def decide(self, obs):
            ev = super().decide(obs)
            ev.action = Action("click", element=1)
            ev.kind = "action"
            return ev

    e, app, logs, records = engine(Clicker())
    deadline = time.monotonic() + 1.0
    e.run("g", 42, should_stop=lambda: "t" if time.monotonic() > deadline else "")
    assert app.log == []
    refused = [r for r in records if r.get("event") == "action"]
    assert refused and all("not offered" in r["outcome"] for r in refused)


def test_a_reply_from_an_earlier_run_never_acts_in_the_next_one():
    """Review item 3: a slow answer of a stopped run arrives during the next run: dropped, not pressed."""
    brain = ColourBrain(delay=0.4)
    e, app, logs, records = engine(brain)
    e.run("g", 42, title="Reaction", should_stop=lambda: "stop" if brain.seen else "")  # call still in flight
    assert app.log == []
    started = time.monotonic()
    e.run("g", 42, title="Reaction", should_stop=lambda: "t" if time.monotonic() - started > 0.2 else "")
    assert app.log == []  # the first run's press came during the second run and was dropped
    end = [r for r in records if r.get("event") == "reactive" and r.get("stage") == "end"][-1]
    assert end["actions"] == 0


def _timed_state(e, frames):
    """A task state in a timed phase whose frame diff has seen `frames` (the last is the window now)."""
    from wingman.live.engine import _TaskState

    st = _TaskState("g", 42, "Google Chrome", time.monotonic(), run=1, diff=FrameDiff())
    for shot in frames:
        st.diff.update(shot)
    st.last_action = time.monotonic() - 1.0  # a timed phase
    return st


def _reply(st, shot, decided_after):
    from wingman.live import change
    from wingman.live.engine import BrainEvent, Frame

    frame = Frame(1, shot.image, None, shot.ts, 0, True, False)
    return BrainEvent("action", Observation("g", frame=frame, run=1, fp=change.fingerprint(shot.image), sent=shot.ts),
                      Action("key", keys="space"), decided=shot.ts + decided_after, first_token=shot.ts)


def test_a_go_that_went_back_to_wait_before_the_reply_is_not_acted_on():
    """Review item 4: in a timed phase, a decision about a GO frame that arrives after the page went back to Wait
    is dropped (the frame diff only rejects); with GO still showing, an OpenAI-speed reply (450 ms) is acted on."""
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    e.decisions.extend([0.45] * 10)  # what gpt-4.1-mini measured: the backstop becomes 0.9 s
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.45, 0)
    wait = Shot(page(RED, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _timed_state(e, [go, wait])
    e._handle(st, _reply(st, go, 0.45), lambda w: False, False)
    assert app.log == [] and st.drops == {"changed": 1}
    st = _timed_state(e, [go, Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)])
    st.title = "Reaction - Google Chrome"
    e._handle(st, _reply(st, go, 0.45), lambda w: False, False)
    assert app.log == [("key", None, "space")] and st.drops == {}
    assert e.max_age() == pytest.approx(0.9)


def test_a_click_is_judged_old_by_the_time_click_answers_take_not_by_the_short_waits():
    """The real run: "wait" in ~130 ms filled the median, so every ~340 ms click in a timed phase was "old"."""
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    e.decisions.extend([0.13] * 40)
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.34, 0)
    st = _timed_state(e, [go])
    st.title = "Reaction - Google Chrome"
    e._handle(st, _reply(st, go, 0.34), lambda w: False, False)
    assert st.drops == {"old": 1}  # the first: no click answer measured yet
    go2 = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.2, 0)
    st = _timed_state(e, [go2])
    st.title = "Reaction - Google Chrome"
    e._handle(st, _reply(st, go2, 0.34), lambda w: False, False)
    assert st.drops == {} and app.log == [("key", None, "space")]
    assert e.max_age() == pytest.approx(0.3) and e.max_age(acting=True) == pytest.approx(0.68)


def test_out_of_order_and_too_old_replies_are_dropped():
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(max_age=0.3))
    now = time.monotonic()
    go = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 2.0, 0)
    st = _timed_state(e, [go])
    st.title = "Reaction - Google Chrome"
    e._handle(st, _reply(st, go, 1.5), lambda w: False, False)  # 1.5 s > 0.3 s
    assert st.drops == {"old": 1}
    st.handled_ts = now
    e._handle(st, _reply(st, go, 0.05), lambda w: False, False)
    assert st.drops == {"old": 1, "out of order": 1} and app.log == []


def test_a_key_is_pressed_only_while_the_watched_window_has_the_keyboard():
    """Review item 2: another window of the same app in front would get the key: refused, said once."""
    e, app, logs, records = engine(ColourBrain())
    focused = {"title": "My mail - Google Chrome"}
    e.key_window = lambda pid: focused["title"]
    deadline = time.monotonic() + 0.6
    e.run("g", 42, title="Wingman bench: Reaction - Google Chrome",
          should_stop=lambda: "t" if time.monotonic() > deadline else "")
    assert app.log == []
    assert sum("not pressing" in line for line in logs) == 1
    focused["title"] = "Wingman bench: Reaction - Google Chrome"
    e.run("g", 42, title="Wingman bench: Reaction", should_stop=lambda: "t" if app.log else "")
    assert app.log[:1] == [("key", None, "space")]
    focused["title"] = None  # cannot tell: no key
    app.log.clear()
    deadline = time.monotonic() + 0.4
    e.run("g", 42, title="Wingman bench: Reaction", should_stop=lambda: "t" if time.monotonic() > deadline else "")
    assert app.log == []
    logs.clear()
    deadline = time.monotonic() + 0.4  # the run does not know its window: fail closed, said once
    e.run("g", 42, title="", should_stop=lambda: "t" if time.monotonic() > deadline else "")
    assert app.log == [] and sum("do not know which window" in line for line in logs) == 1


def test_real_cursor_never_wins_waits_for_quiet_and_gives_back_on_any_input():
    """Review item 6: cursor use Never wins; no click while you are active (it says it waits); no grace after a
    click; a pause from the etiquette guard is a give-back too."""
    from wingman.live.engine import Frame, _TaskState

    control = Control()
    control.tap_ok = True  # the input watcher is running
    e, app, logs, records = engine(ColourBrain(), knobs=Knobs(real_cursor=True), control=control)
    real_lane(e)
    st = _TaskState("g", 42, "Google Chrome", time.monotonic(), run=1)
    read = Read("Google Chrome", [], pid=42)
    frame = Frame(1, page(GREEN, 10, 10), None, time.monotonic(), 0, True, False)
    e.runner.mode = "background"
    assert "Never" in e._cursor_click(st, Action("click_at", x=5, y=5), read, frame)
    e.runner.mode = "drive"
    control.last_user_input = time.monotonic()  # you are using the mouse right now
    out = e._cursor_click(st, Action("click_at", x=5, y=5), read, frame)
    assert out.startswith("not done: waiting") and any("waiting for you" in line for line in logs)
    control.last_user_input = time.monotonic() - 10
    e._cursor_click(st, Action("click_at", x=5, y=5), read, frame)
    assert st.cursor_at is not None and st.cursor_at <= time.monotonic()  # no grace period
    control.last_user_input = time.monotonic()
    assert e._stop_reason(st, lambda: "") == "cursor"
    assert any(r.get("stage") == "give_back" for r in records)
    st2 = _TaskState("g", 42, "Google Chrome", time.monotonic(), run=1)
    st2.cursor_at = time.monotonic()
    control.paused.set()  # etiquette paused it: your input right after a foreground action
    assert e._stop_reason(st2, lambda: "") == "cursor"
    assert sum(r.get("stage") == "give_back" for r in records) == 2


def test_the_local_model_loads_from_its_cache_folder_with_no_connection(monkeypatch, tmp_path):
    """Review item 1: offline is set before Hugging Face is imported, and the model is loaded by its folder, never
    by its repo name (load(repo) asks huggingface.co); with sockets blocked a warm load connects nowhere."""
    import socket
    import sys
    import types

    def no_network(*a, **k):
        raise AssertionError("a network connection was attempted")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    folder = tmp_path / "snap"
    folder.mkdir()
    loaded, offline_at_import = [], []

    hub = types.ModuleType("huggingface_hub")

    def snapshot_download(repo, local_files_only=False):
        assert local_files_only
        offline_at_import.append(__import__("os").environ.get("HF_HUB_OFFLINE"))
        return str(folder)

    hub.snapshot_download = snapshot_download
    mlx = types.ModuleType("mlx_vlm")

    def load(path):
        loaded.append(path)
        raise RuntimeError("stop after load")  # the rest needs real weights

    mlx.load = load
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setitem(sys.modules, "mlx_vlm", mlx)
    with pytest.raises(RuntimeError, match="stop after load"):
        fb.LocalReactive("holo").warm()
    assert loaded == [str(folder)] and offline_at_import == ["1"]


def test_a_reply_after_one_that_ended_the_task_is_not_acted_on():
    """A human-verification check met by one reply ends the task inside the runner: a reply queued behind it in the
    same drain must not act on the dead task."""
    e, app, logs, records = engine(ColourBrain())
    e.task_active = True
    real_run = e.runner.run

    def meets_a_check(action, read, *a):
        e._human_check("That is a human-verification check: those are for you.")
        return "not done: a human-verification check"

    e.runner.run = meets_a_check
    now = time.monotonic()
    first = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.2, 0)
    second = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    from wingman.live.engine import _TaskState

    st = _TaskState("g", 42, "Google Chrome", now, run=1, diff=FrameDiff(), hosted=True, brain=e.reactive,
                    title="Reaction - Google Chrome")
    e._handle(st, _reply(st, first, 0.05), lambda w: False, False)
    assert not e.task_active
    e.runner.run = real_run
    e._handle(st, _reply(st, second, 0.05), lambda w: False, False)
    assert app.log == [] and st.drops == {"ended": 1}


def test_after_a_no_a_queued_decision_is_dropped_and_the_gate_itself_refuses_it_and_a_running_script():
    """F5: he says no at the gate to a Reactive press; the task ends. A reply queued behind it is dropped before the
    runner (engine_frames: the task ended); and the same decision acted on anyway, or a script still running, is
    refused by the gate itself (shut until a new task), whatever says a task is on, with no second question."""
    from wingman.live.engine import _TaskState
    from wingman.live.yours import SHUT

    e, app, logs, records = engine(ColourBrain())
    e.task_active = True
    asked = []
    e.runner.confirm = lambda d, r: asked.append(d) or False
    now = time.monotonic()
    first = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.2, 0)
    second = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _TaskState("g", 42, "Google Chrome", now, run=1, diff=FrameDiff(), hosted=True, brain=e.reactive,
                    title="Reaction - Google Chrome")
    e._handle(st, _reply(st, first, 0.05), lambda w: False, False)
    assert len(asked) == 1 and not e.task_active and app.log == []
    runs, real_run = [], e.runner.run
    e.runner.run = lambda *a: runs.append(a) or real_run(*a)
    e._handle(st, _reply(st, second, 0.05), lambda w: False, False)
    assert st.drops == {"ended": 1} and runs == []  # dropped before it reached the runner
    e.task_active = True
    e._act(st, Action("key", keys="space"), _reply(st, second, 0.05), {})  # the queued decision, acted on anyway
    assert len(runs) == 1 and app.log == []  # it reached the runner, and the gate refused it
    out = e.runner.run(Action("key", keys="space"), Read("Google Chrome", [], pid=42))  # a script still running
    assert out == f"not done: {SHUT}" and app.log == [] and len(asked) == 1


def test_a_decision_of_a_run_inside_a_task_that_has_ended_is_refused_by_the_gate():
    """With no task running the gate refuses."""
    from wingman.live.engine import _TaskState
    from wingman.live.yours import NO_TASK

    e, app, logs, records = engine(ColourBrain(), task=False)
    now = time.monotonic()
    shot = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _TaskState("g", 42, "Google Chrome", now, run=1, diff=FrameDiff(), hosted=True, brain=e.reactive,
                    title="Reaction - Google Chrome")
    assert not e.task_active  # it ended some other way (Stop, a human check)
    real_run, outs = e.runner.run, []
    e.runner.run = lambda *a: outs.append(real_run(*a)) or outs[-1]
    e._act(st, Action("key", keys="space"), _reply(st, shot, 0.05), {})
    assert outs == [f"not done: {NO_TASK}"] and app.log == []


def test_event_ids_are_unique_when_taken_from_many_threads_at_once():
    """Calls are published from the learner thread and a Reactive model's workers too: no two share an id."""
    import sys

    from wingman.live import events as ev

    stream = ev.Stream()
    got: list[int] = []
    before = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        def take():
            got.extend(stream.next_id() for _ in range(5000))

        threads = [threading.Thread(target=take) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(before)
    assert len(got) == len(set(got)) == 40000


def _paired(events):
    from wingman.live import events as ev

    starts = [x.id for x in events if isinstance(x, ev.ActionStart)]
    ends = [x for x in events if isinstance(x, ev.ActionEnd)]
    return starts, ends


def test_an_action_whose_runner_raises_still_ends_in_the_stream_reactive_model():
    e, app, logs, records = engine(ColourBrain())
    published = []
    e.events.sink = published.append

    def broken(action, read, *a):
        raise RuntimeError("the executor fell over")

    e.runner.run = broken
    now = time.monotonic()
    shot = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    from wingman.live.engine import _TaskState

    st = _TaskState("g", 42, "Google Chrome", now, run=1, diff=FrameDiff(), brain=e.reactive,
                    title="Reaction - Google Chrome")
    with pytest.raises(RuntimeError):
        e._handle(st, _reply(st, shot, 0.05), lambda w: False, False)
    starts, ends = _paired(published)
    assert len(starts) == 1 and [x.id for x in ends] == starts
    assert not ends[0].ok and "fell over" in ends[0].outcome


def test_an_action_whose_runner_raises_still_ends_in_the_stream_text_brain():
    from test_live import run_until_idle, session

    sess, brain, ex, logs = session([[{"action": "click", "element": 1}]])
    published = []
    sess.events.sink = published.append

    def broken(action, read, *a):
        raise RuntimeError("the executor fell over")

    sess.runner.run = broken
    sess.submit_text("write a letter")
    run_until_idle(sess, 3)
    starts, ends = _paired(published)
    assert starts and [x.id for x in ends] == starts and not ends[0].ok and "fell over" in ends[0].outcome


def test_a_frame_is_masked_and_judged_fresh_from_the_same_read(monkeypatch):
    """The window reader runs on its own thread: if a read of the watched window lands between taking the mask and
    checking freshness, a frame masked with another window's password fields would be judged fresh and sent. The
    mask and the freshness come from one snapshot, so that frame is not sent."""
    from wingman.live import engine as engine_mod

    mine = Element(1, "AXSecureTextField", "Password", "", 110, 60, 40, 20, secure=True)  # the watched window's
    other = Element(1, "AXSecureTextField", "Password", "", 250, 140, 40, 20, secure=True)  # the mail window's

    class LandsBetweenCalls:
        """The mail window was read last; any later look at it finds the watched window's read just landed."""

        def __init__(self, *a):
            self.calls = 0

        def _state(self):
            self.calls += 1
            return ("My mail", [other]) if self.calls == 1 else ("Reaction", [mine])

        def snapshot(self, window="", frame=None, number=None):
            name, mask = self._state()
            return name == window, mask

        def read_now(self):  # the read taken with the capture: it lands as above
            return None

        def fresh(self, window=""):
            return self._state()[0] == window

        def masked(self):
            return self._state()[1]

        def empty(self):
            return False

        def latest(self):
            return []

        def latest_read(self):
            return None

        def stop(self):
            pass

    readers = []
    monkeypatch.setattr(engine_mod, "_Elements", lambda *a: readers.append(LandsBetweenCalls()) or readers[-1])
    brain = cloud_brain()
    e, app, *_ = engine(brain)
    t = time.monotonic()
    e.run("g", 42, title="Reaction - Google Chrome", should_stop=lambda: "t" if time.monotonic() - t > 0.3 else "")
    assert brain.seen
    for obs in brain.seen:  # every frame sent has the watched window's password field blacked out
        x, y = obs.frame.geometry.to_image(130, 70)
        assert obs.frame.image.getpixel((int(x), int(y))) == (0, 0, 0)


def test_a_stop_word_from_stop_when_ends_a_text_brain_task_instead_of_spinning():
    """stop_when (the bench's "page done") said during a text-brain task: the task ends with it, and no further look
    is taken (before, run() returned it at once on every tick and the task never ended)."""
    from test_live import session

    sess, brain, ex, logs = session([[{"action": "key", "keys": "tab"}]] * 10)
    sess.submit_text("write a letter")
    sess.tick(0)
    assert sess.task_active and len(brain.calls) == 1
    sess.stop_when = lambda: "page done"
    for _ in range(5):
        sess.tick(0)
    assert not sess.task_active and len(brain.calls) == 1
    assert any("page done" in line for line in logs)


def test_a_cloud_brain_is_sent_nothing_while_the_working_app_holds_secure_input():
    brain = cloud_brain()
    e, app, logs, _ = engine(brain)
    e.secure_input_pid = lambda: 42  # the watched app is taking a password
    t = time.monotonic()
    e.run("g", 42, title="Reaction - Google Chrome", should_stop=lambda: "t" if time.monotonic() - t > 0.3 else "")
    assert not brain.seen and any("secure input is on" in line for line in logs)


def test_a_look_whose_read_fails_still_writes_its_timing():
    from test_live import session

    sess, brain, ex, logs = session([[{"action": "key", "keys": "tab"}]])
    records = []
    sess.on_event = records.append
    def broken(vision, pid=None):
        raise RuntimeError("Accessibility stopped answering")

    sess.observer.observe = broken
    sess.submit_text("write a letter")
    sess.tick(0)
    timings = [r for r in records if r.get("event") == "pass" and "timing" in r]
    assert [t["timing"]["pass"] for t in timings] == [1] and brain.calls == []
    assert "total_s" in timings[0]["timing"]


def test_an_action_whose_runner_halts_still_ends_in_the_stream_both_brains():
    """Halt is a BaseException (world.py): an `except Exception` let it past the pairing."""
    from test_live import run_until_idle, session
    from wingman.live import events as ev
    from wingman.live.engine import _TaskState
    from wingman.world import Halt

    def halted(action, read, *a):
        raise Halt("stopped by you")

    e, app, logs, records = engine(ColourBrain())
    published = []
    e.events.sink = published.append
    e.runner.run = halted
    now = time.monotonic()
    shot = Shot(page(GREEN, 200, 120), 0, 0, 200, 120, now - 0.1, 0)
    st = _TaskState("g", 42, "Google Chrome", now, run=1, diff=FrameDiff(), brain=e.reactive,
                    title="Reaction - Google Chrome")
    with pytest.raises(Halt):
        e._handle(st, _reply(st, shot, 0.05), lambda w: False, False)
    starts, ends = _paired(published)
    assert len(starts) == 1 and [x.id for x in ends] == starts and not ends[0].ok

    sess, brain, ex, logs = session([[{"action": "click", "element": 1}]])
    published = []
    sess.events.sink = published.append
    sess.runner.run = halted
    sess.submit_text("write a letter")
    run_until_idle(sess, 3)
    starts, ends = _paired(published)
    assert starts and [x.id for x in ends] == starts and not ends[0].ok


def _after_task_end(published):
    """The task's own events that came after its TaskEnd."""
    from wingman.live import events as ev

    end = next(i for i, x in enumerate(published) if isinstance(x, ev.TaskEnd))
    task = published[end].task
    own = (ev.ActionStart, ev.ActionEnd, ev.CallStart, ev.Call, ev.Thought, ev.Model)
    return [type(x).__name__ for x in published[end + 1:] if isinstance(x, own) and x.task == task]


def _records_after_task_end(tmp_path):
    import json

    records = [json.loads(line) for line in next(tmp_path.glob("runs/*/run.jsonl")).read_text().splitlines()]
    end = next(i for i, r in enumerate(records) if r.get("event") == "e:task_end")
    return [r["event"] for r in records[end + 1:]
            if r.get("event") in ("e:action_end", "e:call", "pass", "action", "reactive")]


@pytest.mark.parametrize("passes", [
    [[{"action": "click", "element": 1}]],             # the runner meets a human check inside the action
    [[{"action": "done", "summary": "it is ticked"}]],  # a claim of done, accepted inside the model call
], ids=["human check", "done"])
def test_task_end_is_the_last_event_of_a_text_brain_task(tmp_path, passes):
    from fakes import live_session, run_until_idle

    app = FakeApp()
    app.add("AXCheckBox", "I'm not a robot")
    sess, brain, logs = live_session(tmp_path, passes, app)
    sess.skills.verifier = None
    published = []
    sess.events.sink = published.append
    sess.submit_text("tick the box")
    run_until_idle(sess)
    assert not sess.task_active and app.log == []
    assert _after_task_end(published) == [] and _records_after_task_end(tmp_path) == []


def test_task_end_is_the_last_event_of_a_reactive_task(tmp_path):
    """A human check met by one of the Reactive model's presses ends the task inside runner.run; its ActionEnd, the
    run's summary and any drained reply come before the TaskEnd."""
    from fakes import FakeScreen, ScriptedBrain
    from wingman.live.headless import HeadlessAgent

    app = FakeApp(name="Google Chrome", pid=42)
    s = Settings(home=tmp_path, brain="fast")
    a = HeadlessAgent(s, log=lambda line: None, brain=ScriptedBrain([]), observer=app, executor=app,
                      screen=FakeScreen(), control=Control(), clients=(None, None),
                      frontmost=lambda: ("Google Chrome", 42), poll=0.005, reactive=ColourBrain(), windows=OneWindow())
    e = a.session.engine
    e.frames_for = lambda pid, title, fps: Frames(app=app)
    e.key_window = lambda pid: "Reaction - Google Chrome"
    e.k.fps = e.k.max_hz = 100
    published = []
    e.events.sink = published.append

    def meets_a_check(action, read, *args):
        e.runner.stop("That is a human-verification check: those are for you.")
        return "not done: a human-verification check; stop and ask the user to do it"

    e.runner.run = meets_a_check
    try:
        result = a.run("Reaction test: press when it is green", timeout=10)
    finally:
        a.close()
    assert not result["timed_out"] and app.log == []
    assert _after_task_end(published) == [] and _records_after_task_end(tmp_path) == []


def test_a_stop_word_done_from_a_text_brain_task_is_not_called_the_reactive_models_proposal():
    from test_live import session

    sess, brain, ex, logs = session([[{"action": "key", "keys": "tab"}]] * 10)
    sess.submit_text("write a letter")
    sess.tick(0)
    sess.stop_when = lambda: "done"
    for _ in range(3):
        sess.tick(0)
    assert not sess.task_active
    assert not any("reactive model" in line for line in logs) and any("stopped: done" in line for line in logs)


class TwoWindows:
    """perception.MacWindows for Chrome with the task's window and one of yours ("Mail"); `front` is the one in
    front."""

    def __init__(self):
        self.front = "Reaction - Google Chrome"

    def running(self):
        return [("Google Chrome", 42)]

    def titles(self, pid):
        both = ["Reaction - Google Chrome", "Mail - Google Chrome"]
        return sorted(both, key=lambda t: t != self.front) if pid == 42 else []

    def raise_window(self, pid, title):
        return True


class WebPage(FakeApp):
    """A Chrome page: its read says it is a web page (page, content), as perception's does; from the first read on,
    your Mail window is the one in front."""

    def __init__(self, windows):
        super().__init__(name="Google Chrome", pid=42)
        self.windows = windows
        self.add("AXButton", "Archive")

    def observe(self, vision, pid=None):
        self.windows.front = "Mail - Google Chrome"
        obs = super().observe(vision, pid)
        obs.page, obs.content = True, getattr(self, "content", None) or len(obs.elements)
        return obs


def test_a_text_brain_task_with_two_chrome_windows_may_click_a_tab(tmp_path):
    """No guard is armed for an ordinary text-brain task (only during a setup, or for a hosted Reactive run): with two
    Chrome windows a click on a tab runs (armed for every task, every tab click was refused)."""
    from fakes import live_session, run_until_idle

    windows = TwoWindows()
    app = WebPage(windows)
    app.add("AXTab", "Reaction")  # the browser's own tab strip: past the page's content
    app.content = 1
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 2}]], app)
    sess.windows = windows
    sess.submit_text("switch to the reaction tab")
    run_until_idle(sess)
    assert ("click", "Reaction", None) in app.log
    assert not any("🛡" in line for line in logs)



class NamedFrames(Frames):
    """Frames that name the window they captured, as WindowFrames does (Quartz's title at each capture)."""

    def __init__(self, window, **kw):
        super().__init__(**kw)
        self.window = window

    def next(self, after, timeout):
        shot = super().next(after, timeout)
        shot.window = self.window
        return shot


def _cloud_run(window, focused, frame=lambda pid: (100, 50, 200, 120), title="Reaction - Google Chrome",
               switch=None, seconds=0.4):
    """A cloud brain's run on frames of `window`, the reader reading the focused window `focused()`; `switch(t)`
    changes things `t` seconds in. Returns the brain."""
    brain = cloud_brain()
    e, app, logs, _ = engine(brain, knobs=Knobs(fps=100, max_hz=100))
    e.spend.set_caps(hourly=1000, soft=1000, daily=1000)
    frames = NamedFrames(window, app=app)
    e.frames_for = lambda pid, title, fps: frames
    e.key_window = lambda pid: focused(frames)
    e.window_frame = frame
    t = time.monotonic()

    def stop():
        if switch is not None:
            switch(frames, time.monotonic() - t)
        return "t" if time.monotonic() - t > seconds else ""

    e.run("g", 42, title=title, should_stop=stop)
    return brain, logs


def test_a_cloud_brain_keeps_getting_frames_when_the_window_is_retitled():
    """The page's title changed after the task began: the window it captures is the same one, read fresh."""
    brain, _ = _cloud_run("Results", lambda f: "Results - Google Chrome")
    assert brain.seen
    # a title with " - " of its own: Quartz has "Cats - YouTube" where Accessibility has "... - Google Chrome"
    brain, _ = _cloud_run("Cats - YouTube", lambda f: "Cats - YouTube - Google Chrome")
    assert brain.seen
    brain, _ = _cloud_run("notes.txt - Edited", lambda f: "notes.txt - Edited")  # an app adding no suffix
    assert brain.seen


def test_a_cloud_brain_keeps_getting_frames_when_the_page_navigates(monkeypatch):
    from wingman.live import engine_parts

    monkeypatch.setattr(engine_parts, "ELEMENTS_EVERY_S", 0.02)
    moved = {}

    def navigate(frames, t):
        if t > 0.2 and not moved:
            frames.window, moved["at"] = "Another page", time.monotonic()

    brain, _ = _cloud_run("Reaction", lambda f: f"{f.window} - Google Chrome", switch=navigate, seconds=0.7)
    assert moved and any(o.sent < moved["at"] for o in brain.seen)
    assert any(o.sent > moved["at"] + 0.2 for o in brain.seen)  # frames of the page it navigated to are sent too


def test_a_cloud_brain_is_sent_no_frame_masked_from_a_read_of_another_window():
    """The rule stands: the captured window is "Reaction", the reader reads the focused "Mail" window."""
    brain, logs = _cloud_run("Reaction", lambda f: "Mail - Google Chrome")
    assert not brain.seen and any("cannot read the window it captures" in line for line in logs)


def test_an_untitled_window_is_matched_by_its_frame():
    brain, _ = _cloud_run("", lambda f: "", title="")
    assert brain.seen  # same frame as the capture (100, 50, 200, 120)
    brain, _ = _cloud_run("", lambda f: "", title="", frame=lambda pid: (400, 50, 200, 120))
    assert not brain.seen  # another untitled window of the app
    brain, _ = _cloud_run("", lambda f: "", title="", frame=lambda pid: None)
    assert not brain.seen  # cannot tell


def test_window_frames_follow_the_window_they_found_by_number(monkeypatch):
    """The capture finds the window by its title once, then keeps to that window number: renamed or untitled it is
    still captured, and once it is gone no other window of the app is captured in its place."""
    import Quartz

    from wingman.pixels import WindowPixels

    def win(number, name, x=0):
        return {"kCGWindowOwnerPID": 42, "kCGWindowLayer": 0, "kCGWindowNumber": number, "kCGWindowName": name,
                "kCGWindowBounds": {"X": x, "Y": 0, "Width": 800, "Height": 600}}

    shown = [win(7, "Reaction - Google Chrome"), win(8, "Mail - Google Chrome", 900)]
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *a: list(shown))
    wp = WindowPixels(42, title="Reaction", follow=True)
    assert wp.window()[0] == 7 and wp.name == "Reaction - Google Chrome"
    shown[0] = win(7, "Results - Google Chrome")
    assert wp.window()[0] == 7 and wp.name == "Results - Google Chrome"
    shown[0] = win(7, "")
    assert wp.window()[0] == 7 and wp.name == ""
    del shown[0]
    shown.append(win(9, "Reaction - Google Chrome"))
    assert wp.window() is None


# --- the text brain's screenshots to a cloud model: the same rules as cloud frames


def _text_session(tmp_path, cloud=True):
    from fakes import live_session
    from wingman.config import ModelProfile

    app = FakeApp(pid=7)
    sess, brain, logs = live_session(tmp_path, [], app)
    brain.profile = (ModelProfile(name="cloudy", provider="openai", model="m", vision=True) if cloud else
                     ModelProfile(name="localish", provider="ollama", model="m", vision=True))
    sess._grab_window = lambda pid: (Image.new("RGB", (400, 300), (250, 250, 250)), (100, 50, 400, 300))
    sess.window_frame = lambda pid: (100, 50, 400, 300)  # the focused window (the one read) is the one captured
    sess.secure_input_pid = lambda: None
    password = Element(1, "AXTextField", "Password", "", 150, 100, 100, 20, secure=True)
    button = Element(2, "AXButton", "Sign in", "", 150, 200, 100, 20)
    return sess, logs, Read("Mail", [password, button], pid=7)


def _screen():
    return SimpleNamespace(image=Image.new("RGB", (800, 600), (10, 200, 10)), points_w=800, points_h=600)


def _fp():
    """The print taken right after the look's read: the window shows those pixels still."""
    from wingman.live import change

    return change.fingerprint(Image.new("RGB", (400, 300), (250, 250, 250)))


def _pixel(img, read, x, y):
    ix, iy = read.geometry.to_image(x, y)
    return img.getpixel((int(ix), int(iy)))


def test_a_cloud_text_brain_gets_the_window_with_its_password_fields_blacked_out(tmp_path):
    sess, logs, read = _text_session(tmp_path)
    img = sess.text.picture(read, _screen(), _fp())
    assert img is not None and _pixel(img, read, 200, 110) == (0, 0, 0)  # the password field
    assert _pixel(img, read, 300, 270) != (0, 0, 0)


def test_a_cloud_text_brain_is_never_sent_the_whole_screen(tmp_path):
    sess, logs, read = _text_session(tmp_path)
    sess._grab_window = lambda pid: None  # the window cannot be captured
    assert sess.text.picture(read, _screen(), _fp()) is None
    assert logs[-1] == "🔒 not sending this window to cloudy: the window could not be captured, and the whole " \
                       "screen is never sent"


def test_a_cloud_text_brain_is_sent_nothing_while_you_type_or_the_app_holds_secure_input(tmp_path):
    sess, logs, read = _text_session(tmp_path)
    sess.control.last_typed = time.monotonic()
    assert sess.text.picture(read, _screen(), _fp()) is None and logs[-1].endswith("you are typing")
    sess.control.last_typed = None
    sess.secure_input_pid = lambda: 7
    assert sess.text.picture(read, _screen(), _fp()) is None and "secure input is on" in logs[-1]


def test_a_cloud_text_brain_is_sent_nothing_masked_from_a_read_of_another_window(tmp_path):
    sess, logs, read = _text_session(tmp_path)
    sess.window_frame = lambda pid: (700, 50, 400, 300)  # the focused window (read) is not the front one captured
    assert sess.text.picture(read, _screen(), _fp()) is None
    assert logs[-1].endswith("cannot read the window it captures to black out password fields")


def test_a_cloud_text_brain_hears_once_when_nothing_in_the_window_can_be_masked(tmp_path):
    sess, logs, read = _text_session(tmp_path)
    empty = Read("Game", [], pid=7)
    assert sess.text.picture(empty, _screen()) is not None and sess.text.picture(empty, _screen()) is not None
    assert len([line for line in logs if "no password field can be blacked out" in line]) == 1


def test_a_local_text_brain_is_unaffected(tmp_path):
    sess, logs, read = _text_session(tmp_path, cloud=False)
    sess.control.last_typed = time.monotonic()
    img = sess.text.picture(read, _screen())
    assert img is not None and _pixel(img, read, 200, 110) != (0, 0, 0)  # nothing masked, as before
    sess._grab_window = lambda pid: None
    assert sess.text.picture(read, _screen()) is not None  # the whole-screen fallback, as before
