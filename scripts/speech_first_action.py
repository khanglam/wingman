"""Speech end -> first action through the real engine (live/engine.py): real Whisper (live/ears.py), the real brain (as configured:
qwen4), a FAKE app, so nothing on the desktop is touched. The speech is synthesised with macOS `say`. Also prints how
long Whisper alone takes per clip. Needs the voice extra; run it twice and read the second run:

    uv sync --extra voice && uv run python scripts/speech_first_action.py
"""
import dataclasses
import pathlib
import subprocess
import tempfile
import time
import wave

import numpy as np
import wingman
from wingman.config import load_settings
from wingman.control import Control
from wingman.live.brains import ClientBrain
from wingman.live.ears import Ears
from wingman.live.protocol import reactive_profile
from wingman.live.engine import Engine
from wingman.models import make_client
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner
print("code:", wingman.__file__)
D = pathlib.Path(tempfile.mkdtemp())
SPOKEN = {"s1": "click Sign in", "s2": "Search Wikipedia for Voyager 1", "s3": "In Calculator, work out 51 times 17",
          "s4": "stop", "s5": "watch me"}
for _name, _words in SPOKEN.items():
    subprocess.run(["say", "-o", str(D / f"{_name}.wav"), "--data-format=LEI16@16000", _words], check=True)

def wav(name):
    with wave.open(str(D / f"{name}.wav")) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    return np.concatenate([a, np.zeros(4800, np.float32)])

class App:
    def __init__(self, name, labels, page=None):
        self.name, self.page, self.first = name, page, None
        self.els = [Element(i, r, l, "", 10 * i, 10, 20, 20) for i, (r, l) in enumerate(labels, 1)]
    def observe(self, vision, pid=None):
        return Observation(self.name, [dataclasses.replace(e) for e in self.els], pid=7, page=self.page)
    def execute(self, action, point, pid=None, ref=None):
        if self.first is None:
            self.first = (time.monotonic(), action.describe())

class Screen:
    last_change = float("inf")
    def latest(self): return None
    def wait_settled(self, after, quiet=0.25, timeout=2.0): return True

class NoCoder:
    profile = None
    def complete(self, *a, **k): raise RuntimeError("not used")

KEYS = ["AC", "Divide", "7", "8", "9", "Multiply", "4", "5", "6", "Subtract", "1", "2", "3", "Add", "0", "Equals"]
CASES = [
    ("s3", App("Calculator", [("AXStaticText", "0")] + [("AXButton", k) for k in KEYS])),
    ("s2", App("Google Chrome", [("AXSearchField", "Search Wikipedia"), ("AXButton", "Search"),
                                 ("AXHeading", "Wikipedia")], page=True)),
    ("s1", App("Google Chrome", [("AXLink", "Sign in"), ("AXLink", "Create account")], page=True)),
]
s = load_settings()
ears = Ears(s.voice_model, print)
ears.load()
for name in ("s1", "s2", "s3", "s4", "s5"):
    a = wav(name)
    t = time.monotonic(); text = ears.transcribe(a); took = time.monotonic() - t
    print(f"whisper {name}: {len(a)/16000:.2f}s audio -> {took:.2f}s  {text!r}")
for name, app in CASES:
    settings = dataclasses.replace(s, home=pathlib.Path(tempfile.mkdtemp()), learn=False)
    brain = ClientBrain(make_client(reactive_profile(s.profile(s.live_model), s.live_max_tokens)))
    triager = make_client(dataclasses.replace(s.role_profile("triage"), max_tokens=s.triage_max_tokens))
    runner = ActionRunner(app, lambda d, r: True, "never", None, log=lambda *_: None)
    logs = []
    sess = Engine(settings, brain, Screen(), app, runner, Control(), log=logs.append, coder=NoCoder(),
                       triager=triager, verifier=triager, deliberate=None, ears=ears)
    sess._frontmost = lambda: (app.name, 7)
    sess._grab_window = lambda pid: None
    audio = wav(name)
    t0 = time.monotonic()
    sess.on_speech_end(audio)
    while app.first is None and time.monotonic() - t0 < 60:
        sess.tick(0)
    took = app.first[0] - t0 if app.first else None
    sess.stop_task(); sess.tick(0)
    heard = [l for l in logs if l.startswith("🗣")]
    print(f"speech-end -> first action {took and round(took, 2)}s  first={app.first and app.first[1]!r:40} {heard[:1]}")
