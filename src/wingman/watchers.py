"""Watchers: "tell me when X happens" and "when X happens, do Y".

A watcher is a small model-written check, `def check(w)`, that looks at one app and returns True (or a short
string saying what it saw) once the thing has happened. A background runner calls it every few seconds. It runs in
the routines' restricted interpreter, but read-only: its `w` can look, find, read texts and pixels, and nothing
else, so a watcher can never click, type or end a task. It never runs while the agent is acting, so it cannot slow
or disturb a task, and a check that keeps failing is switched off with its last error kept.

When a check fires, the user is notified (a macOS notification, optionally spoken) and, for "then do Y", the
request Y is handed to the agent. One JSON file per watcher under ~/.wingman/watchers/, as for skills.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Callable

from wingman import grounding
from wingman.author import AuthorError, screen_block
from wingman.routines import RoutineError, _namespace, _problem, extract_code
from wingman.skills import slugify
from wingman.world import Finished, Halt, World

FILENAME = "<watcher>"
MAX_CODE_CHARS = 8_000
MIN_INTERVAL = 1.0
DEFAULT_INTERVAL = 5.0
DEFAULT_COOLDOWN = 60.0
DISABLE_AFTER_ERRORS = 5
CHECK_MAX_LINES = 50_000
CHECK_TIME_LIMIT = 3.0
NOTIFY = "notify"
READ_CALLS = ("look", "find", "texts", "has_text", "app", "describe", "window", "pixel", "pixels", "note")
ACT_CALLS = ("click", "double_click", "type", "key", "scroll", "open_app", "open_url", "select", "adjust",
             "key_down", "key_up", "wait", "wait_change", "wait_for", "say", "progress", "done", "fail")


class NotAllowed(BaseException):
    """A check tried to act or wait. A BaseException so `except Exception` in the check cannot hide it."""


class _OutOfTime(BaseException):
    pass


# ---------------------------------------------------------------- the read-only view and running a check


class WatchView:
    """The `w` a check gets: the World's reading half and nothing else. Errors from inside Wingman reach the
    check as plain RuntimeErrors, so they carry no references to Wingman's objects."""

    __slots__ = ("_world", "_closed", "_deadline", "_clock")

    def __init__(self, world: World, deadline: float = float("inf"), clock: Callable[[], float] = time.monotonic):
        self._world = world
        self._closed = False
        self._deadline = deadline
        self._clock = clock

    def _call(self, name: str, *args):
        if self._closed:
            raise Halt("the check has ended")
        if self._clock() > self._deadline:
            raise _OutOfTime()
        try:
            return getattr(self._world, name)(*args)
        except (Halt, Finished, NotAllowed, _OutOfTime):
            raise
        except Exception as e:  # noqa: BLE001 - re-raised without Wingman's objects attached
            raise RuntimeError(f"{type(e).__name__}: {e}") from None

    def _refuse(self, name: str):
        hint = " Return now instead: the check is called again later." if name.startswith("wait") else ""
        raise NotAllowed(f"w.{name}() is not available in a watcher: a watcher only looks.{hint}")

    def look(self): return self._call("look")
    def find(self, role=None, text=None, label=None, value=None): return self._call("find", role, text, label, value)
    def texts(self): return self._call("texts")
    def has_text(self, text): return self._call("has_text", text)
    def app(self): return self._call("app")
    def describe(self, limit=150): return self._call("describe", limit)
    def window(self): return self._call("window")
    def pixel(self, x, y): return self._call("pixel", x, y)
    def pixels(self, x, y, w, h): return self._call("pixels", x, y, w, h)
    def note(self, text): return self._call("note", text)

    def click(self, *a, **k): self._refuse("click")
    def double_click(self, *a, **k): self._refuse("double_click")
    def type(self, *a, **k): self._refuse("type")
    def key(self, *a, **k): self._refuse("key")
    def scroll(self, *a, **k): self._refuse("scroll")
    def open_app(self, *a, **k): self._refuse("open_app")
    def open_url(self, *a, **k): self._refuse("open_url")
    def select(self, *a, **k): self._refuse("select")
    def adjust(self, *a, **k): self._refuse("adjust")
    def key_down(self, *a, **k): self._refuse("key_down")
    def key_up(self, *a, **k): self._refuse("key_up")
    def wait(self, *a, **k): self._refuse("wait")
    def wait_change(self, *a, **k): self._refuse("wait_change")
    def wait_for(self, *a, **k): self._refuse("wait_for")
    def say(self, *a, **k): self._refuse("say")
    def progress(self, *a, **k): self._refuse("progress")
    def done(self, *a, **k): self._refuse("done")
    def fail(self, *a, **k): self._refuse("fail")

    @property
    def memory(self) -> dict:
        return self._world.memory


