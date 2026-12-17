"""The popover's view-model (live/timeline.py): events, status changes and log lines in; the header, the task card's
rows and their wording, the marker's state and the Recent list out. Fakes only, no AppKit."""

import json

from fakes import FakeApp, live_session, run_until_idle
from wingman.live import timeline as tl
from wingman.live.timeline import ACTIVE, DONE, FAILED, UPCOMING, WAITING, Timeline


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def tick(self, dt):
        self.t += dt
        return self.t


def rows(t):
    return [(r.text, r.state) for r in t.card.shown_rows()]


def started(request="search for Jev", clock=None):
    clock = clock or Clock()
    t = Timeline(clock=clock)
    t.event({"event": "task_start", "request": request})
    return t, clock


# ---------------------------------------------------------------- wording


def test_actions_are_worded_in_the_past_when_done_and_plainly_when_not():
    assert tl.past("Clicking “Search”") == "Clicked “Search”"
    assert tl.past("Typing “Jev”") == "Typed “Jev”"
    assert tl.past("Double-clicking “Row 3”") == "Double-clicked “Row 3”"
    assert tl.past("Scrolling down") == "Scrolled down"
    assert tl.past("Opening Notes") == "Opened Notes"
    assert tl.imperative("Pressing cmd+t") == "Press cmd+t"
    assert tl.would("Clicking “Send”") == "Would click “Send”"
    assert tl.past("select element [3]") == "select element [3]"  # no friendly verb: left as it is


def test_durations_clock_and_titles():
    assert tl.duration(0.84) == "0.8 s" and tl.duration(12.4) == "12 s" and tl.duration(150) == "2 min"
    assert tl.clock_text(8.7) == "0:08" and tl.clock_text(723) == "12:03"
    assert tl.title_of("search for Jev.") == "Search for Jev"
    assert tl.title_of("x  " * 80) == ("x " * 80).strip().capitalize()  # whole: the card wraps it, not the model
    assert tl.ago(1000, 1030) == "now" and tl.ago(1000, 1000 + 240) == "4 m" and tl.ago(1000, 1000 + 7300) == "2 h"


def test_action_targets_read_as_words_not_addresses_or_coordinates():
    assert tl.past("Opening https://www.humanbenchmark.com/tests/reactiontime") == \
        "Opened humanbenchmark.com/tests/reactiontime"
    assert tl.imperative("Clicking at 1334, 770") == "Click a spot in the window"
    assert tl.would("Clicking at 12.5, 30") == "Would click a spot in the window"


def test_refusals_are_given_a_plain_reason():
    assert tl.reason("not done: that needs your real cursor or keyboard (click by hid_click), and Background mode "
                     "never uses them; do it another way") == \
        "it needs your cursor, and cursor use is set to Never in Settings"
    assert tl.reason("not done: coordinates need a screenshot, and this look had none; use an element id, or look "
                     "again") == "it had to see the screen first, so it looks again"
    assert tl.reason('[16] Image "To get missing image descript…" moved since you looked') == \
        "the page changed while it was thinking"
    assert tl.reason('2 elements show "Click to try again." ([11], [12]): add "element"') == \
        "more than one thing on the page has that name"
    assert tl.reason("you did exactly this 2 times and nothing changed; do something else") == \
        "it already did that 2 times and nothing changed"
    assert tl.reason("not done: the window is minimised; restore it first") == "the window is minimised"
    for why in ("element [9] is gone", "the field (id 4) is disabled"):
        assert "[" not in tl.reason(why) and "id 4" not in tl.reason(why)


def test_a_rejected_key_names_the_provider_and_opens_settings():
    assert tl.key_problem("❌ brain error: anthropic HTTP 401: invalid x-api-key") == "Anthropic"
    assert tl.key_problem("openrouter said Unauthorized") == "OpenRouter"
    assert tl.key_problem("❌ brain error: connection refused") == ""
    t, _ = started()
    t.log("❌ brain error: claude: anthropic HTTP 401 authentication_error")
    r = t.card.rows[-1]
    assert (r.text, r.opens, r.state) == ("Anthropic did not accept the saved API key", "settings", FAILED)


# ---------------------------------------------------------------- the timeline


