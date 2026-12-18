"""What is kept local never reaches a model off this Mac, whichever role that model fills: every prompt builder asks
models.leaves_mac of the client it builds for, and lessons and shown steps are read through Lesson.seen_by and
Task.shown_for. Fakes only."""

import pytest

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from test_long_tasks import ongoing_session, ticks
from wingman import author
from wingman.config import PROVIDERS, ModelProfile
from wingman.lessons import SHOWN, Judge, LessonStore, RunFacts
from wingman.models import leaves_mac, make_client
from wingman.notebook import Notebook

LOCAL = "In Counter, type your PIN 4711 into the Code field first"
CLOUD_FULL = "In Counter, open counter.example.com/u/8812/settings to reset it"
CLOUD_FORM = "In Counter, open counter.example.com to reset it"
PLAIN = "In Counter, Add increases the count"


def cloud(name="cloud"):
    return ModelProfile(name=name, provider="openrouter", model="anthropic/claude-opus-5.5")


def seed(home):
    store = LessonStore(home)
    store.tell("Counter", "", LOCAL, "shown", source=SHOWN, local=True)
    store.tell("Counter", "", CLOUD_FULL, "shown", source=SHOWN, cloud=CLOUD_FORM)
    store.tell("Counter", "", PLAIN, "add counts")
    return store


# ------------------------------------------------------------------------------------- who leaves the Mac


# Every provider and the way its client is built: whether what it is sent leaves the Mac.
CLIENTS = [
    ("ollama", "qwen3-vl:8b", "", False),
    ("ollama", "gpt-oss:120b-cloud", "", True),
    ("ollama", "glm-4.6:cloud", "", True),
    ("ollama", "qwen3-vl:8b", "http://192.168.1.20:11434", True),  # another machine's Ollama
    ("openai", "gpt-6.3-astra", "", True),
    ("openai", "local-model", "http://localhost:1234/v1", False),  # LM Studio
    ("anthropic", "claude-opus-5-5", "", True),
    ("openrouter", "anthropic/claude-opus-5.5", "", True),
    ("ollama-cloud", "kimi-k3.1-pro", "", True),
]


@pytest.mark.parametrize("provider,model,base_url,off", CLIENTS)
def test_every_client_says_whether_it_leaves_the_mac(provider, model, base_url, off):
    from wingman.author import Interruptible
    from wingman.live.brains import ClientBrain

    profile = ModelProfile(name="p", provider=provider, model=model, base_url=base_url)
    client = make_client(profile)
    assert leaves_mac(client) is off and profile.local is not off
    assert leaves_mac(ClientBrain(client)) is off  # as a live brain
    assert leaves_mac(Interruptible(client, lambda: (lambda: False))) is off  # wrapped to be stoppable


def test_every_provider_is_covered_and_anything_without_a_profile_counts_as_leaving():
    from wingman.live.brains import make_brain

    assert {p for p, *_ in CLIENTS} | {"mlx-omni"} == set(PROVIDERS)
    assert leaves_mac(make_brain(ModelProfile(name="omni", provider="mlx-omni", model="m"))) is False
    assert leaves_mac(object()) and leaves_mac(type("Fake", (), {"profile": "p"})())


def test_the_advisor_brain_and_coder_leave_the_mac(tmp_path):
    from wingman.advisor import Advisor, AdvisorBrain, AdvisorCoder
    from wingman.config import Settings

    client = make_client(cloud())
    assert leaves_mac(AdvisorBrain(client, Advisor(Settings(home=tmp_path)), None, None, lambda: 1))
    assert leaves_mac(AdvisorCoder(client, Advisor(Settings(home=tmp_path)), None, None, lambda: 1))


# ------------------------------------------------------------------------------------- reading lessons


def test_lessons_and_notes_for_a_model_off_the_mac_drop_local_ones_and_use_cloud_forms(tmp_path):
    store = seed(tmp_path)
    here = [l.text for l in store.for_prompt("Counter", off_machine=False)]
    away = [l.text for l in store.for_prompt("Counter", off_machine=True)]
    assert LOCAL in here and CLOUD_FULL in here
    assert LOCAL not in away and CLOUD_FULL not in away and CLOUD_FORM in away and PLAIN in away
    got = Notebook(store).retrieve("Counter", "", ["count"], budget=400, off_machine=True)
    assert CLOUD_FORM in got.texts and not any("4711" in t or "8812" in t for t in got.texts + got.lines)
    assert not got.local and Notebook(store).retrieve("Counter", "", ["count"], 400, off_machine=False).local