def validate_check(code: str) -> ast.Module:
    """The routines' restrictions, plus: a top-level `def check(w):` that never calls an acting method on w."""
    if len(code) > MAX_CODE_CHARS:
        raise RoutineError(f"check is too long ({len(code)} characters, limit {MAX_CODE_CHARS})")
    try:
        tree = ast.parse(code, FILENAME)
    except SyntaxError as e:
        raise RoutineError(f"syntax error on line {e.lineno}: {e.msg}") from None
    for node in ast.walk(tree):
        problem = _problem(node)
        if problem:
            raise RoutineError(f"line {getattr(node, 'lineno', '?')}: {problem}")
    check = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "check"), None)
    if check is None or not check.args.args:
        raise RoutineError("the watcher must define a top-level function: def check(w):")
    w = check.args.args[0].arg
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and node.attr in ACT_CALLS and isinstance(node.value, ast.Name)
                and node.value.id == w):
            raise RoutineError(f"line {node.lineno}: {w}.{node.attr}() is not available in a watcher: it only "
                               "looks" + (" and returns; it is called again later" if node.attr.startswith("wait")
                                          else ""))
    return tree


@dataclass
class CheckResult:
    triggered: bool = False
    detail: str = ""   # what it saw: the string it returned, or ""
    error: str = ""    # why it did not give an answer
    seconds: float = 0.0
    notes: list[str] = field(default_factory=list)


def run_check(code: str, world: World, max_lines: int = CHECK_MAX_LINES, time_limit: float = CHECK_TIME_LIMIT,
              clock: Callable[[], float] = time.monotonic) -> CheckResult:
    """Validate and run a check once against `world`, read-only. Never raises for anything the check does."""
    started = clock()

    def result(**kw) -> CheckResult:
        return CheckResult(seconds=clock() - started, notes=list(world.notes), **kw)

    try:
        tree = validate_check(code)
    except RoutineError as e:
        return result(error=f"invalid check: {e}")
    view = WatchView(world, started + time_limit, clock)
    namespace = _namespace(view)  # time.sleep there maps to view.wait, which refuses
    lines = [0]

    def tracer(frame, event, arg):
        if frame.f_code.co_filename != FILENAME:
            return None
        if event == "line":
            lines[0] += 1
            if lines[0] > max_lines:
                raise _OutOfTime()
            if lines[0] % 200 == 0 and clock() - started > time_limit:
                raise _OutOfTime()
        return tracer

    previous = sys.gettrace()
    sys.settrace(tracer)
    try:
        exec(compile(tree, FILENAME, "exec"), namespace)  # noqa: S102 - validated, restricted namespace
        answer = namespace["check"](view)
    except _OutOfTime:
        return result(error=f"the check took too long (limit {time_limit:g}s / {max_lines} lines): it must look "
                            "once and return")
    except NotAllowed as e:
        return result(error=str(e))
    except Halt as h:
        return result(error=f"stopped: {h}")
    except Finished:
        return result(error="w.done()/w.fail() are not available in a watcher")
    except RecursionError:
        return result(error="RecursionError: the check recursed too deeply")
    except Exception as e:  # noqa: BLE001 - reported for repair, counted by the runner
        return result(error=f"{type(e).__name__}: {e}{_where(e)}")
    finally:
        sys.settrace(previous)
        view._closed = True
    detail = " ".join(answer.split())[:200] if isinstance(answer, str) else ""
    return result(triggered=bool(answer), detail=detail)


def _where(e: BaseException) -> str:
    tb, line = e.__traceback__, None
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == FILENAME:
            line = tb.tb_lineno
        tb = tb.tb_next
    return f" (line {line} of the check)" if line else ""


# ---------------------------------------------------------------- the record and its store


