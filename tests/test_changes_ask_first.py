"""G1/G2: whatever the request said, the first change in a task to a window the task did not make and he did not
point at by an act is confirmed first, once per window and task, for every kind of change and every caller (all go
through ActionRunner.run). Exemption comes only from acts; anything that cannot be told counts as his."""

import pytest

from test_working_window import Windows, run, session  # noqa: F401
from wingman.actions import Action
from wingman.perception import Geometry

QUESTION = "I'm about to type into your open document in TextEdit. OK?"
PAGE = [("AXTextArea", "", "the plan"), ("AXButton", "Save", ""), ("AXLink", "Next", ""), ("AXButton", "blue", ""),
        ("AXButton", "", ""), ("AXCheckBox", "", "0"), ("AXRadioButton", "", "0"), ("AXPopUpButton", "", ""),
        ("AXMenuItem", "Close", ""), ("AXTextField", "Search", ""), ("AXStaticText", "", "")]


def _front_doc(tmp_path, passes=(), answer=True, request="summarise this document", bundle=None, kind="document"):
    app = Windows(name="TextEdit", pid=9, browser=False, bundle=bundle)
    app.window(1, "Secret plan.txt", page=PAGE, kind=kind)
    sess, brain, logs = session(tmp_path, list(passes), app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or answer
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
    (Action("type", element=1, text="hi"), "type into"),
    (Action("select", element=8, text="Bold"), "change a setting in"),
    (Action("adjust", element=8, dy=3), "change a setting in"),
    (Action("key", keys="cmd+v"), "paste into"),
    (Action("key", keys="cmd+s"), "save"),
    (Action("key", keys="cmd+w"), "close"),
    (Action("key", keys="cmd+q"), "quit the app with"),
    (Action("key", keys="cmd+z"), "undo something in"),
    (Action("key", keys="cmd+x"), "cut from"),
    (Action("key", keys="cmd+r"), "reload"),
    (Action("key", keys="cmd+["), "go back in"),
    (Action("key", keys="return"), "press return in"),
    (Action("key", keys="delete"), "press delete in"),
    (Action("key", keys="space"), "press space in"),
    (Action("key", keys="tab"), "press tab in"),
    (Action("key", keys="escape"), "press escape in"),
    (Action("key", keys="cmd+backspace"), "press cmd+backspace in"),
    (Action("key", keys="cmd+t"), "press cmd+t in"),
    (Action("key", keys="cmd+n"), "press cmd+n in"),
    (Action("key_down", keys="a"), "press a in"),
    (Action("key", keys="cmd+down"), "press cmd+down in"),     # opens the selected file in Finder
    (Action("key", keys="opt+up"), "press opt+up in"),         # moves a line in an editor
    (Action("key", keys="cmd+l"), "press cmd+l in"),           # makes an alias in Finder
    (Action("key", keys="cmd+2"), "press cmd+2 in"),           # a Finder window's view
    (Action("click", element=2), "press “Save” in"),
    (Action("click", element=4), "press “blue” in"),
    (Action("click", element=5), "click a button in"),          # an unlabelled icon button
    (Action("click", element=6), "press “0” in"),               # a checkbox
    (Action("click", element=7), "press “0” in"),               # a radio button
    (Action("click", element=8), "click a popupbutton in"),     # a pop-up menu
    (Action("click", element=9), "press “Close” in"),           # a menu item
    (Action("click", element=11), "click a statictext in"),
    (Action("right_click", element=2), "press “Save” in"),
    (Action("double_click", element=2), "press “Save” in"),
    (Action("click", x=30, y=30), "click in"),
    (Action("click_at", x=700, y=500), "click in"),
]


@pytest.mark.parametrize("action, verb", CHANGES, ids=[f"{a.kind}-{v}" for a, v in CHANGES])
def test_every_kind_of_change_to_a_window_he_did_not_point_at_is_confirmed_once(tmp_path, action, verb):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    assert asked == []  # reading it asked nothing
    _in_task(sess)
    out = sess.runner.run(action, _obs(app))
    assert asked[:1] == [f"I'm about to {verb} your open document in TextEdit. OK?"], out
    assert not out.startswith("not done: he said no")  # yes: it went on (to the executor and its other checks)
    asked[1:] = []  # a risky key or label is also asked about as before (cmd+backspace, Close)
    sess.runner.run(Action("type", element=1, text="more"), _obs(app))
    assert len(asked) == 1  # once per window


