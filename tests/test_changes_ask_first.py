"""The gate (docs/working-window.md): in a window that is his, everything is a change except reading, scrolling and
waiting; the first change in a task to such a window is asked about once, for every kind of change and every caller
(all go through ActionRunner.run). Exemption comes only from acts; a no ends the task; anything that cannot be told
counts as his."""

import pytest

from test_working_window import TabRef, Windows, multi_session, run, session  # noqa: F401
from wingman.actions import Action
from wingman.live.yours import asked_shortcut
from wingman.perception import Element, Geometry

QUESTION = "I'm about to type “hi” into your open document in TextEdit. OK?"
PAGE = [("AXTextArea", "", "the plan"), ("AXButton", "Save", ""), ("AXLink", "Next", ""), ("AXButton", "blue", ""),
        ("AXButton", "", ""), ("AXCheckBox", "Bold", "0"), ("AXRadioButton", "Dark", "0"), ("AXPopUpButton", "", ""),
        ("AXMenuItem", "Close", ""), ("AXTextField", "Search", ""), ("AXStaticText", "", ""),
        ("AXButton", "Send", "")]


def _front_doc(tmp_path, passes=(), answer=True, request="summarise this document", bundle=None, kind="document"):
    app = Windows(name="TextEdit", pid=9, browser=False, bundle=bundle)
    app.window(1, "Secret plan.txt", page=PAGE, kind=kind)
    sess, brain, logs = session(tmp_path, list(passes), app)
    asked = []
    answers = iter(answer) if isinstance(answer, list) else None
    sess.runner.confirm = lambda d, r: asked.append(d) or (next(answers) if answers is not None else answer)
    run(sess, request)
    return sess, brain, logs, app, asked


def _in_task(sess):
    sess.task_active = True
    sess.skills._task()


def _obs(app, window=1):
    obs = app.observe(False, app.pid, window=window)
    obs.geometry = Geometry(800, 600, 800.0, 600.0, 0.0, 0.0)
    return obs


CHANGES = [
    (Action("type", element=1, text="hi"), "type “hi” into"),
    (Action("select", element=8, text="Bold"), "change a setting in"),
    (Action("adjust", element=8, dy=3), "change a setting in"),
    (Action("key", keys="cmd+v"), "paste into"),
    (Action("key", keys="cmd+s"), "save"),
    (Action("key", keys="cmd+w"), "close"),
    # cmd+q acts on every window of the app: its own question (test_app_wide_commands.py)
    (Action("key", keys="cmd+z"), "undo something in"),
    (Action("key", keys="cmd+x"), "cut from"),
    (Action("key", keys="cmd+r"), "reload"),
    (Action("key", keys="cmd+["), "go back in"),
    (Action("key", keys="return"), "press Return in"),
    (Action("key", keys="delete"), "delete something in"),
    # every other key or shortcut, the ones that only move, select, find or copy too
    *[(Action("key", keys=k), "make changes in") for k in (
        "space", "tab", "escape", "cmd+backspace", "cmd+t", "cmd+n", "cmd+down", "opt+up", "cmd+l", "cmd+2", "down",
        "up", "right", "shift+left", "pagedown", "end", "home", "cmd+f", "cmd+g", "cmd+shift+g", "cmd+a",
        "cmd+shift+a", "cmd+c", "cmd+shift+c", "cmd+shift+f", "cmd+`")],
    (Action("key_down", keys="a"), "make changes in"),
    (Action("key_up", keys="space"), "make changes in"),  # a web button activates on the release of Space
    (Action("click", element=2), "press “Save” in"),
    (Action("click", element=4), "press “blue” in"),
    (Action("click", element=5), "click a button in"),          # an unlabelled icon button
    (Action("click", element=6), "press “Bold” in"),            # a checkbox: its label, never its value
    (Action("click", element=7), "press “Dark” in"),            # a radio button
    (Action("click", element=8), "click a popupbutton in"),     # a pop-up menu
    (Action("click", element=9), "press “Close” in"),           # a menu item
    (Action("click", element=11), "click a statictext in"),
    (Action("click", element=3), "press “Next” in"),            # a link: "Delete account", "Unsubscribe" are links
    (Action("click", element=1), "click a textarea in"),        # focusing a text field
    (Action("click", element=10), "press “Search” in"),
    (Action("right_click", element=2), "press “Save” in"),
    (Action("double_click", element=2), "press “Save” in"),
    (Action("click", x=30, y=30), "click in"),
    (Action("click_at", x=700, y=500), "click in"),
]


