"""The panel's view (live/face.py) and agent.log (live/log_text.py): two renderers of the one event stream
(live/events.py). Fakes only."""

from wingman.live import events as e
from wingman.live.face import FAILED, NOTE, OK, RUNNING, Face
from wingman.live.log_text import LogFile, Renderers, lines_of, render


def started(**kw):
    f = Face(clock=lambda: 100.0, **kw)
    f.apply(e.Model(role="text brain", name="qwen4", where="local", ts=1))
    f.apply(e.TaskStart(request="search wikipedia for voyager 1.", app="Safari", site="en.wikipedia.org", ts=1))
    return f


def act(f, i, said, ts, **end):
    f.apply(e.ActionStart(id=i, said=said, ts=ts, point=end.pop("point", None)))
    f.apply(e.ActionEnd(id=i, said=said, ok=end.pop("ok", True), ts=ts, **end))


def test_the_header_chip_and_the_card_come_from_events_only():
    f = Face(clock=lambda: 100.0)
    assert f.chip is None and f.card is None  # nothing known, nothing shown
    f = started()
    assert f.chip.text == "qwen4 · local"
    assert (f.card.title, f.card.where) == ("Search wikipedia for voyager 1", "Safari · en.wikipedia.org")
    f.apply(e.Model(role="reactive model", name="gpt-4.1-mini", where="cloud", ts=2))
    assert f.chip.text == "gpt-4.1-mini · ☁ cloud"
    f.apply(e.Target(app="Notes", window="Shopping list", ts=3))
    assert f.card.where == "Notes · Shopping list"


def test_now_and_next_are_as_the_model_wrote_them_and_the_thought_is_one_line():
    f = started()
    f.apply(e.Thought(text="The search field [12] is empty.", now="search box empty", next="type the query", ts=2))
    assert (f.card.now, f.card.next) == ("search box empty", "type the query")
    assert [(r.kind, r.text) for r in f.rows] == [("thought", "The search field is empty.")]


def test_actions_read_as_plain_verbs_with_causes_and_repeats_grouped():
    f = started()
    f.apply(e.ActionStart(id=1, said="Clicking “Search”", point=(10, 20), ts=2))
    assert f.rows[-1].state == RUNNING and f.point == (10, 20)
    f.apply(e.ActionEnd(id=1, said="Clicking “Search”", ok=True, seconds=0.2, model="qwen4", ts=3))
    act(f, 2, "Pressing Return", 4, seconds=0.1, model="qwen4")
    act(f, 3, "Pressing Return", 5, seconds=0.1, model="qwen4")
    act(f, 4, "Clicking “Go”", 6, ok=False, cause="not done: [56] not on screen; scroll first", model="qwen4")
    rows = [(r.text, r.state, r.count, r.cause, r.model) for r in f.rows]
    assert rows == [("Clicked “Search”", OK, 1, "", ""), ("Pressed Return", OK, 2, "", ""),
                    ("Click “Go”", FAILED, 1, "it is not on screen now", "")]
    assert "took 0.2 s" in f.rows[0].hover()  # timings on hover, never in the row's words


def test_the_real_cursor_and_a_different_acting_model_are_marked():
    f = started()
    act(f, 1, "Clicking at 10, 20", 2, real_cursor=True, model="gpt-4.1-mini")
    row = f.rows[-1]
    assert row.cursor and row.model == "gpt-4.1-mini" and row.text == "Clicked a spot in the window"


