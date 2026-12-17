"""The loop: observe -> ask the model for one action -> safety gate -> act -> repeat.

You can interrupt it at any point: kill (double Esc), pause by taking over the mouse or keyboard, or steer with
new instructions (typed at the pause prompt, or spoken with --voice). The model can be switched mid-session.
"""

from __future__ import annotations

import queue
import time
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from wingman import prompts
from wingman.actions import Action, ActionParseError, _extract_json, parse_action
from wingman.config import Settings
from wingman.control import Control
from wingman.memory import Memory
from wingman.models import ModelClient, ModelError, make_client
from wingman.perception import Observation
from wingman.runner import ActionRunner

MAX_PARSE_FAILURES = 3


@dataclass
class RunResult:
    success: bool
    summary: str
    steps: int
    log_path: str = ""


class Stop(Exception):
    pass


class Agent:
    def __init__(
        self,
        settings: Settings,
        observer,
        executor,
        control: Control,
        memory: Memory | None,
        confirm: Callable[[str, str], bool],
        ask: Callable[[str], str],
        updates: "queue.Queue[str] | None" = None,
        log: Callable[[str], None] = print,
        client_factory: Callable = make_client,
        model: str | None = None,
        host_pid: int | None = None,
    ):
        self.s = settings
        self.observer = observer
        self.executor = executor
        self.control = control
        self.memory = memory
        self.confirm = confirm
        self.ask = ask
        self.updates = updates if updates is not None else queue.Queue()
        self.log = log
        self._client_factory = client_factory
        self.client: ModelClient = client_factory(settings.profile(model))
        self.runner = ActionRunner(executor, confirm, settings.confirm, host_pid, log)

    @property
    def host_pid(self) -> int | None:
        return self.runner.host_pid

    @host_pid.setter
    def host_pid(self, pid: int | None) -> None:
        self.runner.host_pid = pid  # Wingman's own terminal: never click or type into it

    @property
    def model_name(self) -> str:
        return self.client.profile.name

    def switch_model(self, name: str) -> None:
        self.client = self._client_factory(self.s.profile(name))
        self.log(f"🔁 model -> {name} ({self.client.profile.provider}: {self.client.profile.model})")

    # ---------------------------------------------------------------- run

    def run(self, goal: str, max_steps: int | None = None) -> RunResult:
        max_steps = max_steps or self.s.max_steps
        self.control.reset()
        run_log = self.memory.start_run(goal, self.model_name) if self.memory else None
        history: list[str] = []
        user_updates: list[str] = []
        apps_seen: Counter[str] = Counter()
        parse_failures = 0
        result = RunResult(False, "stopped: step limit reached", 0)

        self.log(f"🛫 {goal}   [model: {self.model_name}]")
        try:
            for step in range(1, max_steps + 1):
                result.steps = step
                self._check_interrupts(user_updates)
                self._drain_updates(user_updates)

                vision = self.client.profile.vision
                obs = self.observer.observe(vision=vision)
                apps_seen[obs.app] += 1
                lessons = self.memory.lessons_for(list(apps_seen)) if (self.memory and self.s.learn) else []
                text = prompts.user_prompt(goal, obs, history[-self.s.history_steps:], lessons, user_updates,
                                           self.s.max_elements)
                started = time.monotonic()
                try:
                    action = self._decide(prompts.system_prompt(vision, self.client.profile.coord_scale), text,
                                          obs.image_jpeg)
                except ActionParseError as e:
                    parse_failures += 1
                    history.append(f"{step}. (your reply was invalid: {e})")
                    self.log(f"⚠️  invalid reply from model: {e}")
                    if parse_failures >= MAX_PARSE_FAILURES:
                        result.summary = f"stopped: model gave {parse_failures} invalid replies in a row"
                        break
                    continue
                parse_failures = 0
                think = time.monotonic() - started
                self.log(f"{step:>2}. 💭 {action.thought}  ({think:.1f}s)")
                self.log(f"    ▶ {action.describe()}")
                if run_log:
                    run_log.write({"event": "step", "step": step, "app": obs.app, "action": action.to_dict(),
                                   "think_s": round(think, 2), "elements": len(obs.elements)})

                # You may have taken over or hit Esc while the model was thinking.
                self._check_interrupts(user_updates)

                if action.kind == "done":
                    result = RunResult(action.success, action.summary or "", step)
                    break
                if action.kind == "ask_user":
                    answer = self.ask(f"❓ {action.question}\n> ")
                    history.append(f"{step}. asked the user: {action.question} -> answer: {answer!r}")
                    if answer.strip():
                        user_updates.append(answer.strip())
                    continue

                outcome = self._act(action, obs)
                history.append(f"{step}. [{obs.app}] {action.describe()} -> {outcome}")
                if _repeating(history):
                    history.append("   NOTE: you repeated the same action 3 times and the screen did not change "
                                   "the way you wanted. Try a different approach.")
                time.sleep(self.s.settle_seconds)
        except Stop as e:
            result.summary = str(e)
        except ModelError as e:
            result.summary = f"model error: {e}"
            self.log(f"❌ {e}")
        except KeyboardInterrupt:
            result.summary = "stopped: Ctrl+C"

        icon = "✅" if result.success else "🛑"
        self.log(f"{icon} {result.summary}  ({result.steps} steps)")
        if run_log:
            run_log.write({"event": "end", "success": result.success, "summary": result.summary,
                           "steps": result.steps, "updates": user_updates})
            result.log_path = str(run_log.path)
        if self.memory and self.s.learn and history:
            self._reflect(goal, result, history, apps_seen)
        return result

    # ---------------------------------------------------------------- pieces

    def _decide(self, system: str, text: str, image: bytes | None) -> Action:
        raw = self.client.complete(system, text, image)
        try:
            return parse_action(raw)
        except ActionParseError as e:
            retry = f"{text}\n\nYour previous reply was invalid ({e}). Reply again with exactly one valid JSON object."
            return parse_action(self.client.complete(system, retry, image))

    def _act(self, action: Action, obs: Observation) -> str:
        return self.runner.run(action, obs, self.client.profile.coord_scale)

    def _drain_updates(self, user_updates: list[str]) -> None:
        while True:
            try:
                u = self.updates.get_nowait()
            except queue.Empty:
                return
            self.log(f"🗣  {u}")
            user_updates.append(u)

    def _check_interrupts(self, user_updates: list[str]) -> None:
        if self.control.killed.is_set():
            raise Stop("stopped: you pressed Esc twice")
        if self.control.paused.is_set():
            self._pause(user_updates)

    def _pause(self, user_updates: list[str]) -> None:
        self.log("⏸  Paused: you took over.")
        while True:
            reply = self.ask("   Enter = resume · type a new instruction · /model NAME · /models · /stop\n> ").strip()
            if reply == "":
                break
            if reply in ("/stop", "/quit", "/q"):
                raise Stop("stopped by you")
            if reply == "/models":
                self.log("   " + ", ".join(sorted(self.s.models)) + f"   (current: {self.model_name})")
                continue
            if reply.startswith("/model"):
                name = reply.removeprefix("/model").strip()
                try:
                    self.switch_model(name)
                except KeyError as e:
                    self.log(f"   {e}")
                continue
            user_updates.append(reply)
            break
        self.control.reset()
        self.log("▶️  Resuming.")

    def _reflect(self, goal: str, result: RunResult, history: list[str], apps: Counter[str]) -> None:
        try:
            outcome = ("SUCCESS: " if result.success else "FAILED: ") + result.summary
            raw = self.client.complete(prompts.REFLECT_SYSTEM, prompts.reflect_prompt(goal, outcome, history), None)
            lessons = _extract_json(raw).get("lessons", [])
            if not isinstance(lessons, list):
                return
            app = next((a for a, _ in apps.most_common() if a), "*")
            added = self.memory.add_lessons(app, [str(l) for l in lessons[:3]], result.success)
            if added:
                self.log(f"📝 learned {added} lesson(s) for {app}")
        except Exception as e:  # noqa: BLE001 - learning is best-effort
            self.log(f"(skipped reflection: {e})")


def _repeating(history: list[str]) -> bool:
    recent = [h.split("] ", 1)[-1] for h in history[-3:] if not h.startswith("   ")]
    return len(recent) == 3 and len(set(recent)) == 1
