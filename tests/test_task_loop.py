"""The task loop ends only when it should: completion claims are verified from the screen, a pass with no action
is not the end, a loop is recognised up front, typed text is checked, routines that sit idle are stalled, every
attempt is kept for diagnosis, and passes are lean (text first, stable prompt). Fakes only."""

import json

import pytest

from fakes import FakeApp, FakeModel, FakeScreen, ScriptedBrain, live_session, make_world, \
    run_until_idle
from wingman import author
from wingman.config import ModelProfile, Settings
from wingman.live.protocol import LiveContext, live_system_prompt, parse_line, reactive_profile
from wingman.memory import Memory
from wingman.routines import run_routine
from sims import SimClock
from wingman.skills import Skill, SkillStore

COMPLETE = {"check": "it is done", "complete": True}


def fence(code: str) -> str:
    return f"```python\n{code}\n```"


def form_app():
    """A contact form: a name field, a Submit button that shows "Message sent" once pressed."""
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXTextField", "Full name", value="")
    app.add("AXButton", "Submit", handler=lambda a, action: a.add("AXStaticText", "Message sent"))
    app.add("AXStaticText", "Not sent yet")
    return app


def judge(verdicts=(), advice=("Press Submit.",), kinds=("steps",), lessons='{"lessons": ["Submit sends it"]}'):
    """A deliberate model: answers the verifier, rethink and triage prompts from queues, lessons otherwise."""
    verdicts, advice, kinds = list(verdicts), list(advice), list(kinds)

    def reply(system, text):
        if system == author.VERIFY_SYSTEM:
            v = verdicts.pop(0) if verdicts else (True, "done", "")
            return json.dumps({"complete": v[0], "evidence": v[1], "missing": v[2]})
        if system == author.RETHINK_SYSTEM:
            return advice.pop(0) if advice else "Try something else."
        if system == author.TRIAGE_SYSTEM:
            return json.dumps({"kind": kinds.pop(0) if kinds else "steps", "reason": "fake"})
        if "reusable skill" in system:
            return '{"reusable": true, "name": "send_form", "description": "Send the form", "params": {}}'
        return lessons

    return FakeModel(reply, name="deliberate")


def verifier_calls(model):
    return [t for s, t in model.prompts if s == author.VERIFY_SYSTEM]


# ---------------------------------------------------------------- independent verification


def test_a_false_done_is_rejected_and_the_missing_part_becomes_advice(tmp_path):
    app = form_app()
    deliberate = judge(verdicts=[(False, "", "Submit was not pressed: the page says Not sent yet"),
                                 (True, 'the page says "Message sent"', "")])
    sess, brain, logs = live_session(tmp_path, [
        [{"action": "type", "text": "Ada Park", "element": 1}],
        [{"check": "Filled in the contact form and submitted it", "complete": True}, {"action": "key", "keys": "tab"}],
        [{"action": "click", "element": 2}],
        [COMPLETE],
    ], app, deliberate=deliberate)
    sess.submit_text('fill in the form with "Ada Park" and press Submit')
    run_until_idle(sess)
    first = verifier_calls(deliberate)[0]
    assert 'label="Full name" value="Ada Park"' in first and 'text="Not sent yet"' in first
    assert "THE ASSISTANT CLAIMS: Filled in the contact form and submitted it" in first
    assert ("key", None, "tab") not in app.log  # planned on the false "done": not run
    assert "ADVICE (you were stuck; follow this now):\n- Not done yet: Submit was not pressed" in brain.calls[2]["prompt"]
    assert any(l.startswith('✅ the page says "Message sent"') for l in logs)
    [score] = Memory(tmp_path).scores()
    assert score["success"] and score["verified"] is True


