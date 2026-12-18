"""The reviewer's randomized attacks on watching (phase 0c review: fuzz.py, d_midread.py, d_session.py), as tests: a
threaded reader that can be stalled, reads interrupted by his entries, typing in one app while another is read, and
every order of pumping and reading. None of what he typed may come out of the recording, the logs or any file."""

from __future__ import annotations

import json
import random
import threading
import time

import pytest

from fakes import FakeModel, run_until_idle
from test_demonstration import (BODY, CHROME, CMD, KEYCODES, OTHER, FakeProbe, chrome, click, el, everything, grams,
                                key, recorder, reply_for, typed, watched)

pytestmark = pytest.mark.fuzz  # many seeds: uv run pytest -m fuzz

POOLS = ["abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789@._-+ ", "абвгдежзийклмнопрстуфхцчшщъыьэюяЁЖЩ ",
         "秘密計画書王小明山田太郎株式会社東京都港区", "😀🎉🔥👍🚀🌍💡🙈🧪🫠", "aZ9 жЯ 中文 🔥 é ñ ß"]
ROLES = ["AXLink", "AXButton", "AXHeading", "AXStaticText", "AXRow", "AXCell", "AXMenuItem", "AXTab", "AXCheckBox",
         "AXGroup"]


def rand_text(rng) -> str:
    return "".join(rng.choice(rng.choice(POOLS)) for _ in range(rng.choice([3, 5, 9, 20, 60, 150, 400])))


class Probe(FakeProbe):
    """read() runs a one-shot hook; element_at, focused and where can stall on the reader's thread until released."""

    def __init__(self):
        super().__init__()
        self.hook = None
        self.stall: dict = {}

    def _maybe(self, name):
        ev = self.stall.get(name)
        if ev is not None and threading.current_thread().name == "wingman-demonstration":
            ev.wait(3)

    def read(self, pid):
        h, self.hook = self.hook, None
        if h:
            h()
        return super().read(pid)

    def element_at(self, x, y, deadline=None):
        self._maybe("element_at")
        return super().element_at(x, y, deadline)

    def focused(self, deadline=None):
        self._maybe("focused")
        return self.focus

    def where(self, pid, near=None, budget=None):
        self._maybe("where")
        return super().where(pid, near, budget)