def test_every_other_model_call_is_a_box_with_role_model_cloud_mark_duration_and_reasoning():
    f = started()
    f.apply(e.CallStart(id=7, role="text brain", model="qwen4", cloud=False, ts=2))
    f.apply(e.Call(id=7, role="text brain", model="qwen4", cloud=False, seconds=1.1, conclusion='{"x":1}', ts=2))
    assert f.rows == []  # the acting model's calls are its actions
    f.apply(e.CallStart(id=8, role="checking", model="gpt-4.1-mini", cloud=True, ts=2))
    assert f.rows[-1].state == RUNNING and f.rows[-1].cloud
    long = "The article is open. " + "The title reads Voyager 1. " * 20
    f.apply(e.Call(id=8, role="checking", model="gpt-4.1-mini", cloud=True, seconds=1.8, conclusion=long,
                   reasoning="I looked at the title.", ts=4))
    f.apply(e.CallStart(id=9, role="advisor", model="gpt-5", cloud=True, ts=5))
    f.apply(e.Call(id=9, role="advisor", model="gpt-5", cloud=True, seconds=3.0, conclusion="", error="401", ts=5))
    f.apply(e.CallStart(id=10, role="read-back", model="qwen4", cloud=False, ts=6))
    f.apply(e.Call(id=10, role="read-back", model="qwen4", cloud=False, seconds=0.9,
                   conclusion="You pressed ⌘L and typed the address.", reasoning="  ", ts=6))
    box, failed, readback = f.rows
    assert (box.role, box.model, box.cloud, box.seconds, box.state) == ("Result check", "gpt-4.1-mini", True, 1.8,
                                                                        NOTE)
    assert box.conclusion == " ".join(long.split()) and box.reasoning == "I looked at the title."  # never cut
    assert (failed.role, failed.state, failed.conclusion, failed.cloud) == ("Advisor", FAILED, "Failed: 401", True)
    assert readback.role == "Read-back" and readback.reasoning is None and not readback.cloud


def test_his_input_is_a_bubble_but_the_request_itself_is_the_title():
    f = started()
    f.apply(e.User(text="search wikipedia for voyager 1.", as_="request", ts=2))
    f.apply(e.User(text="use the English one", spoken=True, as_="correction", ts=3))
    assert [(r.kind, r.text) for r in f.rows] == [("you", "use the English one")]


def test_the_ending_is_whole_with_what_it_learned():
    f = started()
    result = "The Voyager 1 article is open in Safari, in English, after searching from the main page. " * 4
    f.apply(e.TaskEnd(outcome="done", result=result, learned=("Search from the box at the top.",), ts=9))
    f.apply(e.Learned(lines=("Saved the skill search_wikipedia.",), ts=10))
    end = f.card.ending
    assert end.ok and end.mark == "✓" and end.words == "Done" and end.result == " ".join(result.split())
    assert end.learned == ["Search from the box at the top.", "Saved the skill search_wikipedia."]
    assert f.header(10.5) == ("done", "Done") and not f.card.running


def test_a_failure_ending_closes_running_rows():
    f = started()
    f.apply(e.ActionStart(id=1, said="Clicking “Go”", ts=2))
    f.apply(e.TaskEnd(outcome="failed", result="The Go button never appeared.", ts=3))
    assert f.card.ending.mark == "✗" and f.card.ending.words == "Couldn't finish"
    assert f.rows[-1].state == FAILED and f.header(3.5)[0] == "error"


def test_spend_checkpoints_and_confirmation_update_the_card():
    f = started()
    f.apply(e.Spend(model="gpt-4.1-mini", cost=0.0123, per_hour=0.11, ts=2))
    f.apply(e.Checkpoint(index=1, line="10 min: 420 XP/min.", strategy="Fight in the east cave.",
                         numbers={"XP/min": "420"}, ts=3))
    assert f.card.spend == ("gpt-4.1-mini", 0.0123, 0.11)
    assert (f.card.checkpoints, f.card.strategy, f.card.numbers) == (1, "Fight in the east cave.", {"XP/min": "420"})
    f.apply(e.Confirm(question="Allow clicking “Send”?", reason="it sends a message", ts=4))
    assert f.header(4)[0] == "waiting"
    f.apply(e.Confirmed(ok=True, ts=5))
    assert f.confirm is None


def test_growth_is_bounded_older_rows_fold_into_one_summary_per_checkpoint():
    f = started(live_rows=50)
    n = 0
    for checkpoint in range(3):
        for _ in range(1000):
            n += 1
            act(f, n, f"Clicking “Cell {n}”", n, ok=n % 10 != 0)
        f.apply(e.Checkpoint(index=checkpoint + 1, line=f"checkpoint {checkpoint + 1}", ts=n))
    assert len(f.rows) == 50 and len(f.summaries) == 3
    assert [s.segment for s in f.summaries] == [0, 1, 2]
    assert sum(s.actions for s in f.summaries) + sum(r.kind == "action" for r in f.rows) == 3000
    assert f.summaries[0].failed == 100 and f.summaries[0].text.startswith("Before the first checkpoint: 1000 actions")


