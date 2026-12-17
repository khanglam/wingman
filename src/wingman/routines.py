"""Routines: small Python programs a model writes once and Wingman then runs at machine speed.

A slow model cannot decide every move of a loop (a game, a queue of items, a form per row) in time, but it can
write the loop. A routine is `def run(w): ...` using only the World API (wingman/world.py). It runs in a
restricted interpreter: no imports, no files, no network, no access to Python internals. It can only read the
screen and act through the World, which keeps the safety gate and the kill switch in force.

The code is checked before it runs (validate) and gets a namespace with a few safe builtins and an API object
that exposes nothing but the skill API. Halt (stop, speech, budgets) cannot be caught or swallowed: handlers may
only name built-in Exception classes, those names cannot be rebound, and finally/with are not allowed. A line
counter stops Python loops that never touch the World. Not covered: one C-level call that runs for a long time
(a huge string method call, a pathological regex) cannot be interrupted in-process.
"""

from __future__ import annotations

import ast
import builtins
import collections
import itertools
import math
import random
import re
import sys
import time
from dataclasses import dataclass
from types import SimpleNamespace

from wingman.world import Finished, Halt, World

FILENAME = "<routine>"
MAX_CODE_CHARS = 20_000
CHECK_EVERY_LINES = 200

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
Also: el.role ("Button", "TextField", "StaticText", "Link", "CheckBox", ...), el.x, el.y (centre), el.w, el.h.
(el.label and el.value are the two parts el.text comes from; you rarely need them.)

w.find(role=None, text=None) -> list of elements, in reading order
                                     role: exact; text: case-insensitive part of el.text; text="" = shows no text
w.look() -> every element on screen now
w.has_text("X wins") -> bool         True if any element's text contains it (case-insensitive). ONLY with a text
                                     shown in SCREEN NOW or quoted in the request; for an end state you have not
                                     seen, compare the elements themselves (no "" squares left, a line of 3 marks)
w.texts() -> list of str             every text on screen
w.click(el) / w.double_click(el)     -> True if it was carried out
w.type("text", el=None)              types into el (or wherever the cursor is); "\\n" presses Return
w.key("return")                      also "esc", "tab", "space", "delete", arrows, "cmd+n", "cmd+shift+t"
w.scroll(dy, el=None)                negative = down
w.select(el, "Medium")               choose an option in a pop-up menu or drop-down
w.adjust(el, 3)                      move a slider or stepper by steps (negative = down)
w.key_down("left") / w.key_up("left")  hold and release a key (games); held keys are released when it ends
w.click_at(x, y)                     click at a screen point: uses your real cursor briefly; only for things with
                                     no element (a canvas, a game board)
w.window() -> (x, y, w, h)           the app's window, in the same screen points as el.x / el.y
w.pixel(x, y) -> (r, g, b)           colour at a screen point, captured fresh on every call
w.pixels(x, y, w, h) -> grid         grid.at(x, y) -> (r, g, b); grid.find_color((r, g, b)) -> [(x, y), ...];
                                     grid.box((r, g, b)) -> (x, y, w, h) or None. Colours come as the display
                                     shows them (pure red may read (234, 51, 35)): these match within tol=60
A pixel-reading loop runs well at 20-30 Hz: w.wait(0.03) to w.wait(0.05) per round.
w.open_app("Notes") / w.open_url("https://...")
w.wait(seconds)
w.wait_change(timeout=3) -> bool     waits until the screen changes (compared with your last read, or with just
                                     before your last action), then until it is still; False if nothing changed
w.wait_for("text", timeout=5) -> bool
w.note("what I see")                 write down what you observe (helps fix the program if it fails)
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

    __slots__ = ("_world", "_closed", "_lines")

    def __init__(self, world: World):
        self._world = world
        self._closed = False
        self._lines = 0  # lines run since the routine last used the World (see run_routine's tracer)

    def _call(self, name: str, *args, **kwargs):
        if self._closed:
            raise Halt("the routine has ended")
        self._lines = 0
        try:
            return getattr(self._world, name)(*args, **kwargs)
        except (Halt, Finished):
            raise
        except Exception as e:  # noqa: BLE001 - re-raised without Wingman's objects attached
            raise RuntimeError(f"{type(e).__name__}: {e}") from None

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
    def type(self, text, el=None): return self._call("type", text, el)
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


def run_routine(code: str, world: World, max_lines: int = 5_000_000) -> RoutineResult:
    """Validate and run a routine against `world`. Never raises for anything the routine does."""
    started = world.clock()

    def result(success: bool, summary: str, error: str = "", halted: bool = False) -> RoutineResult:
        return RoutineResult(success, summary, error, halted, world.actions, world.clock() - started)

    try:
        tree = validate(code)
    except RoutineError as e:
        return result(False, "", f"invalid routine: {e}")
    api = RoutineAPI(world)
    namespace = restricted_namespace(api)
    def tracer(frame, event, arg):
        # Counts lines run since the routine last used the World, so a loop that never touches it is stopped
        # while a routine that keeps working can run for hours. Also checks stop/speech every few lines.
        if frame.f_code.co_filename != FILENAME:
            return None
        if event == "line":
            world.line = frame.f_lineno
            api._lines += 1
            if api._lines % CHECK_EVERY_LINES == 0:
                if api._lines > max_lines:
                    raise Halt("stalled: the routine looped without using the screen", by_user=False)
                world.check()
        return tracer

    previous = sys.gettrace()
    sys.settrace(tracer)  # also while the top level runs: it could loop too
    try:
        try:
            exec(compile(tree, FILENAME, "exec"), namespace)  # noqa: S102 - validated, restricted namespace
            run = namespace["run"]
        except (Halt, Finished):
            raise
        except Exception as e:  # noqa: BLE001 - top-level code of the routine failed
            return result(False, "", f"{type(e).__name__} while loading: {e}{_where(e)}")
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
        r = result(False, "", f"{type(e).__name__}: {e}{_where(e)}")
        r.line = _line(e)
        return r
    finally:
        sys.settrace(previous)
        api._closed = True  # a function the routine left behind must not act later
        world.release_keys()  # a held key must never outlive the routine, however it ended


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
