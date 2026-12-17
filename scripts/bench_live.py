"""Measure a live brain on this Mac: real screen frame + real speech in, timings and actions out. Acts on nothing.

    uv run python scripts/bench_live.py [--model omni] [--runs 3] ["spoken request"]

Speech is synthesised with macOS `say`, so the brain hears actual audio, not text.
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from wingman.config import load_settings
from wingman.live.brains import make_brain
from wingman.live.protocol import LiveContext, lines, live_system_prompt, parse_line
from wingman.live.screen_stream import grab_main_display
from wingman.perception import Geometry, MacObserver, draw_marks, resize_to_width


def speech(text: str) -> np.ndarray:
    with tempfile.TemporaryDirectory() as d:
        aiff, wav = Path(d) / "s.aiff", Path(d) / "s.wav"
        subprocess.run(["say", "-o", str(aiff), text], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)], check=True)
        raw = wav.read_bytes()
        data = raw[raw.index(b"data") + 8:]
        return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("request", nargs="?", default="Open Notes and make a new note called groceries.")
    ap.add_argument("--model", default=None)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--width", type=int, default=None, help="screenshot width sent to the model")
    args = ap.parse_args()

    s = load_settings()
    profile = s.profile(args.model or s.live_model)
    brain = make_brain(profile)
    t = time.monotonic()
    if hasattr(brain, "load"):
        brain.load()
    print(f"load: {time.monotonic() - t:.1f}s")

    audio = speech(args.request)
    print(f"speech: {len(audio) / 16000:.1f}s of audio for {args.request!r}")
    width = args.width or s.live_screenshot_width

    for run in range(1, args.runs + 1):
        t0 = time.monotonic()
        img, pw, ph = grab_main_display()
        obs = MacObserver(width, s.max_elements).observe(vision=False)
        small = resize_to_width(img, width)
        obs.geometry = Geometry(small.width, small.height, pw, ph)
        frame = draw_marks(small, obs.elements, obs.geometry)
        t_obs = time.monotonic() - t0
        ctx = LiveContext(app=obs.app, elements=[e.line(obs.geometry) for e in obs.elements[: s.max_elements]],
                          screen_size=(small.width, small.height), new_speech_audio=brain.hears_audio,
                          new_speech_text=None if brain.hears_audio else args.request)
        system = live_system_prompt(True, brain.hears_audio, profile.coord_scale, s.live_max_batch)

        t1 = time.monotonic()
        first = None
        out = []
        for line in lines(brain.stream(system, ctx.render(), frame, audio if brain.hears_audio else None,
                                       threading.Event())):
            if first is None:
                first = time.monotonic() - t1
            out.append((round(time.monotonic() - t1, 2), parse_line(line) or f"(unparsed) {line}"))
        total = time.monotonic() - t1
        print(f"\nrun {run}: observe {t_obs:.2f}s · first line {first or 0:.2f}s · total {total:.2f}s · "
              f"{len(obs.elements)} elements · frame {small.width}x{small.height}")
        for at, item in out:
            print(f"   {at:>5.2f}s  {item}")


if __name__ == "__main__":
    main()