@pytest.mark.parametrize("action", [
    Action("scroll", dy=-3), Action("key", keys="down"), Action("key", keys="shift+left"),
    Action("key", keys="pagedown"), Action("key", keys="cmd+f"),
    Action("key", keys="cmd+c"), Action("key", keys="cmd+a"),
    Action("click", element=3),  # a link
    Action("click", element=1), Action("click", element=10),  # focusing a text field
    Action("key_up", keys="a"), Action("wait", seconds=0)])
def test_what_changes_nothing_is_not_asked_about(tmp_path, action):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    sess.runner.run(action, _obs(app))
    assert asked == []


def test_no_refuses_that_window_for_the_rest_of_the_task_and_never_offers_it_again(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, answer=False)
    _in_task(sess)
    out = sess.runner.run(Action("type", element=1, text="hi"), _obs(app))
    assert out.startswith("not done: he said no") and asked == [QUESTION]
    assert app.wins[1]["els"][0].value == "the plan" and sess.working.withheld and sess.control.paused.is_set()
    where = [line for line in logs if line.startswith("🪟 Where should I do this?")]
    assert where and "window in front" not in where[-1]  # not offered again
    sess.runner.confirm = lambda d, r: asked.append(d) or True
    out = sess.runner.run(Action("click", element=2), _obs(app))  # any later change there: refused, never asked
    assert out.startswith("not done") and asked == [QUESTION]
    run(sess, "the window in front")  # nor taken when he names it
    assert sess.working.withheld and 1 not in sess.working.pointed
    run(sess, "continue")  # nor by resuming
    assert sess.working.withheld and app.wins[1]["els"][0].value == "the plan"


def test_a_yes_covers_that_window_for_this_task_only(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}],
                                                          [{"action": "done", "summary": "ok", "success": True}],
                                                          [{"action": "type", "element": 1, "text": "again"}],
                                                          [{"action": "done", "summary": "ok", "success": True}]],
                                               request="add a line to this document")
    assert asked == [QUESTION] and app.wins[1]["els"][0].value == "hi"
    run(sess, "now add another line")  # a follow-up: the same place, never the yes
    assert asked == [QUESTION, QUESTION]


def test_the_text_brain_and_the_instant_table_are_held_to_it(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"},
                                                           {"action": "click", "element": 4}]],
                                               request="press the button that says blue")
    assert asked == [QUESTION]  # one question for the window: the yes covered the click too
    sess, brain, logs, app, asked = _front_doc(tmp_path / "instant", request="click Save")
    assert asked == ["I'm about to press “Save” in your open document in TextEdit. OK?"]


@pytest.mark.parametrize("request_", ["add a line to this document", "type here: hi", "In TextEdit, add a line",
                                      "Open TextEdit and write hello from here", "click the blue button",
                                      "write hi in the open TextEdit document", "the current document: add hi",
                                      "my Secret plan document: add hi"])
def test_words_never_exempt_a_window_from_asking(tmp_path, request_):
    """G1: "this document", "here", a UI instruction, a name not in quotes: none is an act of pointing."""
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]],
                                               request=request_, answer=False)
    assert app.wins[1]["els"][0].value == "the plan", request_
    assert 1 not in sess.working.pointed


@pytest.mark.parametrize("request_", ['in the "Secret plan" window, add a line', "in Secret plan.txt, add a line"])
def test_a_window_titled_with_a_name_he_gave_in_quotes_or_as_a_file_is_changed_without_asking(tmp_path, request_):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]],
                                               request=request_)
    assert asked == [] and app.wins[1]["els"][0].value == "hi" and sess.working.pointed == {1}


def test_choosing_the_window_in_front_when_asked_is_pointing(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, [[{"action": "type", "element": 1, "text": "hi"}]],
                                               request="write a poem")
    run(sess, "2")
    assert asked == [] and app.wins[1]["els"][0].value == "hi"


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


