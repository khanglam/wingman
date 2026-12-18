"""Lessons: grounded in the run (A), scoped to app and site (B), merged, confirmed and retired (C), shown by
`wingman memory` (D), and taken from what you say while it works (told by you)."""

from __future__ import annotations

import json
import os

from fakes import FakeApp, FakeModel, live_session, run_until_idle

from wingman import author
from wingman.lessons import (RETIRED, TOLD, UNVERIFIED, LessonStore, RunFacts, Step, derive_facts, explicit_lesson,
                             format_summary, host_of, rejection, site_of, summary)
from wingman.perception import Element, Observation

HB = "humanbenchmark.com"
COMPLETE = {"check": "the request is done", "complete": True}


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def step(n, kind="click", target="", outcome="ok", changed=True, site=HB, point=False, text="", fg=False):
    return Step(n=n, app="Google Chrome", site=site, kind=kind, target=target, point=point, text=text,
                outcome=outcome, foreground=fg, changed=changed)


def reaction_run(**kw) -> RunFacts:
    """The human benchmark run of 2026-12-17: a bare point refused, the start text worked with the real cursor,
    then clicks at a point in the test box worked; the verifier quoted the page."""
    steps = [step(1, point=True, outcome="not done: coordinates need a screenshot; this model has no vision"),
             step(2, target="Click anywhere to start.", outcome="ok (used your cursor/keyboard: hid_click)", fg=True),
             step(3, point=True, outcome="ok (used your cursor/keyboard: hid_click)", fg=True)]
    base = dict(run="r1", app="Google Chrome", goal="try a human benchmark test", success=True, steps=steps,
                evidence='heading shows "2187 ms" with "Click to keep going"', site=HB,
                window_title="Human Benchmark - Google Chrome")
    base.update(kw)
    return RunFacts(**base)


# ---------------------------------------------------------------- A. grounded


def test_facts_come_from_what_happened_in_the_run():
    facts = derive_facts(reaction_run())
    texts = [f["template"] for f in facts]
    assert texts[0] == f"On {HB}, clicking “Click anywhere to start.” works (it used the real cursor)"
    assert "not done" in facts[0]["events"][0] and facts[0]["anchors"] == ["Click anywhere to start."]
    assert any("clicking a point inside it works with the real cursor" in t for t in texts)
    # the verifier's quoted text, but not the number read off this run
    assert any("“Click to keep going” is shown once it is done" in t for t in texts)
    assert not any("2187" in t for t in texts)


def test_success_texts_only_from_a_verified_success_and_never_the_request_or_title():
    assert not any(f["type"] == "success_text" for f in derive_facts(reaction_run(success=False)))
    run = reaction_run(evidence='the page says "Human Benchmark" and "try a human benchmark test" and "Well done"')
    got = [f["target"] for f in derive_facts(run) if f["type"] == "success_text"]
    assert got == ["Well done"]


def test_an_action_that_keeps_changing_nothing_is_a_fact_and_a_popup_choice_too():
    run = reaction_run(steps=[step(1, target="Start", changed=False), step(2, target="Start", changed=False),
                              step(3, kind="select", target="AI Level", text="Medium")], evidence="")
    texts = [f["template"] for f in derive_facts(run)]
    assert f"On {HB}, clicking “Start” changes nothing" in texts
    assert f"On {HB}, the “AI Level” popup offers “Medium”" in texts


def test_rejected_at_save_time():
    anchors = ["Click anywhere to start."]
    assert rejection("Prefer a scripted skill over hand-clicking each move", None).startswith("about scripts")
    assert rejection("Take a screenshot to check the page", None).startswith("advice the engine")
    assert rejection("Verify success by reading concrete page state", None).startswith("advice the engine")
    assert rejection("On humanbenchmark.com, plan the click timing in advance", anchors) == \
        "names nothing observed in the run"
    assert rejection("On humanbenchmark.com, 'Click anywhere to start.' begins the test", anchors) == ""
    assert rejection("In Mail, the “Confirm” button sends it", ["Confirm"]) == ""  # a quoted label is not advice


