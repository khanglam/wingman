"""Routines: small Python programs a model writes once and Wingman then runs at machine speed.

A slow model cannot decide every move of a loop (a game, a queue of items, a form per row) in time, but it can
write the loop. A routine is `def run(w): ...` using only the World API (wingman/world.py). It runs in a
restricted interpreter: no imports, no files, no network, no access to Python internals. It can only read the
screen and act through the World, which keeps the safety gate and the kill switch in force.

The code is checked before it runs (validate) and gets a namespace with a few safe builtins and an API object
that exposes nothing but the skill API. Halt (stop, speech, budgets) cannot be caught or swallowed: handlers may
only name built-in Exception classes, those names cannot be rebound, and finally/with are not allowed. A
watchdog thread stops a routine that must stop (you, a budget, a stall, or computing too long without reading the
screen) at no cost to the routine itself: no tracing. Not covered: one C-level call that runs for a long time (a
huge string method call, a pathological regex) cannot be interrupted in-process.
"""

from __future__ import annotations

import ast
import builtins
import collections
import ctypes
import difflib
import itertools
import math
import random
import re
import sys
import threading
import time
from dataclasses import dataclass
from types import SimpleNamespace

from wingman.world import Finished, Halt, World

FILENAME = "<routine>"
MAX_CODE_CHARS = 20_000
WATCH_EVERY = 0.05  # s: how often the watchdog looks
RESEND_AFTER = 0.2  # s: an asynchronous halt not delivered by then is sent again

FORBIDDEN_NAMES = {
    "eval", "exec", "compile", "open", "input", "breakpoint", "getattr", "setattr", "delattr", "globals", "locals",
    "vars", "dir", "type", "object", "super", "memoryview", "help", "exit", "quit", "classmethod", "staticmethod",
    "property", "BaseException", "KeyboardInterrupt", "SystemExit", "GeneratorExit",
}
CATCHABLE = (
    "Exception", "ValueError", "KeyError", "IndexError", "TypeError", "RuntimeError", "StopIteration",
    "ZeroDivisionError", "AttributeError", "LookupError", "ArithmeticError", "OverflowError", "NameError",
)
SAFE_BUILTINS = (
    "len", "range", "enumerate", "zip", "map", "filter", "sorted", "reversed", "min", "max", "sum", "abs", "round",
    "all", "any", "list", "dict", "set", "frozenset", "tuple", "str", "int", "float", "bool", "isinstance", "repr",
    "divmod", "pow", "chr", "ord", "iter", "next", "slice", "hash", "callable", "format", "__build_class__",
) + CATCHABLE
FORBIDDEN_NODES = (ast.Import, ast.ImportFrom, ast.AsyncFunctionDef, ast.AsyncFor, ast.AsyncWith, ast.Await,
                   ast.Global, ast.Nonlocal, ast.With, ast.Match, ast.TryStar)
# Attributes that reach Python internals without a leading underscore: str.format walks attributes inside its
# template ("{0.__class__}"), frames/generators/tracebacks lead to other modules' globals, mro() to object,
# AttributeError.obj to whatever object raised it.
FORBIDDEN_ATTRS = {"format", "format_map", "mro", "obj"}
FORBIDDEN_ATTR_PREFIXES = ("_", "gi_", "cr_", "ag_", "f_", "tb_", "co_")
# Methods a routine's own classes may define. Anything else (__del__ runs after the routine, __exit__,
# __init_subclass__, ...) is code that runs outside the routine's control flow.
ALLOWED_DUNDERS = {
    "__init__", "__repr__", "__str__", "__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__", "__hash__",
    "__len__", "__bool__", "__iter__", "__next__", "__contains__", "__getitem__", "__setitem__",
}