def test_a_typed_request_then_a_look_a_thought_and_an_action_with_its_duration():
    t, clock = started()
    t.log("⌨️  search for Jev")
    assert rows(t) == []  # the request is the card's title, not a line
    t.event({"event": "pass_start", "pass": 1})
    assert rows(t)[-1] == ("Looking", ACTIVE)
    clock.tick(0.2)
    t.event({"event": "model_start", "pass": 1})
    assert rows(t)[-1] == ("Thinking", ACTIVE)
    clock.tick(0.7)
    assert t.card.rows[-1].right(clock()) == "0.9 s"  # a live timer
    t.event({"event": "check", "text": "search field empty", "next": "press Search", "complete": False})
    t.event({"event": "acting", "said": "Clicking “Search field”", "point": (300, 200)})
    assert rows(t)[-2:] == [("Clicking “Search field”", ACTIVE), ("Press Search", UPCOMING)]
    clock.tick(0.2)
    t.event({"event": "action", "said": "Clicking “Search field”", "outcome": "ok", "run_s": 0.2})
    row = t.card.rows[-1]
    assert (row.text, row.state, row.right(clock())) == ("Clicked “Search field”", DONE, "0.2 s")
    reason = t.card.rows[-2]  # the check line: what it saw, a quiet line with no duration of its own
    assert (reason.kind, reason.text, reason.state, reason.right(clock())) == ("reason", "search field empty", tl.NOTE,
                                                                              "")
    assert t.marker().point == (300, 200) and t.marker().kind == "working"


def test_speech_becomes_the_title_and_a_correction_is_a_line():
    clock = Clock()
    t = Timeline(clock=clock)
    t.status("thinking", "transcribing")
    clock.tick(0.9)
    t.event({"event": "task_start", "request": "speech"})
    assert t.card.title == "Listening"
    t.log("🗣  search for Jev")
    assert t.card.title == "Search for Jev" and t.card.rows == []
    t.log("🗣  no, for Jen")
    assert rows(t) == [("Heard “no, for Jen”", DONE)]


def test_a_correction_mid_task_is_its_own_row():
    t, _ = started()
    t.log("⌨️  search for Jev")
    t.log("⌨️  no, for Jen")
    assert rows(t)[-1] == ("Typed “no, for Jen”", DONE)


def test_a_pass_with_no_action_leaves_no_thinking_row():
    t, clock = started()
    t.event({"event": "pass_start"})
    t.event({"event": "model_start"})
    clock.tick(1)
    t.event({"event": "pass", "early": False, "executed": 0})
    assert t.card.rows == []


def test_failed_refused_and_denied_actions_say_why():
    t, _ = started()
    t.event({"event": "acting", "said": "Clicking “Board”"})
    t.event({"event": "action", "said": "Clicking “Board”", "outcome": "not done: that needs your real cursor or "
             "keyboard (click by hid_click), and Background mode never uses them; do it another way"})
    t.event({"event": "acting", "said": "Clicking “Send”"})
    t.event({"event": "action", "said": "Clicking “Send”",
             "outcome": "the user DENIED this action; do not retry it, choose another way or finish"})
    t.event({"event": "acting", "said": "Clicking “Save”"})
    t.event({"event": "action", "said": "Clicking “Save”", "outcome": "ok (used your cursor/keyboard: hid_click)"})
    got = [(r.text, r.state, r.note) for r in t.card.rows]
    assert got == [("Click “Board”", FAILED, "it needs your cursor, and cursor use is set to Never in Settings"),
                   ("Click “Send”", FAILED, "you said no"),
                   ("Clicked “Save”", DONE, "used your cursor")]


def test_dry_run_actions_read_would_and_keep_the_question_it_would_ask():
    t, _ = started()
    t.event({"event": "acting", "said": "Clicking “Send”"})
    t.event({"event": "action", "said": "Clicking “Send”",
             "outcome": "ok (dry run: not carried out; it would ask you first (sends a message))"})
    r = t.card.rows[-1]
    assert (r.text, r.state, r.note) == ("Would click “Send”", DONE, "would ask you first: sends a message")
    t.event({"event": "task_end", "success": False,
             "message": "🧪 dry run: the next step shown above; nothing was carried out"})
    assert rows(t)[-1] == ("Dry run finished: the next step shown above", DONE) and t.card.outcome == "dry_run"
    assert t.header()[1] == "Done"


