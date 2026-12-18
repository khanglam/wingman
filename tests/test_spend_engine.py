"""The engine's side of spend (live/engine.py, engine_frames.py, engine_task.py): cost per task in TaskEnd and the
task_end record, the pause at a hard cap, a failing Reactive model backing off and stopping, and letting go of models
after a task. Fakes only: no screen, no network, no model."""

import time
from types import SimpleNamespace

import pytest

from test_engine import ColourBrain, cloud_brain, engine, run_until
from wingman.config import ModelProfile, Settings
from wingman.live import events as ev
from wingman.live import spend
from wingman.live.engine import Knobs, _TaskState
from wingman.live.engine_parts import ERRORS_BACKOFF, ERRORS_STOP
from wingman.live.spend import CapReached
from wingman.models import Usage

HOSTED = ModelProfile(name="hosted", provider="openai", model="gpt-x", base_url="http://api.example/v1",
                      input_usd_per_mtok=1.0, output_usd_per_mtok=4.0)


def with_task(e, request="do it"):
    """The engine with a task under way, as a new instruction starts one (TaskStart begins its spend)."""
    got = []
    e.events.sink = got.append
    e.task_active, e.task_no = True, e.task_no + 1
    e.events.task = e.task_no
    e.events(ev.TaskStart(request=request))
    return got


def test_a_task_end_carries_the_tasks_hosted_spend_by_role_and_model_and_the_days_total():
    e, app, logs, records = engine(ColourBrain())
    ledger = spend.ledger()
    ledger.charge(Usage(input_tokens=1000, output_tokens=0), profile=HOSTED, role="text brain")  # an earlier task
    got = with_task(e)
    ledger.charge(Usage(input_tokens=10_000, output_tokens=0), profile=HOSTED, role="text brain")
    ledger.charge(Usage(input_tokens=5_000, output_tokens=0), profile=HOSTED, role="advisor")
    ledger.charge(Usage(input_tokens=5_000, output_tokens=0), profile=HOSTED, role="advisor")
    e._end_task("✅ done")
    end = next(x for x in got if isinstance(x, ev.TaskEnd))
    assert end.cost == pytest.approx(0.02) and end.day_cost == pytest.approx(0.021)
    assert [(b["role"], b["model"], b["calls"]) for b in end.spend] == [("text brain", "gpt-x", 1),
                                                                         ("advisor", "gpt-x", 2)]
    record = next(r for r in records if r.get("event") == "task_end")
    assert record["cost"] == pytest.approx(0.02) and record["day_cost"] == pytest.approx(0.021)
    assert e.last_spend["cost"] == pytest.approx(0.02)
    assert spend.task_line(e.last_spend).startswith(
        "hosted spend: $0.020 (Planner Model (Slow) gpt-x $0.010, Advisor gpt-x")


def test_a_local_only_task_ends_with_zero_hosted_spend():
    e, app, logs, records = engine(ColourBrain())
    spend.ledger().charge(Usage(input_tokens=1000, output_tokens=0), profile=HOSTED)  # before the task
    got = with_task(e)
    e._end_task("✅ done")
    end = next(x for x in got if isinstance(x, ev.TaskEnd))
    assert end.cost == 0 and end.spend == () and end.day_cost == pytest.approx(0.001)
    assert spend.task_line(e.last_spend).startswith("hosted spend: $0 (local models only)")


def test_at_a_hard_cap_the_acting_model_pauses_the_task_with_one_plain_line():
    e, app, logs, records = engine(ColourBrain())
    got = with_task(e)
    ledger = spend.ledger()
    ledger.set_caps(hourly=0.01, soft=0.005, daily=10)
    ledger.charge(Usage(input_tokens=10_000, output_tokens=0), profile=HOSTED)  # $0.01: the cap
    ledger.charge(Usage(input_tokens=1_000, output_tokens=0), profile=HOSTED)   # a call in flight ends past it
    try:
        ledger.admit(HOSTED, 100)
    except CapReached as refused:
        e._failure("the model", refused)  # the text brain's call, refused before it was sent
        e._failure("the model", refused)
    assert e.control.paused.is_set() and e.task_active  # paused, not ended
    said = [line for line in logs if "Paused: hosted models reached the hourly cap" in line]
    assert len(said) == 1 and "$0.01" in said[0]
    budgets = [x for x in got if isinstance(x, ev.Budget)]
    assert budgets and budgets[-1].state == "paused" and budgets[-1].cap == "hourly"
    assert (ledger.hourly, ledger.soft, ledger.daily) == (0.01, 0.005, 10)  # never raised by itself
    e.resume()
    e.tick(0.01)
    assert (ledger.hourly, ledger.soft, ledger.daily) == (0.01, 0.005, 10)


