"""Run one archived controller against a local headless Wickvale canvas, collecting page reports.
uv run --with playwright python uat/replay_meadow.py v3 11 /tmp/reports.jsonl
"""
import argparse
import asyncio
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageCms
from playwright.async_api import async_playwright

from wingman import lib

VERSIONS = {
    "v1": ("307f067", "0d351b4a61ecfb51e4e66f54c0454c2683fa4f3c6687895cc07d640ca4c35008"),
    "v3": ("e86eecb", "5e84015779e4d690f7603ca17d21c402105fd892c59066d6731e451eff74232d"),
}
ROOT = Path(__file__).resolve().parent / "wickvale"
KEYS = {"left": "ArrowLeft", "right": "ArrowRight", "space": "Space"}


def replay(page, loop, version, seed, p3, seconds, interruptions):
    commit, digest = VERSIONS[version]
    folder = lib.HOME / "tasks" / "wickvale-meadow"
    code = subprocess.check_output(["git", "show", f"{commit}:play.py"], cwd=folder)
    if hashlib.sha256(code).hexdigest() != digest:
        raise ValueError("Unexpected controller version")

    if seconds != 90:
        if code.count(b"end=start+90") != 1 or not 1 <= seconds <= 7200:
            raise ValueError("Unsupported controller or duration")
        code = code.replace(b"end=start+90", f"end=start+{seconds}".encode())

    def send(operation):
        return asyncio.run_coroutine_threadsafe(operation, loop).result(timeout=10)

    # Archived controllers trained on macOS screencapture, which records Display P3 on this Mac.
    source = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()

    def grab():
        pixels = send(page.screenshot())
        # Restore the 80-pixel toolbar offset used when training on a 1280x800 Chrome window.
        frame = np.zeros((800, 1280, 3), dtype=np.uint8)
        image = np.asarray(Image.open(io.BytesIO(pixels)).convert("RGB"))
        frame[80:] = lib.convert_rgb(image, source, "Display P3") if p3 else image
        return frame

    def press(key, hold=0.05):
        down(key)
        time.sleep(hold)
        up(key)

    lock = threading.RLock()
    held = set()
    start = time.monotonic() + 1
    muted_until = 0.0
    pending = sorted(interruptions, reverse=True)

    def release():
        with lock:
            for key in list(held):
                up(key)

    def down(key):
        nonlocal muted_until
        with lock:
            now = time.monotonic() - start
            if pending and now >= pending[-1]:
                pending.pop()
                release()
                print(f"Input interrupted at {now:.2f} s for 5 seconds", flush=True)
                muted_until = now + 5
            if now >= muted_until:
                send(page.keyboard.down(KEYS.get(key, key)))
                held.add(key)

    def up(key):
        with lock:
            if key in held:
                send(page.keyboard.up(KEYS.get(key, key)))
                held.remove(key)

    with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, screen=SimpleNamespace(grab=grab)), \
            patch.multiple(lib, open_url=lambda url: None, key_down=down, key_up=up, key=press,
                           release_all=release, save_png=lambda *args: None, report=lambda **data: None):
        path = Path(tmp) / "play.py"
        path.write_bytes(code)
        spec = importlib.util.spec_from_file_location("controller", path)
        controller = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(controller)
        try:
            controller.run(seed)
        finally:
            release()


async def main(version, seed, output, p3, seconds, interruptions):
    run = f"{version}-s{seed}"
    started = False
    count = 0

    async def local(route):
        if route.request.url == "http://localhost/report":
            nonlocal started, count
            row = route.request.post_data_json
            started |= row["type"] == "start"
            count += 1
            out.write(json.dumps(row) + "\n")
            if row["type"] == "tick":
                out.flush()
            await route.fulfill(status=204)
            return
        name = route.request.url.split("?")[0].split("/")[-1]
        if name in {"vale.html", "bench.js", "vale.logic.js", "expedition.art.js", "bench.css"}:
            await route.fulfill(path=ROOT / name)
        else:
            await route.abort()

    async with async_playwright() as driver:
        browser = await driver.chromium.launch(channel="chrome", headless=True)
        page = await browser.new_page(viewport={"width": 1280, "height": 720})
        with output.open("a") as out:
            await page.route("**/*", local)
            await page.goto(f"http://localhost/vale.html?start=meadow&seed={seed}&run={run}")
            await page.wait_for_selector("#game")
            await asyncio.to_thread(replay, page, asyncio.get_running_loop(), version, seed, p3, seconds, interruptions)
            await browser.close()
    if not started:
        raise RuntimeError("No game start report")
    print(run, count, "events")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version", choices=VERSIONS)
    parser.add_argument("seed", type=int)
    parser.add_argument("output", type=Path)
    parser.add_argument("--p3", action="store_true", help="Emulate the training display profile")
    parser.add_argument("--seconds", type=int, default=90)
    parser.add_argument("--interrupt", dest="interruptions", type=int, action="append", default=[],
                        help="Release held keys and suppress input for five seconds at this elapsed time")
    asyncio.run(main(**vars(parser.parse_args())))
