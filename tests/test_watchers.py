"""Watchers: read-only checks a background runner calls every few seconds, and how a coder model writes them."""

import json
import threading
import time

import pytest

from fakes import FakeApp, FakeClock, FakeModel, make_world
from wingman import watchers
from wingman.author import AuthorError
from wingman.perception import Element, Observation
from wingman.watchers import (ACT_CALLS, NOTIFY, Watcher, WatcherRunner, WatcherStore, create_watcher,
                              describes_future_event, make_notifier, run_check, validate_check, write_watcher)
from wingman.routines import RoutineError


def fence(code: str) -> str:
    return f"```python\n{code}\n```"


class DownloadApp:
    """A download window: "Downloading N%" climbs 10 % per sim second, then "Download complete"."""

    name = "Safari"
    pid = 77

    def __init__(self, clock, seconds: float = 10.0):
        self.clock, self.seconds = clock, seconds
        self.acted = []

    def observe(self, vision, pid=None):
        pct = min(100, int(self.clock() / self.seconds * 100))
        status = "Download complete" if pct >= 100 else f"Downloading {pct}%"
        button = "Show in Finder" if pct >= 100 else "Cancel"
        els = [Element(1, "AXHeading", "Downloads", "", 100, 40, 200, 30, interactive=False),
               Element(2, "AXStaticText", status, "", 100, 80, 200, 20, interactive=False),
               Element(3, "AXButton", button, "", 100, 120, 80, 24)]
        return Observation(self.name, els, pid=self.pid)

    def execute(self, action, point, pid=None, ref=None):
        self.acted.append(action.kind)


DOWNLOAD_CHECK = '''def check(w):
    if w.find(text="Downloading"):
        return False
    w.note("no Downloading text any more")
    return "the download is no longer in progress"
'''


def notes_app():
    app = FakeApp()
    app.add("AXStaticText", "Status: idle")
    app.add("AXButton", "Save")
    return app


# ---------------------------------------------------------------- store


def test_store_round_trip_ids_updates_and_corrupt_files(tmp_path):
    store = WatcherStore(tmp_path)
    a = store.add(Watcher(id="", description="the download finishes", app="Safari", code=DOWNLOAD_CHECK,
                          memory={"seen": {1, 2}}))
    b = store.add(Watcher(id="", description="the download finishes", app="Safari"))
    assert (a.id, b.id) == ("download_finishes", "download_finishes_2") and a.created > 0
    got = store.get(a.id)
    assert got.code == DOWNLOAD_CHECK and got.app == "Safari" and got.on_trigger == NOTIFY and got.once
    assert got.interval == 5.0 and got.enabled and got.memory["seen"] in ("{1, 2}",)  # stored as text, not lost
    store.update(a.id, lambda w: setattr(w, "fire_count", 3))
    assert store.get(a.id).fire_count == 3
    (tmp_path / "watchers" / "junk.json").write_text("{not json")
    assert [w.id for w in store.all()] == ["download_finishes", "download_finishes_2"]
    assert store.set_enabled(a.id, False).disabled_reason == "by you"
    assert store.delete(a.id) and not store.delete(a.id)
    assert store.update(a.id, lambda w: None) is None and store.get(a.id) is None


# ---------------------------------------------------------------- read-only checks


@pytest.mark.parametrize("name", ACT_CALLS)
def test_a_check_cannot_act_even_through_an_alias(name):
    with pytest.raises(RoutineError, match="not available in a watcher"):
        validate_check(f"def check(w):\n    w.{name}()\n    return False\n")
    app = notes_app()
    r = run_check(f"def check(w):\n    v = [w][0]\n    try:\n        v.{name}(v.find()[0])\n"
                  "    except Exception:\n        pass\n    return True\n", make_world(app))
    assert not r.triggered and "not available in a watcher" in r.error  # except Exception cannot hide it
    assert app.log == []


