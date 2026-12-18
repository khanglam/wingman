"""Long tasks that get better with time: the notebook (retrieved notes), strategy pages, tracked numbers, ongoing
tasks with checkpoints, and surviving hours (keep awake, retries and pauses, resume, rotation, bounded memory).
Fakes only: a scripted app and brain, fake models, a simulated clock."""

import json
import re

import pytest

from fakes import FakeApp, FakeClock, FakeModel, live_session
from wingman import author, strategy
from wingman.actions import parse_action
from wingman.lessons import LESSON, NOTE, Lesson, LessonStore, scope_site, window_kind
from wingman.live import ongoing as og
from wingman.live.keepawake import KeepAwake
from wingman.live.protocol import CANVAS_HINT, LiveContext
from wingman.notebook import BM25Ranker, Notebook, notebook_for, sticky, terms
from wingman.perception import Element, Observation
from wingman.tracking import TrackerSpec, Tracking, parse_number, read_elements


# ---------------------------------------------------------------------------------------------- the notebook


def note(store, text, site="", tags=(), told=False, app="Google Chrome"):
    lesson, _ = store.add_note(app, site, text, list(tags))
    if told:
        store.tell(app, site, text, text)
    return lesson


def test_bm25_ranks_the_notes_about_what_is_on_screen_first():
    r = BM25Ranker()
    docs = [("a", "The shop sells a sword for 40 gold"), ("b", "Hawks on the ridge give the most XP per fight"),
            ("c", "Resting takes three seconds and fills HP"), ("d", "The meadow slimes are weak")]
    ranked = r.rank("Area: Ridge (Hawks) XP 45/120", docs)
    assert ranked[0][0] == "b" and {i for i, _ in ranked} == {"b"}
    assert r.rank("nothing in common here", docs) == []
    assert terms("Fights fighting hawks") == ["fight", "fight", "hawk"]


def test_retrieval_respects_scope_budget_exclusions_and_puts_told_first(tmp_path):
    store = LessonStore(tmp_path)
    ridge = note(store, "On the Ridge, hawks give 12 XP a fight", "game.test", ["ridge"])
    note(store, "The Cave golem costs 24 HP a fight", "game.test", ["cave"])
    note(store, "On other.test the login is at the bottom", "other.test")
    store.tell("Google Chrome", "game.test", "Always rest before going to the Cave.", "rest before the cave")
    nb = Notebook(store)
    got = nb.retrieve("Google Chrome", "game.test", ["Area: Ridge (Hawks)"], budget=400, off_machine=False)
    assert got.lines[0] == "(game.test) Always rest before going to the Cave." and ridge.id in got.ids
    assert not any("login" in l for l in got.lines)  # another site
    small = nb.retrieve("Google Chrome", "game.test", ["Area: Ridge (Hawks)"], budget=14, off_machine=False)
    assert len(small.lines) == 1 and small.tokens <= 14
    assert ridge.id not in nb.retrieve("Google Chrome", "game.test", ["ridge hawks"], 400, exclude={ridge.id}, off_machine=False).ids
    assert nb.has_notes("Google Chrome", "game.test") and not nb.has_notes("Google Chrome", "none.test")


def test_notes_live_in_the_lessons_store_as_a_second_tier(tmp_path):
    store = LessonStore(tmp_path)
    a, new = store.add_note("Game", "window:forest", "The east cave gives more XP per fight", ["cave"])
    b, new2 = store.add_note("Game", "window:forest", "The east cave gives more XP per fight here", ["east"])
    assert new and not new2 and b.id == a.id and store.all()[0].confirmed == 1 and "east" in store.all()[0].tags
    assert store.add_note("Game", "", "verify the screen before claiming") == (None, False)  # engine advice
    assert store.all()[0].tier == NOTE and store.for_prompt("Game", "window:forest", off_machine=False) == []  # notes: retrieval only
    # past the per-app cap, run lessons become notes instead of being retired
    lessons = [Lesson(id=f"l{i}", app="Game", text=f"lesson number {i} about thing{i}", confirmed=i) for i in range(35)]
    store.save(lessons)
    from wingman.lessons import Learned, cap_tiers
    demoted = cap_tiers(lessons, Learned())
    assert demoted == 5 and {l.id for l in lessons if l.tier == NOTE} == {f"l{i}" for i in range(5)}
    store.save(lessons)
    confirmed, retired = store.touch(confirm=["l30"], retire={"l31": "contradicted"})
    assert [l.id for l in confirmed] == ["l30"] and [l.id for l in retired] == ["l31"]
    assert store.forget_scope("Game") == 35 and store.all() == []


