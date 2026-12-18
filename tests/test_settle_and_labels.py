"""A saved skill waits until the app's screen holds still before its first action (a page that has just opened has
no buttons yet), and an action may carry its target's text, checked against the element number so a neighbouring
number cannot press the wrong key. Fakes only."""

from fakes import FakeApp, live_session, make_world, run_until_idle
from test_native_apps import Calculator
from wingman.actions import parse_action
from wingman.perception import Observation
from sims import SimClock
from wingman.skills import Skill, run_skill

PRESS_START = ('def run(w):\n    start = w.find(role="Button", text="Start")\n    if not start:\n'
               '        w.fail("no start button")\n    w.click(start[0])\n    w.done("started")\n')


class LatePage(FakeApp):
    """A browser page that has just opened: no web area for the first few reads, then the page."""

    late = 3

    def __init__(self):
        super().__init__(name="Google Chrome", pid=42)
        self.reads = 0
        self.add("AXButton", "Start")

    def observe(self, vision, pid=None):
        self.reads += 1
        if self.reads <= self.late:
            return Observation(self.name, [], pid=self.pid, page=False)
        obs = super().observe(vision, pid)
        obs.page = True
        return obs


def test_a_saved_skill_waits_for_a_page_that_has_just_opened():
    app = LatePage()
    w = make_world(app, clock=SimClock())
    r = run_skill(Skill(name="start", kind="routine", code=PRESS_START), {}, w)
    assert r.success and ("click", "Start", None) in app.log and app.reads > LatePage.late


def test_settling_costs_one_extra_read_when_the_app_is_already_still():
    app = FakeApp()
    app.add("AXButton", "Start")
    w = make_world(app, clock=SimClock())
    r = run_skill(Skill(name="noop", kind="routine", code='def run(w):\n    w.done("nothing")\n'), {}, w)
    assert w.element_reads == 2 and r.ended == "did nothing"  # (and doing nothing is not a success)


def test_a_screen_that_never_holds_still_delays_the_skill_at_most_three_seconds():
    app = FakeApp()
    app.add("AXStaticText", "0")
    app.on_observe = lambda a: setattr(a.elements[0], "label", str(int(a.elements[0].label) + 1))
    clock = SimClock()
    w = make_world(app, clock=clock)
    run_skill(Skill(name="noop", kind="routine", code='def run(w):\n    w.done("went ahead")\n'), {}, w)
    assert 3.0 <= clock.now < 3.6
    assert "the screen was still changing after 3s: started anyway" in w.trace


# ---------------------------------------------------------------- the label cross-check


def calc_ids():
    return {name: i for i, name in enumerate(Calculator().buttons, start=3)}


