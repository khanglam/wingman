"""Watch how I do it (live/demonstration.py): the trigger and end phrases, the recorder (clicks, typing grouped per
field, password fields, shortcuts, scrolls, what changed), what it keeps (lessons shown by you, a macro), and the
session around it (it stops acting, carries on with the task afterwards, Esc Esc, the idle timeout, corrections)."""

from __future__ import annotations

import json

import pytest

from fakes import FakeApp, FakeModel, live_session, run_until_idle
import threading
import time

from wingman.author import GENERALIZE_SYSTEM, SHOWN_REPLY_SYSTEM, SHOWN_SYSTEM
from wingman.control import Control
from wingman.executor import KEYCODES, MODIFIER_FLAGS
from wingman.lessons import SHOWN, TOLD, LessonStore, RunFacts, format_summary, summary
from wingman.live import demonstration as demo
from wingman.live.demonstration import (Recorder, Shown, anchors, ends, lines, macro_steps, starts, template_lesson,
                                        understood)
from wingman.live.protocol import LiveContext
from wingman.live.timeline import Timeline
from wingman.perception import Element, Observation
from wingman.skills import SkillStore

CMD, SHIFT = MODIFIER_FLAGS["Command"], MODIFIER_FLAGS["Shift"]
CHROME = 42
SECRET = "hunter2-secret"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def el(role, label, value="", x=0, y=0, w=100, h=20, secure=False):
    return Element(0, role, label, value, x, y, w, h, secure=secure)


class FakeProbe:
    """The desktop as the recorder reads it: per pid, a window (an Observation) and its title; the focused element."""

    def __init__(self):
        self.screens: dict[int, Observation] = {}
        self.titles: dict[int, str] = {}
        self.front = CHROME
        self.focus: tuple = (None, None)
        self.reads = 0
        self.gate: threading.Event | None = None  # set: a focus read waits for it (an app slow to answer)

    def window(self, pid, app, title, elements, page=True):
        for i, e in enumerate(elements, start=1):
            e.id = i
        self.screens[pid] = Observation(app, elements, pid=pid, page=page)
        self.titles[pid] = title

    def element_at(self, x, y):
        if self.gate is not None:
            self.gate.wait(2)
        obs = self.screens.get(self.front)
        hit = obs.element_at(x, y) if obs is not None else None
        return hit, self.front

    def focused(self):
        if self.gate is not None:
            self.gate.wait(2)
        return self.focus

    def where(self, pid, near=None):
        obs = self.screens[pid]
        address = next((e.value for e in obs.elements if e.label == "Address and search bar"), "")
        return obs.app, self.titles.get(pid, ""), f"https://{address}?session=SECRETTOKEN#top" if address else ""

    def read(self, pid):
        self.reads += 1
        return self.screens[pid]

    def title(self, pid):
        return self.titles.get(pid, "")


ADDRESS = lambda value: el("AXTextField", "Address and search bar", value, 0, 0, 600, 30)  # noqa: E731


def chrome(probe, url="example.com/start", extra=()):
    probe.window(CHROME, "Google Chrome", "Start page", [
        ADDRESS(url), el("AXButton", "Sign in", x=0, y=100), el("AXTextField", "Email", x=0, y=200),
        el("AXTextField", "Password", "•••", x=0, y=300, secure=True), el("AXButton", "Next", x=0, y=400),
        el("AXButton", "Next", x=200, y=400), *extra])


def key(code_name, chars="", flags=0):
    return {"kind": "key", "keycode": KEYCODES[code_name], "chars": chars, "flags": flags}


def typed(text):
    return [{"kind": "key", "keycode": KEYCODES.get(c.lower(), 0), "chars": c,
             "flags": SHIFT if c.isupper() else 0} for c in text]


def click(x, y, clicks=1, right=False):
    return {"kind": "click", "x": x, "y": y, "clicks": clicks, "right": right}


def recorder(probe=None, clock=None, own=frozenset()):
    probe = probe or FakeProbe()
    if CHROME not in probe.screens:
        chrome(probe)
    clock = clock or Clock()
    rec = Recorder(probe, clock, own)
    rec.look(CHROME)
    return rec, probe, clock


def feed(rec, *events):
    for e in events:
        rec.feed(e)
    rec.pump()


# ---------------------------------------------------------------------------------------------- phrases


@pytest.mark.parametrize("text", ["watch me", "Watch me.", "let me show you", "Let me show you how.",
                                  "okay, let me show you how to do it", "watch how I do it", "No, watch me!",
                                  "I'll show you", "wait, let me show you", "please watch what I do"])
def test_start_phrases(text):
    assert starts(text)


@pytest.mark.parametrize("text", ["watch me play this game and tell me who wins", "show me the weather",
                                  "let me know when it finishes", "watch the download", "open youtube", "done"])
def test_requests_that_only_mention_watching_or_showing_do_not_start_it(text):
    assert not starts(text)


@pytest.mark.parametrize("text", ["done", "Done.", "I'm done", "that's it", "That’s all.", "your turn",
                                  "ok, your turn", "now you try", "stop watching", "resume", "continue", "all done"])
def test_end_phrases(text):
    assert ends(text)


@pytest.mark.parametrize("text", ["click done", "now click the green box", "is it done?", "stop"])
def test_narration_is_not_an_end(text):
    assert not ends(text)


# ---------------------------------------------------------------------------------------------- the recorder


def test_a_click_is_recorded_with_app_window_page_element_and_which_twin():
    rec, probe, _ = recorder()
    feed(rec, click(250, 410))
    [step] = rec.finish()
    assert (step.kind, step.app, step.window, step.site, step.url) == (
        "click", "Google Chrome", "start page", "example.com", "example.com/start")
    assert (step.role, step.label) == ("AXButton", "Next")
    assert step.target == {"role": "AXButton", "label": "Next", "index": 1}  # the second of two "Next" buttons
    assert step.phrase() == "clicked Button 'Next'"


def test_typing_is_one_step_per_field_with_backspace_applied():
    rec, probe, _ = recorder()
    email = probe.screens[CHROME].elements[2]
    probe.focus = (email, CHROME)
    feed(rec, click(10, 205), *typed("ann@x.comm"), key("delete"), key("tab", "\t"))
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, *typed("news.org"), key("return", "\r"))
    steps = rec.finish()
    assert [s.phrase() for s in steps] == ["clicked TextField 'Email'", "typed an email address into TextField 'Email'",
                                           "pressed 'Tab'", "typed 'news.org' into TextField 'Address and search bar'",
                                           "pressed 'Return'"]
    assert steps[1].target == {"role": "AXTextField", "label": "Email", "index": 0}


def test_text_typed_into_a_password_field_is_never_kept():
    rec, probe, _ = recorder()
    password = probe.screens[CHROME].elements[3]
    probe.focus = (password, CHROME)
    feed(rec, click(10, 305), *typed(SECRET), key("delete"), *typed("x"))
    steps = rec.finish()
    assert [s.phrase() for s in steps] == ["clicked the password field", "typed into a password field"]
    assert steps[1].secure and steps[1].text == ""
    assert SECRET not in json.dumps([s.record() for s in steps]) and SECRET not in "\n".join(lines(steps))
    assert not any(SECRET[:4] in str(v) for v in vars(rec).values() if not isinstance(v, (list, dict)))


