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
    assert f.chip.text == "gpt-4.1-mini · cloud"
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
    assert "took 0.20 s" in f.rows[0].hover()  # timings on hover, never in the row's words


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
    f.apply(e.Call(id=9, role="advisor", model="gpt-5", cloud=True, seconds=3.0, conclusion="", error="401", ts=5))
    f.apply(e.Call(id=10, role="read-back", model="qwen4", cloud=False, seconds=0.9,
                   conclusion="You pressed ⌘L and typed the address.", reasoning="  ", ts=6))
    box, failed, readback = f.rows
    assert (box.role, box.model, box.cloud, box.seconds, box.state) == ("checking", "gpt-4.1-mini", True, 1.8, NOTE)
    assert box.conclusion.endswith(".") and len(box.conclusion) <= 220 and box.reasoning == "I looked at the title."
    assert (failed.role, failed.state, failed.conclusion, failed.cloud) == ("helper", FAILED, "Failed: 401", True)
    assert readback.role == "read-back" and readback.reasoning is None and not readback.cloud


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
    assert end.ok and end.mark == "✅" and end.words == "Done" and end.result == " ".join(result.split())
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
    assert [(r.state, r.text) for r in f.rows] == [(OK, "Watched you: 1 step"), (NOTE, "Understood: You pressed ⌘L.")]


def test_the_marker_points_where_it_acts_and_says_why_it_failed():
    f = started()
    f.apply(e.Status(state="acting", ts=2))
    f.apply(e.ActionStart(id=1, said="Clicking “Go”", point=(5, 6), ts=2))
    m = f.marker(2.5)
    assert (m.kind, m.point, m.stop) == ("working", (5, 6), True)
    f.apply(e.TaskEnd(outcome="failed", result="The Go button never appeared.", ts=3))
    assert f.marker(3.5).label.startswith("The Go button")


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
    assert call[0] == "◆ helper · gpt-5 · cloud · 3.20 s:" and call[1] == "reply: Try the menu."
    assert call[2] == "reasoning: line one\nline two"
    assert lines_of(e.Call(id=2, role="checking", model="m", cloud=False, seconds=1,
                           conclusion="ok"))[-1] == "reasoning: no reasoning returned"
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
    assert "✓ Opened Notes   0.30 s" in text and "✅ done: Notes is open." in text and "learned: Open it" in text
    assert face.card.ending.result == "Notes is open." and len(seen) == 3
    assert render(e.RunDir(path="x")) == ""
