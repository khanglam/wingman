"""The headless agent (a live session without the panel) and `wingman bench`, with fakes only."""

from argparse import Namespace
from pathlib import Path

import pytest

from fakes import FakeApp, FakeModel, FakeScreen, ScriptedBrain
from wingman.bench.harness import BenchResult
from wingman.config import Settings
from wingman.control import Control
from wingman.live import headless
from wingman.live.headless import HeadlessAgent, HeadlessError
from wingman.skills import SkillStore

COMPLETE = {"check": "the request is done", "complete": True}
COUNT_TO_2 = '''```python
def run(w):
    while not w.has_text("Count 2"):
        w.click(w.find(role="Button", label="Add")[0])
        w.wait_change(timeout=1, settle=0.02)
    w.done("the screen shows Count 2")
```'''


def counter_app():
    app = FakeApp(name="Google Chrome", pid=42)
    count = {"n": 0}

    def bump(a, action):
        count["n"] += 1
        a.elements[1].label = f"Count {count['n']}"

    app.add("AXButton", "Add", handler=bump)
    app.add("AXStaticText", "Count 0")
    return app, count


def agent(tmp_path, passes, app, coder=None, front=("Google Chrome", 42), brain=None, **kw):
    s = Settings(home=tmp_path)
    logs = []
    a = HeadlessAgent(s, log=logs.append, brain=brain or ScriptedBrain(passes), observer=app, executor=app,
                      screen=FakeScreen(), control=Control(), clients=(None, coder), frontmost=lambda: front,
                      poll=0.005, **kw)
    a.session._pid_for_app = lambda name: app.pid
    a.session._grab_window = lambda pid: None
    return a, logs


def test_a_run_reports_the_sessions_own_record_and_a_warm_rerun_uses_the_saved_skill(tmp_path):
    app, count = counter_app()
    request = "count to two"
    a, logs = agent(tmp_path, [[{"action": "automate", "goal": "click Add until Count 2"}], [COMPLETE], [COMPLETE]],
                    app, coder=FakeModel([COUNT_TO_2], name="coder"))
    a.session.skills.triager = FakeModel(lambda system, text: '{"kind": "routine", "reason": "fake"}', "triage")
    try:
        cold = a.run(request, timeout=10, app="Google Chrome")
        assert cold["success"] and cold["method"] == "routine" and not cold["timed_out"]
        assert cold["used_saved_skill"] is False and cold["skills_saved"] == ["count_two"]
        assert cold["passes"] == 2 and cold["actions"] == 2 and cold["models"]["coder"] == "coder"
        assert SkillStore(tmp_path).get("count_two").request == request
        app.elements[1].label, count["n"] = "Count 0", 0
        warm = a.run(request, timeout=10, app="Google Chrome")
        assert warm["success"] and warm["fast_path"] and warm["used_saved_skill"]
        assert warm["used_skills"] == ["count_two"] and warm["method"] == "routine"
        assert warm["passes"] == 1 and warm["skills_saved"] == [] and count["n"] == 2
        asked = a.session.brain.calls[-1]["prompt"].split("NEW FROM THE USER")[0]
        assert asked.count("- count to two") == 1  # this request only: the earlier conversation was forgotten
    finally:
        a.close()
    assert not a._thread.is_alive()


def test_risky_actions_are_denied_unless_a_confirm_policy_allows_them(tmp_path):
    app = FakeApp(name="Google Chrome", pid=42)
    app.add("AXButton", "Submit")
    passes = [[{"action": "click", "element": 1, "risky": True}], [{"action": "done", "summary": "ok"}]]
    a, _ = agent(tmp_path, passes * 2, app)
    try:
        a.run("submit it", timeout=10)
    finally:
        a.close()
    assert app.log == []
    b, _ = agent(tmp_path, passes, app, confirm=lambda d, r: True)
    try:
        b.run("submit it", timeout=10)
    finally:
        b.close()
    assert app.log == [("click", "Submit", None)]