@pytest.mark.parametrize("code, error", [
    ("def check(w):\n    return w._world\n", "'_world' is not allowed"),
    ("def check(w):\n    return type(w)\n", "'type' is not allowed"),
    ("def check(w):\n    return getattr(w, 'click')\n", "'getattr' is not allowed"),
    ("import os\ndef check(w):\n    return True\n", "import is not allowed"),
    ("def run(w):\n    return True\n", "def check(w)"),
])
def test_a_check_cannot_reach_the_real_world(code, error):
    r = run_check(code, make_world(notes_app()))
    assert error in r.error and not r.triggered


def test_check_answers_errors_sleep_and_endless_loops():
    world = lambda: make_world(notes_app())
    assert run_check("def check(w):\n    return w.has_text('idle')\n", world()).triggered
    r = run_check("def check(w):\n    return 'Status says   idle'\n", world())
    assert r.triggered and r.detail == "Status says idle"
    assert not run_check("def check(w):\n    return w.find(text='Saved')\n", world()).triggered
    r = run_check("def check(w):\n    x = w.find(text='nope')\n    return x[0].text\n", world())
    assert "IndexError" in r.error and "line 3 of the check" in r.error
    assert "Return now" in run_check("def check(w):\n    time.sleep(1)\n    return True\n", world()).error
    r = run_check("def check(w):\n    while True:\n        pass\n", world(), max_lines=10_000)
    assert "took too long" in r.error
    r = run_check("def check(w):\n    w.memory['n'] = w.memory.get('n', 0) + 1\n    return False\n", world())
    assert r.error == ""


# ---------------------------------------------------------------- runner


class Harness:
    """A runner on a fake clock with recording callbacks."""

    def __init__(self, tmp_path, app=None, running=True, busy=False):
        self.clock = FakeClock()
        self.app = app or notes_app()
        self.store = WatcherStore(tmp_path)
        self.running, self.busy = running, busy
        self.opened, self.notified, self.submitted, self.logs = [], [], [], []
        self.runner = WatcherRunner(self.store, self.world_for, lambda w, d: self.notified.append((w.id, d)),
                                    self.submitted.append, lambda: self.busy, clock=self.clock,
                                    sleep=self.clock.sleep, log=self.logs.append)

    def world_for(self, app_name):
        self.opened.append(app_name)
        return make_world(self.app, clock=self.clock) if self.running else None

    def add(self, code, **kw):
        return self.store.add(Watcher(id="", description=kw.pop("description", "status changes"), app="Notes",
                                      code=code, **kw))

    def at(self, t):
        self.clock.now = t
        return self.runner.tick()


NEVER = "def check(w):\n    return False\n"
ALWAYS = "def check(w):\n    return 'it happened'\n"
BROKEN = "def check(w):\n    return 1 / 0\n"


def test_runner_checks_only_when_due(tmp_path):
    h = Harness(tmp_path)
    w = h.add(NEVER, interval=5)
    for t in (0, 1, 4.9, 5, 6, 10.5):
        h.at(t)
    assert len(h.opened) == 3  # t = 0, 5, 10.5
    assert h.store.get(w.id).last_checked == 10.5 and not h.notified


def test_interval_has_a_floor():
    assert watchers.clamp_interval(0.1) == 1.0 and watchers.clamp_interval(None) == 5.0


def test_once_fires_one_time_and_switches_off(tmp_path):
    h = Harness(tmp_path)
    w = h.add(ALWAYS)
    assert [f.id for f in h.at(0)] == [w.id]
    h.at(5), h.at(10)
    stored = h.store.get(w.id)
    assert h.notified == [(w.id, "it happened")] and h.submitted == []
    assert (stored.enabled, stored.disabled_reason, stored.fire_count, stored.last_fired) == (False, "fired", 1, 0)


def test_repeat_waits_out_its_cooldown(tmp_path):
    h = Harness(tmp_path)
    w = h.add(ALWAYS, once=False, cooldown=30, interval=5)
    for t in range(0, 65, 5):
        h.at(t)
    assert len(h.notified) == 3 and len(h.opened) == 3  # t = 0, 30, 60; nothing checked during a cooldown
    assert h.store.get(w.id).enabled and h.store.get(w.id).fire_count == 3


