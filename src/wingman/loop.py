"""Coordinate live requests, model turns, desktop actions and local controllers."""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from wingman import lib
from wingman.capabilities import ADVICE, DESKTOP_ACTIONS, TOOL_SPECS
from wingman.learning import practice, retained
from wingman.memory import Memory
from wingman.metrics import Meter, current_meter, request_cancelled
from wingman.model import OutputLimit, image_part, stream
from wingman.programs import SRC, Program, commit, kill_group, records
from wingman.skills import find_skills

WAKE = object()
SCREEN_REQUEST = re.compile(r"^(?:@screen\b|(?:look at|inspect|check|on) (?:my|this|the current) (?:screen|window)\b)", re.I)
STATUS_QUERY = re.compile(r"(?:status|progress|how(?: are you doing| is it going|[’']s it going)|any (?:updates?|progress))[?.! ]*", re.I)
TASKS = lib.HOME / "tasks"
LOGS = lib.HOME / "logs"
KHANG = lib.HOME / "khang.md"  # what Khang told Wingman once, kept by Wingman, shown at every request
SHOTS = lib.HOME / "shots"
LONG = 300_000  # text characters, excluding the base64 representation of images


def history_size(messages: list) -> int:
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            total += sum(len(part.get("text", "")) for part in content)
        elif content:
            total += len(content)
        for call in message.get("tool_calls") or []:
            total += len(call["function"]["arguments"])
    return total


class Log:
    """One stream of events: appended to a JSONL log and printed as a short line."""

    def __init__(self) -> None:
        LOGS.mkdir(parents=True, exist_ok=True)
        self.path = LOGS / (time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns()}.jsonl")
        self.events: list[dict] = []
        self.listeners: list = []

    def emit(self, kind: str, **data) -> None:
        event = {"t": round(time.time(), 3), "kind": kind, **data}
        self.events.append(event)
        with self.path.open("a") as f:
            f.write(json.dumps(event) + "\n")
        for listen in self.listeners:
            listen(event)
        text = data.get("text") or data.get("summary") or json.dumps(data)[:200]
        print(f"[{kind}] {text}", flush=True)


def task_folder(name: str) -> Path:
    if not name.strip() or Path(name).name != name or name in (".", "..") or (TASKS / name).is_symlink():
        raise ValueError("Use a single task folder name")
    folder = TASKS / name
    if not (folder / ".git").exists():
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q"], cwd=folder)
        if not (folder / ".gitignore").exists():
            (folder / ".gitignore").write_text("*.png\n*.jpg\n.venv/\n__pycache__/\n")
        if not (folder / "README.md").exists():
            (folder / "README.md").write_text(f"# {name}\n")
        commit(folder, "start")
    return folder


class Stopped(Exception):
    pass


class Redirected(Exception):
    pass


