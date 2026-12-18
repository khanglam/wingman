"""Offscreen renders of the panel: five scenarios, both themes, as PNGs. The window is never shown (it is drawn into
a bitmap with cacheDisplayInRect:), there is no menu-bar item or marker, and no model is called.

    uv run python scripts/render_panel.py OUT_DIR
"""

from __future__ import annotations

import sys
from pathlib import Path

from AppKit import NSApplication, NSBitmapImageFileTypePNG

from wingman.live import events as e
from wingman.live.popover import Popover

T0 = 1_766_000_000.0  # a fixed wall clock, so the renders do not change from run to run


def at(seconds: float) -> dict:
    return {"ts": T0 + seconds}


def act(i, said, s, ok=True, cause="", cursor=False, model="qwen4"):
    return [e.ActionStart(id=i, said=said, **at(s)),
            e.ActionEnd(id=i, said=said, ok=ok, cause=cause, real_cursor=cursor, model=model, seconds=0.3,
                        **at(s + 0.3))]


def ordinary():
    return 14, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="Search Wikipedia for Voyager 1 and open the English article", app="Safari",
                    site="en.wikipedia.org", **at(0)),
        e.RunDir(path="/tmp/wingman-run", **at(0)),
        e.Thought(text="Wikipedia's main page is open; the search field is empty.", now="the search field is empty",
                  next="type Voyager 1, then press Return", **at(1)),
        *act(1, "Clicking “Search Wikipedia”", 1.5),
        *act(2, "Typing “Voyager 1”", 2.2),
        e.Thought(text="Suggestions are showing under the field.", now="suggestions are listed",
                  next="press Return and open the article", **at(3)),
        e.ActionStart(id=3, said="Pressing Return", **at(3.5)),
    ]


def stuck():
    return 95, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="Play the reaction test on humanbenchmark.com", app="Google Chrome",
                    site="humanbenchmark.com", **at(0)),
        e.Thought(text="The big box says Click to start.", now="the start box is showing", next="click the box",
                  **at(2)),
        *act(1, "Clicking “Click to start”", 3),
        *act(2, "Clicking “Wait for green”", 8, ok=False, cause="not done: [9] not on screen; scroll first"),
        *act(3, "Clicking “Wait for green”", 14, ok=False, cause="not done: [9] not on screen; scroll first"),
        *act(4, "Clicking at 410, 220", 20, cursor=True),
        *act(5, "Clicking at 410, 220", 26, cursor=True),
        e.CallStart(id=10, role="advisor", model="gpt-5", cloud=True, **at(40)),
        e.Call(id=10, role="advisor", model="gpt-5", cloud=True, seconds=6.4,
               conclusion="The box is a canvas with no element to press. Wait until it turns green, then click its "
                          "centre once; clicking while it is red restarts the round.",
               reasoning="The element list has no button for the box, only the page heading. The screenshot shows "
                         "a red panel with 'Wait for green'. Clicking now is a false start.", **at(46.4)),
        e.Call(id=11, role="careful", model="qwen4", cloud=False, seconds=2.1,
               conclusion="Watch for green before each click.", **at(50)),
        e.User(text="wait for it to turn green first", spoken=True, as_="correction", **at(60)),
        e.Thought(text="Red panel; waiting for green.", now="the panel is red", next="click as soon as it is green",
                  **at(62)),
    ]


def long_task():
    evs = [e.Model(role="reactive model", name="gpt-4.1-mini", where="cloud", **at(0)),
           e.TaskStart(request="Keep fighting in the forest and level up until I stop you", app="Game",
                       window="Forest", **at(0))]
    n = 0
    for checkpoint in range(1, 4):
        for _ in range(240):
            n += 1
            evs += act(n, "Pressing space", n * 2.5, ok=n % 17 != 0, cause="not done: the window was covered",
                       model="gpt-4.1-mini")
        evs.append(e.Checkpoint(index=checkpoint, line=f"{checkpoint * 10} min: {300 + checkpoint * 40} XP/min, "
                                f"up from {260 + checkpoint * 40}.", strategy="Fight the slimes by the east "
                                "cave entrance; drink a potion under 30% HP; skip the wolves.",
                                numbers={"XP/min": str(300 + checkpoint * 40), "Level": str(11 + checkpoint),
                                         "HP": "82%"}, **at(n * 2.5)))
        evs.append(e.Call(id=1000 + checkpoint, role="careful", model="qwen4", cloud=False, seconds=4.2,
                          conclusion="XP rate is still climbing; keep the east cave.", **at(n * 2.5 + 4)))
    evs += act(n + 1, "Clicking “Potion”", n * 2.5 + 6, model="qwen4")
    evs.append(e.Spend(model="gpt-4.1-mini", cost=0.1842, per_hour=0.24, **at(n * 2.5 + 7)))
    return n * 2.5 + 9, evs