def test_the_target_app_must_come_to_the_front(tmp_path, monkeypatch):
    monkeypatch.setattr(headless, "FRONT_TIMEOUT", 0.05)
    app, _ = counter_app()
    a, _ = agent(tmp_path, [[COMPLETE]], app, front=("Terminal", 5))
    try:
        with pytest.raises(HeadlessError, match="Google Chrome did not come to the front.*Terminal is in front"):
            a.run("count", timeout=10, app="Google Chrome")
        assert a.session.brain.calls == []
        with pytest.raises(HeadlessError):  # with a kept folder (the bench), the reason is written in it
            a.run("count", timeout=10, app="Google Chrome", keep=tmp_path / "kept")
        assert "did not come to the front" in (tmp_path / "kept" / "agent.log").read_text()
    finally:
        a.close()


def test_a_run_that_does_not_end_is_stopped_at_the_timeout(tmp_path):
    class StuckBrain(ScriptedBrain):
        def stream(self, system, prompt, image, cancel):
            self.calls.append({"system": system, "prompt": prompt})
            cancel.wait(5)  # thinks until it is interrupted
            return iter(())

    app, _ = counter_app()
    a, logs = agent(tmp_path, [], app, brain=StuckBrain([]))
    try:
        result = a.run("think forever", timeout=0.2)
    finally:
        a.close()
    assert result["timed_out"] and not result["success"]
    assert any("stopping the task" in l for l in logs)


def test_use_home_switches_what_is_learned_and_read(tmp_path):
    app, _ = counter_app()
    a, _ = agent(tmp_path / "a", [], app)
    try:
        a.use_home(tmp_path / "b")
        assert a.session.skills.skills.dir == tmp_path / "b" / "skills" and a.s.home == tmp_path / "b"
    finally:
        a.close()


# ---------------------------------------------------------------- wingman bench


class FakeAgent:
    def __init__(self, settings, home=None, confirm=None, log=print):
        self.settings, self.home, self.confirm = settings, home, confirm
        self.homes, self.calls, self.closed, self.n = [home], [], False, 0

    def runs_done(self):
        return self.n

    def use_home(self, home):
        assert Path(home).exists()
        self.homes.append(home)

    def run(self, request, timeout, app=None, keep=None):
        self.n += 1
        self.calls.append((request, timeout, app))
        self.kept = getattr(self, "kept", []) + [keep]
        return {"success": True, "method": "step", "used_saved_skill": False}

    def close(self):
        self.closed = True


def bench_args(tmp_path, **kw):
    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\n')
    base = dict(tasks=[], model=None, deliberate=None, coder=None, repeats=1, label=None, fresh=False,
                timeout_scale=1.0, table=False, compare=None, results=None, config=config, keep=None)
    return Namespace(**{**base, **kw})


def fake_suite(record):
    def suite(task_ids, run_request, open_url, label, repeats, results_path, close_page, log, timeout_scale=1.0):
        record.update(task_ids=task_ids, label=label, repeats=repeats, results_path=results_path,
                      close_page=close_page, timeout_scale=timeout_scale)
        out = []
        for tid in task_ids:
            for _ in range(repeats):
                info = run_request(f"do {tid}", 100 * timeout_scale)  # the harness scales, as the real one
                out.append(BenchResult(tid, label, info["success"], {}, 1.0, "now", info=info))
        return out
    return suite