def test_the_model_phrases_and_a_bad_phrasing_falls_back_to_the_fact(tmp_path):
    store = LessonStore(tmp_path, Clock())

    def phrase(run, facts):
        return {1: "On humanbenchmark.com, 'Click anywhere to start.' begins the reaction test",
                2: "On humanbenchmark.com, it must be clicked by coordinates"}  # engine advice: rejected

    learned = store.learn(reaction_run(), phrase)
    texts = [l.text for l in learned.added]
    assert texts[0] == "On humanbenchmark.com, 'Click anywhere to start.' begins the reaction test"
    assert texts[1].startswith(f"On {HB}, the active area lists no element")  # the template instead
    assert any("coordinates" in t for t, _ in learned.rejected)
    saved = store.all()[0]
    assert saved.site == HB and saved.fact["type"] == "worked" and saved.evidence[0]["run"] == "r1"
    assert len(saved.evidence[0]["events"]) == 2


# ---------------------------------------------------------------- B. scope


def browser(url: str) -> Observation:
    return Observation("Google Chrome", [Element(1, "AXTextField", "Address and search bar", url, 0, 0, 9, 9)],
                       pid=5, page=True)


def test_site_is_the_host_in_a_browser_and_a_document_kind_elsewhere():
    assert host_of("https://www.humanbenchmark.com/tests/reactiontime") == HB
    assert site_of(browser("data.bangtech.com/algorithm/tic-tac-toe.htm")) == "data.bangtech.com"
    assert site_of(browser("human benchmark test")) == ""  # a search being typed, not a page
    assert site_of(Observation("TextEdit", []), "notes.txt — Edited") == "*.txt"
    assert site_of(Observation("Notes", []), "Notes – 13 notes") == ""


def test_only_lessons_for_this_app_and_site_reach_the_prompt_most_specific_first(tmp_path):
    clock = Clock()
    store = LessonStore(tmp_path, clock)
    store.learn(reaction_run())
    clock.now += 10
    store.add("Google Chrome", ["In Google Chrome, cmd+l focuses the address bar"])
    store.add("Notes", ["In Notes, cmd+n makes a note"])
    on_hb = [l.text for l in store.for_prompt("Google Chrome", HB)]
    assert on_hb[0].startswith(f"On {HB}") and on_hb[-1] == "In Google Chrome, cmd+l focuses the address bar"
    elsewhere = [l.text for l in store.for_prompt("Google Chrome", "data.bangtech.com")]
    assert elsewhere == ["In Google Chrome, cmd+l focuses the address bar"]
    assert all("Notes" not in t for t in on_hb)
    assert len(store.for_prompt("Google Chrome", HB, budget=20)) == 1  # the token budget


def test_the_prompt_shows_the_lessons_for_the_page_it_is_on(tmp_path):
    LessonStore(tmp_path).learn(reaction_run())
    app = FakeApp(name="Google Chrome")
    app.add("AXTextField", "Address and search bar", "https://humanbenchmark.com/tests/reactiontime")
    app.add("AXButton", "Start")
    obs = app.observe(False)
    obs.page = True
    app.observe = lambda vision, pid=None: obs
    sess, brain, logs = live_session(tmp_path, [[COMPLETE]], app)
    sess.submit_text("start the test")
    run_until_idle(sess)
    assert f"On {HB}, clicking “Click anywhere to start.” works" in brain.calls[0]["stable"]
    assert sess.skills.task is None


# ---------------------------------------------------------------- C. lifecycle