def test_spend_lines_from_other_threads_are_said_once_and_the_panel_hears_the_state():
    e, app, logs, records = engine(ColourBrain())
    got = with_task(e)
    unpriced = ModelProfile(name="nameless", provider="openai", model="n", base_url="http://api.example/v1")
    ledger = spend.ledger()
    ledger.charge(Usage(input_tokens=10, output_tokens=1), profile=unpriced)
    ledger.charge(Usage(input_tokens=10, output_tokens=1), profile=unpriced)
    assert sum("nameless has no prices set" in line for line in logs) == 1
    assert any(isinstance(x, ev.Budget) for x in got)


def test_the_reactive_loop_slows_at_the_soft_target_counting_every_hosted_call():
    brain = cloud_brain()
    e, app, logs, _ = engine(brain, knobs=Knobs(max_hz=8))
    e.spend.set_caps(hourly=5, soft=0.01, daily=10)
    st = _TaskState("g", 1, "a", time.monotonic())
    from wingman.live.engine import FrameDiff

    st.diff = FrameDiff()
    assert e.max_hz(st) == 8
    e.spend.charge(Usage(input_tokens=20_000, output_tokens=0), profile=HOSTED, role="advisor")  # not the fast model
    assert e.max_hz(st) < 8


# ---------------------------------------------------------------------------------------------- a failing Reactive model


class FailingBrain(ColourBrain):
    def __init__(self, error="HTTP 503: busy", **kw):
        super().__init__(**kw)
        self.error = error

    def decide(self, obs):
        self.seen.append(obs)
        raise RuntimeError(self.error)


def test_a_failing_reactive_model_is_asked_less_and_less_often():
    e, app, logs, _ = engine(FailingBrain())
    st = _TaskState("g", 42, "Chrome", time.monotonic(), brain=e.reactive)
    st.diff = None
    for errors, gap in ((1, 0.5), (2, 1.0), (3, 2.0), (4, 4.0), (7, 4.0)):
        st.errors_row, st.last_ask = errors, time.monotonic() - gap + 0.1
        assert not e._may_ask(st), errors  # inside its back-off gap
        st.last_ask = time.monotonic() - gap - 0.05
        assert e._may_ask(st), errors
    assert ERRORS_BACKOFF == (0.5, 1.0, 2.0, 4.0)


def test_a_reactive_model_failing_eight_times_in_a_row_pauses_with_one_line(monkeypatch):
    monkeypatch.setattr("wingman.live.engine_frames.ERRORS_BACKOFF", (0.0,))
    e, app, logs, _ = engine(FailingBrain(delay=0))
    deadline = time.monotonic() + 5
    why = e.run("press on green", 42, app="Google Chrome", title="Reaction - Google Chrome",
                should_stop=lambda: "timeout" if time.monotonic() > deadline else "")
    assert why == "errors"
    assert sum(f"failed {ERRORS_STOP} times in a row" in line for line in logs) == 1
    assert app.log == []  # nothing was pressed


def test_a_refused_key_ends_the_reactive_models_task(monkeypatch):
    monkeypatch.setattr("wingman.live.engine_frames.ERRORS_BACKOFF", (0.0,))
    e, app, logs, _ = engine(FailingBrain(error="OpenAI rejected the API key (HTTP 401)", delay=0))
    deadline = time.monotonic() + 5
    why = e.run("press on green", 42, app="Google Chrome", title="Reaction - Google Chrome",
                should_stop=lambda: "timeout" if time.monotonic() > deadline else "")
    assert why == "auth"
    assert sum("did not accept the key" in line for line in logs) == 1


def test_a_call_the_ledger_refused_is_not_counted_as_the_model_failing():
    brain = cloud_brain()
    e, app, logs, _ = engine(brain, knobs=Knobs(fps=100, max_hz=100))
    e.spend.set_caps(hourly=0, soft=0, daily=0)
    why = run_until(e, 1, app=app)
    assert why == "budget" and brain.seen == []  # never asked
    assert sum("Hosted models are off: the hourly cap is $0" in line for line in logs) == 1  # $0: off, said once


# ---------------------------------------------------------------------------------------------- closing models