API_DOC = """\
Every element has el.text: the words it shows ("" when it shows none). Read and compare el.text, nothing else.
Also: el.role ("Button", "TextField", "StaticText", "Link", "CheckBox", ...), el.x, el.y (centre), el.w, el.h,
el.enabled (False while it is greyed out: a Start button that cannot be pressed yet).
Elements are plain data with no methods: act on them through w (w.click(el), w.type("hi", el)).
(el.label and el.value are the two parts el.text comes from; you rarely need them.)

w.find(role=None, text=None) -> list of elements, in reading order
                                     role: exact; text: case-insensitive part of el.text; text="" = shows no text
w.look() -> every element on screen now
w.has_text("X wins") -> bool         True if any element's text contains it (case-insensitive). ONLY with a text
                                     shown in SCREEN NOW or quoted in the request; for an end state you have not
                                     seen, compare the elements themselves (no "" squares left, a line of 3 marks)
w.texts() -> list of str             every text on screen
w.click(el) / w.double_click(el)     -> True if it was carried out; False when the element is disabled
w.type("text", el=None)              types into el, replacing what is in it (append=True adds to it), or
                                     wherever the cursor is; "\\n" presses Return
w.key("return")                      also "esc", "tab", "space", "delete", arrows, "cmd+n", "cmd+shift+t"
w.scroll(dy, el=None)                negative = down
w.select(el, "Medium")               choose an option in a pop-up menu or drop-down
w.adjust(el, 3)                      move a slider or stepper by steps (negative = down)
w.key_down("left") / w.key_up("left")  hold and release a key (games); held keys are released when it ends
w.click_at(x, y)                     click at a screen point: uses your real cursor briefly; only for things with
                                     no element (a canvas, a game board)
w.window() -> (x, y, w, h)           the app's window, in the same screen points as el.x / el.y
w.pixel(x, y) -> (r, g, b)           colour at a screen point, captured fresh on every call
w.pixels(x, y, w, h) -> grid         grid.box("red") -> (x, y, w, h) or None; grid.centroid("green") /
                                     grid.lowest(c) / grid.highest(c) -> (x, y) or None; grid.count(c);
                                     grid.find_color(c) -> [(x, y), ...]; grid.at(x, y) -> (r, g, b).
                                     c = a colour name (red, orange, yellow, green, cyan, blue, purple, pink,
                                     white, black, grey: any shade counts), or (r, g, b) for an exact colour
                                     (within tol=60), or a list of them. Each search is one fast scan
Real-time loops (games): find the canvas and its position once, before the loop. In the loop read pixels every
round, one search per colour, and elements rarely (the end text about once a second). Keys reach the app without
clicking the canvas. Aim for 20-30 rounds a second: w.wait(0.03) to w.wait(0.05) per round.
w.open_app("Notes") / w.open_url("https://...")
w.wait(seconds)
w.wait_change(timeout=3) -> bool     waits until the screen changes (compared with your last read, or with just
                                     before your last action), then until it is still; False if nothing changed
w.wait_for("text", timeout=5) -> bool
w.note("what I see")                 write down what you observe (helps fix the program if it fails)
w.score(12, "catches")               the number this run achieved, as the screen shows it (higher is better)
w.progress("why")                    say it is progressing when the screen does not show it (else 8 actions that
                                     change nothing, or 20 s of an unchanged screen, stop it as stalled)
w.done("what the screen shows")      end successfully; ONLY when the screen shows the goal is reached
w.fail("why")                        end unsuccessfully
w.memory                             a dict saved between runs of this program
w.app() -> name of the app;  w.describe() -> the screen as text, one element per line

Elements are snapshots: after any action call w.find()/w.look() again to see the new state.
Available without import: math, random, re, itertools, collections, time.sleep/time.time, and the usual
builtins (len, range, sorted, min, max, sum, enumerate, zip, any, all, list, dict, set, tuple, str, int, float,
round, abs, print). Not allowed: import, open, files, network, names or attributes starting with "_",
str.format (use f-strings), "with", "finally", bare "except:" (write "except Exception:")."""


class RoutineError(Exception):
    """The routine's code is not acceptable (syntax, forbidden construct, no run function)."""


