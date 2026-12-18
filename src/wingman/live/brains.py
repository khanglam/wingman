"""The brains the engine (engine.py) drives, behind one interface: observations in, events out.

- Brain: the protocol. A Reactive model (fast, reactive.py) answers frames on worker threads; the text brain
  (text_brain.py) reads the element list and is answered synchronously: each action of its reply runs through the
  engine while it streams the next.
- RequestBrain: a request/response brain, one fresh request per observation, on worker threads.
- ClientBrain: a step-mode model client streaming token by token, cancellable mid-sentence (the text brain's model).
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable, Iterator, Protocol

from PIL import Image

from wingman.actions import Action
from wingman.config import ModelProfile
from wingman.perception import Element, Geometry


@dataclass
class Frame:
    """What a brain is shown of the window: cropped, password fields masked, scaled."""

    id: int
    image: Image.Image
    geometry: Geometry      # image pixels -> screen points
    ts: float               # when it was captured (time.monotonic)
    wall: float             # ... (time.time), to compare with a page's own clock
    changed: bool           # it differs from the last frame a brain was shown
    region: bool            # a crop of what changed (else the whole window)


@dataclass
class Observation:
    goal: str
    guidance: str = ""
    guidance_version: int = 0
    results: list[str] = field(default_factory=list)   # last k action results, oldest first
    frame: Frame | None = None
    elements: list[Element] | None = None                # numbered elements, when the brain wants them
    said: str = ""                                       # what you said since the last observation
    sent: float = 0.0                                    # when it was handed to the brain (monotonic)
    run: int = 0                                         # the engine run it belongs to: replies to others are dropped
    fp: object = field(default=None, repr=False)         # the frame's print (change.py): never sent to the brain
    box: tuple | None = None                             # the window's (x, y, w, h) in points that fp's cells cover
    # The text brain's look (engine.Engine._look): the app's elements read now, whether the last actions changed
    # anything (None: no action since the last look), and whether the request is a question.
    read: object = field(default=None, repr=False)       # perception.Observation
    changed: bool | None = None
    question: bool = False


@dataclass
class BrainEvent:
    """kind: "action" (action.kind is key / click / click_at / wait), "say" or "propose_done". Every observation a
    request/response brain answers ends in exactly one event; a "wait" action is an answer with nothing to do. The
    text brain also sends "thought" (its check line), "usage" and, last, "answered" (with `reply`)."""

    kind: str
    obs: Observation
    action: Action | None = None
    text: str = ""
    raw: str = ""
    first_token: float | None = None    # monotonic
    decided: float = 0.0                # monotonic
    usage: object = None                # models.Usage, for the spend meter
    error: str = ""
    invalid: str = ""                   # the answer named something its prompt did not offer: not acted on
    request_tokens: int = 0             # about how many tokens the request was (to meter a call with no usage)
    # A synchronous brain (the text brain) is answered at once on the event itself: what the engine did with it.
    outcome: str = ""                   # the action's result, or the engine's verdict on a claim or a thought
    halt: str = ""                      # the reply must stop here, and why ("repeat", "circles", "paused", ...)
    reply: object = None                # kind "answered": text_brain.Reply, how the reply ended


class Brain(Protocol):
    name: str            # "gpt-4.1-mini", "Holo-3.1-4B"
    provider: str        # "OpenAI", "local"
    cloud: bool          # what it is sent leaves the Mac
    profile: object      # a config.ModelProfile with list prices (cloud), for the spend meter
    max_inflight: int    # observations it can work on at once
    view: str            # "region": the changed region, else "window"
    px: int              # the long edge of the image it is sent

    def open(self, emit: Callable[[BrainEvent], None]) -> None: ...   # load or connect (warm), events go to emit
    def observe(self, obs: Observation) -> None: ...                  # never blocks
    def inflight(self) -> int: ...
    def close(self) -> None: ...

    # Optional: watch(shot, changed) is called on the engine's thread for every new frame, before any request. A
    # brain that keeps its own session, or a later controller brain (docs/todos.md E6: reflexes it arms, checked at
    # frame rate, yielding to the fast or careful brain on anything it does not recognise), checks frames there and
    # emits actions on its own clock through `emit`. Every action still goes through the runner's guards.


class RequestBrain:
    """A request/response brain: each observation is one fresh request, on a worker thread (up to max_inflight).
    Subclasses implement decide(obs) -> BrainEvent. single_thread: every call on one thread (mlx)."""

    max_inflight = 1
    single_thread = False

    def __init__(self) -> None:
        self._emit: Callable[[BrainEvent], None] = lambda e: None
        self._busy = 0
        self._lock = threading.Lock()
        self._jobs: queue.Queue | None = None

    def open(self, emit: Callable[[BrainEvent], None]) -> None:
        self._emit = emit
        if self.single_thread and self._jobs is None:
            self._jobs = queue.Queue()
            ready = threading.Event()
            box: dict = {}

            def work() -> None:
                try:
                    self.warm()
                except Exception as e:  # noqa: BLE001 - handed to the caller of open()
                    box["error"] = e
                ready.set()
                while True:
                    job = self._jobs.get()
                    if job is None:
                        return
                    self._run(job)

            threading.Thread(target=work, name=f"brain-{self.name}", daemon=True).start()
            ready.wait()
            if "error" in box:
                self._jobs = None
                raise box["error"]
        elif not self.single_thread:
            self.warm()

    def warm(self) -> None:
        """Load the model, or open and warm the connection, before the first timed observation."""

    def observe(self, obs: Observation) -> None:
        with self._lock:
            self._busy += 1
        if self._jobs is not None:
            self._jobs.put(obs)
        else:
            threading.Thread(target=self._run, args=(obs,), name=f"brain-{self.name}", daemon=True).start()

    def _run(self, obs: Observation) -> None:
        try:
            event = self.decide(obs)
        except Exception as e:  # noqa: BLE001 - reported as an event, the engine decides what to do
            from wingman.live.spend import CapReached

            event = BrainEvent("say", obs, error=f"{type(e).__name__}: {e}", decided=time.monotonic(),
                               halt="spend cap" if isinstance(e, CapReached) else "")
        finally:
            with self._lock:
                self._busy -= 1
        self._emit(event)

    def inflight(self) -> int:
        with self._lock:
            return self._busy

    def cancel_pending(self) -> None:
        """Observations queued for the worker and not started yet are dropped (the run they belong to is over)."""
        if self._jobs is None:
            return
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            if job is None:
                self._jobs.put(None)
                return
            with self._lock:
                self._busy -= 1

    def decide(self, obs: Observation) -> BrainEvent:
        raise NotImplementedError

    def close(self) -> None:
        if self._jobs is not None:
            self._jobs.put(None)
            self._jobs = None


class ClientBrain:
    """A step-mode model client used as a live brain. Its text is passed on as it streams in, so the session runs
    each action line the moment it is complete; a cancel closes the connection, so the model stops generating."""

    def __init__(self, client):
        self.client = client
        # Live mode wants several JSON lines per reply; a JSON-only mode (Ollama's "format": "json") allows one.
        client.profile = replace(client.profile, json_mode=False)
        self.profile = client.profile
        self.continued = False  # the last reply was continued after a check line with no action (live_continue)

    def stream(self, system: str, prompt: str, image: Image.Image | None, cancel: threading.Event, *,
               stable: str = "", temperature: float | None = None, max_tokens: int | None = None) -> Iterator[str]:
        """`stable`: the start of the prompt that rarely changes between passes, kept apart from the changing
        `prompt` so a server can reuse it. `temperature` and `max_tokens` override the profile's for this one
        generation (None: the profile's)."""
        from wingman.perception import to_jpeg

        image_jpeg = to_jpeg(image) if image is not None else None
        # Only the overrides actually given are passed on, so simpler clients (and test fakes) keep working.
        extra = {k: v for k, v in (("temperature", temperature), ("max_tokens", max_tokens)) if v is not None}
        if getattr(self.profile, "live_prefill", ""):  # the reply starts with it, given back in front of the text
            extra["prefill"] = self.profile.live_prefill
        stream = getattr(self.client, "stream", None)
        self.continued = False
        if stream is not None:
            given = {"stable": stable} if stable else {}
            said = ""
            for chunk in stream(system, prompt, image_jpeg, cancel, **given, **extra):
                said += chunk
                yield chunk
            # only where the server continues an assistant turn: elsewhere the prefill is dropped and the second
            # call would be a whole new reply, paid for and thrown away
            more = getattr(self.profile, "live_continue", "") if getattr(self.client, "continues_turn", False) else ""
            first = getattr(self.client, "last_usage", None)
            if not more or cancel.is_set() or getattr(first, "finish", None) == "length" or not _check_only(said):
                return
            # It ended after its check line with the task not complete and no action (UAT round 1: 49 of 99
            # passes). Once more from what it wrote plus the start of an action line; only the new text goes on.
            lead = said.rstrip() + more
            second = stream(system, prompt, image_jpeg, cancel, **given, **{**extra, "prefill": lead})
            yield from self._continued(second, lead, len(said.rstrip()), cancel, first)
            return
        if stable:
            prompt = f"{stable}\n\n{prompt}"
        extra.pop("prefill", None)  # a client that cannot stream is not prefilled
        text = self.client.complete(system, prompt, image_jpeg, **extra)  # a client that cannot stream
        if not cancel.is_set():
            yield text

    def _continued(self, second, lead: str, kept: int, cancel: threading.Event, first) -> Iterator[str]:
        """The second call's new text. The client gives the prefill (`lead`) back in front of it, so the first
        `kept` characters, already passed on, are dropped; a reply that does not start with `lead` is a fresh one
        the server wrote instead (nothing of it is used, and the reply is not "continued"). The second stream is
        closed however this ends (a stop, a fresh reply, the reader stopping early), so its connection closes and a
        local server stops generating; the usage then counts both calls."""
        head: str | None = ""
        try:
            for chunk in second:
                if cancel.is_set():
                    return  # stopped during the second call: nothing more of it goes on
                if head is not None:
                    head += chunk
                    if len(head) < len(lead):
                        continue
                    if not head.startswith(lead):
                        return
                    chunk, head = head[kept:], None
                    self.continued = True
                if chunk:
                    yield chunk
        finally:
            close = getattr(second, "close", None)
            if close is not None:
                close()
            _add_usage(self.client, first)


def _check_only(text: str) -> bool:
    """The reply is one check line saying the task is not complete, and nothing else."""
    from wingman.live.protocol import Check, parse_line

    rows = [line for line in text.splitlines() if line.strip()]
    if len(rows) != 1:
        return False
    item = parse_line(rows[0])
    return isinstance(item, Check) and not item.complete


def _add_usage(client, first) -> None:
    """The client's usage for both calls of a continued reply: the tokens (prompt and reply) and time of both, the first
    text of the first, how the second ended."""
    second = getattr(client, "last_usage", None)
    if first is None or second is None or first is second:
        return
    for name in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "thinking_tokens"):
        a, b = getattr(first, name, None), getattr(second, name, None)
        if a is not None or b is not None:
            setattr(second, name, (a or 0) + (b or 0))
    second.thinking = (first.thinking or "") + (second.thinking or "")
    if getattr(first, "charged", None) is not None or getattr(second, "charged", None) is not None:
        second.charged = (first.charged or 0.0) + (second.charged or 0.0)  # what both calls cost, not the second's
    second.first_text_s = first.first_text_s
    second.total_s += first.total_s


def make_brain(profile: ModelProfile) -> ClientBrain:
    from wingman.models import make_client

    client = make_client(profile)
    client.role = "text brain"        # its hosted calls in the spend ledger
    client.says_own_errors = True     # a refused key or a failing model ends or pauses the task in its own line
    return ClientBrain(client)
