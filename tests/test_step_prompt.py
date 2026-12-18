"""A smaller prompt per step: every token is read again on each pass (Qwen4 on Ollama reuses its cache only for
an identical prompt), so the system prompt is compact, elements are chosen by relevance, and context is capped.
The size of each part is logged. Fakes only."""

import importlib.util
import json
from pathlib import Path

from fakes import FakeApp, live_session, run_until_idle
from prompt_fixtures import LESSONS, RECENT, SKILLS, bench_form, native_app
from wingman.live.protocol import LiveContext, live_system_prompt, step_elements
from wingman.memory import RunLog
from wingman.perception import Element, Geometry, Observation
from wingman.skills import Skill, SkillStore


def context(obs, with_image=False):
    return LiveContext(requests=["fill in the contact form with my details and press Submit"], recent=RECENT,
                       app=obs.app, elements=step_elements(obs, with_image), lessons=LESSONS, skills=SKILLS)


def test_the_system_prompt_is_small_and_keeps_the_rules_real_runs_needed():
    full = live_system_prompt(True, False, 1000, 3, True, True, True)
    assert len(full) // 4 <= 520 and len(live_system_prompt(False, False, 0, 3)) // 4 <= 430  # was ~1050
    for rule in ("never type anything the user did not say", "Do exactly what was asked", '"check"', "First:",
                 "A second check line ends the reply", "Repeat an action only on purpose", "targets stay put", "without clicking a canvas", "Stop when the screen shows it is done",
                 'replaces what is in it; add "append": true', 'value="" means EMPTY', '"risky": true'):
        assert rule in full, rule
    bare = live_system_prompt(False, False, 0, 3)
    assert '"action": "skill"' not in bare and '"action": "watch"' not in bare and '"action": "automate"' not in bare


def test_elements_by_relevance():
    lines = step_elements(bench_form(), with_image=False)
    assert '[4] TextField label="Full name" value=""' in lines  # every control, its state literal
    assert not any(" x=" in l for l in lines)  # no positions without a screenshot
    assert not any("Image" in l for l in lines)  # an image that shows nothing
    assert '[3] StaticText text="Full name"' not in lines  # a caption that repeats its field's label
    assert any(l.endswith('…"') and len(l) < 90 for l in lines if "StaticText" in l)  # long text shortened
    assert lines[-1] == '[29] Button text="New Tab"'  # browser controls last
    with_shot = step_elements(Observation("Chrome", bench_form().elements, Geometry(800, 600, 800, 600),
                                          content=bench_form().content), with_image=True)
    assert all(" x=" in l for l in with_shot)
    blank = Observation("App", [Element(1, "AXButton", "", "", 10, 10, 20, 20)], content=1)
    assert step_elements(blank, False) == ['[1] Button text="" x=20 y=20']  # no text: its position still matters


def test_caps_on_controls_and_static_text():
    many = [Element(i, "AXStaticText", f"line {i}", "", 0, i, 10, 10, interactive=False) for i in range(1, 80)]
    many += [Element(100 + i, "AXButton", f"b{i}", "", 0, 0, 10, 10) for i in range(20)]
    obs = Observation("App", many, content=len(many))
    lines = step_elements(obs, False, max_controls=5, max_text=10)
    assert sum("StaticText" in l for l in lines) == 10 and sum("Button" in l for l in lines) == 5


def test_recent_lessons_and_skills_are_capped():
    text = context(bench_form()).render()
    recent = text.split("WHAT YOU DID (most recent last):\n")[1].splitlines()
    assert len(recent) == 6 and recent[0].startswith("[Google Chrome] Typing “some text number 6")
    assert text.count("- (Google Chrome) Lesson") == 4 and text.count("- skill_") == 4


def test_only_skills_for_this_app_are_offered(tmp_path):
    store = SkillStore(tmp_path)
    store.save(Skill(name="send_form", kind="macro", app="Google Chrome", request="send the form"))
    store.save(Skill(name="send_mail", kind="macro", app="Mail", request="send the form by mail"))
    names = [l.split("(")[0] for l in store.for_prompt("send the form", "Google Chrome", here=("", ""), off_machine=False)]
    assert names == ["send_form"]
    assert len(store.for_prompt("send the form", "Google Chrome", off_machine=False)) == 2


def test_before_and_after_on_the_fixtures():
    system = live_system_prompt(True, False, 1000, 3, True, True, True)
    form, native = context(bench_form()).token_estimate(system), context(native_app()).token_estimate(system)
    assert form["total"] <= 1150 and native["total"] <= 1450  # were ~1920 and ~2350 (system ~1050, 150 elements)
    assert form["system"] == len(system) // 4
    assert set(form) == {"stable", "new", "screen", "elements", "recent", "plan", "nudge", "found", "system", "total"}


def test_each_pass_logs_its_size(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Go")
    sess, brain, logs = live_session(tmp_path, [[{"action": "done", "summary": "x"}]], app)
    sess.run_log = RunLog(tmp_path / "run.jsonl")
    sess.submit_text("start")  # not "go": that names the one Go button (an instant click, no pass)
    run_until_idle(sess)
    record = [json.loads(l) for l in (tmp_path / "run.jsonl").read_text().splitlines()][-1]
    assert record["tokens_est"]["total"] > record["tokens_est"]["system"] > 300
    assert record["input_tokens"] is None  # the fake brain reports none; a real client's last_usage does


def test_probe_pass_prints_the_breakdown():
    path = Path(__file__).resolve().parents[1] / "scripts" / "probe_pass.py"
    spec = importlib.util.spec_from_file_location("probe_pass", path)
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    from wingman.config import ModelProfile

    obs = bench_form()
    system, ctx, img = probe.build_context("Google Chrome", obs.elements, None, None, "send it", 768, False,
                                           ModelProfile(name="q", provider="ollama", model="m"), content=obs.content)
    line = probe.breakdown(system, ctx, reported=1234)
    assert line.startswith("tokens (est.): system ") and line.endswith("; reported input 1234")


def test_the_check_line_is_asked_short_and_a_routine_only_for_timed_tasks():
    # measured on qwen4 (docs/experiments.md, 2026-12-17 "Acting sooner"): the check line came before every first
    # action and took 0.9-1.2 s to write; asked for under 10 words, the first action came ~0.5 s sooner
    full = live_system_prompt(True, False, 1000, 3, True, True, True)
    assert '"check": "<under 10 words: screen vs request>"' in full
    assert '(a timed task: it must react within a second)' in full and "a loop or a game" not in full