@dataclass
class RoutineResult:
    success: bool
    summary: str
    error: str = ""       # why it stopped, when it did not end itself: an exception, a budget, an interruption
    halted: bool = False  # stopped from outside (you, or a budget); not the routine's fault unless a budget
    actions: int = 0
    seconds: float = 0.0
    line: int | None = None  # where it stopped: the w.fail() call, or the line that raised
    gave_up: bool = False    # it ended itself with w.fail()

    @property
    def ended(self) -> str:
        """How it ended: done, gave up, stalled, budget, stopped (by you) or error."""
        if self.success:
            return "done"
        if self.gave_up:
            return "gave up"
        if self.error.startswith(("stalled", "budget")):
            return self.error.split(":")[0]
        if self.error.startswith("not getting anywhere"):
            return "not progressing"
        return "stopped" if self.halted else "error"

    def problem(self) -> str:
        """Why it did not succeed, in the words a repair needs."""
        where = f" at line {self.line}" if self.line else ""
        if self.gave_up:
            return f"your program gave up{where} with: {self.summary}"
        return self.error or self.summary or "it did not finish"


def extract_code(reply: str) -> str:
    """The Python code in a model's reply: the fenced block that defines run (else the largest), a block whose
    closing fence is missing (the reply was cut off), or the whole reply."""
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.DOTALL)
    blocks = re.findall(r"```[ \t]*(?:python|py|python3)?[ \t]*\n(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE)
    if not blocks:
        cut = re.search(r"```[ \t]*(?:python|py|python3)?[ \t]*\n(.*)$", reply, flags=re.DOTALL | re.IGNORECASE)
        blocks = [cut.group(1)] if cut else [reply]
    with_run = [b for b in blocks if re.search(r"^def run\(", b, flags=re.MULTILINE)]
    code = max(with_run or blocks, key=len)
    return code.strip() + "\n"


# What the namespace already provides, per module (restricted_namespace): imports of these are dropped, not refused.
PROVIDED = {
    "math": {n for n in dir(math) if not n.startswith("_")} - {"factorial", "comb", "perm"},
    "random": {"random", "choice", "randint", "shuffle", "sample", "uniform", "randrange"},
    "re": {"search", "match", "fullmatch", "findall", "sub", "split", "IGNORECASE", "I"},
    "itertools": {"product", "permutations", "combinations", "chain", "islice", "groupby", "accumulate"},
    "collections": {"Counter", "defaultdict", "deque"},
    "time": {"sleep", "time", "monotonic"},
}


def drop_provided_imports(code: str) -> tuple[str, list[str]]:
    """(code, what was dropped): `import random`, `from collections import Counter` and the like name what the
    routine already has, so they are removed (or turned into a plain assignment for an alias) instead of refusing
    the program. Any other import is left for validate() to refuse. Line numbers stay as they were."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code, []
    lines, dropped = code.split("\n"), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if not all(a.name in PROVIDED for a in node.names):
                continue
            new = [f"{a.asname} = {a.name}" for a in node.names if a.asname and a.asname != a.name]
        elif isinstance(node, ast.ImportFrom):
            names = PROVIDED.get(node.module or "", set())
            if node.level or not all(a.name in names for a in node.names):
                continue
            new = [f"{a.asname or a.name} = {node.module}.{a.name}" for a in node.names]
        else:
            continue
        first, last = node.lineno - 1, node.end_lineno - 1
        indent = lines[first][:len(lines[first]) - len(lines[first].lstrip())]
        dropped.append(" ".join(" ".join(lines[first:last + 1]).split()))
        lines[first] = indent + ("; ".join(new) if new else "pass")
        for i in range(first + 1, last + 1):
            lines[i] = ""
    return "\n".join(lines), dropped


def validate(code: str) -> ast.Module:
    if len(code) > MAX_CODE_CHARS:
        raise RoutineError(f"routine is too long ({len(code)} characters, limit {MAX_CODE_CHARS})")
    try:
        tree = ast.parse(code, FILENAME)
    except SyntaxError as e:
        raise RoutineError(f"syntax error on line {e.lineno}: {e.msg}") from None
    for node in ast.walk(tree):
        problem = node_problem(node)
        if problem:
            raise RoutineError(f"line {getattr(node, 'lineno', '?')}: {problem}")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
        raise RoutineError("the routine must define a top-level function: def run(w):")
    return tree


def node_problem(node: ast.AST) -> str | None:
    """Why one syntax node is not allowed in a routine (or a watcher's check), or None."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return "import is not allowed (math, random, re, itertools, collections and time are already available)"
    if isinstance(node, FORBIDDEN_NODES):
        return f"{type(node).__name__} is not allowed"
    if isinstance(node, ast.Try) and node.finalbody:
        return "'finally' is not allowed"
    if isinstance(node, ast.Attribute) and (node.attr in FORBIDDEN_ATTRS
                                            or node.attr.startswith(FORBIDDEN_ATTR_PREFIXES)):
        return f"attribute {node.attr!r} is not allowed" + (" (use f-strings)" if node.attr == "format" else "")
    if isinstance(node, ast.Name):
        if node.id.startswith("__") or node.id in FORBIDDEN_NAMES:
            return f"{node.id!r} is not allowed"
        if not isinstance(node.ctx, ast.Load) and node.id in CATCHABLE:
            return f"{node.id!r} cannot be reassigned"
    if isinstance(node, ast.arg) and (node.arg.startswith("__") or node.arg in CATCHABLE):
        return f"parameter name {node.arg!r} is not allowed"
    if isinstance(node, ast.ExceptHandler):
        if node.type is None:
            return "bare 'except:' is not allowed, write 'except Exception:'"
        names = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
        if not all(isinstance(n, ast.Name) and n.id in CATCHABLE for n in names):
            return f"'except' may only name built-in errors: {', '.join(CATCHABLE)}"
        if node.name and (node.name.startswith("__") or node.name in CATCHABLE):
            return f"'as {node.name}' is not allowed"
    if isinstance(node, ast.FunctionDef) and node.name.startswith("__") and node.name not in ALLOWED_DUNDERS:
        return f"method {node.name!r} is not allowed"
    if isinstance(node, ast.ClassDef) and (node.keywords or node.name in CATCHABLE or node.name.startswith("__")):
        return f"class {node.name!r}: metaclasses and these names are not allowed"
    return None


class RoutineAPI:
    """The `w` a routine gets: the World's skill API and nothing else. The World itself would hand out its
    runner (the safety gate's settings), its cancel event and its budget. Errors from inside Wingman reach the
    routine as plain RuntimeErrors, so they carry no references to Wingman's objects."""

    __slots__ = ("_world", "_closed", "_lock", "_in_world", "_left_world", "_left_real", "_halting")

    def __init__(self, world: World):
        self._world = world
        self._closed = False
        self._lock = threading.Lock()   # the watchdog delivers a halt only while the routine is in its own code
        self._in_world = False
        self._left_world = world.clock()  # when the routine last came back from a World call (World's clock)
        self._left_real = time.monotonic()  # ... in real time: computing is measured in real seconds
        self._halting: Halt | None = None  # a halt the watchdog has sent: raised here before any World call

    def _call(self, name: str, *args, **kwargs):
        if self._closed:
            raise Halt("the routine has ended")
        with self._lock:
            if self._halting is not None:  # sent but not landed yet: never enter the World after that
                raise self._halting
            self._in_world = True
        world = self._world
        computed = world.clock() - self._left_world
        if computed > 0.5:
            world.credit(computed)  # thinking is not the screen standing still
        frame = sys._getframe(2)
        while frame is not None and frame.f_code.co_filename != FILENAME:
            frame = frame.f_back
        if frame is not None:
            world.line = frame.f_lineno
        try:
            return getattr(world, name)(*args, **kwargs)
        except (Halt, Finished):
            raise
        except Exception as e:  # noqa: BLE001 - re-raised without Wingman's objects attached
            raise RuntimeError(f"{type(e).__name__}: {e}") from None
        finally:
            with self._lock:
                self._in_world = False
                self._left_world, self._left_real = world.clock(), time.monotonic()

    def look(self): return self._call("look")
    def find(self, role=None, text=None, label=None, value=None):
        return self._call("find", role, text, label, value)
    def texts(self): return self._call("texts")
    def has_text(self, text): return self._call("has_text", text)
    def app(self): return self._call("app")
    def describe(self, limit=150): return self._call("describe", limit)
    def wait_change(self, timeout=3.0, settle=0.3): return self._call("wait_change", timeout, settle)
    def wait_for(self, text, timeout=5.0): return self._call("wait_for", text, timeout)
    def click(self, el): return self._call("click", el)
    def double_click(self, el): return self._call("double_click", el)
    def type(self, text, el=None, append=False): return self._call("type", text, el, append)
    def key(self, keys): return self._call("key", keys)
    def scroll(self, dy, el=None): return self._call("scroll", dy, el)
    def open_app(self, name): return self._call("open_app", name)
    def open_url(self, url): return self._call("open_url", url)
    def wait(self, seconds=0.5): return self._call("wait", seconds)
    def say(self, text): return self._call("say", text)
    def select(self, el, option): return self._call("select", el, option)
    def adjust(self, el, steps): return self._call("adjust", el, steps)
    def key_down(self, keys): return self._call("key_down", keys)
    def key_up(self, keys): return self._call("key_up", keys)
    def click_at(self, x, y, button="left", count=1): return self._call("click_at", x, y, button, count)
    def window(self): return self._call("window")
    def pixel(self, x, y): return self._call("pixel", x, y)
    def pixels(self, x, y, w, h): return self._call("pixels", x, y, w, h)
    def note(self, text): return self._call("note", text)
    def score(self, value, what="score"): return self._call("score", value, what)
    def progress(self, reason=""): return self._call("progress", reason)
    def done(self, summary="done"): return self._call("done", summary)
    def fail(self, reason="could not finish"): return self._call("fail", reason)

    @property
    def memory(self) -> dict:
        return self._world.memory


def restricted_namespace(api) -> dict:
    """The globals model-written code runs with: `api` behind print/time.sleep, safe builtins, a few modules."""
    rng = random.Random()
    safe_builtins = {name: getattr(builtins, name) for name in SAFE_BUILTINS}
    safe_builtins["print"] = lambda *a, **k: api.note(" ".join(str(x) for x in a))
    slow_math = {"factorial", "comb", "perm"}  # one call with a big number runs in C and cannot be stopped
    return {
        "__builtins__": safe_builtins,
        "__name__": "routine",
        "math": SimpleNamespace(**{n: getattr(math, n) for n in dir(math)
                                   if not n.startswith("_") and n not in slow_math}),
        "random": SimpleNamespace(random=rng.random, choice=rng.choice, randint=rng.randint, shuffle=rng.shuffle,
                                  sample=rng.sample, uniform=rng.uniform, randrange=rng.randrange),
        "re": SimpleNamespace(search=re.search, match=re.match, fullmatch=re.fullmatch, findall=re.findall,
                              sub=re.sub, split=re.split, IGNORECASE=re.IGNORECASE, I=re.I),
        "itertools": SimpleNamespace(product=itertools.product, permutations=itertools.permutations,
                                     combinations=itertools.combinations, chain=itertools.chain,
                                     islice=itertools.islice, groupby=itertools.groupby,
                                     accumulate=itertools.accumulate),
        "collections": SimpleNamespace(Counter=collections.Counter, defaultdict=collections.defaultdict,
                                       deque=collections.deque),
        "time": SimpleNamespace(sleep=api.wait, time=time.time, monotonic=time.monotonic),
    }


def _routine_line(thread_id: int) -> int | None:
    """The line the routine's thread is running now (its innermost routine frame), without tracing."""
    frame = sys._current_frames().get(thread_id)
    while frame is not None and frame.f_code.co_filename != FILENAME:
        frame = frame.f_back
    return frame.f_lineno if frame is not None else None


def _async_raise(thread_id: int, exc_type) -> None:
    ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread_id),
                                               ctypes.py_object(exc_type) if exc_type is not None else None)


