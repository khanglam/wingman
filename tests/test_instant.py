"""Requests that need no model (instant.py), and the triage call made only when the request hints at something
other than steps (author.triage_hint). Fakes only."""

import json

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import author
from wingman.live import engine_task, instant
from wingman.live import events as ev
from wingman.memory import RunLog
from wingman.perception import Element, Observation


def obs(*elements, page=None):
    return Observation("App", [Element(i, role, label, "", 10 * i, 10, 20, 20) for i, (role, label) in
                               enumerate(elements, start=1)], pid=7, page=page)


def kinds(hit):
    return [(a.kind, a.keys or a.dy or a.app or a.url or a.element) for a in hit.actions]


# ---------------------------------------------------------------- the table


def test_the_table_turns_short_commands_into_actions():
    web = obs(page=True)
    assert kinds(instant.match("scroll down", web)) == [("scroll", -5)]
    assert kinds(instant.match("Please scroll down a bit.", web)) == [("scroll", -2)]  # speech: politeness, a dot
    assert kinds(instant.match("page up", web)) == [("scroll", 5)]
    assert kinds(instant.match("scroll to the bottom of the page", web)) == [("key", "end")]
    assert kinds(instant.match("go to the top", web)) == [("key", "home")]
    assert kinds(instant.match("go back", web)) == [("key", "cmd+[")]
    assert kinds(instant.match("go forward", web)) == [("key", "cmd+]")]
    assert kinds(instant.match("refresh the page", web)) == [("key", "cmd+r")]
    assert kinds(instant.match("open a new tab", web)) == [("key", "cmd+t")]
    assert instant.match("close this tab", web).kind == "close tab"


def test_browser_keys_only_in_a_browser_where_back_may_name_a_button():
    assert instant.match("reload", obs()) is None and instant.match("new tab", obs()) is None
    hit = instant.match("back", obs(("AXButton", "Back"), ("AXButton", "Next")))
    assert hit.kind == "click" and hit.element.label == "Back"  # a native app's own Back button


def test_open_a_bare_domain_or_an_installed_app_tolerating_speech_punctuation():
    apps = lambda: ["Notes", "Google Chrome", "Calculator"]  # noqa: E731
    assert kinds(instant.match("Open amazon.com.", obs(), apps)) == [("open_url", "https://amazon.com")]
    assert kinds(instant.match("open news.ycombinator.com/newest!", obs(), apps)) == \
        [("open_url", "https://news.ycombinator.com/newest")]
    assert kinds(instant.match("Can you open Notes?", obs(), apps)) == [("open_app", "Notes")]
    assert kinds(instant.match("open chrome", obs(), apps)) == [("open_app", "Google Chrome")]
    assert instant.match("open groceries", obs(), apps) is None  # not an app, not a control: the model's
    assert instant.match("open Notes and make a note", obs(), apps) is None


def test_find_reads_as_a_page_search_only_when_it_says_so():
    assert instant.match('find "launch date"', obs()).text == "launch date"
    assert instant.match("find launch date on this page", obs()).text == "launch date"
    assert instant.match("find Hubble", obs()).text == "Hubble"
    assert instant.match("find a cheap flight to Paris", obs()) is None
    assert instant.match("find the cheapest one and buy it", obs()) is None


def test_a_label_naming_exactly_one_control_is_clicked_and_anything_ambiguous_is_not():
    screen = obs(("AXButton", "Save"), ("AXButton", "Save As…"), ("AXLink", "Sign in"), ("AXButton", "Cancel"),
                 ("AXStaticText", "Submit"), ("AXTextField", "Search"))
    assert instant.match("click sign in", screen).element.label == "Sign in"
    assert instant.match("Cancel", screen).element.label == "Cancel"  # just the label
    assert instant.match("click save", screen) is None  # "Save" and "Save As…": two controls
    assert instant.match("submit", screen) is None  # static text is not a control
    assert instant.match("search", screen) is None  # a field needs words to type
    assert instant.match("sign", screen) is None  # a bare word must be the whole label
    disabled = Observation("App", [Element(1, "AXButton", "Go", "", 0, 0, 20, 20, enabled=False)], pid=7)
    assert instant.match("go", disabled) is None


