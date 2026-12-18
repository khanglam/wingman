"""The live session's skills side: run saved skills, have routines written for loops and games, record step-by-step
runs as macros, and learn after each task.

The session decides when (a fast path for a request it has seen before, a skill or automate line from the brain,
a task that keeps going in circles); this module does the work and keeps the per-task record that the score log,
skill statistics and learning are based on. A skill's own claim of success is never trusted: a routine that
finishes is only a candidate until the brain's next look at the screen confirms the request is complete.
"""

from __future__ import annotations

import os
import queue
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from wingman import author, grounding, playbook
from wingman.actions import Action
from wingman.develop import develop, loop_rate
from wingman.lessons import TOLD, RunFacts, Step, explicit_lesson, lesson_site, scope_site, site_of
from wingman.live import events as ev
from wingman.live.protocol import step_elements
from wingman.live.words import plain
from wingman.models import thinking_of
from wingman.perception import Observation
from wingman.routines import API_DOC
from wingman.runner import resolve, succeeded
from wingman.skills import (Skill, SkillRunResult, SkillStore, has_specific_values, macro_targets, normalize,
                            parameterize, run_skill, short_name, slugify)
from wingman.world import Budget, Halt, World, fmt_duration, locator_for

NO_CHANGE_MARK = " (but NOTHING changed"  # what the session appends to an action that changed nothing

MACRO_MIN_STEPS, MACRO_MAX_STEPS = 2, 25
MEMORY_SAVE_EVERY = 30.0  # seconds: a skill running for hours keeps its memory if Wingman crashes
RECORDED_FIELDS = ("kind", "text", "keys", "dy", "app", "url", "risky", "append")
RELOAD_KEYS = {"cmd+r", "cmd+shift+r", "f5"}
TRIAGE_CONTROLS, TRIAGE_TEXTS = 30, 15  # what triage sees of the window: enough to tell what is open, kept short
# What the step passes are told while the setup runs: the setup, in a new tab, and nothing of the request after it
SETUP_REQUEST = ("SET UP FIRST, only this: {setup}. In a browser use a new tab (key cmd+t, or open_url); leave the page "
                 'that was open as it is. When it is on screen, ready to use, write "complete": true; do not use it.')
SETUP_FAILED = "I could not get it on screen first ({setup}), so {withheld}."
NO_PROGRAM = "I wrote no program for it"
STEPPED = "this task is done step by step (a routine is only for a timed task, or when you are asked for a program)"
NOT_RUN = "I did not run the skill {name}"
PREVIOUS_GOAL, PREVIOUS_ENDED = 300, 120  # how much of the last request and its ending triage is shown
OWNER_NOTES, OWNER_TOKENS = 8, 400  # the owner's standing instructions in one prompt: at most so many, tokens
NOTES_EVERY = 3  # passes between two retrievals of notes for the same place (a checkpoint forces one)
TRACE_CAP = 2000  # actions kept per task for learning (a long task's checkpoints learn from and trim it)
UTTERANCES_CAP = 50
RESET_WORDS = re.compile(r"\b(reload|refresh|reset|new game|start over|play again|try again|retry|clear form|undo)\b",
                         re.IGNORECASE)


class Learner:
    """One background thread for the slow, after-the-fact model calls (naming skills, writing lessons), so the
    session stays responsive. Failures are logged and dropped."""

    def __init__(self, log: Callable[[str], None], task_of: Callable[[], int] = lambda: 0):
        self.log = log
        self.task_of = task_of  # the task current when work is submitted: what it publishes is stamped with it
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None

    def submit(self, label: str, fn: Callable[[], None]) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, name="wingman-learner", daemon=True)
            self._thread.start()
        self._jobs.put((label, fn, self.task_of()))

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
            label, fn, task = self._jobs.get()
            try:
                with ev.from_task(task):
                    fn()
            except Halt:  # you stopped: what was being learned is dropped, the thread lives on
                self.log(f"(stopped {label})")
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
    target_app: str = ""                  # the app it was announced working in (never Wingman's own window)
    site: str = ""                        # where in the app it last looked: a page's host, "*.ext", or ""
    place: str = ""                       # ... as lessons are filed (lessons.lesson_site: a local page with its path)
    learned_n: int = 0                    # the last action (Step.n) learned from mid-task (a milestone slice)
    confirmed_n: int = 0                  # the last action before a confirmed milestone (learned or still pending)
    milestone_at: float | None = None     # when a milestone slice was last learned (None: the task's start)
    run_id: str = ""                      # the run its lessons' evidence names (one per task)
    trace: list = field(default_factory=list)  # every action as lessons.Step, refused ones too
    shown_lessons: list = field(default_factory=list)  # ids of the lessons its prompts showed
    final_texts: list = field(default_factory=list)  # texts on screen at its last read
    utterances: list = field(default_factory=list)  # what you said while it worked: text, at, after_action, lesson
    steps: list[dict] = field(default_factory=list)  # recorded steps that changed the app
    batch: list[dict] = field(default_factory=list)  # the last batch's steps, kept once the app is seen changed
    learnable: bool = True                # only plain steps so far, all of them replayable
    corrected: bool = False               # you redirected it mid-task: the steps don't match one request
    method: str = ""                      # what did the work last: "step" | "macro" | "routine"
    skill_runs: dict = field(default_factory=dict)  # skill name -> [all ok, seconds]
    automate_tried: bool = False
    routine_attempts: int = 0
    candidate: tuple | None = None        # (code, world, goal, seconds) of a routine that says it finished
    candidate_for: str | None = None      # ... a repair of this saved skill (saved over it when confirmed)
    actions: int = 0
    passes: int = 0                       # brain passes, the verifying ones included
    fast_path: bool = False               # a saved skill ran before any model call
    rethinks: int = 0                     # times the deliberate model was asked for advice
    advice: list = field(default_factory=list)  # its newest advice, shown to the brain on every pass
    last_check: str = ""                  # the brain's latest description of the screen against the request
    verified: bool = False                # the deliberate model confirmed completion from the screen
    verdict: dict | None = None           # its latest verdict: complete, evidence, missing
    already_done: bool = False            # confirmed complete with nothing done in the task: not work, nothing learned
    answered: bool = False                # the request was a question, and it ended with the answer
    target: str = ""                      # the app and window it worked in, as announced
    foreground_actions: int = 0           # actions that used your cursor or keyboard
    rejected: int = 0                     # completion claims rejected since the last escalation
    claims_rejected: int = 0              # all of them, this task
    routine_problem: str = ""             # why the last routine attempt failed, for advice when stuck
    unclean: str = ""                     # why its steps are not a clean demonstration to save as a macro
    triaged: bool = False
    triage_by: str = ""                   # "model" (the triage call) or "hints" (stepped with no call: no hint)
    kinds: dict = field(default_factory=dict)  # request text -> its triage: steps, routine, answer or wait
    realtime: bool = False                # needs a routine: triaged "routine" (timed, or a program asked for), or
                                          # a saved routine replayed for its own request. Only these get routines
    extra_attempts: int = 0               # routine attempts granted after advice (real-time tasks)
    fast_fails: int = 0                   # failed fast-coder attempts in a row, toward the next deep attempt
    deep_off: bool = False                # the deep coder ran out of room once: no more deep attempts
    activity: str = ""                    # what the last saved routine did (keys, clicks, typing), for the verifier
    prompt_cache: dict = field(default_factory=dict)  # app -> (lessons, skills, owner) shown in its step prompts
    owner: list = field(default_factory=list)  # the owner's standing instructions for where this pass works
    used_skills: list = field(default_factory=list)  # saved skills that ran (not one written in this task)
    ready: bool = True                    # triage: what a routine acts on is on screen now
    setup: str = ""                       # ... if not, the goal that puts it there first (triage's words)
    setup_state: str = ""                 # "" | "running" (stepping on setup) | "verified" | "done"
    setup_end: int = 0                    # where the lines after the setup begin in session.recent
    pending: tuple | None = None          # (skill, args): a saved skill that replays once the setup is confirmed
    window: str = ""                      # the window title it ended in (kept with a skill learned from it)
    restated: dict = field(default_factory=dict)  # request -> triage's self-contained goal for it (a follow-up)
    dry_run: bool = False                 # it ran (partly) in dry-run mode: nothing scored, credited or learned
    advisor_calls: int = 0                # calls to the cloud advisor in this task (advisor.py), all purposes
    advisor_ok: bool | None = None        # advisor_when "ask": your answer, asked once per task (None: not asked)
    advisor_stage: str = ""               # "" | "advised" | "driving" (it takes over) | "done" (it handed back)
    advisor_advice: object = None         # advisor.Advice: shown to the brain on every pass, points in its pixels
    takeover_left: int = 0                # passes the advisor still drives
    ongoing: object = None                # live/ongoing.Ongoing: the task has no finish
    notes_shown: dict = field(default_factory=dict)  # (app, site) -> [ids, lines, pass]: notes in its prompt
    phases: list = field(default_factory=list)  # its real-time phases, summed up as they ended (playbook.py)
    facts: list = field(default_factory=list)   # what the Planner saw that the run confirmed (a phase's goal, a milestone)
    playbook: object = None               # the playbook its prompt shows (lessons.Lesson), None if none fits
    playbook_block: str = ""              # ... as the prompt shows it
    phases_saved: int = 0                 # its phases that ran a saved instruction
    used_notes: list = field(default_factory=list)   # ids of notebook entries its prompts showed
    shown: str = ""                       # the steps you showed it mid-task (live/demonstration.py), for its prompts

    @property
    def goal(self) -> str:
        """What the task works toward: the requests, each restated to stand alone where it followed an earlier
        one ("try again" -> the earlier request)."""
        return "; ".join(self.restated.get(r, r) for r in self.requests)

    @property
    def aim(self) -> str:
        """What the steps now work toward: the setup while it runs, else the request."""
        return self.setup if self.setup_state == "running" else self.goal

    @property
    def app(self) -> str:
        """The app it worked in: the one announced last (an open_app moves it), else the one its passes read most."""
        return self.target_app or next((a for a, _ in self.apps.most_common() if a), "")

    @property
    def withheld(self) -> str:
        """What was not done because the setup failed: the saved skill waiting for it, else the program."""
        return NOT_RUN.format(name=self.pending[0].name) if self.pending else NO_PROGRAM


