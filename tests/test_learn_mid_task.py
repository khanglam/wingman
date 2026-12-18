"""Lessons written during a task, not only when it ends by itself: a confirmed sub-goal (a milestone) learns from the
stretch that reached it, a failure then a fix is recorded when the fix works, any ending (a stop, a signal) keeps
what was confirmed, and the end-of-task review confirms or retires those lessons without adding them twice.
Fakes only: a scripted app, a fake model, a simulated clock; steps are put in the task's trace directly."""

from fakes import FakeApp, FakeModel, live_session
from wingman.lessons import ACTIVE, RETIRED, LessonStore, Step, lesson_site
from wingman.perception import Element, Observation

SITE = "window:forest"


def driver(tmp_path, deliberate=None, goal="walk to the meadow portal"):
    sess, _, _ = live_session(tmp_path, [], FakeApp(name="Game"), deliberate=deliberate, store=False)
    d = sess.skills
    d.begin(goal, False)
    d.task.target_app = "Game"
    return sess, d


def act(d, kind, target, outcome="ok", text=""):
    trace = d.task.trace
    trace.append(Step(n=(trace[-1].n + 1) if trace else 1, app="Game", site=SITE, kind=kind, target=target,
                      outcome=outcome, text=text))
    d.task.actions += 1


def nothing_twice(d, target):
    """The same click twice, and the screen did not change: a fact only a confirmed stretch may teach."""
    act(d, "click", target)
    d.commit_batch(False)
    act(d, "click", target)
    d.commit_batch(False)


def texts(tmp_path, status=None):
    return [l.text for l in LessonStore(tmp_path).all() if status is None or l.status == status]


def counting_model():
    calls = []

    def reply(system, text):
        calls.append(text)
        return '{"lessons": []}'
    return FakeModel(reply, "deliberate"), calls


def test_two_confirmed_milestones_are_on_disk_when_the_task_is_killed_without_an_end(tmp_path):
    sess, d = driver(tmp_path)
    nothing_twice(d, "Old Door")
    sess.clock.now += 200  # past milestone_minutes of work
    d.milestone("a real-time phase reached its goal")
    nothing_twice(d, "Rusty Lever")
    sess.clock.now += 200
    d.milestone("a real-time phase reached its goal")
    assert sess.wait_for_learning()
    saved = " | ".join(texts(tmp_path))
    assert "“Old Door” changes nothing" in saved and "“Rusty Lever” changes nothing" in saved
    assert d.task is not None  # never finished: no end-of-task review ran


def test_milestones_are_rate_limited_and_the_held_stretch_goes_with_the_next_one(tmp_path):
    sess, d = driver(tmp_path)
    nothing_twice(d, "Old Door")
    d.milestone("the setup's result check passed")  # within the first two minutes: held
    assert sess.wait_for_learning() and texts(tmp_path) == []
    nothing_twice(d, "Rusty Lever")
    sess.clock.now += 200
    d.milestone("a real-time phase reached its goal")
    assert sess.wait_for_learning() and len(texts(tmp_path)) == 2


def test_a_recovered_failure_is_recorded_when_the_retry_works(tmp_path):
    sess, d = driver(tmp_path)
    act(d, "click", "Portal", outcome="not done: nothing is there to click")
    act(d, "click", "East Gate")
    assert sess.wait_for_learning() and texts(tmp_path) == []  # not known yet: the screen was not read
    d.commit_batch(True)
    assert sess.wait_for_learning()
    assert texts(tmp_path) == ["On window:forest, clicking “East Gate” works"]


def test_a_stop_keeps_a_confirmed_stretch_that_a_failed_end_would_drop(tmp_path):
    sess, d = driver(tmp_path)
    nothing_twice(d, "Old Door")
    d.milestone("the setup's result check passed")  # held by the rate limit
    d.finish(False, "stopped: you pressed Stop")
    assert sess.wait_for_learning()
    assert any("“Old Door” changes nothing" in t for t in texts(tmp_path))


def test_a_signal_flush_writes_the_held_stretch_at_once_without_a_model(tmp_path):
    model, calls = counting_model()
    sess, d = driver(tmp_path, deliberate=model)
    nothing_twice(d, "Old Door")
    d.milestone("the setup's result check passed")  # held
    d.flush(wait=1.0, why="Wingman was closed")  # what HeadlessAgent.close does on SIGTERM / Ctrl-C
    assert any("“Old Door” changes nothing" in t for t in texts(tmp_path)) and calls == []
    d.flush(wait=1.0)
    assert len(texts(tmp_path)) == 1  # nothing written twice


def test_the_end_review_confirms_a_mid_task_lesson_without_adding_it_again(tmp_path):
    sess, d = driver(tmp_path)
    nothing_twice(d, "Old Door")
    sess.clock.now += 200
    d.milestone("a real-time phase reached its goal")
    assert sess.wait_for_learning()
    (mid,) = LessonStore(tmp_path).all()
    assert mid.confirmed == 0
    d.task.verified = True
    d.finish(True, "✅ the meadow is shown")
    assert sess.wait_for_learning()
    (after,) = LessonStore(tmp_path).all()
    assert after.id == mid.id and after.confirmed == 1 and after.status == ACTIVE


def test_the_end_review_retires_a_mid_task_lesson_the_rest_of_the_run_contradicts(tmp_path):
    sess, d = driver(tmp_path)
    act(d, "click", "Portal", outcome="not done: nothing is there to click")
    act(d, "click", "East Gate")
    d.commit_batch(True)
    assert sess.wait_for_learning() and texts(tmp_path, RETIRED) == []
    nothing_twice(d, "East Gate")  # later it did nothing, twice
    d.finish(False, "🛑 stopped after 40 passes without finishing")
    assert sess.wait_for_learning()
    assert texts(tmp_path, RETIRED) == ["On window:forest, clicking “East Gate” works"]
    assert len(texts(tmp_path)) == 1


def test_a_short_clean_task_makes_no_extra_model_call(tmp_path):
    model, calls = counting_model()
    sess, d = driver(tmp_path, deliberate=model)
    act(d, "click", "Start")
    d.commit_batch(True)
    d.milestone("the setup's result check passed")
    act(d, "click", "Meadow")
    d.commit_batch(True)
    d.task.verified = True
    d.finish(True, "✅ the meadow is shown")
    assert sess.wait_for_learning()
    assert calls == [] and texts(tmp_path) == []


def page(address: str) -> Observation:
    return Observation("Google Chrome", [Element(1, "AXTextField", "Address and search bar", address, 0, 0, 9, 9)],
                       pid=5, page=True)


def test_a_local_page_is_keyed_by_host_and_path_and_found_again_on_another_port(tmp_path):
    first, later = page("127.0.0.1:51234/pages/reaction.html?seed=3"), page("http://127.0.0.1:60001/pages/reaction.html")
    assert lesson_site(first) == lesson_site(later) == "127.0.0.1/pages/reaction.html"
    assert lesson_site(page("localhost:8000/game/")) == "localhost/game"  # "localhost" had no place at all
    assert lesson_site(page("https://www.example.com/a/b")) == "example.com"  # other sites: the host, as before
    store = LessonStore(tmp_path)
    store.add("Google Chrome", ["On 127.0.0.1/pages/reaction.html, clicking “Go” works"],
              site=lesson_site(first))
    sess, d = driver(tmp_path)
    lessons, _, _ = d.context("Google Chrome", later)
    assert lessons and "“Go”" in lessons[0]
    lessons, _, _ = d.context("Google Chrome", page("127.0.0.1:60001/pages/typing.html"))
    assert not any("“Go”" in l for l in lessons)  # another local page