def test_long_or_multi_part_requests_are_not_candidates_and_cost_no_read():
    assert not instant.candidate("open Notes and make a new note titled groceries")
    assert not instant.candidate("Scroll down a bit and click Save score")
    assert not instant.candidate("In Calculator, work out 51 times 17")
    assert instant.candidate("scroll down") and instant.candidate("click Save") and instant.candidate("Open amazon.com.")


def test_control_words_on_their_own():
    assert instant.control_intent("Stop.") == "stop" and instant.control_intent("please pause") == "pause"
    assert instant.control_intent("carry on") == "resume"
    assert instant.control_intent("stop the timer") == "" and instant.control_intent("continue the form") == ""


# ---------------------------------------------------------------- in the session


class Web(FakeApp):
    def observe(self, vision, pid=None):
        o = super().observe(vision, pid)
        o.page = True
        return o

    def scroll_to(self, ref, pid=None):
        self.log.append(("scroll_to", ref.label, None))


class Windows:
    def __init__(self, titles):
        self.list = titles

    def running(self):
        return [("Google Chrome", 7)]

    def titles(self, pid):
        return list(self.list)

    def raise_window(self, pid, title):
        return True


def events(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_an_instant_request_runs_through_the_runner_with_no_model_call(tmp_path):
    app = Web(name="Google Chrome")
    app.add("AXButton", "Go")
    deliberate = FakeModel(lambda s, t: '{"lessons": []}')
    sess, brain, logs = live_session(tmp_path, [], app, deliberate=deliberate, coder=FakeModel([]))
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("Scroll down.")
    run_until_idle(sess)
    assert app.log == [("scroll", None, None)] and brain.calls == [] and deliberate.prompts == []
    assert not sess.task_active and logs[-1] == "✅ scrolled down"
    [e] = [e for e in events(tmp_path / "run.jsonl") if e["event"] == "instant"]
    assert e["intent"] == "scroll down" and e["outcome"] == "ok"
    assert sess.skills.last_score["method"] == "instant" and sess.skills.last_score["verified"] is False


def test_an_instant_action_still_meets_the_runners_guard(tmp_path):
    app = Web(name="Google Chrome")
    sess, brain, logs = live_session(tmp_path, [], app)
    sess.runner.guard = lambda action, target, o: "that is the user's own page"
    sess.submit_text("reload")
    run_until_idle(sess)
    assert app.log == [] and brain.calls == [] and logs[-1].startswith("🛑 Pressing cmd+r: not done: that is the user")


def _ending(tmp_path, app):
    """A session whose typed events and calls to skills.finish are kept."""
    sess, brain, logs = live_session(tmp_path, [], app)
    published, finished = [], []
    sess.events.sink = published.append
    finish = sess.skills.finish
    sess.skills.finish = lambda ok, message: finished.append(message) or finish(ok, message)
    return sess, published, finished


def test_an_instant_click_on_a_human_check_ends_the_task_once_and_nothing_follows_it(tmp_path, monkeypatch):
    app = FakeApp()
    app.add("AXCheckBox", "I'm not a robot")
    sess, published, finished = _ending(tmp_path, app)
    written = []
    monkeypatch.setattr(engine_task, "write_attempts", lambda folder: written.append(folder))
    sess.submit_text("click I'm not a robot")
    run_until_idle(sess)
    assert app.log == [] and not sess.task_active
    assert len([e for e in published if isinstance(e, ev.TaskEnd)]) == 1 and len(finished) == 1
    assert len(written) == 1
    starts = [e.id for e in published if isinstance(e, ev.ActionStart)]
    assert starts and starts == [e.id for e in published if isinstance(e, ev.ActionEnd)]
    assert not any("not a robot" in line and "->" in line for line in sess.recent)  # the loop did not go on


def test_an_instant_action_whose_runner_raises_still_ends_in_the_stream(tmp_path):
    from wingman.world import Halt

    app = Web(name="Google Chrome")
    sess, published, finished = _ending(tmp_path, app)

    def halted(action, obs, *a):
        raise Halt("stopped")

    sess.runner.run = halted
    sess.submit_text("reload")
    run_until_idle(sess)
    starts = [e.id for e in published if isinstance(e, ev.ActionStart)]
    ends = [e for e in published if isinstance(e, ev.ActionEnd)]
    assert starts and starts == [e.id for e in ends] and not ends[0].ok


def test_a_label_click_and_a_correction_mid_task_is_never_instant(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Save")
    sess, brain, logs = live_session(tmp_path, [[{"action": "key", "keys": "tab"}], [{"action": "done", "summary": "x"}]],
                                     app)
    sess.submit_text("click Save")
    run_until_idle(sess)
    assert app.log == [("click", "Save", None)] and brain.calls == [] and logs[-1] == "✅ clicked “Save”"
    sess.submit_text("write a long letter")
    sess.tick(0)
    sess.submit_text("Save")  # while that task runs: a correction for the brain, not a click
    run_until_idle(sess)
    assert app.log[-1] != ("click", "Save", None) and "NEW FROM THE USER: Save" in brain.calls[-1]["prompt"]


def test_close_tab_only_closes_a_tab_wingman_opened(tmp_path):
    app = Web(name="Google Chrome")
    sess, brain, logs = live_session(tmp_path, [], app)
    titles = ["Reddit - my thread"]
    sess.windows = Windows(titles)
    sess.submit_text("close tab")
    run_until_idle(sess)
    assert app.log == [] and logs[-1].startswith("🛑 I only close tabs I opened")
    real_titles = sess.windows.titles
    sess.windows.titles = lambda pid: ["New Tab"] if app.log else real_titles(pid)  # the new tab, once opened
    sess.submit_text("new tab")  # Wingman opens one
    run_until_idle(sess)
    sess.windows.titles = real_titles
    titles[:] = ["Reddit - my thread (1 new)"]  # the user's page changed its title: still not Wingman's
    sess.submit_text("close tab")
    run_until_idle(sess)
    assert len(app.log) == 1 and logs[-1].startswith("🛑 I only close tabs I opened")
    titles[:] = ["New Tab"]
    sess.submit_text("close the tab")
    run_until_idle(sess)
    assert [k for _, _, k in app.log] == ["cmd+t", "cmd+w"] and logs[-1] == "✅ pressed cmd+w"
    sess.submit_text("close tab")  # the one it opened is gone; the user's own is in front again
    titles[:] = ["Reddit - my thread"]
    run_until_idle(sess)
    assert len(app.log) == 2


def test_find_brings_the_first_match_into_view_or_hands_over_when_there_is_none(tmp_path):
    app = Web(name="Google Chrome")
    app.add("AXStaticText", "Launched 24 April 1990")
    app.add("AXStaticText", "Launch vehicle: Space Shuttle")
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("find launch")
    run_until_idle(sess)
    assert app.log == [("scroll_to", "Launched 24 April 1990", None)] and brain.calls == []
    assert logs[-1] == '✅ found "launch" 2 times on the page; the first: "Launched 24 April 1990"'
    sess.submit_text("find Voyager")  # not on the page: it may mean something else, so the brain gets it
    run_until_idle(sess)
    assert len(brain.calls) == 1


def test_stop_pause_and_resume_act_on_the_running_task(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Add")
    sess, brain, logs = live_session(tmp_path, [[{"action": "key", "keys": "tab"}]] * 5, app)
    sess.submit_text("write a long letter")
    sess.tick(0)
    sess.submit_text("pause")
    sess.tick(0)
    assert sess.control.paused.is_set() and sess.task_active and "⏸  paused: say or type resume to carry on" in logs
    calls = len(brain.calls)
    sess.submit_text("Resume.")
    sess.tick(0)
    assert not sess.control.paused.is_set() and len(brain.calls) == calls + 1
    sess.submit_text("stop")
    sess.tick(0)
    assert not sess.task_active and "stopped: you said stop" in logs
    assert all("NEW FROM THE USER: stop" not in c["prompt"] for c in brain.calls)


# ---------------------------------------------------------------- the triage call, only when hinted


def test_triage_hints():
    for request in ("Open Calculator and work out 37 times 12", "Fill in the contact form with my name and submit it",
                    "Play tic-tac-toe against the bot until you win", "For each of the 150 rows, click Archive",
                    "Can you open up note app and make a new note", "Book me a table for two on Friday at 7",
                    "Can you go to Google Chrome and look for the weather in LA?"):
        assert author.triage_hint(request) == "", request
    assert author.triage_hint("Do the reaction time test and get under 100 ms") == "a timed task or a program"
    assert author.triage_hint("Write a script that clicks Next") == "a timed task or a program"
    assert author.triage_hint("Can you tell me what this error says?") == "a question"
    assert author.triage_hint("What is the launch date shown on this page?") == "a question"
    assert author.triage_hint("Can you try again now please?", previous="x (steps; it ended: ...)") == \
        "a follow-up to the previous request"
    assert author.triage_hint("try again") == ""  # no previous request: nothing to restate


def triager(kind="routine", ready=True, setup=""):
    def reply(system, text):
        if system == author.TRIAGE_SYSTEM:
            return json.dumps({"kind": kind, "reason": "fake", "ready": ready, "setup": setup})
        if system == author.VERIFY_SYSTEM:
            return '{"complete": true, "evidence": "done", "missing": ""}'
        return '{"lessons": []}'
    return FakeModel(reply)


def test_a_request_with_no_hint_is_stepped_with_no_triage_call(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Add")
    deliberate = triager()
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "label": "Add"}], [{"action": "done", "summary": "x"}]],
                                     app, deliberate=deliberate, coder=FakeModel([]))
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("count to two by pressing Add")
    run_until_idle(sess)
    assert not any(s == author.TRIAGE_SYSTEM for s, _ in deliberate.prompts) and len(brain.calls) == 2
    assert logs[2].startswith("🧭 steps (no triage call")
    [t] = [e for e in events(tmp_path / "run.jsonl") if e["event"] == "triage"]
    assert t["by"] == "hints" and t["seconds"] == 0.0 and t["kind"] == "steps"


