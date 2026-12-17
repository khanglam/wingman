"""The live session's skills side: run saved skills, have routines written for loops and games, record step-by-step
runs as macros, and learn after each task.

The session decides when (a fast path for a request it has seen before, a skill or automate line from the brain,
a task that keeps going in circles); this module does the work and keeps the per-task record that the score log,
skill statistics and learning are based on. A skill's own claim of success is never trusted: a routine that
finishes is only a candidate until the brain's next look at the screen confirms the request is complete.
"""

from __future__ import annotations

import queue
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

from wingman import author
from wingman.actions import Action
from wingman.perception import Observation
from wingman.routines import run_routine
from wingman.runner import resolve
from wingman.skills import Skill, SkillStore, parameterize, run_skill, slugify
from wingman.world import Budget, Halt, World, locator_for

MACRO_MIN_STEPS, MACRO_MAX_STEPS = 2, 25
RECORDED_FIELDS = ("kind", "text", "keys", "dy", "app", "url", "risky")


class Learner:
    """One background thread for the slow, after-the-fact model calls (naming skills, writing lessons), so the
    session stays responsive. Failures are logged and dropped."""

    def __init__(self, log: Callable[[str], None]):
        self.log = log
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def submit(self, label: str, fn: Callable[[], None]) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name="wingman-learner", daemon=True)
            self._thread.start()
        self._jobs.put((label, fn))

    def drain(self, timeout: float = 10.0) -> bool:
        """Wait until every submitted job has finished. True if it did in time."""
        deadline = time.monotonic() + timeout
        while self._jobs.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True

    def _work(self) -> None:
        while True:
            label, fn = self._jobs.get()
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - learning is best-effort
                self.log(f"(skipped {label}: {e})")
            finally:
                self._jobs.task_done()


@dataclass
class Task:
    """One request from the moment it arrives until it ends, with everything learning and scoring need."""

    started: float
    recent_start: int                     # where this task's lines begin in session.recent
    requests: list[str] = field(default_factory=list)
    apps: Counter = field(default_factory=Counter)
    steps: list[dict] = field(default_factory=list)  # recorded steps that changed the app
    batch: list[dict] = field(default_factory=list)  # the last batch's steps, kept once the app is seen changed
    learnable: bool = True                # only plain steps so far, all of them replayable
    corrected: bool = False               # you redirected it mid-task: the steps don't match one request
    method: str = ""                      # what did the work last: "step" | "macro" | "routine"
    skill_runs: dict = field(default_factory=dict)  # skill name -> [all ok, seconds]
    automate_tried: bool = False
    routine_attempts: int = 0
    candidate: tuple | None = None        # (code, memory, goal, seconds) of a routine that says it finished
    actions: int = 0
    passes: int = 0                       # brain passes, the verifying ones included
    fast_path: bool = False               # a saved skill ran before any model call
    used_skills: list = field(default_factory=list)  # saved skills that ran (not one written in this task)

    @property
    def goal(self) -> str:
        return "; ".join(self.requests)

    @property
    def app(self) -> str:
        return next((a for a, _ in self.apps.most_common() if a), "")