def test_a_version_2_file_still_loads_and_every_entry_is_a_lesson(tmp_path):
    (tmp_path / "lessons.json").write_text(json.dumps({"version": 2, "lessons": [
        {"id": "abc12345", "app": "Notes", "text": "In Notes, “New Note” works", "site": "", "status": "active",
         "source": "run", "created": __import__("time").time()}]}))
    [l] = LessonStore(tmp_path).all()
    assert l.tier == LESSON and l.tags == [] and LessonStore(tmp_path).for_prompt("Notes", off_machine=False) == [l]


def test_scope_of_a_native_game_window_is_its_kind_of_window():
    assert window_kind("Save 3 - Forest (Day 12)") == "window:save forest day"
    native = Observation("Emulator", [], page=None)
    assert scope_site(native, "Save 3 - Forest (Day 12)") == "window:save forest day"
    assert scope_site(native, "report.pdf") == "*.pdf"


def test_sticky_notes_change_only_when_most_of_the_top_ones_are_new():
    assert not sticky(["a", "b", "c"], ["a", "b", "d"]) and sticky(["a", "b", "c"], ["d", "e", "a"])
    assert sticky([], ["a"]) and not sticky([], [])


def test_notes_reach_the_step_prompt_in_its_stable_part_and_are_retrieved_per_screen(tmp_path):
    store = LessonStore(tmp_path)
    store.add_note("Notes", "", "The Archive folder holds the old notes", ["archive"])
    app = FakeApp("Notes")
    app.add("AXButton", "Archive", x=10, y=10)
    app.add("AXButton", "New Note", x=40, y=10)
    sess, brain, logs = live_session(tmp_path, [[{"check": "archive", "complete": False}]], app)
    sess.submit_text("open the archive folder")
    sess.tick(0)
    stable = brain.calls[0]["stable"]
    assert "NOTES FOR THIS PLACE" in stable and "Archive folder holds the old notes" in stable
    assert sess.skills.task is None or True


def test_a_place_without_notes_costs_nothing(tmp_path):
    app = FakeApp("Notes")
    app.add("AXButton", "Save", x=10, y=10)
    sess, brain, logs = live_session(tmp_path, [[{"check": "x", "complete": False}]], app)
    sess.submit_text("write the note and save it")
    sess.tick(0)
    assert "NOTES FOR THIS PLACE" not in brain.calls[0]["prompt"] and "THIS TASK HAS NO FINISH" not in \
        brain.calls[0]["prompt"]


# ---------------------------------------------------------------------------------------------- strategy pages


def test_strategy_versions_rates_and_automatic_rollback(tmp_path):
    clock = FakeClock()
    book = strategy.StrategyBook(tmp_path, clock)
    key = strategy.key_of("Game · window:forest", "grind xp")
    v1 = book.write(key, "Game · window:forest", "grind xp", "Fight in the meadow", "deliberate", "first", "XP")
    book.record(key, v1.v, 3000, 600)  # 300 XP/min over 10 min
    v2 = book.write(key, "Game · window:forest", "grind xp", "Fight in the cave", "deliberate", "more per fight")
    book.record(key, v2.v, 1000, 200)
    assert book.rollback_if_worse(key) is None  # not judged yet: under 5 min
    book.record(key, v2.v, 500, 200)  # 225 XP/min over 400 s
    rolled = book.rollback_if_worse(key)
    assert rolled is not None and (rolled[0].v, rolled[1].v) == (2, 1)
    assert (book.current(key).text, book.current(key).v) == ("Fight in the meadow", 1)
    assert "rolled back v2" in book.get(key).log[-1]
    assert strategy.goal_kind("grind until I stop you", "") == "grind" and strategy.goal_kind("x", "Grind XP") == "grind xp"
    assert book.reset("Game · window:forest") == 1 and book.all() == []


# ---------------------------------------------------------------------------------------------- tracked numbers