def test_the_calc_case_a_neighbouring_number_with_the_right_label_presses_the_right_key(tmp_path):
    ids = calc_ids()
    app = Calculator()
    reply = [{"action": "click", "element": ids[k], "label": k} for k in ("6", "2", "Multiply", "5")]
    reply.append({"action": "click", "element": ids["5"], "label": "4"})  # the slip from the real run
    sess, brain, _ = live_session(tmp_path, [reply, [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("In Calculator, work out 62 times 54")
    run_until_idle(sess)
    assert app.pressed == ["6", "2", "Multiply", "5", "4"]
    assert f'-> ok (you wrote element {ids["5"]}, which is "5")' in brain.calls[1]["prompt"]


def test_an_ambiguous_label_is_not_guessed_and_the_brain_hears_why(tmp_path):
    app = FakeApp(name="Mail")
    app.add("AXButton", "Reply")
    app.add("AXButton", "Reply")
    app.add("AXButton", "Archive")
    sess, brain, _ = live_session(tmp_path, [[{"action": "click", "element": 3, "label": "Reply"}],
                                             [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("reply to it")
    run_until_idle(sess)
    assert app.log == []
    assert ('click -> not done: element 3 is "Archive", not "Reply"; 2 elements show "Reply" ([1], [2]): add '
            '"element"') in brain.calls[1]["prompt"]


def test_a_label_alone_works_when_one_element_shows_it_and_no_label_behaves_as_before(tmp_path):
    app = FakeApp(name="Mail")
    app.add("AXButton", "Reply")
    app.add("AXButton", "Archive")
    sess, _, _ = live_session(tmp_path, [[{"action": "click", "label": "archive"}, {"action": "click", "element": 1}],
                                         [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("archive it, then reply")
    run_until_idle(sess)
    assert [entry[1] for entry in app.log] == ["Archive", "Reply"]
    assert parse_action('{"action": "click", "element": 10, "label": 4}').label == "4"
    assert parse_action('{"action": "click", "label": "OK"}').element is None


# ---------------------------------------------------------------- a program that did nothing has not done the task


def won_board(seed=3):
    from sims import TicTacToe

    game = TicTacToe(seed=seed)
    game.board = ["X", "X", "X", "O", "O", "", "", "", ""]
    game.status, game.games, game.x_wins = "X wins", 1, 1  # the result of an earlier run
    return game


def test_a_saved_routine_started_on_a_finished_won_board_is_repaired_to_play_a_new_game(tmp_path):
    from fakes import TIC_TAC_TOE_ROUTINE, FakeModel
    from wingman import author
    from wingman.skills import NOTHING_DONE, SkillStore

    game = won_board()
    request = "play tic tac toe as X until you win a game"
    SkillStore(tmp_path).save(Skill(name="play_tictactoe_until_win", kind="routine", app=game.name, request=request,
                                    code=TIC_TAC_TOE_ROUTINE))
    new_game_first = TIC_TAC_TOE_ROUTINE.replace("def run(w):\n", "def run(w):\n"
                                                 "    w.click(w.find(role=\"Button\", text=\"New game\")[0])\n"
                                                 "    w.wait_change()\n", 1)

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            if game.x_wins >= 2:
                return '{"complete": true, "evidence": "X wins"}'
            return '{"complete": false, "missing": "no new game was won"}'
        return '{"lessons": []}'

    # warned that "O wins" / "Your turn" are not on screen yet, it insists with the same program
    coder = FakeModel([f"```python\n{new_game_first}```"] * 2, name="coder")
    sess, _, logs = live_session(tmp_path, [], game, coder=coder, deliberate=FakeModel(judge))
    sess.submit_text(request)
    run_until_idle(sess)
    score = sess.skills.last_score
    assert score["success"] and score["actions"] > 0 and game.x_wins >= 2 and game.games >= 2
    assert NOTHING_DONE in coder.prompts[0][1]  # the repair was told why: it found a finished state and did nothing
    assert SkillStore(tmp_path).get("play_tictactoe_until_win").version == 2  # saved as a new version
    assert any("did nothing" in line or "took no action" in line for line in logs)


def test_a_new_routine_that_only_looks_is_repaired_before_the_verifier_is_asked():
    from fakes import FakeModel, make_world
    from wingman.develop import develop
    from wingman.skills import NOTHING_DONE

    game, asked = won_board(), []
    looks = '```python\ndef run(w):\n    if w.has_text("X wins"):\n        w.done("X wins")\n```'
    coder = FakeModel([looks, looks.replace("X wins\")\n", "X wins\")\n    w.fail(\"x\")\n")])
    develop(coder, "play tic tac toe as X until you win a game",
            lambda memory: make_world(game, clock=SimClock(), memory=memory), 2, verify=lambda: asked.append(1))
    assert asked == [] and f"PROBLEM: {NOTHING_DONE}" in coder.prompts[1][1]


def test_a_first_pass_claim_with_nothing_done_is_checked_and_recorded_as_already_done(tmp_path):
    from fakes import FakeModel
    from wingman import author

    seen = []

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            seen.append(text)
            return '{"complete": true, "evidence": "the board shows X wins"}'
        return '{"kind": "steps", "reason": "x"}' if system == author.TRIAGE_SYSTEM else '{"lessons": []}'

    game = won_board()
    sess, _, logs = live_session(tmp_path, [[{"check": "the board shows X wins", "complete": True}]], game,
                                 deliberate=FakeModel(judge))
    sess.submit_text("play tic tac toe as X until you win a game")
    run_until_idle(sess)
    assert author.NOTHING_DONE_YET in seen[0]
    score = sess.skills.last_score
    assert score["outcome"] == "already done" and score["actions"] == 0 and score["skill"] is None
    assert any(line.startswith("✅ already done: the board shows X wins") for line in logs)
    assert sess.skills.skills.all() == []
    assert "that is from earlier: start a new one" in author.WRITE_SYSTEM


# ---------------------------------------------------------------- pointing by text first


def test_the_calc_sequence_by_labels_alone(tmp_path):
    app = Calculator()
    reply = [{"action": "click", "label": k} for k in ("6", "2", "multiply", "5", "4", "Equ")]  # any case; starts-with
    sess, _, _ = live_session(tmp_path, [reply, [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("In Calculator, work out 62 times 54")
    run_until_idle(sess)
    assert app.pressed == ["6", "2", "Multiply", "5", "4", "Equals"] and app.display == "3348"


def test_duplicate_texts_need_the_number_and_the_number_picks_among_them(tmp_path):
    app = FakeApp(name="Mail")
    app.add("AXButton", "Reply")
    app.add("AXButton", "Reply")
    ada, bob = "ada" + "@" + "example.com", "bob" + "@" + "example.com"
    app.add("AXTextField", "To", ada)
    sess, brain, _ = live_session(tmp_path, [[{"action": "click", "label": "Reply"}],
                                             [{"action": "click", "label": "Reply", "element": 2},
                                              {"action": "type", "label": "To", "text": bob}],
                                             [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("reply to the second one, to bob")
    run_until_idle(sess)
    assert 'click -> not done: 2 elements show "Reply" ([1], [2]): add "element"' in brain.calls[1]["prompt"]
    assert app.targets[0] is app.elements[1] and app.elements[2].value == bob  # input found by its label


def calc_reply(check, plan, element):
    return [{"check": check, "complete": False, "next": plan}, {"action": "click", "element": element}]


def test_the_plan_net_on_the_two_kept_calc_runs(tmp_path):
    import json

    from wingman.memory import RunLog

    ids = calc_ids()
    app = Calculator()
    app.display, app.expr, app.pending = "5", "62×", None
    passes = [
        # keep15/02-calc-seed2, pass 5
        calc_reply("Display shows '62 × 5' - need to complete with 4 and equals", "Click 4, then Equals to get 3348",
                   ids["5"]),
        # keep14/14-calc-seed2, pass 5
        calc_reply("Display shows '62 × 5' - I've entered 62, multiply, and 5 so far. I need to click 4 then Equals "
                   "to complete 62 × 54.", "Click 4, then Equals, then verify result is 3348.", ids["5"]),
        # from the same logs: plans that agree with the number, and "Clear" that names no single element
        calc_reply("Display shows '62 ×'", "Click 5, then 4, then Equals", ids["5"]),
        calc_reply("Display shows 62 × 55. Need to clear and re-enter 62 × 54.",
                   "Click Clear, then enter 62 × 54 and verify result is 3348.", ids["All Clear"]),
        [{"action": "done", "summary": "x", "success": False}]]
    sess, brain, logs = live_session(tmp_path, passes, app)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("In Calculator, work out 62 times 54")
    run_until_idle(sess)
    said = f'click -> not done: you wrote element {ids["5"]}, which is "5", but your plan says 4: give the label'
    assert said in brain.calls[1]["prompt"] and said in brain.calls[2]["prompt"]
    assert app.pressed == ["5", "All Clear"]  # the two contradicted 5s were not pressed; the agreeing ones were
    checks = [json.loads(line) for line in (tmp_path / "run.jsonl").read_text().splitlines()
              if json.loads(line)["event"] == "plan_check"]
    assert [c["fired"] for c in checks] == [True, True, False, False]  # its hit rate, logged


def test_the_step_prompt_names_targets_by_label_within_its_budget():
    from wingman.live.protocol import live_system_prompt

    full, bare = live_system_prompt(True, 1000, 6, True, True), live_system_prompt(False, 0, 3)
    assert len(full) // 4 <= 520 and len(bare) // 4 <= 430
    assert '{"action": "click", "label": "Save"}' in full and '"element": N only if text is missing or shared' in full
    assert '"element": 12' not in full


# ---------------------------------------------------------------- a reply with a plan and no action


def wiki_page():
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXTextField", "Search Wikipedia")
    app.add("AXButton", "Search", handler=lambda a, action: a.add("AXHeading", "Apollo 11"))
    return app


WIKI_PASSES = [
    [{"check": "The main page is loaded; I need to search for Apollo 11.", "complete": False,
      "next": "Type 'Apollo 11' in the search field, then click Search"},
     {"action": "type", "label": "Search Wikipedia", "text": "Apollo 11"}],
    [{"check": "The search field has 'Apollo 11' typed in it. I need to click the Search button.", "complete": False,
      "next": "Click the Search button to find the Apollo 11 article."}],  # a plan, and no action line
    [{"action": "click", "label": "Search"}],
    [{"check": "The Apollo 11 article is open", "complete": True}]]


class StreamingClient:
    """The reactive brain's client: streams scripted replies and records each call's temperature and cap."""

    def __init__(self, passes, cut_on=()):
        from wingman.config import ModelProfile

        self.profile = ModelProfile(name="qwen4", provider="ollama", model="m", vision=False, think=False,
                                    max_tokens=300)
        self.passes, self.cut_on, self.calls, self.last_usage = list(passes), set(cut_on), [], None

    def stream(self, system, text, image_jpeg=None, cancel=None, *, stable="", temperature=None, max_tokens=None):
        import json

        from wingman.models import Usage

        self.calls.append({"temperature": temperature, "max_tokens": max_tokens or self.profile.max_tokens,
                           "prompt": f"{stable}\n\n{text}"})
        self.last_usage = Usage(output_tokens=50, finish="length" if len(self.calls) in self.cut_on else "stop")
        for line in self.passes.pop(0) if self.passes else []:
            yield json.dumps(line) + "\n"


class ClientBrain:
    """Like live/brains.ClientBrain: temperature and max_tokens per call, None = the profile's."""


    def __init__(self, client):
        self.client, self.profile = client, client.profile

    def stream(self, system, prompt, image, cancel, *, stable="", temperature=None, max_tokens=None):
        yield from self.client.stream(system, prompt, None, cancel, stable=stable, temperature=temperature,
                                      max_tokens=max_tokens)


def test_the_wikipedia_sequence_gets_a_nudge_naming_the_element_and_ends_without_a_routine(tmp_path):
    from fakes import FakeModel
    from wingman import author
    from wingman.memory import RunLog

    app = wiki_page()

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            return '{"complete": true, "evidence": "the Apollo 11 article"}' if len(app.elements) > 2 else \
                '{"complete": false, "missing": "not open"}'
        return '{"kind": "steps", "reason": "x"}' if system == author.TRIAGE_SYSTEM else '{"lessons": []}'

    coder = FakeModel([], name="coder")
    sess, _, logs = live_session(tmp_path, [], app, coder=coder, deliberate=FakeModel(judge))
    client = StreamingClient(WIKI_PASSES)
    sess.brain = ClientBrain(client)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    started = sess.clock()
    sess.submit_text("On this Wikipedia page, search for Apollo 11 and open its article")
    run_until_idle(sess)
    nudged = client.calls[2]["prompt"]
    assert ("YOUR LAST REPLY HAD NO ACTION LINE. Write the action for your plan now (your plan: Click the Search "
            'button to find the Apollo 11 article.), or {"action": "say", ...} if you cannot. The element for it is '
            '[2] Button "Search".') in nudged
    assert [c["temperature"] for c in client.calls] == [None, None, 0.7, None]  # only the nudged retry is warmer
    assert "NO ACTION LINE" not in client.calls[3]["prompt"]  # cleared once it acted
    assert sess.skills.last_score["success"] and coder.prompts == []  # no routine
    assert sess.clock() - started < 2.5  # the retry came at once, not after a 3 s wait for a change


def test_a_reply_cut_off_at_the_cap_is_logged_and_the_retry_gets_more_room(tmp_path):
    import json

    from wingman.memory import RunLog

    app = wiki_page()
    passes = [[{"check": "I need to click the Search button", "complete": False, "next": "Click Search"}],
              [{"action": "click", "label": "Search"}], [{"action": "done", "summary": "x", "success": False}]]
    sess, _, _ = live_session(tmp_path, [], app)
    client = StreamingClient(passes, cut_on={1})
    sess.brain = ClientBrain(client)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("search for it")
    run_until_idle(sess)
    assert [c["max_tokens"] for c in client.calls[:2]] == [300, 600] and client.profile.max_tokens == 300
    first = [json.loads(line) for line in (tmp_path / "run.jsonl").read_text().splitlines()
             if json.loads(line)["event"] == "pass"][0]
    assert first["finish"] == "length" and first["output_tokens"] == 50


def test_a_brain_without_the_per_call_keywords_still_works(tmp_path):
    app = wiki_page()
    sess, brain, _ = live_session(tmp_path, WIKI_PASSES[:3] + [[{"action": "done", "summary": "x", "success": False}]],
                                  app)  # ScriptedBrain.stream takes neither temperature nor max_tokens
    sess.submit_text("search for Apollo 11")
    run_until_idle(sess)
    assert "NO ACTION LINE" in brain.calls[2]["prompt"] and ("click", "Search", None) in app.log


def empty_document():
    """A new TextEdit document: the text area has no label and no value, beside the format bar's controls."""
    app = FakeApp(name="TextEdit")
    app.add("AXTextArea", "", "", x=546, y=441)
    app.add("AXCheckBox", "bold")
    app.add("AXPopUpButton", "typeface", "Helvetica")
    app.add("AXComboBox", "font size", "12")
    app.add("AXMenuBarItem", "TextEdit")
    return app


def test_an_empty_text_area_is_found_by_its_role_word(tmp_path):
    app = empty_document()
    reply = [{"action": "type", "label": "TextArea", "text": "one"}, {"action": "key", "keys": "enter"},
             {"action": "click", "label": "text area"}]
    sess, brain, _ = live_session(tmp_path, [reply, [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("Open TextEdit and write one word")
    run_until_idle(sess)
    area = app.elements[0]
    assert app.targets[0] is area and area.value == "one" and app.targets[-1] is area
    assert "no element shows" not in brain.calls[1]["prompt"]


def test_type_with_a_label_that_names_nothing_goes_to_the_one_text_input(tmp_path):
    app = FakeApp(name="TextEdit")
    app.add("AXTextArea", "", "")
    app.add("AXCheckBox", "bold")
    sess, brain, _ = live_session(tmp_path, [[{"action": "type", "label": "document body", "text": "one"}],
                                             [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("write one word")
    run_until_idle(sess)
    assert app.elements[0].value == "one"


def test_type_with_a_label_that_names_nothing_is_refused_among_two_inputs(tmp_path):
    app = FakeApp(name="Mail")
    app.add("AXTextField", "To", "")
    app.add("AXTextArea", "", "")
    sess, brain, _ = live_session(tmp_path, [[{"action": "type", "label": "document body", "text": "one"}],
                                             [{"action": "done", "summary": "x", "success": False}]], app)
    sess.submit_text("write one word")
    run_until_idle(sess)
    assert 'no element shows "document body"' in brain.calls[1]["prompt"]
    assert all(e.value == "" for e in app.elements)


class Document(FakeApp):
    """A TextEdit document whose keyboard focus is its text area: keys typed without a target land there."""

    def execute(self, action, point, pid=None, ref=None):
        area = self.elements[0]
        if action.kind == "type" and (ref is None or action.append):
            area.value += action.text
            ref = None
        elif action.kind == "key" and action.keys == "enter":
            area.value += "\n"
        else:
            return super().execute(action, point, pid, ref)
        self.log.append((action.kind, None, action.text or action.keys))


def test_the_same_line_typed_twice_in_one_reply_is_typed_twice(tmp_path):
    for label in ("", "TextArea"):  # into the focus, and into the document named by its role
        app = Document(name="TextEdit")
        app.add("AXTextArea", "", "")
        line = {"action": "type", "label": label, "text": "same words"}
        sess, _, logs = live_session(tmp_path / (label or "focus"),
                                     [[line, {"action": "key", "keys": "enter"}, line],
                                      [{"action": "done", "summary": "x", "success": False}]], app)
        sess.submit_text("write a two-line note saying same words")
        run_until_idle(sess)
        assert app.elements[0].value == "same words\nsame words", label
        assert not any("dropped a repeat" in line for line in logs)