def test_nothing_changed_marks_the_action_and_refusals_are_notes():
    t, _ = started()
    t.event({"event": "action", "said": "Clicking “Go”", "outcome": "ok", "run_s": 0.1})
    t.event({"event": "effect", "elements_changed": False, "pixels_changed": False})
    assert (t.card.rows[-1].note, t.card.rows[-1].warn) == ("nothing changed", True)
    t.event({"event": "effect", "elements_changed": False, "pixels_changed": True})  # a canvas changed: fine
    t.event({"event": "same_actions", "action": "click element [1]", "times": 2})
    t.log("   (not done: that scroll already failed to move the page; use find)")
    t.log("   (not done: [1] Button \"Go\" moved since you looked)")  # the stale_target event says this one
    t.event({"event": "stale_target", "action": "click", "why": "[1] Button \"Go\" moved since you looked"})
    texts = [r.text for r in t.card.rows[1:]]
    assert texts == ["Didn't repeat it", "Didn't do it", "Didn't do it"]
    assert [r.note for r in t.card.rows[1:]] == ["it already did that 2 times and nothing changed",
                                                 "scrolling did not move the page",
                                                 "the page changed while it was thinking"]


def test_instant_requests_setup_scout_and_routines():
    t, clock = started("play tic tac toe")
    t.event({"event": "acting", "said": "Scrolling down"})
    t.event({"event": "instant", "intent": "scroll", "action": "scroll", "outcome": "ok", "said": "Scrolling down",
             "seconds": 0.05})
    assert (t.card.rows[-1].text, t.card.rows[-1].note) == ("Scrolled down", "instant")
    t.event({"event": "setup", "stage": "start", "goal": "open tic tac toe in a new tab"})
    assert rows(t)[-1] == ("Setting up: open tic tac toe in a new tab", ACTIVE)
    t.event({"event": "setup", "stage": "done", "goal": "open tic tac toe in a new tab", "evidence": "board shown"})
    assert rows(t)[-1] == ("Set up: open tic tac toe in a new tab", DONE)
    t.status("thinking", "trying it first")
    t.event({"event": "scout", "step": 1, "action": "click", "target": " [4]", "outcome": "ok", "nothing": True})
    t.event({"event": "scout", "stage": "done", "actions": 1, "seconds": 3.0})
    assert [r.text for r in t.card.rows[-2:]] == ["Tried it first", "Tried click [4]"]
    t.status("thinking", "writing a routine (deep)")
    assert rows(t)[-1] == ("Writing a routine (deep coder)", ACTIVE)
    clock.tick(60)
    t.event({"event": "routine_attempt", "attempt": 1, "ended": "aborted", "model_seconds": 60.0, "seconds": 0,
             "problem": "stopped before any code: it thought for 2500 tokens without writing code"})
    r = t.card.rows[-1]
    assert (r.text, r.state, r.note) == ("Stopped writing the routine", FAILED,
                                         "it thought for 2500 tokens without writing code")
    t.status("thinking", "writing a routine")
    t.status("acting", "running the routine")
    t.status("acting", "Running the routine · 12 actions · 4s")
    assert (t.card.rows[-1].text, t.card.rows[-1].note) == ("Running the routine", "12 actions")
    t.event({"event": "routine_attempt", "attempt": 2, "ended": "done", "summary": "won the game",
             "model_seconds": 8.0, "seconds": 4.0})
    r = t.card.rows[-1]
    assert (r.text, r.state, r.note, r.right(clock())) == ("Routine finished (try 2)", DONE, "won the game", "12 s")


def test_verifying_then_done_with_the_verifiers_evidence_goes_to_recent():
    t, clock = started()
    t.status("thinking", "checking it is really done")
    assert rows(t)[-1] == ("Checking it is done", ACTIVE)
    clock.tick(2)
    t.event({"event": "verdict", "complete": True, "evidence": "results for Jev are listed", "missing": ""})
    t.event({"event": "task_end", "success": True, "message": "✅ results for Jev are listed"})
    assert [(r.text, r.note) for r in t.card.rows[-2:]] == [("Checked: it is done", "results for Jev are listed"),
                                                           ("Done: results for Jev are listed", "")]
    assert t.card.rows[-1].lines == tl.READ_LINES and t.card.rows[-1].right(clock()) == ""  # the total is the card's clock
    assert t.recent[0].title == "Search for Jev" and t.recent[0].ok and t.recent[0].seconds == 2
    assert t.marker().kind == "done" and t.marker().label == "Done"
    clock.tick(tl.RESULT_SHOWN_S + 1)
    assert t.header() == ("idle", "Idle") and t.marker().label == ""