@pytest.mark.parametrize("action, verb", CHANGES, ids=[f"{a.kind}-{a.keys or a.element or a.x}" for a, v in CHANGES])
def test_every_action_but_reading_scrolling_and_waiting_is_a_change_asked_about_once(tmp_path, action, verb):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    assert asked == []  # reading it asked nothing
    _in_task(sess)
    out = sess.runner.run(action, _obs(app))
    if action.kind == "key" and asked_shortcut(action.keys):
        verb = f"press {asked_shortcut(action.keys)} in"  # off yours.ALLOWED_KEYS: named as it is
    assert asked == [f"I'm about to {verb} your open document in TextEdit. OK?"], out  # one card, risky or not
    assert not out.startswith("not done: he said no")  # yes: it went on (to the executor and its other checks)
    sess.runner.run(Action("type", element=1, text="more"), _obs(app))
    sess.runner.run(Action("key", keys="down"), _obs(app))
    assert len(asked) == 1  # once per window: the yes covers everything after it


@pytest.mark.parametrize("action", [Action("scroll", dy=-3), Action("wait", seconds=0)])
def test_reading_scrolling_and_waiting_are_not_asked_about(tmp_path, action):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    sess.runner.run(action, _obs(app))
    sess.runner.scroll_to(_obs(app).elements[10], _obs(app))  # AXScrollToVisible: a scroll
    assert asked == []


def test_a_no_ends_the_task_with_one_plain_sentence_and_changes_nothing(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"},
                                                           {"action": "click", "element": 2}]],
                                               answer=False, request="add a line to this document")
    assert asked == [QUESTION] and app.wins[1]["els"][0].value == "the plan" and app.log == []
    assert not sess.task_active and 1 in sess.working.refused
    ends = [line for line in logs if line.startswith(("💬", "🛑", "✅", "🪟"))]
    assert ends == ["💬 OK, I didn't change anything in your open document in TextEdit. You can ask me to do it in a "
                    "new document instead."]
    assert not any("Where should I do this" in line or "shows no window" in line for line in logs)


def test_a_no_is_refused_at_every_layer_even_for_a_window_the_task_may_use(tmp_path):
    """The reviewer's r11 #1, adapted (a no now ends the task): a window in ww.refused gets nothing, even though it
    is in ww.mine, from the gate and from the guard, by a key with no element too."""
    sess, brain, logs, app, asked = _front_doc(tmp_path, request="Open TextEdit and write hi")
    assert sess.working.number == 2 and 2 in sess.working.made
    _in_task(sess)
    sess.working.mine.add(1)
    sess.working.refused.add(1)
    app.focus = 1  # he clicked into the window he said no to
    before = len(app.log)
    out = sess.runner.run(Action("key", keys="cmd+v"), _obs(app, 2))
    assert out.startswith("not done") and app.log[before:] == [] and asked == []
    assert "said no" in sess._guard_pages(Action("key", keys="cmd+v"), None, _obs(app, 2))
    assert sess._gate_question(Action("type", element=1, text="x"), None, _obs(app, 1))[0] == "refused"