def test_then_hands_the_request_to_the_agent(tmp_path):
    h = Harness(tmp_path)
    h.add(ALWAYS, on_trigger="reply 'thanks' to the newest message")
    h.at(0)
    assert h.submitted == ["reply 'thanks' to the newest message"] and len(h.notified) == 1


def test_a_failing_notification_does_not_count_against_the_check(tmp_path):
    h = Harness(tmp_path)
    w = h.add(ALWAYS, on_trigger="do it")
    h.runner.notify = lambda *a: 1 / 0
    h.at(0)
    assert h.submitted == ["do it"] and h.store.get(w.id).consecutive_errors == 0
    assert any("notify failed" in line for line in h.logs)


def test_nothing_runs_while_the_agent_is_busy(tmp_path):
    h = Harness(tmp_path, busy=True)
    w = h.add(ALWAYS)
    h.at(0), h.at(10)
    assert h.opened == [] and h.store.get(w.id).last_checked is None
    h.busy = False
    h.at(20)
    assert len(h.notified) == 1


def test_an_app_that_is_not_running_is_skipped_not_failed(tmp_path):
    h = Harness(tmp_path, running=False)
    w = h.add(ALWAYS, interval=5)
    h.at(0), h.at(2), h.at(5)
    stored = h.store.get(w.id)
    assert h.opened == ["Notes", "Notes"] and stored.consecutive_errors == 0 and stored.enabled
    assert stored.last_checked == 5 and not h.notified


def test_five_errors_in_a_row_switch_it_off_and_keep_the_error(tmp_path):
    h = Harness(tmp_path)
    w = h.add(BROKEN, interval=1)
    for t in range(4):
        h.at(t)
    assert h.store.get(w.id).consecutive_errors == 4
    h.store.update(w.id, lambda s: setattr(s, "code", NEVER))
    h.at(4)
    assert h.store.get(w.id).consecutive_errors == 0  # one good check resets the count
    h.store.update(w.id, lambda s: setattr(s, "code", BROKEN))
    for t in range(5, 12):
        h.at(t)
    stored = h.store.get(w.id)
    assert (stored.enabled, stored.disabled_reason, stored.consecutive_errors) == (False, "errors", 5)
    assert "ZeroDivisionError" in stored.last_error and len(h.opened) == 10
    assert any("switched off" in line for line in h.logs)


def test_memory_persists_between_checks_so_a_change_can_be_spotted(tmp_path):
    h = Harness(tmp_path)
    code = '''def check(w):
    now = w.find(role="StaticText")[0].text
    before = w.memory.get("status")
    w.memory["status"] = now
    return before is not None and before != now
'''
    w = h.add(code, interval=1)
    h.at(0), h.at(1)
    assert not h.notified and h.store.get(w.id).memory == {"status": "Status: idle"}
    h.app.elements[0].label = "Status: busy"
    h.at(2)
    assert len(h.notified) == 1


def test_a_watcher_deleted_while_its_check_runs_stays_deleted(tmp_path):
    h = Harness(tmp_path)
    w = h.add("def check(w):\n    return w.has_text('idle')\n")
    h.app.on_observe = lambda app: h.store.delete(w.id)
    h.at(0)
    assert h.store.get(w.id) is None and h.notified == []


def test_the_thread_runs_ticks_until_stopped(tmp_path):
    store = WatcherStore(tmp_path)
    store.add(Watcher(id="", description="x", code=ALWAYS))
    fired = threading.Event()
    runner = WatcherRunner(store, lambda app: make_world(notes_app()), lambda w, d: fired.set(), tick_every=0.01)
    runner.start()
    try:
        assert fired.wait(5)
    finally:
        runner.stop()
    assert runner._thread is None and not store.all()[0].enabled


# ---------------------------------------------------------------- writing a check