def test_nothing_is_learned_from_a_success_the_verifier_did_not_confirm(tmp_path):
    app = form_app()
    deliberate = judge(verdicts=[(False, "", "nothing was submitted")] * 2, advice=["Press Submit."] * 3)
    passes = [[{"action": "type", "text": "Ada", "element": 1}], [{"action": "key", "keys": "tab"}], [COMPLETE],
              [{"action": "key", "keys": "space"}], [COMPLETE]] + [[{"action": "done", "summary": "x", "success": False}]]
    sess, brain, logs = live_session(tmp_path, passes, app, deliberate=deliberate)
    sess.submit_text("send the form")
    run_until_idle(sess)
    assert SkillStore(tmp_path).all() == []  # no macro from a failed task
    [score] = Memory(tmp_path).scores()
    assert not score["success"] and score["verified"] is False


def test_two_rejected_claims_climb_the_ladder_and_finally_stop_with_the_reason(tmp_path):
    app = form_app()
    deliberate = judge(verdicts=[(False, "", "nothing was submitted")] * 10, advice=["Press Submit."] * 5)
    said = []
    claim = [[{"action": "key", "keys": "tab"}], [COMPLETE]]
    sess, brain, logs = live_session(tmp_path, claim * 8, app, deliberate=deliberate, rethinks=1)
    sess.say = said.append
    sess.submit_text("send the form")
    run_until_idle(sess, limit=100)
    rethinks = [t for s, t in deliberate.prompts if s == author.RETHINK_SYSTEM]
    assert len(rethinks) == 1 and not sess.task_active
    assert said and said[0].startswith("I'm stuck") and any(l.startswith("🛑 I'm stuck") for l in logs)
    assert len(verifier_calls(deliberate)) == 4  # 2 claims, advice, 2 more claims, then the end


def test_if_the_verifier_cannot_answer_the_claim_stands_unverified(tmp_path):
    app = form_app()

    def broken(system, text):
        if system == author.VERIFY_SYSTEM:
            raise RuntimeError("verifier offline")
        return '{"lessons": []}'

    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 2}], [{"action": "key", "keys": "tab"}],
                                                [COMPLETE]], app, deliberate=FakeModel(broken))
    sess.submit_text("send the form")
    run_until_idle(sess)
    [score] = Memory(tmp_path).scores()
    assert score["success"] and score["verified"] is False
    assert SkillStore(tmp_path).all() == [] and any("taking the claim at its word" in l for l in logs)


def counter_app():
    app = FakeApp(name="Counter")
    count = {"n": 0}

    def bump(a, action):
        count["n"] += 1
        a.elements[1].label = f"Count {count['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app, count


COUNT_TO_3 = fence('def run(w):\n    while not w.has_text("Count 3"):\n        w.click(w.find(text="Add")[0])\n'
                   '        w.wait_change(timeout=1)\n    w.done("Count 3")')


def test_a_routines_success_is_verified_and_ends_the_task_without_a_pass(tmp_path):
    app, count = counter_app()
    deliberate = judge(verdicts=[(True, 'the counter shows "Count 3"', "")])
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count to 3"}]], app,
                                     coder=FakeModel([COUNT_TO_3]), deliberate=deliberate, triage="routine")
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert len(brain.calls) == 1 and count["n"] == 3
    assert any(l.startswith('✅ the counter shows "Count 3"') for l in logs)
    assert SkillStore(tmp_path).all()[0].kind == "routine"
    assert Memory(tmp_path).scores()[0]["verified"] is True


def test_a_routine_the_verifier_rejects_is_repaired_with_what_is_missing(tmp_path):
    app, count = counter_app()
    liar = fence('def run(w):\n    w.click(w.find(text="Add")[0])\n    w.done("all done")')
    coder = FakeModel([liar, COUNT_TO_3])
    deliberate = judge(verdicts=[(False, "", 'the counter still shows "Count 0"'), (True, "Count 3", "")])
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count to 3"}]], app, coder=coder,
                                     deliberate=deliberate, triage="routine")
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert 'the request is not complete: the counter still shows "Count 0"' in coder.prompts[1][1]
    assert count["n"] == 3 and not sess.task_active