def test_seen_again_is_confirmed_not_duplicated_and_a_contradiction_retires(tmp_path):
    clock = Clock()
    store = LessonStore(tmp_path, clock)
    store.learn(reaction_run())
    first = len(store.all())
    clock.now += 60
    again = store.learn(reaction_run(run="r2"))
    assert len(store.all()) == first and not again.added and len(again.confirmed) == first
    lesson = next(l for l in store.all() if l.fact["target"] == "Click anywhere to start.")
    assert lesson.confirmed == 1 and [e["run"] for e in lesson.evidence] == ["r1", "r2"]
    # now the same element changes nothing, twice: the "works" lesson is retired; a stuck run adds no guess of its own
    clock.now += 60
    dead = reaction_run(run="r3", success=False, evidence="",
                        steps=[step(1, target="Click anywhere to start.", changed=False),
                               step(2, target="Click anywhere to start.", changed=False)])
    out = store.learn(dead)
    assert lesson.text in [l.text for l in out.retired]
    retired = next(l for l in store.all() if l.id == lesson.id)
    assert retired.status == RETIRED and "contradicted in run r3" in retired.retired_why
    assert not out.added


def test_lessons_shown_in_a_verified_success_gain_weight_and_failed_only_ones_retire(tmp_path):
    clock = Clock()
    store = LessonStore(tmp_path, clock)
    store.add("Notes", ["In Notes, cmd+n makes a note", "In Notes, the pencil icon is New Note"])
    a, b = store.all()
    store.learn(RunFacts(run="ok", app="Notes", goal="x", success=True, shown=[a.id]))
    for n in range(3):
        store.learn(RunFacts(run=f"bad{n}", app="Notes", goal="x", success=False, shown=[b.id]))
    a, b = store.all()
    assert (a.confirmed, a.last_used) == (1, clock.now) and a.status == "active"
    assert b.status == RETIRED and "3 failed runs" in b.retired_why


def test_near_duplicates_merge_by_word_overlap_and_the_model_breaks_ties(tmp_path):
    store = LessonStore(tmp_path, Clock())
    store.add("Google Chrome", ["On humanbenchmark.com, “Click anywhere to start.” starts the reaction test"],
              site=HB)
    asked = []

    def same(x, y):
        asked.append((x, y))
        return True

    out = store.learn(reaction_run(steps=reaction_run().steps[:2], evidence=""), same=same)
    assert not out.added and len(out.confirmed) == 1 and asked  # 0.25-0.6 overlap: asked, said the same


def test_stale_lessons_retire_but_stay_in_the_file(tmp_path):
    clock = Clock()
    store = LessonStore(tmp_path, clock)
    store.add("Notes", ["In Notes, cmd+n makes a note"])
    clock.now += 91 * 86400
    assert store.for_prompt("Notes") == []
    store.learn(RunFacts(run="later", app="Notes", goal="x", success=True, steps=[
        Step(1, "Notes", "", "click", "New", changed=False), Step(2, "Notes", "", "click", "New", changed=False)]))
    old = next(l for l in store.all() if "cmd+n" in l.text)
    assert old.status == RETIRED and "90 days" in old.retired_why


def test_the_old_file_loads_flagged_unverified_and_generic_ones_stay_out_of_prompts(tmp_path):
    (tmp_path / "lessons.json").write_text(json.dumps([
        {"app": "*", "text": "Confirm success with the app's own status text.", "success": True, "ts": 1.0},
        {"app": "Google Chrome", "text": "Type 'weather LA' into the address bar after cmd+t", "success": False,
         "ts": 2.0},
        {"app": "Notes", "text": "In Notes, cmd+n makes a note", "success": True, "ts": 3.0}]))
    store = LessonStore(tmp_path, Clock(10.0))
    loaded = store.all()
    assert [l.status for l in loaded] == [UNVERIFIED, RETIRED, UNVERIFIED]
    assert all(l.source == "legacy" for l in loaded)
    assert store.for_prompt("Notes") == [loaded[2]]  # specific (a key combination)
    assert store.for_prompt("Google Chrome") == []  # generic, or from a failed run
    store.add("Notes", ["In Notes, the pencil icon is New Note"])  # saving writes the new format, keeps the old ones
    data = json.loads((tmp_path / "lessons.json").read_text())
    assert data["version"] == 3 and len(data["lessons"]) == 4


# ---------------------------------------------------------------- the app it is filed under