def _halt_type(halt: Halt) -> type:
    """An exception class that, raised with no arguments (as an asynchronous exception is), is this halt."""
    reason, by_user = str(halt), halt.by_user
    return type("Halt", (Halt,), {"__init__": lambda self, *a: Halt.__init__(self, reason, by_user)})


class _Watchdog:
    """Stops a running routine from outside, so the routine itself runs at full speed (no tracing). Every
    WATCH_EVERY seconds: stop / speech / Esc Esc, the budgets, and how long it has computed without reading the
    screen. While the routine is inside a World call the World stops it itself (its check()); while it is in its
    own code, the halt is raised in its thread asynchronously, and sent again until it lands."""

    def __init__(self, world: World, api: RoutineAPI, thread_id: int, compute_seconds: float):
        self.world, self.api, self.thread_id = world, api, thread_id
        self.compute_seconds = compute_seconds
        self.sent: Halt | None = None
        self.line: int | None = None  # where the routine was when it was halted from outside
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="wingman-routine-watchdog", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        with self.api._lock:
            self._stop.set()
        self._thread.join(1.0)

    def _due(self) -> Halt | None:
        try:
            self.world.check(idle=False)  # the idle rule is the World's, applied when the routine looks again
        except Halt as h:
            return h
        computed = time.monotonic() - self.api._left_real
        if self.compute_seconds and computed >= self.compute_seconds:
            line = self.line = _routine_line(self.thread_id)
            where = f" (last line: {line})" if line else ""
            return Halt(f"stalled: your program computed for {self.compute_seconds:g} s without reading the screen"
                        f"{where}. If it is searching all possibilities, limit the depth or remember results; if it "
                        "is waiting, call w.wait()", by_user=False)
        return None

    def _watch(self) -> None:
        last_sent = 0.0
        while not self._stop.wait(WATCH_EVERY):
            self.world.maybe_review()  # on a thread of its own: never blocks the routine
            with self.api._lock:
                if self._stop.is_set() or self.api._in_world:
                    continue  # in a World call: the World's own check() stops it there
                if self.sent is not None:
                    if time.monotonic() - last_sent >= RESEND_AFTER:  # not landed yet (e.g. inside a C call)
                        _async_raise(self.thread_id, _halt_type(self.sent))
                        last_sent = time.monotonic()
                    continue
            halt = self._due()
            if halt is None:
                continue
            with self.api._lock:
                if self._stop.is_set() or self.api._in_world:
                    continue
                if not str(halt).startswith("stalled: your program computed"):
                    self.line = _routine_line(self.thread_id) or self.line
                    if self.line:
                        self.world.line = self.line
                self.sent = self.api._halting = halt
                _async_raise(self.thread_id, _halt_type(halt))
                last_sent = time.monotonic()