def test_a_fast_path_skill_is_verified_and_needs_no_pass(tmp_path):
    app, count = counter_app()
    SkillStore(tmp_path).save(Skill(name="count_three", kind="routine", app="Counter", request="count to three",
                                    code=COUNT_TO_3.strip("`").removeprefix("python\n")))
    deliberate = judge(verdicts=[(True, "Count 3", "")])
    sess, brain, logs = live_session(tmp_path, [], app, deliberate=deliberate)
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert brain.calls == [] and count["n"] == 3 and any(l.startswith("✅ Count 3") for l in logs)
    s = SkillStore(tmp_path).get("count_three")
    assert (s.runs, s.successes) == (1, 1)


# ---------------------------------------------------------------- a pass with no action is not the end


def test_empty_passes_wait_for_the_screen_then_go_on(tmp_path):
    app, count = counter_app()
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}], [], [{"action": "click",
                                                "element": 1}], [COMPLETE]], app)
    sess.submit_text("count to two")
    run_until_idle(sess)
    assert count["n"] == 2 and len(brain.calls) == 4 and any(l.startswith("✅") for l in logs)


def test_three_empty_passes_go_to_the_ladder_which_writes_no_routine_for_a_steps_task(tmp_path):
    app, count = counter_app()
    coder = FakeModel([COUNT_TO_3])
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}], [], [], [], [COMPLETE]], app,
                                     coder=coder)
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert coder.prompts == [] and count["n"] == 1 and not sess.task_active
    assert any("I found nothing more to do, but the request does not look complete" in l for l in logs)


def test_without_anything_to_escalate_to_it_stops_and_says_why(tmp_path):
    app, count = counter_app()
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}], [], [], []], app)
    sess.submit_text("count to three")
    run_until_idle(sess)
    assert not sess.task_active and len(brain.calls) == 4
    assert any("I found nothing more to do, but the request does not look complete" in l for l in logs)


def test_a_question_to_the_user_ends_the_task_waiting_for_the_answer(tmp_path):
    app, _ = counter_app()
    sess, brain, logs = live_session(tmp_path, [[{"action": "say", "text": "Which folder?"}]], app)
    sess.submit_text("file it")
    run_until_idle(sess)
    assert len(brain.calls) == 1 and "💬 waiting for your answer" in logs


# ---------------------------------------------------------------- triage


def test_a_loop_is_recognised_up_front_and_goes_straight_to_a_routine(tmp_path):
    app, count = counter_app()
    deliberate = judge(kinds=["routine"], verdicts=[(True, "Count 3", "")])
    sess, brain, logs = live_session(tmp_path, [], app, coder=FakeModel([COUNT_TO_3]), deliberate=deliberate,
                                     triage_always=True)  # no hint in these words: the call is made only when asked
    sess.submit_text("keep clicking Add until it says Count 3")
    run_until_idle(sess)
    assert brain.calls == [] and count["n"] == 3 and "🧭 routine: fake" in logs
    triage = [t for s, t in deliberate.prompts if s == author.TRIAGE_SYSTEM]
    assert triage == ['TASK: keep clicking Add until it says Count 3\n\nWINDOW NOW:\nAPP: Counter\n'
                      '[1] Button text="Add"\n[2] StaticText text="Count 0"']  # judged against the window too


def test_triage_defaults_to_steps_on_doubt():
    def says(text):
        return FakeModel(lambda system, prompt: text)

    assert author.triage(says("I am not sure."), "x")[:2] == ("steps", "")
    assert author.triage(says('{"kind": "routine", "reason": "a game"}'), "x")[:2] == ("routine", "a game")
    assert author.triage(says("routine"), "x")[0] == "routine"
    assert author.triage(says("steps or routine?"), "x")[0] == "steps"


