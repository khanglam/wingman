"""Measure the loop a canvas game needs, through the real World -> runner -> executor path, and print a table.

    uv run python scripts/probe_game_loop.py [--seconds 10] [--where frontmost,partly,display2,covered]

Each condition runs a "catch" loop for N seconds against scripts/probe_game.html in a Chrome process of its own
(separate profile; closed afterwards): capture the canvas (w.pixels, 480x360 pt), find the green square and the
blue paddle, and hold ArrowLeft/ArrowRight (w.key_down / w.key_up) to keep the paddle under the square. Reported:
loop rate, key-call -> page keydown latency, CPU of this process, and how old the captured picture is (the square
moves on a timetable, so its captured position tells when that frame was drawn). "frontmost" brings the test
window to the front for the run; the others keep your app in front.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from ApplicationServices import (AXUIElementCreateApplication, AXUIElementPerformAction, AXUIElementSetAttributeValue,
                                 AXValueCreate, kAXValueCGPointType, kAXValueCGSizeType)

sys.path.insert(0, str(Path(__file__).parent))
from probe_input import TextEditDoc, activate, ax, find, frame, front, pids, wait_new, wait_until  # noqa: E402

from wingman.executor import MacExecutor  # noqa: E402
from wingman.perception import MacObserver  # noqa: E402
from wingman.pixels import WindowPixels  # noqa: E402
from wingman.runner import ActionRunner  # noqa: E402
from wingman.world import World, WindowPixelSource  # noqa: E402

PAGE = Path(__file__).with_name("probe_game.html")
SPEED, SIZE, SPAN = 240.0, 30, 480 - 30
POSITIONS = {"frontmost": (200, 120), "partly": (200, 120), "display2": (1900, 120), "covered": (200, 120)}


def square_x(ms: float) -> float:
    p = (ms * SPEED / 1000) % (2 * SPAN)
    return p if p < SPAN else 2 * SPAN - p


def frame_age(x: float, t_cap_ms: float) -> float | None:
    """How long before t_cap the square was drawn at canvas x (latest matching time in the last 1.5 s)."""
    ts = np.arange(t_cap_ms - 1500, t_cap_ms + 30, 1.0)
    p = (ts * SPEED / 1000) % (2 * SPAN)
    xs = np.where(p < SPAN, p, 2 * SPAN - p)
    hits = ts[np.abs(xs - x) <= 2.5]
    return None if hits.size == 0 else float(t_cap_ms - hits.max())


class GamePage:
    def __init__(self, tmp: Path, pos: tuple[int, int]):
        self.profile = tmp / "game-profile"
        before = pids("com.google.Chrome")
        user_front = front()
        subprocess.run(["open", "-g", "-na", "Google Chrome", "--args", f"--user-data-dir={self.profile}",
                        "--no-first-run",
                        "--no-default-browser-check", "--force-renderer-accessibility", "--new-window",
                        f"--window-position={pos[0]},{pos[1]}", "--window-size=620,560", PAGE.as_uri()], check=True)
        self.pid = wait_new("com.google.Chrome", before)
        self.app = AXUIElementCreateApplication(self.pid)
        self.win = wait_until(lambda: next((w for w in ax(self.app, "AXWindows") or []
                                            if str(ax(w, "AXTitle") or "").startswith("WGL")), None), 15, 0.1)
        self.canvas = wait_until(lambda: find(self.win, lambda e: ax(e, "AXDOMIdentifier") == "cv"), 10, 0.1)
        self.log = find(self.win, lambda e: ax(e, "AXDOMIdentifier") == "log")
        if self.canvas is None:
            raise RuntimeError("game page did not load")
        self.user_front = user_front

    def place(self, pos: tuple[int, int]) -> None:
        AXUIElementSetAttributeValue(self.win, "AXPosition", AXValueCreate(kAXValueCGPointType, pos))
        AXUIElementPerformAction(self.win, "AXRaise")
        time.sleep(0.5)

    def keys(self) -> dict:
        return json.loads(str(ax(self.log, "AXValue") or "") or "{}")

    def close(self) -> None:
        from AppKit import NSRunningApplication

        import os
        import signal

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(self.pid)
        if app is not None:
            app.terminate()
        if wait_until(lambda: app is None or app.isTerminated(), 3, 0.1) is None:
            os.kill(self.pid, signal.SIGTERM)
            time.sleep(1.0)
        shutil.rmtree(self.profile, ignore_errors=True)


def run_loop(page: GamePage, seconds: float, mode: str) -> dict:
    """mode 'world': w.pixels + PixelGrid.box (the routine API); 'numpy': pixels.WindowPixels + numpy masks."""
    ex = MacExecutor()
    runner = ActionRunner(ex, lambda d, r: True, "never", log=lambda *_: None)
    w = World(MacObserver(), runner, pid=page.pid, pixels=WindowPixelSource(), log=lambda *_: None)
    wp = WindowPixels(page.pid, "WGL")
    x, y, cw, ch = frame(page.canvas)
    region = (x + 1, y + 1, 480.0, 360.0)  # inside the 1 pt border
    f = wait_until(lambda: wp.grab(region), 3, 0.05)
    if f is None:
        return {"error": "window could not be captured"}
    rgb = f.rgb.astype(int)
    green = tuple(int(v) for v in rgb[int((60 + 15) * f.scale), :][np.argmax(rgb[int(75 * f.scale), :, 1]
                                                                             - rgb[int(75 * f.scale), :, 0])])
    blue = tuple(int(v) for v in rgb[int(337 * f.scale), :][np.argmax(rgb[int(337 * f.scale), :, 2]
                                                                      - rgb[int(337 * f.scale), :, 0])])
    held, calls, ages, loops, misses = None, [], [], 0, 0
    kd_before = len(page.keys().get("kd", []))
    cpu0, t_start = time.process_time(), time.time()
    while time.time() - t_start < seconds:
        t_cap = time.time() * 1000
        loops += 1
        if mode == "world":
            try:
                g = w.pixels(*region)
            except RuntimeError:  # the capture returned nothing this time
                misses += 1
                continue
            sq, pd = g.box(green, tol=40), g.box(blue, tol=40)
        else:
            f = wp.grab(region)
            if f is None:
                misses += 1
                continue
            k = max(1, round(f.scale))  # one sample per point
            a = f.rgb[::k, ::k].astype(np.int16)
            sq, pd = box(a, green, f, k), box(a, blue, f, k)
        if sq is None or pd is None:
            continue
        if (age := frame_age(sq[0] - region[0], t_cap)) is not None:
            ages.append(age)
        want = "left" if sq[0] + sq[2] / 2 < pd[0] + pd[2] / 2 - 10 else \
            "right" if sq[0] + sq[2] / 2 > pd[0] + pd[2] / 2 + 10 else None
        if want != held:
            if held:
                calls.append(("up", time.time() * 1000))
                w.key_up(held)
            if want:
                calls.append(("down", time.time() * 1000))
                w.key_down(want)
            held = want
    if held:
        calls.append(("up", time.time() * 1000))
        w.key_up(held)
    wall, cpu = time.time() - t_start, time.process_time() - cpu0
    time.sleep(0.3)
    logged = page.keys()
    downs = [t for k, t in calls if k == "down"]
    seen = logged.get("kd", [])[kd_before:]
    lat = [p - c for c, p in zip(downs, seen)]
    return {"loops": loops, "rate": loops / wall, "cpu": 100 * cpu / wall, "key_lat": lat, "ages": ages,
            "key_calls": len(calls), "keydowns_seen": len(seen), "colours": (green, blue),
            "misses": misses, "stale_risk": getattr(wp.grab(region), "stale_risk", None)}


def box(a: np.ndarray, rgb, f, k: int = 1, tol: int = 40):
    m = (np.abs(a - np.array(rgb, dtype=np.int16)) <= tol).all(axis=2)
    ys, xs = np.nonzero(m)
    if xs.size == 0:
        return None
    x0, y0 = f.to_point(xs.min() * k, ys.min() * k)
    x1, y1 = f.to_point((xs.max() + 1) * k, (ys.max() + 1) * k)
    return x0, y0, x1 - x0, y1 - y0


def med(v):
    return f"{statistics.median(v):.1f}" if v else "-"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--where", default="frontmost,partly,display2,covered")
    ap.add_argument("--modes", default="world,numpy")
    args = ap.parse_args()
    from AppKit import NSScreen

    displays = len(NSScreen.screens())
    rows = []
    with tempfile.TemporaryDirectory(prefix="wingman-game-") as tmp:
        page = GamePage(Path(tmp), POSITIONS["covered"])
        try:
            for where in args.where.split(","):
                if where == "display2" and displays < 2:
                    rows.append((where, "-", "no second display attached"))
                    continue
                page.place(POSITIONS[where])
                cover = None
                if where == "frontmost":
                    activate(page.pid)
                elif where == "partly":  # a TextEdit window of ours, in front, over the left half of the canvas
                    cover = TextEditDoc()
                    x, y, _, _ = frame(page.canvas)
                    for attr, kind, v in (("AXPosition", kAXValueCGPointType, (x - 50, y)),
                                          ("AXSize", kAXValueCGSizeType, (290, 300))):
                        AXUIElementSetAttributeValue(cover.win, attr, AXValueCreate(kind, v))
                    activate(cover.pid)
                    AXUIElementPerformAction(page.win, "AXRaise")
                elif front() != page.user_front:
                    activate(page.user_front)
                time.sleep(0.5)
                for mode in args.modes.split(","):
                    r = run_loop(page, args.seconds, mode)
                    rows.append((where, mode, r))
                if cover is not None:
                    cover.close()
                if where in ("frontmost", "partly"):
                    activate(page.user_front)
        finally:
            page.close()
            if front() != page.user_front:
                activate(page.user_front)
    print(f"displays: {displays}")
    print("where     | mode  | loop Hz | CPU % | key->page ms (median, n) | frame age ms (median, p90) | stale_risk "
          "| notes")
    for where, mode, r in rows:
        if isinstance(r, str) or "error" in r:
            print(f"{where:9} | {mode:5} | {r if isinstance(r, str) else r['error']}")
            continue
        ages = sorted(r["ages"])
        p90 = f"{ages[int(len(ages) * 0.9)]:.0f}" if ages else "-"
        print(f"{where:9} | {mode:5} | {r['rate']:7.1f} | {r['cpu']:5.0f} | "
              f"{med(r['key_lat']):>8} ({len(r['key_lat'])}) "
              f"| {med(ages):>8} ({p90}) | {r['stale_risk']} | {r['loops']} loops, {r['key_calls']} key calls, "
              f"{r['keydowns_seen']} keydowns seen, {r['misses']} empty captures, colours {r['colours']}")


if __name__ == "__main__":
    main()
