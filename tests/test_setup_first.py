"""A routine is written only for something on screen. Triage judges the request against the window it starts in;
when what the routine acts on is not there, a setup goal is stepped first (verified like any step task), the task
re-targets to the window the setup left, and only then is the routine written, against that screen. A setup that
fails or is missing ends the task with no coder call, and nothing a task with a setup does lands on the user's own
page in a browser. Fakes only."""

import json

from fakes import FakeModel, live_session, run_until_idle
from wingman import author
from wingman.executor import Opened
from wingman.memory import RunLog
from wingman.perception import Element, Observation
from wingman.routines import run_routine

REQUEST = "keep clicking Add until it says Count 3"
SETUP = "open a counter page in a new browser tab"
USER_PAGE = "Which lab releases the best open models? : r/LocalLLaMA - Google Chrome"
COUNT_TO_3 = ('```python\ndef run(w):\n    while not w.has_text("Count 3"):\n'
              '        w.click(w.find(role="Button", text="Add")[0])\n        w.wait_change(timeout=1)\n'
              '    w.done("Count 3")\n```')


class Browser:
    """One Chrome process: tabs of pages, the active one read with the browser's own controls after the page
    (Observation.content marks where the page ends), as the real observer lists them."""

    name, pid = "Google Chrome", 42

    def __init__(self, counter_open: bool = False):
        reddit = [Element(0, "AXStaticText", "Which lab releases the best open models?", "", 0, 100, 400, 20, False),
                  Element(0, "AXButton", "Reply", "", 0, 140, 60, 20)]
        self.tabs = [(USER_PAGE, reddit)]
        self.count = 0
        if counter_open:
            self.tabs = [("Counter - Google Chrome", self._counter())]
        self.active = 0
        self.log = []  # (title of the tab it went to, kind, target label, text/keys/url)

    def _counter(self):
        return [Element(0, "AXButton", "Add", "", 0, 100, 60, 20),
                Element(0, "AXStaticText", f"Count {self.count}", "", 0, 140, 80, 20, False)]

    @property
    def title(self) -> str:
        return self.tabs[self.active][0]

    def observe(self, vision, pid=None):
        page = self.tabs[self.active][1]
        chrome = [Element(0, "AXTextField", "Address and search bar", "", 0, 40, 600, 24)]
        chrome += [Element(0, "AXRadioButton", t.removesuffix(" - Google Chrome"), "", 100 * i, 10, 90, 20)
                   for i, (t, _) in enumerate(self.tabs)]
        chrome.append(Element(0, "AXButton", "New Tab", "", 500, 10, 20, 20))
        els = [Element(i, e.role, e.label, e.value, e.x, e.y, e.w, e.h, e.interactive, ref=e)
               for i, e in enumerate(page + chrome, start=1)]
        return Observation(self.name, els, pid=self.pid, content=len(page), page=True)

    def execute(self, action, point, pid=None, ref=None):
        self.log.append((self.title, action.kind, getattr(ref, "label", None),
                         action.text or action.keys or action.url))
        if action.kind == "type" and ref is not None:
            ref.value = action.text
        if action.kind == "open_url":
            self.tabs.append(("Counter - Google Chrome", self._counter()))
            self.active = len(self.tabs) - 1
            return Opened(True, "open_url", "sent to that browser process", receiver=self.pid, window=self.title)
        if action.kind == "key" and action.keys == "cmd+t":
            self.tabs.append(("New Tab - Google Chrome", []))
            self.active = len(self.tabs) - 1
        if action.kind == "click" and getattr(ref, "label", "") == "Add":
            self.count += 1
            self.tabs[self.active][1][1].label = f"Count {self.count}"

    def on_user_page(self):
        """What changed the user's tab: anything done while it was in front, except opening a new tab."""
        opens = {("open_url", None), ("key", None)}
        return [e for e in self.log if e[0] == USER_PAGE and not ((e[1], e[2]) in opens and e[1] != "key"
                                                                   or (e[1] == "key" and e[3] == "cmd+t"))]


class Windows:
    def __init__(self, browser):
        self.browser = browser

    def running(self):
        return [(self.browser.name, self.browser.pid)]

    def titles(self, pid):
        return [self.browser.title] if pid == self.browser.pid else []

    def raise_window(self, pid, title):
        return True


def judge(triage, verdicts=(), advice=("Open a new tab first.",)):
    verdicts, advice = list(verdicts), list(advice)

    def reply(system, text):
        if system == author.TRIAGE_SYSTEM:
            return json.dumps(triage)
        if system == author.VERIFY_SYSTEM:
            v = verdicts.pop(0) if verdicts else (False, "", "not there")
            return json.dumps({"complete": v[0], "evidence": v[1], "missing": v[2]})
        if system == author.RETHINK_SYSTEM:
            return advice.pop(0) if advice else "Try another way."
        return '{"lessons": []}'

    return FakeModel(reply, name="deliberate")