@pytest.mark.parametrize("text,label,value", [
    ("XP 1,240", "XP", 1240), ("Lv 3   XP 45/120   Gold 56", "XP", 45), ("Lv 3   XP 45/120   Gold 56", "Gold", 56),
    ("Score: 12.5k", "Score", 12500), ("1 204 coins", "coins", 1204), ("no number", "XP", None),
])
def test_numbers_are_read_after_their_label(text, label, value):
    assert parse_number(text, label) == value


def test_element_trackers_read_the_number_beside_the_label():
    els = [Element(1, "AXStaticText", "Gold", "56", 0, 0, 10, 10), Element(2, "AXStaticText", "XP 1,240", "", 0, 0, 1, 1)]
    assert read_elements(TrackerSpec("XP", "XP"), els)[0] == 1240
    assert read_elements(TrackerSpec("Gold", "Gold"), els)[0] == 56


def test_rates_rollovers_jumps_unreadable_and_stalls(tmp_path):
    t = Tracking(tmp_path / "tracked.jsonl")
    t.add(TrackerSpec("XP", "XP"))
    for i, v in enumerate([10, 20, 30, 40]):
        assert t.sample("XP", v, i * 10.0, version=1) == "ok"
    assert t.sample("XP", 5, 40.0, 1) == "reset"  # a level-up emptied the bar: +5 earned, not -35
    st = t.states["XP"]
    assert st.earned == 35 and st.resets == 1
    assert t.sample("XP", 900, 50.0, 1) == "held"  # a misread? waits for the next sample
    assert t.sample("XP", 15, 60.0, 1) == "ok" and st.earned == 45  # it was: ignored, 5 -> 15 counted
    assert t.sample("XP", 25, 70.0, 1) == "ok" and st.earned == 55
    assert t.sample("XP", 700, 80.0, 1) == "held"
    assert t.sample("XP", 710, 90.0, 1) == "ok" and st.earned == 55 + 675 + 10  # confirmed: counted
    for i in range(5):
        t.sample("XP", None, 100.0 + i, 1)
    assert t.lost() == ["XP"] and any("could not read XP" in e for e in t.events)
    assert not st.stalled(100.0) and st.stalled(90.0 + 181)
    t.tick(1, 90.0)
    seg = t.segment(90.0)["XP"]
    assert seg["earned"] == 740 and seg["rate"] == pytest.approx(740 / 90 * 60, rel=0.01)
    rows = [json.loads(l) for l in (tmp_path / "tracked.jsonl").read_text().splitlines()]
    assert len(rows) == 15 and rows[4]["kind"] == "reset"
    back = Tracking.from_json(t.to_json())
    assert back.states["XP"].earned == 740 and back.states["XP"].spec.label == "XP"
    assert t.line(90.0).startswith("TRACKED: XP 710")


def test_the_vision_digit_reader_reads_a_synthetic_crop():
    from PIL import Image, ImageDraw, ImageFont

    from wingman.tracking import VisionReader

    reader = VisionReader()
    img = Image.new("RGB", (220, 40), (24, 26, 34))
    ImageDraw.Draw(img).text((8, 8), "XP 1240/1300", fill=(240, 232, 200), font=ImageFont.load_default(size=20))
    try:
        text = reader.read(img)
    except Exception:  # noqa: BLE001 - no Vision framework here
        pytest.skip("Vision is not available")
    assert parse_number(text, "XP") == 1240


# ---------------------------------------------------------------------------------------------- keeping awake


class FakeIOKit:
    def __init__(self):
        self.made, self.released = [], []

    def create(self, kind, reason):
        self.made.append((kind, reason))
        return 7

    def release(self, aid):
        self.released.append(aid)
        return True


def test_keep_awake_holds_once_releases_once_and_falls_back_to_caffeinate():
    io = FakeIOKit()
    k = KeepAwake(io)
    assert k.hold() and k.hold() and io.made == [("PreventUserIdleDisplaySleep", "Wingman is working on a task")]
    k.release()
    k.release()
    assert io.released == [7] and not k.held

    class NoIOKit:
        def create(self, kind, reason):
            raise OSError("no IOKit")

    spawned = []

    class Proc:
        def terminate(self):
            spawned.append("terminated")

    k = KeepAwake(NoIOKit(), spawn=lambda argv: spawned.append(argv) or Proc())
    k.hold()
    assert spawned[0][:4] == ["caffeinate", "-d", "-i", "-w"]
    k.release()
    assert spawned[-1] == "terminated"