def test_bench_runs_every_supported_task_with_risky_actions_allowed(tmp_path, capsys):
    from wingman.bench.harness import close_chrome_windows_with
    from wingman.cli import cmd_bench

    made, record, logs = [], {}, []
    args = bench_args(tmp_path, coder="claude", timeout_scale=2.0)
    code = cmd_bench(args, make_agent=lambda *a, **k: made.append(FakeAgent(*a, **k)) or made[-1],
                     suite=fake_suite(record), log=logs.append)
    assert code == 0
    agent = made[0]
    assert record["task_ids"] == ["tictactoe", "reaction", "form", "grind", "vale", "calc", "textedit"]
    assert record["label"] == "qwen4+claude" and record["close_page"] is close_chrome_windows_with
    assert record["results_path"] == tmp_path / "bench" / "results.jsonl"
    assert agent.confirm("press Submit", "risky") is True and any("risky actions are allowed" in l for l in logs)
    assert record["timeout_scale"] == 2.0
    assert agent.calls[0] == ("do tictactoe", 200.0, "Google Chrome") and agent.closed  # scaled once, not twice
    assert agent.kept[0].name.startswith("01-") and agent.kept[0].parent.parent == tmp_path / "bench" / "runs"
    assert agent.home is None and agent.settings.coder_model == "claude"
    assert "| tictactoe | qwen4+claude | 1/1 |" in capsys.readouterr().out


def test_bench_fresh_gives_every_run_an_empty_home_and_cleans_up(tmp_path):
    from wingman.cli import cmd_bench

    made, record = [], {}
    args = bench_args(tmp_path, tasks=["tictactoe"], repeats=3, fresh=True)
    cmd_bench(args, make_agent=lambda *a, **k: made.append(FakeAgent(*a, **k)) or made[-1], suite=fake_suite(record),
              log=lambda *_: None)
    agent = made[0]
    assert record["label"] == "qwen4+qwen4-code cold"
    assert len(set(agent.homes)) == 3 and not any(Path(h).exists() for h in agent.homes)
    assert all(str(h) != str(tmp_path) for h in agent.homes)


def test_bench_rejects_unknown_tasks_and_prints_table_and_compare(tmp_path, capsys):
    import json

    from wingman.cli import cmd_bench, main

    assert main(["bench", "nope", "--config", str(bench_args(tmp_path).config)]) == 2
    path = tmp_path / "bench" / "results.jsonl"
    path.parent.mkdir(parents=True)
    rows = [BenchResult("form", "a", True, {"fields_correct": 5}, 3.0, "t", info={"used_saved_skill": False}),
            BenchResult("form", "b", False, {"fields_correct": 4}, 9.0, "t", info={"used_saved_skill": True})]
    path.write_text("\n".join(json.dumps(r.__dict__) for r in rows))
    assert cmd_bench(bench_args(tmp_path, table=True)) == 0
    assert "| form | a | 1/1 |" in capsys.readouterr().out
    assert cmd_bench(bench_args(tmp_path, compare=["a", "b"])) == 0
    assert "fields_correct 5 -> 4" in capsys.readouterr().out


def test_no_screen_frames_says_why_and_blames_the_permission_only_when_it_is_off():
    from wingman.live.headless import first_frame_problem

    class Screen:
        def __init__(self, frames, error=""):
            self.frames, self.last_error, self.waits = list(frames), error, []

        def wait_first_frame(self, timeout=10.0):
            self.waits.append(timeout)
            return self.frames.pop(0) if self.frames else None

    assert first_frame_problem(Screen([None, "frame"]), timeout=1, permitted=lambda: True) == ""  # retried once
    s = Screen([], error="RuntimeError: CGWindowListCreateImage returned NULL")
    assert first_frame_problem(s, timeout=10, permitted=lambda: True) == \
        "no screen frames after 20s: RuntimeError: CGWindowListCreateImage returned NULL"
    assert s.waits == [10, 10]
    msg = first_frame_problem(Screen([]), timeout=10, permitted=lambda: False)
    assert msg.startswith("no screen frames after 20s: the capture call returned nothing in time (Screen Recording is off")