def test_typing_after_a_click_on_a_password_field_counts_as_secret_when_the_focus_cannot_be_read():
    rec, probe, _ = recorder()
    probe.focus = (None, CHROME)
    feed(rec, click(10, 305), *typed(SECRET))
    assert [s.phrase() for s in rec.finish()] == ["clicked the password field", "typed into a password field"]


def test_shortcuts_and_special_keys_are_keys_while_shifted_letters_are_typing():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, key("l", "l", CMD), *typed("Hi"), key("tab", "\t", SHIFT), key("t", "T", CMD | SHIFT), key("escape"))
    assert [(s.kind, s.text or s.typed) for s in rec.finish()] == [
        ("key", "cmd+l"), ("type", "a search"), ("key", "shift+tab"), ("key", "cmd+shift+t"), ("key", "escape")]


def test_scrolls_close_together_are_one_step_and_a_pause_starts_another():
    rec, probe, clock = recorder()
    feed(rec, {"kind": "scroll", "x": 10, "y": 10, "dy": -3}, {"kind": "scroll", "x": 10, "y": 10, "dy": -2})
    clock.now += 0.5
    feed(rec, {"kind": "scroll", "x": 10, "y": 10, "dy": -1})
    clock.now += 3
    feed(rec, {"kind": "scroll", "x": 10, "y": 10, "dy": 4})
    assert [(s.kind, s.dy) for s in rec.finish()] == [("scroll", -6), ("scroll", 4)]


def test_a_double_click_is_one_step():
    rec, _, _ = recorder()
    feed(rec, click(10, 105), click(11, 106, clicks=2), click(10, 110, right=True))
    assert [s.kind for s in rec.finish()] == ["double_click", "right_click"]


def test_wingmans_own_windows_are_not_recorded():
    rec, probe, _ = recorder(own={CHROME})
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, click(10, 105), *typed("done"), key("return", "\r"))
    assert rec.finish() == []


def test_what_a_step_changed_is_read_once_you_pause():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, key("l", "l", CMD), *typed("humanbenchmark.com/tests/reactiontime"), key("return", "\r"))
    reads = probe.reads
    chrome(probe, "humanbenchmark.com/tests/reactiontime", [el("AXStaticText", "Reaction Time Test", x=0, y=500),
                                                           el("AXButton", "Click to start", x=0, y=550)])
    rec.pump()
    assert probe.reads == reads  # you have not paused yet
    clock.now += demo.SETTLE_S
    rec.pump()
    steps = rec.finish()
    assert steps[-1].changed == ("now at humanbenchmark.com/tests/reactiontime; shows 'Reaction Time Test', "
                                 "'Click to start'")
    assert steps[-1].reached == "humanbenchmark.com/tests/reactiontime"
    assert lines(steps) == [
        "1. pressed 'cmd+L' in Google Chrome (example.com)",
        "2. typed 'humanbenchmark.com/tests/reactiontime' into TextField 'Address and search bar'",
        "3. pressed 'Return' -> after steps 1-3: now at humanbenchmark.com/tests/reactiontime; shows 'Reaction Time "
        "Test', 'Click to start'"]


def test_each_event_is_read_as_it_arrives_so_a_closed_menu_or_a_field_left_right_after_still_counts():
    rec, probe, _ = recorder()
    rec.start()
    chrome(probe, extra=[el("AXMenuItem", "Insert Row Below", x=300, y=600)])
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    rec.feed(click(310, 605))
    for e in typed("ann"):
        rec.feed(e)
    assert rec.drain()
    chrome(probe)  # the menu closed on the click, and you moved on to the address bar
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    steps = rec.finish()
    assert [s.phrase() for s in steps] == ["clicked MenuItem 'Insert Row Below'", "typed a word into TextField 'Email'"]
    assert rec._inbox is None and not rec._reader.is_alive()


def test_a_run_of_scroll_events_is_read_once():
    rec, probe, _ = recorder()
    calls = []
    probe.element_at = lambda x, y: calls.append((x, y)) or (None, CHROME)
    feed(rec, *[{"kind": "scroll", "x": 10, "y": 10, "dy": -1} for _ in range(20)])
    assert len(calls) == 1 and [s.dy for s in rec.finish()] == [-20]


def test_the_buffers_are_bounded(monkeypatch):
    monkeypatch.setattr(demo, "MAX_STEPS", 3)
    rec, probe, _ = recorder()
    feed(rec, *[click(10, 105 + i * 100 % 400) for i in range(5)])
    assert len(rec.finish()) == 3 and rec.dropped == 2
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    rec2, _, _ = recorder(probe)
    feed(rec2, *typed("a" * (demo.TYPED_CAP + 50)))
    assert len(rec2._literal) == demo.TYPED_CAP
    monkeypatch.setattr(demo, "RAW_CAP", 2)
    rec3, _, _ = recorder(probe)
    for e in [click(10, 105)] * 4:
        rec3.feed(e)
    assert rec3.overflow == 2 and len(rec3.raw) == 2


def test_said_while_showing_is_kept_in_order_but_is_not_a_step():
    rec, _, _ = recorder()
    feed(rec, click(10, 105))
    rec.said("now the next button")
    feed(rec, click(10, 405))
    steps = rec.finish()
    assert [s.kind for s in steps] == ["click", "said", "click"]
    assert lines(steps) == ["1. clicked Button 'Sign in' in Google Chrome (example.com)",
                            "2. clicked Button 'Next' -> after steps 1-2: nothing visible changed"]


# ---------------------------------------------------------------------------------------------- the input watcher


def test_control_hands_on_your_input_only_while_watching_and_never_wingmans_own_panel():
    c = Control(takeover_pauses=False)
    got = []
    c.observed_key(KEYCODES["a"], "a", 0, False)  # not watching: nothing to hand to
    c.observe = got.append
    c.observed_key(KEYCODES["a"], "a", 0, False)
    c.observed_key(KEYCODES["b"], "b", 0, True)  # Wingman's own input
    c.observed_pointer({"kind": "click", "right": False, "clicks": 1}, (5.0, 6.0), False)
    c.ui_owns = lambda pos=None: True  # the panel: typing "done" there, clicking its Resume
    c.observed_key(KEYCODES["d"], "d", 0, False)
    c.observed_pointer({"kind": "scroll", "dy": 1}, (5.0, 6.0), False)
    assert got == [{"kind": "key", "keycode": KEYCODES["a"], "chars": "a", "flags": 0},
                   {"kind": "click", "right": False, "clicks": 1, "x": 5.0, "y": 6.0}]


# ---------------------------------------------------------------------------------------------- what it keeps