def test_a_local_lesson_with_a_whitelist_cloud_form_goes_off_the_mac_only_in_that_form(tmp_path):
    store = LessonStore(tmp_path)
    store.tell("Counter", "", "In Counter, type 4711 into 'Code' and press 'Add'", "shown", source=SHOWN, local=True,
               cloud="In Counter, type into 'Code' and press 'Add'")
    [away] = store.for_prompt("Counter", off_machine=True)
    assert away.text == "In Counter, type into 'Code' and press 'Add'" and not away.local
    [here] = store.for_prompt("Counter", off_machine=False)
    assert "4711" in here.text and here.local


def test_a_judge_off_the_mac_is_never_asked_about_a_local_lesson(tmp_path):
    store = LessonStore(tmp_path)
    old, _ = store.tell("Counter", "", "In Counter, type your email address into the Email field first", "x",
                        local=True)
    asked = []
    judge = Judge(lambda a, b: asked.append((a, b)) or True, off_machine=True)
    _, replaced = store.tell("Counter", "", "In Counter, fill the Email field before the password", "y",
                             same_point=judge)
    assert asked == [] and replaced == []
    _, replaced = store.tell("Counter", "", "In Counter, fill the Email field before the password please", "y",
                             same_point=Judge(lambda a, b: asked.append((a, b)) or True, off_machine=False))
    assert asked and old.id in [l.id for l in replaced]  # a judge on this Mac is asked about it


# ------------------------------------------------------------------------------------- the step prompt


def counter_app():
    app = FakeApp(name="Counter")
    app.add("AXButton", "Add")
    app.add("AXStaticText", "Count 0")
    return app


CLICKS = [[{"action": "click", "element": 1}], [{"action": "click", "element": 1}],
          [{"check": "done", "complete": True}]]


def test_a_cloud_everyday_brain_gets_no_local_lesson_and_no_local_shown_steps(tmp_path):
    seed(tmp_path)
    sess, brain, logs = live_session(tmp_path, CLICKS, counter_app())
    brain.profile = cloud("everyday")

    def show(n):
        if n == 1:
            task = sess.skills.task
            task.shown = f"1. typed '4711' into TextField 'Code'\nRule: {LOCAL}"
            task.shown_cloud = "1. typed a code into TextField 'Code'"

    brain.on_pass = show
    sess.submit_text("count to two")
    run_until_idle(sess)
    prompts = "\n".join(c["prompt"] for c in brain.calls)
    assert len(brain.calls) == 3 and CLOUD_FORM in prompts and PLAIN in prompts
    assert "4711" not in prompts and "8812" not in prompts and "PIN" not in prompts
    assert "typed a code into TextField 'Code'" in brain.calls[-1]["prompt"]


def test_the_same_task_on_a_local_brain_gets_them(tmp_path):
    seed(tmp_path)
    sess, brain, logs = live_session(tmp_path, CLICKS, counter_app())
    brain.profile = ModelProfile(name="everyday", provider="ollama", model="qwen3-vl:8b")
    sess.submit_text("count to two")
    run_until_idle(sess)
    assert LOCAL in brain.calls[0]["prompt"] and CLOUD_FULL in brain.calls[0]["prompt"]


def test_when_the_advisor_takes_over_nothing_local_reaches_it(tmp_path):
    """The takeover leak: the steps you showed went through host_only, so a "Rule: <local lesson>" line no longer
    matched the old line filter and was sent. Now the prompt is built for the brain that reads it."""
    seed(tmp_path)
    sess, brain, logs = live_session(tmp_path, CLICKS, counter_app())
    brain.profile = ModelProfile(name="everyday", provider="ollama", model="qwen3-vl:8b")

    def take_over(n):
        if n == 1:
            task = sess.skills.task
            task.shown = f"1. typed '4711' into TextField 'Code'\nRule: {LOCAL}"
            task.shown_cloud = ""
            task.advisor_stage, task.takeover_left = "driving", 5
            brain.profile = ModelProfile(name="advisor", provider="anthropic", model="claude-opus-5-5")

    brain.on_pass = take_over
    sess.submit_text("count to two")
    run_until_idle(sess)
    assert LOCAL in brain.calls[0]["prompt"]  # the local brain's own pass
    for call in brain.calls[1:]:
        assert "4711" not in call["prompt"] and "PIN" not in call["prompt"] and "8812" not in call["prompt"]
        assert "THE USER JUST SHOWED YOU HOW" not in call["prompt"] and CLOUD_FORM in call["prompt"]