def test_verify_parses_sloppy_verdicts():
    v = author.verify_completion(FakeModel(['```json\n{"complete": "true", "evidence": "Sent"}\n```']), "r", "", [])
    assert v == {"complete": True, "evidence": "Sent", "missing": ""}
    v = author.verify_completion(FakeModel(["looks done to me"]), "r", "", [])
    assert v["complete"] is False and v["missing"] == "no on-screen evidence that the request is complete"


# ---------------------------------------------------------------- typed text must land


def test_typing_that_did_not_land_is_reported_and_held_against_the_method(tmp_path):
    from wingman.lanes import BACKGROUND, Capability, Outcome, Target

    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXTextField", "Email", value="")

    class Silent:
        def __init__(self):
            self.driver = self
            self.backend = self
            self.failed = []

        def inspect(self, pid, ref, point):
            return Target(pid=pid, bundle="com.google.Chrome")

        def mark_failed(self, bundle, kind, method):
            self.failed.append((bundle, kind, method))
            return Capability(bundle, kind, method, BACKGROUND, False, 0.0)

        def execute(self, action, point, pid=None, ref=None):
            return Outcome(True, action.kind, "ax_selected_text", BACKGROUND,  # says ok, types nothing
                           bundle="com.google.Chrome")

    ada = "ada" + "@" + "example.com"
    sess, brain, logs = live_session(tmp_path, [[{"action": "type", "text": ada, "element": 1}],
                                                [{"action": "done", "summary": "x", "success": False}]], app)
    sess.runner.executor = Silent()
    sess.submit_text("type the email")
    run_until_idle(sess)
    assert f"Typing “{ada}” -> typed, but the field still shows ''" in brain.calls[1]["prompt"]
    assert sess.runner.executor.failed == [("com.google.Chrome", "type", "ax_selected_text")]


# ---------------------------------------------------------------- stalls of idle routines


def test_a_routine_waiting_on_a_frozen_screen_is_stalled_with_its_line():
    app, _ = counter_app()
    clock = SimClock()
    code = 'def run(w):\n    while True:\n        if w.has_text("You win"):\n            w.done("won")\n' \
           '        w.wait_change()\n'
    r = run_routine(code, make_world(app, clock=clock))
    assert not r.halted and r.error.startswith("stalled: you were waiting for the screen to change; the screen "
                                               "has not changed for 2")
    assert r.error.endswith("(last line executed: 5)") and clock.now < 25


def test_a_long_sleep_it_asked_for_is_not_cut_short_but_waiting_for_a_text_on_a_still_screen_is_a_stall():
    app, _ = counter_app()
    clock = SimClock()
    r = run_routine('def run(w):\n    w.wait(30)\n    w.wait(30)\n    w.done("slept")\n', make_world(app, clock=clock))
    assert r.success and clock.now >= 60
    clock = SimClock()
    r = run_routine('def run(w):\n    w.wait_for("Game over", timeout=300)\n    w.done("over")\n',
                    make_world(app, clock=clock))
    assert r.error == ('stalled: you were waiting for "Game over"; the screen has not changed for 20s and shows: '
                       '"Add", "Count 0" (last line executed: 2)') and clock.now < 25


def test_repeated_actions_that_change_nothing_stall_after_eight():
    app = FakeApp()
    app.add("AXButton", "Occupied")
    r = run_routine("def run(w):\n    while True:\n        w.click(w.find(text='Occupied')[0])\n", make_world(app))
    assert r.error == "stalled: nothing on screen changed for 8 actions" and r.actions == 8


def test_a_message_not_on_screen_is_a_later_state_text_when_the_rest_is_known():
    from wingman.develop import develop

    app, count = counter_app()
    guess = fence('def run(w):\n    while not w.has_text("Congratulations"):\n        w.click(w.find(text="Add")[0])\n'
                  '        w.wait_change(timeout=1)\n        if w.has_text("Count 3"):\n            w.done("3")')
    coder = FakeModel([guess, COUNT_TO_3])
    dev = develop(coder, "count to three", lambda m: make_world(app, clock=SimClock(), memory=m), 3)
    # "Add" is on screen: it runs at once, no warning
    assert dev.success and dev.attempts[0].result is not None and len(coder.prompts) == 1