def session(tmp_path, browser, passes, deliberate, coder, **settings):
    settings.setdefault("triage_always", True)  # these start from triage's verdict (the hint gate: test_instant.py)
    sess, brain, logs = live_session(tmp_path, passes, browser, coder=coder, deliberate=deliberate, **settings)
    sess.windows = Windows(browser)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    return sess, brain, logs


def events(tmp_path):
    return [json.loads(line) for line in (tmp_path / "run.jsonl").read_text().splitlines()]


NOT_READY = {"kind": "routine", "reason": "a loop", "ready": False, "setup": SETUP}


def test_not_ready_sets_up_first_then_retargets_and_writes_the_routine_against_that_screen(tmp_path):
    browser = Browser()
    deliberate = judge(NOT_READY, verdicts=[(True, "a counter page is open in a new tab", ""),
                                            (True, "it says Count 3", "")])
    coder = FakeModel([COUNT_TO_3])
    sess, brain, logs = session(tmp_path, browser, [[{"action": "open_url", "url": "https://example.com/counter"}],
                                                    [{"check": "the counter is open", "complete": True}]],
                                deliberate, coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)

    triage = [t for s, t in deliberate.prompts if s == author.TRIAGE_SYSTEM][0]
    assert f"WINDOW TITLE: {USER_PAGE}" in triage and 'text="Reply"' in triage  # judged against the real window
    first = brain.calls[0]["prompt"]
    assert f"SET UP FIRST, only this: {SETUP}." in first and REQUEST not in first  # the steps work on the setup only
    verified = [t for s, t in deliberate.prompts if s == author.VERIFY_SYSTEM]
    assert verified[0].startswith(f"REQUEST: {SETUP}") and verified[1].startswith(f"REQUEST: {REQUEST}")
    [(system, written)] = coder.prompts
    assert system == author.WRITE_SYSTEM and 'text="Add"' in written and "Reply" not in written  # the real screen
    assert browser.count == 3 and not browser.on_user_page()  # nothing landed on the user's page
    assert browser.tabs[0][0] == USER_PAGE  # their tab is still there, as it was
    assert "🧰 not on screen yet; setting it up first: " + SETUP in logs
    assert "🧰 set up: a counter page is open in a new tab" in logs
    assert "🎯 working in Google Chrome: Counter - Google Chrome" in logs
    assert any(l.startswith("✅ it says Count 3") for l in logs)

    kinds = [(e["event"], e.get("stage") or e.get("step") or e.get("title")) for e in events(tmp_path)
             if e["event"] in ("triage", "setup", "target", "ladder", "routine_attempt")]
    counter = ("target", "Counter - Google Chrome")  # open_url moved it there; after the setup it says so again
    assert kinds == [("target", USER_PAGE), ("triage", None), ("setup", "start"), counter, ("setup", "done"),
                     counter, ("ladder", "automate"), ("routine_attempt", None)]
    [t] = [e for e in events(tmp_path) if e["event"] == "triage"]
    assert t["ready"] is False and t["setup"] == SETUP