def test_after_a_task_the_engine_keeps_the_models_the_next_task_needs(monkeypatch):
    from wingman import models

    e, app, logs, _ = engine(cloud_brain())
    e.s = Settings(home=None, models={n: ModelProfile(name=n, provider="ollama", model=n + "-m")
                                      for n in ("qwen4", "careful", "coder")},
                   default_model="qwen4", live_model="qwen4", deliberate_model="careful", coder_model="coder")
    e._brain = SimpleNamespace(profile=e.s.profile("qwen4"))
    kept = []
    monkeypatch.setattr(models, "release_after_task", lambda keep: kept.append(keep) or ["coder-m"])
    e._opened.add(id(e.reactive))
    e._release_models()
    assert kept == [{"qwen4-m", "careful-m"}]  # the text brain, triage and checking (qwen4), careful; not the coder
    assert id(e.reactive) not in e._opened  # a cloud Reactive model is warmed again before its next task


def test_models_are_let_go_after_the_tasks_learning(monkeypatch):
    e, app, logs, _ = engine(ColourBrain())
    order = []
    monkeypatch.setattr(e, "_release_models", lambda: order.append("release"))
    e.skills.learner.submit("learning", lambda: order.append("learn"))
    with_task(e)
    e._end_task("✅ done")
    assert e.wait_for_learning(5)
    assert order == ["learn", "release"]


# ---------------------------------------------------------------------------------------------- wingman run


def test_wingman_run_prints_the_tasks_spend_in_one_line(tmp_path, monkeypatch, capsys):
    from wingman import cli

    class Agent:
        session = SimpleNamespace(run_dir=None, stop_task=lambda: None, submit_text=lambda t: None)

        def run(self, request, timeout):
            return {"success": True, "spend": {"cost": 0.0123, "day": 1.5, "by": [
                {"role": "text brain", "model": "gpt-x", "cost": 0.0123, "calls": 2, "estimated": 0}]}}

        def close(self):
            pass

    monkeypatch.setattr(cli, "_settings", lambda args, notes=None: Settings(home=tmp_path))
    monkeypatch.setattr(cli, "_engine", lambda s, args: Agent())
    import queue

    no_terminal: queue.Queue = queue.Queue()
    no_terminal.put(None)
    monkeypatch.setattr("wingman.live.console.read_lines", lambda read: no_terminal)
    args = SimpleNamespace(goal=["do", "it"], dry_run=False, say=False, model=None, config=None)
    assert cli.cmd_run(args) == 0
    out = capsys.readouterr().out.splitlines()
    assert "hosted spend: $0.012 (Planner Model (Slow) gpt-x $0.012 ×2) · today $1.50" in out


def test_warming_a_cloud_reactive_model_at_a_cap_pauses_instead_of_failing_to_start():
    from wingman.live import reactive

    class Capped:
        profile = None

        def stream(self, *a, **k):
            raise CapReached("⏸  Paused: hosted models reached the hourly cap ($5.00: $5.00 spent).", "hourly")
            yield

    brain = reactive.OpenAIReactive(client=Capped(), tls_inspected=lambda host: False)
    brain.warm_usage.append("from an earlier task")
    brain.profile.api_key = lambda: "x"
    with pytest.raises(CapReached):
        brain.warm()  # the earlier warming does not hide this one's refusal
    e, app, logs, _ = engine(ColourBrain())
    with_task(e)
    e._spend_pause("⏸  Paused: hosted models reached the hourly cap ($5.00: $5.00 spent).")
    assert e.control.paused.is_set() and e.task_active


def test_a_run_whose_call_the_ledger_refused_stops_at_the_cap_even_when_the_estimates_differ():
    e, app, logs, _ = engine(cloud_brain())
    st = _TaskState("g", 42, "Chrome", time.monotonic(), run=7, brain=e.reactive)
    from wingman.live.brains import BrainEvent, Observation

    line = "⏸  Paused: hosted models reached the hourly cap ($5.00: $4.99 spent in the last hour)."
    e._handle(st, BrainEvent("say", Observation("g", run=7), error=f"CapReached: {line}", halt="spend cap"))
    assert st.errors_row == 0  # not the model failing
    assert e._stop_reason(st, lambda: "") == "budget" and e._budget_line == line


# ---------------------------------------------------------------------------------------------- notices