def test_bench_passes_prints_where_each_pass_went(tmp_path, capsys):
    import json

    from wingman.cli import main

    run = tmp_path / "runs" / "20261217-120000-open-notes"
    run.mkdir(parents=True)
    timing = {"pass": 1, "read_s": 0.07, "first_token_s": 0.9, "first_action_s": 1.4, "model_s": 1.3,
              "actions_s": 0.05, "settle_s": 0.4, "total_s": 1.9}
    lines = [{"event": "task_start", "request": "open notes"},
             {"event": "pass", "input_tokens": 1500, "output_tokens": 60, "executed": 1, "timing": timing},
             {"event": "pass", "executed": 0, "timing": {**timing, "pass": 2, "first_action_s": None}}]
    (run / "run.jsonl").write_text("\n".join(json.dumps(r) for r in lines))
    (tmp_path / "c.toml").write_text(f'home = "{tmp_path}"\n')
    assert main(["bench", "--passes", "--config", str(tmp_path / "c.toml")]) == 0  # the newest run
    out = capsys.readouterr().out.splitlines()
    assert out[0].endswith("run.jsonl") and "1st action" in out[1]
    assert out[2].split()[:4] == ["1", "0.07", "0.90", "1.40"] and "1500/60" in out[2]
    assert out[3].split()[3] == "-" and out[4].startswith(" med")


def test_cursor_use_never_puts_every_engine_in_background_mode_however_it_was_started(tmp_path):
    """Settings ▸ cursor use "Never" (prefs.json) held only in the panel: `wingman run` and `wingman bench` built
    their runner in "drive" mode, so the real cursor and keyboard fallback was on (UAT round 1, bug 2)."""
    import json

    from wingman.cli import _settings, cmd_bench
    from wingman.config import load_settings

    (tmp_path / "prefs.json").write_text(json.dumps({"cursor": "never"}))
    args = bench_args(tmp_path, tasks=["tictactoe"])
    assert load_settings(args.config).cursor == "never"  # the benchmark's config-file-only load sees it too
    made = []
    cmd_bench(args, make_agent=lambda *a, **k: made.append(FakeAgent(*a, **k)) or made[-1], suite=fake_suite({}),
              log=lambda *_: None)
    assert made[0].settings.cursor == "never"
    run_args = Namespace(config=args.config, confirm=None, max_steps=None, no_learn=False, dry_run=False, brain=None,
                         reactive_model=None, model=None)
    s = _settings(run_args)  # what `wingman run` builds its HeadlessAgent from
    assert s.cursor == "never"
    a, _ = agent(tmp_path, [], FakeApp(name="Google Chrome", pid=42))
    try:
        assert a.session.runner.mode == "drive"  # Settings() without the choice: the default
    finally:
        a.close()
    s.home = tmp_path
    a = HeadlessAgent(s, log=lambda *_: None, brain=ScriptedBrain([]), observer=FakeApp(), executor=FakeApp(),
                      screen=FakeScreen(), control=Control(), clients=(None, None), frontmost=lambda: ("", None),
                      poll=0.005)
    try:
        assert a.session.runner.mode == "background"
    finally:
        a.close()


def test_the_config_file_can_say_never_too_and_either_never_wins(tmp_path):
    import json

    from wingman.config import load_settings

    config = tmp_path / "config.toml"
    config.write_text(f'home = "{tmp_path}"\ncursor = "never"\n')
    (tmp_path / "prefs.json").write_text(json.dumps({"cursor": "fallback"}))
    assert load_settings(config).cursor == "never"
    config.write_text(f'home = "{tmp_path}"\n')
    assert load_settings(config).cursor == "fallback"
    config.write_text(f'home = "{tmp_path}"\ncursor = "sometimes"\n')
    with pytest.raises(ValueError, match="cursor must be one of"):
        load_settings(config)