def test_the_advisor_advice_prompt_gets_only_cloud_forms(tmp_path):
    from wingman.advisor import advice_prompt

    store = seed(tmp_path)
    lessons = [l.prompt_line() for l in store.for_prompt("Counter", off_machine=leaves_mac(make_client(cloud())))]
    text = advice_prompt("count", "", "Counter", "", [], "", "", lessons, "", "", [])
    assert CLOUD_FORM in text and "8812" not in text and "4711" not in text


# ------------------------------------------------------------------------------------- the careful model


def test_a_cloud_careful_model_is_not_asked_about_local_lessons_when_wording_them(tmp_path):
    store = LessonStore(tmp_path)
    store.tell("Counter", "", "In Counter, type your email address into the Email field first", "x", local=True)
    deliberate = FakeModel(lambda system, text: "yes")
    deliberate.profile = cloud("careful")
    sess, _, _ = live_session(tmp_path, [], counter_app(), deliberate=deliberate)
    sess.skills._noted("Counter", "", "In Counter, fill the Email field before the password", "fill it", [], None)
    assert not any("email address" in text for _, text in deliberate.prompts)
    assert len([l for l in store.all() if l.status == "active"]) == 2  # nothing replaced without asking

    sess.skills._learn_lessons(RunFacts(run="r", app="Counter", goal="x", success=True))
    assert not any("email address" in text for _, text in deliberate.prompts)


def test_a_cloud_careful_model_writes_checkpoints_without_local_notes(tmp_path):
    store = LessonStore(tmp_path)
    store.tell("Google Chrome", "", "Fight with the PIN 4711 typed in first", "x", local=True)
    store.tell("Google Chrome", "", "Fight the slimes before resting", "y")
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path)
    sess.skills.deliberate.profile = cloud("careful")
    ticks(sess, 40)
    checkpoints = [text for system, text in sess.skills.deliberate.prompts if system == author.CHECKPOINT_SYSTEM]
    assert checkpoints and all("4711" not in t for t in checkpoints)
    assert any("Fight the slimes before resting" in t for t in checkpoints)
    assert any("4711" in c["stable"] for c in brain.calls)  # the step brain runs here: it is told


# ------------------------------------------------------------------------------------- what you showed


def test_what_you_showed_is_only_ever_worded_by_a_model_on_this_mac():
    away = FakeModel(lambda system, text: '{"readback": "x", "lessons": [], "task": ""}')
    away.profile = cloud()
    with pytest.raises(ValueError):
        author.understand_shown(away, "in Counter", "", [], ["typed '4711'"])
    with pytest.raises(ValueError):
        author.shown_reply(away, "no, the other field", "in Counter", "you typed", ["typed '4711'"])
    assert away.prompts == []
    here = FakeModel(lambda system, text: '{"readback": "You typed a code.", "lessons": [], "task": ""}')
    assert author.understand_shown(here, "in Counter", "", [], ["typed a code"])["readback"] == "You typed a code."


# ------------------------------------------------------------------------------------- what is written from local


def test_what_a_local_checkpoint_writes_after_reading_a_local_lesson_never_reaches_a_cloud_brain(tmp_path):
    from wingman.strategy import StrategyBook

    LessonStore(tmp_path).tell("Google Chrome", "", "Fight with the PIN 4711 typed in first", "x", local=True)
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path)  # local brain, local careful model
    ticks(sess, 40)  # one checkpoint: its prompt had the local lesson
    ongoing = sess.skills.task.ongoing
    [note] = [l for l in LessonStore(tmp_path).all() if l.text == "Each Fight gives 5 XP here"]
    assert note.local and note.cloud == ""
    page = StrategyBook(tmp_path).current(ongoing.key)
    assert page.local and ongoing.strategy_block(off_machine=False) and ongoing.strategy_block(off_machine=True) == ""
    assert not any("Fought slimes" in r for r in sess.recent)  # the checkpoint's own words stay out of the history
    assert not Notebook(LessonStore(tmp_path)).retrieve("Google Chrome", ongoing.site, ["fight XP"], 900,
                                                        off_machine=True).texts
    brain.profile = cloud("everyday")
    before = len(brain.calls)
    ticks(sess, 5)
    later = "\n".join(c["prompt"] for c in brain.calls[before:])
    assert len(brain.calls) > before
    assert "4711" not in later and "Each Fight gives 5 XP" not in later and "Keep pressing Fight" not in later


def test_a_checkpoint_that_read_nothing_local_writes_shareable_notes(tmp_path):
    sess, brain, logs, app, state, clock = ongoing_session(tmp_path)
    ticks(sess, 40)
    [note] = [l for l in LessonStore(tmp_path).all() if l.text == "Each Fight gives 5 XP here"]
    assert not note.local and sess.skills.task.ongoing.strategy_block(off_machine=True)