def navigation():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, key("l", "l", CMD), *typed("humanbenchmark.com/tests/reactiontime"), key("return", "\r"))
    chrome(probe, "humanbenchmark.com/tests/reactiontime")
    clock.now += 1
    rec.pump()
    return rec.finish()


def test_the_models_lessons_are_kept_only_when_they_name_what_was_recorded():
    steps = navigation()
    reply = {"readback": "You pressed ⌘L, typed 'humanbenchmark.com/tests/reactiontime' and pressed Return.",
             "lessons": ["In Google Chrome, open 'humanbenchmark.com/tests/reactiontime' by typing it after 'cmd+L'",
                         "In Google Chrome, always make sure the page loaded",
                         "In Google Chrome, be careful and look around first"],
             "task": "open the reaction time test"}
    u = understood(reply, steps, "Google Chrome", "example.com")
    assert u.lessons == [reply["lessons"][0]] and u.readback == reply["readback"]
    assert [why for _, why in u.rejected] == ["advice the engine already enforces ('make sure')",
                                              "names nothing observed in the run"]
    assert "humanbenchmark.com" in anchors(steps, "example.com") and "⌘l" in anchors(steps, "example.com")


def test_with_no_usable_wording_the_steps_own_words_stand_in():
    steps = navigation()
    u = understood({"readback": "Thanks, got it!", "lessons": ["In Google Chrome, do it faster"]}, steps,
                   "Google Chrome", "example.com")
    assert u.readback == ("You pressed ⌘L, typed 'humanbenchmark.com/tests/reactiontime' into 'Address and search "
                          "bar' and pressed Return. I'll do it that way next time.")
    assert u.lessons == [template_lesson(steps, "Google Chrome", "example.com")]
    assert u.lessons[0].startswith("On example.com, as the user showed: press 'cmd+L', then type 'humanbenchmark")
    assert understood({}, steps, "Google Chrome", "example.com").lessons == u.lessons


def test_a_long_demonstration_still_fits_in_one_lesson():
    steps = [Shown("click", app="Notes", role="AXButton", label=f"Button number {i}") for i in range(30)]
    text = template_lesson(steps, "Notes", "")
    assert text.startswith("In Notes, as the user showed: click 'Button number 0', then") and len(text) <= 220


def test_clean_steps_become_macro_steps_in_the_skills_format():
    steps = navigation()
    todo, params, why = macro_steps(steps)
    assert why == "" and params == {} and todo == [
        {"action": {"kind": "key", "keys": "cmd+l"}, "target": None},
        {"action": {"kind": "type", "text": "humanbenchmark.com/tests/reactiontime"},
         "target": {"role": "AXTextField", "label": "Address and search bar", "index": 0}},
        {"action": {"kind": "key", "keys": "return"}, "target": None}]


@pytest.mark.parametrize("change,why", [
    (lambda s: setattr(s[1], "secure", True), "it typed into a password field"),
    (lambda s: setattr(s[1], "target", None), "which has no name to find it by again"),
    (lambda s: setattr(s[2], "pid", 99), "it went through more than one app"),
    (lambda s: s.__delitem__(slice(1, 3)), "1 steps"),
])
def test_steps_that_would_not_replay_make_no_macro(change, why):
    steps = navigation()
    change(steps)
    todo, _, said = macro_steps(steps)
    assert todo == [] and why in said


def test_a_lesson_shown_by_you_ranks_with_told_is_never_retired_by_runs_and_shows_as_shown(tmp_path):
    store = LessonStore(tmp_path)
    store.learn(RunFacts(run="r", app="Google Chrome", goal="x", success=True, site="example.com"))
    shown, _ = store.tell("Google Chrome", "example.com", "On example.com, press 'cmd+L' and type the address",
                          "shown: 3 steps", source=SHOWN)
    assert shown.source == SHOWN and shown.told
    assert store.for_prompt("Google Chrome", "example.com", off_machine=False)[0].id == shown.id
    store.touch(retire={shown.id: "a checkpoint said so"})
    for n in range(4):
        store.learn(RunFacts(run=f"bad{n}", app="Google Chrome", goal="x", success=False, shown=[shown.id]))
    assert next(l for l in store.all() if l.id == shown.id).status == "active"
    assert "shown by you" in format_summary(summary(tmp_path), tmp_path / "lessons.json")
    told, replaced = store.tell("Google Chrome", "example.com", "On example.com, press 'cmd+L' and type the URL",
                                "no, type the URL")
    assert told.source == TOLD and [l.id for l in replaced] == [shown.id]


def test_the_steps_shown_are_in_the_stable_part_of_the_step_prompt():
    ctx = LiveContext(requests=["open the reaction test"], shown="1. pressed 'cmd+L'")
    assert "THE USER JUST SHOWED YOU HOW, while you watched (do it their way):\n1. pressed 'cmd+L'" in ctx.stable_text()


def test_the_timeline_says_watching_you_and_the_marker_follows_your_cursor_with_no_stop():
    tl = Timeline(clock=lambda: 10.0)
    tl.event({"event": "task_start", "request": "watch me"})
    tl.status("observing", "")
    tl.event({"event": "demonstration", "stage": "start"})
    assert tl.header() == ("observing", "Watching you")
    m = tl.marker()
    assert (m.kind, m.label, m.point, m.stop) == ("observing", "Watching you", None, False)
    assert tl.card.rows[-1].text == "Watching you"
    tl.event({"event": "demonstration", "stage": "end", "steps": [{"kind": "click"}, {"kind": "said"}]})
    assert tl.card.rows[-1].text == "Watched you: 1 step"


# ---------------------------------------------------------------------------------------------- in the session


def reply_for(lessons=None, readback=None):
    def replies(system, text):
        if system == SHOWN_SYSTEM:
            said = ("You pressed ⌘L, typed 'humanbenchmark.com/tests/reactiontime' and pressed Return. I'll go "
                    "there directly next time.")
            return json.dumps({"readback": readback or said,
                               "lessons": lessons if lessons is not None else [
                                   "In Google Chrome, go to 'humanbenchmark.com/tests/reactiontime' by pressing "
                                   "'cmd+L', typing it and pressing 'Return'"],
                               "task": "open the reaction time test"})
        if system == GENERALIZE_SYSTEM:
            return json.dumps({"reusable": True, "name": "open_reaction_test", "description": "Open the reaction "
                               "time test", "params": {}})
        if system == SHOWN_REPLY_SYSTEM:
            about = "search box" in text
            return json.dumps({"about_it": about, "lesson": "In Google Chrome, use the search box instead"}
                              if about else {"about_it": False})
        return "no"
    return replies


def watched(tmp_path, passes=(), deliberate=None, **settings):
    app = FakeApp(name="Google Chrome", pid=CHROME)
    app.add("AXButton", "Search")
    sess, brain, logs = live_session(tmp_path, list(passes), app, deliberate=deliberate or FakeModel(reply_for()),
                                     **settings)
    probe = FakeProbe()
    chrome(probe, "", [el("AXStaticText", "New Tab", x=0, y=600)])
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    sess.demo.probe = probe
    statuses, events = [], []
    sess.on_status = lambda state, detail: statuses.append(state)
    sess.on_event = events.append
    return sess, brain, logs, probe, statuses, events