# ---------------------------------------------------------------- run log and kept artifacts


def test_every_routine_attempt_is_written_to_the_run_log(tmp_path):
    from wingman.memory import RunLog

    app, count = counter_app()
    broken = fence("def run(w):\n    w.fail('no idea')")
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count to 3"}], [COMPLETE]], app,
                                     coder=FakeModel([broken, COUNT_TO_3]), triage="routine")
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("count to three")
    run_until_idle(sess)
    events = [json.loads(l) for l in (tmp_path / "run.jsonl").read_text().splitlines()]
    attempts = [e for e in events if e.get("event") == "routine_attempt"]
    assert [a["ended"] for a in attempts] == ["gave up", "done"]
    assert attempts[0]["problem"] == "your program gave up at line 2 with: no idea" and "w.fail" in attempts[0]["code"]
    assert attempts[1]["actions"] == 3 and attempts[1]["goal"] == "count to three"


def triaging_coder(programs):
    """A coder that is also the triager, and calls every task one that needs a routine."""
    programs = list(programs)
    return FakeModel(lambda system, text: '{"kind": "routine", "reason": "fake"}' if system == author.TRIAGE_SYSTEM
                     else programs.pop(0))


def test_a_headless_run_keeps_its_log_run_log_and_routine_attempts(tmp_path):
    from wingman.control import Control
    from wingman.live.headless import HeadlessAgent

    app, count = counter_app()
    app.name, app.pid = "Google Chrome", 42
    agent = HeadlessAgent(Settings(home=tmp_path), log=lambda *_: None,
                          brain=ScriptedBrain([[{"action": "automate", "goal": "count to 3"}], [COMPLETE]]),
                          observer=app, executor=app, screen=FakeScreen(), control=Control(),
                          clients=(None, triaging_coder([fence("def run(w):\n    w.fail('hm')"), COUNT_TO_3])),
                          frontmost=lambda: ("Google Chrome", 42), poll=0.005)
    agent.session._grab_window = lambda pid: None  # no window capture in tests
    try:
        info = agent.run("count to three", timeout=10, keep=tmp_path / "keep", app="Google Chrome")
    finally:
        agent.close()
    keep = tmp_path / "keep"
    assert info["kept"] == str(keep) and info["success"]
    assert "ran a routine -> finished" in (keep / "agent.log").read_text()
    assert '"event": "routine_attempt"' in (keep / "run.jsonl").read_text()
    first = (keep / "routines" / "attempt-01.py").read_text()
    assert first.startswith("# goal: count to three\n# ended: gave up\n# problem: your program gave up at line 2")
    assert "w.fail('hm')" in first and (keep / "routines" / "attempt-02.py").exists()


def test_bench_names_each_kept_run_and_says_where(tmp_path, capsys):
    from argparse import Namespace

    from wingman.bench.harness import BenchResult
    from wingman.cli import _bench_runs, cmd_bench

    runs = _bench_runs(["tictactoe", "form"], 2)
    assert sorted(set(runs.values())) == [("form", 1), ("form", 2), ("tictactoe", 1)]  # same text, seed 1
    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    kept, info_kept = [], []

    class Agent:
        def __init__(self, *a, **k):
            pass

        def runs_done(self):
            return len(kept)

        def use_home(self, home):
            pass

        def run(self, request, timeout, app=None, keep=None):
            kept.append(keep)
            return {"success": True}

        def close(self):
            pass

    def suite(task_ids, run_request, open_url, label, repeats, results_path, close_page, log, timeout_scale=1.0):
        from wingman.bench.tasks import get_task

        task = get_task("form")
        info = run_request(task.request_text({**task.params, "seed": "1"}, task.expected(1)), 100)
        info_kept.append(info["kept"])
        return [BenchResult("form", label, True, {}, 1.0, "now", info=info)]

    args = Namespace(tasks=["form"], model=None, deliberate=None, coder=None, repeats=1, label=None, fresh=True,
                     timeout_scale=1.0, table=False, compare=None, results=None, config=config, keep=None)
    cmd_bench(args, make_agent=Agent, suite=suite, log=lambda *_: None)
    assert kept[0].name == "01-form-seed1" and kept[0].parent.parent == tmp_path / "bench" / "runs"
    assert info_kept == [str(kept[0])]  # each result records where its logs and routine attempts are
    assert f"runs kept in {kept[0].parent}" in capsys.readouterr().out