def test_summaries_stay_bounded_too():
    f = started(live_rows=5)
    for i in range(200):
        f.apply(e.Checkpoint(index=i + 1, line="c", ts=i))
    assert len(f.summaries) <= 24 and len(f.rows) == 5


def test_a_demonstration_row_runs_until_it_ends_and_the_readback_is_shown():
    f = started()
    f.apply(e.Demonstration(stage="start", ts=2))
    assert f.rows[-1].state == RUNNING
    f.apply(e.Demonstration(stage="end", steps=1, ts=3))
    f.apply(e.Demonstration(stage="understood", readback="You pressed ⌘L.", ts=4))
    assert [(r.state, r.text) for r in f.rows] == [(OK, "Watched you: 1 step"), (NOTE, "You pressed ⌘L.")]


def test_the_marker_points_where_it_acts_and_says_why_it_failed():
    f = started()
    f.apply(e.Status(state="acting", ts=2))
    f.apply(e.ActionStart(id=1, said="Clicking “Go”", point=(5, 6), ts=2))
    m = f.marker(2.5)
    assert (m.kind, m.point, m.stop) == ("working", (5, 6), True)
    f.apply(e.TaskEnd(outcome="failed", result="The Go button never appeared.", ts=3))
    assert f.marker(3.5).label == "Couldn't finish"  # the pill's few words, never cut (the card has the reason)


def test_a_run_read_back_gives_the_same_rows(tmp_path):
    stream_events = [e.Model(role="text brain", name="qwen4", where="local", ts=1),
                     e.TaskStart(request="open notes", app="Finder", ts=1),
                     e.ActionStart(id=1, said="Opening Notes", ts=2),
                     e.ActionEnd(id=1, said="Opening Notes", ok=True, seconds=0.3, ts=2.3),
                     e.TaskEnd(outcome="done", result="Notes is open.", ts=3)]
    path = tmp_path / "run.jsonl"
    stream = e.Stream(write=lambda r: path.open("a").write(__import__("json").dumps(r) + "\n"))
    for ev in stream_events:
        stream(ev)
    live, replay = started(), started()
    for ev in stream_events:
        live.apply(ev)
    for ev in e.read_jsonl(path):
        replay.apply(ev)
    assert [(r.text, r.state) for r in live.rows] == [(r.text, r.state) for r in replay.rows] == [
        ("Opened Notes", OK)]


# ---------------------------------------------------------------- agent.log


def test_the_log_has_what_rows_leave_out_timings_models_and_full_reasoning():
    lines = lines_of(e.ActionEnd(id=1, said="Clicking “Go”", ok=False, cause="not done: [56] not on screen",
                                 outcome="not done: [56] not on screen", seconds=0.05, model="qwen4",
                                 lane="foreground", method="hid_click", real_cursor=True))
    assert lines[0] == "✗ Click “Go”: it is not on screen now   0.05 s · qwen4 · foreground hid_click · your cursor"
    assert lines[1] == "engine: not done: [56] not on screen"
    call = lines_of(e.Call(id=1, role="advisor", model="gpt-5", cloud=True, seconds=3.2, conclusion="Try the menu.",
                           reasoning="line one\nline two"))
    assert call[0] == "◆ Advisor · gpt-5 · ☁ cloud · 3.20 s:" and call[1] == "reply: Try the menu."
    assert call[2] == "reasoning: line one\nline two"
    assert lines_of(e.Call(id=2, role="checking", model="m", cloud=False, seconds=1,
                           conclusion="ok")) == ["◆ Result check · m · local · 1.00 s:", "reply: ok"]  # no line
    assert lines_of(e.ActionStart(id=1, said="x")) == []
    block = render(e.Call(id=1, role="advisor", model="gpt-5", cloud=True, seconds=3.2, reasoning="a\nb", ts=0.5))
    assert block.split("\n")[1:] == [" " * 16 + "reasoning: a", " " * 16 + "b"]


