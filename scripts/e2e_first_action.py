"""Request -> first action through the real engine (live/engine.py), the real brain and triage (as configured: qwen4), a FAKE app,
so nothing on the desktop is touched. Run it twice and read the second run (the first loads the model):

    uv run python scripts/e2e_first_action.py
"""
import dataclasses
import pathlib
import tempfile
import time

import wingman
from wingman.config import load_settings
from wingman.control import Control
from wingman.live.brains import ClientBrain
from wingman.live.protocol import reactive_profile
from wingman.live.engine import Engine
from wingman.models import make_client
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner
print("code:", wingman.__file__)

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

class NoCoder:  # present so triage runs (as in the panel); never called before the first action
    profile = None
    def complete(self, *a, **k): raise RuntimeError("not used")

KEYS = ["AC", "Divide", "7", "8", "9", "Multiply", "4", "5", "6", "Subtract", "1", "2", "3", "Add", "0", "Equals"]
CASES = [
    ("In Calculator, work out 51 times 17",
     App("Calculator", [("AXStaticText", "0")] + [("AXButton", k) for k in KEYS])),
    ("Fill in the form: name Ada Lovelace, email ada" + "@" + "example.com, then submit",
     App("Safari", [("AXTextField", "Name"), ("AXTextField", "Email"), ("AXButton", "Submit")], page=True)),
    ("Search Wikipedia for Voyager 1",
     App("Google Chrome", [("AXSearchField", "Search Wikipedia"), ("AXButton", "Search"), ("AXHeading", "Wikipedia")],
         page=True)),
    ("scroll down", App("Google Chrome", [("AXHeading", "History of the United Kingdom")], page=True)),
    ("click Sign in", App("Google Chrome", [("AXLink", "Sign in"), ("AXLink", "Create account")], page=True)),
]
s = load_settings()
for request, app in CASES:
    settings = dataclasses.replace(s, home=pathlib.Path(tempfile.mkdtemp()), learn=False)
    brain = ClientBrain(make_client(reactive_profile(s.profile(s.live_model), s.live_max_tokens)))
    triager = make_client(dataclasses.replace(s.role_profile("triage"), max_tokens=s.triage_max_tokens))
    runner = ActionRunner(app, lambda d, r: True, "never", None, log=lambda *_: None)
    logs = []
    sess = Engine(settings, brain, Screen(), app, runner, Control(), log=logs.append, coder=NoCoder(),
                       triager=triager, verifier=triager, deliberate=None)
    sess._frontmost = lambda: (app.name, 7)
    sess._grab_window = lambda pid: None
    t0 = time.monotonic()
    sess.submit_text(request)
    while app.first is None and time.monotonic() - t0 < 60:
        sess.tick(0)
    took = app.first[0] - t0 if app.first else None
    sess.stop_task(); sess.tick(0)
    triage = [l for l in logs if l.startswith("🧭")]
    print(f"{took and round(took, 2)}s  first={app.first and app.first[1]!r:40} triage={triage[:1]} :: {request}")