def show_navigation(sess, probe):
    for e in [key("l", "l", CMD), *typed("humanbenchmark.com/tests/reactiontime"), key("return", "\r")]:
        sess.control.observe(e)
        assert sess.demo.recorder.drain()  # the reader keeps up with you, as it does with a person's typing
    sess.tick(0)
    chrome(probe, "humanbenchmark.com/tests/reactiontime", [el("AXStaticText", "Reaction Time Test", x=0, y=500)])
    sess.clock.sleep(1.0)
    sess.tick(0)


def test_with_no_task_it_watches_says_what_it_understood_and_keeps_lessons_and_a_macro(tmp_path):
    sess, brain, logs, probe, statuses, events = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    assert sess.demo.active and sess.control.observe is not None and not sess.task_active
    assert statuses[-1] == "observing"
    assert "👀 Watching you. Do it your way; say or type “done” when you're finished." in logs
    assert [e["request"] for e in events if e.get("event") == "task_start"] == ["watch me"]  # its own card and folder
    show_navigation(sess, probe)
    sess.submit_text("first the address bar")  # narration: not a task
    sess.tick(0)
    assert sess.demo.active and not sess.task_active and brain.calls == []
    sess.submit_text("done")
    run_until_idle(sess)
    assert not sess.demo.active and sess.control.observe is None and brain.calls == []
    assert "💬 You pressed ⌘L, typed 'humanbenchmark.com/tests/reactiontime' and pressed Return. I'll go there " \
           "directly next time." in logs
    [lesson] = [l for l in LessonStore(tmp_path).all()]
    assert lesson.source == SHOWN and (lesson.app, lesson.site) == ("Google Chrome", "")
    assert lesson.evidence[0]["events"][0] == "1. pressed 'cmd+L' in Google Chrome"
    [skill] = SkillStore(tmp_path).all()
    assert (skill.kind, skill.request, [s["action"]["kind"] for s in skill.steps]) == (
        "macro", "open the reaction time test", ["key", "type", "key"])
    assert skill.site == ""  # shown on a page with no address yet: anywhere in Chrome
    assert skill.local
    end = next(e for e in events if e.get("event") == "demonstration" and e["stage"] == "end")
    assert [s["kind"] for s in end["steps"]] == ["key", "type", "key", "said"]
    assert any(e.get("event") == "task_end" and e["success"] for e in events)
    run = (sess.run_dir / "run.jsonl").read_text()
    assert '"stage": "end"' in run and "humanbenchmark.com/tests/reactiontime" in run


def test_mid_task_it_stops_acting_while_it_watches_and_carries_on_with_your_steps_in_its_prompt(tmp_path):
    sess, brain, logs, probe, statuses, _ = watched(tmp_path, passes=[
        [{"action": "click", "element": 1}], [{"action": "wait", "seconds": 1}],
        [{"action": "done", "summary": "the reaction test is open"}]])
    sess.skills.verifier = None
    sess.submit_text("open the reaction time test")
    sess.tick(0)
    calls = len(brain.calls)
    sess.submit_text("let me show you")
    sess.tick(0)
    for _ in range(5):
        sess.tick(0)
    assert sess.demo.active and sess.task_active and len(brain.calls) == calls  # no model passes while it watches
    show_navigation(sess, probe)
    sess.resume()  # the panel's Resume
    sess.tick(0)
    assert not sess.demo.active and sess.skills.task.unclean == "you showed it how midway"
    run_until_idle(sess)
    prompt = brain.calls[calls]["prompt"]
    assert "THE USER JUST SHOWED YOU HOW" in prompt and "2. typed 'humanbenchmark.com/tests/reactiontime' into " \
        "TextField 'Address and search bar'" in prompt and "Rule: In Google Chrome, go to" in prompt
    assert any(line.startswith("▶️  resuming") for line in logs)


def test_esc_esc_while_watching_ends_it_and_keeps_what_was_shown(tmp_path):
    sess, brain, logs, probe, statuses, events = watched(tmp_path)
    sess.submit_text("watch how I do it")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.control.killed.set()
    run_until_idle(sess)
    assert not sess.demo.active and sess.control.observe is None
    assert any(line.startswith("👀 Stopped watching (you pressed Esc twice): 3 steps") for line in logs)
    assert any(line.startswith("💬 You pressed ⌘L") for line in logs) and len(LessonStore(tmp_path).all()) == 1
    assert [e["success"] for e in events if e.get("event") == "task_end"] == [True]


def test_the_stop_button_while_watching_throws_it_away(tmp_path):
    sess, brain, logs, probe, statuses, events = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.stop_task()
    sess.tick(0)
    assert not sess.demo.active and "👀 Stopped watching (you pressed Stop); nothing kept." in logs
    assert LessonStore(tmp_path).all() == [] and SkillStore(tmp_path).all() == []
    assert [e["success"] for e in events if e.get("event") == "task_end"] == [False]


def test_cancel_mid_task_throws_the_demonstration_away_and_the_task_carries_on(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path, passes=[[{"action": "click", "element": 1}],
                                                               [{"action": "wait", "seconds": 1}]])
    sess.submit_text("open the reaction time test")
    sess.tick(0)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("never mind")
    sess.tick(0)
    assert not sess.demo.active and sess.task_active and sess._want_full
    assert LessonStore(tmp_path).all() == []


def test_stop_while_watching_mid_task_ends_the_task_and_keeps_nothing(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path, passes=[[{"action": "click", "element": 1}]])
    sess.submit_text("open the reaction time test")
    sess.tick(0)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("stop")
    sess.tick(0)
    assert not sess.demo.active and not sess.task_active and LessonStore(tmp_path).all() == []


