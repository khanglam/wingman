"""Live planner quest trial on an isolated local game.

uv run --with playwright python uat/bench_quest.py /tmp/new-directory 111
Add --replay /tmp/new-directory/route.json to transfer a verified route to a new seed.
Only rendered pixels and the request go to the planner. Handwritten movement
and combat primitives send browser keys. Only the grader sees game reports.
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

ROOT = Path(__file__).resolve().parent / "wickvale"
PROMPT = """Complete Wickvale's first quest, including accepting it and handing it in. Use game actions only.
Start with Enter. E talks to a nearby character or enters a portal. 1 and 2 select dialogue choices.
The screen is 960 by 540. Move to a horizontal position using walk followed by the x coordinate,
e.g. walk 200. You have a local fight action for ground beetles. Batch related actions and check
the screenshot you receive. Inspect the quest tracker before finishing. Do not pursue a second quest."""
ACTION = {
    "type": "function",
    "function": {
        "name": "play",
        "description": "Send up to 8 commands and see the resulting game screen.",
        "parameters": {
            "type": "object",
            "properties": {
                "why": {"type": "string"},
                "commands": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Each command is Enter, e, 1, 2, walk X, fight, or look.",
                },
            },
            "required": ["why", "commands"],
        },
    },
}


def color(pixels, rgb):
    return np.all(pixels == rgb, axis=-1)


def hero(frame):
    xs = np.where(color(frame[420:440], (232, 145, 58)))[1]
    return np.median(xs) if len(xs) else None


class Controller:
    def __init__(self, page):
        self.page = page
        self.keys = page.keyboard
        self.commands = []
        self.frames = 0

    def grab(self):
        self.frames += 1
        return np.asarray(Image.open(io.BytesIO(self.page.screenshot())).convert("RGB"))

    def walk(self, target):
        if not 0 <= target < 960:
            raise ValueError("Walk target outside the screen")
        direction = None
        try:
            for _ in range(120):
                x = hero(self.grab())
                if x is None:
                    continue
                if abs(x - target) < 12:
                    return
                desired = "ArrowRight" if x < target else "ArrowLeft"
                if direction != desired:
                    if direction:
                        self.keys.up(direction)
                    self.keys.down(desired)
                    direction = desired
            raise ValueError("Could not reach target")
        finally:
            if direction:
                self.keys.up(direction)

    def fight(self):
        direction, facing, empty, last = None, 1, 0, 0
        try:
            for _ in range(480):
                frame = self.grab()
                x = hero(frame)
                xs = np.where(color(frame[433:446], (63, 143, 90)))[1]
                empty = empty + 1 if not len(xs) else 0
                if empty >= 8:
                    return
                desired = None
                if x is not None and len(xs):
                    dx = xs[np.argmin(abs(xs - x))] - x
                    sign = 1 if dx > 0 else -1
                    if abs(dx) > 19 or facing != sign:
                        desired = "ArrowRight" if sign == 1 else "ArrowLeft"
                        facing = sign
                    if abs(dx) < 41:
                        self.keys.press("a")
                    if abs(dx) < 57 and time.monotonic() - last > 0.25:
                        if not color(frame[524, 115], (63, 127, 224)):
                            self.keys.press("w")
                        self.keys.press("s")
                        last = time.monotonic()
                if direction != desired:
                    if direction:
                        self.keys.up(direction)
                    if desired:
                        self.keys.down(desired)
                    direction = desired
            raise ValueError("Combat limit reached")
        finally:
            if direction:
                self.keys.up(direction)

    def play(self, commands):
        if (
            not isinstance(commands, list)
            or len(commands) > 8
            or len(self.commands) + len(commands) > 40
        ):
            raise ValueError("Invalid command batch")
        for command in commands:
            name = command.strip().lower()
            if name.startswith("walk "):
                self.walk(int(name.split(maxsplit=1)[1]))
            elif name == "fight":
                self.fight()
            elif name in ("enter", "e", "1", "2"):
                self.keys.press("Enter" if name == "enter" else name)
            elif name != "look":
                raise ValueError("Unknown command")
            self.commands.append(name)
            self.page.wait_for_timeout(150)


def plan(controller, model, root):
    class Trial(loop.Loop):
        def think(self, msgs):
            if self.calls > 15:
                raise RuntimeError("Planner call limit reached")
            yield from super().think(msgs)

        def tool(self, name, args):
            if name == "finish":
                return super().tool(name, args)
            if name != "play":
                raise ValueError("Only play and finish available")
            self.log.emit("thinking", text=args.get("why", ""))
            controller.play(args["commands"])
            return "Current screen", self.picture(controller.grab())

    tools = [ACTION] + [t for t in loop.TOOL_SPECS if t["function"]["name"] == "finish"]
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
        session = Trial(model)
        timer = threading.Timer(150, session.halt.set)
        timer.start()
        try:
            session.run(PROMPT)
        finally:
            timer.cancel()
        return session.meter.snapshot(timeout=3)


def grade(reports):
    times = {}
    for row in sorted(reports, key=lambda r: r["seq"]):
        data = row["payload"]
        if data.get("quest") == 1 and row["type"] in ("quest_accept", "quest_complete"):
            times[row["type"]] = data["t"]
    deaths = sum(r["type"] == "death" for r in reports)
    success = (
        times.get("quest_complete", 0) > times.get("quest_accept", float("inf"))
        and deaths == 0
    )
    return dict(
        success=success,
        deaths=deaths,
        kills=sum(r["type"] == "kill" for r in reports),
        **times,
    )


def run(page, options):
    reports = []

    def local(route):
        if route.request.url == "http://localhost/report":
            reports.append(route.request.post_data_json)
            return route.fulfill(status=204)
        name = route.request.url.split("?")[0].split("/")[-1]
        if name in {"vale.html", "bench.js", "vale.logic.js", "expedition.art.js", "bench.css"}:
            return route.fulfill(path=ROOT / name)
        route.abort()

    page.route("**/*", local)
    page.goto(
        f"http://localhost/vale.html?mode={options.mode}&start=village&seed={options.seed}&run=quest-{options.seed}"
    )
    controller = Controller(page)
    started = time.monotonic()
    usage = {"calls": 0}
    try:
        if options.replay:
            commands = json.loads(options.replay.read_text())
            for i in range(0, len(commands), 8):
                controller.play(commands[i : i + 8])
        else:
            with tempfile.TemporaryDirectory() as tmp:
                usage = plan(controller, options.model, Path(tmp))
    finally:
        page.wait_for_timeout(300)
        result = dict(
            grade(reports),
            seconds=round(time.monotonic() - started, 2),
            seed=options.seed,
            mode=options.mode,
            commands=controller.commands,
            frames=controller.frames,
            usage=usage,
        )
        (options.out / "result.json").write_text(json.dumps(result, indent=2))
        (options.out / "reports.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in reports)
        )
        print(json.dumps(result))
    if not result["success"]:
        raise SystemExit(1)
    (options.out / "route.json").write_text(json.dumps(controller.commands))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("seed", type=int)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--mode", choices=["standard", "patrol"], default="standard")
    parser.add_argument("--model", default="openai/gpt-6.2-sol")
    options = parser.parse_args()
    options.out.mkdir()
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        run(
            browser.new_page(viewport={"width": 960, "height": 540}, offline=True),
            options,
        )
        browser.close()