class SkillDriver:
    def __init__(self, session, skills: SkillStore | None = None, memory=None, deliberate=None, coder=None):
        self.session = session
        self.skills = skills
        self.memory = memory
        self.deliberate = deliberate
        self.coder = coder or deliberate
        self.task: Task | None = None
        self.fast: tuple[Skill, dict] | None = None  # a known skill to run before the next pass
        self.learner = Learner(session.log)
        self.finished = 0                  # tasks ended so far; last_score is the record of the newest one
        self.last_score: dict | None = None

    # ------------------------------------------------------------------ task lifecycle

    @property
    def _s(self):
        return self.session.s

    @property
    def _learning(self) -> bool:
        return self._s.learn

    def _task(self) -> Task:
        if self.task is None:
            self.task = Task(started=self.session.clock(), recent_start=len(self.session.recent))
        return self.task

    def begin(self, text: str | None, was_active: bool) -> None:
        """A new instruction arrived (typed or transcribed text; None for audio the brain has not written down)."""
        task = self._task()
        if was_active:
            task.corrected = True
        if text:
            task.requests.append(text)
        self.fast = None
        if self.skills is not None and text and not was_active:
            app = self.session.observer.observe(vision=False, pid=self.session.target_pid).app
            self.fast = self.skills.exact(text, app)

    def heard(self, text: str) -> None:
        if text and text not in self._task().requests:
            self._task().requests.append(text)

    def finish(self, success: bool, summary: str) -> None:
        task, self.task = self.task, None
        self.fast = None
        if task is None:
            return
        task.steps.extend(task.batch if success else [])
        seconds = self.session.clock() - task.started
        skill_name = self._credit(task, success)
        score = {
            "request": task.goal, "app": task.app, "method": task.method or "none", "skill": skill_name,
            "used_skills": list(task.used_skills), "fast_path": task.fast_path,
            "success": success, "seconds": round(seconds, 2), "passes": task.passes,
            "actions": task.actions, "models": self._model_names(),
        }
        if self.memory is not None and self._learning:
            self.memory.add_score(score)
        if self._learning:
            self._learn(task, success, summary)
        self.last_score = score
        self.finished += 1  # last: whoever waits on it also finds the learning jobs already queued

    def _learn(self, task: Task, success: bool, summary: str) -> None:
        if (success and task.method == "step" and task.learnable and not task.corrected and self.skills is not None
                and MACRO_MIN_STEPS <= len(task.steps) <= MACRO_MAX_STEPS and task.goal):
            self.learner.submit("learning a skill", lambda: self._learn_macro(task))
        if task.actions and self.memory is not None and self.deliberate is not None and task.goal:
            history = self.session.recent[task.recent_start:]
            outcome = ("SUCCESS: " if success else "FAILED: ") + summary.lstrip("✅🛑 ")
            self.learner.submit("reflection", lambda: self._reflect(task, outcome, history, success))

    def _credit(self, task: Task, success: bool) -> str | None:
        """Save a verified routine as a skill, and record each skill run with the task's verified outcome."""
        name = None
        if task.candidate is not None and success and self.skills is not None and self._learning:
            code, memory, goal, routine_seconds = task.candidate
            # Found again by what you asked (the fast path matches your words), named after the routine's goal.
            saved = self.skills.save(Skill(name=slugify(goal), kind="routine", description=goal, app=task.app,
                                           request=task.goal or goal, code=code, memory=memory))
            self.session.log(f"💾 saved skill {saved.name} (routine)")
            task.skill_runs[saved.name] = [True, routine_seconds]
            name = saved.name
        if self.skills is not None and self._learning:
            for skill, (ok, secs) in task.skill_runs.items():
                record = self.skills.record_run(skill, ok and success, secs)
                if record is not None and not record.enabled and not (ok and success):
                    self.session.log(f"⚠️  skill {skill} failed {record.fail_streak} times in a row: disabled "
                                     "until it is learned again")
                name = name or skill
        return name

    def _model_names(self) -> dict:
        def name(x):
            return getattr(getattr(x, "profile", None), "name", None)
        return {"reactive": name(self.session.brain), "deliberate": name(self.deliberate), "coder": name(self.coder)}

    # ------------------------------------------------------------------ prompt context

    @property
    def has_skills(self) -> bool:
        return self.skills is not None

    @property
    def can_automate(self) -> bool:
        return self.coder is not None

    def context(self, app: str) -> tuple[list[str], list[str]]:
        task = self._task()
        task.apps[app] += 1
        task.passes += 1
        request = " ".join(self.session.requests[-2:] + self.session.typed) or (self.task.goal if self.task else "")
        lessons, skills = [], []
        try:
            if self.memory is not None and self._learning:
                lessons = self.memory.lessons_for([app], limit=6)
            if self.skills is not None:
                skills = self.skills.for_prompt(request, app, limit=6)
        except Exception as e:  # noqa: BLE001 - a half-written file must not stop the pass
            self.session.log(f"(skipped lessons/skills: {e})")
        return lessons, skills

    # ------------------------------------------------------------------ recording steps

    def record(self, action: Action, obs: Observation, outcome: str) -> None:
        task = self._task()
        task.actions += 1
        task.method = "step"
        task.candidate = None  # the brain acted on its own: whatever finishes the task now, it is not the routine
        if outcome != "ok" or action.kind == "wait":
            return
        target, _, _ = resolve(action, obs)
        if action.targets_screen and target is None:
            task.learnable = False  # a click on empty space cannot be found again
            return
        data = {k: v for k, v in action.to_dict().items() if k in RECORDED_FIELDS}
        task.batch.append({"action": data, "target": locator_for(obs, target).to_dict() if target else None})

    def commit_batch(self, changed: bool | None) -> None:
        """After the next read: keep the last batch's steps if the app changed, drop them if nothing did."""
        if self.task is None or changed is None:
            return
        if changed:
            self.task.steps.extend(self.task.batch)
        self.task.batch = []

    # ------------------------------------------------------------------ running skills

    def world(self, memory: dict | None = None) -> World:
        sess = self.session
        budget = Budget(self._s.skill_max_actions, self._s.skill_max_seconds)
        return World(sess.observer, _Executing(sess.runner, sess.control), pid=sess.target_pid, cancel=sess.cancel,
                     control=sess.control, log=sess.log, say=sess.say, budget=budget, memory=memory,
                     clock=sess.clock, sleep=sess.sleep, on_retarget=self._retarget)

    def _retarget(self, action: Action) -> int | None:
        self.session._retarget(action)
        return self.session.target_pid

    def run_fast(self) -> None:
        """Run the known skill for this request at once, before any model call."""
        skill, args = self.fast
        self.fast = None
        self.session.cancel.clear()
        self.session.log(f"⚡ I know this one: {skill.signature()}")
        self._task().fast_path = True
        self.run_skill(skill.name, args, skill)

    def run_skill(self, name: str, args: dict, skill: Skill | None = None) -> int:
        """Run a saved skill; its outcome goes into `recent` in words. Returns the actions it took."""
        sess = self.session
        skill = skill or (self.skills.get(name) if self.skills is not None else None)
        if skill is None:
            sess.recent.append(f"skill {name} -> not done: there is no skill with that name")
            return 1  # the brain gets to see why and choose another way
        if not skill.enabled:
            sess.recent.append(f"skill {name} -> not done: it is disabled after failing {skill.fail_streak} times")
            return 1
        sess._status("acting", f"Running skill {skill.name}")
        world = self.world(memory=skill.memory)
        result = run_skill(skill, args, world)
        task = self._task()
        task.actions += result.actions
        task.method = skill.kind
        task.learnable = False
        if skill.name not in task.used_skills:
            task.used_skills.append(skill.name)
        ok, secs = task.skill_runs.get(skill.name, [True, 0.0])
        task.skill_runs[skill.name] = [ok and result.success, secs + result.seconds]
        if self.skills is not None and skill.kind == "routine":
            self.skills.save_memory(skill.name, world.memory)
        line = f"ran skill {skill.name} -> {result.describe()}"
        sess.recent.append(line)
        sess.log(f"⚡ {line}  ({result.seconds:.1f}s, {result.actions} actions)")
        return max(result.actions, 1)

    # ------------------------------------------------------------------ routines

    def can_escalate(self) -> bool:
        return (self.coder is not None and self.task is not None and not self.task.automate_tried
                and self.session.task_active)

    def should_escalate(self, passes: int) -> bool:
        return self.can_escalate() and passes >= self._s.automate_after

    @property
    def verifying(self) -> bool:
        return self.task is not None and self.task.candidate is not None

    def automate(self, goal: str = "") -> int:
        """Have the coder write a routine for the goal and run it, repairing it when it fails."""
        if self.coder is None:
            self.session.recent.append("automate -> not done: no coder model is set up; carry on step by step")
            return 1
        task = self._task()
        task.automate_tried = True
        task.learnable = False
        return self._routine_loop(goal or task.goal or "; ".join(self.session.requests[-1:]))

    def unverified(self, check: str) -> int:
        """The brain looked after a routine said it finished, and the request is not complete."""
        task = self._task()
        code, _, goal, _ = task.candidate
        task.candidate = None
        problem = f"the routine reported success but the request is not complete: {check}"
        if task.routine_attempts >= self._s.routine_attempts:
            self.session.recent.append(f"ran a routine -> it said it finished, but: {check}")
            return 1  # out of repairs: carry on step by step
        return self._routine_loop(goal, code, problem, [])

    def _routine_loop(self, goal: str, code: str | None = None, problem: str = "",
                      trace: list[str] | None = None) -> int:
        sess, task = self.session, self._task()
        attempts = self._s.routine_attempts
        actions = 0
        while task.routine_attempts < attempts:
            if sess._interrupted():
                return actions
            try:
                look = self.world()
                screen, app = look.describe(), look.app()
            except Halt:
                return actions
            repairing = code is not None
            sess._status("thinking", "fixing the routine" if repairing else "writing a routine")
            sess.log("🤖 fixing the routine" if repairing else f"🤖 writing a routine for: {goal}")
            try:
                if repairing:
                    code = author.repair_routine(self.coder, goal, code, problem, trace or [], screen, app)
                else:
                    tried = sess.recent[task.recent_start:]
                    lessons = self.memory.lessons_for([app], limit=6) if self.memory is not None else []
                    code = author.write_routine(self.coder, goal, screen, app, tried, lessons)
            except Exception as e:  # noqa: BLE001 - a model failure ends automation, not the session
                sess.log(f"❌ could not get a routine: {e}")
                sess.recent.append(f"automate -> failed: the coder model did not answer ({e})")
                return actions
            task.routine_attempts += 1
            if sess._interrupted():
                return actions
            sess._status("acting", "running the routine")
            world = self.world(memory={})
            r = run_routine(code, world)
            actions += r.actions
            task.actions += r.actions
            task.method = "routine"
            if r.success:
                task.candidate = (code, world.memory, goal, r.seconds)
                line = f"ran a routine -> finished: {r.summary}"
            elif r.halted:
                line = f"ran a routine -> stopped: {r.error}"
            else:
                problem, trace = r.error or r.summary, world.trace
                sess.log(f"⚠️  the routine failed: {problem}")
                continue
            sess.recent.append(line)
            sess.log(f"🤖 {line}  ({r.seconds:.1f}s, {r.actions} actions)")
            return max(actions, 1)
        sess.recent.append(f"ran a routine -> failed after {task.routine_attempts} tries: {problem}")
        return max(actions, 1)

    # ------------------------------------------------------------------ learning (learner thread)

    def _learn_macro(self, task: Task) -> None:
        request, app = task.goal, task.app
        if self.deliberate is None:
            info = {"reusable": True, "name": slugify(request), "description": request, "params": {}}
        else:
            info = author.generalize(self.deliberate, request, app, task.steps)
        if not info["reusable"]:
            return
        steps, params = parameterize(task.steps, info["params"])
        saved = self.skills.save(Skill(name=info["name"], kind="macro", description=info["description"], app=app,
                                       request=request, params=params, steps=steps))
        self.session.log(f"💾 saved skill {saved.signature()} (macro, {len(steps)} steps)")

    def _reflect(self, task: Task, outcome: str, history: list[str], success: bool) -> None:
        lessons = author.reflect(self.deliberate, task.goal, outcome, history)
        added = self.memory.add_lessons(task.app or "*", lessons, success)
        if added:
            self.session.log(f"📝 learned {added} lesson(s) for {task.app or 'any app'}")


class _Executing:
    """The session's ActionRunner, flagged as executing while a skill acts (moving the mouse then = takeover)."""

    def __init__(self, runner, control):
        self.runner, self.control = runner, control

    def run(self, action: Action, obs: Observation, coord_scale: int = 0) -> str:
        self.control.executing.set()
        try:
            return self.runner.run(action, obs, coord_scale)
        finally:
            self.control.executing.clear()