def test_nothing_from_you_for_five_minutes_ends_it_and_keeps_what_was_shown(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("let me show you")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.clock.sleep(demo.IDLE_END_S)
    run_until_idle(sess)
    assert not sess.demo.active and any("nothing happened for 5 minutes" in line for line in logs)
    assert len(LessonStore(tmp_path).all()) == 1


def test_done_with_nothing_shown_keeps_nothing_and_asks_no_model(tmp_path):
    model = FakeModel(reply_for())
    sess, brain, logs, probe, _, _ = watched(tmp_path, deliberate=model)
    sess.submit_text("watch me")
    sess.tick(0)
    sess.submit_text("that's it")
    run_until_idle(sess)
    assert "👀 Stopped watching: I didn't see you do anything, so nothing is kept." in logs
    assert LessonStore(tmp_path).all() == [] and model.prompts == []


def test_with_learning_off_it_says_what_it_understood_and_keeps_nothing(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path, learn=False)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("your turn")
    run_until_idle(sess)
    assert any(line.startswith("💬 You pressed ⌘L") for line in logs)
    assert "   (nothing kept: learning is off)" in logs
    assert LessonStore(tmp_path).all() == [] and SkillStore(tmp_path).all() == []


def test_a_reply_that_corrects_it_right_after_is_kept_and_starts_no_task(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    sess.submit_text("no, use the search box instead")
    run_until_idle(sess)
    assert not sess.task_active and brain.calls == []
    told = [l for l in LessonStore(tmp_path).all() if l.source == TOLD]
    assert [l.text for l in told] == ["In Google Chrome, use the search box instead"]
    sess.submit_text("open the reaction time test")  # anything else is a request as usual
    sess.tick(0)
    assert sess.task_active


def test_a_reply_starting_like_a_correction_that_is_not_about_it_runs_as_a_request(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    sess.submit_text("Actually, open my calendar")
    sess.tick(0)
    assert sess.task_active and [l.source for l in LessonStore(tmp_path).all()] == [SHOWN]


def test_a_model_wording_that_names_nothing_recorded_is_replaced_by_the_steps_own(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path, deliberate=FakeModel(reply_for(
        lessons=["In Google Chrome, be patient"], readback="Thanks for showing me!")))
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    said = "💬 You pressed ⌘L, typed 'humanbenchmark.com/tests/reactiontime' into"
    assert any(line.startswith(said) for line in logs)
    [lesson] = LessonStore(tmp_path).all()
    assert lesson.text.startswith("In Google Chrome, as the user showed: press 'cmd+L', then type")


def test_a_key_or_label_in_single_quotes_is_a_name_not_advice_but_an_apostrophe_is_not_a_quote():
    from wingman.lessons import rejection

    assert rejection("In Notes, type the title, then press 'Escape' to save it", ["Escape"]) == ""
    assert rejection("On x.com, the user's 'Confirm' button sends it", ["Confirm"]) == ""
    assert rejection("In Notes, it doesn't stop: press escape", None).startswith("advice the engine")


def test_the_prompt_keeps_what_the_assistant_tried_apart_from_the_users_steps():
    from wingman.author import shown_prompt

    text = shown_prompt("On example.com", "log in", ["action 2: clicking “Sign in with Google” -> ok"],
                        ["1. clicked Link 'Use email instead'"], ["this way is faster"])
    assert ("WHAT THE ASSISTANT HAD TRIED BEFORE (not the user's steps):\n"
            "- action 2: clicking 'Sign in with Google'") in text
    assert "THE USER'S STEPS:\n1. clicked Link 'Use email instead'" in text and "- this way is faster" in text



# ------------------------------------------------------------------------------------------ what you type stays yours


CARD, MESSAGE, EMAIL_TYPED = "4111 1111 1111 1111", "meet me at the dock at nine", "kim@acme.io"


@pytest.mark.parametrize("text,kind", [(EMAIL_TYPED, "an email address"), (CARD, "a card number"),
                                       ("482913", "a code"), ("+1 415 555 0100", "some text"), ("12/31/2026", "a date"),
                                       ("groceries", "a word"), (MESSAGE, "some text"), ("1234", "a number")])
def test_what_was_typed_is_told_only_as_a_kind_of_thing(text, kind):
    assert demo.typed_kind(text) == kind


@pytest.mark.parametrize("text,kept", [
    ("https://www.example.com/a/b?token=SECRET#frag", "example.com/a/b"), ("news.org", "news.org"),
    ("humanbenchmark.com/tests/reactiontime/", "humanbenchmark.com/tests/reactiontime"),
    ("hello world", ""), (EMAIL_TYPED, ""), ("1234", ""), ("notes.txt", ""), ("hello.world", ""),
    ("https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWx/edit?usp=sharing", "docs.google.com/document/d/…"),
    ("dropbox.com/s/x8k2j9q0abc/report.pdf", "dropbox.com/s/…"),
    ("example.com/reset/9f8e7d6c5b4a3f2e", "example.com/reset/…"),
    ("acme.com/invite/AbC9xYz2", "acme.com/invite/…"), ("x.com/api/v1/users", "x.com/api/…"),
    ("https://shop.example.com/c/a-very-long-product-name-slug/1234", "shop.example.com/c/…")])
def test_an_address_is_kept_as_host_and_its_readable_path_only(text, kept):
    assert demo.reduce_url(text) == kept


def form(probe):
    chrome(probe, extra=[el("AXTextField", "Card number", x=0, y=700), el("AXTextArea", "Message", x=0, y=800)])
    return probe.screens[CHROME].elements


def test_typed_text_never_reaches_a_step_its_record_the_lines_or_the_wording_only_an_address_does():
    rec, probe, clock = recorder()
    els = form(probe)
    rec.look(CHROME)
    for field_, text in ((els[2], EMAIL_TYPED), (els[6], CARD), (els[7], MESSAGE)):
        probe.focus = (field_, CHROME)
        feed(rec, *typed(text), key("tab", "\t"))
    probe.focus = (els[0], CHROME)
    feed(rec, key("l", "l", CMD), *typed("https://shop.example.com/cart?coupon=SECRETCODE#x"), key("return", "\r"))
    form(probe)
    probe.screens[CHROME].elements.append(el("AXStaticText", MESSAGE, x=0, y=900))  # your message, now on the page
    probe.screens[CHROME].elements.append(el("AXStaticText", "Sent", x=0, y=950))
    clock.now += 1
    rec.pump()
    steps = rec.finish()
    said = json.dumps([s.record() for s in steps]) + "\n".join(lines(steps)) + template_lesson(steps, "Chrome", "")
    said += demo.template_readback(steps) + json.dumps(macro_steps(steps))
    for secret in (EMAIL_TYPED, "4111", MESSAGE, "dock", "SECRETCODE", "coupon", "SECRETTOKEN", "session="):
        assert secret not in said
    assert [s.phrase() for s in steps if s.kind == "type"] == [
        "typed an email address into TextField 'Email'", "typed a card number into TextField 'Card number'",
        "typed some text into TextArea 'Message'", "typed 'shop.example.com/cart' into TextField 'Address and "
                                                   "search bar'"]
    assert steps[-1].changed == "shows 'Sent'; the page showed what was typed"  # your message on the page
    assert all(s.url in ("", "example.com/start") for s in steps)
    assert rec._typed == [] and rec._literal == ""


def test_in_a_macro_what_was_typed_is_a_parameter_filled_from_the_request_where_it_names_it():
    probe = FakeProbe()
    els = form(probe)
    rec = Recorder(probe, Clock(), request=f"send the form to {EMAIL_TYPED}")
    rec.look(CHROME)
    probe.focus = (els[2], CHROME)
    feed(rec, *typed(EMAIL_TYPED), key("tab", "\t"))
    probe.focus = (els[7], CHROME)
    feed(rec, *typed(MESSAGE), key("tab", "\t"))
    todo, params, why = macro_steps(rec.finish())
    assert why == "" and params == {"email": EMAIL_TYPED, "message": ""}
    assert [s["action"].get("text") for s in todo if s["action"]["kind"] == "type"] == ["{email}", "{message}"]


def test_a_macro_needing_a_value_the_request_did_not_give_is_offered_to_the_brain_not_replayed(tmp_path):
    from wingman.skills import Skill

    store = SkillStore(tmp_path)
    target = {"role": "AXTextArea", "label": "Message", "index": 0}
    store.save(Skill(name="send_message", kind="macro", request="send the message", app="Google Chrome",
                     params={"message": ""},
                     steps=[{"action": {"kind": "type", "text": "{message}"}, "target": target}]))
    assert store.exact("send the message", "Google Chrome") is None
    assert [s.name for s in store.candidates("send the message", "Google Chrome")] == ["send_message"]


# ------------------------------------------------------------------------------------------ password fields, on time


def test_a_key_pressed_while_secure_input_is_on_passes_on_no_character():
    c = Control(takeover_pauses=False)
    got = []
    c.observe = got.append
    c.observed_key(KEYCODES["p"], "p", 0, False, secure=True)
    assert got == [{"kind": "key", "keycode": KEYCODES["p"], "chars": "", "flags": 0, "secure_input": True}]


def test_typing_under_secure_input_is_a_password_even_when_the_field_reads_as_plain():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # reads as a plain text field
    feed(rec, *[{**e, "chars": "", "secure_input": True} for e in typed(SECRET)], key("return", "\r"))
    steps = rec.finish()
    assert [s.phrase() for s in steps] == ["typed into a password field", "pressed 'Return'"]
    assert steps[0].secure and steps[0].withheld


def test_typing_read_after_a_return_that_may_have_moved_the_focus_keeps_nothing():
    """The race: you type into a password field and press Return, the page moves on, and only then is the focus read
    (an app slow to answer). The read would see the next page's plain field; it is stale, so nothing is kept."""
    rec, probe, _ = recorder()
    rec.start()
    probe.gate = threading.Event()
    probe.focus = (probe.screens[CHROME].elements[3], CHROME)
    for e in [*typed(SECRET), key("return", "\r")]:
        rec.feed(e)
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # the next page: a plain field has the focus
    probe.gate.set()
    assert rec.drain()
    steps = rec.finish()
    assert steps[0].kind == "type" and steps[0].withheld and steps[0].text == ""
    assert SECRET[:4] not in json.dumps([s.record() for s in steps]) + rec._literal


def test_a_focus_that_moved_during_typing_with_no_key_or_click_between_keeps_neither_field():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed("abc"))
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, *typed("def"))
    steps = rec.finish()
    assert [(s.kind, s.withheld) for s in steps] == [("type", True), ("type", True)]


def test_a_click_read_after_a_later_click_was_waiting_is_not_trusted():
    rec, probe, _ = recorder()
    rec.start()
    probe.gate = threading.Event()
    rec.feed(click(250, 410))
    rec.feed(click(10, 105))
    probe.gate.set()
    assert rec.drain()
    first = rec.finish()[0]
    assert (first.label, first.target) == ("", None) and "which has no name" in macro_steps(
        [first, Shown("key", text="return", pid=CHROME)])[2]


# ---------------------------------------------------------------------------------------------- steps read on time


def test_a_quick_click_on_a_new_page_is_unsettled_and_makes_no_macro():
    rec, probe, clock = recorder()
    feed(rec, click(10, 105))  # "Sign in": the page moves on
    chrome(probe, "example.com/login")  # read at the click (where), not by a pause
    feed(rec, click(250, 410))  # "Next" on the new page: it moves on again before you pause
    chrome(probe, "example.com/done")
    steps = rec.finish()
    assert steps[1].url == "example.com/login" and steps[1].site == "example.com"
    assert steps[1].unsettled and "before the page could be read again" in macro_steps(steps)[2]


def test_a_quick_click_on_the_same_page_is_settled_by_the_next_read():
    rec, probe, clock = recorder()
    feed(rec, click(10, 105), click(250, 410))  # no pause between: the second waits for a read of this page
    assert rec.steps[1].unsettled
    clock.now += 1
    rec.pump()
    steps = rec.finish()
    assert not steps[1].unsettled and steps[1].target == {"role": "AXButton", "label": "Next", "index": 1}


# ---------------------------------------------------------------------------------------------- in the session, again


def test_in_a_session_nothing_typed_reaches_the_model_the_run_folder_or_memory(tmp_path):
    model = FakeModel(reply_for(lessons=["In Google Chrome, type an email address into 'Email'"],
                                readback="You typed an email address into 'Email' and pressed 'Return'."))
    sess, brain, logs, probe, _, _ = watched(tmp_path, deliberate=model)
    sess.submit_text("watch me")
    sess.tick(0)
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    for e in [*typed(EMAIL_TYPED), key("return", "\r")]:
        sess.control.observe(e)
        assert sess.demo.recorder.drain()
    sess.submit_text("done")
    run_until_idle(sess)
    assert "💬 You typed an email address into 'Email' and pressed 'Return'." in logs
    [lesson] = LessonStore(tmp_path).all()
    assert lesson.source == SHOWN and lesson.cloud == ("In Google Chrome, as the user showed: type into 'Email', then "
                                                       "press 'Return'")
    everything = "\n".join(logs) + json.dumps(model.prompts)
    everything += "".join(p.read_text(errors="ignore") for p in tmp_path.rglob("*") if p.is_file())
    assert EMAIL_TYPED not in everything and "acme" not in everything


def test_input_that_came_too_fast_to_keep_is_said_and_no_skill_is_saved(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.demo.recorder.overflow = 3
    sess.submit_text("done")
    run_until_idle(sess)
    assert any("came too fast for me to keep, so I saved no skill" in line for line in logs)
    assert SkillStore(tmp_path).all() == [] and len(LessonStore(tmp_path).all()) == 1


def test_with_a_brain_that_hears_audio_a_short_watch_me_said_aloud_starts_it(tmp_path):
    import numpy as np

    class Ears:
        def __init__(self):
            self.heard = []

        def transcribe(self, audio):
            self.heard.append(len(audio))
            return "Watch me."

    from fakes import ScriptedBrain

    sess, brain, logs = live_session(tmp_path, [], FakeApp(name="Google Chrome", pid=CHROME))
    sess.brain = ScriptedBrain([], hears_audio=True)
    sess.ears = Ears()
    probe = FakeProbe()
    chrome(probe)
    sess.demo.probe = probe
    sess.on_speech_end(np.zeros(16000, dtype=np.float32))
    sess.tick(0)
    assert sess.demo.active and sess.ears.heard == [16000]
    sess.demo.cancel("test")
    sess.on_speech_end(np.zeros(16000 * 5, dtype=np.float32))  # a longer request: the brain hears it as it is
    sess.tick(0)
    assert sess.ears.heard == [16000] and len(sess.pending_audio) == 1



def test_a_search_typed_into_the_address_bar_is_told_only_as_a_search():
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    for text in ("best pizza near me", "notes.txt"):
        feed(rec, key("l", "l", CMD), *typed(text), key("return", "\r"))
    steps = rec.finish()
    said = json.dumps([s.record() for s in steps]) + "\n".join(lines(steps))
    assert [s.phrase() for s in steps if s.kind == "type"] == [
        "typed a search into TextField 'Address and search bar'"] * 2
    assert "pizza" not in said and "notes.txt" not in said


def test_a_link_with_an_id_in_it_is_cut_in_what_is_kept_and_a_macro_takes_it_from_the_request():
    link = "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWx/edit"
    probe = FakeProbe()
    chrome(probe)
    rec = Recorder(probe, Clock(), request=f"open {link} and share it")
    rec.look(CHROME)
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, key("l", "l", CMD), *typed(link), key("return", "\r"))
    steps = rec.finish()
    assert steps[1].phrase() == "typed 'docs.google.com/document/d/…' into TextField 'Address and search bar'"
    assert "1AbCdEf" not in json.dumps([s.record() for s in steps if s.kind != "type"]) + "\n".join(lines(steps))
    todo, params, why = macro_steps(steps)
    assert why == "" and params == {"address_search_bar": link} and todo[1]["action"]["text"] == \
        "{address_search_bar}"


def test_while_the_advisor_drives_it_gets_only_the_whitelist_form_of_the_steps_shown(tmp_path):
    from wingman.config import ModelProfile

    sess, brain, logs, probe, _, _ = watched(tmp_path, passes=[[{"action": "click", "element": 1}]] * 3)
    sess.submit_text("open the reaction time test")
    sess.tick(0)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.resume()
    sess.tick(0)
    task = sess.skills.task
    assert "reactiontime" in task.shown
    assert task.shown_cloud == ("1. press 'cmd+L'\n2. type into 'Address and search bar'\n"
                                "3. press 'Return' -> on humanbenchmark.com\n"
                                "Rule: In Google Chrome, as the user showed: press 'cmd+L', then type into 'Address "
                                "and search bar', then press 'Return'")
    sess.brain.profile = ModelProfile(name="cloud", provider="anthropic", model="m")  # the advisor driving
    assert sess.skills.extra_context(None, "")["shown"] == task.shown_cloud


# ------------------------------------------------------------------------------------------ the reviewer's leaks


def test_typing_that_could_not_be_read_hides_everything_new_after_it():
    """Reproduction A: withheld (stale) typing, then the text sent shows up on the page."""
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    rec.start()
    probe.gate = threading.Event()
    for e in [*typed("meet me at 5 my ssn 123456789"), key("return", "\r")]:
        rec.feed(e)
    probe.gate.set()
    rec.drain()
    chrome(probe, "example.com/start", [el("AXStaticText", "meet me at 5 my ssn 123456789", x=0, y=700),
                                        el("AXStaticText", "Message sent", x=0, y=760)])
    clock.now += 2
    rec.pump()
    steps = rec.finish()
    said = "\n".join(lines(steps)) + json.dumps([s.record() for s in steps])
    assert "ssn" not in said and "123456789" not in said and "Message sent" not in said
    assert lines(steps)[-1].endswith("the page showed what was typed")


def test_a_title_that_takes_what_was_typed_is_never_kept():
    """Reproduction B: typed text becomes the window title on the same address (renaming a document)."""
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed("Q3 layoffs plan"), key("return", "\r"))
    probe.titles[CHROME] = "Q3 layoffs plan - Google Docs"
    clock.now += 2
    rec.pump()
    feed(rec, click(10, 105))
    steps = rec.finish()
    said = "\n".join(lines(steps)) + json.dumps([s.record() for s in steps])
    assert "layoffs" not in said.lower() and "the window title changed" in said
    assert [s.window for s in steps] == ["start page", "start page", ""]