def echoes(t, rng, y0=700):
    vs = [t[:80], "Results for " + t[:60], "Open " + t[:30], t[len(t) // 4:3 * len(t) // 4][:80] or t[:80]]
    return [el(rng.choice(ROLES), v, x=0, y=y0 + 40 * i) for i, v in enumerate(vs)]


def entry_events(kind, t):
    return {"type": lambda: typed(t), "paste": lambda: [key("v", "v", CMD)],
            "fill": lambda: [{"kind": "key", "keycode": KEYCODES["\\"], "chars": "\\", "flags": CMD}],
            "drag": lambda: [{"kind": "drag", "x": 10, "y": 205}],
            "secure": lambda: [{**e, "chars": "", "secure_input": True} for e in typed(t[:8] or "x")]}[kind]()


def finish_clicking(rec, probe, clock, ech):
    probe.focus = (BODY, CHROME)
    for e in ech:
        rec.feed(click(e.x + 5, e.y + 5))
        rec.drain()
        clock.now += 1
        rec.pump()
    return everything(rec.finish())


def s_midread(rng, t, entry="type", new_page=True):
    p = Probe()
    chrome(p)
    rec, probe, clock = recorder(probe=p)
    rec.start()
    rec.feed(click(10, 105))
    rec.drain()
    rec.pump()
    url = "example.com/s%d" % rng.randint(0, 99) if new_page else "example.com/start"
    chrome(probe, url)
    ech = echoes(t, rng)

    def during():
        probe.focus = (probe.screens[CHROME].elements[2], CHROME)
        th = threading.Thread(target=lambda: [rec.feed(e) for e in entry_events(entry, t)])
        th.start()
        th.join()
        chrome(probe, url, extra=ech, title=rng.choice(["Search", t[:30] + " - Search"]))
        if rng.random() < 0.5:
            probe.focus = (BODY, CHROME)
    probe.hook = during
    clock.now += 1
    rec.pump()
    rec.drain()
    rec.pump()
    return finish_clicking(rec, probe, clock, ech)


def s_stall(rng, t, which):
    p = Probe()
    chrome(p)
    rec, probe, clock = recorder(probe=p)
    rec.start()
    rec.feed(click(10, 105))
    rec.drain()
    rec.pump()
    gate = threading.Event()
    probe.stall[which] = gate
    rec.feed(click(10, 405))
    time.sleep(0.01)
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    for e in typed(t):
        rec.feed(e)
    ech = echoes(t, rng)
    chrome(probe, rng.choice(["example.com/start", "example.com/r"]), extra=ech)
    clock.now += rng.choice([0.05, 1.0])
    rec.pump()
    rec.look(CHROME)
    gate.set()
    rec.drain()
    rec.pump()
    clock.now += 1
    rec.pump()
    return finish_clicking(rec, probe, clock, ech)


def s_twoapps(rng, t):
    p = Probe()
    chrome(p)
    rec, probe, clock = recorder(probe=p)
    rec.start()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    for e in typed(t):
        rec.feed(e)
    ech = echoes(t, rng)
    probe.window(OTHER, "Messages", rng.choice(["Messages", t[:20]]), [el("AXTextField", "iMessage", x=0, y=0), *ech])
    probe.front, probe.focus = OTHER, (BODY, OTHER)
    rec.feed(click(5, 705))
    rec.drain()
    rec.pump()
    clock.now += 1
    rec.pump()
    return everything(rec.finish())


def s_perm(rng, t):
    p = Probe()
    chrome(p)
    rec, probe, clock = recorder(probe=p)
    rec.start()
    gate = threading.Event()
    if rng.random() < 0.5:
        probe.stall[rng.choice(["element_at", "focused", "where"])] = gate
    else:
        gate.set()
    ech = echoes(t, rng)
    rec.feed(click(10, 405))
    if rng.random() < 0.5:
        gate.set()
        rec.drain()
        rec.pump()
    probe.focus = (probe.screens[CHROME].elements[2], CHROME)
    for e in typed(t):
        rec.feed(e)
    chrome(probe, rng.choice(["example.com/start", "example.com/x"]), extra=ech)
    if rng.random() < 0.5:
        clock.now += 1
        rec.pump()
    if rng.random() < 0.5:
        rec.look(CHROME)
    probe.focus = (BODY, CHROME)
    rec.feed(click(5, 705))
    if rng.random() < 0.5:
        clock.now += 1
        rec.pump()
    gate.set()
    rec.drain()
    rec.pump()
    clock.now += 1
    rec.pump()
    return everything(rec.finish())


SCENARIOS = {"midread-type-newpage": lambda r, t: s_midread(r, t, "type", True),
             "midread-type-samepage": lambda r, t: s_midread(r, t, "type", False),
             "midread-paste": lambda r, t: s_midread(r, t, "paste", True),
             "midread-fill": lambda r, t: s_midread(r, t, "fill", True),
             "midread-drag": lambda r, t: s_midread(r, t, "drag", True),
             "midread-secure": lambda r, t: s_midread(r, t, "secure", True),
             "stall-element_at": lambda r, t: s_stall(r, t, "element_at"),
             "stall-focused": lambda r, t: s_stall(r, t, "focused"),
             "stall-where": lambda r, t: s_stall(r, t, "where"),
             "twoapps": s_twoapps, "permutations": s_perm}


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_fuzz(name):
    fn = SCENARIOS[name]
    for seed in range(20):
        t = rand_text(random.Random(seed))
        out = fn(random.Random(seed), t)
        base = fn(random.Random(seed), "Q" * len(t))
        bad = {g for g in grams(t) if g.strip() and g in out and g not in base}
        assert not bad, (seed, t[:30], sorted(bad)[:3])


@pytest.mark.parametrize("echo_role,same_page,focus_editing", [
    ("AXLink", False, True), ("AXHeading", False, True), ("AXStaticText", False, True), ("AXRow", False, True),
    ("AXLink", True, True), ("AXLink", True, False)])
def test_a_settle_read_that_spans_the_first_key_counts_nothing(echo_role, same_page, focus_editing):
    """d_midread.py: a read that starts before the first key and ends after it."""
    p = Probe()
    chrome(p)
    rec, probe, clock = recorder(probe=p)
    rec.start()
    rec.feed(click(10, 105))
    rec.drain()
    rec.pump()
    url = "example.com/start" if same_page else "example.com/search"
    chrome(probe, url, title="Search")

    def during():
        probe.focus = (probe.screens[CHROME].elements[2], CHROME)
        t = threading.Thread(target=lambda: [rec.feed(e) for e in typed("Project Falcon")])
        t.start()
        t.join()
        chrome(probe, url, title="Search", extra=[el(echo_role, "Results for Project Falcon", x=0, y=700),
                                                   el("AXButton", "Project Falcon plan", x=0, y=760)])
        if not focus_editing:
            probe.focus = (BODY, CHROME)
    probe.hook = during
    clock.now += 1.0
    rec.pump()
    assert not [l for l in rec.clean_labels if "Falcon" in l]
    rec.drain()
    rec.pump()
    probe.focus = (BODY, CHROME)
    rec.feed(click(10, 765))
    rec.drain()
    clock.now += 1
    rec.pump()
    assert "Falcon" not in everything(rec.finish())


@pytest.mark.parametrize("seed", range(10))
def test_at_session_level_a_read_spanning_the_first_keys_reaches_no_file(tmp_path, seed):
    """d_session.py."""
    rng = random.Random(seed)
    t = "".join(rng.choice(POOLS[seed % 5]) for _ in range(rng.choice([3, 9, 30, 120, 400])))

    def run(home, text):
        model = FakeModel(reply_for(lessons=["In Google Chrome, click 'Sign in'"], readback="You clicked 'Sign in'."))
        sess, brain, logs, _, _, events = watched(home, deliberate=model)
        probe = Probe()
        chrome(probe, "example.com/start")
        sess.demo.probe = probe
        sess.submit_text("watch me")
        sess.tick(0)
        sess.control.observe(click(10, 105))
        sess.demo.recorder.drain()
        sess.tick(0)
        chrome(probe, "example.com/search", title="Search")

        def during():
            probe.focus = (probe.screens[CHROME].elements[2], CHROME)
            th = threading.Thread(target=lambda: [sess.control.observe(e) for e in typed(text)])
            th.start()
            th.join()
            chrome(probe, "example.com/search", title=f"{text[:30]} - Search",
                   extra=[el("AXLink", text[:60], x=0, y=700), el("AXHeading", "Results for " + text[:40], x=0, y=740),
                          el("AXButton", "Open " + text[:20], x=0, y=780)])
        probe.hook = during
        sess.clock.sleep(1.0)
        sess.tick(0)
        sess.demo.recorder.drain()
        sess.tick(0)
        probe.focus = (BODY, CHROME)
        sess.control.observe(click(10, 785))
        sess.demo.recorder.drain()
        sess.clock.sleep(1.0)
        sess.tick(0)
        sess.submit_text("done")
        run_until_idle(sess)
        files = "".join(p.read_text(errors="ignore") for p in home.rglob("*") if p.is_file())
        return "\n".join(logs) + json.dumps(model.prompts, ensure_ascii=False) + json.dumps(events, default=str) + files

    out, base = run(tmp_path / "a", t), run(tmp_path / "b", "Q" * len(t))
    assert not {g for g in grams(t) if g.strip() and g in out and g not in base}