# ---------------------------------------------------------------- lean passes


def rich_app(n=10):
    app = FakeApp(name="Google Chrome", pid=42)
    for i in range(n):
        app.add("AXButton", f"Button {i}")
    return app


def vision_session(tmp_path, app, passes, **kw):
    sess, brain, logs = live_session(tmp_path, passes, app, **kw)
    brain.profile = ModelProfile(name="reactive", provider="ollama", model="m", vision=True)
    from fakes import FakeScreen as _Screen
    from PIL import Image

    from wingman.live.screen_stream import Frame

    class Screen(_Screen):
        def latest(self):
            return Frame(Image.new("RGB", (400, 200), "white"), 0.0, 400, 200)

    sess.screen = Screen()
    images = []
    stream = brain.stream

    def spy(system, prompt, image, cancel):
        images.append(image is not None)
        return stream(system, prompt, image, cancel)

    brain.stream = spy
    return sess, brain, images


def test_text_first_screenshots_only_when_the_list_is_poor_nothing_changed_or_asked(tmp_path):
    sess, brain, images = vision_session(tmp_path, rich_app(), [
        [{"action": "click", "element": 1}],   # rich list: no image
        [{"action": "look"}],                  # changed nothing above, so this pass has one; then it asks to look
        [{"action": "key", "keys": "tab"}],    # asked: image
        [COMPLETE]])
    sess.submit_text("do it")
    run_until_idle(sess)
    assert images == [False, True, True, True]  # the last: tab changed nothing
    assert len({c["system"] for c in brain.calls}) == 1  # the system prompt never changed
    sess, brain, images = vision_session(tmp_path, rich_app(3), [[{"action": "done", "summary": "x"}]])
    sess.submit_text("do it")
    run_until_idle(sess)
    assert images == [True]  # a poor list (a canvas, custom UI)
    sess, brain, images = vision_session(tmp_path, rich_app(3), [[{"action": "done", "summary": "x"}]],
                                         vision="never")
    sess.submit_text("do it")
    run_until_idle(sess)
    assert images == [False]


def test_the_prompt_puts_what_stays_the_same_first():
    ctx = LiveContext(requests=["fill the form"], recent=["typed"], app="Chrome", elements=["[1] Button"],
                      new_speech_text="and submit", lessons=["l1"], skills=["s1"], advice=["a1"])
    text = ctx.render()
    order = [text.index(k) for k in ("WHAT THE USER ASKED", "LESSONS FROM EARLIER", "SKILLS YOU KNOW", "ADVICE",
                                     "NEW FROM THE USER", "FRONTMOST APP", "UI ELEMENTS", "WHAT YOU DID")]
    assert order == sorted(order)
    p = live_system_prompt(True, 1000, 3)
    assert '{"action": "look"}' in p and 'value="" means EMPTY' in p and "No explanations" in p
    assert parse_line('{"action": "look"}').__class__.__name__ == "Look"


def test_the_reactive_output_is_capped_unless_it_thinks():
    p = ModelProfile(name="q", provider="ollama", model="m", max_tokens=600)
    assert reactive_profile(p, 300).max_tokens == 300 and reactive_profile(p, 0).max_tokens == 600
    thinking = ModelProfile(name="t", provider="ollama", model="m", max_tokens=600, think=True)
    assert reactive_profile(thinking, 300).max_tokens == 600