def test_text_shown_in_another_format_is_still_taken_for_what_was_typed():
    """Reproduction C: "5551234567" typed, "(555) 123-4567" shown."""
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, *typed("5551234567"), key("tab", "\t"))
    chrome(probe, "example.com/start", [el("AXStaticText", "(555) 123-4567", x=0, y=700),
                                        el("AXStaticText", "Saved", x=0, y=760)])
    clock.now += 2
    rec.pump()
    said = "\n".join(lines(rec.finish()))
    assert "555" not in said and "4567" not in said and "shows 'Saved'; the page showed what was typed" in said


def test_new_text_next_to_the_field_typed_into_is_taken_for_what_was_typed():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # Email, at y=200
    feed(rec, *typed("abc"), key("tab", "\t"))
    chrome(probe, "example.com/start", [el("AXStaticText", "Looks like Ann Smith", x=0, y=225),
                                        el("AXStaticText", "Footer", x=0, y=900)])
    clock.now += 2
    rec.pump()
    assert "Ann Smith" not in "\n".join(lines(rec.finish()))


@pytest.mark.parametrize("typed_text,kind", [("secrets.py", "a word"), ("q3-layoffs.md", "a word"),
                                             ("notes.md", "a word"), ("John.Li", "a word"),
                                             ("pw.Secret12.io", "a word"), ("hunter2.de", "a word")])