def test_the_session_keeps_the_mac_awake_only_while_a_task_runs(tmp_path):
    app = FakeApp("Notes")
    app.add("AXButton", "Save")
    sess, brain, logs = live_session(tmp_path, [[{"check": "x", "complete": False}]] * 2, app)
    io = FakeIOKit()
    sess.keep_awake = KeepAwake(io)
    sess.submit_text("write the note and save it")
    sess.tick(0)
    assert sess.keep_awake.held
    sess.stop_task()
    sess.tick(0)
    assert not sess.keep_awake.held and io.released == [7]

    class Broken:
        profile = brain.profile
        hears_audio = False

        def stream(self, *a, **k):
            raise RuntimeError("a bug in the brain")

    sess.brain = Broken()
    sess.submit_text("write another note and save it")
    sess.tick(0)
    assert not sess.task_active and not sess.keep_awake.held  # an error ends it, and lets go too


# ---------------------------------------------------------------------------------------------- triage


def test_triage_reads_ongoing_and_its_time_limit():
    class M:
        def complete(self, system, text):
            return '{"kind": "steps", "reason": "a game", "ongoing": true, "minutes": 0}'

    v = author.triage(M(), "grind for two hours")
    assert v.ongoing and v.minutes == 120
    assert not author.triage(M(), "x")._replace().ready is False
    class R:
        def complete(self, system, text):
            return '{"kind": "routine", "reason": "repetitive", "ongoing": true}'

    assert author.triage(R(), "grind in this game until I stop you").kind == "steps"  # long, not timed: stepped
    assert author.triage(R(), "keep catching the falling squares, as fast as you can, forever").kind == "routine"
    assert author.triage_hint("keep farming gold and get better at it") == "something that goes on"
    assert author.triage_hint("In Calculator, work out 51 times 17") == ""


# ---------------------------------------------------------------------------------------------- ongoing tasks


class LoopBrain:
    """Clicks Fight every pass, writing a check line; each pass takes `seconds` of simulated time."""

    def __init__(self, clock, seconds=2.0, complete_every=0):
        from wingman.config import ModelProfile

        self.profile = ModelProfile(name="reactive", provider="mlx-omni", model="m", vision=False)
        self.hears_audio = False
        self.clock, self.seconds, self.complete_every = clock, seconds, complete_every
        self.calls = []

    def stream(self, system, prompt, image, audio, cancel, *, stable=""):
        self.clock.now += self.seconds
        self.calls.append({"system": system, "prompt": f"{stable}\n\n{prompt}", "stable": stable})
        n = len(self.calls)
        done = self.complete_every and n % self.complete_every == 0
        yield json.dumps({"check": f"fighting slimes, pass {n % 3}", "complete": bool(done)}) + "\n"
        if not done:
            yield json.dumps({"action": "click", "label": "Fight"}) + "\n"


def game_app():
    app = FakeApp("Google Chrome")
    state = {"xp": 0}
    xp = app.add("AXStaticText", "XP 0", x=10, y=10)
    xp.interactive = False

    def fight(a, action):
        state["xp"] += 5
        xp.label = f"XP {state['xp']}"

    app.add("AXButton", "Fight", x=10, y=40, handler=fight)
    app.add("AXButton", "Rest", x=60, y=40)
    return app, state


def judge(system, text):
    if system == author.TRIAGE_SYSTEM:
        minutes = 3 if "for 3 minutes" in text else 0
        return '{"kind": "steps", "reason": "a game", "ongoing": true, "minutes": %d}' % minutes
    if system == author.TRACK_SYSTEM:
        return '{"goal_kind": "grind xp", "track": [{"name": "XP", "label": "XP", "better": "up", "box": null}]}'
    if system == author.CHECKPOINT_SYSTEM:
        return json.dumps({"summary": "Fought slimes; XP grows steadily.",
                           "notes": [{"text": "Each Fight gives 5 XP here", "tags": ["fight"], "cites": ["XP"]},
                                     {"text": "Dragons live in the north", "tags": [], "cites": ["dragon lair"]}],
                           "confirm": [], "retire": [], "strategy": "Keep pressing Fight; rest when low.",
                           "now": "keeps fighting slimes because each fight gives XP"})
    return '{"lessons": []}'