def test_a_hinted_request_gets_the_call_and_its_cost_is_recorded(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Add")
    deliberate = triager(kind="steps")
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "x"}]], app, deliberate=deliberate,
                                     coder=FakeModel([]))
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("press Add as fast as you can")
    run_until_idle(sess)
    [t] = [e for e in events(tmp_path / "run.jsonl") if e["event"] == "triage"]
    assert t["by"] == "model" and t["why"] == "a timed task or a program" and "seconds" in t


def test_the_brain_asking_for_a_routine_gets_triage_then_with_the_setup_first_when_not_on_screen(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Start")
    deliberate = triager(kind="routine", ready=False, setup="open the game in a new tab")
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "play it"}],
                                                [{"action": "done", "summary": "x", "success": False}]],
                                     app, deliberate=deliberate, coder=FakeModel([]))
    sess.submit_text("play the game on this page")
    run_until_idle(sess)
    triaged = [t for s, t in deliberate.prompts if s == author.TRIAGE_SYSTEM]
    assert len(triaged) == 1 and "🧰 not on screen yet; setting it up first: open the game in a new tab" in logs
    assert "SET UP FIRST, only this: open the game in a new tab" in brain.calls[1]["prompt"]


def test_the_brain_asking_for_a_routine_that_triage_calls_steps_is_told_to_carry_on_step_by_step(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Add")
    deliberate = triager(kind="steps")
    coder = FakeModel(["```python\ndef run(w):\n    w.done('ok')\n```"])
    sess, brain, logs = live_session(tmp_path, [[{"action": "automate", "goal": "count"}], [{"check": "x",
                                                                                            "complete": True}]],
                                     app, deliberate=deliberate, coder=coder)
    sess.submit_text("count up with Add")
    run_until_idle(sess)
    assert [s for s, _ in deliberate.prompts].count(author.TRIAGE_SYSTEM) == 1 and coder.prompts == []
    assert "automate -> not done: this task is done step by step (a routine is only for a timed task" \
        in brain.calls[1]["prompt"]


def test_a_follow_up_with_no_hint_of_its_own_is_triaged_to_restate_it(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Add")
    deliberate = triager(kind="steps")
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "x"}]] * 2, app, deliberate=deliberate,
                                     coder=FakeModel([]))
    sess.submit_text("count up with Add")
    run_until_idle(sess)
    sess.submit_text("do it again")
    run_until_idle(sess)
    [t] = [t for s, t in deliberate.prompts if s == author.TRIAGE_SYSTEM]
    assert t.startswith("TASK: do it again\n\nPREVIOUS REQUEST (asked before this task): count up with Add")


