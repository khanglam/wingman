"""Play local Meadow waves from native 960x540 RGB screenshots.

uv run --with playwright python uat/play_expedition.py /tmp/waves.jsonl --seed 11 --seconds 60
uv run python uat/grade_expedition.py /tmp/waves.jsonl
"""

import argparse
import io
import time
from pathlib import Path

import numpy as np
from PIL import Image

if __package__:
    from .health.reader import filled_fraction
else:
    from health.reader import filled_fraction


def needs_healing(frame):
    # Read above the label. Its shadow can obscure even a full bar.
    return filled_fraction(frame[495, 92:282].tolist()) < 0.45


def mask(frame, rgb):
    return (
        (frame[..., 0] == rgb[0])
        & (frame[..., 1] == rgb[1])
        & (frame[..., 2] == rgb[2])
    )


def rune(frame):
    """Find the gold pointer, then identify the selected gem by its largest color patch."""
    for x in (324, 428, 532, 636):
        if mask(frame[252:262, x - 7 : x + 7], (235, 200, 130)).sum() < 40:
            continue
        colors = ((245, 170, 56), (104, 174, 255), (62, 214, 171))
        gem = frame[183:232, x - 24 : x + 25]
        counts = [mask(gem, color).sum() for color in colors]
        if max(counts) > 90:
            return str(1 + np.argmax(counts))
    return None


def target(frame, x, height, nearby):
    """Sweep ground, side platforms, then treetop. Aim for the nearest visible shell."""
    candidates = []
    for y, rgb in [(450, (63, 143, 90)), (350, (63, 143, 90)), (270, (138, 90, 208))]:
        region = frame[y - (90 if y == 270 else 24) : y]
        xs = np.flatnonzero(mask(region, rgb).sum(axis=0) > 2)
        if xs.size:
            point = int(xs[np.argmin(abs(xs - x))]), y
            if not nearby:
                return point
            candidates.append(point)
    return min(candidates, key=lambda p: abs(x-p[0]) + 1.3 * abs(height-p[1]), default=None)


def play(grab, keys, seconds, *, nearby=True, pause_at=(), pause_seconds=3):
    """Controller interface requires only RGB frames and key down/up/press."""
    direction = None
    face = "ArrowRight"
    x, y = 60, 450
    jump = flare = potion = attack = 0

    def steer(key):
        nonlocal direction, face
        if key != direction:
            if direction:
                keys.up(direction)
            direction = key
            if key:
                face = key
                keys.down(key)

    pauses = iter(sorted(pause_at))
    deadline = next(pauses, float("inf"))
    frames = 0
    paused = 0
    keys.press("Enter")
    start = time.monotonic()
    end = start + seconds
    try:
        while time.monotonic() < end:
            if time.monotonic() - start >= deadline:
                steer(None)
                time.sleep(pause_seconds)
                paused += pause_seconds
                deadline = next(pauses, float("inf"))
                continue
            frame = grab()
            frames += 1
            now = time.monotonic()
            choice = rune(frame)
            if choice:
                steer(None)
                keys.press(choice)
                time.sleep(0.04)
                continue

            ys, xs = np.where(mask(frame[125:450:2, ::2], (232, 145, 58)))
            if xs.size > 12:
                x = int(np.median(xs)) * 2
                y = int(np.median(ys)) * 2 + 147
            enemy = target(frame, x, y, nearby)
            if not enemy:
                steer(None)
                continue
            tx, ty = enemy
            dx = tx - x
            # Reach the central perch via either lower platform if starting below it.
            staging = ty == 270 and y > 410 and 380 < x < 560
            if staging:
                dx = (345 if x < 470 else 595) - x
            # Step clear of the rope before dropping through a platform.
            if y < ty - 66 and abs(x - 470) <= 24:
                dx = -45 if x < 470 else 45
            toward = "ArrowRight" if dx > 0 else "ArrowLeft"
            steer(toward if abs(dx) > 34 or (abs(dx) > 5 and toward != face) else None)
            if (
                now > jump
                and y > ty + 65
                and abs(dx) < 175
                and (not staging or abs(dx) < 72)
            ):
                keys.press("Space")
                jump = now + 0.55
            elif now > jump and y < ty - 66 and abs(x - 470) > 24:
                keys.down("ArrowDown")
                try:
                    keys.press("Space")
                    time.sleep(
                        0.035
                    )  # Down must remain held through the next game frame.
                finally:
                    keys.up("ArrowDown")
                jump = now + 0.45
            if not staging and abs(dx) < 70 and now > attack:
                keys.press("a")
                attack = now + 0.09
            if not staging and abs(dx) < 115 and -22 < y - ty < 72 and now > flare:
                if not mask(frame[517, 123], (63, 127, 224)):
                    keys.press("w")
                keys.press("s")
                flare = now + 1.01
            if now > potion and needs_healing(frame):
                keys.press("q")
                potion = now + 1
    finally:
        steer(None)
    active = time.monotonic() - start - paused
    return {"cycles": frames, "active_seconds": round(active, 3), "hz": round(frames / active, 2)}


def run(output, seed, seconds, nearby=True, pause_at=(), pause_seconds=3):
    """Isolated browser. Report bodies go directly to disk for offline grading."""
    from playwright.sync_api import sync_playwright

    root = Path(__file__).resolve().parent / "wickvale"
    origin = "http://localhost/"
    assets = {
        origin + name: root / name
        for name in (
            "vale.html",
            "vale.logic.js",
            "bench.js",
            "bench.css",
            "expedition.art.js",
        )
    }

    def serve(route):
        url = route.request.url.split("?")[0]
        if url == origin + "report":
            reports.write(route.request.post_data + "\n")
            route.fulfill(status=204)
        elif url in assets:
            route.fulfill(path=assets[url])
        else:
            route.abort()

    with sync_playwright() as driver, output.open("x", buffering=1) as reports:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page(viewport={"width": 960, "height": 540})
            page.route("**/*", serve)
            page.goto(
                f"{origin}vale.html?mode=expedition&start=meadow&seed={seed}&run=meadow-s{seed}"
            )

            def grab():
                return np.asarray(
                    Image.open(io.BytesIO(page.screenshot())).convert("RGB")
                )

            timing = play(grab, page.keyboard, seconds, nearby=nearby,
                          pause_at=pause_at, pause_seconds=pause_seconds)
            page.wait_for_timeout(120)
            return timing
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--ground-first", dest="nearby", action="store_false",
                        help="Use the earlier ground-first sweep instead of estimating travel distance")
    parser.add_argument("--pause-at", type=float, action="append", default=[],
                        help="Release all controls at this elapsed time (repeatable)")
    parser.add_argument("--pause-seconds", type=float, default=3)
    print(run(**vars(parser.parse_args())))