def run_routine(code: str, world: World, compute_seconds: float | None = None) -> RoutineResult:
    """Validate and run a routine against `world`. Never raises for anything the routine does. compute_seconds:
    how long it may compute without reading the screen (default: the World's budget; 0 = unlimited)."""
    started = world.clock()

    def result(success: bool, summary: str, error: str = "", halted: bool = False) -> RoutineResult:
        return RoutineResult(success, summary, error, halted, world.actions, world.clock() - started)

    code, dropped = drop_provided_imports(code)
    for line in dropped:
        world.trace.append(f"dropped {line!r}: already available")
    try:
        tree = validate(code)
    except RoutineError as e:
        return result(False, "", f"invalid routine: {e}")
    api = RoutineAPI(world)
    namespace = restricted_namespace(api)
    limit = getattr(world.budget, "compute_seconds", 30.0) if compute_seconds is None else compute_seconds
    thread_id = threading.get_ident()
    dog = _Watchdog(world, api, thread_id, limit)
    outcome: RoutineResult | None = None
    try:
        try:
            dog.start()  # also while the top level runs: it could loop too
            outcome = _run(tree, namespace, api, result)
        finally:
            dog.stop()
            _async_raise(thread_id, None)  # a halt sent just as the routine ended must not land in Wingman
    except Halt as h:  # it landed in the moment between the routine's end and the line above
        outcome = outcome or result(False, "", str(h), halted=h.by_user)
    finally:
        api._closed = True  # a function the routine left behind must not act later
        world.release_keys()  # a held key must never outlive the routine, however it ended
    if dog.sent is not None and dog.line and not outcome.success:
        outcome.line = dog.line
    elif outcome.line is None and not outcome.success and outcome.error.startswith(("stalled", "budget")):
        outcome.line = world.line
    return outcome


