"""Evaluate Wingman on a local rendered game. Only the grader replays the rules.

uv run --with playwright python uat/bench_tidewatch.py /tmp/tide-17 17
Use --replay /tmp/tide-17/keys.json for model-free replay, or --learn-from
/tmp/tide-17 for task memory from a prior run. Live mode sends the synthetic
game screenshots to OpenRouter. No real desktop input or captures.
"""

import argparse
import io
import json
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

from wingman import lib, loop

if __package__:
    from .compare_tidewatch import grade
else:
    from compare_tidewatch import grade

GAME = Path(__file__).parent.resolve() / "tidewatch"
KEYS = {
    "U": "ArrowUp",
    "D": "ArrowDown",
    "L": "ArrowLeft",
    "R": "ArrowRight",
    "1": "1",
    "2": "2",
    "E": "e",
    "A": "a",
    "Q": "q",
    "B": "b",
    "V": "v",
    "F": "r",
    "G": "u",
    ".": " ",
}
ACTION = {
    "type": "function",
    "function": {
        "name": "move",
        "description": "Send one sequence to the game and return a screenshot.",
        "parameters": {
            "type": "object",
            "properties": {
                "why": {"type": "string"},
                "sequence": {
                    "type": "string",
                    "description": "0 to 24 symbols. U D L R move. 1/2 accept job. E interact. A attack. Q heal. B buy. F repair. V sell. G upgrade. Dot waits. Empty to inspect.",
                },
            },
            "required": ["why", "sequence"],
        },
    },
}
REQUEST = """Play Tidewatch using only move and finish. Deliver one fish contract as efficiently as possible without dying.
Begin with 1 at the board. Read the map from the rendered image, a 15 by 11 tile grid indexed from (0,0) at top left.
You are outlined in yellow. Move using U D L R. Stairs and open bridges are passable. Trees, rocks, water,
flooded bridges and enemies block movement. Adjacent enemies can be attacked with A. Gather with E on a resource;
it replenishes after 3 turns. A dot waits one turn. Deliver two fish with E on the board. Check the result on screen.
Batch actions where possible. In the finish summary give one short reusable navigation lesson for another island."""


def perform(page, options, root):
    page.goto((GAME / "index.html").as_uri() + f"?seed={options.seed}")
    page.wait_for_function(
        "document.querySelector('#clock').textContent.includes('Turn')", timeout=5000
    )
    turns, batches = [], []
    started = time.monotonic()

    def press(key):
        if key not in KEYS.values() or len(turns) >= 120:
            raise ValueError("Invalid key or turn limit reached")
        page.keyboard.press("Space" if key == " " else key)
        turns.append(key)

    def image():
        return np.asarray(Image.open(io.BytesIO(page.screenshot())).convert("RGB"))

    lesson = None
    memory_checks = []

    class Session(loop.Loop):
        def _trim(self, msgs):
            history = super()._trim(msgs)
            entries = json.loads(history[1]["content"].split("(data): ", 1)[1])
            values = [entry["value"] for entry in entries if entry["key"] == "tidewatch fish route"]
            if values != ([lesson] if lesson else []):
                raise ValueError("Unexpected lesson in outgoing model context")
            memory_checks.append(bool(values))
            return history


        def think(self, msgs):
            if self.calls > 15 or len(turns) >= 120:
                raise RuntimeError("Trial budget reached")
            yield from super().think(msgs)

        def tool(self, name, args):
            if name == "finish":
                return super().tool(name, args)
            if name != "move":
                raise ValueError("Game only")
            sequence = args["sequence"].replace(" ", "").upper()
            if len(sequence) > 24 or not all(key in KEYS for key in sequence):
                raise ValueError("Check command grammar")
            self.log.emit("thinking", text=args["why"])
            batches.append(sequence)
            for key in sequence:
                self.check()
                press(KEYS[key])
            return "New screen", self.picture(image())

    folder = root / "tasks" / "tidewatch"
    folder.mkdir(parents=True)
    session = Session(options.model, folder)
    if options.learn_from:
        old = json.loads((options.learn_from / "keys.json").read_text())
        evidence = grade(old)
        if old["seed"] == options.seed:
            raise ValueError("Transfer requires a new seed")
        if "fish" not in evidence["items"] or evidence["deaths"]:
            raise ValueError("Prior attempt did not complete safely")
        lesson = (options.learn_from / "lesson.txt").read_text().strip()[:500]
        session.memory.record_outcome(
            folder.name,
            "Tidewatch fish route",
            lesson,
            success=True,
            origin="seed-" + str(old["seed"]),
        )
    timer = threading.Timer(120, session.halt.set)
    timer.start()
    result = {}
    try:
        if options.replay:
            for key in json.loads(options.replay.read_text())["keys"]:
                press(key)
        else:
            request = REQUEST
            if options.contract == "ore":
                request = REQUEST.replace("fish", "ore").replace("Begin with 1", "Begin with 2")
            session.run(request)
    finally:
        timer.cancel()
        elapsed = time.monotonic() - started
        page.screenshot(path=str(options.out / "end.png"))
        record = dict(version=1, seed=options.seed, keys=turns)
        (options.out / "keys.json").write_text(json.dumps(record))
        result = grade(record)
        result.update(
            seconds=round(elapsed, 3), usage=session.meter.snapshot(timeout=3), batches=batches,
            contract=options.contract, memory_checks=memory_checks, model=options.model, source_seed=old["seed"] if lesson else None,
        )
        (options.out / "result.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)
    if options.contract not in result["items"] or result["deaths"]:
        raise SystemExit(1)
    if session.done and session.done != "Stopped.":
        (options.out / "lesson.txt").write_text(session.done)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("seed", type=int)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--replay", type=Path)
    modes.add_argument("--learn-from", type=Path)
    parser.add_argument("--contract", choices=["fish", "ore"], default="fish")
    parser.add_argument("--model", default="openai/gpt-6.2-sol")
    options = parser.parse_args()
    options.out.mkdir()
    tools = [ACTION] + [t for t in loop.TOOL_SPECS if t["function"]["name"] == "finish"]
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as driver:
        root = Path(tmp)
        browser = driver.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1100, "height": 760}, offline=True)
        with (
            patch.multiple(lib, HOME=root, SETTINGS=root / "settings.json"),
            patch.multiple(
                loop,
                LOGS=root / "logs",
                KHANG=root / "profile",
                TASKS=root / "tasks",
                SHOTS=root / "shots",
                TOOL_SPECS=tools,
            ),
        ):
            perform(page, options, root)
        browser.close()
