"""Two levels of log: the transcript (the panel, the popover, `wingman chat`) in plain words, one line per action,
with the model's own reasoning; agent.log and run.jsonl with the full detail. Also the two causes behind lines that
were wrong in a real run: a window title kept after its tab navigated, and coordinates refused with "this model has
no vision". Fakes only."""

import json

import httpx

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from test_models_streaming import OLLAMA, make_client, transport
from test_target_window import Windows
from wingman.lanes import FOREGROUND, Outcome
from wingman.live import timeline as tl
from wingman.memory import RunLog
from wingman.models import Usage, thinking_of
from wingman.runner import NO_SCREENSHOT

EVIDENCE = ("Chrome has a tab titled 'Play Tic-Tac-Toe against an AI' (tab [62] checked, URL data.bangtech.com/"
            "algorithm/tic-tac-toe.htm), the AI Level popup [7] shows value=\"Medium\", and the board shows three X "
            "marks in the left column ([11], [14], [17]) with the status message [20] '🎉 Player (X) has won!'. The "
            "game is over and the player won.")


def split(sess):
    """The transcript and the detail lines, apart."""
    transcript, detail = [], []
    sess._out, sess.on_detail = transcript.append, detail.append
    return transcript, detail


# ---------------------------------------------------------------- wording of each line kind


def test_plain_words_drop_element_ids_and_end_at_a_sentence():
    said = tl.plain(EVIDENCE, 160)
    assert "[" not in said and "tab [62]" not in said and said.endswith(("…", ".", "!", "'"))
    assert said.startswith("Chrome has a tab titled 'Play Tic-Tac-Toe against an AI', the AI Level popup shows")
    assert tl.plain("The form was sent. A thank-you page [4] is shown with id 9 in it.", 30) == "The form was sent."
    assert tl.thought_line("") == ""


def test_one_line_per_action_with_cursor_use_and_model_time_as_suffixes():
    assert tl.action_line("Clicking at 381, 226", "ok (used your cursor/keyboard: hid_click)", 2.6) == \
        "▶ Clicked a spot in the window · used your cursor · thought 2.6 s"
    assert tl.action_line("Waiting 1 s", "ok") == "▶ Waited 1 s"
    assert tl.action_line("Clicking “Send”", "the user DENIED this action; do not retry it") == \
        "▶ Click “Send”: not done, you said no"
    assert tl.action_line("Clicking “Send”", "ok (dry run: not carried out)") == "▶ Would click “Send”"
    assert tl.stopped_note("the last action changed what it acted on") == \
        "   ↻ that changed what it acted on; looking again"


def test_a_session_transcript_shows_reasoning_actions_and_a_plain_result(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Medium")
    sess, brain, _ = live_session(tmp_path, [[{"check": "the level menu [1] shows Easy", "next": "pick Medium"},
                                              {"action": "click", "element": 1}, {"action": "wait", "seconds": 1}],
                                             [{"action": "done", "summary": EVIDENCE}]], app)
    transcript, detail = split(sess)
    sess.submit_text("set the bot to medium")
    run_until_idle(sess)
    assert transcript[0].startswith("🎯 working in")
    assert transcript[1] == "⌨️  set the bot to medium"
    assert transcript[2] == "💭 the level menu shows Easy → next: pick Medium"
    assert transcript[3].startswith("▶ Clicked “Medium” · thought ") and transcript[4] == "▶ Waited 1 s"
    result = transcript[-1]
    assert result.startswith("✅ Chrome has a tab titled") and "[" not in result and len(result) <= 202
    assert f"✅ {EVIDENCE}" in detail  # the whole evidence stays in agent.log
    assert any(line.startswith("▶ click element [1]") for line in detail)  # ids and outcomes in the detail
    assert not any(line.startswith("🧭") for line in transcript)  # a triage decision is detail (test_instant)


def test_the_cursor_is_one_suffix_not_three_lines(tmp_path):
    app = FakeApp()
    app.add("AXImage", "board")

    class Takes(FakeApp):
        pass

    def execute(action, point, pid=None, ref=None):
        FakeApp.execute(app, action, point, pid, ref)
        return Outcome(True, action.kind, "hid_click", FOREGROUND)

    app.execute = execute
    sess, brain, _ = live_session(tmp_path, [[{"action": "click", "element": 1}],
                                             [{"action": "done", "summary": "clicked"}]], app)
    transcript, detail = split(sess)
    sess.submit_text("click the board")
    run_until_idle(sess)
    acted = [line for line in transcript if line.startswith("▶") or "cursor" in line]
    assert len(acted) == 1 and acted[0].startswith("▶ Clicked “board” · used your cursor · thought")
    assert "    ✋ used your cursor/keyboard (hid_click)" in detail


# ---------------------------------------------------------------- the causes


def test_the_window_title_follows_the_tab_after_it_navigates(tmp_path):
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXButton", "Go")
    windows = Windows({42: ["Play Tic-Tac-Toe against an AI"]}, {42: "Google Chrome"})

    def navigate(a, action):
        windows.titles_by_pid[42] = ["Human Benchmark"]

    app.handlers["Go"] = navigate
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}],
                                                [{"action": "done", "summary": "x", "success": False}]], app)
    sess.windows = windows
    sess.submit_text("push the go button")
    run_until_idle(sess)
    assert sess.current_title() == "Human Benchmark" and sess.target_title == "Human Benchmark"