def _run(tree: ast.Module, namespace: dict, api: RoutineAPI, result) -> RoutineResult:
    try:
        try:
            exec(compile(tree, FILENAME, "exec"), namespace)  # noqa: S102 - validated, restricted namespace
            run = namespace["run"]
        except (Halt, Finished):
            raise
        except Exception as e:  # noqa: BLE001 - top-level code of the routine failed
            return result(False, "", f"{type(e).__name__} while loading: {e}{_where(e)}{misuse_hint(e)}")
        run(api)
        return result(False, "", "the routine returned without calling w.done() or w.fail()")
    except Finished as f:
        r = result(f.success, f.summary)
        r.gave_up, r.line = not f.success, _line(f)
        return r
    except Halt as h:
        return result(False, "", str(h), halted=h.by_user)
    except RecursionError:
        return result(False, "", "RecursionError: the routine recursed too deeply")
    except Exception as e:  # noqa: BLE001 - reported to the author for repair
        r = result(False, "", f"{type(e).__name__}: {e}{_where(e)}{misuse_hint(e)}")
        r.line = _line(e)
        return r


EL_HINT = ("an element is one object with no methods: read el.text, el.role, el.x, el.y, el.w, el.h and act on it "
           "with w.click(el) or w.type(text, el); w.find(...) returns a list of them, so index the list, not the "
           "element")
