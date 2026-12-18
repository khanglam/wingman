"""G3: no path around the write gate. Every action reaches the executor through ActionRunner.run (runner.py), where
the gate (live/yours.py) sits. This reads the whole of src/ and fails on any call to an executor or driver action
method, or to the raw macOS input calls, outside runner.py and the executor and its lanes, except the short list
below, each with why it may."""

import ast
import pathlib

SRC = pathlib.Path(__file__).parent.parent / "src" / "wingman"
# the modules that ARE the way actions are carried out
OWNERS = {"runner.py", "executor.py", "lanes.py"}
# executor / driver methods that act on an app (an attribute call with one of these names is checked)
ACTION_METHODS = {"execute", "click", "click_at", "double_click", "right_click", "key", "key_down", "key_up",
                  "key_event", "type", "type_text", "type_chars", "set_text", "set_attr", "select", "select_option",
                  "adjust", "scroll", "scroll_to", "drag", "menu", "ax_menu", "menu_item", "open_url", "open_app",
                  "press", "press_element", "perform", "hid_click", "hid_wheel", "hold", "release_all_keys"}
RAW_CALLS = {"AXUIElementPerformAction", "CGEventPost", "CGEventPostToPid", "CGEventPostToPSN",
             "AXUIElementSetAttributeValue"}
# (module, the call as written) -> why it may reach an app without ActionRunner.run
ALLOWED = {
    ("world.py", "ex.key_up"): "letting go of a held key on stop: changes nothing, must never wait for a question",
    ("live/engine_inputs.py", "self.runner.scroll_to"): "the runner itself (scroll_to: a scroll, never a change)",
    ("routines.py", "getattr(world, name)"): "a script's call of a World method; World sends each through the runner",
    ("bench/native.py", "mac.press"): "the bench harness clearing Calculator before a run, outside any task",
    ("bench/native.py", "AXUIElementPerformAction"): "the same harness press",
    ("etiquette.py", "AXUIElementPerformAction"): "AXRaise: bringing a window forward, nothing in it changes",
    ("perception.py", "AXUIElementSetAttributeValue"): "turning on an app's accessibility tree (Electron) to read it",
    ("live/app.py", "ptt.press"): "the talk key's own state, not an app",
    ("live/engine_inputs.py", "self.keep_awake.hold"): "keeping the Mac awake, not an app",
    ("live/popover.py", "event.type"): "reading an AppKit event's type",
    ("pixels.py", "select.select"): "the select() system call on a pipe",
    ("control.py", "self.key_event"): "the input watcher handling a key HE pressed (an event tap), not sending one",
}


def _calls():
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if rel in OWNERS:
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr in ACTION_METHODS:
                yield rel, ast.unparse(f), node.lineno
            elif isinstance(f, ast.Name) and f.id in RAW_CALLS:
                yield rel, f.id, node.lineno
            elif isinstance(f, ast.Call) and isinstance(f.func, ast.Name) and f.func.id == "getattr" and \
                    len(f.args) >= 2:
                name = f.args[1]
                if not isinstance(name, ast.Constant) or name.value in ACTION_METHODS:
                    yield rel, ast.unparse(f), node.lineno  # a method picked at run time: could be any of them


def test_no_action_reaches_the_executor_except_through_the_runner():
    offenders = [f"{rel}:{line}: {call}" for rel, call, line in _calls() if (rel, call) not in ALLOWED]
    assert offenders == [], "actions must go through ActionRunner.run (the write gate):\n" + "\n".join(offenders)


def test_every_allowed_exception_is_still_there_and_justified():
    seen = {(rel, call) for rel, call, _ in _calls()}
    assert set(ALLOWED) <= seen, f"stale entries: {set(ALLOWED) - seen}"
    assert all(why.strip() for why in ALLOWED.values())


def test_the_check_catches_a_direct_call(tmp_path, monkeypatch):
    """The scan itself: a planted direct executor call and a dynamic one are found."""
    pkg = tmp_path / "wingman"
    (pkg / "live").mkdir(parents=True)
    (pkg / "live" / "sneaky.py").write_text("def f(ex, k):\n    ex.key_down('a', pid=1)\n    getattr(ex, k)('a')\n")
    monkeypatch.setattr(__import__(__name__), "SRC", pkg)
    found = {(rel, call) for rel, call, _ in _calls()}
    assert ("live/sneaky.py", "ex.key_down") in found and ("live/sneaky.py", "getattr(ex, k)") in found


def test_held_keys_of_a_script_go_through_the_runner():
    """World.key_down / key_up (a game loop's held keys) are carried out by ActionRunner.run, so the gate sees them."""
    from fakes import FakeApp, make_world

    app = FakeApp(name="Game")
    w = make_world(app)
    ran = []
    real = w.runner.run
    w.runner.run = lambda action, obs, *a: ran.append(action.kind) or real(action, obs, *a)
    w.runner.executor.key_down = lambda keys, pid=None, ref=None: None
    w.runner.executor.key_up = lambda keys, pid=None, ref=None: None
    assert w.key_down("left") and w.key_up("left")
    assert ran == ["key_down", "key_up"]