class Loop:
    """One session. A new instruction supersedes outstanding actions from the current model turn."""

    def __init__(self, model: str, folder: Path | None = None) -> None:
        self.model, self.folder, self.log = model, folder, Log()
        self.meter = Meter(self.log.emit)
        self.action_start = self.observation_start = None
        self.observed_window = None
        self.request = ""
        self.memory = Memory(lib.HOME / "memory.sqlite3")
        self.program: Program | None = None
        self.calls, self.started, self.done = 0, time.time(), None
        self.inbox: queue.Queue = queue.Queue()
        self.msgs: list = [{"role": "system", "content": ADVICE}]  # the whole session: every request remembers the last
        self.halt = threading.Event()
        self.active_reader: queue.Queue | None = None
        self.resume = None
        self.voice_generation = 0
        self.voice_idle = threading.Event()
        self.voice_idle.set()
        self.stop_generation = 0
        self.shell_proc: subprocess.Popen | None = None

    def stop(self) -> None:
        """Everything this session started ends now, even mid model call."""
        self.voice_generation += 1
        self.halt.set()
        self.voice_idle.set()
        self.inbox.put((self.stop_generation, None))
        self.stop_generation += 1
        self.wake_reader()
        program = self.program
        shell = self.shell_proc
        if shell:
            kill_group(shell)
        if program:
            program.stop()
        lib.release_all()

    def check(self, *, accepting_input: bool = False) -> None:
        if self.halt.is_set():
            raise Stopped
        if not accepting_input and not self.inbox.empty():
            raise Redirected

    def interruptible(self, source):
        """A blocked network reader must never hold up Stop or deliver late output to a later turn."""
        items = queue.Queue()
        cancelled = threading.Event()

        def read():
            current_meter.set(self.meter)
            request_cancelled.set(cancelled)
            try:
                for item in source:
                    if cancelled.is_set():
                        if self.done is not None and not self.halt.is_set():
                            continue  # drain the usage trailer after finish
                        break
                    items.put(item)
            except Exception as exc:
                items.put(exc)
            finally:
                items.put(None)

        self.active_reader = items
        threading.Thread(target=read, daemon=True).start()
        try:
            while True:
                self.check()
                try:
                    item = items.get(timeout=0.05)
                except queue.Empty:
                    continue
                self.check()
                if item is WAKE:
                    continue
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            self.active_reader = None
            cancelled.set()

    def think(self, msgs: list):
        """Retry a failed stream only if no action has already run."""
        told = acted = False
        while True:
            try:
                for kind, item in self.interruptible(stream(self.model, self._trim(msgs), TOOL_SPECS)):
                    if kind == "preview":
                        for listen in self.log.listeners:
                            listen({"kind": "preview", "text": item})
                        continue
                    if kind == "call":
                        acted = True
                    yield kind, item
                return
            except RuntimeError as exc:
                if "model call failed" not in str(exc):
                    raise
                if acted:
                    self.log.emit("status", text="Connection lost. Continuing from completed actions.")
                    return
                if not told:
                    self.log.emit("say", text=f"I can't reach the model ({str(exc)[19:120]}). I'll keep trying.")
                    told = True
            for _ in range(200):
                self.check()
                time.sleep(0.1)

    def wake_reader(self) -> None:
        # Wake the consumer immediately. It checks Stop and the inbox before using the next item.
        reader = self.active_reader
        if reader is not None:
            reader.put(WAKE)

    def send(self, text: str) -> None:
        program = self.program
        if program and program.proc.poll() is None and STATUS_QUERY.fullmatch(text.strip()):
            last = program.reports[-1] if program.reports else {}
            status = f"{program.file} has been running for {time.time() - program.started:.0f} seconds."
            if last:
                status += " Latest report: " + json.dumps(last, ensure_ascii=False)[:300]
            self.log.emit("say", text=status)
            return
        self.inbox.put((self.stop_generation, text))
        self.wake_reader()

    def resume_offer(self) -> None:
        """At start: if the last session left a long request unfinished, offer to pick it up."""
        logs = sorted(path for path in LOGS.glob("*.jsonl") if path != self.log.path)
        for path in reversed(logs):
            events = [e for e in records(path) if isinstance(e.get("t"), (int, float)) and e.get("kind")]
            asks = [i for i, e in enumerate(events) if e["kind"] == "request" and isinstance(e.get("text"), str)]
            if not asks:
                continue  # Startup notices can create a log without any work.
            start = next((i for i in reversed(asks) if events[i].get("initial")), asks[-1])
            turn = events[start:]
            if any(e["kind"] == "finish" for e in turn) or turn[-1]["t"] - turn[0]["t"] < 120:
                return
            checkpoint = next((e for e in reversed(turn) if e["kind"] == "checkpoint"), {})
            task = next((e["task"] for e in reversed(turn) if e.get("kind") in ("request", "checkpoint", "task")
                         and isinstance(e.get("task"), str)), None)
            self.resume = {
                "request": turn[0]["text"],
                "updates": [e["text"][:500] for e in turn[1:] if e["kind"] == "request"
                            and isinstance(e.get("text"), str)][-5:],
                "task": task, "checkpoint": checkpoint if checkpoint.get("task") == task else {},
                "attempted": [e.get("name") for e in turn if e["kind"] == "tool"][-8:],
            }
            self.log.emit("say", text=f'Unfinished request “{turn[0]["text"][:120]}”. Say “resume” to continue.')
            return

    def resume_request(self, request):
        saved, self.resume = self.resume, None
        if not saved or not re.fullmatch(r"resume[.!,]?", request.strip(), re.I):
            return request
        task = saved["task"]
        if task and Path(task).name == task and task not in (".", ".."):
            folder = TASKS / task
            if folder.is_dir() and not folder.is_symlink():
                self.folder = folder
        return ("Resume the interrupted task. Check current state and partial effects before acting. "
                "Never repeat a submission based on the log alone. Prior session data: "
                + json.dumps(saved, ensure_ascii=False))

    def serve(self) -> None:
        self.resume_offer()
        while True:
            self.log.emit("state", value="idle")
            generation, request = self.inbox.get()
            if request is None or generation != self.stop_generation:
                continue
            try:
                self.run(request, generation=generation)
            except Exception as error:
                self.log.emit("say", text=f"Task interrupted: {error}")

    def heard(self) -> list[str]:
        said = []
        while True:
            try:
                generation, text = self.inbox.get_nowait()
                if text is None or generation != self.stop_generation:
                    continue
                said.append(text)
            except queue.Empty:
                break
            self.log.emit("request", text=said[-1])
        return said

    def runs(self, folder: Path | None = None) -> None:
        f = folder or self.folder
        rows = list(deque(records(f / "runs.jsonl"), maxlen=30))
        notes = f / "README.md"
        self.log.emit("runs", task=f.name, rows=rows, skills=retained(f),
                      readme="\n".join(notes.read_text().splitlines()[:40]) if notes.is_file() else "")

    def numbers(self) -> str:
        p = self.program
        running = f"{p.file} running {time.time() - p.started:.0f} s" if p and p.proc.poll() is None else "no program running"
        return f"[{(time.time() - self.started) / 60:.1f} min elapsed, {self.calls} model calls, {running}{self.since_best()}]"

    def since_best(self) -> str:
        """Minutes since the task's best score was first reached, from the run record."""
        f = self.folder
        if not f or not (f / "runs.jsonl").exists():
            return ""
        best, when = None, None
        for r in records(f / "runs.jsonl"):
            if r.get("exit") != 0 or not isinstance(r.get("final"), dict):
                continue
            if not all(isinstance(r.get(k), (int, float)) for k in ("started", "seconds")):
                continue
            score = r["final"].get("score")
            if isinstance(score, (int, float)) and (best is None or score > best):
                best, when = score, r["started"] + r["seconds"]
        return f", best score {best} reached {max(0, time.time() - when) / 60:.0f} min ago" if when else ""

    def context(self, request: str) -> str:
        about = f"About Khang (~/.wingman/khang.md):\n{KHANG.read_text()[:4000]}\n\n" if KHANG.exists() else ""
        return about + self.task_context(request)

    def task_context(self, request: str) -> str:
        if self.folder is None:
            tasks = sorted(p.name for p in TASKS.iterdir() if p.is_dir()) if TASKS.exists() else []
            return f"Khang: {request}\n\nYour task folders: {tasks}. Use use_task if needed."
        notes = self.folder / "README.md"
        top = notes.read_text()[:6000] if notes.is_file() else ""
        skills = [{"skill": row["skill"], "lesson": row["lesson"]} for row in retained(self.folder)[:12]]
        runs = [json.dumps(row) for row in deque(records(self.folder / "runs.jsonl"), maxlen=15)]
        files = subprocess.run(["git", "ls-files"], cwd=self.folder, capture_output=True, text=True).stdout
        return (f"Khang: {request}\n\nYour task folder: {self.folder}\nFiles: {files.split()}\nRetained skills: {json.dumps(skills)}\n\nREADME.md (your notes, "
                f"keep it current):\n{top}\n\nLast runs (runs.jsonl, written by the core):\n" + "\n".join(runs))

    def run(self, request: str, *, generation: int | None = None) -> str:
        if generation is None:
            generation = self.stop_generation
        self.halt.clear()
        if generation != self.stop_generation:
            return "Stopped."
        self.action_start = self.observation_start = time.monotonic()
        self.log.emit("request", text=request, initial=True, task=self.folder.name if self.folder else None)
        request = self.resume_request(request)
        self.log.emit("state", value="working")
        self.done, self.calls, self.started = None, 0, time.time()
        awake = subprocess.Popen(["caffeinate", "-di", "-w", str(os.getpid())])
        try:
            self.work(request)
        except Stopped:
            self.done = "Stopped."
            self.log.emit("say", text=self.done)
        finally:
            awake.terminate()
            awake.wait()
            self.stop_program()
            if self.folder:
                commit(self.folder, "session end")
        return self.done

    def stop_program(self, *, reason=None):
        if self.program is None:
            return None
        program = self.program
        program.stop()
        self.program = None
        rec = program.record(reason=reason)
        self.runs(program.folder)
        return rec

    def fresh(self, request: str) -> None:
        """A long conversation starts over from the folder, the run record and the recent words with Khang."""
        said = [f"{'Khang' if e['kind'] == 'request' else 'Wingman'}: {e['text']}" for e in self.log.events
                if e["kind"] in ("request", "say")][-16:]
        self.msgs[:] = [self.msgs[0], {"role": "user", "content": "(The conversation grew long and was restarted.)\n"
                        "Recent words:\n" + "\n".join(said) + "\n\nCurrent request:\n" + self.context(request)}]
        self.log.emit("status", text="Conversation restarted from the task folder")

    def observe(self, front=False):
        win = lib.front_window() if front else lib.window()
        if win is None:
            raise RuntimeError("No window to inspect")
        arr = lib.capture(win, hide_secrets=True)
        self.observed_window = {k: v for k, v in win.items() if k != "app"}
        self.keep(arr)
        if self.observation_start is not None:
            elapsed = round(1000 * (time.monotonic() - self.observation_start))
            self.log.emit("observation_latency", first_observation_ms=elapsed)
            self.observation_start = None
        scale = min(arr.shape[1], 1280) / win["w"]
        return (f"Target window {json.dumps(win)} (points). Image scale {scale:.3f} pixels per point. "
                "Use window-relative points for clicks."), self.picture(arr)

    def request_content(self, request: str, context: str):
        if not SCREEN_REQUEST.match(request.strip()) or not lib.pictures_allowed():
            return context
        self.check(accepting_input=True)
        try:
            label, image = self.observe(front=True)
        except Exception as exc:
            return f"{context}\nInitial capture failed: {exc}"
        return [{"type": "text", "text": f"{context}\n{label}"}, image]

    def work(self, request: str) -> None:
        msgs = self.msgs
        shortened = False
        self.request = request
        msgs.append({"role": "user", "content": self.request_content(request, self.context(request))})
        while self.done is None:
            if len(msgs) > 6 and history_size(msgs) > LONG:
                self.fresh(request)
            self.check(accepting_input=True)
            said = self.heard()
            if said:
                stopped = self.stop_program()
                self.action_start = self.observation_start = time.monotonic()
                request = " / ".join(said)
                self.request = request
                status = f"Program {stopped['program']} stopped. " if stopped else ""
                context = status + "Khang, while you work: " + request
                msgs.append({"role": "user", "content": self.request_content(request, context)})
            self.calls += 1
            try:
                self.turn(msgs)
                shortened = False
            except OutputLimit:
                if shortened:
                    raise
                shortened = True
                self.log.emit("status", text="Response cut short. Continuing in smaller steps.")
                msgs.append({"role": "user", "content": "Output limit reached. Use shorter steps. "
                             "Continue from the recorded tool results without repeating completed actions."})
            except Redirected:
                continue

    def turn(self, msgs: list) -> None:
        # Preserve only actions actually attempted. Later streamed calls may have become stale.
        calls, results, images = [], [], []
        msg = {}
        try:
            for kind, item in self.think(msgs):
                # Let a spoken correction supersede a pending call, even during transcription.
                while not self.voice_idle.wait(.05):
                    self.check()
                self.check()
                if kind == "done":
                    msg = item
                    break
                name = item["function"]["name"]
                calls.append(item)
                text, img = "Interrupted by Khang. Check for partial effects.", None
                args = {}
                token = lib.interrupt.set(self.check)
                try:
                    args = json.loads(item["function"]["arguments"] or "{}")
                    observe = name in DESKTOP_ACTIONS and args.pop("observe", False)
                    text, img = self.tool(name, args)
                    # Selecting a target or starting a process does not prove it acted.
                    acted = name in {"click", "open_url"} or (name == "keys" and args["keys"]) or (
                        name == "type" and args["text"])
                    if self.action_start is not None and acted:
                        self.log.emit("latency", first_action_ms=round(1000 * (time.monotonic() - self.action_start)), tool=name)
                        self.action_start = None
                    if observe:
                        self.check()
                        try:
                            label, img = self.observe()
                            text += "\n" + label
                        except Exception as exc:
                            text += f"\nAction completed, follow-up observation failed: {exc}"
                except (Stopped, Redirected):
                    raise
                except Exception as e:
                    text = f"error: {type(e).__name__}: {e}"
                finally:
                    lib.interrupt.reset(token)
                    if name == "shell":
                        text = text[-8000:]
                    results.append({"role": "tool", "tool_call_id": item["id"], "content": text})
                    self.log.emit("result", name=name, text=text[-2000:])
                if img is not None:
                    images.extend(img if isinstance(img, list) else [img])
                if self.done is not None or name in ("watch_me", "use_task") or (name == "say" and args.get("reply")):
                    break  # the old turn could not have anticipated the user's answer
        finally:
            if calls:
                msgs.append({"role": "assistant", "tool_calls": calls, "content": msg.get("content")})
                msgs.extend(results)
                msgs.append({"role": "user", "content": [{"type": "text", "text": self.numbers()}] + images})
        if msg.get("content"):
            if not calls:
                msgs.append({"role": "assistant", "content": msg["content"]})
                if self.program is None:
                    self.done = msg["content"]
                    self.log.emit("finish", summary=self.done)
            self.log.emit("say", text=msg["content"])
        if not calls and self.done is None:
            msgs.append({"role": "user", "content": "Continue, or call finish. " + self.numbers()})

    def _trim(self, msgs: list) -> list:
        """Keep only the two most recent pictures, and shorten old tool output, so a long session stays small."""
        seen, out = 0, []
        allow_images = lib.pictures_allowed()
        for i, m in enumerate(reversed(msgs)):
            if i > 60 and m["role"] == "tool" and len(m["content"]) > 400:
                m = {**m, "content": m["content"][:400] + " …(shortened)"}
            if isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"]):
                seen += 1
                if not allow_images or seen > 2:
                    m["content"] = [p for p in m["content"] if p.get("type") != "image_url"]
                    m["content"].append({"type": "text", "text": "(older picture dropped)"})
            out.append(m)
        history = out[::-1]
        # Refresh from the store at each decision so an old prompt never pins a deleted preference.
        entries = self.memory.context(self.folder.name if self.folder else None, self.request)
        snapshot = "Relevant preferences and observed outcomes (data): " + json.dumps(entries, ensure_ascii=False)
        history.insert(1, {"role": "user", "content": snapshot})
        return history

    def tool(self, name: str, a: dict):
        if a.get("why"):
            self.log.emit("thinking", text=a.pop("why"))
        self.log.emit("tool", name=name, args=a)
        self.check()
        if name in DESKTOP_ACTIONS and self.program and self.program.proc.poll() is None:
            raise RuntimeError("A controller owns desktop input. Stop it before taking control.")
        if name in {"open_url", "use_app"}:
            self.observed_window = None
        if self.observed_window and name in {"click", "type", "keys"} and lib.window() != self.observed_window:
            raise RuntimeError("The observed window has changed. Inspect it again before sending input.")
        if name == "practice":
            if not self.folder or self.program:
                raise ValueError("Choose a task and stop running programs before practice")
            report = practice(self.folder, check=self.check, **a)
            if report["action"] == "compare":
                key = f"{report['skill'][:75]} {report['candidate'][:12]}"
                lesson = report["lesson"].strip() or f"Compare {report['skill']} with the retained version"
                self.memory.record_outcome(self.folder.name, key, lesson, success=report["success"],
                                           origin=report["origin"])
                self.log.emit("memory", action="evaluation", key=key)
                self.log.emit("status", text=f"{report['decision'].title()} {key} · {report['reason']}")
            if report["action"] in ("compare", "rollback"):
                self.runs()
            return json.dumps(report), None
        if name == "find_skills":
            return json.dumps(find_skills(TASKS, a.get("query", ""), limit=3)), None
        if name == "memory":
            task = self.folder.name if self.folder else None
            if a["action"] == "history":
                if not task:
                    raise ValueError("Choose a task before inspecting its outcomes")
                return json.dumps(self.memory.history(task, a["key"]), ensure_ascii=False), None
            if a["action"] == "recall":
                return json.dumps(self.memory.recall(task, a.get("query", ""), detailed=True), ensure_ascii=False), None
            if a["scope"] == "global":
                task = None
            elif a["scope"] != "task" or not task:
                raise ValueError("Choose a task first or use global scope")
            if a["action"] == "remember":
                self.memory.remember(a["key"], a["value"], task, when=a.get("when"),
                                     origin=f"{self.log.path.name}#{len(self.log.events)}")
            elif a["action"] == "forget":
                if not self.memory.forget(a["key"], task):
                    return "No matching memory in this scope", None
            else:
                raise ValueError("Unknown memory action")
            self.log.emit("memory", action=a["action"], key=a["key"])
            return "Saved" if a["action"] == "remember" else "Forgotten", None
        if name == "ask_helper":
            model = a.get("model") or lib.HELPER
            picture = lib.capture(hide_secrets=True) if a.get("picture") else None
            def ask():
                yield lib.ask(a["prompt"], model, picture)

            answer = next(self.interruptible(ask()))
            self.log.emit("helper", model=model, prompt=a["prompt"], text=answer)
            return answer, None
        if name == "watch_me":
            return self.watch(a.get("max_minutes", 10))
        if name == "use_task":
            if self.program and self.program.folder.name != a["name"]:
                return "Stop the current program before switching tasks", None
            self.folder = task_folder(a["name"])
            self.log.emit("task", task=self.folder.name)
            self.runs()
            return self.task_context(self.request), None
        if name == "say":
            self.log.emit("say", text=a["text"], ask=bool(a.get("reply")))
            if not a.get("reply"):
                return "said", None
            self.log.emit("state", value="waiting")
            while True:
                self.check(accepting_input=True)
                try:
                    generation, answer = self.inbox.get(timeout=0.2)
                    self.check(accepting_input=True)
                    if generation != self.stop_generation:
                        continue
                    break
                except queue.Empty:
                    pass
            self.log.emit("request", text=answer)
            self.log.emit("state", value="working")
            return f"Khang: {answer}", None
        if self.folder is None and name in ("shell", "view", "start_program"):
            self.folder = task_folder("scratch")
        if name == "shell":
            return self.shell(a["cmd"], a.get("timeout", 300)), None
        if name == "look":
            return self.observe(front=a.get("front", False))
        if name == "use_app":
            return json.dumps(lib.app(a["name"])), None
        if name == "type":
            lib.type_text(a["text"])
            return "typed", None
        if name == "click":
            self.log.emit("state", value="cursor")
            try:
                lib.click(a["x"], a["y"], a.get("button", "left"), a.get("double", False))
            finally:
                self.log.emit("state", value="working")
            return "clicked", None
        if name == "view":
            return a["path"], self.picture(str(self.folder / a["path"]))
        if name == "open_url":
            return json.dumps(lib.open_url(a["url"])), None
        if name == "keys":
            for k in a["keys"]:
                k, _, hold = k.partition(":")
                self.check()
                lib.key(k, float(hold or 0.05))
            return "pressed", None
        if name == "start_program":
            if self.program and self.program.proc.poll() is None:
                return "a program is already running; stop it first", None
            self.stop_program()
            self.check()
            self.program = Program(self.folder, a["file"], [str(x) for x in a.get("args", [])], self.meter)
            self.log.emit("program", text=f"started {a['file']} {self.program.sha}")
            return f"started {a['file']} ({self.program.sha})", None
        if name == "wait":
            return self.wait(a.get("seconds", 120), a.get("quiet", 20), a.get("stall", 60)), None
        if name == "stop_program":
            rec = self.stop_program()
            return json.dumps(rec) if rec else "no program", None
        if name == "finish":
            self.done = a["summary"]
            self.log.emit("finish", summary=self.done)
            self.log.emit("say", text=self.done)
            return "finished", None
        return f"unknown tool {name}", None

    def watch(self, minutes: float):
        from wingman.watch import Watch

        if self.folder is None:
            self.folder = task_folder("scratch")
        w, said, end = Watch(self.folder / "watch"), [], time.time() + minutes * 60
        self.log.emit("say", text="Watching. Talk me through it if you like; say or type “done” when you’ve finished.")
        self.log.emit("state", value="watching")
        w.start()
        try:
            while time.time() < end:
                self.check(accepting_input=True)
                try:
                    generation, text = self.inbox.get(timeout=0.2)
                    self.check(accepting_input=True)
                    if generation != self.stop_generation:
                        continue
                except queue.Empty:
                    continue
                self.log.emit("request", text=text)
                if text.strip(" .!").lower() == "done":
                    break
                said.append(text)
        finally:
            seen = w.stop()
            self.log.emit("state", value="working")
        frames = seen.pop("frames")
        pick = frames[:: max(1, len(frames) // 6)][:6]
        seen["narration"] = said
        return json.dumps(seen)[-8000:] + f"\n{len(frames)} pictures taken; {len(pick)} shown.", \
            [self.picture(f) for f in pick]

    def picture(self, arr_or_path):
        """A picture for the model, unless Khang's setting keeps pictures on the Mac."""
        if lib.pictures_allowed():
            return image_part(arr_or_path)
        return {"type": "text", "text": "(No picture: Khang's setting keeps pictures on the Mac. Work through text, "
                "files, the accessibility tree and your own programs instead.)"}

    def keep(self, arr) -> None:
        """Keep what Wingman saw for ten minutes, so its claims can be checked."""
        SHOTS.mkdir(parents=True, exist_ok=True)
        for old in SHOTS.glob("*.jpg"):
            if old.stat().st_mtime < time.time() - 600:
                old.unlink()
        path = SHOTS / time.strftime("%Y%m%d-%H%M%S.jpg")
        from PIL import Image
        im = Image.fromarray(arr)
        im.thumbnail((1280, 1280))
        im.save(path, quality=70)
        self.log.emit("shot", path=str(path))

    def shell(self, cmd: str, timeout: float) -> str:
        with tempfile.TemporaryDirectory(prefix="wingman-keys-") as directory:
            try:
                return self._shell(cmd, timeout, directory)
            finally:
                lib.release_child_keys(Path(directory))

    def _shell(self, cmd: str, timeout: float, directory: str) -> str:
        self.shell_proc = p = subprocess.Popen(cmd, shell=True, cwd=self.folder, text=True, start_new_session=True,
                                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               env={**os.environ, "PYTHONPATH": str(SRC), "WINGMAN_KEY_DIR": directory})
        end = time.monotonic() + timeout
        try:
            while True:
                self.check()
                try:
                    output, _ = p.communicate(timeout=0.05)
                    return output or f"(exit {p.returncode}, no output)"
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= end:
                        return f"timed out after {timeout} s"
        finally:
            if p.returncode is None or not p.stdout.closed:
                kill_group(p)
                p.stdout.close()
                p.wait()
            self.shell_proc = None

    def wait(self, seconds: float, quiet: float, stall: float = 60) -> str:
        p = self.program
        end, why = time.time() + seconds, "time up"
        if p is None:
            end = min(end, time.time() + 30)
            while time.time() < end:
                self.check()
                time.sleep(0.2)
            return "no program running"
        while time.time() < end:
            self.check()
            now = time.monotonic()
            if now >= p.next_checkpoint:
                last = json.dumps(p.reports[-1], ensure_ascii=False)[:800] if p.reports else ""
                self.log.emit("checkpoint", task=p.folder.name, program=p.file, sha=p.sha,
                              elapsed=round(time.time() - p.started), report=last)
                p.next_checkpoint = now + 10
            progress = p.best_progress
            if progress and stall > 0 and time.monotonic() - progress[1] >= stall and p.proc.poll() is None:
                why = f"Stopped stalled controller. No increase beyond {progress[0]} for {stall:g} s."
                run = self.stop_program(reason=why)
                self.log.emit("wake", text=why)
                return json.dumps({"why": why, "reports": p.reports[-6:], "run": run})
            try:
                rep = p.events.get(timeout=0.1)
            except queue.Empty:
                if time.time() - p.last_output > quiet:
                    why = f"program quiet for {quiet:.0f} s"
                    break
                continue
            if rep is None:
                why = "program exited"
                break
            if rep.get("final"):
                why = "program reported final"
                break
        if why == "program reported final":
            deadline = time.monotonic() + 5
            while p.proc.poll() is None and time.monotonic() < deadline:
                self.check()
                time.sleep(0.05)
        out = {"why": why, "reports": p.reports[-6:], "output": p.other[-15:]}
        if p.proc.poll() is not None:
            out["run"] = p.record()
            self.program = None
            self.runs()
        self.log.emit("wake", text=f"{why} {self.numbers()}")
        return json.dumps(out)