def test_write_prompt_has_the_read_only_api_rules_example_and_screen():
    model = FakeModel([f"Here:\n{fence(DOWNLOAD_CHECK)}"])
    code = write_watcher(model, "the download finishes", '[2] StaticText text="Downloading 40%"', "Safari")
    assert code == DOWNLOAD_CHECK
    system, text = model.prompts[0]
    for part in ("def check(w)", "ONCE", "No loops that wait, no sleeping", "el.text only",
                 "in SCREEN NOW or quoted in the request", "detect the state from the elements", "w.memory",
                 "There is no clicking", "Example for a different request", "ONE ```python block"):
        assert part in system, part
    for acting in ("w.click", "w.type(", "w.key(", "w.done(\"", "w.wait("):
        assert acting not in system, acting
    assert "REQUEST: tell me when the download finishes" in text and "APP: Safari" in text
    assert "Downloading 40%" in text
    with pytest.raises(AuthorError):
        write_watcher(FakeModel([fence("def run(w):\n    return True")]), "x", "", "")


@pytest.mark.parametrize("text, future", [
    ("the download finishes", True), ("a new email arrives from Sam", True), ("the build fails", True),
    ("the price is below 50", False), ("the battery is under 20 percent", False),
])
def test_future_events_are_told_from_the_wording(text, future):
    assert describes_future_event(text) is future


def download_setup(tmp_path, replies):
    clock = FakeClock()
    app = DownloadApp(clock)
    store = WatcherStore(tmp_path)
    coder = FakeModel(replies)
    world_for = lambda name: make_world(app, clock=clock)
    return clock, app, store, coder, world_for


def test_create_runs_the_check_once_and_repairs_an_error(tmp_path):
    broken = 'def check(w):\n    return w.find(text="Downloading")[5].text\n'
    clock, app, store, coder, world_for = download_setup(tmp_path, [fence(broken), fence(DOWNLOAD_CHECK)])
    made = create_watcher("the download finishes", None, "Safari", coder=coder, world_for=world_for, store=store,
                          interval=2)
    assert made.watcher is not None and made.watcher.code == DOWNLOAD_CHECK and not made.true_now
    assert "IndexError" in made.attempts[0] and made.attempts[1] == ""
    system, text = coder.prompts[1]
    assert "fixing a check" in system and "PROBLEM: it failed when run once: IndexError" in text
    assert '  2|     return w.find(text="Downloading")[5].text' in text
    stored = store.get(made.watcher.id)
    assert stored.interval == 2 and stored.on_trigger == NOTIFY and stored.app == "Safari" and app.acted == []


def test_create_sends_back_a_check_that_is_already_true_for_a_future_event(tmp_path):
    clock, app, store, coder, world_for = download_setup(tmp_path, [fence(ALWAYS), fence(DOWNLOAD_CHECK)])
    made = create_watcher("the download finishes", "open the file", "Safari", coder=coder, world_for=world_for,
                          store=store)
    assert made.watcher.code == DOWNLOAD_CHECK and "already returns True" in made.attempts[0]
    assert "already returns True" in coder.prompts[1][1] and made.watcher.then == "open the file"


def test_still_true_after_the_repair_is_believed_and_flagged(tmp_path):
    clock, app, store, coder, world_for = download_setup(tmp_path, [fence(ALWAYS), fence(ALWAYS + "\n")])
    made = create_watcher("the download finishes", None, "Safari", coder=coder, world_for=world_for, store=store)
    assert made.watcher is not None and made.true_now


def test_a_condition_that_is_not_an_event_may_be_true_at_once(tmp_path):
    clock, app, store, coder, world_for = download_setup(tmp_path, [fence(ALWAYS)])
    made = create_watcher("the status line is visible", None, "Safari", coder=coder, world_for=world_for,
                          store=store)
    assert made.watcher is not None and len(coder.prompts) == 1


def test_create_sends_back_guessed_texts_before_running(tmp_path):
    guessed = 'def check(w):\n    return w.has_text("Download finished!")\n'
    clock, app, store, coder, world_for = download_setup(tmp_path, [fence(guessed), fence(DOWNLOAD_CHECK)])
    made = create_watcher("the download finishes", None, "Safari", coder=coder, world_for=world_for, store=store)
    assert 'looks for "Download finished!"' in made.attempts[0] and made.watcher.code == DOWNLOAD_CHECK
    quoted = 'def check(w):\n    return w.has_text("Ready to install")\n'
    clock, app, store, coder, world_for = download_setup(tmp_path / "b", [fence(quoted)])
    made = create_watcher('the page says "Ready to install"', None, "Safari", coder=coder, world_for=world_for,
                          store=store)
    assert made.watcher is not None  # quoted in the request: allowed