def test_wingmans_own_window_is_never_the_app_lessons_are_filed_under(tmp_path):
    """Root cause of the "python3" lessons: the request was typed in Wingman's own panel, the first passes read it
    (the frontmost app, process python3), and the routine that did the work in Notes was never counted."""
    app = FakeApp(name="Notes")
    sess, brain, logs = live_session(tmp_path, [], app)
    driver = sess.skills
    sess.target_pid = os.getpid()
    driver.set_target("python3", "python3")
    driver.context("python3", Observation("python3", [], pid=os.getpid()))
    driver.context("python3", Observation("python3", [], pid=os.getpid()))
    assert driver.task.app == ""
    sess.target_pid = app.pid
    driver.set_target("Notes: Notes – 13 notes", "Notes")
    assert driver.task.app == "Notes"


def test_a_finished_task_files_lessons_under_the_app_and_site_and_says_what_it_learned(tmp_path):
    app = FakeApp(name="Notes")
    app.add("AXButton", "Share", handler=lambda a, act: None)
    app.add("AXButton", "New Note", handler=lambda a, act: a.add("AXStaticText", "Note added"))

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            return '{"complete": true, "evidence": "the list says \\"Note added\\"", "missing": ""}'
        return '{"lessons": []}'  # the model keeps none: the templates stand

    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}],
                                                [{"action": "click", "element": 1}],
                                                [{"action": "click", "element": 2}], [COMPLETE]], app,
                                     deliberate=FakeModel(judge))
    sess.submit_text("make a new note")
    run_until_idle(sess)
    texts = [l.text for l in LessonStore(tmp_path).all()]
    assert "In Notes, clicking “Share” changes nothing" in texts
    assert "In Notes, “Note added” is shown once it is done" in texts
    assert sess.skills.last_learned and sess.skills.last_learned[0].startswith("+ In Notes")
    assert "📝 learned for Notes:" in logs


# ---------------------------------------------------------------- D. seeing them