def test_one_stream_feeds_both_renderers_and_a_broken_one_stops_nothing(tmp_path):
    fan, face, seen = Renderers(), Face(clock=lambda: 0.0), []

    def broken(ev):
        raise RuntimeError("ui hiccup")

    for r in (broken, face.apply, LogFile(echo=seen.append)):
        fan.subscribe(r)
    stream = e.Stream(sink=fan.publish)
    stream(e.TaskStart(request="open notes", ts=1))
    stream(e.RunDir(path=str(tmp_path), ts=1))
    stream(e.ActionEnd(id=1, said="Opening Notes", ok=True, seconds=0.3, ts=2))
    stream(e.TaskEnd(outcome="done", result="Notes is open.", learned=("Open it with Spotlight.",), ts=3))
    text = (tmp_path / "agent.log").read_text()
    assert "✓ Opened Notes   0.30 s" in text and "✓ done: Notes is open." in text and "learned: Open it" in text
    assert face.card.ending.result == "Notes is open." and len(seen) == 3
    assert render(e.RunDir(path="x")) == ""


def test_a_sink_that_raises_stops_neither_the_stream_nor_its_log(tmp_path):
    written = []

    def sink(ev):
        raise RuntimeError("renderer hiccup")

    stream = e.Stream(sink=sink, write=written.append)
    got = stream(e.TaskStart(request="open notes", ts=1))  # no exception reaches the engine
    stream(e.TaskEnd(outcome="done", result="Notes is open.", ts=2))
    assert isinstance(got, e.TaskStart) and [r["event"] for r in written] == ["e:task_start", "e:task_end"]


# ---------------------------------------------------------------- endings, repeats, and one task after another

def run(*evs, task=1):
    """A face fed one recorded task (events stamped with task number `task`, as events.Stream stamps them)."""
    f = Face(clock=lambda: 100.0)
    stream = e.Stream(sink=f.apply)
    stream.task = task
    stream(e.Model(role="text brain", name="qwen4", where="local", ts=1))
    stream(e.TaskStart(request="open calculator and work out 37 times 49", app="Calculator", ts=1))
    for ev in evs:
        stream(ev)
    return f


def test_done_with_an_element_dump_as_evidence_reads_as_the_models_claim_with_the_evidence_kept():
    f = run(e.Thought(text="Calculator shows 1,813 for 37×49.", now="Calculator shows 1,813 for 37×49.",
                      complete=True, ts=5),
            e.CallStart(id=3, role="checking", model="qwen4", cloud=False, ts=6),
            e.Call(id=3, role="checking", model="qwen4", cloud=False, seconds=0.8,
                   conclusion='{"complete": true, "evidence": "StaticText label=\\"Input\\" value=\\"1,813\\""}', ts=6),
            e.TaskEnd(outcome="done", result='StaticText label="Input" value="1,813"', ts=7))
    end = f.card.ending
    assert end.line == "Done: Calculator shows 1,813 for 37×49."
    assert end.evidence == 'StaticText label="Input" value="1,813"'  # opens under the ending
    box = next(r for r in f.rows if r.kind == "call")
    assert (box.role, box.conclusion) == ("Result check", "“Input” shows 1,813")  # no dump in a box either


def test_done_with_a_dump_and_no_claim_makes_the_dump_readable():
    f = run(e.TaskEnd(outcome="done", result='AXStaticText label="Total" value="12"', ts=7))
    assert f.card.ending.line == "Done: “Total” shows 12" and f.card.ending.evidence


def test_answered_is_said_once_in_the_ending():
    f = run(e.Say(text="The app in front is Google Chrome.", ts=3),
            e.TaskEnd(outcome="answered", result="answered: The app in front is Google Chrome.", ts=4))
    assert f.card.ending.line == "Answered: The app in front is Google Chrome."
    assert not any(r.kind == "said" for r in f.rows)  # "Said:" and "Answered:" no longer repeat one line


def test_stopped_says_why_once():
    f = run(e.ActionStart(id=1, said="Clicking “7”", ts=2),
            e.TaskEnd(outcome="stopped", result="stopped: you pressed Stop", ts=3))
    end = f.card.ending
    assert (end.mark, end.line, end.ok) == ("■", "Stopped: you pressed Stop", False)
    assert f.rows[-1].state == FAILED  # the action under way did not finish
    assert run(e.TaskEnd(outcome="stopped", result="stopped", ts=3)).card.ending.line == "Stopped"


