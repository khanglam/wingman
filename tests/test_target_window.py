"""Which window a task works in: it says so, a quoted window title is looked for in every process of that app (a
second Chrome is common) and raised, a title that is nowhere is refused rather than worked around, a named app is
used even when another is in front, and a question that keeps needing your cursor stops and says what it sees.
Fakes only."""

import json

from fakes import FakeApp, live_session, run_until_idle
from wingman.lanes import FOREGROUND, Outcome
from wingman.memory import RunLog


class Desktop:
    """Several app processes as one observer and executor, each reading and acting by pid."""

    def __init__(self, front, *apps):
        self.apps = {a.pid: a for a in apps}
        self.name, self.pid = front.name, front.pid  # what live_session puts in front

    def observe(self, vision, pid=None):
        return self.apps[pid if pid in self.apps else self.pid].observe(vision, pid)

    def execute(self, action, point, pid=None, ref=None):
        return self.apps[pid].execute(action, point, pid, ref)


class Windows:
    def __init__(self, titles: dict[int, list[str]], names: dict[int, str]):
        self.titles_by_pid, self.names, self.raised = titles, names, []

    def running(self):
        return list((n, p) for p, n in self.names.items())

    def titles(self, pid):
        return list(self.titles_by_pid.get(pid, []))

    def raise_window(self, pid, title):
        self.raised.append((pid, title))
        return True


def chrome(pid, label):
    app = FakeApp(name="Google Chrome", pid=pid)
    app.add("AXButton", label)
    return app


def test_a_quoted_title_finds_its_window_in_the_second_chrome_process_and_says_where_it_works(tmp_path):
    theirs, ours = chrome(42, "Reply"), chrome(43, "Submit")
    desk = Desktop(theirs, theirs, ours)
    windows = Windows({42: ["Reddit - LLM labs"], 43: ["Wingman bench: Contact form"]},
                      {42: "Google Chrome", 43: "Google Chrome"})
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "label": "Submit"}],
                                                [{"action": "done", "summary": "x", "success": False}]], desk)
    sess.windows = windows
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text('In the Chrome window titled "Wingman bench: Contact form", press Submit')
    run_until_idle(sess)
    assert sess.target_pid == 43 and windows.raised == [(43, "Wingman bench: Contact form")]
    assert ours.log and not theirs.log  # nothing was done in the other window
    assert "🎯 working in Google Chrome: Wingman bench: Contact form" in logs
    assert any("2 Google Chrome processes are running" in line for line in logs)
    events = [json.loads(line) for line in (tmp_path / "run.jsonl").read_text().splitlines()]
    assert {"app": "Google Chrome", "title": "Wingman bench: Contact form", "pid": 43}.items() <= \
        next(e for e in events if e["event"] == "target").items()
    assert sess.skills.last_score["target"] == "Google Chrome: Wingman bench: Contact form"


def test_a_title_that_is_nowhere_is_refused_without_acting(tmp_path):
    theirs = chrome(42, "Reply")
    windows = Windows({42: ["Reddit - LLM labs"]}, {42: "Google Chrome"})
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "label": "Reply"}]], theirs)
    sess.windows = windows
    sess.submit_text('In the Chrome window titled "Wingman bench: Catch", press Start')
    run_until_idle(sess)
    assert brain.calls == [] and theirs.log == []
    assert '🛑 I cannot find a window titled "Wingman bench: Catch"; the one in front is "Reddit - LLM labs"' in logs
    assert sess.skills.last_score["outcome"] == "not done"


def test_a_named_app_is_used_even_when_another_app_is_in_front(tmp_path):
    browser = chrome(42, "Reply")
    calc = FakeApp(name="Calculator", pid=50)
    calc.add("AXButton", "7")
    desk = Desktop(browser, browser, calc)
    windows = Windows({42: ["Reddit - LLM labs"], 50: ["Calculator"]}, {42: "Google Chrome", 50: "Calculator"})
    sess, _, logs = live_session(tmp_path, [[{"action": "click", "label": "7"}],
                                            [{"action": "done", "summary": "x", "success": False}]], desk)
    sess.windows = windows
    sess.submit_text("In Calculator, press 7")
    run_until_idle(sess)
    assert sess.target_pid == 50 and calc.log and not browser.log
    assert "🎯 working in Calculator: Calculator" in logs


def test_a_question_that_keeps_needing_your_cursor_stops_and_says_what_it_sees(tmp_path):
    class Cursor(FakeApp):
        def execute(self, action, point, pid=None, ref=None):
            super().execute(action, point, pid, ref)
            return Outcome(True, action.kind, "hid_keys", FOREGROUND)

    page = Cursor(name="Google Chrome", pid=42)
    page.add("AXStaticText", "r/LocalLLaMA: which lab ships next?").interactive = False
    keys = [{"action": "key", "keys": "cmd+f"}]
    sess, brain, logs = live_session(tmp_path, [keys, keys, keys, keys], page)
    sess.submit_text("What is the launch date shown on this page?")
    run_until_idle(sess)
    assert len(brain.calls) == 2  # stopped after the second action that needed your cursor
    assert any(line.startswith('🛑 I could not find that by reading this page and would have to keep using your '
                               'cursor; it shows: "r/LocalLLaMA: which lab ships next?"') for line in logs)


def test_the_first_foreground_use_names_the_window_and_a_failed_find_says_to_say_so(tmp_path):
    from wingman.control import Control
    from wingman.etiquette import ForegroundPolicy

    policy, lines = ForegroundPolicy(Control(), quiet=0), []
    policy.attach(lines.append, lambda state, detail: None)
    policy.where = lambda: "Wingman bench: Catch"
    policy.before_foreground("click", "hid_click")
    assert lines == ['✋ using your cursor/keyboard for a moment in "Wingman bench: Catch" (click: hid_click)']

    page = chrome(42, "Reply")
    sess, brain, _ = live_session(tmp_path, [[{"action": "find", "text": "launch"}],
                                             [{"action": "done", "summary": "x", "success": False}]], page)
    sess.submit_text("What is the launch date shown on this page?")
    run_until_idle(sess)
    assert ('nothing on the page contains it: if the page is not about this, say so') in brain.calls[1]["prompt"]