def test_a_run_reports_the_presses_dropped_in_its_own_runs_only(tmp_path):
    app = FakeApp(name="Google Chrome", pid=42)
    a, _ = agent(tmp_path, [[{"action": "done", "summary": "ok"}]], app)
    sess = a.session
    submit = sess.submit_text

    def with_drops(text):  # the drops the engine counted: an earlier request's run, and this request's
        sess.drops_by_run[sess._run_no] = {"key": {"other run": 4}}
        sess.drops_by_run[sess._run_no + 1] = {"key": {"changed": 2, "old": 1}, "click_at": {"stale": 1}}
        submit(text)

    sess.submit_text = with_drops
    try:
        result = a.run("do it", timeout=10)
    finally:
        a.close()
    assert result["dropped_presses"] == 3
    assert result["dropped_actions"] == {"key": {"changed": 2, "old": 1}, "click_at": {"stale": 1}}


class FollowsNotesBrain(ScriptedBrain):
    """A model that writes the note, and adds the owner's last line only when his standing instructions say so."""

    def stream(self, system, prompt, image, cancel, *, stable=""):
        import json

        from wingman.lessons import OWNER_BLOCK

        self.calls.append({"system": system, "prompt": f"{stable}\n\n{prompt}", "stable": stable})
        owner = OWNER_BLOCK in stable and "written by Wingman" in stable.split(OWNER_BLOCK)[1]
        if len(self.calls) == 1:
            text = "buy milk\nwritten by Wingman" if owner else "buy milk"
            yield json.dumps({"action": "type", "text": text, "element": 1}) + "\n"
        else:
            yield json.dumps(COMPLETE) + "\n"


def test_told_once_a_note_ends_the_run_cleanly_and_a_later_session_follows_it(tmp_path):
    from queue import Queue

    from wingman.lessons import OWNER_BLOCK, LessonStore
    from wingman.live.console import Console

    def checker(system, text):  # done only when the body has every line the owner asked for
        body = app.elements[0].value
        ok = "buy milk" in body and (OWNER_BLOCK not in text or body.endswith("written by Wingman"))
        return '{"complete": %s, "evidence": "the note", "missing": "the last line"}' % ("true" if ok else "false")

    app = FakeApp(name="TextEdit", pid=42)
    app.add("AXTextArea", "Body")
    first, logs = agent(tmp_path, [], app, front=("UserNotificationCenter", 99))
    first.session.apps = lambda: ["TextEdit"]
    lines = Queue()
    lines.put(None)
    try:
        noted = Console(first, lines, interactive=False).run_one(
            "Remember this: whenever you write a note in TextEdit, end it with a last line that says: written by "
            "Wingman")
    finally:
        first.close()
    assert noted["success"] and noted["passes"] == 0 and noted["noted"].startswith("Noted for TextEdit: Whenever")
    assert [l.app for l in LessonStore(tmp_path).all() if l.told] == ["TextEdit"]
    assert first.session.brain.calls == []

    second, logs = agent(tmp_path, [], app, front=("TextEdit", 42), brain=FollowsNotesBrain([]),
                         confirm=lambda what, why: True)  # he is there to say yes to his window
    second.session.skills.verifier = FakeModel(checker, "checker")
    second.session.apps = lambda: ["TextEdit"]
    try:
        done = second.run("Open TextEdit and write a note that says buy milk.", timeout=10)
    finally:
        second.close()
    assert done["success"], "\n".join(logs)
    assert app.elements[0].value == "buy milk\nwritten by Wingman"


def test_a_saved_skill_is_not_replayed_blindly_past_the_owners_note(tmp_path):
    from wingman.lessons import LessonStore
    from wingman.skills import Skill

    LessonStore(tmp_path).tell("TextEdit", "", "End every note with: written by Wingman.", "remember ...")
    app = FakeApp(name="TextEdit", pid=42)
    app.add("AXTextArea", "Body")
    a, logs = agent(tmp_path, [], app, front=("TextEdit", 42))
    driver = a.session.skills
    driver.verifier = driver.deliberate = None
    driver.fast = (Skill(name="note", kind="macro", app="TextEdit", site=""), {})
    try:
        assert driver.fast_ready() is False and driver.fast is None
    finally:
        a.close()
    assert any("not replaying note: you gave standing instructions for TextEdit" in l for l in logs)