def test_stuck_it_asks_you_and_waits():
    f = run(e.Say(text="Which account should I use, work or personal?", asking=True, ts=3),
            e.TaskEnd(outcome="waiting", result="waiting for your answer", ts=4))
    end = f.card.ending
    assert (end.mark, end.line) == ("?", "Waiting for your answer")  # not "Waiting for your answer: waiting for…"
    assert [(r.kind, r.state, r.text) for r in f.rows] == [
        ("said", "waiting", "Which account should I use, work or personal?")]  # the question stays above it
    assert f.header(4.5) == ("waiting", "Waiting for you")


def test_failed_keeps_its_whole_reason():
    why = ("I'm stuck: the request is not done. I found nothing more to do, but the request does not look complete. "
           "Also tried: a second opinion (2 times).")
    f = run(e.TaskEnd(outcome="failed", result=why, ts=4))
    assert (f.card.ending.mark, f.card.ending.line) == ("✗", f"Couldn't finish: {why}")


def test_a_refused_human_check_ends_with_the_line_said_to_you():
    from wingman.runner import HUMAN_CHECK

    line = HUMAN_CHECK.format(what="a human-verification check")
    f = run(e.ActionStart(id=1, said="Clicking “I'm not a robot”", ts=2),
            e.ActionEnd(id=1, said="Clicking “I'm not a robot”", ok=False, cause=line, ts=2.1),
            e.TaskEnd(outcome="failed", result=line, ts=3))
    # a hand-over, not a failure: the "needs you" look and words
    assert f.card.ending.line == f"Your turn: {line}" and not f.card.ending.evidence
    assert (f.card.ending.mark, f.card.ending.ok) == ("?", False)
    assert f.header(3.5) == ("waiting", "Waiting for you") and f.marker(3.5).label == "Waiting for you"
    assert lines_of(e.TaskEnd(outcome="failed", result=f"🛑 {line}"))[0] == f"? your turn: 🛑 {line}"
    other = run(e.TaskEnd(outcome="failed", result="the page would not load", ts=3))
    assert other.card.ending.line == "Couldn't finish: the page would not load"  # a real failure stays one
    assert (f.rows[-1].text, f.rows[-1].state, f.rows[-1].cause) == ("Click “I'm not a robot”", FAILED, "")  # once


def test_the_newest_check_line_is_the_cards_now_not_a_second_row():
    f = run(e.Thought(text="Calculator shows 37 ×.", now="Calculator shows 37 ×.", next="enter 49", ts=2),
            e.Thought(text="Calculator shows 37 × 49.", now="Calculator shows 37 × 49.", next="press =", ts=3))
    assert f.card.now == "Calculator shows 37 × 49." and f.card.next == "press ="  # as written, whole
    assert [r.text for r in f.shown_rows()] == ["Calculator shows 37 ×."]  # the older one stays in the flow
    f.apply(e.TaskEnd(outcome="done", result="1,813", ts=4, task=1))
    assert [r.text for r in f.shown_rows()] == ["Calculator shows 37 ×.", "Calculator shows 37 × 49."]


def test_long_text_is_never_cut():
    long_next = "type 49, then press the equals button, then read the display and compare it with 1,813 " * 3
    long_said = "Clicking “" + "a very long button label " * 12 + "”"
    f = run(e.Thought(text="x " * 300, now="Calculator shows 37 ×", next=long_next, ts=2),
            e.ActionStart(id=1, said=long_said, ts=3), e.ActionEnd(id=1, said=long_said, ok=True, ts=3.1))
    assert f.card.next == long_next and "…" not in f.rows[0].text and len(f.rows[0].text) == len(("x " * 300).strip())
    assert "…" not in f.rows[1].text and f.rows[1].text.startswith("Clicked “a very long")
    result = "The total is 1,813. " * 40
    f.apply(e.TaskEnd(outcome="done", result=result, ts=4, task=1))
    assert f.card.ending.result == result.strip() and "…" not in f.card.ending.line


