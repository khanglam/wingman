"""Offscreen renders of the panel's states as small PNGs (docs/panel/). The window is never shown or ordered front
(the app's activation policy is "prohibited", the views are drawn into a bitmap with cacheDisplayInRect:), there is
no menu-bar item or marker, no input is sent and no model is called. Each image is scaled down to the panel's size in
points.

    uv run python scripts/render_panel.py [OUT_DIR] [SCENE ...]   # default: docs/panel, every scene
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from AppKit import NSApplication, NSBitmapImageFileTypePNG

from wingman.live import events as e
from wingman.live.popover import Popover

T0 = 1_766_000_000.0  # a fixed wall clock, so the renders do not change from run to run


def at(seconds: float) -> dict:
    return {"ts": T0 + seconds}


def call(**kw):
    """A model call as the engine publishes it: its start, then its end."""
    start = e.CallStart(id=kw["id"], role=kw["role"], model=kw["model"], cloud=kw["cloud"], ts=kw["ts"] - kw["seconds"])
    return [start, e.Call(**kw)]


def act(i, said, s, ok=True, cause="", cursor=False, model="qwen4"):
    return [e.ActionStart(id=i, said=said, **at(s)),
            e.ActionEnd(id=i, said=said, ok=ok, cause=cause, real_cursor=cursor, model=model, seconds=0.3,
                        **at(s + 0.3))]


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
        *call(id=10, role="advisor", model="gpt-5", cloud=True, seconds=6.4,
               conclusion="The box is a canvas with no element to press. Wait until it turns green, then click its "
                          "centre once; clicking while it is red restarts the round.",
               reasoning="The element list has no button for the box, only the page heading. The screenshot shows "
                         "a red panel with 'Wait for green'. Clicking now is a false start.", **at(46.4)),
        *call(id=11, role="careful", model="qwen4", cloud=False, seconds=2.1,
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
        evs.extend(call(id=1000 + checkpoint, role="careful", model="qwen4", cloud=False, seconds=4.2,
                          conclusion="XP rate is still climbing; keep the east cave.", **at(n * 2.5 + 4)))
    evs += act(n + 1, "Clicking “Potion”", n * 2.5 + 6, model="qwen4")
    evs.append(e.Spend(model="gpt-4.1-mini", cost=0.1842, per_hour=0.24, **at(n * 2.5 + 7)))
    return n * 2.5 + 9, evs


def demonstration():
    return 48, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="Watch me", app="Google Chrome", site="humanbenchmark.com", **at(0)),
        e.RunDir(path="/tmp/wingman-run", **at(0)),
        e.Demonstration(stage="start", **at(1)),
        e.Status(state="observing", **at(1)),
        e.User(text="done", spoken=True, as_="control", **at(30)),
        e.Demonstration(stage="end", steps=3, **at(30)),
        *call(id=1, role="read-back", model="qwen4", cloud=False, seconds=3.3,
               conclusion='{"readback": "You pressed ⌘L, typed humanbenchmark.com/tests/reactiontime and pressed '
                          'Return. I\'ll go there directly next time.", "lessons": []}', **at(33.3)),
        e.Demonstration(stage="understood", readback="You pressed ⌘L, typed humanbenchmark.com/tests/reactiontime "
                                                      "and pressed Return. I'll go there directly next time.",
                        **at(33.4)),
        e.TaskEnd(outcome="done", result="You pressed ⌘L, typed humanbenchmark.com/tests/reactiontime and pressed "
                                         "Return. I'll go there directly next time.",
                  learned=("In Google Chrome, open humanbenchmark.com/tests/reactiontime with ⌘L, typing it and "
                           "pressing Return.",), **at(34)),
    ]


def failure():
    return 75, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="In Chrome, try number memory on Human Benchmark and tell me my best level",
                    app="Google Chrome", site="humanbenchmark.com", **at(0)),
        e.RunDir(path="/tmp/wingman-run", **at(0)),
        *act(1, "Clicking “Number Memory”", 2),
        *act(2, "Clicking “Start”", 5),
        *call(id=1, role="checking", model="gpt-4.1-mini", cloud=True, seconds=1.8,
               conclusion='{"complete": false, "missing": "The page shows the start button again and no level."}',
               reasoning="The heading reads Number Memory and only a Start button is visible.", **at(60)),
        e.TaskEnd(outcome="failed", result="I could not read your best level: the page shows only the start button "
                                           "after each round, and your history is behind a sign-in I can't do.",
                  learned=("Number Memory shows the level only during a round.",), **at(70)),
    ]


def calculator(end):
    """Last night's Calculator task, ending as `end` says (the old panel showed a raw element dump here)."""
    evs = [e.Model(role="text brain", name="qwen4", where="local", **at(0)),
           e.TaskStart(request="Open Calculator and work out 37 times 49", app="Calculator", **at(0)),
           e.RunDir(path="/tmp/wingman-run", **at(0)),
           e.Thought(text="Calculator shows 37 ×, need to enter 49.", now="Calculator shows 37 ×, need to enter 49.",
                     next="click 4, then 9, then =", **at(2)),
           *act(1, "Clicking “4”", 3), *act(2, "Clicking “9”", 4),
           e.Thought(text="Calculator shows 37 × 49, ready to calculate.",
                     now="Calculator shows 37 × 49, ready to calculate.", next="click =", **at(5)),
           *act(3, "Clicking “Equals”", 6)]
    if end == "done":
        evs += [e.Thought(text="Calculator shows 1,813 for 37×49.", now="Calculator shows 1,813 for 37×49.",
                          complete=True, **at(8)),
                *call(id=9, role="checking", model="qwen4", cloud=False, seconds=0.9,
                       conclusion='{"complete": true, "evidence": "StaticText label=\\"Input\\" value=\\"1,813\\""}',
                       **at(9)),
                e.TaskEnd(outcome="done", result='StaticText label="Input" value="1,813"', **at(10))]
    elif end == "stopped":
        evs += [e.ActionStart(id=4, said="Clicking “Clear”", **at(7)), e.User(text="stop", as_="control", **at(7.5)),
                e.TaskEnd(outcome="stopped", result="stopped: you pressed Stop", **at(8))]
    return 22, evs