def test_a_failure_shows_on_the_marker_in_plain_words():
    t, _ = started("click search")
    t.event({"event": "acting", "said": "Clicking “Search”"})
    t.event({"event": "action", "said": "Clicking “Search”", "outcome": "not done: element [9] is not on screen now"})
    t.event({"event": "task_end", "success": False, "message": "🛑 I'm stuck: there is no Search button."})
    assert t.header()[0] == "error"
    assert t.marker().label == "I'm stuck: there is no Search…"
    assert t.card.rows[-1].text == "Couldn't finish: I'm stuck: there is no Search button."
    assert t.card.rows[0].note == "it is not on screen now"


def test_stop_ends_quietly_and_a_question_waits_for_you():
    t, _ = started()
    t.status("acting", "Clicking x")
    t.event({"event": "task_end", "success": False, "message": "stopped: you pressed Esc twice"})
    assert (t.card.rows[-1].text, t.card.rows[-1].note) == ("Stopped: you pressed Esc twice", "")
    assert t.header()[0] == "idle"
    t.event({"event": "task_start", "request": "send it"})
    t.log("💬 Which account should I use?")
    assert rows(t)[-1] == ("Asked: Which account should I use?", WAITING)
    t.event({"event": "task_end", "success": False, "message": "💬 waiting for your answer"})
    assert t.header() == ("waiting", "Waiting for you")


def test_confirmation_turns_the_card_into_a_question_and_records_the_answer():
    t, clock = started("send the email")
    t.event({"event": "acting", "said": "Clicking “Send”"})
    t.ask('click element [4] on [4] AXButton "Send"', "it sends something")
    assert t.confirm == ("Allow clicking “Send”?", "it sends something")
    assert t.header() == ("waiting", "Waiting for you") and t.marker().label == "Waiting for you"
    clock.tick(3)
    t.answered(False)
    assert t.confirm is None and rows(t)[-1] == ("You said no", FAILED)
    t.ask("open_app Mail", "")
    assert t.confirm[0] == "Allow clicking “Send”?"  # the action that asks is still the one in progress


def test_header_states_follow_the_session_status():
    clock = Clock()
    t = Timeline(clock=clock)
    for status, word in [("idle", "Idle"), ("listening", "Listening"), ("thinking", "Thinking"),
                         ("acting", "Working"), ("watching", "Working"), ("paused", "Paused"), ("error", "Error"),
                         ("loading", "Loading model")]:
        clock.tick(0.5)
        t.status(status, "")
        assert t.header()[1] == word, status


def test_long_timelines_keep_the_newest_rows():
    t, _ = started()
    t.max_rows = 10
    for i in range(30):
        t.event({"event": "action", "said": f"Pressing {i}", "outcome": "ok"})
    assert len(t.card.rows) == 10 and t.card.rows[0].text == "Pressed 20" and t.card.rows[-1].text == "Pressed 29"


# ---------------------------------------------------------------- Recent, from run logs