def test_wingman_memory_prints_lessons_by_app_and_site_and_forgets_one(tmp_path, capsys):
    from wingman.cli import main

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    assert main(["memory", "--config", str(config)]) == 0
    assert "no lessons yet" in capsys.readouterr().out
    store = LessonStore(tmp_path)
    store.learn(reaction_run())
    store.add("*", ["Verify success by reading the page"], success=False)
    store.tell("Google Chrome", HB, "On humanbenchmark.com, wait for green before clicking", "no, wait for green")
    assert main(["memory", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"Google Chrome\n  {HB}\n")
    assert "told by you, used never  On humanbenchmark.com, wait for green before clicking" in out
    assert "confirmed 0×, used never  On humanbenchmark.com, clicking “Click anywhere to start.” works" in out
    assert "Verify success" not in out and "1 more" in out and f"stored in {tmp_path / 'lessons.json'}" in out
    assert main(["memory", "--all", "--config", str(config)]) == 0
    assert "Verify success by reading the page [unverified, not shown to the model]" in capsys.readouterr().out
    lid = store.all()[0].id
    assert main(["memory", "forget", lid[:5], "--config", str(config)]) == 0
    assert lid not in [l.id for l in store.all()]
    assert main(["memory", "forget", "nope", "--config", str(config)]) == 1
    assert main(["memory", "forget", "--config", str(config)]) == 2


def test_the_summary_function_for_the_ui(tmp_path):
    LessonStore(tmp_path).learn(reaction_run())
    groups = summary(tmp_path)
    assert [g["app"] for g in groups] == ["Google Chrome"] and groups[0]["sites"][0]["site"] == HB
    first = groups[0]["sites"][0]["lessons"][0]
    assert {"id", "text", "confirmed", "last_used", "told", "status"} <= set(first)
    assert "stored in" in format_summary(groups, tmp_path / "lessons.json")


# ---------------------------------------------------------------- told by you


def test_explicit_forms():
    assert explicit_lesson("remember that the login is at the bottom") == "The login is at the bottom."
    assert explicit_lesson("Next time, set the AI level first") == "Set the AI level first."
    assert explicit_lesson("from now on use the search box") == "Use the search box."
    assert explicit_lesson("ok now open Notes") == ""


def test_told_lessons_rank_first_are_never_retired_by_runs_and_a_later_one_replaces_them(tmp_path):
    clock = Clock()
    store = LessonStore(tmp_path, clock)
    store.learn(reaction_run())
    told, _ = store.tell("Google Chrome", HB, "On humanbenchmark.com, wait for green before clicking", "wait")
    assert told.source == TOLD and store.for_prompt("Google Chrome", HB)[0].id == told.id
    for n in range(4):  # shown in failed runs and not used for months: still there
        clock.now += 40 * 86400
        store.learn(RunFacts(run=f"bad{n}", app="Google Chrome", goal="x", success=False, shown=[told.id]))
    assert next(l for l in store.all() if l.id == told.id).status == "active"
    newer, replaced = store.tell("Google Chrome", HB, "On humanbenchmark.com, click the moment it turns green",
                                 "no, click right away", same_point=lambda a, b: True)
    assert [l.id for l in replaced] == [told.id]
    assert next(l for l in store.all() if l.id == told.id).status == RETIRED


def test_a_correction_while_it_works_becomes_a_lesson_and_a_redirect_does_not(tmp_path):
    app = FakeApp(name="Notes")
    app.add("AXButton", "Share")
    app.add("AXButton", "New Note")

    def deliberate(system, text):
        if system == author.TOLD_SYSTEM:
            said = text.rsplit("THE USER SAID: ", 1)[1]
            if said.startswith("no,"):
                return '{"teaches": true, "lesson": "In Notes, New Note is the button for a new note, not Share"}'
            return '{"teaches": false}'
        if system == author.VERIFY_SYSTEM:
            return '{"complete": true, "evidence": "a note", "missing": ""}'
        return '{"lessons": []}'

    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}],
                                                [{"action": "click", "element": 2}], [COMPLETE]], app,
                                     deliberate=FakeModel(deliberate))
    sess.submit_text("make a new note")
    sess.tick(0)
    sess.submit_text("no, not Share, the other one")
    sess.tick(0)
    sess.submit_text("and call it groceries")
    run_until_idle(sess)
    for t in __import__("threading").enumerate():
        if t.name == "wingman-noted":
            t.join(2)
    told = [l for l in LessonStore(tmp_path).all() if l.told]
    assert [l.text for l in told] == ["In Notes, New Note is the button for a new note, not Share"], "\n".join(logs)
    assert told[0].evidence[0]["said"] == "no, not Share, the other one"
    assert any("Share" in e for e in told[0].evidence[0]["events"])  # what it had just done
    assert "📝 Noted for Notes: In Notes, New Note is the button for a new note, not Share" in logs
    assert sess.skills.last_noted.startswith("Noted for Notes:")


def test_remember_with_no_task_running_is_saved_and_starts_no_task(tmp_path):
    app = FakeApp(name="Google Chrome")
    sess, brain, logs = live_session(tmp_path, [], app)
    sess.submit_text("remember that the login button is at the bottom")
    run_until_idle(sess)
    told = [l for l in LessonStore(tmp_path).all() if l.told]
    # it names no app: a note for every app, never for whatever happened to be in front
    assert [(l.app, l.text) for l in told] == [("*", "The login button is at the bottom.")]
    assert brain.calls == [] and not sess.task_active
    assert "📝 Noted for every app: The login button is at the bottom." in logs
    assert sess.skills.notes_only == 1


def test_a_note_is_filed_for_the_app_or_site_it_names_never_the_process_in_front(tmp_path):
    app = FakeApp(name="UserNotificationCenter")  # a system process happened to be in front
    sess, _, logs = live_session(tmp_path, [], app)
    sess.apps = lambda: ["TextEdit", "Calculator"]
    sess.submit_text("Remember this: whenever you write a note in TextEdit, end it with a last line that says: "
                     "written by Wingman")
    sess.submit_text("remember that on example.com the login button is at the bottom")
    run_until_idle(sess)
    told = [(l.app, l.site, l.text) for l in LessonStore(tmp_path).all() if l.told]
    assert ("TextEdit", "", "Whenever you write a note in TextEdit, end it with a last line that says: written by "
            "Wingman.") in told
    assert ("*", "example.com", "On example.com the login button is at the bottom.") in told
    assert not any(a == "UserNotificationCenter" for a, _, _ in told)
    assert any(line.startswith("📝 Noted for TextEdit: Whenever you write") for line in logs)