def ongoing_session(tmp_path, request="grind XP here until I stop you", **settings):
    app, state = game_app()
    clock = FakeClock()
    settings.setdefault("checkpoint_minutes", 1)
    sess, _, logs = live_session(tmp_path, [], app, coder=FakeModel(judge), deliberate=FakeModel(judge), **settings)
    brain = LoopBrain(clock)
    sess.brain = brain
    sess.clock = clock
    sess.sleep = sess.runner.sleep = clock.sleep
    sess.skills.session.clock = clock
    sess.submit_text(request)
    return sess, brain, logs, app, state, clock


def ticks(sess, n):
    for _ in range(n):
        sess.tick(0)


def test_an_ongoing_task_never_ends_on_done_and_checkpoints_with_numbers_notes_and_strategy(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path)
    ticks(sess, 40)  # 40 passes x 2 s: one checkpoint at 60 s of work
    task = sess.skills.task
    assert sess.task_active and task.ongoing is not None and state["xp"] >= 150
    assert any("This task has no finish" in l for l in logs) and "THIS TASK HAS NO FINISH" in brain.calls[-1]["stable"]
    assert "TRACKED: XP" in brain.calls[-1]["prompt"]
    line = next(l for l in logs if l.startswith("📈"))
    assert re.match(r"📈 1 min: \d+ XP/min\. New strategy v1\. Keeps fighting slimes", line), line
    notes = [l for l in LessonStore(tmp_path).all() if l.tier == NOTE]
    assert [n.text for n in notes] == ["Each Fight gives 5 XP here"]  # the dragon note cited nothing observed
    assert "YOUR STRATEGY (v1)" in brain.calls[-1]["stable"]
    saved = og.load_state(tmp_path)
    assert saved["goal"] == "grind XP here until I stop you" and saved["trackers"]["XP"]["last"] >= 150
    assert (sess.run_dir / "tracked.jsonl").exists()
    sess.stop_task()
    sess.tick(0)
    sess.wait_for_learning()
    assert og.load_state(tmp_path) is None  # ended by you: nothing to resume


def test_complete_claims_are_not_the_end_and_the_time_limit_is(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path, "grind XP here for 3 minutes")
    brain.complete_every = 4
    ticks(sess, 200)
    assert not sess.task_active and sess.skills.last_score["success"]
    assert any(l.startswith("✅ 3 minutes are up") for l in logs)
    assert not any("checking it is really done" in l for l in logs)


def test_history_compaction_and_log_rotation_at_checkpoints(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path, keep_segments=2)
    ticks(sess, 160)  # 320 s: 5 checkpoints
    task = sess.skills.task
    assert task.ongoing.checkpoints >= 4
    body = sess.recent[task.recent_start:]
    assert len(body) <= 40 and any(r.startswith("(checkpoint at") for r in body)
    segments = sorted(p.name for p in sess.run_dir.glob("run.*.jsonl"))
    assert segments[0] == "run.001.jsonl" and len(segments) == 3  # the first segment, then the newest 2
    assert len(task.trace) <= 40


def test_a_resumed_task_carries_on_where_it_was(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path)
    ticks(sess, 40)
    saved = og.load_state(tmp_path)
    # a crash: a new session, same home
    app2, state2 = game_app()
    sess2, _, logs2 = live_session(tmp_path, [], app2, coder=FakeModel(judge), deliberate=FakeModel(judge),
                                   checkpoint_minutes=1)
    clock2 = FakeClock()
    sess2.brain, sess2.clock = LoopBrain(clock2), clock2
    sess2.sleep = sess2.runner.sleep = clock2.sleep
    sess2.submit_text("resume")
    ticks(sess2, 5)
    task = sess2.skills.task
    assert task is not None and task.ongoing is not None and task.goal == saved["goal"]
    assert task.ongoing.active >= saved["active_s"] and task.ongoing.strategy_v == saved["strategy_v"]
    assert any("resuming the long task" in l for l in logs2)
    assert "THIS TASK HAS NO FINISH" in sess2.brain.calls[-1]["stable"]


def test_failures_are_retried_then_pause_a_long_task_and_resume_carries_on(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path, failure_retries=2)
    ticks(sess, 3)

    class Down:
        profile = brain.profile
        hears_audio = False
        calls = 0

        def stream(self, *a, **k):
            Down.calls += 1
            raise RuntimeError("reactive: connection lost reading http://localhost:11434/api/chat")

    good = sess.brain
    sess.brain = Down()
    ticks(sess, 6)
    assert Down.calls == 3 and sess.task_active and sess.control.paused.is_set()
    assert any("keeps failing" in l and "Paused" in l for l in logs)
    clock.now += 40
    sess.brain = good
    sess.resume()
    ticks(sess, 3)
    assert not sess.control.paused.is_set() and not any("you took over" in l for l in logs)
    assert any(l.startswith("▶️  resuming (after a pause of 40 s)") for l in logs) and sess.task_active
    assert len(brain.calls) > 3


