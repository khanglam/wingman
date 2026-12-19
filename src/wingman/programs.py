"""Process ownership, controller reports and task history."""

from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from wingman import lib
from wingman.metrics import Meter

SRC = Path(__file__).resolve().parent.parent


def kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, 9)
    except ProcessLookupError:
        pass


class Program:
    """A running program: its reports arrive on a queue; its run is recorded in the task's runs.jsonl."""

    def __init__(self, folder: Path, file: str, args: list[str], meter: Meter | None = None) -> None:
        self.meter = meter
        self.folder, self.file, self.args = folder, file, args
        script = (folder / file).resolve()
        if not script.is_relative_to(folder.resolve()) or script.suffix != ".py":
            raise ValueError("Choose a Python script inside this task")
        code = script.read_bytes()
        self.sha = hashlib.sha256(code).hexdigest()[:12]
        env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONUNBUFFERED": "1"}
        if meter is not None:
            env["WINGMAN_REPORT_USAGE"] = "1"
        self.key_lock = threading.Lock()
        self.key_dir = tempfile.TemporaryDirectory(prefix="wingman-keys-")
        env["WINGMAN_KEY_DIR"] = self.key_dir.name
        self.started = time.time()
        self.proc = subprocess.Popen([sys.executable, file, *args], cwd=folder, env=env, text=True, errors="replace", start_new_session=True,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.reports: list[dict] = []
        self.other: list[str] = []
        self.events: queue.Queue = queue.Queue()
        self.last_output = time.time()
        self.best_progress = None
        self.next_checkpoint = 0.0
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            self.last_output = time.time()
            try:
                rep = json.loads(line)
                if not isinstance(rep, dict):
                    raise ValueError("Expected a report object")
                if self.meter and isinstance(rep.get("wingman_usage"), dict):
                    self.meter.record(rep.get("model", "controller"), rep["wingman_usage"])
                    continue
                progress = rep.get("progress")
                if type(progress) is int or (type(progress) is float and math.isfinite(progress)):
                    if self.best_progress is None or progress > self.best_progress[0]:
                        self.best_progress = (progress, time.monotonic())
                self.reports.append(rep)
                self.events.put(rep)
            except ValueError:
                self.other = (self.other + [line.rstrip()])[-40:]
        self.proc.stdout.close()
        if self.proc.poll() is not None:
            self.release_keys()
        self.events.put(None)

    def release_keys(self):
        with self.key_lock:
            if self.key_dir is not None:
                lib.release_child_keys(Path(self.key_dir.name))
                self.key_dir.cleanup()
                self.key_dir = None

    def stop(self) -> None:
        kill_group(self.proc)
        self.proc.wait()
        self.release_keys()

    def record(self, *, reason=None) -> dict:
        self.release_keys()
        self.reader.join(timeout=0.1)
        rec = {"program": self.file, "sha": self.sha, "args": self.args, "started": round(self.started),
               "seconds": round(time.time() - self.started, 1), "exit": self.proc.poll(),
               "final": next((r for r in reversed(self.reports) if r.get("final")), None),
               "last_report": self.reports[-1] if self.reports else None}
        if reason:
            rec["reason"] = reason
        with (self.folder / "runs.jsonl").open("a") as f:
            f.write(json.dumps(rec) + "\n")
        commit(self.folder, f"run {self.file} {self.sha}")
        return rec


def commit(folder: Path, message: str) -> None:
    if not (folder / ".git").is_dir():
        return
    subprocess.run(["git", "add", "-A"], cwd=folder, capture_output=True)
    subprocess.run(["git", "commit", "-qm", message], cwd=folder, capture_output=True)


def records(path: Path):
    """Read complete log records even after a partial write or abrupt shutdown."""
    if not path.is_file():
        return
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row