def test_file_names_and_names_with_dots_typed_into_the_address_bar_are_searches(typed_text, kind):
    assert demo.reduce_url(typed_text) == "" and demo.typed_kind(typed_text) == kind
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[0], CHROME)
    feed(rec, key("l", "l", CMD), *typed(typed_text), key("return", "\r"))
    step = rec.finish()[1]
    assert step.phrase() == "typed a search into TextField 'Address and search bar'" and step.text == ""


@pytest.mark.parametrize("text,kept", [
    ("https://ab12cd34ef56.ngrok.io/hook", "ngrok.io/hook"), ("https://www.Example.com/Docs", "example.com/…"),
    ("example.com/hTKzmak/x", "example.com/…"), ("example.com/QwErTy", "example.com/…"),
    ("example.com/ABCdef", "example.com/…"), ("humanbenchmark.com/tests/reactiontime", "humanbenchmark.com/tests/"
                                                                                       "reactiontime"),
    ("example.com/a-very-long-segment", "example.com/…"), ("bbc.co.uk/news", "bbc.co.uk/news"),
    ("notes.md/readme", "notes.md/readme")])
def test_an_address_keeps_plain_host_labels_and_plain_lowercase_path_words_only(text, kept):
    assert demo.reduce_url(text) == kept


@pytest.mark.parametrize("app,role,label", [
    ("Google Chrome", "AXTextField", "Address and search bar"), ("Safari", "AXTextField", "Smart Search Field"),
    ("Firefox", "AXComboBox", "Search with Google or enter address"), ("Arc", "AXTextField", "Search or enter URL")])
def test_each_browsers_address_bar_is_known(app, role, label):
    assert demo.address_bar(app, role, label)


def test_an_address_typed_anywhere_but_the_address_bar_is_not_kept():
    assert not demo.address_bar("Google Chrome", "AXTextField", "Website")
    assert not demo.address_bar("Notes", "AXTextField", "Address and search bar")
    rec, probe, _ = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)  # "Email"
    feed(rec, *typed("intranet.example.com/hr/salaries"), key("tab", "\t"))
    step = rec.finish()[0]
    assert step.phrase() == "typed an address into TextField 'Email'" and step.text == ""


