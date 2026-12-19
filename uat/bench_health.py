"""Reproduce the health reader practice and transfer test without model access.

uv run --with playwright python uat/bench_health.py
The model's reviewed draft lives in health/reader.py. Only a row of rendered
pixels enters each retained skill. The browser reports are scored after play.
"""

import io
import json
import shutil
import tempfile
from pathlib import Path
from statistics import median

import numpy as np
from PIL import Image, ImageCms
from playwright.sync_api import sync_playwright

from wingman import lib
from wingman.learning import practice

ROOT = Path(__file__).resolve().parent
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def train(folder, source=None):
    folder.mkdir()
    for name in ("baseline.py", "grade.py"):
        shutil.copyfile(ROOT / "health" / name, folder / name)
    if source is None:
        shutil.copyfile(ROOT / "health/reader.py", folder / "reader.py")
    else:
        practice(
            folder,
            skill="health",
            action="copy",
            source_task=source.name,
            file="reader.py",
        )
    for name in ("baseline.py", "reader.py"):
        result = practice(
            folder, skill="health", action="compare", file=name, grader="grade.py"
        )
        if not result["success"]:
            raise AssertionError(result)
        (folder / name).unlink()
    print(
        folder.name,
        result["active"],
        "median absolute error",
        -median(t["baseline"] for t in result["trials"]),
        "to",
        -median(result["scores"]),
    )


def play(browser, folder, preset, seed, scale, p3):
    reports = []

    def local(route):
        if route.request.url == "http://localhost/report":
            reports.append(route.request.post_data_json)
            return route.fulfill(status=204)
        name = route.request.url.split("?")[0].split("/")[-1]
        if name in {"vale.html", "bench.js", "vale.logic.js", "expedition.art.js", "bench.css"}:
            return route.fulfill(path=ROOT / "wickvale" / name)
        route.abort()

    page = browser.new_page(
        viewport={"width": int(960 * scale), "height": int(540 * scale)}, offline=True
    )
    page.route("**/*", local)
    page.goto(
        f"http://localhost/vale.html?start={preset}&seed={seed}&run=health-{seed}"
    )

    def read():
        image = np.asarray(Image.open(io.BytesIO(page.screenshot())).convert("RGB"))
        if p3:
            image = lib.convert_rgb(image, SRGB, "Display P3")
        row = image[round(495 * scale), round(92 * scale) : round(282 * scale)]
        return practice(
            folder, skill="health", action="apply", input_json=json.dumps(row.tolist())
        )["result"]

    try:
        page.keyboard.press("Enter")
        page.wait_for_timeout(120)
        before = read()
        if before < 0.30:
            page.keyboard.press("q")
        page.wait_for_timeout(200)
        after = read()
    finally:
        page.close()
    events = [r["payload"] for r in reports if r["type"] == "potion"]
    started = any(r["type"] == "start" for r in reports)
    if preset == "lowhp":
        valid = (
            len(events) == 1
            and events[0]["hp_before"] == 12
            and events[0]["max_hp"] == 50
        )
        valid = valid and abs(before - 0.24) < 0.04 and after > 0.95
    else:
        valid = not events and min(before, after) > 0.95
    print(
        preset,
        seed,
        scale,
        "P3" if p3 else "sRGB",
        round(before, 3),
        round(after, 3),
        valid and started,
    )
    return valid and started


def main(root):
    original, transfer = root / "health", root / "wickvale"
    train(original)
    train(transfer, original)
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        results = [
            play(browser, transfer, preset, i + 101, scale, p3)
            for i, scale in enumerate((1, 4 / 3, 1.5, 1.75, 2))
            for p3 in (False, True)
            for preset in ("lowhp", "village")
        ]
        browser.close()
    print(sum(results), "of", len(results), "passed")
    if not all(results):
        raise SystemExit(1)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