def answered():
    return 5, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="What app is in front?", app="Google Chrome", window="Example Domain - Google Chrome",
                    **at(0)),
        e.RunDir(path="/tmp/wingman-run", **at(0)),
        *call(id=1, role="triage", model="qwen4", cloud=False, seconds=0.4, conclusion='{"kind": "answer"}', **at(1)),
        e.Say(text="The app in front is Google Chrome.", **at(3)),
        e.TaskEnd(outcome="answered", result="answered: The app in front is Google Chrome.", **at(3)),
    ]


def asks_you():
    return 40, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="Reply to the last email from the landlord", app="Mail", **at(0)),
        e.RunDir(path="/tmp/wingman-run", **at(0)),
        *act(1, "Clicking “Inbox”", 2),
        *act(2, "Clicking “Reply”", 5, ok=False, cause="not done: 2 elements show “Reply”; pick one"),
        *call(id=3, role="careful", model="qwen4", cloud=False, seconds=4.1,
               conclusion="Two messages from the landlord are open; ask which one.", **at(20)),
        e.Say(text="Two emails from your landlord are open. Which one should I reply to: the rent reminder or the "
                   "repair visit?", asking=True, **at(25)),
        e.TaskEnd(outcome="waiting", result="waiting for your answer", **at(25)),
    ]


def human_check():
    line = "That is a human-verification check: those are for you. Please do it yourself, then tell me to carry on."
    return 15, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="Sign up for the newsletter on example.org", app="Google Chrome", site="example.org",
                    **at(0)),
        e.RunDir(path="/tmp/wingman-run", **at(0)),
        *act(1, "Typing “me@example.org”", 2),
        *act(2, "Clicking “I'm not a robot”", 4, ok=False, cause=line),
        e.TaskEnd(outcome="failed", result=line, **at(4.2)),
    ]


def working():
    return 9, [
        e.Model(role="text brain", name="qwen4", where="local", **at(0)),
        e.TaskStart(request="Search Wikipedia for Voyager 1 and open the English article", app="Safari",
                    site="en.wikipedia.org", **at(0)),
        e.Thought(text="Wikipedia's main page is open; the search field is empty.",
                  now="Wikipedia's main page is open; the search field is empty.",
                  next="type Voyager 1, then press Return", **at(1)),
        *act(1, "Clicking “Search Wikipedia”", 1.5),
        *act(2, "Typing “Voyager 1”", 2.2),
        e.Thought(text="Suggestions are showing under the field.", now="Suggestions are showing under the field.",
                  next="press Return and open the article that is about the space probe, not the disambiguation "
                       "page, then check that the article is the English one", **at(3)),
        e.ActionStart(id=3, said="Pressing Return", **at(3.5)),
        e.CallStart(id=4, role="checking", model="gpt-4.1-mini", cloud=True, **at(4)),
    ]


def confirm():
    return 6, [
        e.Model(role="reactive model", name="gpt-4.1-mini", where="cloud", **at(0)),
        e.TaskStart(request="Send the draft to Alex", app="Mail", **at(0)),
        *act(1, "Clicking “Drafts”", 1, model="gpt-4.1-mini"),
        e.ActionStart(id=2, said="Clicking “Send”", **at(2)),
        e.Confirm(question="Allow clicking “Send”?", reason="it sends a message", **at(2.1)),
    ]