def test_coordinates_on_a_look_without_a_screenshot_get_one_next_time_and_no_false_claim(tmp_path):
    app = FakeApp()
    for i in range(10):  # enough elements that the first look goes without a screenshot
        app.add("AXButton", f"Button {i}")
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "x": 220, "y": 400}],
                                                [{"action": "done", "summary": "x", "success": False}]], app)
    brain.profile.vision = True  # vision = "auto": the first look sends no screenshot (the elements are enough)
    asked = []
    wants = sess.text.wants_picture  # the screenshot decision is the text brain's (live/text_brain.py)
    sess.text.wants_picture = lambda obs, changed: asked.append(wants(obs, changed)) or asked[-1]
    sess.submit_text("click at the middle of the page")
    run_until_idle(sess)
    assert asked[:2] == [False, True]  # the next look carries the screenshot the coordinates need
    assert app.log == []
    prompt = brain.calls[1]["prompt"]
    assert NO_SCREENSHOT in prompt and "no vision" not in prompt


# ---------------------------------------------------------------- the models' own reasoning


def test_ollama_thinking_text_is_kept_for_the_run_log():
    chunks = [{"message": {"thinking": "The board "}}, {"message": {"thinking": "is full."}},
              {"message": {"content": "{}"}, "done": True}]
    body = "\n".join(json.dumps(c) for c in chunks)
    seen, t = transport(httpx.Response(200, content=body.encode()))
    client = make_client(OLLAMA, t)
    client.complete("s", "u")
    assert thinking_of(client) == "The board is full." and client.last_usage.thinking_tokens == 2


class Thinking(FakeModel):
    def complete(self, system, text, image_jpeg=None):
        self.last_usage = Usage(thinking="I see the results page, so the search ran. Done.")
        return super().complete(system, text, image_jpeg)


def test_a_verdict_keeps_the_verifiers_thinking_and_says_not_done_plainly(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Go")
    verifier = Thinking(['{"complete": false, "missing": "no results [4] yet"}',
                         '{"complete": true, "evidence": "results are listed"}'])
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "element": 1}],
                                                [{"action": "done", "summary": "searched"}],
                                                [{"action": "done", "summary": "searched"}]], app, deliberate=verifier)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    transcript, detail = split(sess)
    sess.submit_text("push the go button")
    run_until_idle(sess)
    verdicts = [json.loads(line) for line in (tmp_path / "run.jsonl").read_text().splitlines()
                if '"verdict"' in line]
    assert verdicts and all(v["thinking"].startswith("I see the results page") for v in verdicts)
    assert "💭 not done yet: no results yet" in transcript
    t = tl.Timeline()
    for v in verdicts:
        t.event({"event": "task_start", "request": "x"}) if t.card is None else None
        t.status("thinking", "checking it is really done")
        t.event(v)
    assert t.card.rows[-1].detail.startswith("I see the results page")  # opened from the popover's row


def test_agent_log_has_one_technical_line_per_action_and_the_screen_one_plain_line(tmp_path):
    from fakes import FakeApp, live_session, run_until_idle

    app = FakeApp()
    app.add("AXTextField", "Search")
    app.add("AXButton", "Go")
    sess, brain, logs = live_session(tmp_path, [
        [{"check": "search is empty", "next": "press Go"}, {"action": "type", "element": 1, "text": "Jev"}],
        [{"action": "click", "element": 2}],
        [{"action": "done", "summary": "searched for Jev"}]], app)
    sess.submit_text("search for Jev")
    run_until_idle(sess)
    log = next((tmp_path / "runs").iterdir()) / "agent.log"
    lines = log.read_text().splitlines()
    actions = [line for line in lines if line.startswith("▶")]
    assert len(actions) == 2  # one per action, not a plain one and a technical one
    assert all("→" in line and "[" in line for line in actions)  # the technical form: element ids, outcome
    plain_lines = [line.split(" · ")[0] for line in logs if line.startswith("▶") and "→" not in line]
    assert plain_lines == ["▶ Typed “Jev”", "▶ Clicked “Go”"]  # what the screen shows
    assert not any(p in log.read_text() for p in plain_lines)  # and what agent.log does not repeat