def test_create_gives_up_after_the_repair_round_and_saves_nothing(tmp_path):
    clock, app, store, coder, world_for = download_setup(tmp_path, [fence(BROKEN), fence(BROKEN + "\n# again")])
    made = create_watcher("the download finishes", None, "Safari", coder=coder, world_for=world_for, store=store)
    assert made.watcher is None and "ZeroDivisionError" in made.problem and store.all() == []
    made = create_watcher("x", None, "Mail", coder=FakeModel([]), world_for=lambda name: None, store=store)
    assert made.watcher is None and "Mail is not running" in made.problem
    made = create_watcher("the download finishes", None, "Safari", coder=FakeModel([]), world_for=world_for,
                          store=store)
    assert "did not answer" in made.problem


def test_create_rejects_acting_code_without_running_it(tmp_path):
    acting = 'def check(w):\n    w.click(w.find(text="Cancel")[0])\n    return False\n'
    clock, app, store, coder, world_for = download_setup(tmp_path, [fence(acting), fence(DOWNLOAD_CHECK)])
    made = create_watcher("the download finishes", None, "Safari", coder=coder, world_for=world_for, store=store)
    assert "w.click() is not available" in made.attempts[0] and app.acted == [] and made.watcher is not None


# ---------------------------------------------------------------- telling the user


def test_notifier_posts_and_speaks():
    posted, spoken = [], []
    notify = make_notifier(lambda title, text: posted.append((title, text)), spoken.append)
    w = Watcher(id="d", description="the download finishes")
    notify(w, "the download is no longer in progress")
    notify(w, "the download finishes")
    assert posted == [("Wingman", "the download is no longer in progress"),
                      ("Wingman", "the download finishes: it happened")]
    assert spoken == [p[1] for p in posted]


def test_mac_notify_passes_the_text_as_arguments(monkeypatch):
    calls = []
    monkeypatch.setattr(watchers.subprocess, "run", lambda argv, **kw: calls.append(argv))
    watchers.mac_notify("Wingman", 'done" & do shell script "rm -rf ~')
    argv = calls[0]
    assert argv[0] == "osascript" and argv[-2:] == ["Wingman", 'done" & do shell script "rm -rf ~']
    assert all("rm -rf" not in part for part in argv[:-1])


def test_importing_watchers_does_not_import_voice():
    import subprocess
    import sys

    out = subprocess.run([sys.executable, "-c", "import sys, wingman.watchers; print('wingman.voice' in sys.modules)"],
                         capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "False", out.stderr


# ---------------------------------------------------------------- end to end


def test_download_watcher_end_to_end(tmp_path):
    """Written by a (fake) coder while the download is at 0 %, accepted, then the runner calls it every 2 sim
    seconds; it fires once, when the window says the download is complete, and switches itself off."""
    clock, app, store, coder, world_for = download_setup(tmp_path, [fence(DOWNLOAD_CHECK)])
    made = create_watcher("the download finishes", None, "Safari", coder=coder, world_for=world_for, store=store,
                          interval=2)
    assert made.watcher is not None
    notified = []
    runner = WatcherRunner(store, world_for, lambda w, d: notified.append((clock(), d)), clock=clock,
                           sleep=clock.sleep)
    fired_at = []
    while clock() < 30:
        if runner.tick():
            fired_at.append(clock())
        clock.sleep(0.5)
    w = store.get(made.watcher.id)
    assert len(notified) == 1 and notified[0][1] == "the download is no longer in progress"
    assert 10 <= fired_at[0] <= 12.5  # complete at 10 s; checked every 2 s
    assert (w.enabled, w.disabled_reason, w.fire_count) == (False, "fired", 1) and app.acted == []
    assert json.loads((tmp_path / "watchers" / f"{w.id}.json").read_text())["last_detail"] == notified[0][1]