def test_nothing_of_one_task_shows_on_the_next():
    f = Face(clock=lambda: 100.0)
    stream = e.Stream(sink=f.apply)
    stream.task = 1
    stream(e.RunDir(path="/runs/1", ts=1))
    stream(e.TaskStart(request="open calculator", app="Calculator", ts=1))
    stream(e.Thought(text="Calculator shows 1,813.", now="Calculator shows 1,813.", next="", complete=True, ts=2))
    stream(e.Spend(model="gpt-4.1-mini", cost=0.02, per_hour=0.3, ts=2))
    stream(e.Confirm(question="Allow clicking “=”?", reason="", ts=2))
    stream(e.TaskEnd(outcome="done", result="1,813", ts=3))
    first = f.card
    assert first.log_path == "/runs/1"
    stream.task = 2  # the engine numbers the next task before it makes its folder
    stream(e.RunDir(path="/runs/2", ts=4))
    assert first.log_path == "/runs/1"  # the next task's folder is not this card's "Open log"
    stream(e.Status(state="watching", detail="working in Google Chrome", ts=4))
    stream(e.Target(app="Google Chrome", window="Example Domain", pid=7, why="start", ts=4))
    stream(e.TaskStart(request="what app is in front?", app="Google Chrome", window="Example Domain", ts=4))
    card = f.card
    assert card is not first and card.log_path == "/runs/2" and card.task == 2
    assert (card.now, card.next, card.spend, card.ending, f.rows, f.confirm) == ("", "", None, None, [], None)
    stream.task = 1
    stream(e.Learned(lines=("Calculator: press = to see the total.",), ts=5))  # task 1's learning, late
    stream(e.Thought(text="Calculator shows 1,813.", now="Calculator shows 1,813.", ts=5))  # a stale event
    assert f.rows == [] and card.now == "" and first.ending.learned == []
    stream.task = 2
    stream(e.Thought(text="Google Chrome is in front.", now="Google Chrome is in front.", ts=6))
    assert card.now == "Google Chrome is in front."
    f.apply(e.TaskEnd(outcome="done", result="StaticText value=\"Chrome\"", ts=7, task=2))
    assert card.ending.line == "Done: “Chrome”"  # task 1's "done" claim is not task 2's


def test_a_call_whose_start_was_on_another_card_is_not_drawn_on_this_one():
    f = Face(clock=lambda: 100.0)
    stream = e.Stream(sink=f.apply)
    stream.task = 1
    stream(e.TaskStart(request="open calculator", ts=1))
    stream(e.TaskEnd(outcome="done", result="Calculator is open.", ts=2))
    stream(e.CallStart(id=5, role="careful", model="qwen4", cloud=False, ts=3))  # the learner, after the end
    stream.task = 2
    stream(e.TaskStart(request="search wikipedia", ts=4))
    stream(e.Call(id=5, role="careful", model="qwen4", cloud=False, seconds=2, conclusion="lessons", ts=5))
    assert f.rows == []


def test_the_log_never_writes_a_task_into_the_last_tasks_folder(tmp_path):
    log = LogFile()
    stream = e.Stream(sink=log)
    stream.task = 1
    stream(e.RunDir(path=str(tmp_path), ts=1))
    stream(e.TaskStart(request="one", ts=1))
    stream.task = 2
    stream(e.TaskStart(request="two", ts=2))  # its folder could not be made: no run_dir
    log.note("⏸  paused")
    assert "two" not in (tmp_path / "agent.log").read_text() and "paused" not in (tmp_path / "agent.log").read_text()


# --------------------------------------------------------------------------------------------- spend (events.Budget)

DAILY_LINE = ("⏸  Paused: hosted models reached today's cap ($10.00: $10.02 spent today). Wait until midnight, raise "
              "the cap in Settings ▸ Behaviour, or carry on with a local model and say resume.")


def budget(state="ok", cap="", line="", hour=0.4, day=1.42, task_cost=0.0, task=0, ts=0.0):
    return e.Budget(hour=hour, day=day, per_hour=0.3, hourly_cap=5.0, soft_target=0.5, daily_cap=10.0, state=state,
                    cap=cap, line=line, task_cost=task_cost, task=task, ts=ts)


def test_a_local_only_task_shows_no_cost_and_no_cap_line():
    f = Face(clock=lambda: 100.0)
    f.apply(budget(day=1.42, task_cost=0.31, ts=1))  # with the Model event, before the task: the last task's share
    f.apply(e.TaskStart(request="open calculator", ts=1))
    f.apply(budget(day=1.42, task_cost=0.0, ts=2))
    assert f.cost_line() == "" and f.budget_line() is None
    f.apply(e.TaskEnd(outcome="done", result="Calculator is open.", cost=0.0, spend=(), day_cost=1.42, ts=3))
    assert f.cost_line() == ""
    lines = [x for ev in (e.TaskEnd(outcome="done", result="ok", cost=0.0, spend=(), day_cost=1.42, ts=3),)
             for x in lines_of(ev, 10.0)]
    assert not any(x.startswith("$") for x in lines)