def test_a_local_model_server_that_restarts_is_waited_for(tmp_path):
    from wingman.config import ModelProfile

    app = FakeApp("Notes")
    app.add("AXButton", "Save")
    sess, brain, logs = live_session(tmp_path, [[{"check": "saved", "complete": True}]], app)
    answers = iter([False, False, True])
    sess.model_server_up = lambda base: next(answers)
    brain.profile = ModelProfile(name="reactive", provider="ollama", model="m", vision=False)
    real = brain.stream
    fails = {"n": 1}

    def stream(*a, **k):
        if fails["n"]:
            fails["n"] -= 1
            raise RuntimeError("reactive: cannot reach http://localhost:11434/api/chat: Connection refused")
        yield from real(*a, **k)

    brain.stream = stream
    sess.submit_text("write the note and save it")
    ticks(sess, 4)
    assert any("waiting for it" in l for l in logs) and any("answers again" in l for l in logs)
    assert len(brain.calls) >= 1 and any(l == "💭 saved" for l in logs)  # the pass ran again once it was back


def test_taking_over_is_noted_with_how_long_it_lasted(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path)
    ticks(sess, 2)
    sess.control.paused.set()
    sess.tick(0)
    clock.now += 40
    sess.resume()
    sess.tick(0)
    assert any("resuming (you took over for 40 s)" in l for l in logs)
    assert any("took over for 40 s" in r for r in sess.recent)


def test_the_advisor_budget_is_per_hour_in_a_long_task(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path, advisor_calls_per_hour=2)
    ticks(sess, 2)
    o = sess.skills.task.ongoing
    assert sess.skills._advisor_left(sess.skills.task) == 2
    o.count_advisor()
    o.count_advisor()
    assert sess.skills._advisor_left(sess.skills.task) == 0
    o.advisor_calls[0] -= 3601
    assert sess.skills._advisor_left(sess.skills.task) == 1


def test_five_thousand_passes_keep_the_prompt_and_the_sessions_memory_bounded(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path, checkpoint_minutes=10)
    sizes = []
    for i in range(5000):
        sess.tick(0)
        if i in (300, 4999):
            sizes.append(len(brain.calls[-1]["prompt"]))
    task = sess.skills.task
    assert len(brain.calls) >= 4900 and task.ongoing.checkpoints >= 15
    assert sizes[1] <= sizes[0] * 1.3, sizes
    assert len(sess.recent) <= 400 and len(task.trace) <= 2000 and len(task.utterances) <= 50
    assert len(task.steps) + len(task.batch) <= 25 and len(task.notes_shown) <= 20
    st = task.ongoing.tracking.states["XP"]
    assert len(st.recent) <= 240 and len(st.gains) <= 50 and len(task.ongoing.history) <= 48
    assert len(sess.requests) <= 50 and len(task.prompt_cache) <= 5


# ---------------------------------------------------------------------------------------------- screens with no elements


def test_a_held_key_is_parsed_and_run_as_key_down_then_key_up():
    a = parse_action('{"action": "key", "keys": "right", "hold": 0.5}')
    assert a.seconds == 0.5 and a.describe() == "press right for 0.5s"
    assert parse_action('{"action": "key", "keys": "right", "hold": 99}').seconds == 3.0
    from wingman.runner import ActionRunner

    class Exec:
        log = []

        def key_down(self, keys, pid=None, ref=None):
            self.log.append(("down", keys))

        def key_up(self, keys, pid=None, ref=None):
            self.log.append(("up", keys))

        def execute(self, *a, **k):
            self.log.append("execute")

    ex = Exec()
    runner = ActionRunner(ex, lambda d, r: True, "never", None, log=lambda *_: None)
    slept = []
    runner.sleep = slept.append
    assert runner.run(a, Observation("Game", [], pid=3)) == "ok"
    assert ex.log == [("down", "right"), ("up", "right")] and slept == [0.5]