@dataclass
class Watcher:
    id: str
    description: str                 # the user's words: what to watch for
    app: str = ""                    # name, bundle id or pid as text; resolved by world_for when it runs
    code: str = ""
    interval: float = DEFAULT_INTERVAL
    on_trigger: str = NOTIFY         # "notify", or a request handed to the agent when it fires ("then do Y")
    once: bool = True                # switch off after firing; else fire again after `cooldown` seconds
    cooldown: float = DEFAULT_COOLDOWN
    enabled: bool = True
    created: float = 0.0
    last_checked: float | None = None
    last_fired: float | None = None
    fire_count: int = 0
    consecutive_errors: int = 0
    last_error: str = ""
    last_detail: str = ""
    disabled_reason: str = ""        # "fired" | "errors" | "by you"
    memory: dict = field(default_factory=dict)  # w.memory, kept between checks (e.g. a value to compare with)

    @property
    def then(self) -> str | None:
        return None if self.on_trigger == NOTIFY else self.on_trigger

    def due(self, now: float) -> bool:
        if not self.enabled:
            return False
        if self.last_fired is not None and not self.once and now - self.last_fired < self.cooldown:
            return False
        return self.last_checked is None or now - self.last_checked >= self.interval

    def summary(self) -> str:
        state = "on" if self.enabled else f"off ({self.disabled_reason or 'disabled'})"
        then = f" then: {self.then}" if self.then else ""
        return f"{self.id}: when {self.description}{then} [{self.app or 'any app'}, every {self.interval:g}s, {state}]"

    @classmethod
    def from_dict(cls, d: dict) -> "Watcher":
        known = {f.name for f in fields(cls)}
        w = cls(**{k: v for k, v in d.items() if k in known})
        if not w.id or not isinstance(w.description, str):
            raise ValueError(f"not a watcher: id={w.id!r}")
        return w


def clamp_interval(seconds: float | None) -> float:
    return max(MIN_INTERVAL, float(seconds)) if seconds is not None else DEFAULT_INTERVAL


class WatcherStore:
    """JSON files under home/watchers/. Changes go through `update`, which re-reads the file under a lock, so the
    runner saving a check result cannot undo a delete or an edit made meanwhile."""

    def __init__(self, home: Path):
        self.dir = Path(home) / "watchers"
        self._lock = threading.RLock()

    def _path(self, wid: str) -> Path:
        return self.dir / f"{wid}.json"

    def all(self) -> list[Watcher]:
        if not self.dir.exists():
            return []
        out = []
        for path in sorted(self.dir.glob("*.json")):
            try:
                out.append(Watcher.from_dict(json.loads(path.read_text())))
            except (OSError, ValueError, TypeError):
                continue  # a corrupt or foreign file must not take the other watchers down
        return out

    def get(self, wid: str) -> Watcher | None:
        try:
            return Watcher.from_dict(json.loads(self._path(wid).read_text()))
        except (OSError, ValueError, TypeError):
            return None

    def _write(self, w: Watcher) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        data = asdict(w)
        data["memory"] = json.loads(json.dumps(w.memory, default=str))  # checks may store anything
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=f".{w.id}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, indent=1)
            os.replace(tmp, self._path(w.id))
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def add(self, w: Watcher) -> Watcher:
        """Store a new watcher under a free id derived from its own (or its description)."""
        with self._lock:
            base = slugify(w.id or w.description)
            w.id, n = base, 1
            while self._path(w.id).exists():
                n += 1
                w.id = f"{base}_{n}"
            w.created = w.created or time.time()
            self._write(w)
            return w

    def save(self, w: Watcher) -> Watcher:
        with self._lock:
            self._write(w)
            return w

    def update(self, wid: str, change: Callable[[Watcher], None]) -> Watcher | None:
        """Apply `change` to the stored watcher and save it. None (nothing written) if it no longer exists."""
        with self._lock:
            w = self.get(wid)
            if w is None:
                return None
            change(w)
            self._write(w)
            return w

    def delete(self, wid: str) -> bool:
        with self._lock:
            path = self._path(wid)
            if not path.exists():
                return False
            path.unlink()
            return True

    def set_enabled(self, wid: str, enabled: bool) -> Watcher | None:
        def change(w: Watcher) -> None:
            w.enabled = enabled
            w.disabled_reason = "" if enabled else "by you"
            if enabled:
                w.consecutive_errors, w.last_error = 0, ""
        return self.update(wid, change)


# ---------------------------------------------------------------- the runner


