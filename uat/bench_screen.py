"""Live model, offline test page. Run with uv run --with playwright python uat/bench_screen.py.

This sends synthetic screenshots and prompts to OpenRouter. Desktop input is replaced
with an isolated browser. The only tools offered are look, click, memory and finish.
"""
import argparse
import io
import random
import statistics
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

from wingman import lib, loop

PAGE = """
<body style="font:28px system-ui">
<h1>Workspace settings</h1><p>Default card size</p>
<style>button{font-size:24px;margin-right:30px;padding:18px 36px}</style>
<button>Small</button><button>Medium</button><button>Large</button>
<p id="out">Current size: Small</p>
<script>
for (const b of document.querySelectorAll("button")) {
  b.onclick = () => document.getElementById("out").textContent = "Current size: " + b.textContent;
}
</script>
"""
REQUEST = "On this screen, set the default card size here in Workspace to my preference and verify the result."
ALLOWED = {"look", "click", "finish", "memory"}


class ScreenTrial(loop.Loop):
    def tool(self, name, args):
        if name not in ALLOWED:
            raise ValueError("Tool unavailable in the test browser")
        return super().tool(name, args)


def voice_trial(root, page, model):
    """Inject synthesized audio at the microphone boundary and interrupt a pending click."""
    import subprocess
    import wave

    from wingman import window
    from wingman.voice.ears import Ears
    from wingman.voice.ptt import SAMPLE_RATE

    def speech(text):
        path = root / "speech.wav"
        path.unlink(missing_ok=True)
        subprocess.run(["say", "-o", str(path), f"--data-format=LEI16@{SAMPLE_RATE}", text], check=True)
        with wave.open(str(path)) as audio:
            assert audio.getnchannels() == 1 and audio.getframerate() == SAMPLE_RATE
            return np.frombuffer(audio.readframes(audio.getnframes()), "<i2").astype(np.float32) / 32768

    request = speech(REQUEST)
    correction = speech("Actually, change my saved Workspace card size preference to medium. "
                        "Set the size to medium on this screen and verify it.")
    ears = Ears(window.WHISPER)
    ears.load()
    releases = []

    def speak(audio):
        ptt.press()
        ptt._held_since -= len(audio) / SAMPLE_RATE
        ptt._on_block(audio)
        releases.append(time.monotonic())
        ptt.release()

    class InterruptedTrial(ScreenTrial):
        interrupted = False

        def think(self, msgs):
            for kind, item in super().think(msgs):
                if kind == "call" and item["function"]["name"] == "click" and not self.interrupted:
                    self.interrupted = True
                    speak(correction)
                yield kind, item

    clicks = []
    click = lib.click

    def record(*args):
        click(*args)
        clicks.append((time.monotonic(), page.locator("#out").inner_text()))

    with patch("wingman.voice.ptt._sounddevice_stream"), patch("wingman.voice.dictation.LiveWords"), \
            patch("wingman.voice.ears.Ears", return_value=ears), patch.object(lib, "click", record), \
            patch.object(window.AppHelper, "callAfter", side_effect=lambda fn, *args: fn(*args)):
        for trial in (InterruptedTrial, ScreenTrial):
            page.set_content(PAGE)
            clicks.clear()
            session = trial(model)
            ptt = window.voice(session, session.stop, lambda: None)
            speak(request)
            generation, text = session.inbox.get(timeout=15)
            timer = threading.Timer(45, session.halt.set)
            timer.start()
            try:
                session.run(text, generation=generation)
            finally:
                timer.cancel()
            if trial is InterruptedTrial and not session.interrupted:
                raise AssertionError("No click was intercepted")
            if not clicks or any(size != "Current size: Medium" for _, size in clicks):
                raise AssertionError(f"Unexpected browser actions: {clicks}")
            print(f"{trial.__name__} release to first click {clicks[0][0] - releases[-1]:.3f} s, "
                  f"finish {time.monotonic() - releases[-1]:.3f} s")


def main(root, browser, model, trials, voice=False):
    page = browser.new_page(viewport={"width": 900, "height": 600}, offline=True)
    page.set_content(PAGE)
    first_click = None

    def window():
        return dict(id=1, w=900, h=600, x=0, y=0, pid=4321)

    def capture(*args, **kwargs):
        return np.asarray(Image.open(io.BytesIO(page.screenshot())).convert("RGB"))

    def click(x, y, *args):
        nonlocal first_click
        page.mouse.click(x, y)
        if first_click is None:
            first_click = time.monotonic()

    def run(request):
        session = ScreenTrial(model)
        timer = threading.Timer(45, session.halt.set)
        timer.start()
        try:
            start = time.monotonic()
            session.run(request)
            return start, time.monotonic() - start
        finally:
            timer.cancel()

    tools = [t for t in loop.TOOL_SPECS if t["function"]["name"] in ALLOWED]
    timings = []
    with patch.multiple(lib, HOME=root, SETTINGS=root / "settings.json", window=window, front_window=window,
                        capture=capture, click=click, release_all=lambda: None), patch.multiple(
            loop, LOGS=root / "logs", KHANG=root / "profile", TASKS=root / "tasks", SHOTS=root / "shots", TOOL_SPECS=tools):
        run("Remember to use Large for Workspace card sizes in all my projects.")
        if voice:
            return voice_trial(root, page, model)
        for seed in range(1, trials + 1):
            rng = random.Random(seed)
            labels = ["Small", "Medium", "Large"]
            rng.shuffle(labels)
            page.evaluate("""([labels,x,y]) => {
                document.querySelectorAll("button").forEach((b,i) => b.textContent=labels[i]);
                document.body.style.padding=y+'px '+x+'px';
                document.getElementById("out").textContent="Current size: Small";
            }""", [labels, rng.randint(20, 160), rng.randint(25, 150)])
            first_click = None
            start, duration = run(REQUEST)
            if first_click and page.locator("#out").inner_text() == "Current size: Large":
                timings.append((first_click - start, duration))
            else:
                print(f"Seed {seed} failed")
    print(f"{len(timings)}/{trials} correct")
    for index, metric in enumerate(("First click", "Finish")):
        if timings:
            samples = [row[index] for row in timings]
            print(f"{metric} median {statistics.median(samples):.3f} s, max {max(samples):.3f} s")
    if len(timings) != trials:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--model", default="openai/gpt-6.2-sol")
    parser.add_argument("--voice", action="store_true", help="Test spoken correction and fresh-session recall")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as driver:
        chrome = driver.chromium.launch(channel="chrome", headless=True)
        main(Path(tmp), chrome, options.model, options.trials, options.voice)
        chrome.close()