def test_the_canvas_hint_is_only_on_a_screen_with_no_readable_elements():
    ctx = LiveContext(requests=["play"], app="Chrome", canvas=True, screen_size=(768, 480))
    assert CANVAS_HINT in ctx.volatile_text() and CANVAS_HINT not in ctx.stable_text()
    assert CANVAS_HINT not in LiveContext(requests=["x"], app="Chrome", screen_size=(768, 480)).render()


def test_waiting_for_a_change_notices_pixels_on_a_canvas(tmp_path):
    from PIL import Image

    app = FakeApp("Game")
    sess, brain, logs = live_session(tmp_path, [], app)
    frames = iter([Image.new("RGB", (64, 40), (0, 0, 0)), Image.new("RGB", (64, 40), (200, 0, 0))])
    sess._grab_window = lambda pid: (next(frames), (0, 0, 64, 40))
    obs = app.observe(False)
    sess._current_sig = tuple((e.role, e.label, e.value) for e in obs.elements)
    sess._seen_print = sess._print(obs)
    start = sess.clock()
    assert sess._wait_for_change(3.0) and sess.clock() - start < 1.0


def test_the_same_key_with_a_visible_effect_is_play_not_a_circle():
    from wingman.live.session import NO_CHANGE, _going_in_circles

    same = ["[Game] Pressing right -> ok"] * 3
    assert _going_in_circles(same) and not _going_in_circles(same, lenient=True)
    assert _going_in_circles([same[0] + NO_CHANGE + ")", same[0], same[0]], lenient=True)


# ---------------------------------------------------------------------------------------------- seeing it


def test_settings_memory_and_the_notebook_command_show_places_strategy_and_tracked_numbers(tmp_path):
    from wingman import settings_model as sm
    from wingman.notebook import describe

    store = LessonStore(tmp_path)
    store.add_note("Game", "window:forest", "The east cave gives more XP per fight", ["cave"])
    book = strategy.StrategyBook(tmp_path)
    book.write(strategy.key_of("Game · window:forest", "grind xp"), "Game · window:forest", "grind xp",
               "Fight in the east cave", "deliberate", "", "XP")
    og.atomic_write(og.state_path(tmp_path), {"goal": "grind", "trackers": {"XP": {"last": 1240, "rate": 420}}})
    mem = sm.memory_view(tmp_path)
    [place] = mem.places
    assert place["notes"] == 1 and place["strategy"] == "Fight in the east cave" and "Strategy v1" in place["words"]
    assert mem.tracked == ["XP 1240 (+420/min)"]
    text = describe(tmp_path)
    assert "Game · window:forest: 0 lessons, 1 notes" in text and "Fight in the east cave" in text
    assert "unfinished long task: grind" in text
    assert sm.reset_place(tmp_path, "Game", "window:forest") == 2
    assert sm.memory_view(tmp_path).places == []


def test_the_live_log_shows_a_checkpoint_line():
    from wingman.live.timeline import Timeline

    t = Timeline(clock=lambda: 100.0)
    t.event({"event": "task_start", "request": "grind"}, at=1)
    t.event({"event": "ongoing", "stage": "start", "minutes": 0, "trackers": [{"name": "XP"}]}, at=2)
    t.event({"event": "checkpoint", "line": "10 min: 420 XP/min, up from 310. Now fighting in the east cave.",
             "summary": "s"}, at=3)
    t.event({"event": "took_over", "seconds": 40}, at=4)
    texts = [r.text for r in t.card.rows]
    assert "No finish: it keeps going until you stop it and tracks XP" in texts
    assert "10 min: 420 XP/min, up from 310. Now fighting in the east cave." in texts
    assert "You took over for 40 s" in texts


def test_a_number_drawn_on_a_canvas_gets_a_region_found_by_the_digit_reader(tmp_path):
    from PIL import Image

    sess, brain, logs, app, state, clock = ongoing_session(tmp_path)
    ticks(sess, 1)
    o = sess.skills.task.ongoing

    class Reader:
        def locate(self, image, label):
            return (224, 274, 220, 40) if label == "XP" else None  # pixels, on a 2x capture

    sess.skills._digits = Reader()
    o._shot = (Image.new("RGB", (2400, 1600)), (0, 0, 1200, 800))
    assert o._locate("XP") == [112.0, 137.0, 176.0, 20.0]  # points, widened for longer numbers
    assert o._locate("Gold") is None