def second_task():
    """Two tasks in a row: the second card starts clean (last night the first task's context showed in it)."""
    _, first = calculator("done")
    for ev in first:
        object.__setattr__(ev, "task", 1)
    second = [e.RunDir(path="/tmp/wingman-run-2", task=2, **at(30)),
              e.TaskStart(request="What app is in front?", app="Google Chrome",
                          window="Example Domain - Google Chrome", task=2, **at(30)),
              e.Learned(lines=("Calculator: click = to see the total.",), task=1, **at(31)),
              e.Thought(text="Google Chrome is in front.", now="Google Chrome is in front.",
                        next="say which app is in front", task=2, **at(32))]
    return 33, first + second


def paused_daily_cap():
    """A cloud Reactive model's task paused at today's spend cap: the cost line and the cap's one line."""
    line = ("⏸  Paused: hosted models reached today's cap ($10.00: $10.02 spent today). Wait until midnight, raise "
            "the cap in Settings ▸ Behaviour, or carry on with a local model and say resume.")

    def budget(s, state="ok", day=9.4, task_cost=0.0, hour=0.8, cap="", said=""):
        return e.Budget(hour=hour, day=day, per_hour=0.42, hourly_cap=5.0, soft_target=0.5, daily_cap=10.0,
                        state=state, cap=cap, line=said, task_cost=task_cost, **at(s))

    return 70, [
        e.Model(role="reactive model", name="gpt-4.1-mini", where="cloud", **at(0)), budget(0),
        e.TaskStart(request="Keep fighting in the forest and level up until I stop you", app="Game", window="Forest",
                    **at(0)),
        e.RunDir(path="/tmp/wingman-run", **at(0)),
        *act(1, "Pressing space", 2, model="gpt-4.1-mini"),
        *act(2, "Pressing space", 4, model="gpt-4.1-mini"),
        *act(3, "Clicking “Potion”", 6, model="gpt-4.1-mini"),
        budget(30, day=9.86, task_cost=0.46),
        *act(4, "Pressing space", 50, model="gpt-4.1-mini"),
        budget(60, state="paused", day=10.02, task_cost=0.62, cap="daily", said=line),
        e.Status(state="paused", detail="a spend cap is reached", **at(60)),
    ]


SCENES = {"01-idle": lambda: (0, []), "02-working": working, "03-stuck-advisor": stuck, "04-asks-you": asks_you,
          "05-confirm": confirm, "06-done-calculator": lambda: calculator("done"),
          "07-done-calculator-evidence-open": lambda: calculator("done"), "08-answered": answered,
          "09-stopped": lambda: calculator("stopped"), "10-failed": failure, "11-human-check": human_check,
          "12-demonstration": demonstration, "13-second-task": second_task, "14-long-task-detached": long_task,
          "15-paused-daily-cap": paused_daily_cap}
LIGHT_TOO = {"02-working", "06-done-calculator", "10-failed"}  # the rest in dark only, to keep the folder small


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


def downscale(path: Path, width: int) -> None:
    """The bitmap is at the screen's backing scale: written again at `width` pixels (sips, no window)."""
    subprocess.run(["sips", "--resampleWidth", str(width), str(path)], check=True, capture_output=True)


def main(out: Path, only: list[str] | None = None) -> list[Path]:
    NSApplication.sharedApplication().setActivationPolicy_(2)  # prohibited: nothing in the Dock or the menu bar
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, scene in SCENES.items():
        if only and name not in only:
            continue
        now, evs = scene()
        for dark in (True, False) if name in LIGHT_TOO else (True,):
            p = panel(dark, now, live_rows=16 if "long" in name else None)
            for ev in evs:
                p.face.apply(ev)
            if name == "03-stuck-advisor":  # the advisor's box opened, as after a click on "▸ Show reasoning"
                box = next(r for r in p.face.rows if r.kind == "call")
                p._open_rows.add(id(box))
            if name.endswith("evidence-open"):
                p._open_rows.add(id(p.face.card.ending))
            p.render(force=True)
            if "detached" in name:
                p.detach((0, 0, 520, 860))
            path = out / f"{name}{'' if dark else '-light'}.png"
            save(p, path)
            downscale(path, int(p.root.bounds().size.width))
            assert not p.window.isVisible()
            written.append(path)
    return written


if __name__ == "__main__":
    for path in main(Path(sys.argv[1] if len(sys.argv) > 1 else "docs/panel"), sys.argv[2:]):
        print(path)
