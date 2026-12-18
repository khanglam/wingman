"""A7: held keys (a script's or the Reactive Model's) go through the gate with no blocking wait and no fresh
Accessibility read per key: which window has the keyboard (and its front tab) is read at most every FOCUS_TTL_S, and
again after any decision; a focus that cannot be read lets held keys go only into an exempt window focused at the
last read that could tell."""

from test_working_window import TabRef, Windows, run, session  # noqa: F401
from wingman.actions import Action
from wingman.live.yours import FOCUS_TTL_S
from wingman.perception import Observation


class Counting:
    """The desktop, counting its calls by name."""

    def __init__(self, inner):
        self.inner, self.calls = inner, {}

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if not callable(attr):
            return attr

        def counted(*a, **k):
            self.calls[name] = self.calls.get(name, 0) + 1
            return attr(*a, **k)
        return counted


def _reaction(tmp_path, answer=True):
    app = Windows(name="Google Chrome", pid=42)
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], tabs=["Reaction"], selected="Reaction")
    sess, brain, logs = session(tmp_path, [], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or answer
    run(sess, "summarise this page")
    sess.task_active = True
    sess.skills._task()
    sess.desktop = Counting(sess.desktop)
    return sess, app, asked


def _keys(sess, n, step=0.005):
    """n held keys as world._held_key sends them (an empty read of the app), the clock moving `step` per key."""
    outs = []
    for _ in range(n):
        outs.append(sess.runner.run(Action("key_down", keys="space"), Observation("Google Chrome", [], pid=42)))
        sess.clock.now += step
    return outs


def test_2000_held_keys_read_the_focused_window_about_every_quarter_second(tmp_path):
    sess, app, asked = _reaction(tmp_path)
    outs = _keys(sess, 2000)  # 10 s of keys
    assert asked == ["I'm about to make changes in your open page in Google Chrome. OK?"]  # one question
    assert not any(o.startswith("not done") for o in outs)  # all sent (the fake executor has no key_down)
    calls = sess.desktop.calls
    budget = 2000 * 0.005 / FOCUS_TTL_S + 3
    assert calls.get("focused", 0) <= budget and calls.get("tabs", 0) <= budget, calls
    assert calls.get("bundle", 0) <= budget and calls.get("windows", 0) <= 3, calls


def test_a_decision_reads_again_at_once(tmp_path):
    sess, app, asked = _reaction(tmp_path)
    _keys(sess, 2, step=0)  # the first asks (a decision: read again)
    before = sess.desktop.calls.get("focused", 0)
    _keys(sess, 5, step=0)
    assert sess.desktop.calls.get("focused", 0) == before  # within the quarter second: no read
    sess._forget_now()  # a decision changed (a yes, a no, its own new window)
    _keys(sess, 1, step=0)
    assert sess.desktop.calls.get("focused", 0) == before + 1


def test_a_focus_that_cannot_be_read_lets_held_keys_only_into_an_exempt_window_focused_before(tmp_path):
    sess, app, asked = _reaction(tmp_path)
    assert not _keys(sess, 1)[0].startswith("not done")  # asked, yes: the window and its tab confirmed, focus read
    sess.desktop.inner.focused = lambda pid: None  # Accessibility cannot say (some games)
    sess.clock.now += 1.0
    assert not any(o.startswith("not done") for o in _keys(sess, 3)) and len(asked) == 1
    sess2, app2, asked2 = _reaction(tmp_path / "unconfirmed", answer=False)
    sess2.desktop.inner.focused = lambda pid: None
    out = _keys(sess2, 1)[0]
    assert out.startswith("not done: I can't tell which window has the keyboard") and asked2 == []
    assert app2.log == []


def test_a_typed_key_reads_the_focus_afresh(tmp_path):
    """Only held keys take the cached answer: a key from the text brain is judged by the window focused now."""
    sess, app, asked = _reaction(tmp_path)
    _keys(sess, 1, step=0)
    before = sess.desktop.calls.get("focused", 0)
    sess.runner.run(Action("key", keys="space"), Observation("Google Chrome", [], pid=42))
    assert sess.desktop.calls.get("focused", 0) > before


def test_a_reactive_runs_clicks_read_the_front_tab_afresh_every_time(tmp_path):
    """F4: only held keys take a cached answer; a Reactive run's click reads the tab in front each time (2000 clicks,
    2000 reads), so a tab he switched to a moment ago is never clicked on a yes for another."""
    sess, app, asked = _reaction(tmp_path)
    sess.runner.reactive_lane(True)
    read = app.observe(False, 42, window=1)
    for _ in range(2000):
        sess.runner.run(Action("click", element=1), read)
        sess.clock.now += 0.005
    assert len(asked) == 1 and sess.desktop.calls.get("tabs", 0) >= 2000


def test_a_reactive_click_200_ms_after_he_switched_tabs_asks(tmp_path):
    """F4, the reviewer's r13 probe inverted: a yes with the Reaction tab in front; he switches to his Bank tab; a
    Reactive click 200 ms later is asked about (no 250 ms old front tab)."""
    sess, app, asked = _reaction(tmp_path)
    app.wins[1]["tabs"].append(TabRef("Bank"))
    sess.runner.reactive_lane(True)
    read = app.observe(False, 42, window=1)
    sess.runner.run(Action("click", element=1), read)
    assert len(asked) == 1
    app.wins[1]["selected"] = app.wins[1]["tabs"][-1]
    sess.clock.now += 0.2
    sess.runner.run(Action("click", element=1), read)
    assert len(asked) == 2


def test_a_window_he_clicks_into_gets_no_held_keys_once_the_quarter_second_is_over(tmp_path):
    """The cache is brief: past FOCUS_TTL_S the window with the keyboard is read again, so his window that took the
    keyboard gets no more held keys."""
    sess, app, asked = _reaction(tmp_path)
    app.window(2, "Bank", x=900, page=[("AXStaticText", "balance", "")], tabs=["Bank"], selected="Bank")
    assert not _keys(sess, 2, step=0)[-1].startswith("not done")
    app.focus = 2  # he clicked into his bank window
    sess.clock.now += 0.26  # a quarter second and a bit
    assert _keys(sess, 1)[0].startswith("not done")


def test_a_held_key_with_no_readable_focus_never_falls_back_to_a_window_not_yet_confirmed(tmp_path):
    sess, app, asked = _reaction(tmp_path)
    assert sess._key_window(42) == 1  # read once: window 1 has the keyboard, not confirmed yet
    sess.desktop.inner.focused = lambda pid: None
    sess.clock.now += FOCUS_TTL_S + 0.01
    out = _keys(sess, 1, step=0)[0]
    assert out.startswith("not done: I can't tell which window has the keyboard") and asked == []


def test_a_yes_reads_the_keyboard_window_again_at_once(tmp_path):
    sess, app, asked = _reaction(tmp_path)
    _keys(sess, 1, step=0)  # asked: a decision
    before = sess.desktop.calls.get("focused", 0)
    _keys(sess, 1, step=0)
    assert sess.desktop.calls.get("focused", 0) == before + 1


def test_only_the_engines_own_command_itself_passes_unasked(tmp_path):
    sess, app, asked = _reaction(tmp_path)
    sess._own_cmd = Action("key", keys="cmd+n")  # its own new-window step is under way: another action still asks
    sess.runner.run(Action("key", keys="cmd+w"), Observation("Google Chrome", [], pid=42))
    assert asked