def test_a_yes_covers_that_window_for_this_task_only(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}],
                                                          [{"action": "done", "summary": "ok", "success": True}],
                                                          [{"action": "type", "element": 1, "text": "again"}],
                                                          [{"action": "done", "summary": "ok", "success": True}]],
                                               request="add a line to this document")
    assert asked == [QUESTION] and app.wins[1]["els"][0].value == "hi"
    run(sess, "now add another line")  # a follow-up: the same place, never the yes
    assert asked == [QUESTION, QUESTION.replace("“hi”", "“again”")]


def test_the_text_brain_and_the_instant_table_are_held_to_it(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"},
                                                           {"action": "click", "element": 4}]],
                                               request="press the button that says blue")
    assert asked == [QUESTION]  # one question for the window: the yes covered the click too
    sess, brain, logs, app, asked = _front_doc(tmp_path / "instant", request="click Save")
    assert asked == ["I'm about to press “Save” in your open document in TextEdit. OK?"]


@pytest.mark.parametrize("request_", [
    "add a line to this document", "type here: hi", "In TextEdit, add a line", "click the blue button",
    "write hi in the open TextEdit document", "the current document: add hi", "my Secret plan document: add hi",
    'in the "Secret plan" window, add a line', "in Secret plan.txt, add a line", 'add hi to "Secret plan"',
    "Secret plan: add hi", "In Secret plan, add hi", "tell Bob that Secret plan.txt is ready",
    "replace Secret plan.txt with Public plan.txt", "use it and add hi", "yes, add hi here",
    "the window in front, add hi", "do the same here", "continue"])
def test_words_never_exempt_a_window_quotes_and_file_names_included(tmp_path, request_):
    """A2: "this document", "here", a UI instruction, a name in quotes or a file name, "use it" as words: none is an
    act; the gate asks at the first change."""
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]] * 2,
                                               request=request_, answer=False)
    assert app.wins[1]["els"][0].value == "the plan", request_
    assert 1 not in sess.working.pointed


def test_a_harness_pin_and_watch_me_are_pointing(tmp_path):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Secret plan.txt", page=PAGE, kind="document")
    sess, brain, logs = session(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    sess.pin_target = 9
    run(sess, "write hi")
    assert asked == [] and app.wins[1]["els"][0].value == "hi"
    sess2, _, _ = session(tmp_path / "w", [], app)
    sess2.task_active = True
    sess2._point_at_front("you showed me how")
    assert 1 in sess2.working.pointed


def _stocks(tmp_path, answers):
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Secret plan.txt", page=PAGE, kind="document")
    stocks = Windows(name="Stocks", pid=90, browser=False, bundle="com.apple.stocks")
    stocks.window(2, "Stocks", page=[("AXTextField", "Search", ""), ("AXButton", "Add", "")], kind="")
    sess, brain, logs = multi_session(tmp_path, [[{"action": "type", "element": 1, "text": "AAPL"}],
                                                 [{"action": "click", "label": "Add"}],
                                                 [{"action": "done", "summary": "ok", "success": True}]],
                                      textedit, stocks)
    asked, it = [], iter(answers)

    def confirm(d, r):
        asked.append(d)
        return next(it)
    confirm.asks_him = True
    sess.runner.confirm = confirm
    run(sess, "in Stocks, add Apple")
    return sess, stocks, asked


def test_his_yes_to_use_its_window_carries_over_to_the_gate(tmp_path):
    sess, stocks, asked = _stocks(tmp_path, [True])
    assert asked == ["I haven't worked in Stocks before. Use its window?"]
    assert 2 in sess.working.pointed and ("type", "Search", "AAPL") in stocks.log
    sess, stocks, asked = _stocks(tmp_path, [True])  # remembered from before: not chosen in this task, so asked
    assert asked == ["I'm about to type “AAPL” into your open window in Stocks. OK?"]


def test_an_apps_name_ending_in_s_is_written_one_way(tmp_path):
    from wingman.live.place import whose

    assert (whose("Stocks"), whose("Notes"), whose("TextEdit")) == ("Stocks'", "Notes'", "TextEdit's")
    sess, stocks, asked = _stocks(tmp_path, [False])
    assert not sess.task_active and stocks.log == []


def test_a_window_the_task_made_and_an_exempt_tool_are_changed_without_asking(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]],
                                               request="Open TextEdit and write hi")
    assert asked == [] and sess.working.number == 2 and app.wins[2]["els"][0].value == "hi"
    assert app.wins[1]["els"][0].value == "the plan"
    calc = Windows(name="Calculator", pid=11, browser=False)
    calc.window(1, "Calculator", page=[("AXButton", "2", "")], kind="")
    sess, brain, logs = session(tmp_path / "calc", [[{"action": "key", "keys": "2"}]], calc)
    seen = []
    sess.runner.confirm = lambda d, r: seen.append(d) or True
    run(sess, "In Calculator, work out 2 plus 2")  # its main window, adopted, not pointed at: an exempt tool
    assert seen == [] and ("key", None, "2") in calc.log