def test_the_cost_line_is_this_tasks_hosted_spend_and_today_against_the_daily_cap():
    f = Face(clock=lambda: 100.0)
    f.apply(budget(task_cost=0.31, ts=1))
    f.apply(e.TaskStart(request="ask the advisor", ts=1))
    assert f.cost_line() == ""
    f.apply(budget(day=1.6, task_cost=0.18, ts=3))
    assert f.cost_line() == "$0.18 this task · $1.60 of $10.00 today"
    by = ({"role": "advisor", "model": "gpt-5", "cost": 0.15, "calls": 1, "estimated": False},
          {"role": "checking", "model": "gpt-4.1-mini", "cost": 0.0412, "calls": 3, "estimated": True})
    end = e.TaskEnd(outcome="done", result="Done it.", cost=0.1912, spend=by, day_cost=1.6112, ts=4)
    f.apply(end)
    assert f.cost_line() == "$0.19 this task · $1.61 of $10.00 today"  # the task's own, exact, at its end
    f.apply(budget(day=1.9, task_cost=0.0, ts=5))  # a later Budget never changes an ended card's cost
    assert f.cost_line() == "$0.19 this task · $1.61 of $10.00 today"
    lines = lines_of(end, 10.0)
    assert lines[-2:] == ["$ $0.19 this task · $1.61 of $10.00 today",
                          "hosted: Advisor gpt-5 $0.150, Result check gpt-4.1-mini $0.041 ×3 (estimated)"]


def test_a_cloud_reactive_models_running_cost_still_shows_from_an_older_run_without_budget():
    f = started()
    f.apply(e.Spend(model="gpt-4.1-mini", cost=0.0123, per_hour=0.11, ts=2))
    assert f.cost_line() == "gpt-4.1-mini · ☁ cloud · $0.01 so far · $0.11 an hour"


def test_paused_at_the_daily_cap_is_one_line_in_the_engines_words():
    f = Face(clock=lambda: 100.0)
    f.apply(e.TaskStart(request="keep playing", ts=1))
    f.apply(budget(day=9.5, task_cost=0.5, ts=2))
    f.apply(budget(state="paused", cap="daily", line=DAILY_LINE, day=10.02, task_cost=1.02, ts=3))
    first, rest = f.budget_line()
    assert first + rest == DAILY_LINE.replace("⏸  ", "")
    assert first == "Paused" and "today's cap ($10.00: $10.02 spent today)" in rest
    assert all(w in rest for w in ("Wait until midnight", "Settings ▸ Behaviour", "local model"))
    assert f.cost_line() == "$1.02 this task · $10.02 of $10.00 today"
    f.apply(budget(day=10.02, ts=9))  # he raised the cap: the line goes
    assert f.budget_line() is None


def test_throttled_at_the_soft_target_says_which_limit_how_much_and_what_he_can_do():
    f = Face(clock=lambda: 100.0)
    f.apply(e.TaskStart(request="keep playing", ts=1))
    f.apply(budget(state="throttled", hour=0.62, task_cost=0.2, ts=2))
    first, rest = f.budget_line()
    assert first == "Slowing down"
    assert "the spend target ($0.50 an hour: $0.62 spent in the last hour)" in rest
    assert all(w in rest for w in ("Wait", "Settings ▸ Behaviour", "local model"))
    f.apply(budget(state="throttled", hour=0.3, ts=3))  # the rate, not the hour, is past it
    assert "spending $0.30 an hour" in f.budget_line()[1]