LIST_HINT = ("w.find(...) and w.look() return a list of elements: take one from it (els[0], or loop over it) before "
             "reading .text or passing it to w.click")
GRID_HINT = ("a pixel grid is one object: grid.at(x, y), grid.box(c), grid.centroid(c), grid.lowest(c), "
             "grid.highest(c), grid.count(c), grid.find_color(c), grid.width, grid.height; c = (r, g, b) or a list")
EL_FIELDS = {"text", "role", "label", "value", "x", "y", "w", "h", "id", "enabled", "locator"}
_MISUSE = re.compile(r"'(\w+)' object (?:has no attribute '(\w+)'|is not (?:subscriptable|iterable|callable))")


def misuse_hint(e: BaseException) -> str:
    """How to use the object a routine misused, in one line the repair can act on ("" when the error alone says
    enough): an element indexed or given methods, a list read as if it were one element, an unknown w method."""
    m = _MISUSE.search(str(e))
    if not m:
        return ""
    kind, attr = m.group(1), m.group(2) or ""
    if kind == "El" and attr == "disabled":
        hint = "there is no el.disabled: read el.enabled (False while the element is greyed out)"
    elif kind == "El":
        hint = EL_HINT
    elif kind == "PixelGrid":
        hint = GRID_HINT
    elif kind == "list" and attr in EL_FIELDS:
        hint = LIST_HINT
    elif kind == "RoutineAPI" and attr:
        names = sorted(n for n in dir(RoutineAPI) if not n.startswith("_"))
        near = difflib.get_close_matches(attr, names, n=3, cutoff=0.4) or [n for n in names if n in attr][:3]
        hint = (f"w has no {attr}" + (f"; the nearest real methods: {', '.join(f'w.{n}()' for n in near)}" if near
                                      else "") + "; only the methods in the API exist")
    else:
        return ""
    return f". HOW TO FIX: {hint}"


def _line(e: BaseException) -> int | None:
    """The innermost line of the routine in the exception's traceback."""
    tb, line = e.__traceback__, None
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == FILENAME:
            line = tb.tb_lineno
        tb = tb.tb_next
    return line


def _where(e: BaseException) -> str:
    line = _line(e)
    return f" (line {line} of the routine)" if line else ""


_problem = node_problem  # older names, still imported elsewhere
_namespace = restricted_namespace