@pytest.mark.parametrize("role", ["dialog", "sheet"])
def test_an_exempt_tools_panel_or_sheet_is_his(tmp_path, role):
    """The reviewer's r11: Calculator's Save Tape As… panel can overwrite any file of his."""
    calc = Windows(name="Calculator", pid=11, browser=False, bundle="com.apple.calculator")
    calc.window(1, "Calculator", page=[("AXButton", "2", "")], kind="")
    real = calc.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "key" and action.keys == "cmd+shift+s":
            calc.window(5, "Save", page=[("AXTextField", "Save As:", "notes.txt"), ("AXButton", "Replace", "")],
                        kind="", role=role, parent=1 if role == "sheet" else None)
            calc.focus = 5
        return out

    calc.execute = execute
    sess, brain, logs = session(tmp_path, [[{"action": "key", "keys": "cmd+shift+s"}],
                                           [{"action": "click", "label": "Replace"}]], calc)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    run(sess, "In Calculator, save the tape")
    assert sess.working.number == 5 and asked == ["I'm about to press “Replace” in your open window “Save” in "
                                                  "Calculator. OK?"]
    assert ("click", "Replace", None) not in calc.log


@pytest.mark.parametrize("bundle", ["com.apple.iCal", "com.apple.reminders", "com.apple.AddressBook",
                                    "com.apple.Photos", "com.apple.finder", "com.tinyspeck.slackmacgap",
                                    "com.example.Tool"])
def test_every_app_but_the_short_list_holds_his_content_even_with_no_document(tmp_path, bundle):
    sess, brain, logs, app, asked = _front_doc(tmp_path, bundle=bundle, kind="")
    _in_task(sess)
    sess.runner.run(Action("click", element=2), _obs(app))
    assert asked == ["I'm about to press “Save” in your open window in TextEdit. OK?"]