class SkillDriver:
    def __init__(self, session, skills: SkillStore | None = None, memory=None, deliberate=None, coder=None,
                 triager=None, verifier=None, coder_deep=None, advisor=None):
        self.session = session
        if advisor is None:
            from wingman.advisor import Advisor

            advisor = Advisor(session.s)
        self.advisor = advisor  # the cloud advisor (advisor.py): consulted only when stuck, and for first programs
        self._local_brain = None  # the step brain while the advisor drives
        self.skills = skills
        if skills is not None:  # skills from before sites were recorded: their site, from the run logs
            found, dormant = skills.backfill_sites(Path(session.s.home) / "runs")
            for skill in found:
                session.log(f"🧰 skill {skill.name}: learned on {skill.site} (read from the run logs)")
            for skill in dormant:
                session.log(f"🧰 skill {skill.name}: not offered or run on web pages until its site is known (it was "
                            "learned before sites were recorded, and the run logs do not show it clearly)")
        self.memory = memory

        coder_deep = stoppable(coder_deep, session.interrupter)
        if isinstance(coder_deep, author.Interruptible) and coder_deep.limits is None:  # no minutes for nothing
            s = session.s
            coder_deep.limits = author.CodeLimits(s.coder_think_tokens, s.coder_first_code_seconds)
        self.coder_deep = coder_deep  # writes first programs, and fresh ones after failed repairs (develop)
        self.set_roles(deliberate, coder, triager, verifier)
        self.task: Task | None = None
        self.fast: tuple[Skill, dict] | None = None  # a known skill to run before the next pass
        self._start_obs: Observation | None = None  # the window the request found it in (for the skill's readiness)
        self.learner = Learner(session.log, lambda: getattr(getattr(session, "events", None), "task", 0) or 0)
        self.finished = 0                  # tasks ended so far; last_score is the record of the newest one
        self.last_score: dict | None = None
        self._triage_app = ""  # the app triage last saw
        self.previous = ""  # the last request and how it ended, for reading a follow-up ("try again")
        self.last_learned: list[str] = []  # what the last finished task taught (Learned.lines), for display
        self.last_noted = ""  # "Noted for <site>: ..." for the last thing you said that became a lesson
        self.notes_only = 0   # requests that were only a note (remember): taken up and ended with no task

    def set_roles(self, deliberate, coder, triager, verifier) -> None:
        """The Careful brain, Coder and checkers: at startup, and again when Settings changes them (used from their
        next call). Each is wrapped so that a stop ends its calls at once; a missing one falls back to another."""
        stop = self.session.interrupter
        deliberate, coder = stoppable(deliberate, stop), stoppable(coder, stop)
        self.deliberate = deliberate
        self.coder = coder or deliberate
        self.verifier = stoppable(verifier, stop) or deliberate  # checks completion claims from the screen
        self.triager = stoppable(triager, stop) or deliberate or coder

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
        task.dry_run = task.dry_run or self.session.dry_run
        if was_active:
            task.corrected = True
        if text and was_active:
            self._utterance(task, text)
        if text:
            task.requests.append(text)
        self.fast = self._start_obs = None
        if self.skills is not None and text and not was_active:
            try:
                obs = self.session.observer.observe(vision=False, pid=self.session.target_pid)
            except LookupError:  # its window is not open: the first look says so
                obs = None
            self.fast = self.skills.exact(text, obs.app) if obs is not None else None
            self._start_obs = obs if self.fast is not None else None

    # ------------------------------------------------------------------ what you say while it works

    def remember(self, text: str) -> bool:
        """'remember ...', 'next time ...', 'from now on ...' with no task running: saved as a standing instruction
        for the app or site the note names (note_place), and no task starts. False if it does not start so."""
        lesson = explicit_lesson(text)
        if not lesson or self.memory is None:
            return False
        app, site = self.note_place(lesson)
        self._noted(app, site, lesson, text, [], None)
        self.notes_only += 1  # counted last: HeadlessAgent waits for it (a note is a request taken up and ended)
        return True

    def note_place(self, lesson: str) -> tuple[str, str]:
        """(app, site) a note is filed for: the site it names (any app), else the app it names, else ("*", "") for
        every app. Never the app that happens to be in front (a system process, or the terminal it was typed in)."""
        from wingman.lessons import host_of
        from wingman.live.where import URL, apps_in

        words = re.sub(r"[.,;:!?](?=\s|$)", " ", lesson)  # "on example.com." ends a sentence, not the host
        site = next((h for m in URL.finditer(words) if (h := host_of(m.group(0)))), "")
        if site:
            return "*", site
        try:
            running, installed = self.session._app_names()
        except Exception:  # noqa: BLE001 - no app list: only a site, or every app
            running, installed = [], []
        named = apps_in(lesson, running, installed)
        return (named[0] if named else "*"), ""

    def _utterance(self, task: Task, text: str) -> None:
        """Something you said or typed while it worked: recorded with what it had just done, and kept as a lesson if
        it teaches (a correction or a tip, not a redirect or a new request). 'remember ...' and the like always do;
        anything else is judged by the model, off the session's thread."""
        after = [s.event() for s in task.trace[-3:]]
        record = {"text": text, "at": round(self.session.clock() - task.started, 3), "after_action": len(task.trace),
                  "lesson": None}
        task.utterances.append(record)
        del task.utterances[:-UTTERANCES_CAP]
        if task.ongoing is not None and task.ongoing.began:
            self._track_said(task, text)
        self.session.record_event({"event": "utterance", "text": text, "seconds_in": record["at"],
                                   "after": after, "check": task.last_check or None})
        if self.memory is None or not self._learning or task.dry_run:
            return
        app, site = task.app, task.site
        explicit = explicit_lesson(text)
        if explicit:
            self._noted(app or "*", site, explicit, text, after, record)
            return
        client = self.deliberate or self.triager  # the reactive model missed short corrections ("don't click that")
        if client is None:
            return
        # Not stoppable: what you say next (a new instruction) stops the task's model calls, and this one is short,
        # on its own thread, about what you already said.
        client = getattr(client, "inner", client)
        where = f"On {site}" if site and not site.startswith("*.") else f"In {app or 'this app'}"
        goal, check = task.goal, task.last_check

        def judge():
            try:
                lesson = author.told_lesson(client, text, where, goal, after, check)
            except (Exception, Halt) as e:  # noqa: BLE001 - a missed lesson is not an error (a stop is a Halt)
                getattr(self.session, "detail", self.session.log)(f"(could not judge what you said: {e})")
                return
            self.session.record_event({"event": "utterance_judged", "text": text, "lesson": lesson or None})
            if lesson:
                self._noted(app or "*", site, lesson, text, after, record)

        threading.Thread(target=judge, name="wingman-noted", daemon=True).start()

    def _track_said(self, task: Task, text: str) -> None:
        """"track gold too", said during a long task: add a tracker (the model finds it on screen)."""
        from wingman.live.ongoing import TRACK_SAID

        if not TRACK_SAID.search(" ".join(text.split())):
            return
        sess = self.session
        try:
            obs = sess.observer.observe(vision=False, pid=sess.target_pid)
            shot = sess._grab_window(obs.pid) if obs.pid is not None else None  # the digit reader's, on this Mac
            task.ongoing._shot = shot
            task.ongoing.track_request(text, obs, shot[1][:2] if shot is not None else None)
            task.ongoing._shot = None
        except Exception as e:  # noqa: BLE001 - not tracked; said in the detail log
            sess.detail(f"(could not add what you asked to track: {e})")

    def _noted(self, app: str, site: str, text: str, said: str, after: list[str], record: dict | None,
               source: str = TOLD) -> None:
        def same_point(a, b):
            return author.same_meaning(getattr(self.deliberate, "inner", self.deliberate), a, b,
                                       author.SAME_POINT_SYSTEM)
        run_dir = getattr(self.session, "run_dir", None)
        lesson, replaced = self.memory.lesson_store.tell(
            app, site, text, said, run=run_dir.name if run_dir is not None else "", events=after,
            same_point=same_point if self.deliberate is not None else None, source=source)
        if record is not None:
            record["lesson"] = lesson.id
        where = site or (app if app != "*" else "every app")
        line = f"Noted for {where}: {plain(text, 140)}"
        self.last_noted = line
        self.session.log(f"📝 {line}")
        for old in replaced:
            self.session.log(f"   (replaces: {plain(old.text, 100)})")
        self.session.record_event({"event": "noted", "id": lesson.id, "app": app, "site": site, "text": text,
                                   "said": said, "source": source, "replaced": [l.id for l in replaced]})

    def finish(self, success: bool, summary: str) -> None:
        task, self.task = self.task, None
        self.fast = self._start_obs = None
        self._hand_back(None)
        if task is None:
            return
        task.window = self.session.target_title
        if task.goal:
            kind = task.kinds.get(task.goal) or task.kinds.get(task.requests[0] if task.requests else "") or \
                task.method or "unknown"
            ended = " ".join(summary.lstrip("✅🛑💬 ").split())[:PREVIOUS_ENDED]
            self.previous = f"{task.goal[:PREVIOUS_GOAL]} ({kind}; it ended: {ended})"
        if task.setup_state == "running":
            not_done = f"the skill {task.pending[0].name} was not run" if task.pending else "no program was written"
            self.session.log(f"🧰 setup not done, so {not_done}: {task.setup}")
            self.session.record_event({"event": "setup", "stage": "failed", "goal": task.setup,
                                       "skill": task.pending[0].name if task.pending else None,
                                       "why": summary.lstrip("✅🛑 ")})
        task.steps.extend(task.batch if success else [])
        if task.ongoing is not None:
            self._finish_ongoing(task, summary)
        seconds = self.session.clock() - task.started
        dry = task.dry_run or self.session.dry_run  # nothing was carried out: nothing to score, credit or learn
        skill_name = None if task.already_done or task.answered or dry else self._credit(task, success)
        no_macro = self._not_clean(task) if success and task.method == "step" else ""
        score = {
            "request": task.goal, "app": task.app, "target": task.target, "method": task.method or "none",
            "skill": skill_name,
            "outcome": "already done" if task.already_done else "answered" if task.answered else
            ("done" if success else "not done"),
            "no_macro": no_macro or None,
            "used_skills": list(task.used_skills), "fast_path": task.fast_path,
            "success": success, "verified": task.verified, "seconds": round(seconds, 2), "passes": task.passes,
            "actions": task.actions, "models": self._model_names(),
        }
        if self.memory is not None and self._learning and not dry:
            self.memory.add_score(score)
        if self._learning and not task.already_done and not task.answered and not dry:
            if task.confirmed_n > task.learned_n and not self._trusted(task, success) and self._may_learn(task):
                pending = self._slice(task, task.confirmed_n, "confirmed before it was stopped or failed")
                if pending is not None:  # a failed end's review keeps only what got past a failure: learn it first
                    self.learner.submit("lessons (milestone)", lambda: self._learn_lessons(pending))
            if task.ongoing is None:
                self._learn(task, success, summary)
            if task.advisor_advice is not None and self._trusted(task, success) and task.verified:
                self._learn_advice(task)
        if self._learning and not task.already_done and not task.answered and not dry:
            self._end_playbook(task, success, seconds)
        if task.used_notes and self.memory is not None and self._learning and not dry:
            ids = list(dict.fromkeys(task.used_notes))
            self.learner.submit("notes used", lambda: self.memory.lesson_store.touch(used=ids))
        self.last_score = score
        self.finished += 1  # last: whoever waits on it also finds the learning jobs already queued

    @staticmethod
    def _not_clean(task: Task) -> str:
        """Why this run is not a clean demonstration (no macro is saved from it; the next clean run will be)."""
        if task.claims_rejected:
            return "a completion claim was rejected along the way"
        return task.unclean

    def _trusted(self, task: Task, success: bool) -> bool:
        """A success worth learning from: confirmed from the screen, or claimed where nothing can confirm it."""
        return success and (task.verified or self.verifier is None)

    def _learn(self, task: Task, success: bool, summary: str) -> None:
        if (self._trusted(task, success) and task.method == "step" and task.learnable and not task.corrected
                and not task.phases and not self._not_clean(task) and self.skills is not None
                and MACRO_MIN_STEPS <= len(task.steps) <= MACRO_MAX_STEPS and task.goal):
            self.learner.submit("learning a skill", lambda: self._learn_macro(task))
        if (task.actions or task.shown_lessons or task.utterances) and self.memory is not None and task.goal:
            run = self._run_facts(task, success, summary)
            self.learner.submit("lessons", lambda: self._learn_lessons(run))

    def _credit(self, task: Task, success: bool) -> str | None:
        """Save a verified routine as a skill, and record each skill run with the task's verified outcome."""
        name = to_name = None
        if task.candidate_for and task.candidate is not None and self._trusted(task, success) and self.skills:
            code, world, goal, routine_seconds = task.candidate
            fixed = self.skills.rewrite(task.candidate_for, code, needs=seen_targets(code, world))
            if fixed is not None:
                self.session.log(f"💾 repaired skill {fixed.name} (v{fixed.version})")
                task.skill_runs[fixed.name] = [True, routine_seconds]
            task.candidate = None
        if task.candidate is not None and self._trusted(task, success) and self.skills is not None and self._learning:
            code, world, goal, routine_seconds = task.candidate
            memory = world.memory
            # Found again by what you asked (the fast path matches your words). A provisional name now, usable at
            # once; the deliberate model names it properly in the background.
            saved = self.skills.save(Skill(name=short_name(goal), kind="routine", description=goal, app=task.app,
                                           request=task.goal or goal, code=code, memory=memory,
                                           needs=seen_targets(code, world), window=task.window, site=task.site,
                                           setup=task.setup if task.setup_state == "done" else ""))
            self.session.log(f"💾 saved skill {saved.name} (routine)")
            task.skill_runs[saved.name] = [True, routine_seconds]
            name = to_name = saved.name
        if self.skills is not None and self._learning:
            for skill, (ok, secs) in task.skill_runs.items():
                worked = ok and self._trusted(task, success)
                record = self.skills.record_run(skill, worked, secs)
                if worked:  # a skill from before these were recorded keeps the setup and window that worked
                    self.skills.remember(skill, task.setup if task.setup_state == "done" else "", task.window,
                                         task.site)
                if record is not None and not record.enabled and not worked:
                    self.session.log(f"⚠️  skill {skill} failed {record.fail_streak} times in a row: disabled "
                                     "until it is learned again")
                name = name or skill
        if to_name and self.deliberate is not None:  # after its first run is recorded under the provisional name
            code, goal = task.candidate[0], task.candidate[2]
            self.learner.submit(f"naming skill {to_name}", lambda: self._name_routine(to_name, goal, code))
        return name

    def _name_routine(self, provisional: str, goal: str, code: str) -> None:
        """Learner thread: a short name and a one-line description for a newly saved routine, renamed in place."""
        info = author.name_skill(self.deliberate, goal, code)
        if not info:
            return
        renamed = self.skills.rename(provisional, info["name"], info["description"])
        if renamed is not None and renamed.name != provisional:
            self.session.log(f"💾 skill {provisional} is now called {renamed.name}: {renamed.description}")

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

    def checked(self, text: str) -> None:
        task = self._task()
        task.last_check = text
        if task.ongoing is not None:
            task.ongoing.checked(text)

    def context(self, app: str, obs: Observation | None = None) -> tuple[list[str], list[str], list[str]]:
        task = self._task()
        task.passes += 1
        own = obs is not None and obs.pid is not None and obs.pid in self._own_pids()
        if own:  # Wingman's own window: not where the task works, and nothing learned applies to it
            app = ""
        else:
            task.apps[app] += 1
        site = site_of(obs, self.session.target_title or "") if obs is not None and not own else ""
        place = lesson_site(obs, self.session.target_title or "") if obs is not None and not own else ""
        if obs is not None and not own:
            task.site, task.place = site, place
            task.final_texts = [t for e in obs.elements for t in (e.label, e.value) if t][:200]
        key = (app, place)
        if key not in task.prompt_cache:  # once per task, app and site: the stable part must not drift
            request = " ".join(self.session.requests[-2:] + self.session.typed) or task.goal
            lessons, skills, owner = [], [], []
            try:
                owner = self.owner_notes(app, place)  # his standing instructions: apart, and whether learning or not
                if self.memory is not None and self._learning and app:
                    picked = [l for l in self.memory.lesson_store.for_prompt(app, place, limit=8)
                              if l.source != TOLD][:4]
                    task.shown_lessons.extend(l.id for l in picked if l.id not in task.shown_lessons)
                    lessons = [l.prompt_line() for l in picked]
                if self.skills is not None and app:
                    skills = self.skills.for_prompt(request, app, limit=4,
                                                    here=(site, obs is not None and obs.page is not None))
            except Exception as e:  # noqa: BLE001 - a half-written file must not stop the pass
                self.session.log(f"(skipped lessons/skills: {e})")
            task.prompt_cache[key] = (lessons, skills, owner)
            self._find_playbook(task, app, place)
        lessons, skills, task.owner = task.prompt_cache[key]
        if task.advisor_stage == "driving":  # one more pass driven by the advisor, or the hand-back
            if task.takeover_left <= 0:
                self._hand_back("its passes are used up")
            else:
                task.takeover_left -= 1
        advice = list(task.advice)
        if task.advisor_advice is not None:  # its points in this pass's own screenshot pixels
            scale = getattr(getattr(self.session.brain, "profile", None), "coord_scale", 0) or 0
            advice = [task.advisor_advice.render(obs.geometry if obs is not None else None, scale)]
        return list(lessons), list(skills), advice

    def owner_notes(self, app: str, site: str = "") -> list[str]:
        """What the owner told it to always do here (remember ...): for this app and site, and for every app. They
        are his standing instructions, in the step prompt and in the result check, never optional lessons."""
        if self.memory is None or not app:
            return []
        picked = self.memory.lesson_store.for_prompt(app, site, budget=OWNER_TOKENS, limit=OWNER_NOTES)
        return [l.prompt_line() if l.site else l.text for l in picked if l.source == TOLD]

    # ------------------------------------------------------------------ the notebook and long tasks in the prompt

    def extra_context(self, obs: Observation | None, app: str) -> dict:
        """What else this pass's prompt gets: the notes retrieved for this screen, and for a long task its rule, its
        strategy page and its tracked numbers. Nothing (and no cost beyond a stat of the notebook file) when the
        place has no notes and the task has an end."""
        task = self._task()
        out: dict = {}
        if task.shown:
            out["shown"] = task.shown
        if task.owner:
            out["owner"] = list(task.owner)
        if task.playbook_block:
            out["playbook"] = task.playbook_block
        ongoing = task.ongoing
        if ongoing is not None:
            out["ongoing"] = ongoing.rule()
            out["strategy"] = ongoing.strategy_block()
            out["tracked"] = ongoing.tracked_line()
        if obs is None or not app or self.memory is None or not self._learning:
            return out
        try:
            out["notes"] = self._notes(task, obs, app, force=False)
        except Exception as e:  # noqa: BLE001 - a half-written file must not stop the pass
            self.session.detail(f"(skipped notes: {e})")
        return out

    def _notes(self, task: Task, obs: Observation, app: str, force: bool) -> list[str]:
        """Notes for what is on screen now and the current sub-goal, ranked lexically (notebook.Notebook.retrieve).
        They sit in the prompt's stable part: replaced only when most of the new top ones are not shown already
        (notebook.sticky), at most every NOTES_EVERY passes, or at a checkpoint (force)."""
        from wingman.notebook import notebook_for, sticky

        sess = self.session
        site = scope_site(obs, sess.target_title or "")
        nb = notebook_for(self._s.home)
        key = (app, site)
        shown = task.notes_shown.get(key)
        if shown is None and not nb.has_notes(app, site) and task.ongoing is None:
            return []
        if shown is not None and not force and task.passes - shown[2] < NOTES_EVERY:
            return list(shown[1])
        texts = [t for e in obs.elements[:40] for t in (e.label, e.value) if t]
        query = [sess.target_title or "", " ".join(texts), task.last_check, sess.plan, task.aim,
                 getattr(task.ongoing, "strategy_text", "") if task.ongoing is not None else ""]
        got = nb.retrieve(app, site, query, self._s.notes_tokens, self._s.notes_max, set(task.shown_lessons))
        if shown is None or force or sticky(shown[0], got.ids):
            if shown is None or got.ids != shown[0]:
                sess.record_event({"event": "notes", "app": app, "site": site, "ids": got.ids, "tokens": got.tokens})
            shown = [got.ids, got.lines, task.passes]
            task.notes_shown[key] = shown
            task.used_notes.extend(i for i in got.ids if i not in task.used_notes)
            if len(task.notes_shown) > 20:
                task.notes_shown.pop(next(iter(task.notes_shown)))
        else:
            shown[2] = task.passes
        return list(shown[1])

    def digit_reader(self):
        """Reads the numbers in a screen region (tracking.py): Apple's Vision text recognition."""
        if getattr(self, "_digits", None) is None:
            from wingman.tracking import VisionReader

            self._digits = VisionReader()
        return self._digits

    def start_ongoing(self, minutes: float, saved: dict | None = None) -> None:
        """This task has no finish (triage said so, or a saved one is resumed)."""
        from wingman.live.ongoing import Ongoing

        task = self._task()
        if task.ongoing is None:
            task.ongoing = Ongoing(self, task, minutes, saved)
            task.learnable = False  # an hour of steps is not a macro
            self.session.record_event({"event": "ongoing", "stage": "triaged", "minutes": minutes,
                                       "resumed": bool(saved)})

    def on_look(self, obs: Observation) -> None:
        """Each look of a long task: its first one starts it (what to track, the strategy page), every one samples
        the trackers. Every look: whether the screen is a canvas (can_escalate)."""
        from wingman.live.text_brain import poor

        self._canvas = poor(obs, self._s.vision_min_elements)
        ongoing = self._task().ongoing
        if ongoing is None or (obs.pid is not None and obs.pid in self._own_pids()):
            return
        sess = self.session
        if not ongoing.began:
            origin = shot = None
            try:
                shot = sess._grab_window(obs.pid) if obs.pid is not None else None
                origin = shot[1][:2] if shot is not None else None
            except Exception:  # noqa: BLE001 - region trackers need it; element trackers do not
                origin = shot = None
            ongoing.begin(obs, origin, shot)
        ongoing.on_pass(obs, sess.clock(), sess._grab_window)

    def checkpoint_due(self) -> str:
        ongoing = self.task.ongoing if self.task is not None else None
        return ongoing.due() if ongoing is not None else ""

    def checkpoint(self, reason: str) -> None:
        """A long task's checkpoint (live/ongoing.py), between two passes."""
        ongoing, sess = self._task().ongoing, self.session
        try:
            obs = sess.observer.observe(vision=False, pid=sess.target_pid)
        except Exception:  # noqa: BLE001 - without the screen
            obs = None
        try:
            ongoing.checkpoint(reason, obs)
            task = self._task()
            if task.trace:  # the checkpoint learned its stretch (ongoing._learn_facts): a milestone, already learned
                task.learned_n = task.confirmed_n = max(task.learned_n, task.trace[-1].n)
        except Halt:
            raise
        except Exception as e:  # noqa: BLE001 - a failed checkpoint must not end hours of work
            ongoing.last_cp = ongoing.active
            sess.log(f"⚠️  the checkpoint failed: {e}")
        task = self._task()
        if obs is not None and task.app:  # the notes for this screen, now that the notebook changed
            try:
                self._notes(task, obs, task.app, force=True)
            except Exception:  # noqa: BLE001
                pass

    def reset_ladder(self) -> None:
        """A long task made progress since the last checkpoint: being stuck before does not count against it now."""
        task = self._task()
        task.rethinks = task.rejected = 0
        task.advice = []
        if task.advisor_stage in ("advised", "done"):
            task.advisor_stage, task.advisor_advice = "", None
        self.session.reset_loop_guard()

    def _finish_ongoing(self, task: Task, summary: str) -> None:
        """A long task ended: the last stretch's facts are learned (off the session's thread) and the saved state is
        removed."""
        ongoing = task.ongoing
        try:
            ongoing.finish()
        except Exception as e:  # noqa: BLE001
            self.session.detail(f"(could not close the long task's records: {e})")
        segment = list(task.trace[ongoing.trace_from:])
        if segment and self.memory is not None and self._learning and not task.dry_run:
            primary = ongoing.tracking.primary()
            progressed = primary is None or primary.rate(ongoing.active, primary.seg_from) > 0
            run_id = getattr(self.session.run_dir, "name", "") or time.strftime("%Y%m%d-%H%M%S")
            self.learner.submit("lessons", lambda: ongoing._learn_facts(segment, progressed, run_id))

    # ------------------------------------------------------------------ learning mid-task

    def _may_learn(self, task: Task) -> bool:
        return (self.memory is not None and self._learning and bool(task.goal)
                and not (task.dry_run or self.session.dry_run))

    def _run_id(self, task: Task) -> str:
        if not task.run_id:
            run_dir = getattr(self.session, "run_dir", None)
            task.run_id = run_dir.name if run_dir is not None else time.strftime("%Y%m%d-%H%M%S")
        return task.run_id

    def _slice(self, task: Task, upto: int, why: str) -> RunFacts | None:
        """The actions after the last learned one up to `upto` (Step.n): a stretch that reached a confirmed sub-goal,
        learned like a successful run (lessons.worth_learning still filters it), not crediting the lessons shown (the
        end-of-task review does). Marks them learned."""
        steps = [s for s in task.trace if task.learned_n < s.n <= upto]
        task.learned_n = max(task.learned_n, upto)
        if not steps:
            return None
        return RunFacts(run=self._run_id(task), app=task.app, goal=task.goal, success=True,
                        outcome=f"SUB-GOAL CONFIRMED: {why}", steps=steps, window_title=self.session.target_title or "",
                        site=task.place or task.site, final=False)

    def milestone(self, why: str) -> None:
        """A sub-goal was confirmed mid-task (a setup's result check passed, a real-time phase reached its `until`, a
        long task's checkpoint saw progress): the stretch since the last milestone is learned now, on the learner's
        thread, at most once every settings.milestone_minutes; one confirmed sooner waits for the next milestone, the
        end, or a flush."""
        task = self.task
        if task is None or not task.trace or not self._may_learn(task):
            return
        task.confirmed_n = task.trace[-1].n
        if task.last_check:
            task.facts = [*task.facts, task.last_check][-12:]  # a long task's checkpoints: only the newest
        self._save_playbook(task, "milestone")
        now = self.session.clock()
        last = task.milestone_at if task.milestone_at is not None else task.started
        due = now - last >= self._s.milestone_minutes * 60
        self.session.record_event({"event": "milestone", "why": why, "learning": due})
        if not due:
            return
        task.milestone_at = now
        run = self._slice(task, task.confirmed_n, why)
        if run is not None:
            self.learner.submit("lessons (milestone)", lambda: self._learn_lessons(run))

    # ------------------------------------------------------------------ playbooks: what worked here, reused

    def _find_playbook(self, task: Task, app: str, place: str) -> None:
        """The first time a task looks at a place: the playbook saved there for this kind of request, if any."""
        if task.playbook is not None or not app or not self._may_learn(task):
            return
        try:
            found = playbook.find(self.memory.lesson_store, app, place, task.goal)
        except Exception as e:  # noqa: BLE001 - a half-written file must not stop the pass
            self.session.detail(f"(skipped the playbook: {e})")
            return
        if found is None:
            return
        task.playbook, task.playbook_block = found, playbook.prompt_block(found)
        f = found.fact or {}
        self.session.record_event({"event": "playbook", "stage": "shown", "id": found.id, "app": app, "site": place,
                                   "steps": len(f.get("steps", [])), "phases": len(f.get("phases", [])),
                                   "confirmed": found.confirmed})
        self.session.log(f"📒 {found.text}: in the Planner's prompt")

    def saved_phase(self, until: str) -> dict | None:
        """The playbook's best instruction for a real-time phase that ends at `until`, or None."""
        task = self.task
        if task is None or task.playbook is None:
            return None
        return playbook.best_phase(task.playbook.fact or {}, until)

    def phase_ended(self, summary: dict) -> None:
        """A real-time phase ended (live/handoff.py): kept for the playbook, with where it ran among the actions; a
        phase that reached its goal confirms what the Planner saw there."""
        task = self._task()
        task.phases.append({**summary, "after_n": task.trace[-1].n if task.trace else 0})
        task.phases_saved += int(bool(summary.get("saved")))
        if summary.get("met") and summary.get("seen"):
            task.facts.append(summary["seen"])

    def page_finished(self, report: str) -> None:
        """The page itself reported the task finished (the bench): its report confirms success like a result check."""
        task = self.task
        if task is not None:
            task.verified = True
            task.verdict = {"complete": True, "evidence": report, "missing": ""}

    def _save_playbook(self, task: Task, outcome: str, seconds: float = 0.0, was_followed: bool = False) -> None:
        """Only for a task a macro cannot keep (one with a real-time phase, or steps that cannot be replayed or are too
        many): a short clean task is saved as a macro instead."""
        if not self._may_learn(task) or not task.app or (task.learnable and not task.phases and task.playbook is None):
            return
        try:
            saved = playbook.record(self.memory.lesson_store, task.app, task.place, task.goal,
                                    playbook.steps_from(task.trace, task.phases), task.phases, task.facts, seconds,
                                    outcome, used=task.playbook.id if task.playbook is not None else "",
                                    was_followed=was_followed)
        except Exception as e:  # noqa: BLE001 - learning is best-effort
            self.session.detail(f"(could not save the playbook: {e})")
            return
        if saved is not None:
            self.session.record_event({"event": "playbook", "stage": outcome, "id": saved.id, "status": saved.status,
                                       "text": saved.text})
            if outcome != "milestone":
                self.session.log(f"📒 {saved.text}" + (f" [{saved.retired_why}]" if saved.retired_why else ""))

    def _end_playbook(self, task: Task, success: bool, seconds: float) -> None:
        """After a run: a confirmed success saves or confirms the place's playbook; a failure that followed one counts
        against it. The run log says whether a shown playbook was followed."""
        steps = playbook.steps_from(task.trace, task.phases)
        was = task.playbook is not None and playbook.followed(task.playbook.fact or {}, steps, task.phases_saved)
        if task.playbook is not None:
            self.session.record_event({"event": "playbook", "stage": "end", "id": task.playbook.id, "followed": was,
                                       "phases_saved": task.phases_saved, "success": self._trusted(task, success)})
        if self._trusted(task, success):
            if task.last_check:
                task.facts.append(task.last_check)
            self._save_playbook(task, "success", seconds)
        elif task.playbook is not None:
            self._save_playbook(task, "failed", seconds, was_followed=was)

    def _recovered(self, task: Task) -> None:
        """An action failed, then another one worked (the first kind of lessons.derive_facts): recorded as soon as the
        screen shows the second one worked, from the last few actions, with no model call."""
        tail = task.trace[-4:]
        if (len(tail) < 2 or not tail[-1].ok or tail[-1].changed is False or all(s.ok for s in tail[:-1])
                or not self._may_learn(task)):
            return
        run = RunFacts(run=self._run_id(task), app=task.app, goal=task.goal, success=False,
                       outcome="RECOVERED: an action failed, then another one worked", steps=list(tail),
                       site=task.place or task.site, final=False)
        self.learner.submit("lessons (recovered)", lambda: self._learn_lessons(run, model=False))

    def flush(self, wait: float = 0.0, why: str = "flushed") -> None:
        """The task may never reach its end-of-task review (a termination signal, the process quitting) or waits (a
        spend cap): the confirmed stretch not learned yet is learned now, without a model (the lessons' templates),
        then the learner gets up to `wait` seconds for what is queued (a milestone's model pass is dropped if not)."""
        deadline = time.monotonic() + wait
        task = self.task
        if task is not None and task.confirmed_n > task.learned_n and self._may_learn(task):
            run = self._slice(task, task.confirmed_n, why)
            if run is not None:
                try:
                    self._learn_lessons(run, model=False)
                except Exception as e:  # noqa: BLE001 - best-effort, on the way out
                    self.session.detail(f"(could not write the lessons of this task: {e})")
        if wait > 0:
            self.learner.drain(max(0.0, deadline - time.monotonic()))

    # ------------------------------------------------------------------ recording steps

    def record(self, action: Action, obs: Observation, outcome: str) -> None:
        task = self._task()
        task.dry_run = task.dry_run or self.session.dry_run
        task.actions += 1
        task.method = "step"
        task.candidate = None  # the brain acted on its own: whatever finishes the task now, it is not the routine
        self._trace(task, action, obs, outcome)
        if not succeeded(outcome):
            task.unclean = task.unclean or "an action was not done"
            return
        if action.kind == "wait":
            return
        target, _, _ = resolve(action, obs)
        if action.targets_screen and target is None:
            task.learnable = False  # a click on empty space cannot be found again
            return
        data = {k: v for k, v in action.to_dict().items() if k in RECORDED_FIELDS}
        step = {"action": data, "target": locator_for(obs, target).to_dict() if target else None}
        task.unclean = task.unclean or self._redo(task, action, target, step)
        task.batch.append(step)
        if len(task.steps) + len(task.batch) > MACRO_MAX_STEPS:  # too long to be a macro: stop recording
            task.learnable, task.steps, task.batch = False, [], []

    def not_clean(self, why: str) -> None:
        """Something went wrong along the way (an action dropped or refused): no macro is saved from this run."""
        if self.task is not None:
            self.task.unclean = self.task.unclean or why

    @staticmethod
    def _redo(task: Task, action: Action, target, step: dict) -> str:
        """Why this step makes the run a poor demonstration to replay, or "": starting over after earlier work, or
        doing a step again."""
        earlier = task.steps + task.batch
        if not earlier:
            return ""
        label = f"{getattr(target, 'label', '')} {getattr(target, 'value', '')}"
        if ((action.kind == "key" and action.keys in RELOAD_KEYS) or action.kind == "open_url"
                or (action.kind in ("click", "double_click") and RESET_WORDS.search(label))):
            return "it reloaded or started over after earlier steps"
        if action.kind == "type" and not action.append and step["target"] is not None and any(
                s["action"].get("kind") == "type" and s["target"] == step["target"] for s in earlier):
            return "it typed into the same field twice"
        return ""

    def _trace(self, task: Task, action: Action, obs: Observation, outcome: str) -> None:
        """Every action as it happened, refused ones too: what lessons are derived from (lessons.derive_facts)."""
        if action.kind == "wait" or (obs.pid is not None and obs.pid in self._own_pids()):
            return
        try:
            target = resolve(action, obs)[0]
        except Exception:  # noqa: BLE001 - the trace is best-effort
            target = None
        label = " ".join(((target.label or target.value) if target is not None else "").split())[:80]
        if len(task.trace) >= TRACE_CAP:
            del task.trace[: len(task.trace) - TRACE_CAP + 1]
        task.trace.append(Step(n=(task.trace[-1].n + 1) if task.trace else 1, app=obs.app,
                               site=lesson_site(obs, self.session.target_title or ""),
                               kind=action.kind, target=label, point=action.targets_screen and target is None,
                               text=(action.text or "")[:60] if action.kind == "select" else "",
                               outcome=outcome, foreground="used your cursor" in outcome,
                               said=action.describe()[:120]))

    def commit_batch(self, changed: bool | None) -> None:
        """After the next read: keep the last batch's steps if the app changed, drop them if nothing did."""
        if self.task is not None and changed is not None:
            for step in reversed(self.task.trace):  # the actions since the last read
                if step.changed is not None:
                    break
                step.changed = changed
        if self.task is None or changed is None:
            return
        if changed:
            self._recovered(self.task)
            self.task.steps.extend(self.task.batch)
        self.task.batch = []

    # ------------------------------------------------------------------ running skills

    def world(self, memory: dict | None = None, label: str = "Running the routine",
              every: Callable[[World], None] | None = None, review: bool = True) -> World:
        """A World on the session's app. While it runs, the panel shows "<label> · N actions · 3m10s" every few
        seconds; `every` runs at the same moments (e.g. saving a skill's memory)."""
        sess, s = self.session, self._s
        budget = Budget(s.skill_max_actions, s.skill_max_seconds, s.stall_actions, s.stall_seconds, s.compute_seconds,
                        s.max_sleep_seconds)

        def progress(w: World) -> None:
            sess._status("acting", f"{label} · {w.actions} actions · {fmt_duration(w.clock() - w._started)}")
            if every is not None:
                every(w)

        world = World(sess.observer, _Executing(sess.runner, sess.control), pid=sess.target_pid, cancel=sess.cancel,
                      control=sess.control, log=sess.log, say=sess.say, budget=budget, memory=memory,
                      clock=sess.clock, sleep=sess.sleep, on_retarget=self._retarget, on_progress=progress,
                      pixels=sess.pixels)
        world.detail = getattr(sess, "detail", sess.log)  # a program's own notes (w.note) go to agent.log
        began = sess.task_active
        world.ended = lambda: began and not sess.task_active  # e.g. one of its actions met a human check
        if review and self.verifier is not None and s.review_seconds > 0:
            goal = self._task().goal
            world.reviewer = lambda w, elapsed: self._review(w, elapsed, goal)
            world.review_every = s.review_seconds
            world.on_review = sess.record_event
        return world

    def _review(self, world: World, elapsed: float, goal: str) -> dict | None:
        """Is the running routine getting closer to the request? Asked on the review's own thread. A long task is
        judged by its tracked number's growth (no model call), once it has been read a few times."""
        ongoing = self.task.ongoing if self.task is not None else None
        if ongoing is not None and ongoing.tracking.states:
            try:
                obs = self.session.observer.observe(vision=False, pid=self.session.target_pid)
                ongoing.on_pass(obs, self.session.clock(), self.session._grab_window)
            except Exception:  # noqa: BLE001 - judged on what was read before
                pass
            primary = ongoing.tracking.primary()
            if primary is not None and primary.samples >= 3:
                stalled = primary.stalled(ongoing.active)
                rate = primary.rate(ongoing.active)
                why = (f"{primary.spec.name} has not grown for {int(ongoing.active - primary.since_gain)} s" if stalled
                       else f"{primary.spec.name} grows {rate:.0f} per minute")
                self.session.log(f"💭 progress at {fmt_duration(elapsed)}: {why}")
                return {"progressing": not stalled, "why": why, "by": "tracked"}
        facts = "\n\n".join(f for f in (world.pixel_report(), loop_rate(world, elapsed, always=True)) if f)
        verdict = author.review_progress(self.verifier, goal, elapsed, list(world.notes), world.activity_line(),
                                         facts, world.screen_text(), world.last_app())
        if verdict is not None:
            said = "getting there" if verdict["progressing"] else "not getting anywhere"
            self.session.log(f"💭 progress at {fmt_duration(elapsed)}: {said}" + (f": {plain(verdict['why'], 100)}"
                                                                                if verdict["why"] else ""))
            verdict = {**verdict, "thinking": thinking_of(self.verifier)}  # recorded with the review
        return verdict

    def _retarget(self, action: Action) -> int | None:
        self.session._retarget(action)
        return self.session.target_pid

    def run_fast(self, after_setup: bool = False) -> None:
        """Run the known skill for this request at once, before any model call (or right after the setup that put
        its subject on screen). With a deliberate model its result is checked from the screen right away, so a skill
        that did the job ends the task with no pass at all."""
        skill, args = self.fast
        self.fast = None
        self.session.cancel.clear()
        self.session.log(f"⚡ I know this one: {skill.signature()}")
        task = self._task()
        task.fast_path = not after_setup
        if skill.kind == "routine" and task.goal not in task.kinds:  # not triaged: a program was written for this
            task.realtime = True                                       # very request because it needed one
        self.run_skill(skill.name, args, skill)
        if self.task is not task or not self.session.task_active:  # the run (or a repair) already ended the task
            return
        if self.session._interrupted() or self.verifier is None or not task.skill_runs.get(skill.name, [False])[0]:
            return
        verdict = self.verify(f"the skill {skill.name} did it", task.activity)
        if verdict["complete"]:
            self.session._end_task(f"✅ {verdict['evidence'] or 'done by ' + skill.name}")
        else:  # replayed and not done: failed, and not offered again for this request
            task.skill_runs[skill.name][0] = False
            if self.skills is not None and self.skills.disable(skill.name) is not None:
                self.session.log(f"⚠️  skill {skill.name} did not do it: not offered again until it is learned again")
            self.advise(verdict["missing"])

    def fast_ready(self) -> bool:
        """May the known skill replay now, on the window in front? Only when what it works on is on screen, the same
        decision as for a routine about to be written. Decided from the screen with no model call where the skill
        says what it needs: it opens its own page, it was learned in this very window, or something it looks for is
        on screen (ready); none of what it looks for is (not ready). Else triage decides. When not ready, the setup
        it was learned with (else triage's) runs first and the skill replays after it (after_ready). With no setup
        goal a routine's task stops, and a macro's is stepped as usual (the brain sees the screen). False: it does not
        replay now."""
        skill, args = self.fast
        sess, task = self.session, self._task()
        obs, self._start_obs = self._start_obs, None
        off = self._off_scope(skill, obs)
        if off and not skill.setup:  # nothing recorded that would take it back to where it was learned
            sess.record_event({"event": "skill_ready", "skill": skill.name, "ready": False, "by": "scope", "why": off})
            sess.log(f"🧰 not replaying {skill.name}: {off}; working on it step by step")
            self.fast = None
            return False
        if self.verifier is None and self.owner_notes(skill.app, skill.site or ""):  # nothing would check his notes
            sess.log(f"🧰 not replaying {skill.name}: you gave standing instructions for {skill.app}, and no check "
                     "would confirm the replay follows them; working on it step by step")
            self.fast = None
            return False
        ready, why, looked, found =(False, off, [], []) if off else self._on_screen(skill, obs)
        setup = skill.setup
        if ready is None or (not ready and not setup):  # no way to tell from the screen, or no setup goal recorded
            verdict = self._classify(task.goal, self._triage_screen())
            task.triaged = True
            task.kinds[task.goal] = verdict.kind
            task.realtime = verdict.kind == "routine"
            if ready is None:
                ready, why = verdict.ready, "triage"
            setup = setup or verdict.setup
        sess.record_event({"event": "skill_ready", "skill": skill.name, "ready": ready, "by": why,
                           "looked_for": [n["text"] for n in looked], "found": found, "setup": "" if ready else setup})
        names = ", ".join(f'"{n["text"]}"' for n in looked[:4])
        if ready:
            sess.log(f"🧰 {skill.name}: its subject is on screen ({why}" + (f": {', '.join(found[:3])}" if found
                                                                            else "") + ")")
            return True
        sess.log(f"🧰 {skill.name}: its subject is not on screen ({why}" + (f"; looked for {names}" if names
                                                                            else "") + ")")
        self.fast = None
        task.triaged = True
        if not setup and skill.kind == "macro" and task.kinds.get(task.goal) != "routine":
            sess.log(f"   (not replaying {skill.name}; working on it step by step)")  # the brain sees the screen
            return False
        task.ready, task.setup, task.pending = False, setup, (skill, args)
        self.ready_for_routine()  # the setup starts here (or, with no goal for one, the task stops)
        return False

    def _on_screen(self, skill: Skill, obs: Observation | None) -> tuple[bool | None, str, list, list]:
        """(on screen: True / False / None = cannot tell, how that was decided, what it looks for, what of that was
        found). A browser's own toolbar and tabs say nothing about the page, so only the page is searched, and
        what the skill looks for in the toolbar (its address bar) does not count."""
        sess = self.session
        if skill.starts_anywhere:
            return True, "it opens its own page", [], []
        if skill.window and sess.target_title and normalize(skill.window) == normalize(sess.target_title):
            return True, "the window it was learned in", [], []
        looked = skill.targets
        if not looked:
            return None, "", [], []
        if obs is None:
            try:
                obs = sess.observer.observe(vision=False, pid=sess.target_pid)
            except Exception as e:  # noqa: BLE001 - cannot read it: triage decides
                sess.log(f"(could not read the window for {skill.name}: {e})")
                return None, "", looked, []
        elements = list(obs.elements)
        page = elements[:obs.content] if obs.page is not None and obs.content is not None else elements
        toolbar = elements[len(page):]
        looked = [n for n in looked if not any(grounding.shows(n, e.role, (e.label, e.value)) for e in toolbar)]
        if not looked:
            return None, "", [], []
        found = [n["text"] for n in looked if any(grounding.shows(n, e.role, (e.label, e.value)) for e in page)]
        return bool(found), "what it looks for" if found else "none of what it looks for is there", looked, found

    def _looked(self, world: World | None) -> None:
        """A program ran: where it last looked is where the task is (a routine task may have had no pass at all)."""
        obs = world.last_observation if world is not None else None
        if obs is not None and obs.pid not in self._own_pids() and self.task is not None:  # None: it ended the task
            self.task.site = site_of(obs, self.session.target_title or "")

    def _here(self, obs: Observation | None = None) -> tuple[str, str, bool, str] | None:
        """(app, site, a browser page or not, window title) of the target window now; None when it cannot be read."""
        sess = self.session
        if obs is None:
            try:
                obs = sess.observer.observe(vision=False, pid=sess.target_pid)
            except Exception as e:  # noqa: BLE001 - unknown, as if nothing was read
                sess.log(f"(could not read the window: {e})")
                return None
        title = sess.target_title or ""
        return obs.app or "", site_of(obs, title), obs.page is not None, title

    def _off_scope(self, skill: Skill, obs: Observation | None = None) -> str:
        """Why the skill does not belong here ("" = it does): it was learned in another app or on another site, its site
        is not known yet and this is a page with one, or the window cannot be read to tell."""
        here = self._here(obs)
        if here is None:
            return "the window could not be read to tell where this is"
        app, site, page, title = here
        if skill.fits(app, site, page):
            return ""
        return f"it was learned on {skill.where()}, and this is {site or (f'the window {title!r}' if title else app)}"

    def after_ready(self) -> int:
        """What it acts on is on screen (the setup put it there): replay the saved skill that waited for it, else
        write a routine. Returns the actions taken."""
        task = self._task()
        if task.pending is not None:
            self.fast, task.pending = task.pending, None
            self.run_fast(after_setup=True)
            return 1
        return self.automate()

    def setup_failed(self) -> str:
        """Why nothing was run: the setup did not get its subject on screen."""
        task = self._task()
        return SETUP_FAILED.format(setup=task.setup, withheld=task.withheld)

    # ------------------------------------------------------------------ is it really done?

    def verify(self, claim: str, activity: str = "", nothing_done: bool = False) -> dict:
        """The deliberate model's verdict on a completion claim, from a fresh read of the screen. Without a
        deliberate model (or if it fails) the claim stands, unverified. activity: what a program did (keys,
        clicks, typing), so "the game ended" alone does not pass for "it played"."""
        sess, task = self.session, self._task()
        if self.verifier is None:
            return {"complete": True, "evidence": "", "missing": ""}
        sess._status("thinking", "checking it is really done")
        try:
            look = self.world()
            screen, app = look.describe(), look.app()
            image, unseen = self._verify_picture(getattr(look, "_obs", None))
            if unseen:  # a canvas whose picture may not be sent: the claim cannot be checked here
                sess.record_event({"event": "verdict", "claim": claim, "complete": False, "unverifiable": unseen})
                return {"complete": False, "evidence": "", "missing": f"cannot be verified from here: {unseen}",
                        "unverifiable": unseen}
            verdict = author.verify_completion(self.verifier, task.aim or "; ".join(sess.requests[-1:]), screen,
                                               sess.recent[task.recent_start:], claim, app, activity, nothing_done,
                                               owner=self.owner_notes(app, task.site), image_jpeg=image)
        except Halt:
            return {"complete": False, "evidence": "", "missing": "interrupted"}
        except Exception as e:  # noqa: BLE001 - cannot check: accept, but do not learn from it
            sess.log(f"⚠️  could not check the result ({e}); taking the claim at its word")
            return {"complete": True, "evidence": "", "missing": ""}
        task.verdict = verdict
        task.verified = verdict["complete"]
        if not verdict["complete"]:
            task.unclean = task.unclean or "the result check said not done along the way"
        sess.record_event({"event": "verdict", "claim": claim, **verdict, "thinking": thinking_of(self.verifier)})
        said = f"confirmed: {verdict['evidence']}" if verdict["complete"] else f"not done yet: {verdict['missing']}"
        sess.detail(f"🔎 {said}")
        if not verdict["complete"]:  # a confirmed claim is said once, by the task's result line
            sess.log(f"💭 not done yet: {plain(verdict['missing'], 140)}")
        return verdict

    def _verify_picture(self, read) -> tuple[bytes | None, str]:
        """(the window's picture as JPEG for the result check, why it cannot be checked). Only on a screen with
        (almost) no readable elements (text_brain.poor, the step prompt's canvas test): there the picture is the
        evidence, made by the one picture function (picture_for: the cloud-picture rules). None and a reason when a
        picture rule withheld it and the page shows no text at all; else (None, "") and the check goes from the text,
        as always (a readable screen, a checking model that cannot see, a window that could not be captured)."""
        from io import BytesIO

        from wingman.live.text_brain import poor
        from wingman.perception import resize_to_width

        s, sess = self._s, self.session
        if read is None or not poor(read, s.vision_min_elements):
            return None, ""
        profile = getattr(self.verifier, "profile", None)
        if profile is None or not getattr(profile, "vision", False) or s.vision == "never":
            return None, ""  # a checking model that cannot see: from the text, as always
        try:
            picture = sess.picture_for(profile)
        except Exception as e:  # noqa: BLE001 - no picture: cannot be checked
            picture, why = None, str(e)
        else:
            name = getattr(profile, "name", "") or getattr(profile, "model", "") or "the model"
            why = sess._pictures_said.get(name, "") if picture is None else ""
        if picture is None:
            page = read.elements[:read.content] if read.content is not None else read.elements
            if not why or any((e.label or e.value).strip() for e in page):
                return None, ""  # not captured (no window), or some text to judge from: from the text, as always
            return None, f"the screen has no readable elements and its picture may not be sent ({why})"
        buf = BytesIO()
        resize_to_width(picture.image, s.live_screenshot_width).convert("RGB").save(buf, "JPEG", quality=85)
        return buf.getvalue(), ""

    def set_target(self, where: str, app: str = "") -> None:
        """The app and window the task now works in, as announced. Wingman's own window (its panel or console, in
        front when you typed the request) is never taken as the app: lessons would be filed under "python3"."""
        task = self._task()
        task.target = where
        pid = getattr(self.session, "target_pid", None)
        if app and pid is not None and pid not in self._own_pids():
            task.target_app = app

    def _own_pids(self) -> set:
        return {os.getpid(), getattr(self.session.runner, "host_pid", None)} - {None}

    def is_question(self) -> bool:
        """The request only asks to be told something: triage's verdict when it was triaged ("answer"), else how it
        reads ("what is ...", not "can you try ...?")."""
        task = self._task()
        if task.goal in task.kinds:
            return task.kinds[task.goal] == "answer"
        return author.asks_question(task.goal)

    def answered(self) -> None:
        self._task().answered = True

    def already_done(self) -> None:
        """The request was confirmed complete before anything was done: recorded as such, and nothing is learned."""
        self._task().already_done = True

    def advise(self, missing: str) -> None:
        task = self._task()
        task.advice = [f"Not done yet: {missing}"]
        self.session.recent.append(f"said it was complete -> the check says not yet: {missing}")

    def rejected_claim(self, missing: str) -> str:
        """A completion claim was rejected. After two, escalate: returns the next rung, else ""."""
        task = self._task()
        self.advise(missing)
        task.rejected += 1
        task.claims_rejected += 1
        if task.rejected < 2:
            return ""
        task.rejected = 0
        return self.next_rung()

    # ------------------------------------------------------------------ triage

    def should_triage(self) -> bool:
        t = self.task
        return (self.coder is not None and t is not None and not t.triaged and not t.fast_path and bool(t.goal)
                and t.passes == 0 and not t.automate_tried)

    def triage(self, why: str = "") -> str:
        """At the start of a request: "routine" (a timed task) goes straight to a routine instead of spending slow
        passes first; "steps" (or any doubt) steps as usual. Judged against the window the task starts in, so a routine
        whose subject is not on screen yet gets a setup goal first. The call is made only when the request hints at
        something other than steps (author.triage_hint), or `why` says why it is needed now (the brain asked for a
        routine); otherwise the task is stepped with no call first, which saves the call's seconds before the first
        action."""
        task = self._task()
        task.triaged = True
        why = why or ("triage_always" if self._s.triage_always else author.triage_hint(task.goal, self.previous))
        if not why:
            task.kinds[task.goal], task.triage_by = "steps", "hints"
            task.realtime, task.ready, task.setup = False, True, ""
            self.session.detail("🧭 steps (no triage call: nothing in the request hints at a timed task, a "
                                "question or a follow-up)")
            self.session.record_event({"event": "triage", "request": task.goal, "kind": "steps", "by": "hints",
                                       "seconds": 0.0, "previous": self.previous or None})
            return "steps"
        task.triage_by = "model"
        verdict = self._classify(task.goal, self._triage_screen(), self.previous, why=why)
        if verdict.goal and len(task.requests) == 1:  # a follow-up: from here on the task works on the restated goal
            task.restated[task.requests[0]] = verdict.goal
            self.session.log(f"💭 taken as: {plain(verdict.goal, 140)}")
        task.kinds[task.goal] = kind = verdict.kind
        if kind == "wait":  # until Wingman can wait for an event: one plain line, nothing done
            task.method, task.learnable = "wait", False
            self.session._end_task(f"💬 {author.WAIT_UNSUPPORTED}")
            return kind
        task.realtime = kind == "routine"
        task.ready, task.setup = verdict.ready, verdict.setup
        if verdict.ongoing:
            self.start_ongoing(verdict.minutes)
        if verdict.goal and kind == "routine" and self.skills is not None and task.pending is None:
            found = self.skills.exact(task.goal, self._triage_app)
            if found is not None:  # the restated request is one it knows: that skill replays once it is ready
                task.pending = found
        return kind

    def _triage_screen(self) -> str:
        """The window the task starts in, briefly: app, window title, its controls and some of its text."""
        sess = self.session
        try:
            obs = sess.observer.observe(vision=False, pid=sess.target_pid)
        except Exception as e:  # noqa: BLE001 - triage from the request alone
            sess.log(f"(triage without the screen: {e})")
            return ""
        self._triage_app = obs.app or ""
        lines = step_elements(obs, False, TRIAGE_CONTROLS, TRIAGE_TEXTS)
        head = f"APP: {obs.app or 'unknown'}" + (f"\nWINDOW TITLE: {sess.target_title}" if sess.target_title else "")
        return head + "\n" + ("\n".join(lines) or "(no readable elements)")

    def _classify(self, request: str, screen: str = "", previous: str = "", why: str = "") -> author.Triage:
        started = self.session.clock()
        try:
            verdict = author.triage(self.triager, request, screen, previous)
        except Exception as e:  # noqa: BLE001 - no triage: step as usual
            self.session.log(f"(skipped triage: {e})")
            verdict = author.Triage("unknown", f"no triage: {e}")  # stepped as usual, with no verdict to go by
        else:
            self.session.detail(f"🧭 {verdict.kind}" + (f": {verdict.reason}" if verdict.reason else ""))
            words = {"steps": "step by step", "routine": "a routine (timed)", "answer": "a question",
                     "wait": "something to wait for"}.get(verdict.kind, verdict.kind)
            self.session.log(f"💭 {words}" + (f": {plain(verdict.reason, 120)}" if verdict.reason else ""))
        self.session.record_event({"event": "triage", "request": request, "kind": verdict.kind,
                                   "thinking": thinking_of(self.triager),
                                   "reason": verdict.reason, "ready": verdict.ready, "setup": verdict.setup,
                                   "previous": previous or None, "goal": verdict.goal or None, "by": "model",
                                   "why": why or None, "seconds": round(self.session.clock() - started, 3)})
        return verdict

    def triaged_by_hints(self) -> bool:
        """This task is being stepped with no triage call made (no hint in the request)."""
        return self.task is not None and self.task.triage_by == "hints"

    # ------------------------------------------------------------------ setup before a routine

    def setup_running(self) -> str:
        """The setup goal while the steps work on it, else ""."""
        t = self.task
        return t.setup if t is not None and t.setup_state == "running" else ""

    @property
    def setup_verified(self) -> bool:
        return self.task is not None and self.task.setup_state == "verified"

    def ready_for_routine(self) -> bool:
        """May a routine be written now? Only for something on screen: triage said it is, or the setup that put it
        there was confirmed from the screen (then the task re-targets to the window the setup left). Otherwise the
        setup starts here and the step loop works on it; with no setup goal the task stops. No coder call either way."""
        sess, task = self.session, self._task()
        if task.setup_state == "verified":
            task.setup_state, task.setup_end = "done", len(sess.recent)
            sess.after_setup()
            return sess.task_active
        if task.ready or task.setup_state == "done":
            return True
        if task.setup_state == "running":
            return False
        if not task.setup:
            sess.record_event({"event": "setup", "stage": "skipped", "goal": task.goal,
                               "skill": task.pending[0].name if task.pending else None})
            sess._end_task("🛑 What this request works on is not on screen, and I have no way to open it first, so "
                           f"{task.withheld}.")
            return False
        task.setup_state = "running"
        sess.requests.extend(sess.typed)  # the request stays on record; the passes are shown the setup goal
        sess.typed = []
        sess.protect_user_pages()
        sess.log(f"🧰 not on screen yet; setting it up first: {task.setup}")
        sess.record_event({"event": "setup", "stage": "start", "goal": task.setup,
                           "skill": task.pending[0].name if task.pending else None})
        return False

    def shown_requests(self, requests: list[str]) -> list[str]:
        """What a step pass is told the user asked: while the setup runs, only the setup goal."""
        setup = self.setup_running()
        return [SETUP_REQUEST.format(setup=setup)] if setup else requests

    def setup_confirmed(self, evidence: str) -> None:
        task = self._task()
        task.setup_state = "verified"
        self.session.log(f"🧰 set up: {evidence or task.setup}")
        self.session.record_event({"event": "setup", "stage": "done", "goal": task.setup, "evidence": evidence})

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
        if skill.exact_only and normalize(skill.request) != normalize(self._task().goal):
            sess.recent.append(f"skill {name} -> not done: it only repeats the exact request it was learned from "
                               f"({skill.request!r}); do this one step by step")
            return 1
        if off := self._off_scope(skill):  # a page it was not learned on: its program would act on the wrong things
            sess.log(f"🧰 not running {name}: {off}")
            sess.recent.append(f"skill {name} -> not done here; do it step by step: {off}")
            return 1
        if sess.dry_run:  # its program or recorded steps would act at once: that is the decision to show
            self._task().dry_run = True
            sess.end_dry_run(f"it would run the saved skill {skill.signature()}")
            return 0
        sess.check_covered()
        sess._status("acting", f"Running skill {skill.name}")
        keeps_memory = self.skills is not None and skill.kind == "routine"
        saved = {"at": sess.clock()}

        def save_now_and_then(w: World) -> None:
            if keeps_memory and w.clock() - saved["at"] >= MEMORY_SAVE_EVERY:
                saved["at"] = w.clock()
                self.skills.save_memory(skill.name, w.memory)

        began = sess.task_active
        world = self.world(memory=skill.memory, label=f"Running skill {skill.name}", every=save_now_and_then)
        try:
            result = run_skill(skill, args, world)
        finally:  # however it ended: done, failed, stopped by you, or an error in Wingman itself
            if keeps_memory:
                self.skills.save_memory(skill.name, world.memory)
        self._looked(world)
        if began and not sess.task_active:  # it ended the task (a human check): nothing to count it against
            sess.log(f"⚡ ran skill {skill.name} -> {result.describe()}")
            return max(result.actions, 1)
        task = self._task()
        task.actions += result.actions
        task.method = skill.kind
        task.learnable = False
        if skill.name not in task.used_skills:
            task.used_skills.append(skill.name)
        ok, secs = task.skill_runs.get(skill.name, [True, 0.0])
        task.skill_runs[skill.name] = [ok and result.success, secs + result.seconds]
        task.activity = world.activity_line() if skill.kind == "routine" else ""
        line = f"ran skill {skill.name} -> {result.describe()}"
        sess.recent.append(line)
        sess.log(f"⚡ {line}  ({result.seconds:.1f}s, {result.actions} actions)")
        return max(result.actions, 1) + self._repair_saved(skill, result, world)

    def _repair_saved(self, skill: Skill, result: SkillRunResult, world: World) -> int:
        """A saved routine failed through its own fault (gave up, stalled, error, budget). If the task is complete
        anyway, end it and repair the routine in the background. Otherwise it is repaired now, from its code and the
        evidence of this run, only in a task that needs a routine (Task.realtime); a task being stepped goes back to
        stepping, and the failed run is counted. Returns the actions the repair took."""
        sess, task = self.session, self._task()
        if (skill.kind != "routine" or result.success or result.halted or self.coder is None or self.skills is None
                or result.ended not in ("gave up", "stalled", "budget", "error", "not progressing", "did nothing")
                or sess._interrupted()):
            return 0
        facts = "\n\n".join(f for f in (grounding.check(skill.code, world.seen_labels, world.seen_values).report(),
                                         world.pixel_report()) if f)
        evidence = {"problem": result.reason, "trace": list(world.trace), "notes": list(world.notes), "facts": facts}
        goal = skill.description or skill.request or task.goal
        if self.verifier is not None and result.ended != "did nothing":  # a stale screen would only confirm it
            verdict = self.verify(f"the skill {skill.name} ran, though it reported: {result.reason}")
            if verdict["complete"]:  # done anyway: don't make you wait for the repair
                try:
                    look = self.world()
                    screen, app = look.describe(), look.app()
                except Halt:
                    return 0
                sess._end_task(f"✅ {verdict['evidence'] or 'done'}")  # first: this failed run is counted, then
                if task.realtime:  # the repair resets the streak: queued once the end has counted the run
                    sess.after_task_end(lambda: self.learner.submit(
                        f"repairing skill {skill.name}", lambda: self._repair_offline(skill, goal, evidence, screen,
                                                                                      app)))
                return 0
        if not task.realtime:
            sess.log(f"   (not repairing {skill.name}: {STEPPED})")
            return 0
        left = self._s.routine_attempts + task.extra_attempts - task.routine_attempts
        if left <= 0:
            return 0
        sess.log(f"🔧 the skill {skill.name} failed ({result.ended}): repairing it")
        deep, deep_after, coder_first = self._coders()
        verify = None
        if self.verifier is not None:
            def verify(world):
                verdict = self.verify("the repaired routine says it finished", world.activity_line())
                return None if verdict["complete"] else verdict["missing"]
        dev = develop(self.coder, goal, lambda memory: self.world(memory=memory), left, code=skill.code,
                      problem=evidence["problem"], trace=evidence["trace"], notes=evidence["notes"], facts=facts,
                      verify=verify, stop=lambda: sess._interrupted() or not sess.task_active,
                      log=sess.log, status=sess._status,
                      retry_temperature=self._s.retry_temperature, deep=deep,
                      deep_after=deep_after, fast_fails=task.fast_fails, deep_off=task.deep_off,
                      coder_first=coder_first,
                      record=sess.record_event)
        task.fast_fails, task.deep_off = dev.fast_fails, dev.deep_off
        task.routine_attempts += len(dev.attempts)
        task.actions += dev.actions
        self._looked(dev.world)
        if not dev.success:
            task.routine_problem = dev.problem or task.routine_problem
            sess.recent.append(f"repaired skill {skill.name} -> did not work either: {dev.problem}")
            return max(dev.actions, 1)
        task.candidate = (dev.code, dev.world, goal, dev.result.seconds)
        task.candidate_for = skill.name
        sess.recent.append(f"repaired skill {skill.name} -> finished: {dev.result.summary}")
        if verify is not None:  # confirmed from the screen: done, and the repair is saved when the task ends
            sess._end_task(f"✅ {(task.verdict or {}).get('evidence') or dev.result.summary}")
        return max(dev.actions, 1)

    def _repair_offline(self, skill: Skill, goal: str, evidence: dict, screen: str, app: str) -> None:
        """Learner thread: the task is done, so the repair is written from the failure's evidence without running it.
        Saved as a new version, replacing the previous one."""
        from wingman.develop import same_program
        from wingman.routines import RoutineError, validate

        code = author.repair_routine(self.coder, goal, skill.code, evidence["problem"], evidence["trace"], screen,
                                     app, evidence["notes"], evidence["facts"])
        try:
            validate(code)
        except RoutineError as e:
            self.session.log(f"(the background repair of {skill.name} was not valid: {e})")
            return
        if same_program(code, skill.code):
            return
        fixed = self.skills.rewrite(skill.name, code)
        if fixed is not None:
            self.session.log(f"💾 repaired skill {fixed.name} in the background (v{fixed.version}, not yet run)")

    # ------------------------------------------------------------------ routines

    def can_escalate(self) -> bool:
        """A routine may take over: only in a task that needs one (Task.realtime), once, not while its setup runs, and
        not on a canvas screen when a react phase is offered (a game: the Planner hands it to the fast model)."""
        if getattr(self, "_canvas", False) and getattr(self._s, "reactive_model", ""):
            return False
        return (self.coder is not None and self.task is not None and self.task.realtime
                and not self.task.automate_tried and self.session.task_active and self.task.setup_state != "running")

    def should_escalate(self, passes: int) -> bool:
        """A task that needs a routine is being stepped (a saved skill it replayed did not finish the job): hand it to
        a routine after automate_after passes."""
        return self.can_escalate() and passes >= self._s.automate_after

    def escalate(self, goal: str = "") -> int:
        """From stepping to a routine, whatever asked for it (only for a task that needs one: automate). First, if
        anything was done, ask the verifier whether the request is already complete. If it is, the task ends and
        nothing is written."""
        task = self._task()
        if task.realtime and task.actions and self.verifier is not None and task.ongoing is None:
            verdict = self.verify("before writing a routine for it: is the request already done?")
            if verdict["complete"]:
                self.session._end_task(f"✅ {verdict['evidence'] or 'done'}")
                return 0
        return self.automate(goal)

    # ------------------------------------------------------------------ when stepping is stuck

    def next_rung(self) -> str:
        """What to try when stepping is stuck: "automate" (once, with a coder, only in a task that needs a routine),
        then "rethink" (the advisor, else the deliberate model, settings.rethinks times), then "stop"."""
        if self.can_escalate():
            return "automate"
        if self.can_rethink():
            return "rethink"
        return "stop"

    def can_rethink(self) -> bool:
        task = self._task()
        if task.advisor_stage in ("driving", "done"):  # the advisor advised and drove: nobody left to ask
            return False
        if task.advisor_stage == "advised":
            return self._advisor_next(task) is not None
        if self._advisor_choice(quiet=True).profile is not None and task.advisor_ok is not False:
            return self._advisor_left(task) > 0
        return self.deliberate is not None and task.rethinks < self._s.rethinks

    def _advisor_next(self, task: Task) -> str | None:
        """After its advice: "take over" while it may still drive, else None."""
        s = self._s
        if s.advisor_takeover_passes > 0 and self._advisor_left(task) > 0 and not task.realtime:
            return "take over"
        return None

    def _advisor_left(self, task: Task) -> int:
        """Advisor calls still allowed: per task (advisor_max_calls), or for a long task per hour
        (advisor_calls_per_hour)."""
        if task.ongoing is not None:
            return task.ongoing.advisor_left()
        return self._s.advisor_max_calls - task.advisor_calls

    def _advisor_choice(self, quiet: bool = False):
        """Settings' advisor now (advisor.Choice). Without one, says once per session that one could help (unless
        you turned it off)."""
        try:
            choice = self.advisor.choice()
        except Exception as e:  # noqa: BLE001 - an unreadable prefs file: no advisor, as before
            from wingman.advisor import Choice

            choice = Choice(None, why_not=f"advisor unavailable: {e}")
        if choice.profile is None and not quiet and not choice.chose_none and not self.advisor.suggested:
            self.advisor.suggested = True
            self.session.log(f"   ({choice.why_not})")
        return choice

    def _advisor(self, purpose: str):
        """The advisor to call now for `purpose` ("advice" | "code"), or None: none configured, no key, turned off,
        you said no ("ask"), or the task's calls are used up. In "ask" mode you are asked once per task, through the
        same confirmation as a risky action."""
        task = self._task()
        choice = self._advisor_choice()
        if choice.profile is None or task.advisor_ok is False or self.session.dry_run:
            return None
        if self._advisor_left(task) <= 0:
            per = "this hour" if task.ongoing is not None else "this task"
            self.session.detail(f"   (the advisor's calls for {per} are used up)")
            return None
        if choice.when == "ask" and task.advisor_ok is None:
            from wingman.models import provider_label

            what = "the window"  # a cloud advisor is never sent the whole screen (picture_for)
            question = (f"Wingman is stuck. Send {what} to {provider_label(choice.profile)} for advice?"
                        if purpose == "advice" else
                        f"Send {what} to {provider_label(choice.profile)} to write the program?")
            confirm = getattr(self.session.runner, "confirm", None)
            try:
                task.advisor_ok = bool(confirm(question, "the advisor is a cloud model")) if confirm else False
            except Exception:  # noqa: BLE001 - no answer is no
                task.advisor_ok = False
            self.session.record_event({"event": "advisor_asked", "question": question, "allowed": task.advisor_ok})
            if not task.advisor_ok:
                self.session.log("   (not asking the advisor: you said no; carrying on locally)")
                return None
        task.advisor_ok = True
        return choice

    def _count_call(self) -> int | None:
        """One more advisor call in this task: its number, or None past the cap."""
        task = self._task()
        if self._advisor_left(task) <= 0:
            return None
        task.advisor_calls += 1
        if task.ongoing is not None:
            task.ongoing.count_advisor()
        return task.advisor_calls

    def rethink(self, for_routine: bool = False) -> int:
        """Ask for a second opinion: the cloud advisor when one is set up (advice first, then it takes over for a
        few passes), else the deliberate model. The advice goes into every later pass, and the loop guard starts over
        so the brain gets a real second chance. for_routine: the advice is for the next program, so it is given the
        routine API and must speak in its terms."""
        sess, task = self.session, self._task()
        task.rethinks += 1
        if task.advisor_stage == "advised" and not for_routine and self._advisor_next(task):
            choice = self._advisor("advice")
            if choice is not None:
                return self._take_over(choice)
        elif task.advisor_stage == "":
            choice = self._advisor("advice")
            if choice is not None:
                done = self._ask_advisor(choice, for_routine)
                if done is not None:
                    return done
        if self.deliberate is None:
            return 1
        sess._status("thinking", "rethinking")
        sess.log("💡 I'm stuck: asking for a second opinion")
        try:
            look = self.world()
            screen, app = look.describe(), look.app()
            advice = author.rethink(self.deliberate, task.aim or "; ".join(sess.requests[-1:]), screen,
                                    sess.recent[task.recent_start:], task.last_check, app,
                                    task.routine_problem,
                                    api=API_DOC if for_routine else "")
        except Halt:
            return 0
        except Exception as e:  # noqa: BLE001 - no advice; the ladder goes on
            sess.log(f"❌ could not get advice: {e}")
            return 1
        sess.record_event({"event": "ladder", "step": "rethink", "for_routine": for_routine, "advice": advice,
                           "thinking": thinking_of(self.deliberate)})
        if advice:
            task.advice = [advice]
            sess.log(f"💡 {advice}")
            sess.recent.append(f"asked for advice -> {advice}")
        sess.reset_loop_guard()
        return 1

    # ------------------------------------------------------------------ the cloud advisor

    def _ask_advisor(self, choice, for_routine: bool) -> int | None:
        """The advisor's diagnosis and plan in place of the local second opinion. None if the call failed (the
        local second opinion is asked instead)."""
        from wingman import advisor as adv

        sess, task = self.session, self._task()
        n = self._count_call()
        if n is None:
            return None
        sess._status("thinking", "asking the advisor")
        sess.log(f"💡 I'm stuck: asking the advisor ({choice.label})")
        try:
            obs = sess.observer.observe(vision=False, pid=sess.target_pid)
            shot = self.advisor.screenshot(choice.view, sess, obs, profile=choice.profile)
            image, geo, what, masked = shot if shot is not None else (None, None, "", 0)
            client = author.Interruptible(self.advisor.client(choice.profile), sess.interrupter)
            lessons = [l.prompt_line() for l in self.memory.lesson_store.for_prompt(task.app, task.site, limit=6)] \
                if self.memory is not None and task.app else []
            elements = [e.line(geo) for e in obs.elements[:adv.MAX_ELEMENTS]]
            note = (f"THE SCREENSHOT ({image.width} x {image.height} px) shows {what}"
                    + (f"; {masked} password field(s) are blacked out" if masked else "") + "."
                    if image is not None else "NO SCREENSHOT could be sent this time; work from the elements.")
            earlier = task.advisor_advice.render() if task.advisor_advice is not None else ""
            request = "; ".join(task.requests) or "; ".join(sess.requests[-1:])
            text = adv.advice_prompt(request, task.aim, obs.app or task.app, sess.target_title or "",
                                     sess.recent[task.recent_start:], task.last_check,
                                     task.routine_problem, lessons,
                                     earlier, note, elements, api=API_DOC if for_routine else "")
            started = time.monotonic()
            try:
                reply = client.complete(adv.SYSTEM, text, adv.to_jpeg(image, adv.JPEG_QUALITY)) \
                    if image is not None else client.complete(adv.SYSTEM, text)
            finally:
                adv.Sent(sess, choice)("advice", adv.SYSTEM, text, image, what, masked, n, client=client.inner,
                                       started=started)
        except Halt:
            return 0
        except Exception as e:  # noqa: BLE001 - no advice from it: the local second opinion
            sess.log(f"❌ the advisor could not help: {e}")
            return None
        advice = adv.parse_advice(reply, geo)
        sess.record_event({"event": "ladder", "step": "advisor", "for_routine": for_routine, "reply": reply,
                           "diagnosis": advice.diagnosis, "steps": advice.steps,
                           "points": [[round(x), round(y)] for x, y in advice.points]})
        if not advice.diagnosis and not advice.steps:
            sess.log("❌ the advisor's reply had no diagnosis or plan")
            return None
        task.advisor_stage, task.advisor_advice, task.advice = "advised", advice, []
        sess.log(f"💡 advisor: {plain(advice.diagnosis, 200)}")
        for i, step in enumerate(advice.steps, start=1):
            sess.log(f"   {i}. {plain(advice.step_text(i - 1), 120)}")
        sess.recent.append(f"asked the advisor -> {advice.render()}")
        if advice.points:
            sess._shot_next = True  # its point is shown in the next screenshot's pixels
        sess.reset_loop_guard()
        return 1

    def _take_over(self, choice) -> int:
        """Still stuck after the advice: the advisor drives the step loop for settings.advisor_takeover_passes passes
        (the same protocol, guards and confirmations), then hands back."""
        from wingman.advisor import AdvisorBrain

        sess, task = self.session, self._task()
        passes = min(self._s.advisor_takeover_passes, self._advisor_left(task))
        if passes <= 0:
            return 1
        self._local_brain = sess.brain
        sess.brain = AdvisorBrain(self.advisor.client(choice.profile), self.advisor, sess, choice, self._count_call)
        task.advisor_stage, task.takeover_left = "driving", passes
        sess.log(f"🧭 still stuck: the advisor ({choice.label}) takes over for up to {passes} passes")
        sess.record_event({"event": "ladder", "step": "advisor_takes_over", "passes": passes})
        sess.reset_loop_guard()
        return 1

    def _hand_back(self, why: str | None) -> None:
        """The local brain drives again (why: said in the log; None at the end of a task)."""
        if self._local_brain is None:
            return
        from wingman.advisor import AdvisorBrain

        sess = self.session
        if isinstance(sess.brain, AdvisorBrain):  # unless you picked another brain meanwhile
            sess.brain = self._local_brain
        self._local_brain = None
        task = self.task
        if task is not None and task.advisor_stage == "driving":
            task.advisor_stage, task.takeover_left = "done", 0
        if why:
            sess.log(f"🧭 the advisor hands back ({why})")
            sess.record_event({"event": "ladder", "step": "advisor_hands_back", "why": why})

    def advisor_coder(self):
        """The advisor as the coder of first programs, wrapped to be stoppable and logged, or None."""
        from wingman.advisor import AdvisorCoder

        choice = self._advisor("code")
        if choice is None:
            return None
        inner = AdvisorCoder(self.advisor.client(choice.profile), self.advisor, self.session, choice,
                             self._count_call)
        return author.Interruptible(inner, self.session.interrupter)

    def _learn_advice(self, task: Task) -> None:
        """Advice that led to a verified success becomes a lesson for this app and site, so the same stuck point does
        not need the advisor next time."""
        where = f"On {task.site}" if task.site and not task.site.startswith("*.") else f"In {task.app or 'this app'}"
        text = task.advisor_advice.lesson(where)
        if not text or self.memory is None or not task.app:
            return
        try:
            added = self.memory.lesson_store.add(task.app, [text], success=True, site=task.site, source="advisor")
        except Exception as e:  # noqa: BLE001 - a lesson is best-effort
            self.session.log(f"(could not save the advisor's lesson: {e})")
            return
        if added:
            self.session.log(f"📝 learned from the advisor: {plain(text, 160)}")
            self.session.record_event({"event": "lessons", "app": task.app, "site": task.site, "added": [text],
                                       "source": "advisor"})

    def stuck_message(self, reason: str = "") -> str:
        """What it is stuck on, in plain words: its last look at the screen, why it stopped (reason), the last tries
        that failed, and the help it got before giving up (programs, advice, the advisor driving)."""
        task = self._task()
        lines = self.session.recent[task.recent_start:]
        failed = [l for l in lines if NO_CHANGE_MARK in l or "-> not done" in l or "-> error" in l or "failed" in l]
        tries = "; ".join(l.split(NO_CHANGE_MARK)[0] for l in (failed or lines)[-3:])
        where = task.last_check or "the request is not done"
        helped = [f"{task.routine_attempts} program{'s' if task.routine_attempts > 1 else ''}"] \
            if task.routine_attempts else []
        if task.advisor_stage in ("driving", "done"):
            helped.append("the advisor's advice, then the advisor working on it itself")
        elif task.advisor_stage == "advised":
            helped.append("the advisor's advice")
        elif task.rethinks:
            helped.append("a second opinion" + (f" ({task.rethinks} times)" if task.rethinks > 1 else ""))
        stuck = " ".join(part for part in (f"I'm stuck: {where}.", reason, f"Last tries: {tries}." if tries else "",
                                           f"Also tried: {', '.join(helped)}." if helped else "") if part)
        if task.advisor_stage in ("driving", "done"):
            stuck = "The advisor could not do it either. " + stuck
        return f"{self.setup_failed()} {stuck}" if task.setup_state == "running" else stuck

    @property
    def verifying(self) -> bool:
        return self.task is not None and self.task.candidate is not None

    def automate(self, goal: str = "") -> int:
        """Have the coder write a routine for the goal and run it, repairing it when it fails. Only in a task that
        needs one (Task.realtime); any other is told to carry on step by step."""
        if not self._task().realtime:
            self.session.recent.append(f"automate -> not done: {STEPPED}")
            return 1
        if self.coder is None:
            self.session.recent.append("automate -> not done: no coder model is set up; carry on step by step")
            return 1
        task = self._task()
        if task.setup_state == "running":  # never a program for something that is not on screen yet
            self.session.log(f"   (no routine yet: first {task.setup})")
            self.session.recent.append(f"automate -> not done: first get it on screen step by step: {task.setup}")
            return 1
        if self.session.dry_run:  # a program acts at machine speed as it runs: none is written in a dry run
            task.dry_run = True
            self.session.end_dry_run("this needs a routine (a small program), and none is written or run in a "
                                     "dry run")
            return 0
        task.automate_tried = True
        task.learnable = False
        goal = goal or task.goal or "; ".join(self.session.requests[-1:])
        self.session.record_event({"event": "ladder", "step": "automate", "goal": goal})
        return self._routine_loop(goal)

    def unverified(self, check: str) -> int:
        """The brain looked after a routine said it finished, and the request is not complete."""
        task = self._task()
        code, world, goal, _ = task.candidate
        task.candidate = None
        if task.routine_attempts >= self._s.routine_attempts + task.extra_attempts:
            if task.realtime:  # a loop or a game is never stepped through
                self.session._end_task(f"🛑 the program said it finished, but: {check}")
                return 0
            self.session.recent.append(f"ran a routine -> it said it finished, but: {check}")
            return 1  # out of repairs: carry on step by step
        problem = f"the routine reported success but the request is not complete: {check}"
        facts = grounding.check(code, world.seen_labels, world.seen_values).report()
        return self._routine_loop(goal, code, problem, world.trace, world.notes, facts, failed=(code, world))

    def _routine_loop(self, goal: str, code: str | None = None, problem: str = "", trace: list[str] | None = None,
                      notes: list[str] | None = None, facts: str = "", failed: tuple | None = None) -> int:
        sess, task = self.session, self._task()
        left = self._s.routine_attempts + task.extra_attempts - task.routine_attempts
        if left <= 0:
            sess.recent.append(f"automate -> not done: no routine attempts left for this request ({problem})")
            return 1
        deep, deep_after, coder_first = self._coders()
        lessons = [l.prompt_line() for l in self.memory.lesson_store.for_prompt(task.app, task.site, limit=6)] \
            if self.memory is not None and task.app else []
        sess.check_covered()
        verify = None
        if self.verifier is not None:
            def verify(world):
                verdict = self.verify("the routine says it finished", world.activity_line())
                return None if verdict["complete"] else verdict["missing"]
        tried = sess.recent[max(task.recent_start, task.setup_end):]  # the setup's steps were not tries at this
        dev = develop(self.coder, goal, lambda memory: self.world(memory=memory), left, code=code, problem=problem,
                      trace=trace, notes=notes, facts=facts, tried=tried, lessons=lessons,
                      verify=verify, stop=lambda: sess._interrupted() or not sess.task_active,
                      log=sess.log, status=sess._status,
                      retry_temperature=self._s.retry_temperature, deep=deep,
                      deep_after=deep_after, fast_fails=task.fast_fails, deep_off=task.deep_off,
                      coder_first=coder_first, failed_run=failed,
                      record=sess.record_event)
        task.fast_fails, task.deep_off = dev.fast_fails, dev.deep_off
        task.routine_attempts += len(dev.attempts)
        task.actions += dev.actions
        self._looked(dev.world)
        if dev.result is not None:
            task.method = "routine"
        r = dev.result
        if dev.success:
            task.candidate = (dev.code, dev.world, goal, r.seconds)
            line = f"ran a routine -> finished: {r.summary}"
            if verify is not None:  # confirmed from the screen already: the task is done
                sess.recent.append(line)
                sess.log(f"🤖 {line}  ({r.seconds:.1f}s, {r.actions} actions)")
                evidence = (task.verdict or {}).get("evidence") or r.summary
                sess._end_task(f"✅ {evidence}")
                return max(dev.actions, 1)
        elif dev.halted:
            line = f"ran a routine -> stopped: {dev.problem or 'interrupted'}"
        elif not dev.attempts:
            sess.log(f"❌ could not get a routine: {dev.problem}")
            line = f"automate -> failed: {dev.problem}"
        else:
            line = f"ran a routine -> failed after {task.routine_attempts} tries: {dev.problem}"
        if not dev.success and dev.problem:
            task.routine_problem = dev.problem
        sess.recent.append(line)
        if r is not None and (dev.success or dev.halted):
            sess.log(f"🤖 {line}  ({r.seconds:.1f}s, {r.actions} actions)")
        if not dev.success and not dev.halted and dev.attempts and not sess._interrupted():
            if task.realtime:  # a loop or a game: stepping through it is never the fallback
                return max(dev.actions, 1) + self._routine_again(goal, dev)
            if self.can_rethink():
                self.rethink()  # the routine is out of tries and the request is still not done: next rung
        return max(dev.actions, 1)

    def _coders(self) -> tuple:
        """(deep coder, failed repairs before it writes afresh, who writes first). With the advisor set up, it is the
        deep coder: it writes the first program, the fast local coder repairs, and two failed repairs in a row go
        back to it. Otherwise the local deep coder, as settings say."""
        s, task = self._s, self._task()
        if not task.deep_off:
            cloud = self.advisor_coder()
            if cloud is not None:
                return cloud, 2, "deep"
        return self.coder_deep, s.coder_deep_after, s.coder_first

    def _routine_again(self, goal: str, dev) -> int:
        """A real-time task's routines are out of tries: once, advice in the routine API's terms and as many attempts
        again, repairing the last program with it; after that, stop and say what failed last."""
        sess, task = self.session, self._task()
        if task.extra_attempts == 0 and self.can_rethink():
            task.extra_attempts = self._s.routine_attempts
            self.rethink(for_routine=True)
            world = dev.world
            advice = f"\nADVICE FROM A SECOND LOOK: {task.advice[0]}" if task.advice else ""
            facts = "\n\n".join(f for f in (grounding.check(dev.code, world.seen_labels, world.seen_values).report(),
                                             world.pixel_report()) if f) if world and dev.code else ""
            return self._routine_loop(goal, dev.code, f"{dev.problem}{advice}", world.trace if world else None,
                                      world.notes if world else None, facts,
                                      failed=(dev.code, world) if world is not None and dev.code else None)
        sess.record_event({"event": "ladder", "step": "stop", "why": task.routine_problem or dev.problem})
        sess._end_task(f"🛑 no program for this worked after {task.routine_attempts} tries; the last one: "
                       f"{task.routine_problem or dev.problem}")
        return 0

    # ------------------------------------------------------------------ learning (learner thread)

    def _learn_macro(self, task: Task) -> None:
        self.save_macro(task.goal, task.app, task.steps, task.window, task.site)

    def save_macro(self, request: str, app: str, steps: list[dict], window: str, site: str | None = None,
                   slots: dict | None = None) -> None:
        """Learner thread: recorded steps that did `request` saved as a macro, its values that a user would change made
        parameters (author.generalize); nothing when the model reads them as not reusable. slots: parameters the steps
        already carry as {name} (what you typed in a demonstration), each with its value in the request or ""."""
        if self.deliberate is None:
            info = {"reusable": True, "name": slugify(request), "description": request, "params": {}}
        else:
            info = author.generalize(self.deliberate, request, app, steps)
        if not info["reusable"]:
            return
        steps, params = parameterize(steps, info["params"])
        params = {**(slots or {}), **params}
        # No parameters although the request names values (51 times 17): the steps replay exactly those values, so
        # it is kept for this very request only, named after it, and never offered for other requests.
        exact = not params and has_specific_values(request)
        name = short_name(request, words=8) if exact else info["name"]
        saved = self.skills.save(Skill(name=name, kind="macro", description=request if exact else info["description"],
                                       app=app, request=request, params=params, steps=steps, exact_only=exact,
                                       needs=macro_targets(steps), window=window, site=site))
        self.session.log(f"💾 saved skill {saved.signature()} (macro, {len(steps)} steps"
                         + (", only for this exact request)" if exact else ")"))

    def _run_facts(self, task: Task, success: bool, summary: str) -> RunFacts:
        """What lessons are learned from (lessons.py), taken when the task ends: the next task changes the session."""
        verdict = task.verdict or {}
        return RunFacts(run=self._run_id(task),
                        app=task.app, goal=task.goal, success=self._trusted(task, success),
                        outcome=("SUCCESS: " if success else "FAILED: ") + summary.lstrip("✅🛑 "),
                        steps=list(task.trace), evidence=verdict.get("evidence", "") if verdict.get("complete") else "",
                        final_texts=list(task.final_texts), window_title=self.session.target_title or "",
                        site=task.place or task.site, shown=list(task.shown_lessons),
                        told=[(u["lesson"], u["after_action"]) for u in task.utterances if u.get("lesson")],
                        corrected=bool(self._not_clean(task)))

    def _learn_lessons(self, run: RunFacts, model: bool = True) -> None:
        phrase = same = None
        if self.deliberate is not None and model:
            def phrase(r, facts):
                return author.phrase_lessons(self.deliberate, r.goal, r.outcome, facts)

            def same(a, b):
                return author.same_meaning(self.deliberate, a, b)
        store = self.memory.lesson_store
        for lesson_id, then in run_then(run):
            store.add_evidence(lesson_id, then)
        learned = store.learn(run, phrase, same)
        self.last_learned = learned.lines()
        if learned.added or learned.confirmed or learned.retired:
            self.session.record_event({"event": "lessons", "run": run.run, "app": run.app, "site": run.site,
                                       "added": [l.text for l in learned.added],
                                       "confirmed": [l.text for l in learned.confirmed],
                                       "retired": [f"{l.text} ({l.retired_why})" for l in learned.retired],
                                       "rejected": [f"{t} ({why})" for t, why in learned.rejected]})
        if learned.added:  # the lessons themselves, short: they are what it will be told next time here
            where = " · ".join(p for p in (run.app, learned.added[0].site) if p)
            self.session.log(f"📝 learned for {where or 'any app'}:")
            for l in learned.added:
                self.session.log(f"   · {plain(l.text, 140)}")
        if learned.confirmed:
            self.session.log(f"📝 {len(learned.confirmed)} lesson(s) confirmed by this run")
        for l in learned.retired:
            self.session.log(f"📝 retired: {plain(l.text, 100)} ({l.retired_why})")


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

    def __getattr__(self, name):  # executor, host_pid, ...: the runner's
        return getattr(self.runner, name)


def stoppable(client, interrupter):
    """The client wrapped so that its calls end at once when you stop the task (None stays None)."""
    if client is None or isinstance(client, author.Interruptible):
        return client
    return author.Interruptible(client, interrupter)


def run_then(run: RunFacts) -> list[tuple[str, list[str]]]:
    """(lesson id, the next actions) for each lesson you told it during the run: what it did after you said it."""
    return [(lid, [s.event() for s in run.steps[at:at + 3]]) for lid, at in run.told]


def seen_targets(code: str, world: World) -> list[dict]:
    """What a routine looks for (its w.find filters) that its verified run saw on screen, on an element of the role it
    asked for: kept with the skill, for telling next time whether what it works on is on screen before it replays."""
    roles = getattr(world, "seen_roles", {}) or {}
    return [n for n in grounding.find_targets(code)
            if any(grounding.shows(n, role, [*labels, *values]) for role, (labels, values) in roles.items())]