def test_a_paste_is_told_as_one_makes_no_macro_and_hides_what_follows():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    feed(rec, click(10, 205), key("v", "v", CMD), key("tab", "\t"))
    chrome(probe, extra=[el("AXStaticText", "Whatever was on the clipboard", x=0, y=900)])
    clock.now += 2
    rec.pump()
    steps = rec.finish()
    assert [s.phrase() for s in steps][:2] == ["clicked TextField 'Email'", "pasted into TextField 'Email'"]
    assert steps[1].told() == "pasted into 'Email'" and "clipboard" not in "\n".join(lines(steps))
    assert "pasted something" in macro_steps(steps)[2]
    rec2, probe2, _ = recorder()
    chrome(probe2, extra=[el("AXMenuItem", "Paste", x=300, y=600)])
    feed(rec2, click(310, 605), key("return", "\r"))
    assert rec2.finish()[0].kind == "paste"


def test_a_key_read_too_long_after_it_was_pressed_keeps_nothing():
    rec, probe, clock = recorder()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    slow = probe.focused

    def late():
        clock.now += demo.LAG_S + 0.05  # the app took this long to answer
        return slow()
    probe.focused = late
    feed(rec, *typed("hello"), key("tab", "\t"))
    assert rec.finish()[0].withheld


def test_events_the_reader_never_reached_are_counted_and_finishing_never_waits_on_it(monkeypatch):
    monkeypatch.setattr(demo, "RAW_CAP", 3)
    rec, probe, _ = recorder()
    rec.start()
    probe.gate = threading.Event()  # an app that does not answer
    monkeypatch.setattr(rec, "drain", lambda timeout=2.0: False)
    for e in [click(10, 105)] * 6:
        rec.feed(e)
    started = time.monotonic()
    rec.finish()
    probe.gate.set()
    assert time.monotonic() - started < 2.5 and rec.overflow >= 3


def test_a_step_after_which_the_page_changed_again_is_not_settled_by_a_later_read_of_the_same_address():
    rec, probe, clock = recorder()
    feed(rec, click(10, 105))  # "Sign in": the page changes (a single-page app: same address)
    chrome(probe, "example.com/start", [el("AXButton", "Later", x=0, y=650)])
    feed(rec, click(250, 410), click(10, 655))  # "Next" right away, then something else that changes the page
    clock.now += 1
    rec.pump()
    steps = rec.finish()
    assert steps[1].unsettled and "before the page could be read again" in macro_steps(steps)[2]


def test_a_shown_lesson_reaches_a_cloud_model_only_as_its_whitelist_form_and_a_correction_not_at_all(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    sess.submit_text("no, use the search box instead")
    run_until_idle(sess)
    shown, told = sorted(LessonStore(tmp_path).all(), key=lambda l: l.source)
    assert shown.source == SHOWN and told.source == TOLD and told.local and told.cloud == ""
    assert shown.cloud == ("In Google Chrome, as the user showed: press 'cmd+L', then type into 'Address and search "
                           "bar', then press 'Return'")
    assert shown.seen_by(True).text == shown.cloud and told.seen_by(True) is None
    assert "reactiontime" in shown.text


def test_the_advisor_prompt_for_a_site_with_a_shown_address_gets_no_path(tmp_path):
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    store = LessonStore(tmp_path)
    here = [l.prompt_line() for l in store.for_prompt("Google Chrome", "", off_machine=False)]
    cloud = [l.prompt_line() for l in store.for_prompt("Google Chrome", "", off_machine=True)]
    assert "reactiontime" in " ".join(here) and "reactiontime" not in " ".join(cloud)
    assert cloud == ["In Google Chrome, as the user showed: press 'cmd+L', then type into 'Address and search bar', "
                     "then press 'Return'"]


def test_esc_esc_through_the_input_watcher_ends_it_and_neither_esc_is_a_step(tmp_path):
    from wingman.control import ESC_KEYCODE

    sess, brain, logs, probe, _, events = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    for e in [key("l", "l", CMD), *typed("humanbenchmark.com/tests/reactiontime")]:
        sess.control.observe(e)
        assert sess.demo.recorder.drain()
    for _ in range(2):  # the tap's own path: Esc Esc stops, and both Escs are handed on as keys too
        sess.control.key_event(ESC_KEYCODE, False, "\x1b", 0, False)
    assert sess.demo.recorder.drain() and sess.control.killed.is_set()
    run_until_idle(sess)
    end = next(e for e in events if e.get("event") == "demonstration" and e["stage"] == "end")
    assert [s["kind"] for s in end["steps"]] == ["key", "type"] and not end["steps"][1].get("withheld")


def test_the_read_back_names_why_no_skill_was_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "MAX_STEPS", 3)
    sess, brain, logs, probe, _, _ = watched(tmp_path)
    sess.submit_text("watch me")
    sess.tick(0)
    for e in [click(10, 105), click(10, 205), click(10, 405), click(250, 410)]:
        sess.control.observe(e)
        assert sess.demo.recorder.drain()
    sess.submit_text("done")
    run_until_idle(sess)
    assert any("I kept only your first 3 steps, so I saved no skill" in line for line in logs)
    assert not any("came too fast" in line for line in logs)


def test_a_focus_read_never_asks_for_the_fields_value(monkeypatch):
    import ApplicationServices

    from wingman import perception

    asked = []

    def ax(el, attr):
        asked.append(attr)
        return {"AXRole": "AXTextField", "AXPosition": "p", "AXSize": "s", "AXDescription": "Message"}.get(attr)

    class P:
        x = y = 1.0
        width = height = 10.0

    monkeypatch.setattr(perception, "_ax", ax)
    monkeypatch.setattr(perception, "_timed", lambda el: el)
    monkeypatch.setattr(ApplicationServices, "AXValueGetValue", lambda v, t, n: (True, P()))
    e = perception.light_element(object())
    assert (e.role, e.label, e.value) == ("AXTextField", "Message", "") and "AXValue" not in asked


def test_a_demonstration_is_never_worded_by_a_model_off_this_mac(tmp_path):
    from wingman.config import ModelProfile

    model = FakeModel(reply_for())
    model.profile = ModelProfile(name="cloud", provider="anthropic", model="m")
    sess, brain, logs, probe, _, _ = watched(tmp_path, deliberate=model)
    sess.skills.triager = None
    sess.submit_text("watch me")
    sess.tick(0)
    show_navigation(sess, probe)
    sess.submit_text("done")
    run_until_idle(sess)
    assert model.prompts == [] and any(line.startswith("💬 You pressed ⌘L, typed 'humanbenchmark") for line in logs)
    sess.submit_text("no, use the search box instead")  # no model on this Mac to judge it: a request
    sess.tick(0)
    assert sess.task_active and model.prompts == []