def test_remember_this_drops_the_this_but_keeps_a_this_that_is_the_subject():
    assert explicit_lesson("Remember this: press Return to send") == "Press Return to send."
    assert explicit_lesson("remember this button is blue") == "This button is blue."


def test_the_owners_notes_are_standing_instructions_in_the_step_prompt_and_the_result_check(tmp_path):
    from wingman.lessons import OWNER_BLOCK

    LessonStore(tmp_path).tell("TextEdit", "", "End every note with: written by Wingman.", "remember ...")
    LessonStore(tmp_path).tell("*", "", "Never sign in for me.", "remember ...")
    LessonStore(tmp_path).tell("Calculator", "", "Use the scientific mode.", "remember ...")
    app = FakeApp(name="TextEdit")
    app.add("AXTextArea", "Body")
    seen = []

    def verifier(system, text):
        seen.append(text)
        return '{"complete": true, "evidence": "shown"}'

    sess, brain, _ = live_session(tmp_path, [[{"action": "type", "text": "buy milk", "element": 1}],
                                             [{"check": "done", "complete": True}]], app,
                                  deliberate=FakeModel(verifier, "checker"))
    sess.submit_text("write a note that says buy milk")
    run_until_idle(sess)
    prompt = brain.calls[0]["stable"]
    block = prompt.split(OWNER_BLOCK)[1].split("\n\n")[0]
    assert "End every note with: written by Wingman." in block and "Never sign in for me." in block
    assert "scientific" not in prompt
    assert "LESSONS FROM EARLIER" not in prompt  # his notes are not shown again as optional lessons
    assert seen and OWNER_BLOCK in seen[-1] and "written by Wingman" in seen[-1]


# ---------------------------------------------------------------- nothing learned, nothing written


def note_run(**kw) -> RunFacts:
    """A note typed straight into TextEdit and verified: nothing failed, nothing was corrected."""
    steps = [Step(n=1, app="TextEdit", site="", kind="type", target="", text="one line of words"),
             Step(n=2, app="TextEdit", site="", kind="key", target="")]
    base = dict(run="n1", app="TextEdit", goal="write a note in TextEdit", success=True, steps=steps,
                evidence="the text area shows 'one line of words' and the menu bar shows 'TextEdit'",
                final_texts=["TextEdit", "one line of words"])
    base.update(kw)
    return RunFacts(**base)


def test_a_run_that_went_straight_through_writes_no_lesson(tmp_path):
    out = LessonStore(tmp_path, Clock()).learn(note_run())
    assert not out.added and LessonStore(tmp_path, Clock()).all() == []


def test_a_lesson_never_carries_the_typed_text_or_the_app_name_as_what_was_shown(tmp_path):
    slow = note_run(steps=[Step(n=1, app="TextEdit", site="", kind="click", target="Format", outcome="not done: x"),
                           *note_run().steps])
    out = LessonStore(tmp_path, Clock()).learn(slow, phrase=lambda r, facts: {
        i: "In TextEdit, the text area shows 'one line of words' when done" for i in range(1, len(facts) + 1)})
    assert not any("one line of words" in l.text or "“TextEdit” is shown" in l.text for l in out.added)


def test_a_stuck_run_does_not_guess_why_from_what_changed_nothing(tmp_path):
    clears = [Step(n=n, app="Calculator", site="", kind="click", target="All Clear", changed=False) for n in (1, 2)]
    out = LessonStore(tmp_path, Clock()).learn(RunFacts(run="c1", app="Calculator", goal="work out a sum",
                                                        success=False, steps=clears, outcome="FAILED: I'm stuck"))
    assert not out.added