def test_ready_goes_straight_to_the_routine_as_before(tmp_path):
    browser = Browser(counter_open=True)
    deliberate = judge({"kind": "routine", "reason": "a loop", "ready": True, "setup": ""},
                       verdicts=[(True, "it says Count 3", "")])
    coder = FakeModel([COUNT_TO_3])
    sess, brain, logs = session(tmp_path, browser, [], deliberate, coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert brain.calls == [] and browser.count == 3 and len(coder.prompts) == 1
    assert not any(e["event"] in ("setup", "refused") for e in events(tmp_path))
    assert not any(l.startswith("🧰") for l in logs)


def test_without_a_screen_or_an_explicit_false_a_routine_counts_as_ready():
    def says(text):
        return FakeModel(lambda system, prompt: text)

    no_word = author.triage(says('{"kind": "routine", "reason": "a game"}'), "x", "APP: Chrome")
    assert no_word == author.Triage("routine", "a game", True, "")
    blind = author.triage(says(json.dumps(NOT_READY)), "x")  # nothing to judge readiness against
    assert blind.ready is True and blind.setup == ""
    assert author.triage(says(json.dumps(NOT_READY)), "x", "APP: Chrome")[:4] == ("routine", "a loop", False, SETUP)
    steps = author.triage(says('{"kind": "steps", "ready": false, "setup": "x"}'), "x", "APP: Chrome")
    assert steps.ready is True  # only a routine has a setup
    assert author.triage(says('{"kind": "routine", "ready": "false", "setup": "open it"}'), "x", "s")[2:4] == \
        (False, "open it")


def test_a_failed_setup_stops_and_no_program_is_written(tmp_path):
    browser = Browser()
    deliberate = judge(NOT_READY)
    coder = FakeModel([COUNT_TO_3])
    sess, brain, logs = session(tmp_path, browser, [[{"action": "done", "summary": "no such page", "success": False}]],
                                deliberate, coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert coder.prompts == [] and not sess.task_active and len(brain.calls) == 1
    assert "🛑 no such page" in logs and f"🧰 setup not done, so no program was written: {SETUP}" in logs
    assert [e["stage"] for e in events(tmp_path) if e["event"] == "setup"] == ["start", "failed"]


def test_a_setup_the_verifier_keeps_rejecting_climbs_the_ladder_without_a_routine(tmp_path):
    browser = Browser()
    deliberate = judge(NOT_READY, verdicts=[(False, "", "no counter page is open")] * 10)
    coder = FakeModel([COUNT_TO_3])
    claim = [{"check": "it is open", "complete": True}]
    passes = [[{"action": "automate", "goal": REQUEST}]] + [claim] * 8
    sess, brain, logs = session(tmp_path, browser, passes, deliberate, coder, rethinks=1)
    sess.submit_text(REQUEST)
    run_until_idle(sess, limit=100)
    assert coder.prompts == [] and not sess.task_active
    assert "automate -> not done: first get it on screen step by step: " + SETUP in sess.recent
    assert any(l.startswith(f"🛑 I could not get it on screen first ({SETUP}), so I wrote no program for it.")
               for l in logs)
    assert [t for s, t in deliberate.prompts if s == author.RETHINK_SYSTEM][0].startswith(f"REQUEST: {SETUP}")


def test_no_setup_goal_means_no_program_and_no_pass(tmp_path):
    browser = Browser()
    deliberate = judge({"kind": "routine", "reason": "a game", "ready": False, "setup": ""})
    coder = FakeModel([COUNT_TO_3])
    sess, brain, logs = session(tmp_path, browser, [], deliberate, coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert coder.prompts == [] and brain.calls == [] and not sess.task_active and not browser.log
    assert any(l.startswith("🛑 What this request works on is not on screen") for l in logs)
    assert [e["stage"] for e in events(tmp_path) if e["event"] == "setup"] == ["skipped"]


def test_setup_never_types_into_the_address_bar_or_page_of_the_users_tab(tmp_path):
    browser = Browser()
    deliberate = judge(NOT_READY, verdicts=[(True, "a counter page is open", ""), (True, "Count 3", "")])
    coder = FakeModel([COUNT_TO_3])
    passes = [[{"action": "type", "label": "Address and search bar", "text": "https://example.com/counter\n"}],
              [{"action": "click", "label": "Reply"}],
              [{"action": "key", "keys": "cmd+t"}],
              [{"action": "type", "label": "Address and search bar", "text": "https://example.com/counter\n"},
               {"action": "click", "label": "Which lab releases the best open models? : r/LocalLLaMA"}],
              [{"action": "open_url", "url": "https://example.com/counter"}],
              [{"check": "the counter is open", "complete": True}]]
    sess, brain, logs = session(tmp_path, browser, passes, deliberate, coder)
    sess.submit_text(REQUEST)
    run_until_idle(sess)
    assert not browser.on_user_page()  # neither the address bar typing nor the click reached the user's tab
    assert ("New Tab - Google Chrome", "type", "Address and search bar", "https://example.com/counter\n") in browser.log
    refused = [e["why"] for e in events(tmp_path) if e["event"] == "refused"]
    assert len(refused) == 3 and "user's own page (its address bar)" in refused[0] and refused[1].endswith("own page")
    assert not any("Which lab" in why for why in refused)  # his page's title is not written (R7)
    assert refused[2] == "that is one of your own tabs; work in the new tab"
    assert 'not done: open a new tab first (key "cmd+t", or open_url)' in brain.calls[1]["prompt"]
    assert browser.count == 3 and len(coder.prompts) == 1


def test_a_routine_typing_into_the_users_address_bar_is_refused(tmp_path):
    browser = Browser()
    deliberate = judge(NOT_READY)
    sess, brain, logs = session(tmp_path, browser, [], deliberate, FakeModel([COUNT_TO_3]))
    sess.submit_text(REQUEST)
    sess.tick(0)  # triage: not ready, the setup starts and the user's page is protected
    assert sess.skills.setup_running() == SETUP
    world = sess.skills.world(review=False)
    code = ('def run(w):\n    bar = w.find(role="TextField", label="Address and search bar")[0]\n'
            '    if not w.type("https://www.google.com/search?q=counter\\n", bar):\n        w.fail("refused")\n'
            '    w.done("typed")')
    result = run_routine(code, world)
    assert not result.success and not browser.on_user_page()
    assert any("own page (its address bar)" in t for t in world.trace)
