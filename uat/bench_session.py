"""Offline session benchmark. Run with uv run python uat/bench_session.py."""
import contextlib
import io
import json
import statistics
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from wingman import lib, loop


def action(name, **args):
    return "call", {"id": name, "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)}}


def trial(mode):
    blocked = threading.Event()
    ready = threading.Event()
    session = loop.Loop("offline")

    def stream(model, messages, tools):
        if session.calls == 1:
            ready.set()
            if not blocked.wait(2):
                yield action("finish", summary="stale")
        else:
            yield action("finish", summary="redirected")

    with patch.object(loop, "stream", stream):
        worker = threading.Thread(target=session.run, args=("initial",), daemon=True)
        worker.start()
        try:
            if not ready.wait(2):
                raise RuntimeError("model reader did not start")
            time.sleep(0.005)
            start = time.monotonic()
            if mode == "stop":
                session.stop()
            else:
                session.send("change direction")
            worker.join(2)
            elapsed = 1000 * (time.monotonic() - start)
            expected = "Stopped." if mode == "stop" else "redirected"
            if worker.is_alive() or session.done != expected:
                raise RuntimeError(f"{mode} failed: {session.done}")
            return elapsed
        finally:
            blocked.set()


def main():
    with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
        root = Path(folder)
        stack.enter_context(patch.object(lib, "HOME", root))
        stack.enter_context(patch.object(lib, "release_all"))
        stack.enter_context(patch.multiple(loop, LOGS=root / "logs", TASKS=root / "tasks", KHANG=root / "notes"))
        for mode in ("stop", "redirect"):
            with contextlib.redirect_stdout(io.StringIO()):
                samples = [trial(mode) for _ in range(20)]
            print(f"{mode}: 20 trials, median {statistics.median(samples):.1f} ms, max {max(samples):.1f} ms")


if __name__ == "__main__":
    main()