def test_a_window_he_opened_during_the_task_is_his_and_named_by_its_title(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    app.window(3, "Other.txt", page=PAGE, kind="document")  # he opened it meanwhile: not made by the task
    app.focus = 3
    sess.working.number = None
    sess._reestablish_target("you said resume", consented=True)  # resumed in it: not pointing
    assert sess.working.number == 3 and 3 not in sess.working.pointed
    sess.runner.run(Action("type", element=1, text="hi"), _obs(app, 3))
    assert asked == ["I'm about to type “hi” into your open document “Other.txt” in TextEdit. OK?"]  # several windows


def test_what_cannot_be_told_counts_as_his(tmp_path):
    """Fail closed: a content() that raises, no window number, a withheld window, an unreadable bundle or role:
    each asks."""
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    desk = sess.desktop

    def boom(*a):
        raise RuntimeError("cannot read")

    desk.windows, desk.content = boom, boom
    sess.runner.run(Action("type", element=1, text="hi"), _obs(app))
    assert asked == [QUESTION]  # content() raised: "document"
    sess.working.confirmed.clear()
    obs = _obs(app)
    obs.window = None
    sess.working.number = None
    desk.focused = lambda pid: None
    sess.runner.run(Action("key", keys="cmd+s"), obs)
    sess.runner.run(Action("key", keys="cmd+s"), obs)
    assert asked[1:] == ["I'm about to save your open window in TextEdit. OK?"] * 2  # no number: asked every time
    sess.working.withheld, sess.working.pid = True, app.pid
    sess.runner.run(Action("click_at", x=5, y=5), _obs(app))
    assert asked[-1] == "I'm about to click in your open window in TextEdit. OK?"
    desk.bundle = boom
    sess._forget_now()
    sess.working.withheld = False
    sess.working.number = 1
    sess.runner.run(Action("click", element=2), _obs(app))
    assert asked[-1].startswith("I'm about to press “Save”")


def test_an_exempt_tool_whose_window_role_cannot_be_read_is_his(tmp_path):
    calc = Windows(name="Calculator", pid=11, browser=False, bundle="com.apple.calculator")
    calc.window(1, "Calculator", page=[("AXButton", "2", "")], kind="")
    sess, brain, logs = session(tmp_path, [], calc)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    run(sess, "In Calculator, work out 2 plus 2")
    _in_task(sess)
    sess.desktop.role = lambda pid, n: (_ for _ in ()).throw(LookupError("not found"))
    sess._forget_now()
    sess.runner.run(Action("click", element=1), _obs(calc))
    assert asked == ["I'm about to press “2” in your open window in Calculator. OK?"]


def test_the_engines_own_new_window_command_passes_but_the_same_key_from_a_brain_asks(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, request="Open TextEdit and write hi")
    assert asked == [] and ("key", None, "cmd+n") in app.log  # its own place, nothing of his the target
    sess, brain, logs, app, asked = _front_doc(tmp_path / "b")
    _in_task(sess)
    sess.runner.run(Action("key", keys="cmd+n"), _obs(app, 1))  # the brain, in his window
    assert asked == ["I'm about to press cmd+n in your open document in TextEdit. OK?"]


def test_a_dry_run_says_where_the_gate_would_ask(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    sess.runner.mode = "dry_run"
    out = sess.runner.run(Action("type", element=1, text="hi"), _obs(app))
    assert asked == [] and QUESTION in out


def test_no_answer_ends_the_task_without_refusing_the_window(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, answer=None)
    _in_task(sess)
    out = sess.runner.run(Action("type", element=1, text="hi"), _obs(app))
    assert out.startswith("not done") and 1 not in sess.working.refused and not sess.task_active
    assert app.wins[1]["els"][0].value == "the plan"
    assert any(line.startswith("💬 I didn't get an answer, so I didn't change anything") for line in logs)


@pytest.mark.parametrize("name, bundle", [("Finder", "com.apple.finder"), ("Terminal", "com.apple.Terminal"),
                                          ("iTerm2", "com.googlecode.iterm2"), ("Mail", "com.apple.mail")])
def test_a_new_finder_terminal_iterm_or_mail_window_of_its_own_still_asks(tmp_path, name, bundle):
    """End to end: its own cmd+n makes the window, but it shows his files, his shell or sends as him (MADE_BUT_HIS:
    never "made"), so typing there asks."""
    app = Windows(name=name, pid=9, browser=False, bundle=bundle)
    app.window(1, "his", page=[("AXTextArea", "", "his")], kind="document")
    sess, brain, logs = session(tmp_path, [[{"action": "type", "element": 1, "text": "mv ~/Documents /tmp"}]], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    sess.apps = lambda: [name]
    run(sess, f"open {name} and write hello")
    assert ("key", None, "cmd+n") in app.log and sess.working.number == 2 and 2 not in sess.working.made
    assert asked and asked[0].startswith("I'm about to type “mv ~/Documents /tmp” into") and app.wins[2]["els"][0].value == ""


def test_a_key_or_menu_item_with_no_element_is_judged_by_the_window_with_the_keyboard(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, request="Open TextEdit and write hi")
    assert sess.working.number == 2
    _in_task(sess)
    app.focus = 1  # he clicked into his own document
    obs = _obs(app, 2)
    obs.elements.append(Element(99, "AXMenuItem", "Paste and Match Style", "", 10, 10, 50, 10))
    sess.runner.run(Action("click", element=99), obs)
    assert asked and "Paste and Match Style" in asked[0] and "“Secret plan.txt”" in asked[0]
    assert sess._landing(Action("key", keys="cmd+v"), None, _obs(app, 2), app.pid) == 1
    sess.desktop.focused = lambda pid: None  # cannot be told: his
    assert sess._landing(Action("key", keys="cmd+v"), None, _obs(app, 2), app.pid) is None


def test_a_click_by_position_is_a_change_whatever_element_the_read_shows_there(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    sess.runner.run(Action("click", x=60, y=130), _obs(app))  # over the link "Next" in the read
    assert asked == ["I'm about to click in your open document in TextEdit. OK?"]


# ---------------------------------------------------------------- A4: in a browser the yes is for the tab in front

class ClosingTabs(Windows):
    """cmd+w closes the selected tab; the next one is selected (as browsers do)."""

    def execute(self, action, point, pid=None, ref=None):
        super().execute(action, point, pid, ref)
        if action.kind == "key" and (action.keys or "").replace(" ", "").lower() == "cmd+w":
            w = self.wins[self.focus]
            if w["selected"] in w["tabs"]:
                i = w["tabs"].index(w["selected"])
                w["tabs"].remove(w["selected"])
                w["selected"] = w["tabs"][min(i, len(w["tabs"]) - 1)] if w["tabs"] else None


def _budget_tabs(tmp_path, passes=()):
    app = ClosingTabs()
    app.window(1, "Budget", page=[("AXButton", "Save", "")], tabs=["Budget", "Inbox - Gmail", "Bank"],
               selected="Budget")
    sess, brain, logs = session(tmp_path, list(passes), app)
    return sess, app


def test_closing_the_tab_he_named_asks_again_before_closing_his_next_tab(tmp_path):
    """The reviewer's r11 #4, adapted: 'close the "Budget" tab' asks (quotes point at nothing); the yes is for the
    Budget tab, so a second cmd+w, now landing on his Gmail tab, asks again; he says no: Gmail stays."""
    sess, app = _budget_tabs(tmp_path)
    run(sess, 'close the "Budget" tab')
    _in_task(sess)
    asked, answers = [], iter([True, False])
    sess.runner.confirm = lambda d, r: asked.append(d) or next(answers)
    sess.runner.run(Action("key", keys="cmd+w"), _obs(app))
    sess.runner.run(Action("key", keys="cmd+w"), _obs(app))
    titles = [t.title for t in app.wins[1]["tabs"]]
    assert len(asked) == 2 and "Inbox - Gmail" in titles and "Budget" not in titles


def test_a_yes_for_the_page_in_front_does_not_close_the_tab_he_switched_to_while_the_card_was_up(tmp_path):
    sess, app = _budget_tabs(tmp_path)
    run(sess, "summarise this page")
    _in_task(sess)
    gmail = app.wins[1]["tabs"][1]

    def switch_then_allow(d, r):
        app.wins[1]["selected"] = gmail  # he looked at another tab while the card was up, then clicked Allow
        return True

    sess.runner.confirm = switch_then_allow
    out = sess.runner.run(Action("key", keys="cmd+w"), _obs(app))
    assert "Inbox - Gmail" in [t.title for t in app.wins[1]["tabs"]] and "tab in front changed" in out
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or False
    sess.runner.run(Action("key", keys="cmd+w"), _obs(app))  # the next change, on the Gmail tab: asked again
    assert len(asked) == 1 and "Inbox - Gmail" in [t.title for t in app.wins[1]["tabs"]]


# ---------------------------------------------------------------- A6: one card for the gate and a risky label

def test_a_risky_label_in_his_window_is_one_plain_card(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    sess.runner.run(Action("click", element=12), _obs(app))
    assert asked == ["I'm about to press “Send” in your open document in TextEdit. OK?"]
    assert ("click", "Send", None) in app.log


def test_a_risky_label_in_a_window_the_task_made_is_still_asked_in_plain_words(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, request="Open TextEdit and write hi")
    _in_task(sess)
    app.wins[2]["els"].append(Element(0, "AXButton", "Send", "", 20, 100, 60, 20))
    sess.runner.run(Action("click", element=2), _obs(app, 2))
    assert asked == ["I'm about to press “Send” in TextEdit. OK?"]
    assert not any("element [" in q for q in asked)


# ---------------------------------------------------------------- A5: what the task made

def _made_then(tmp_path, role="standard", kind="", parent=None, raises=False):
    """Its own new TextEdit document (made), then its own action opens window 7."""
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Secret plan.txt", page=PAGE, kind="document")
    real = app.execute

    def execute(action, point, pid=None, ref=None):
        out = real(action, point, pid, ref)
        if action.kind == "key" and action.keys == "cmd+shift+s":
            app.window(7, "Save", x=100, page=[("AXTextField", "Save As", "")], kind=kind, role=role,
                       parent=parent)
            app.focus = 7
        return out

    app.execute = execute
    sess, brain, logs = session(tmp_path, [[{"action": "key", "keys": "cmd+shift+s"}],
                                           [{"action": "type", "element": 1, "text": "x"}],
                                           [{"action": "done", "summary": "ok", "success": True}]], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    if raises:
        real_content = sess.desktop.content
        sess.desktop.content = lambda pid, n: (_ for _ in ()).throw(LookupError("x")) if n == 7 else \
            real_content(pid, n)
    run(sess, "Open TextEdit and write hi")
    return sess, app, asked


def test_a_sheet_of_its_own_window_and_a_bare_window_of_the_same_app_are_the_tasks(tmp_path):
    sess, app, asked = _made_then(tmp_path / "sheet", role="sheet", parent=2)
    assert 7 in sess.working.appeared and asked == [] and app.wins[7]["els"][0].value == "x"
    sess, app, asked = _made_then(tmp_path / "bare")
    assert 7 in sess.working.appeared and asked == []


@pytest.mark.parametrize("case", ["dialog", "document", "raises", "sheet of his"])
def test_a_panel_a_document_or_what_cannot_be_read_that_appears_is_his(tmp_path, case):
    """M23: a window whose content() raises is his, not "holds nothing"."""
    sess, app, asked = _made_then(tmp_path, role={"dialog": "dialog", "sheet of his": "sheet"}.get(case, "standard"),
                                  kind="document" if case == "document" else "", raises=case == "raises",
                                  parent=1 if case == "sheet of his" else None)
    assert sess.working.number == 7 and 7 not in sess.working.appeared
    assert asked == ["I'm about to type “x” into your open " + ("document" if case in ("document", "raises") else
                                                             "window") + " “Save” in TextEdit. OK?"]


def test_nothing_that_appears_in_an_app_where_it_made_nothing_is_the_tasks(tmp_path):
    """The reviewer's r11 #5: a model's cmd+n in Finder opens a window holding no document: still his."""
    app = Windows(name="Finder", pid=9, browser=False, bundle="com.apple.finder")
    app.window(1, "Documents", page=[("AXButton", "Budget.xlsx", "")], kind="")
    sess, brain, logs = session(tmp_path, [[{"action": "key", "keys": "cmd+n"}],
                                           [{"action": "type", "element": 1, "text": "rm"}]], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    run(sess, "in Finder, show my downloads")
    assert 2 not in sess.working.appeared and len(asked) == 2