def demonstration():
    return 48, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="Watch me open the reaction test", app="Google Chrome", site="humanbenchmark.com",
                    **at(0)),
        e.User(text="watch me", as_="control", **at(0.5)),
        e.Status(state="observing", **at(1)),
        e.Demonstration(stage="start", **at(1)),
        e.User(text="done", spoken=True, as_="control", **at(30)),
        e.Demonstration(stage="end", steps=3, **at(30)),
        e.Call(id=1, role="read-back", model="qwen4", cloud=False, seconds=3.3,
               conclusion="You pressed ⌘L, typed humanbenchmark.com/tests/reactiontime and pressed Return.",
               **at(33.3)),
        e.Demonstration(stage="understood", readback="You pressed ⌘L, typed humanbenchmark.com/tests/reactiontime "
                                                      "and pressed Return. I'll go there directly next time.",
                        **at(33.4)),
        e.TaskEnd(outcome="done", result="Watched you open the reaction test in three steps.",
                  learned=("In Google Chrome, open humanbenchmark.com/tests/reactiontime with ⌘L, typing it and "
                           "pressing Return.",), **at(34)),
        e.RunDir(path="/tmp/wingman-run", **at(34)),
    ]


def failure():
    return 75, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="In Chrome, try number memory on Human Benchmark and tell me my best level",
                    app="Google Chrome", site="humanbenchmark.com", **at(0)),
        *act(1, "Clicking “Number Memory”", 2),
        *act(2, "Clicking “Start”", 5),
        e.Call(id=1, role="checking", model="gpt-4.1-mini", cloud=True, seconds=1.8,
               conclusion="Not done: the page shows the start button again and no level.",
               reasoning="The heading reads Number Memory and only a Start button is visible.", **at(60)),
        e.TaskEnd(outcome="failed", result="I could not read your best level: the page shows only the start button "
                                           "after each round, and your history is behind a sign-in I can't do.",
                  learned=("Number Memory shows the level only during a round.",), **at(70)),
        e.RunDir(path="/tmp/wingman-run", **at(70)),
    ]


SCENES = {"1-ordinary": ordinary, "2-stuck-helper": stuck, "3-long-3-checkpoints": long_task,
          "4-demonstration-readback": demonstration, "5-failure-ending": failure}


def panel(dark: bool, now: float, live_rows: int | None = None) -> Popover:
    p = Popover.alloc().initWithTalkLabel_("Right ⌥")
    p.dark = dark
    p.clock = lambda: T0 + now
    p.face.clock = p.clock
    if live_rows:
        p.face.live_rows = live_rows
    p.phase = 0.3
    p.build(live=False)
    return p


def save(p: Popover, path: Path) -> None:
    view = p.root
    rep = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
    view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), rep)
    rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(str(path), True)


def main(out: Path) -> list[Path]:
    NSApplication.sharedApplication().setActivationPolicy_(2)  # prohibited: nothing in the Dock or the menu bar
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, scene in SCENES.items():
        now, evs = scene()
        for dark in (False, True):
            p = panel(dark, now, live_rows=16 if name.startswith("3") else None)
            for ev in evs:
                p.face.apply(ev)
            if name.startswith("2"):  # the helper's box opened, as after a click on "▸ full reasoning"
                box = next(r for r in p.face.rows if r.kind == "call")
                p._open_rows.add(id(box))
            p.render(force=True)
            if name.startswith("3"):
                p.detach((0, 0, 520, 860))
            path = out / f"{name}-{'dark' if dark else 'light'}.png"
            save(p, path)
            assert not p.window.isVisible()
            written.append(path)
    return written


if __name__ == "__main__":
    for path in main(Path(sys.argv[1] if len(sys.argv) > 1 else "renders")):
        print(path)