def write_run(folder, records):
    folder.mkdir(parents=True)
    with (folder / "run.jsonl").open("w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


def test_recent_reads_finished_runs_newest_first_and_replays_one(tmp_path):
    write_run(tmp_path / "20261217-100000-open-notes", [
        {"ts": 100.0, "event": "task_start", "request": "open notes"},
        {"ts": 101.0, "event": "action", "said": "Opening Notes", "outcome": "ok", "run_s": 0.5,
         "prompt": "x" * 1000},
        {"ts": 104.0, "event": "task_end", "success": True, "message": "✅ Notes is open"}])
    write_run(tmp_path / "20261217-110000-play", [
        {"ts": 200.0, "event": "task_start", "request": "play the game"},
        {"ts": 230.0, "event": "task_end", "success": False, "message": "🛑 Stopped: no board"}])
    write_run(tmp_path / "20261217-120000-unfinished", [{"ts": 300.0, "event": "task_start", "request": "x"}])
    found = tl.recent_runs(tmp_path)
    assert [(r.title, r.outcome, r.seconds) for r in found] == [("Play the game", "failed", 30.0),
                                                               ("Open notes", "done", 4.0)]
    card = tl.replay(found[1].path)
    assert card.title == "Open notes" and [(r.text, r.state) for r in card.rows] == [("Opened Notes", DONE),
                                                      ("Done: Notes is open", DONE)]
    t = Timeline(clock=Clock(500))
    t.load_recent(tmp_path, limit=1)
    assert [r.title for r in t.recent] == ["Play the game"]


# ---------------------------------------------------------------- fed by a real session


def test_a_session_feeds_the_timeline_through_status_log_and_events(tmp_path):
    app = FakeApp()
    app.add("AXTextField", "Search")
    app.add("AXButton", "Go")
    sess, brain, logs = live_session(tmp_path, [
        [{"check": "search is empty", "next": "press Go"}, {"action": "type", "element": 1, "text": "Jev"}],
        [{"action": "click", "element": 2}],
        [{"action": "done", "summary": "searched for Jev"}]], app)
    t = Timeline()
    sess.on_event, sess.on_status = t.event, t.status
    out = sess._out
    sess._out = lambda line: (out(line), t.log(line))
    sess.submit_text("search for Jev")
    run_until_idle(sess)
    assert [(r.text, r.state) for r in t.card.rows] == [
        ("search is empty", tl.NOTE), ("Typed “Jev”", DONE), ("Clicked “Go”", DONE),
        ("Done: searched for Jev", DONE)]
    assert t.card.outcome == "done" and t.card.where.startswith("Notes")
    assert t.card.log_path and (tmp_path / "runs") in __import__("pathlib").Path(t.card.log_path).parents
    assert t.recent[0].title == "Search for Jev"


# ---------------------------------------------------------------- the marker's movement


def test_the_marker_sits_beside_your_cursor_and_glides_to_where_it_works():
    idle = tl.Marker("idle", "", None, False)
    assert tl.marker_spot(idle, (100, 100)) == (100 + tl.MARKER_OFFSET[0], 100 + tl.MARKER_OFFSET[1])
    working = tl.Marker("working", "Working", (400, 300), True)
    target = tl.marker_spot(working, (100, 100))
    assert target == (400 + tl.TARGET_OFFSET[0], 300 + tl.TARGET_OFFSET[1])
    a = tl.glide((0, 0), target, 1 / 30)
    b = tl.glide((0, 0), target, 1 / 60)
    b = tl.glide(b, target, 1 / 60)
    assert 0 < a[0] < target[0] and abs(a[0] - b[0]) < 1e-6  # the same per second at 30 or 60 frames
    pos = (0.0, 0.0)
    for _ in range(60):
        pos = tl.glide(pos, target, 1 / 30)
    assert pos == target  # it arrives


def test_the_marker_follows_the_task_states():
    t, clock = started()
    assert t.marker().kind == "working" and t.marker().stop
    t.status("listening")
    assert t.marker().label == "Listening" and t.marker().point is None
    t.status("thinking")
    t.event({"event": "acting", "said": "Clicking “Go”", "point": (50, 60)})
    assert t.marker().point == (50, 60)
    t.status("paused", "you took over")
    assert (t.marker().kind, t.marker().label) == ("paused", "Paused")


# ---------------------------------------------------------------- the live log: plain, collapsed, one line each


def test_identical_lines_in_a_row_collapse_with_a_count():
    t, clock = started()
    for _ in range(3):
        t.event({"event": "acting", "said": "Waiting 1 s"})
        clock.tick(1)
        t.event({"event": "action", "said": "Waiting 1 s", "outcome": "ok", "run_s": 1.0})
    t.event({"event": "acting", "said": "Clicking “Go”"})
    t.event({"event": "action", "said": "Clicking “Go”", "outcome": "ok"})
    shown = t.card.shown_rows()
    assert [(r.text, r.count) for r in shown] == [("Waited 1 s", 3), ("Clicked “Go”", 1)]
    assert shown[0].right(clock()) == "3.0 s"  # their time together
    assert len(t.card.rows) == 4  # the record keeps every one


def test_a_second_opinion_and_a_noted_lesson_are_one_line_each():
    t, _ = started()
    t.status("thinking", "rethinking")
    assert rows(t)[-1] == ("Asking for a second opinion", ACTIVE)
    t.event({"event": "ladder", "step": "rethink", "advice": "Click the blue box [7], not the heading.",
             "advisor": "Claude"})
    r = t.card.rows[-1]
    assert (r.text, r.state) == ("Second opinion from Claude: Click the blue box, not the heading.", DONE)
    t.event({"event": "noted", "id": "x", "app": "Google Chrome", "site": "humanbenchmark.com",
             "text": "Click the blue box to start", "said": "click the box", "replaced": []})
    assert rows(t)[-1] == ("Noted for humanbenchmark.com: Click the blue box to start", tl.NOTE)
    t.log("📝 Noted for humanbenchmark.com: Click the blue box to start")  # the log line adds nothing
    assert len(t.card.rows) == 2


def test_the_owners_1258_run_reads_as_plain_words():
    """The run of 12:58 on 2026-12-17 (Background mode refused the click), replayed: no ids, lanes or JSON."""
    t, clock = started("For the human benchmark test, can you try that again but try to get under 500 milliseconds?")
    ev = [
        {"event": "triage", "kind": "steps", "by": "model", "seconds": 2.5,
         "reason": "The task requires interacting with a human benchmark test (likely a reaction-time test) that is "
                   "not currently visible on screen."},
        {"event": "check", "text": "No Human Benchmark visible; need to open it", "next": "open it"},
        {"event": "acting", "said": "Opening https://www.humanbenchmark.com/tests/reactiontime"},
        {"event": "action", "said": "Opening https://www.humanbenchmark.com/tests/reactiontime", "outcome": "ok",
         "run_s": 0.2, "method": "system", "lane": "background"},
        {"event": "acting", "said": "Clicking at 384, 203"},
        {"event": "action", "said": "Clicking at 384, 203", "outcome": "not done: that needs your real cursor or "
         "keyboard (click by hid_click), and Background mode never uses them; do it another way, or say what you "
         "could not do (Drive mode can)", "method": "", "lane": ""},
        {"event": "stale_target", "action": "click element [16]",
         "why": "[16] Image \"To get missing image descript…\" moved since you looked"},
        {"event": "task_end", "success": False, "message": "stopped: you pressed Esc twice"},
    ]
    for e in ev:
        clock.tick(1)
        t.event(e)
    lines = [f"{r.text} {r.note}".strip() for r in t.card.shown_rows()]
    assert t.card.title.startswith("For the human benchmark test, can you try that again")
    assert lines == [
        "The task requires interacting with a human benchmark test (likely a reaction-time test) that is not "
        "currently visible on screen.",
        "No Human Benchmark visible; need to open it",
        "Opened humanbenchmark.com/tests/reactiontime",
        "Click a spot in the window it needs your cursor, and cursor use is set to Never in Settings",
        "Didn't do it the page changed while it was thinking",
        "Stopped: you pressed Esc twice"]
    joined = " ".join(lines)
    for technical in ("[", "hid_click", "lane", "{", "384", "Drive mode"):
        assert technical not in joined


def test_the_cloud_advisor_says_what_was_sent_and_its_advice_in_plain_lines():
    t, _ = started()
    t.status("thinking", "rethinking")
    t.event({"event": "advisor", "purpose": "advice", "call": 1, "provider": "anthropic",
             "line": "Asked the advisor (Anthropic claude-opus-5-5) for advice: sent a screenshot of the whole screen "
                     "and the window's text (1 password field blacked out)", "text": "…", "system": "…"})
    t.event({"event": "ladder", "step": "advisor", "diagnosis": "The test only starts after a click on the blue box [7].",
             "steps": ["Click “Click to start”", "Wait for green"], "points": []})
    t.log("💡 advisor: The test only starts after a click on the blue box.")  # its log line adds nothing
    t.event({"event": "ladder", "step": "advisor_takes_over", "passes": 3})
    t.event({"event": "ladder", "step": "advisor_hands_back", "why": "it got going"})
    t.log("❌ the advisor could not help: timed out")
    got = [(r.kind, r.text, r.state) for r in t.card.rows]
    assert got[0] == ("advisor", "Asked the advisor (Anthropic claude-opus-5-5) for advice: sent a screenshot of the "
                                 "whole screen and the window's text (1 password field blacked out)", tl.NOTE)
    assert got[1] == ("rethink", "The advisor's advice: The test only starts after a click on the blue box.", DONE)
    assert t.card.rows[1].detail == "1. Click “Click to start”\n2. Wait for green"
    assert [x[1] for x in got[2:]] == ["The advisor takes over for up to 3 steps", "The advisor handed back",
                                       "The advisor could not help"]


def test_what_it_said_and_how_it_ended_are_kept_whole_for_the_card_to_wrap():
    said = ('I could not find that by reading this page "Human Benchmark - High memory test" and the score is '
            'not shown anywhere on it, so I will look at the screen next')
    t, _ = started("In Chrome, can you try number memory on the Human Benchmark page and tell me my best level")
    assert t.card.title == "In Chrome, can you try number memory on the Human Benchmark page and tell me my best level"
    t.log(f"💬 {said}")
    t.event({"event": "task_end", "success": False, "message": f"🛑 {said}. Then I stopped after three tries."})
    say, end = t.card.rows[-2:]
    assert say.text == f"Said: {said}" and say.lines == tl.READ_LINES
    assert end.text == f"Couldn't finish: {said}. Then I stopped after three tries." and end.lines == tl.READ_LINES
    assert all(r.lines == 2 for r in t.card.rows[:-2])