@pytest.mark.parametrize("bundle", ["com.apple.iCal", "com.apple.reminders", "com.apple.AddressBook",
                                    "com.apple.Photos", "com.apple.finder", "com.tinyspeck.slackmacgap",
                                    "com.example.Tool"])
def test_every_app_but_the_short_list_holds_his_content_even_with_no_document(tmp_path, bundle):
    sess, brain, logs, app, asked = _front_doc(tmp_path, bundle=bundle, kind="")
    _in_task(sess)
    sess.runner.run(Action("click", element=2), _obs(app))
    assert asked == ["I'm about to press “Save” in your open window in TextEdit. OK?"]


def test_a_window_he_opened_during_the_task_is_his(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    app.window(3, "Other.txt", page=PAGE, kind="document")  # he opened it meanwhile: not made by the task (D5)
    app.focus = 3
    sess.working.number = None
    sess._reestablish_target("you said resume", consented=True)  # resumed in it: not pointing
    assert sess.working.number == 3 and 3 not in sess.working.pointed
    sess.runner.run(Action("type", element=1, text="hi"), _obs(app, 3))
    assert asked == [QUESTION]


def test_what_cannot_be_told_counts_as_his(tmp_path):
    """Fail closed (G2): an unreadable window list, a content() that raises, no window number, a withheld window,
    an unreadable bundle: each asks."""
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
    sess.working.withheld = False
    sess.working.number = 1
    sess.runner.run(Action("click", element=2), _obs(app))
    assert asked[-1].startswith("I'm about to press “Save”")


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


def test_a_timeout_is_not_a_no(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, answer=None)
    _in_task(sess)
    out = sess.runner.run(Action("type", element=1, text="hi"), _obs(app))
    assert out.startswith("not done: no answer") and 1 not in sess.working.refused
    assert app.wins[1]["els"][0].value == "the plan"


# ---------------------------------------------------------------- the independent review's holes

def test_a_quoted_word_to_change_or_count_points_at_nothing():
    from wingman.live.where import exact_names

    for request_ in ['In TextEdit change "Secret" to "Public"', 'Fix the typo "teh"', 'Count how many times "the" '
                     'appears']:
        assert exact_names(request_) == [], request_
    assert exact_names('in the "Secret plan" window, add a line') == ["Secret plan"]


def test_a_pointed_title_must_be_the_whole_title():
    from wingman.live.place import title_is

    assert title_is("Secret plan.txt", ["Secret plan"]) and title_is("Secret plan.txt", ["secret plan.txt"])
    assert not title_is("Secret plan.txt", ["Secret"]) and not title_is("The news", ["the"])


@pytest.mark.parametrize("bundle", ["com.apple.finder", "com.apple.Terminal", "com.apple.mail"])
def test_a_new_finder_terminal_or_mail_window_of_its_own_still_asks(tmp_path, bundle):
    sess, brain, logs, app, asked = _front_doc(tmp_path, bundle=bundle, request="summarise this document")
    _in_task(sess)
    sess.working.made.add(1)  # as if its own cmd+n had made it: it still shows his files, shell or sends as him
    sess.runner.run(Action("type", element=1, text="mv ~/Documents /tmp"), _obs(app))
    assert asked and asked[0].startswith("I'm about to type into")


def test_a_menu_item_is_judged_by_the_window_with_the_keyboard(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path, request="Open TextEdit and write hi")
    assert sess.working.number == 2
    _in_task(sess)
    app.focus = 1  # he clicked into his own document
    obs = _obs(app, 2)
    from wingman.perception import Element

    obs.elements.append(Element(99, "AXMenuItem", "Paste and Match Style", "", 10, 10, 50, 10))
    sess.runner.run(Action("click", element=99), obs)
    assert asked and "Paste and Match Style" in asked[0]


def test_a_click_by_position_is_a_change_whatever_element_the_read_shows_there(tmp_path):
    sess, brain, logs, app, asked = _front_doc(tmp_path)
    _in_task(sess)
    sess.runner.run(Action("click", x=60, y=130), _obs(app))  # over the link "Next" in the read
    assert asked == ["I'm about to click in your open document in TextEdit. OK?"]