def _ends(tmp_path, monkeypatch, app):
    """A session whose TaskEnd events, key releases, calls to skills.finish and attempts files are counted."""
    from wingman.live import engine_task
    from wingman.live import events as ev

    sess, brain, logs = live_session(tmp_path, [], app)
    seen = {"ends": [], "released": 0, "finished": 0, "written": 0}
    sess.events.sink = lambda e: seen["ends"].append(e.outcome) if isinstance(e, ev.TaskEnd) else None
    release, finish = sess.runner.release_keys, sess.skills.finish

    def released():
        seen["released"] += 1
        release()

    def finished(ok, message):
        seen["finished"] += 1
        finish(ok, message)

    sess.runner.release_keys, sess.skills.finish = released, finished
    monkeypatch.setattr(engine_task, "write_attempts", lambda folder: seen.update(written=seen["written"] + 1))
    return sess, brain, seen


def test_a_task_ended_by_a_failure_ends_like_any_other(tmp_path, monkeypatch):
    """A model that keeps failing ends the task through the one ending: its TaskEnd, its held keys let go, its
    attempts written."""
    sess, brain, seen = _ends(tmp_path, monkeypatch, form_app())

    def broken(*args, **kwargs):
        raise RuntimeError("the model returned nonsense")
        yield  # a generator, as a model's stream is

    brain.stream = broken
    sess.submit_text("fill in the form")
    run_until_idle(sess)
    assert not sess.task_active
    assert seen == {"ends": ["failed"], "released": 1, "finished": 1, "written": 1}


def test_a_task_is_ended_once_however_many_things_end_it(tmp_path, monkeypatch):
    """Ended three times inside the loop's work (as most endings are: in an action, a model call): one TaskEnd, one
    count and one attempts file once the work unwinds, and none again at the next task's work."""
    sess, brain, seen = _ends(tmp_path, monkeypatch, form_app())

    def ending(n):
        if n == 1:
            sess._end_task("✅ it is done")
            sess._end_task("🛑 a second ending")
            sess._end_task("stopped: you pressed Esc twice")  # a stop after the end: said, keys let go, nothing ended

    brain.on_pass = ending
    sess.submit_text("fill in the form")
    run_until_idle(sess)
    assert not sess.task_active
    assert seen == {"ends": ["done"], "released": 2, "finished": 1, "written": 1}
    sess.submit_text("fill in the other form")
    run_until_idle(sess)
    assert len(seen["ends"]) == 2 and seen["finished"] == 2  # the first task's end is not published again


def test_what_waits_for_a_tasks_end_runs_after_its_run_is_counted_and_never_in_the_next_task(tmp_path, monkeypatch):
    """after_task_end: at once with no ending pending; else once skills.finish has counted the run. When finish
    raises, it is dropped, not run at the next task's end."""
    sess, brain, seen = _ends(tmp_path, monkeypatch, form_app())
    order = []
    sess.after_task_end(lambda: order.append("at once"))
    assert order == ["at once"]
    finish = sess.skills.finish
    sess.skills.finish = lambda ok, message: order.append("counted") or finish(ok, message)

    def ending(n):
        if n == 1:
            sess._end_task("🛑 the skill failed")
            sess.after_task_end(lambda: order.append("repair"))
            assert order == ["at once"]  # the end is settled after the work: not yet

    brain.on_pass = ending
    sess.submit_text("fill in the form")
    run_until_idle(sess)
    assert order == ["at once", "counted", "repair"]

    def broken(ok, message):
        raise RuntimeError("the score file is unreadable")

    sess.skills.finish = broken
    sess._ending, sess._then = "🛑 the skill failed again", [lambda: order.append("leaked repair")]
    with pytest.raises(RuntimeError):
        sess._settle_end()
    sess.skills.finish = finish
    sess._ending = "✅ the next task"
    sess._settle_end()
    assert "leaked repair" not in order