def test_agent_log_writes_the_budget_line_on_a_change_only(tmp_path):
    log = LogFile()
    log(e.RunDir(path=str(tmp_path), ts=1))
    log(budget(ts=2))  # ok from the start: nothing to say
    log(budget(state="paused", cap="daily", line=DAILY_LINE, day=10.02, ts=3))
    log(budget(state="paused", cap="daily", line=DAILY_LINE, day=10.03, ts=4))  # the same pause: said once
    log(budget(day=10.03, ts=5))
    log(e.TaskEnd(outcome="done", result="ok", cost=0.2,
                  spend=({"role": "reactive model", "model": "gpt-4.1-mini", "cost": 0.2, "calls": 40,
                          "estimated": False},), day_cost=10.03, ts=6))
    text = (tmp_path / "agent.log").read_text()
    assert text.count("Paused: hosted models reached today's cap") == 1
    assert "$ Paused: hosted models reached today's cap ($10.00: $10.02 spent today). Wait until midnight" in text
    assert "$ spend under the caps again: $0.40 in the last hour · $10.03 of $10.00 today" in text
    assert "$ $0.20 this task · $10.03 of $10.00 today" in text
    assert "hosted: Reactive Model (Fast) gpt-4.1-mini $0.200 ×40" in text


def test_an_ending_that_carries_no_spend_keeps_the_running_cost():
    f = Face(clock=lambda: 100.0)
    f.apply(e.TaskStart(request="watch me", ts=1))
    f.apply(budget(day=1.6, task_cost=0.02, ts=2))  # a hosted read-back
    f.apply(e.TaskEnd(outcome="done", result="ok", ts=3))  # an older engine's ending, with no spend in it
    assert f.cost_line() == "$0.02 this task · $1.60 of $10.00 today"


# ---------------------------------------------------------------- the engine's own lines (events.Notice)


def test_notices_from_a_recorded_stream_reach_the_card_the_idle_panel_and_the_log_once(tmp_path):
    import json

    path = tmp_path / "run.jsonl"
    stream = e.Stream(write=lambda r: path.open("a").write(json.dumps(r) + "\n"))
    stream(e.Notice(what="input_monitoring", line="Input Monitoring is off: Esc Esc, takeover-pause and the talk "
                                                  "key won't work.", ts=0.5))
    stream.task = 1
    for ev in (e.Model(role="reactive model", name="holo", where="local", ts=1),
               e.TaskStart(request="play the reaction test", app="Google Chrome", ts=1),
               e.RunDir(path=str(tmp_path), ts=1),
               e.Notice(what="cursor", line="Using your cursor for clicks in Google Chrome: move the mouse or press "
                                            "a key to take it back", ts=2),
               e.Notice(what="model_error", line="the model failed (1× in a row): connection refused", ts=3),
               e.Notice(what="took_over", line="You took over for 12 s", ts=4),
               e.Notice(what="no_finish", line="This task has no finish: working until you stop it.", ts=5),
               e.TaskEnd(outcome="stopped", result="stopped: you said stop", ts=6)):
        stream(ev)
    stream.task = 0
    stream(e.Notice(what="unfinished_task", line="An unfinished long task: farm gold. Type “resume” to carry on "
                                                 "with it.", ts=7))
    replay = e.read_jsonl(path)
    assert [x.task for x in replay if x.kind == "notice"] == [0, 1, 1, 1, 1, 0]

    f = Face(clock=lambda: 100.0)
    f.apply(replay[0])
    assert f.idle_notice.startswith("Input Monitoring is off")  # no task yet: in place of the hint
    for ev in replay[1:-1]:
        f.apply(ev)
    assert f.idle_notice == ""
    notes = [r.text for r in f.rows if r.kind == "note"]
    assert notes == ["Using your cursor for clicks in Google Chrome: move the mouse or press a key to take it back",
                     "The model failed (1× in a row): connection refused", "You took over for 12 s",
                     "This task has no finish: working until you stop it."]
    f.apply(replay[-1])
    assert f.idle_notice.startswith("An unfinished long task: farm gold") and len(f.rows) == len(notes)

    log = LogFile()
    for ev in replay:
        log(ev)
    log.note("🖱 Using your cursor for clicks in Google Chrome: move the mouse or press a key to take it back")
    text = (tmp_path / "agent.log").read_text()
    assert text.count("Using your cursor for clicks") == 1  # the engine's own line after the notice: once
    assert "🖱 Using your cursor" in text and "⚠️  the model failed (1× in a row)" in text
    assert "▶️  You took over for 12 s" in text and "🔁 This task has no finish" in text
    assert lines_of(replay[-1]) == ["⏯  An unfinished long task: farm gold. Type “resume” to carry on with it."]