class WatcherRunner:
    """One daemon thread that runs due checks. Everything it needs from the session is injected:

    world_for(app) -> World | None   a World on that app, None if it is not running (the check is skipped)
    notify(watcher, detail)          tell the user it fired
    submit(request)                  hand "then do Y" to the agent
    busy() -> bool                   the agent is acting: no check runs then
    """

    def __init__(self, store: WatcherStore, world_for: Callable[[str], World | None],
                 notify: Callable[[Watcher, str], None], submit: Callable[[str], None] = lambda request: None,
                 busy: Callable[[], bool] = lambda: False, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep, log: Callable[[str], None] = lambda _: None,
                 tick_every: float = 0.5, time_limit: float = CHECK_TIME_LIMIT, max_lines: int = CHECK_MAX_LINES):
        self.store = store
        self.world_for = world_for
        self.notify = notify
        self.submit = submit
        self.busy = busy
        self.clock = clock
        self.sleep = sleep
        self.log = log
        self.tick_every = tick_every
        self.time_limit = time_limit
        self.max_lines = max_lines
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "WatcherRunner":
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="wingman-watchers", daemon=True)
            self._thread.start()
        return self

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - one bad tick must not end watching
                self.log(f"(watchers: {e})")
            self.sleep(self.tick_every)

    def tick(self) -> list[Watcher]:
        """Run every due check once. Returns the watchers that fired."""
        fired = []
        for w in self.store.all():
            if self._stop.is_set() or self.busy():
                break
            if not w.due(self.clock()):
                continue
            after = self.check_one(w)
            if after is not None and after.last_fired is not None and after.fire_count > w.fire_count:
                fired.append(after)
        return fired

    def check_one(self, w: Watcher) -> Watcher | None:
        now = self.clock()
        try:
            world = self.world_for(w.app)
        except Exception as e:  # noqa: BLE001 - treated as "not available now"
            self.log(f"(watcher {w.id}: cannot read {w.app or 'the app'}: {e})")
            world = None
        if world is None:  # the app is not running: try again after the interval, it is not the check's fault
            return self.store.update(w.id, lambda s: setattr(s, "last_checked", now))
        world.memory = dict(w.memory)
        r = run_check(w.code, world, self.max_lines, self.time_limit)
        fire = r.triggered and not r.error
        detail = r.detail or w.description

        def apply(s: Watcher) -> None:
            s.last_checked = now
            s.memory = world.memory
            if r.error:
                s.consecutive_errors += 1
                s.last_error = r.error
                if s.consecutive_errors >= DISABLE_AFTER_ERRORS:
                    s.enabled, s.disabled_reason = False, "errors"
                return
            s.consecutive_errors = 0
            if fire:
                s.last_fired = now
                s.fire_count += 1
                s.last_detail = detail
                if s.once:
                    s.enabled, s.disabled_reason = False, "fired"

        after = self.store.update(w.id, apply)
        if after is None:
            return None  # deleted while its check ran: do nothing on its behalf
        if r.error:
            self.log(f"⚠️  watcher {w.id}: {r.error}" + (" — switched off after "
                     f"{DISABLE_AFTER_ERRORS} errors in a row" if not after.enabled else ""))
        if fire:
            self.log(f"🔔 {w.description}: {detail}")
            self._safely("notify", lambda: self.notify(after, detail))
            if after.then:
                self._safely("submit", lambda: self.submit(after.then))
        return after

    def _safely(self, label: str, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - a failed notification must not count against the check
            self.log(f"(watcher {label} failed: {e})")


# ---------------------------------------------------------------- writing a check

WATCH_API_DOC = """\
Every element has el.text: the words it shows ("" when it shows none). Read and compare el.text, nothing else.
Also: el.role ("Button", "TextField", "StaticText", "Link", "CheckBox", ...), el.x, el.y (centre), el.w, el.h.

w.find(role=None, text=None) -> list of elements, in reading order
                                     role: exact; text: case-insensitive part of el.text; text="" = shows no text
w.look() -> every element on screen now
w.has_text("Saved") -> bool          True if any element's text contains it (case-insensitive)
w.texts() -> list of str             every text on screen
w.window() -> (x, y, w, h)           the app's window, in the same screen points as el.x / el.y
w.pixel(x, y) -> (r, g, b)           colour at a screen point
w.pixels(x, y, w, h) -> grid         grid.at(x, y) -> (r, g, b); grid.find_color((r, g, b)) -> [(x, y), ...];
                                     grid.box((r, g, b)) -> (x, y, w, h) or None (colours match within tol=40)
w.memory                             a dict kept between calls (e.g. the value seen last time, to spot a change)
w.note("what I see")                 write down what you observe
w.app() -> name of the app;  w.describe() -> the screen as text, one element per line

There is no clicking, typing, keys, waiting or w.done(): the check only looks.
Available without import: math, re, itertools, collections and the usual builtins. Not allowed: import, open,
names or attributes starting with "_", str.format (use f-strings), "with", "finally", bare "except:"."""

WATCH_RULES = """Rules:
- Define def check(w): that looks at the screen ONCE and returns True when the thing has happened, else False.
  You may return a short string instead of True saying what you saw (e.g. "Download complete").
- Return quickly. No loops that wait, no sleeping: the check is called again a few seconds later.
- Read what elements show from el.text only. An element that shows nothing has el.text == "".
- Only test for texts that are in SCREEN NOW or quoted in the request. Never guess the wording of a message you
  have not seen. If you do not know what the screen will say, detect the state from the elements instead (e.g. the
  "Downloading 40%" text is gone, a number went above 100, a new row appeared).
- If the request is about something that will happen later, the check must return False on the screen as it is
  now.
- To spot a change, keep the earlier value in w.memory and compare.
- Reply with ONE ```python block and nothing else."""

WATCH_EXAMPLE = '''Example for a different request ("tell me when the upload finishes"; the screen shows a StaticText
text="Uploading 3 of 12 files"):
```python
def check(w):
    if w.find(text="Uploading"):
        return False
    w.note("no Uploading text any more")
    return "the upload is no longer in progress"
```'''

WATCH_SYSTEM = f"""You write a tiny Python check that watches a Mac app for something the user is waiting for.
It is called every few seconds with `w`, a read-only view of the app's screen. Use only this API:

{WATCH_API_DOC}

{WATCH_RULES}

{WATCH_EXAMPLE}"""

WATCH_REPAIR_SYSTEM = WATCH_SYSTEM + """

You are fixing a check that cannot be used yet. Find the cause in the problem and the screen, change what caused
it (do not return the same check) and reply with the whole corrected check."""

# Words that make a request about something that has not happened yet ("tell me when it FINISHES").
_CHANGE_WORDS = re.compile(
    r"\b(finish\w*|complet\w*|done|end\w*|stop\w*|start\w*|begin\w*|appear\w*|arriv\w*|show\w* up|come\w* in|"
    r"chang\w*|becom\w*|turn\w*|goes|go|gets?|new|replies|reply|respond\w*|ready|load\w*|drops?|rises?|"
    r"increas\w*|decreas\w*|updat\w*|fails?|crash\w*|disappear\w*|gone|available|back)\b", re.IGNORECASE)


def describes_future_event(description: str) -> bool:
    return bool(_CHANGE_WORDS.search(description))


def write_watcher_prompt(description: str, screen_text: str, app: str) -> str:
    return f"REQUEST: tell me when {description}\n\n{screen_block(app, screen_text)}\n\nWrite the check."


def repair_watcher_prompt(description: str, code: str, problem: str, screen_text: str, app: str,
                          facts: str = "") -> str:
    numbered = "\n".join(f"{i:>3}| {line}" for i, line in enumerate(code.rstrip("\n").split("\n"), start=1))
    parts = [f"REQUEST: tell me when {description}", f"YOUR CHECK:\n{numbered}", f"PROBLEM: {problem}"]
    if facts:
        parts.append(facts)
    parts += [screen_block(app, screen_text), "Reply with the whole corrected check."]
    return "\n\n".join(parts)


def _check_code(reply: str) -> str:
    code = extract_code(reply)
    if not re.search(r"^def check\(", code, flags=re.MULTILINE):
        raise AuthorError("the reply contained no `def check(w):` function")
    return code


def write_watcher(client, description: str, screen_text: str, app: str = "") -> str:
    return _check_code(client.complete(WATCH_SYSTEM, write_watcher_prompt(description, screen_text, app)))


def repair_watcher(client, description: str, code: str, problem: str, screen_text: str, app: str = "",
                   facts: str = "") -> str:
    return _check_code(client.complete(WATCH_REPAIR_SYSTEM,
                                       repair_watcher_prompt(description, code, problem, screen_text, app, facts)))


def ungrounded(code: str, labels, values, description: str) -> list[str]:
    """Texts the check compares with the screen that are neither on the screen now nor in the request. Stricter
    than grounding.precheck: for a watcher, a guessed message (has_text("Download complete")) is the usual bug."""
    told = description.lower()
    out = []
    for lit in grounding.screen_literals(code):
        if grounding.found(lit, labels, values) or lit.text.lower() in told:
            continue
        problem = f'line {lit.line} looks for "{lit.text}", which is not on the screen now and not in the request'
        if problem not in out:
            out.append(problem)
    return out


@dataclass
class Creation:
    watcher: Watcher | None = None
    problem: str = ""             # why no watcher was made
    true_now: bool = False        # the saved check already returns true: it fires on its first run
    attempts: list[str] = field(default_factory=list)  # each attempt's problem ("" = accepted)


def create_watcher(description: str, then: str | None, app: str, *, coder, world_for: Callable[[str], World | None],
                   store: WatcherStore, interval: float | None = None, once: bool = True,
                   cooldown: float = DEFAULT_COOLDOWN, future: bool | None = None, repairs: int = 1,
                   log: Callable[[str], None] = lambda _: None) -> Creation:
    """Have the coder write a check for `description` on `app`, try it once at once, repair it (`repairs` rounds)
    if it fails, or looks for texts it cannot know, or is already true for something that has not happened yet
    (`future`; None = judged from the wording), then save it. The agent is not acting while this runs."""
    out = Creation()
    future = describes_future_event(description) if future is None else future
    code, problem = None, ""
    for attempt in range(1 + max(0, repairs)):
        look = world_for(app)
        if look is None:
            out.problem = f"{app or 'the app'} is not running, so I cannot see what to watch"
            return out
        screen, app_name = look.describe(), look.app()
        try:
            if code is None:
                code = write_watcher(coder, description, screen, app_name)
            else:
                facts = grounding.check(code, look.seen_labels, look.seen_values).report()
                code = repair_watcher(coder, description, code, problem, screen, app_name, facts)
        except AuthorError as e:
            problem = f"{e}. Reply with one ```python block that defines def check(w):"
            out.attempts.append(problem)
            continue
        except Exception as e:  # noqa: BLE001 - a model failure ends this, not the caller
            out.problem = f"the coder model did not answer ({e})"
            return out
        problem = _first_problem(code, description, look, future, world_for, app)
        if problem.startswith(_TRUE_NOW) and attempt == repairs:
            out.true_now, problem = True, ""  # still true after a repair: believe it, it fires on its first run
        out.attempts.append(problem)
        if not problem:
            w = store.add(Watcher(id=slugify(description), description=description, app=app, code=code,
                                  interval=clamp_interval(interval), on_trigger=then or NOTIFY, once=once,
                                  cooldown=max(0.0, cooldown)))
            out.watcher = w
            log(f"👀 watching: {w.summary()}")
            return out
        log(f"⚠️  the check was not accepted: {problem}")
    out.problem = problem or "no usable check"
    return out


_TRUE_NOW = ("it already returns True on the screen as it is now, but the request is about something that has "
             "not happened yet. Return False until the screen shows it has happened")


def _first_problem(code: str, description: str, look: World, future: bool,
                   world_for: Callable[[str], World | None], app: str) -> str:
    try:
        validate_check(code)
    except RoutineError as e:
        return f"invalid check: {e}"
    unfounded = ungrounded(code, look.seen_labels, look.seen_values, description)
    if unfounded:
        return "; ".join(unfounded) + ". Detect the state from the elements on the screen instead"
    world = world_for(app)
    if world is None:
        return f"{app or 'the app'} closed while the check was being written"
    r = run_check(code, world)
    if r.error:
        return f"it failed when run once: {r.error}"
    if r.triggered and future:
        return _TRUE_NOW + (f" (it returned {r.detail!r})" if r.detail else "")
    return ""


# ---------------------------------------------------------------- telling the user


def mac_notify(title: str, text: str) -> None:
    """A macOS notification. Title and text go in as arguments, never into the script's source."""
    script = ["-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
              "-e", "end run"]
    subprocess.run(["osascript", *script, title[:100], text[:300]], check=False, capture_output=True, timeout=10)


def spoken() -> Callable[[str], None]:
    """The system voice, imported only when asked for."""
    from wingman.voice import say

    return say


def make_notifier(post: Callable[[str, str], None] = mac_notify, speak: Callable[[str], None] | None = None,
                  title: str = "Wingman") -> Callable[[Watcher, str], None]:
    """notify(watcher, detail) for the runner: a notification, and the same line spoken if `speak` is given."""
    def notify(w: Watcher, detail: str) -> None:
        text = detail if detail and detail != w.description else f"{w.description}: it happened"
        post(title, text)
        if speak is not None:
            speak(text)
    return notify