def test_the_engines_own_lines_are_published_as_notices_and_still_said():
    e, app, logs, _ = engine(ColourBrain())
    got = with_task(e)
    st = _TaskState("g", 42, "Google Chrome", time.monotonic(), run=1)
    e._give_back(st, "you moved the mouse")
    e.s.failure_retries = 3
    e._sleep_unless_stopped = lambda seconds: None
    e.brain = SimpleNamespace(profile=None)  # a hosted model: no local server to wait for
    e._failure("the model", RuntimeError("connection refused"))
    e._paused_at, e._pause_why = e.clock() - 12, "you"
    e._took_over_note()
    e.brain = SimpleNamespace(profile=ModelProfile(name="q", provider="ollama", model="q"))
    e.s.model_wait_seconds = 5
    e.model_server_up = lambda base: True
    assert e._wait_for_model_server()
    notices = [(n.what, n.line, n.task) for n in got if isinstance(n, ev.Notice)]
    assert [w for w, _, _ in notices] == ["cursor", "model_error", "took_over", "model_server", "model_server"]
    assert all(task == e.task_no for _, _, task in notices)
    assert notices[0][1].startswith("Gave your cursor back (you moved the mouse)")  # the mark stays in the log
    assert notices[1][1] == "the model failed (1× in a row): connection refused"
    assert notices[2][1] == "You took over for 12 s"
    assert notices[3][1].startswith("The local model server is not answering")
    assert any(line.startswith("🖱 Gave your cursor back") for line in logs)  # said as before
    assert any(line.startswith("⏳ The local model server is not answering") for line in logs)


# ---------------------------------------------------------------------------------------------- late learning


def test_background_learning_is_stamped_with_the_task_it_was_submitted_for():
    import threading

    e, app, logs, _ = engine(ColourBrain())
    got = with_task(e)
    first = e.task_no
    release, done = threading.Event(), threading.Event()

    def learn():  # finishes after the next task has started
        release.wait(5)
        e.events(ev.CallStart(id=99, role="coder", model="m", cloud=False))
        e.events(ev.Learned(lines=("Use ⌘L to reach the address bar.",)))
        done.set()

    e.skills.learner.submit("lessons", learn)
    e.task_no += 1
    e.events.task = e.task_no  # the next task is under way
    release.set()
    assert done.wait(5)
    late = [x for x in got if isinstance(x, (ev.CallStart, ev.Learned))]
    assert [x.task for x in late] == [first, first]
    e.events(ev.Say(text="next"))
    assert got[-1].task == e.task_no  # the engine's own events: the current task, as before
    e.events.task = 0
    e.skills.learner.submit("between tasks", lambda: e.events(ev.Learned(lines=("x",))))
    e.events.task = 5
    assert e.skills.learner.drain(5)
    assert got[-1].task == 0  # submitted between tasks: no task's card


def test_a_role_override_holds_for_its_own_callers_context_and_survives_a_rewrap():
    import threading
    from dataclasses import replace

    from wingman.author import Interruptible, plain_text
    from wingman.live.engine import Metered

    roles, gate, inside = [], threading.Event(), threading.Event()

    class Eng:
        def call_started(self, role, profile):
            roles.append(role)
            return role

        def call_ended(self, call, *a, **k):
            pass

    class Client:
        profile = replace(HOSTED, json_mode=True)

        def complete(self, system, text, image_jpeg=None, **kw):
            return "ok"

    client = Metered(Client(), "careful", Eng())
    learner = threading.Thread(target=lambda: (inside.wait(5), client.complete("s", "u"), gate.set()))
    learner.start()
    with client.as_role("read-back"):
        inside.set()
        assert gate.wait(5)  # a learner call on another thread while the read-back is under way
        Interruptible(client, lambda: (lambda: False)).complete("s", "u")  # run on a thread of its own
        plain_text(client).complete("s", "u")  # the plain-text twin made inside the block
    client.complete("s", "u")
    assert roles == ["careful", "read-back", "read-back", "careful"]


def test_a_throttle_line_clears_when_the_hour_falls_back_with_no_task_running():
    from wingman.live.face import Face

    now = [1_000_000.0]
    e, app, logs, _ = engine(ColourBrain())
    ledger = spend.Spend(clock=lambda: now[0], hourly=5, soft=0.01, daily=10)
    e.spend = ledger
    ledger.listen(e._spend_changed)
    e.clock = lambda: now[0]
    face = Face(clock=lambda: now[0])
    e.events.sink = face.apply
    ledger.charge(Usage(input_tokens=20_000, output_tokens=0), profile=HOSTED)  # $0.02: past the soft target
    assert face.budget.state == "throttled" and face.budget_line() is not None
    now[0] += 3601  # an hour later: nothing charged since, no task
    e._take_inputs = lambda timeout: None
    e.tick(0)
    assert face.budget.state == "ok" and face.budget_line() is None
