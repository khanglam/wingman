"""Swappable model backends. Each takes (system prompt, user text, optional JPEG) and streams the reply text.

- ollama:    Ollama's native /api/chat (lets us raise num_ctx; the OpenAI-compatible endpoint keeps
             Ollama's small default context and silently truncates screenshots + element lists).
- openai:    any OpenAI-compatible /chat/completions server: LM Studio, llama.cpp, MLX, vLLM, OpenAI.
- anthropic: the Anthropic Messages API.
- openrouter:   OpenRouter's OpenAI-compatible /chat/completions (https://openrouter.ai/api/v1).
- ollama-cloud: Ollama's cloud models through ollama.com's own /api/chat, with an API key. (A cloud model pulled
                into the local Ollama, "gpt-oss:120b-cloud", is an `ollama` profile on localhost that
                ModelProfile.local still calls cloud: the app relays it to ollama.com.)

Cloud calls (any server that is not on this Mac) are retried once on a transient failure (no connection, a timeout
before the reply starts, HTTP 408/409/429/5xx/529), and their errors say in plain words what went wrong and who to
blame: a rejected key names the provider and points to Settings. No key ever appears in an error: every ModelError
is passed through secrets.redact.

Every client streams, so live mode can run the first action line while the model is still writing the rest, and
stops reading (closing the connection, which makes a local server stop generating) when `cancel` is set.
Plain HTTP via httpx for every provider keeps this provider-neutral with one small dependency; HTTPS certificates
are checked against the macOS trust store (net.py), so a network that inspects HTTPS works as it does in a browser.

Models differ in which request parameters they accept. Rather than a table of model names, a client that gets a
400 naming a parameter it knows how to do without adapts the request, retries, and remembers that for its
lifetime. After every call `last_usage` holds tokens and timings, so models can be compared (see `cost_usd`).

Reading the prompt is most of a local model's time, and servers reuse only an unchanged prefix of it. A caller
that knows which part of its text rarely changes passes it as `stable`; each client sends it ahead of the
changing text and the screenshot (in Ollama a message's image tokens come before its text, so the stable text
gets a message of its own), and the Anthropic client marks the end of it as a cache breakpoint.
"""

from __future__ import annotations

import base64
import json
import queue
import socket
import threading
import time
import weakref
from dataclasses import dataclass
from typing import Iterator, Protocol
from urllib.parse import urlsplit

import httpx

from wingman.config import LOCAL_HOSTS, ModelProfile
from wingman.net import http_client, tls_problem

ANTHROPIC_VERSION = "2026-10-21"
ANTHROPIC_FALLBACK_BETA = "server-side-fallback-2026-07-01"


THINKING_KEPT = 20_000  # characters of a reply's thinking kept in Usage.thinking


def thinking_of(client) -> str:
    """What the client's last call thought (Usage.thinking), or "" when it did not think or the provider does not
    stream it."""
    return getattr(getattr(client, "last_usage", None), "thinking", "") or ""


class ModelError(RuntimeError):
    """A model call that failed, in words with any key hidden. `status`: the HTTP status when the server answered
    with an error (401/403: the key was not accepted), else 0."""

    def __init__(self, message: object = "", status: int = 0):
        from wingman.secrets import redact

        super().__init__(redact(str(message)))
        self.status = status


TRANSIENT = {408, 409, 429, 500, 502, 503, 504, 529}
# Send errors that mean the request never reached the provider whole (no connection, or it was not all written):
# anything else on send (a read timeout, a dropped connection while waiting) may come after the provider took it.
NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.UnsupportedProtocol,
            httpx.WriteError, httpx.WriteTimeout)
RETRY_WAIT = 1.0      # seconds before the one retry of a cloud call (a retry-after header wins, up to RETRY_MAX)
RETRY_MAX = 10.0


def provider_label(profile: ModelProfile) -> str:
    """The provider's name as Settings shows it ("Anthropic", "OpenRouter", "Ollama" for a cloud model the local
    Ollama relays), else the profile's name."""
    from wingman.secrets import PROVIDERS

    p = PROVIDERS.get(profile.key_provider or "")
    if p is not None:
        return p.label
    return "Ollama" if profile.provider == "ollama" and not profile.local else profile.name


def plain_http_error(profile: ModelProfile, status: int, body: str, url: str) -> str:
    """A cloud error in plain words, with the provider's own message after it."""
    label, (_, message) = provider_label(profile), _error_message(body)
    detail = " ".join(str(message).split())[:300]
    if status in (401, 403) and profile.provider == "ollama" and profile.key_provider is None:
        said = (f"the Ollama app on this Mac is not signed in to ollama.com (HTTP {status}); run `ollama signin`, "
                "or add the model as an Ollama Cloud model with an API key")
    elif status in (401, 403) and not ("moderation" in detail.lower() or "guardrail" in detail.lower()):
        said = f"{label} rejected the API key (HTTP {status}); check or replace it in Settings"
    elif status == 402:
        said = f"{label} says the account is out of credits (HTTP {status}); add credits on its website"
    elif status == 429:
        said = f"{label} is limiting requests right now (HTTP 429: rate limit or spend cap); try again later"
    elif status == 404:
        said = f"{label} does not know the model {profile.model!r} (HTTP 404); pick another in Settings"
    elif status == 410:
        said = f"{label} has retired the model {profile.model!r} (HTTP 410); pick another in Settings"
    elif status in TRANSIENT:
        said = f"{label} is having trouble (HTTP {status}); try again in a moment"
    else:
        said = f"{label} refused the request (HTTP {status} from {url})"
    return f"{profile.name}: {said}: {detail}"


@dataclass
class Usage:
    input_tokens: int | None = None   # the whole prompt, cached or not; None = the provider did not report it
    output_tokens: int | None = None
    cache_read_tokens: int | None = None   # part of input_tokens served from the provider's prompt cache
    cache_write_tokens: int | None = None  # part of input_tokens written to it
    thinking_tokens: int | None = None     # part of output_tokens spent thinking, where the provider says
    thinking: str = ""                     # what it thought, where the provider streams it (Ollama), capped
    finish: str | None = None  # how the reply ended: "stop", "length" (cut off at max_tokens), or the provider's word
    first_text_s: float | None = None  # seconds from sending the request to the first text
    total_s: float = 0.0
    charged: float | None = None       # what the spend ledger charged for the call (live/spend.py); None: not metered
    # Whether the counts above are the provider's final ones (its closing usage arrived): False while a stream is
    # still going and for one cut short (a cancel, an error mid-stream), whose counts are provisional (Anthropic's
    # message_start already says 1 output token); None: the caller built this usage itself and did not say.
    final: bool | None = None
    received_chars: int = 0            # the reply text (and streamed thinking) received so far
    may_think: bool = True             # the model may spend output tokens thinking that are never streamed here


def cost_usd(usage: Usage, profile: ModelProfile) -> float:
    """What a call cost at the profile's prices (0 for local models); unreported tokens count as 0.
    Cache writes are priced at 1.25x input (Anthropic's 5-minute cache); reads at the profile's cached price."""
    read, written = usage.cache_read_tokens or 0, usage.cache_write_tokens or 0
    fresh = max((usage.input_tokens or 0) - read - written, 0)
    cached_price = profile.input_usd_per_mtok if profile.cached_input_usd_per_mtok is None \
        else profile.cached_input_usd_per_mtok
    return (fresh * profile.input_usd_per_mtok + written * 1.25 * profile.input_usd_per_mtok + read * cached_price
            + (usage.output_tokens or 0) * profile.output_usd_per_mtok) / 1_000_000


def was_cut_off(client) -> bool:
    """True if the client's last reply stopped at the output-token limit (thinking counts toward it)."""
    usage = getattr(client, "last_usage", None)
    return usage is not None and usage.finish == "length"


def _sampling(profile: ModelProfile, temperature: float | None) -> dict:
    """The sampling settings to send: the call's temperature or the profile's, plus whichever optional ones are set."""
    out = {"temperature": profile.temperature if temperature is None else temperature}
    for key in ("top_p", "top_k", "presence_penalty", "repeat_penalty"):
        if getattr(profile, key) is not None:
            out[key] = getattr(profile, key)
    return out


class ModelClient(Protocol):
    profile: ModelProfile
    last_usage: Usage | None

    def complete(self, system: str, text: str, image_jpeg: bytes | None = None, *, stable: str = "",
                 temperature: float | None = None, max_tokens: int | None = None) -> str: ...

    def stream(self, system: str, text: str, image_jpeg: bytes | None = None,
               cancel: threading.Event | None = None, *, stable: str = "",
               temperature: float | None = None, max_tokens: int | None = None, prefill: str = "") -> Iterator[str]: ...


class _HttpClient:
    # What the spend ledger files this client's calls under when the caller does not say (spend.role()).
    role = ""
    # Its caller backs off and stops it itself (the Reactive loop: engine_frames): no session-wide back-off here.
    own_backoff = False
    # Its caller says a refused key or a paused model in its own words (the text brain's end line, the advisor's).
    says_own_errors = False
    # The server continues a trailing assistant turn (prefill), so a reply can be started or carried on from given
    # text; elsewhere a prefill is dropped and a "continuation" would be a whole second reply.
    continues_turn = False

    def __init__(self, profile: ModelProfile, transport: httpx.BaseTransport | None = None):
        self.profile = profile
        # A server on this Mac gets a fresh connection per call (it costs nothing there), so a cancel can shut that
        # socket down even before the response starts and the server stops reading the prompt. Whether the model
        # itself runs here is profile.local: a cloud model the local Ollama relays is reached on localhost but gets a
        # cloud call's retry and errors.
        self._local = urlsplit(profile.base_url).hostname in LOCAL_HOSTS
        limits = httpx.Limits(max_keepalive_connections=0) if self._local else httpx.Limits()
        # The connection pool, shared with copies of this client (the Reactive model copies it per call): calls in
        # flight, and whether it was used since connections were last let go (release()).
        self._box = {"http": http_client(timeout=profile.timeout, transport=transport, limits=limits),
                     "make": lambda: http_client(timeout=profile.timeout, transport=transport, limits=limits),
                     "busy": 0, "used": False, "stale": False, "lock": threading.Lock()}
        _CLIENTS.add(self)
        self.last_usage: Usage | None = None
        self._dropped: set[str] = set()       # parameters this model rejected
        self._renamed: dict[str, str] = {}    # parameters it wants under another name
        self._primed: tuple | None = None     # the (system, stable) prefix last read on its own (see _prefix_request)

    def complete(self, system: str, text: str, image_jpeg: bytes | None = None, *, stable: str = "",
                 temperature: float | None = None, max_tokens: int | None = None) -> str:
        return "".join(self.stream(system, text, image_jpeg, stable=stable, temperature=temperature,
                                   max_tokens=max_tokens))

    @property
    def _http(self) -> httpx.Client:
        return self._box["http"]

    def stream(self, system: str, text: str, image_jpeg: bytes | None = None,
               cancel: threading.Event | None = None, *, stable: str = "",
               temperature: float | None = None, max_tokens: int | None = None, prefill: str = "") -> Iterator[str]:
        """`stable` is text that comes before `text` and rarely changes between calls (empty: none).
        `temperature` and `max_tokens` override the profile's for this call (None: the profile's), e.g. to vary a
        retry or give a reply that was cut off more room. `prefill`: the reply is started with this text, where the
        server continues an assistant turn (Ollama); it comes back in front of the reply's first text.
        A call that leaves the Mac is admitted by the spend ledger first (live/spend.py: CapReached at a hard cap, no
        request sent), charged by it at the end, and goes through the session's back-off (health)."""
        url, payload = self._request(system, stable, text, image_jpeg, temperature, max_tokens)
        lead = prefill if prefill and self._prefill(payload, prefill) else ""
        ticket = ledger = None
        if not self.profile.local:
            from wingman.live import spend

            if not self.own_backoff:
                health.before(self, cancel)
            ledger = spend.ledger()
            size = spend.request_tokens(system, stable, text, image=image_jpeg if self.profile.vision else None)
            out = max_tokens or self.profile.max_tokens
            profile = self.profile if out == self.profile.max_tokens else _with_max_tokens(self.profile, out)
            ticket = ledger.admit(profile, size, spend.role() or self.role)
        usage = self.last_usage = Usage(final=False, may_think=self._may_think())
        state: dict = {}
        seen: dict = {}  # "answered": the server took the request (an HTTP status below 400)
        started = time.monotonic()
        box = self._box
        with box["lock"]:
            box["busy"] += 1
            box["used"] = True
        error: BaseException | None = None
        try:
            self._prime(system, stable, cancel)
            for kind, data in self._pump(url, payload, cancel, seen):
                thought = len(usage.thinking)
                for delta in self._parse(kind, data, usage, state):
                    usage.received_chars += len(usage.thinking) - thought + len(delta or "")
                    thought = len(usage.thinking)
                    if delta:
                        if usage.first_text_s is None:
                            usage.first_text_s = time.monotonic() - started
                            delta, lead = lead + delta, ""
                        yield delta
            if cancel is None or not cancel.is_set():
                self._finish(state, usage.first_text_s is not None)
        except Exception as e:
            error = e
            raise
        finally:
            usage.total_s = time.monotonic() - started
            with box["lock"]:
                box["busy"] -= 1
                old = self._swap_locked() if box["stale"] and box["busy"] == 0 else None
            _close(old)
            if ticket is not None:
                # answered: the server took the request; a call cut short by a cancel before its headers may have
                # been read by the provider all the same, so it is charged its estimate too
                ledger.settle(ticket, usage, answered=bool(seen.get("answered")) or error is None)
                for _ in range(seen.get("taken", 0)):  # an attempt lost after it was sent may be billed too
                    ledger.charge(None, ticket.input_tokens, ticket.profile, ticket.role)
                if not self.own_backoff and not (cancel is not None and cancel.is_set() and error is None):
                    health.after(self, error)

    def release(self) -> None:
        """Let go of this client's connections (a task ended): now if no call is in flight, else when the last one
        ends. The next call opens a fresh connection."""
        box = self._box
        with box["lock"]:
            box["used"] = False
            if box["busy"]:
                box["stale"] = True
                return
            old = self._swap_locked()
        _close(old)

    def _swap_locked(self) -> httpx.Client:
        """A fresh pool in place of the old one (the box's lock held, no call in flight); the old one to close."""
        box = self._box
        old, box["http"], box["stale"] = box["http"], box["make"](), False
        return old

    def _prime(self, system: str, stable: str, cancel: threading.Event | None) -> None:
        if not stable or self._primed == (system, stable):
            return
        prefix = self._prefix_request(system, stable)
        if prefix is None:
            return
        for _ in self._pump(*prefix, cancel):
            pass
        if cancel is None or not cancel.is_set():
            self._primed = (system, stable)

    # Provider hooks.
    def _request(self, system: str, stable: str, text: str, image_jpeg: bytes | None,
                 temperature: float | None = None, max_tokens: int | None = None) -> tuple[str, dict]:
        raise NotImplementedError

    def _prefix_request(self, system: str, stable: str) -> tuple[str, dict] | None:
        """A request that reads just the system prompt and the stable text, sent once whenever they change, or
        None if the server reuses a shared prefix without help."""
        return None

    def _prefill(self, payload: dict, prefill: str) -> bool:
        """Start the reply in `payload` with `prefill`; True if this server continues it."""
        return False

    def _may_think(self) -> bool:
        """Whether this call may spend output tokens thinking that are not streamed back (so a call cut short is
        charged its whole output cap). True unless the request turns thinking off."""
        return True

    def _headers(self, payload: dict) -> dict:
        return {}

    def _parse(self, kind: str, data: str, usage: Usage, state: dict) -> Iterator[str]:
        """kind is "line" (one line of a stream) or "body" (a whole non-streamed JSON reply)."""
        raise NotImplementedError

    def _finish(self, state: dict, got_text: bool) -> None:
        pass

    def _heal(self, status: int, body: str, payload: dict) -> bool:
        """Adapt `payload` after an error response; True if it is worth retrying."""
        return False

    # Shared plumbing.
    def _apply_learned(self, payload: dict) -> None:
        for key in self._dropped:
            payload.pop(key, None)
        for old, new in self._renamed.items():
            if old in payload:
                payload[new] = payload.pop(old)

    def _open(self, url: str, payload: dict, sockets: list | None = None, seen: dict | None = None) -> httpx.Response:
        """The response, after one retry of a cloud call on a transient failure. seen["taken"] counts attempts that
        failed after the request was sent (the provider may have taken and billed them)."""
        def trace(event: str, info: dict) -> None:
            if event == "connection.connect_tcp.complete" and sockets is not None:
                sockets.append(info["return_value"].get_extra_info("socket"))

        retried = self.profile.local  # a cloud call gets one retry on a transient failure; a local model none
        if not self._local:
            from wingman import net

            net.before_send(url)  # the live log says once if this host's HTTPS is inspected here
        tries = 0
        while tries < 4:
            tries += 1
            self._apply_learned(payload)
            request = self._http.build_request("POST", url, json=payload, headers=self._headers(payload),
                                               extensions={"trace": trace} if self._local else {})
            try:
                r = self._http.send(request, stream=True)
            except httpx.HTTPError as e:
                if tls := tls_problem(e, urlsplit(url).hostname or url):  # retrying cannot change the certificate
                    raise ModelError(f"{self.profile.name}: {tls}") from e
                if seen is not None and not isinstance(e, NOT_SENT):
                    seen["taken"] = seen.get("taken", 0) + 1
                if not retried:
                    retried = True
                    time.sleep(RETRY_WAIT)
                    continue
                if self.profile.local:
                    raise ModelError(f"{self.profile.name}: cannot reach {url}: {e}") from e
                raise ModelError(f"{self.profile.name}: cannot reach {urlsplit(url).hostname} (no network, or "
                                 f"{provider_label(self.profile)} is down): {e}") from e
            if r.status_code < 400:
                return r
            body = r.read().decode("utf-8", "replace")
            r.close()
            if r.status_code in TRANSIENT and not retried:
                retried = True
                time.sleep(self._retry_after(r))
                continue
            if not self._heal(r.status_code, body, payload):
                if self.profile.local:
                    raise ModelError(f"{self.profile.name}: HTTP {r.status_code} from {url}: {body[:500]}",
                                     r.status_code)
                raise ModelError(plain_http_error(self.profile, r.status_code, body, url), r.status_code)
        raise ModelError(f"{self.profile.name}: {url} kept rejecting the request's parameters")

    @staticmethod
    def _retry_after(r: httpx.Response) -> float:
        try:
            return min(max(float(r.headers.get("retry-after", RETRY_WAIT)), 0.0), RETRY_MAX)
        except ValueError:
            return RETRY_WAIT

    def _pump(self, url: str, payload: dict, cancel: threading.Event | None,
              seen: dict | None = None) -> Iterator[tuple[str, str]]:
        """Read the response on a worker thread, so a cancel returns at once even while the server is still
        reading the prompt (Ollama sends no headers until the first token). The worker closes the response the
        moment it sees the cancel, which is what makes the server stop generating."""
        if cancel is not None and cancel.is_set():
            return
        out: queue.Queue = queue.Queue()
        stop, finished = threading.Event(), threading.Event()
        sockets: list[socket.socket] = []

        def stopped() -> bool:
            return stop.is_set() or (cancel is not None and cancel.is_set())

        def work() -> None:
            r = None
            try:
                r = self._open(url, payload, sockets, seen)
                if seen is not None:
                    seen["answered"] = True
                ctype = r.headers.get("content-type", "")
                if "json" in ctype and "ndjson" not in ctype:
                    out.put(("body", r.read().decode("utf-8", "replace")))
                    return
                for line in r.iter_lines():
                    if stopped():
                        return
                    out.put(("line", line))
            except httpx.HTTPError as e:
                if not stopped():
                    out.put(("error", ModelError(f"{self.profile.name}: connection lost reading {url}: {e}")))
            except Exception as e:  # noqa: BLE001 - handed to the reading thread
                out.put(("error", e))
            finally:
                if r is not None:
                    r.close()
                finished.set()
                out.put(("end", None))

        threading.Thread(target=work, name=f"model-{self.profile.name}", daemon=True).start()
        try:
            while not (cancel is not None and cancel.is_set()):
                try:
                    kind, item = out.get(timeout=0.05)
                except queue.Empty:
                    continue
                if kind == "end":
                    return
                if kind == "error":
                    raise item
                yield kind, item
        finally:
            stop.set()
            if not finished.is_set():
                for sock in sockets:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)  # wakes the worker's blocked read; the server sees the hang-up
                    except OSError:
                        pass

    def _json(self, data: str) -> dict:
        try:
            obj = json.loads(data)
        except json.JSONDecodeError as e:
            raise ModelError(f"{self.profile.name}: unreadable response: {data[:300]}") from e
        if not isinstance(obj, dict):
            raise ModelError(f"{self.profile.name}: unexpected response shape: {data[:300]}")
        return obj

    @staticmethod
    def _b64(image: bytes) -> str:
        return base64.b64encode(image).decode("ascii")


def _error_message(body: str) -> tuple[str | None, str]:
    """(the parameter an error names, if it says, and its message) from an OpenAI- or Anthropic-style error."""
    try:
        err = json.loads(body).get("error")
    except (json.JSONDecodeError, AttributeError):
        return None, body
    if isinstance(err, dict):
        return err.get("param"), str(err.get("message", body))
    return None, str(err) if err else body


class OllamaClient(_HttpClient):
    continues_turn = True

    def _request(self, system, stable, text, image_jpeg, temperature=None, max_tokens=None):
        p = self.profile
        user: dict = {"role": "user", "content": text}
        if image_jpeg is not None and p.vision:
            user["images"] = [self._b64(image_jpeg)]
        messages = [{"role": "system", "content": system}]
        if stable:
            messages.append({"role": "user", "content": stable})
        payload: dict = {
            "model": p.model,
            "messages": [*messages, user],
            "stream": True,
            "keep_alive": "30m",
            "options": {**_sampling(p, temperature), "num_ctx": p.num_ctx,
                        "num_predict": max_tokens or p.max_tokens},
        }
        if p.json_mode:
            payload["format"] = "json"
        if p.think is not None:
            payload["think"] = p.think
        return f"{p.base_url.rstrip('/')}/api/chat", payload

    def _prefix_request(self, system, stable):
        if not self.profile.local:
            return None  # a cloud model: a whole extra round trip, for a cache this Mac does not hold
        # Hybrid models (recurrent layers, e.g. Qwen4) cannot rewind their state to an arbitrary shared prefix:
        # llama.cpp restores only checkpoints, which it saves a few tokens before the end of each prompt. Reading
        # the stable prefix as a prompt of its own plants a checkpoint right where it ends, so every later prompt
        # that starts with it resumes there (measured: 4.9 s -> 2.0 s of prompt reading per pass on Qwen4).
        url, payload = self._request(system, "", stable, None)
        payload.pop("format", None)
        payload["options"] = {**payload["options"], "num_predict": 1}
        return url, payload

    def _prefill(self, payload, prefill):
        # A trailing assistant message is continued, not answered as a new turn (measured on Ollama 0.40.13).
        payload["messages"].append({"role": "assistant", "content": prefill})
        return True

    def _headers(self, payload):
        key = self.profile.api_key()  # ollama.com (Ollama Cloud) only; a local Ollama needs none
        return {"Authorization": f"Bearer {key}"} if key else {}

    def unload(self) -> bool:
        """Ask the Ollama on this Mac to free this model's memory now (keep_alive 0). Local models only; True if it
        said yes."""
        if not self.profile.local:
            return False
        try:
            r = self._http.post(f"{self.profile.base_url.rstrip('/')}/api/generate",
                                json={"model": self.profile.model, "keep_alive": 0}, timeout=5.0)
            return r.status_code < 400
        except httpx.HTTPError:
            return False

    def _parse(self, kind, data, usage, state):
        if not data.strip():
            return
        obj = self._json(data)  # NDJSON: a non-streamed reply is the same shape, on one line
        if obj.get("error"):
            raise ModelError(f"{self.profile.name}: {obj['error']}")
        message = obj.get("message", {})
        if message.get("thinking"):
            # Thinking streams in message.thinking, apart from the answer in message.content (Ollama's thinking
            # docs). One streamed chunk is taken as one token: updated live, so a caller can bound the thinking.
            usage.thinking_tokens = (usage.thinking_tokens or 0) + 1
            if len(usage.thinking) < THINKING_KEPT:  # kept for the run log and the panel, never sent back
                usage.thinking += message["thinking"]
        yield message.get("content", "")
        if obj.get("done"):
            usage.input_tokens = obj.get("prompt_eval_count")
            usage.output_tokens = obj.get("eval_count")  # thinking included; Ollama does not count it apart
            usage.finish = obj.get("done_reason") or "stop"
            usage.final = True

    def _may_think(self):
        # thinking streams in message.thinking (counted as received), and "think": false turns it off
        return self.profile.think is not False


class OpenAICompatClient(_HttpClient):
    # Parameters a model may reject: newer OpenAI models want max_completion_tokens and only the default
    # temperature; some local servers reject response_format, stream_options or reasoning_effort.
    ADAPTABLE = ("max_tokens", "temperature", "response_format", "stream_options", "reasoning_effort",
                 "top_k", "repeat_penalty", "top_p", "presence_penalty")
    RENAMES = {"max_tokens": "max_completion_tokens"}

    def __init__(self, profile: ModelProfile, transport: httpx.BaseTransport | None = None):
        super().__init__(profile, transport)
        if urlsplit(profile.base_url).hostname == "api.openai.com":
            # OpenAI's own API: max_tokens is deprecated for max_completion_tokens (its Chat Completions reference),
            # and its reasoning models reject a temperature; asked right the first time, not after two 400s.
            self._renamed["max_tokens"] = "max_completion_tokens"
            if profile.effort:
                self._dropped.add("temperature")

    def _request(self, system, stable, text, image_jpeg, temperature=None, max_tokens=None):
        p = self.profile
        content: list[dict] = [{"type": "text", "text": t} for t in (stable, text) if t]
        content = content or [{"type": "text", "text": ""}]
        if image_jpeg is not None and p.vision:
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{self._b64(image_jpeg)}"}})
        payload: dict = {
            "model": p.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            **_sampling(p, temperature),  # top_k and repeat_penalty are llama.cpp/LM Studio extensions
            "max_tokens": max_tokens or p.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if p.json_mode:
            payload["response_format"] = {"type": "json_object"}
        if p.effort:
            payload["reasoning_effort"] = p.effort
        return f"{p.base_url.rstrip('/')}/chat/completions", payload

    def _headers(self, payload):
        key = self.profile.api_key()
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _heal(self, status, body, payload):
        if status not in (400, 422):
            return False
        param, message = _error_message(body)
        named = param if param in self.ADAPTABLE and param in payload else next(
            (k for k in self.ADAPTABLE if k in payload and k in message), None)
        if named is None and "response_format" in payload:
            named = "response_format"  # many local servers reject it without saying which parameter
        if named is None:
            return False
        if named in self.RENAMES:
            self._renamed[named] = self.RENAMES[named]
        else:
            self._dropped.add(named)
        return True

    def _parse(self, kind, data, usage, state):
        if kind == "body":
            obj = self._json(data)
            try:
                choice = obj["choices"][0]
                message = choice["message"]
            except (KeyError, IndexError, TypeError) as e:
                raise ModelError(f"{self.profile.name}: unexpected response shape: {data[:300]}") from e
            self._usage(obj, usage)
            state["finish"] = usage.finish = choice.get("finish_reason")
            usage.final = usage.output_tokens is not None
            state["refusal"] = message.get("refusal")
            yield message.get("content") or ""
            return
        line = data.strip()
        if line.startswith("data:"):
            line = line[5:].strip()
        elif not line.startswith("{"):
            return  # blank keep-alives, ": comments", "event:" lines
        if not line or line == "[DONE]":
            return
        obj = self._json(line)
        if obj.get("error"):
            raise ModelError(f"{self.profile.name}: {_error_message(line)[1][:300]}")
        self._usage(obj, usage)
        for choice in obj.get("choices") or []:
            delta = choice.get("delta") or choice.get("message") or {}
            if delta.get("refusal"):
                state["refusal"] = (state.get("refusal") or "") + delta["refusal"]
            if choice.get("finish_reason"):
                state["finish"] = usage.finish = choice["finish_reason"]
            yield delta.get("content") or ""
        # With stream_options.include_usage the usage comes in its own chunk with no choices, after the one that
        # finished; a server that reports running counts beside its deltas is not final until the reply finished.
        if isinstance(obj.get("usage"), dict) and usage.output_tokens is not None and \
                (state.get("finish") or not obj.get("choices")):
            usage.final = True

    def _may_think(self):
        # A reasoning model thinks without streaming it; which models do cannot be told from the profile, except
        # when the request turns it off.
        return self.profile.effort != "none"

    def _finish(self, state, got_text):
        if got_text:
            return
        if state.get("refusal"):
            raise ModelError(f"{self.profile.name}: the model declined: {state['refusal'][:200]}")
        if state.get("finish") == "length":
            raise ModelError(f"{self.profile.name}: hit max_tokens ({self.profile.max_tokens}) before writing any "
                             "text; raise max_tokens in the profile")

    @staticmethod
    def _usage(obj: dict, usage: Usage) -> None:
        u = obj.get("usage")
        if isinstance(u, dict):
            usage.input_tokens = u.get("prompt_tokens", usage.input_tokens)
            usage.output_tokens = u.get("completion_tokens", usage.output_tokens)
            details = u.get("completion_tokens_details")
            if isinstance(details, dict) and details.get("reasoning_tokens") is not None:
                usage.thinking_tokens = details["reasoning_tokens"]
            cached = u.get("prompt_tokens_details")
            if isinstance(cached, dict) and cached.get("cached_tokens") is not None:
                usage.cache_read_tokens = cached["cached_tokens"]  # part of prompt_tokens, at the cached price


class OpenRouterClient(OpenAICompatClient):
    """OpenRouter: OpenAI-compatible, plus its optional app attribution header. A failure after the reply has
    started arrives as a chunk with an "error" object (handled by the OpenAI parser)."""

    def _headers(self, payload):
        return {**super()._headers(payload), "X-OpenRouter-Title": "Wingman"}


class AnthropicClient(_HttpClient):
    def _request(self, system, stable, text, image_jpeg, temperature=None, max_tokens=None):  # no sampling: below
        p = self.profile
        # One cache breakpoint at the end of what repeats (the stable text, else the system prompt), so the
        # changing screenshot and text after it are never written to the cache. Below the model's minimum
        # cacheable length the marker is silently ignored.
        mark = {"cache_control": {"type": "ephemeral"}}
        content: list[dict] = [{"type": "text", "text": stable, **mark}] if stable else []
        if image_jpeg is not None and p.vision:
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": self._b64(image_jpeg)}})
        content.append({"type": "text", "text": text})
        # No temperature: API version 2026-10-21 rejects sampling parameters on every model. No thinking field:
        # current models think adaptively by default and some reject any other setting; effort is the control.
        payload: dict = {
            "model": p.model,
            "max_tokens": max_tokens or p.max_tokens,
            "system": [{"type": "text", "text": system, **({} if stable else mark)}],
            "messages": [{"role": "user", "content": content}],
            "stream": True,
        }
        if p.effort:
            payload["output_config"] = {"effort": p.effort}
        if p.fallbacks:
            payload["fallbacks"] = p.fallbacks
        return f"{p.base_url.rstrip('/')}/v1/messages", payload

    def _headers(self, payload):
        headers = {"x-api-key": self.profile.api_key() or "", "anthropic-version": ANTHROPIC_VERSION}
        if "fallbacks" in payload:
            headers["anthropic-beta"] = ANTHROPIC_FALLBACK_BETA
        return headers

    def _heal(self, status, body, payload):
        # Optional features an endpoint or an older model may not offer (a proxy, a cloud platform).
        if status != 400:
            return False
        _, message = _error_message(body)
        if "fallbacks" in payload and "fallback" in message:
            self._dropped.add("fallbacks")
        elif "output_config" in payload and ("output_config" in message or "effort" in message):
            self._dropped.add("output_config")
        else:
            return False
        return True

    def _parse(self, kind, data, usage, state):
        if kind == "body":
            obj = self._json(data)
            self._message_usage(obj.get("usage"), usage)
            usage.final = isinstance(obj.get("usage"), dict)
            state["stop_reason"] = obj.get("stop_reason")
            usage.finish = self.STOP_WORDS.get(state["stop_reason"], state["stop_reason"])
            state["stop_details"] = obj.get("stop_details")
            for block in obj.get("content") or []:
                if block.get("type") == "text":
                    yield block.get("text", "")
            return
        line = data.strip()
        if not line.startswith("data:"):
            return  # "event:" names repeat the "type" inside the data
        obj = self._json(line[5:].strip())
        event = obj.get("type")
        if event == "message_start":
            self._message_usage(obj.get("message", {}).get("usage"), usage)
        elif event == "content_block_delta":
            delta = obj.get("delta", {})
            if delta.get("type") == "text_delta":
                yield delta.get("text", "")
        elif event == "message_delta":
            delta = obj.get("delta", {})
            state["stop_reason"] = delta.get("stop_reason") or state.get("stop_reason")
            usage.finish = self.STOP_WORDS.get(state["stop_reason"], state["stop_reason"])
            state["stop_details"] = delta.get("stop_details") or obj.get("stop_details")
            self._message_usage(obj.get("usage"), usage)
            # message_start's usage is provisional (output_tokens: 1); the closing message_delta carries the
            # cumulative final counts
            usage.final = isinstance(obj.get("usage"), dict)
        elif event == "error":
            err = obj.get("error", {})
            raise ModelError(f"{self.profile.name}: {err.get('type', 'error')}: {err.get('message', '')}"[:500])

    STOP_WORDS = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length"}

    def _finish(self, state, got_text):
        reason = state.get("stop_reason")
        if reason == "refusal":
            category = (state.get("stop_details") or {}).get("category")
            raise ModelError(f"{self.profile.name}: Claude declined the request (refusal"
                             + (f", category {category})" if category else ")"))
        if reason == "max_tokens" and not got_text:
            raise ModelError(f"{self.profile.name}: hit max_tokens ({self.profile.max_tokens}) while thinking, "
                             "before writing any text; raise max_tokens or lower effort in the profile")

    @staticmethod
    def _message_usage(u: dict | None, usage: Usage) -> None:
        if not isinstance(u, dict):
            return
        if u.get("input_tokens") is not None:
            usage.cache_write_tokens = u.get("cache_creation_input_tokens") or 0
            usage.cache_read_tokens = u.get("cache_read_input_tokens") or 0
            usage.input_tokens = u["input_tokens"] + usage.cache_write_tokens + usage.cache_read_tokens
        if u.get("output_tokens") is not None:
            usage.output_tokens = u["output_tokens"]


def _close(pool) -> None:
    if pool is None:
        return
    try:
        pool.close()
    except Exception:  # noqa: BLE001 - closing is best-effort
        pass


def _with_max_tokens(profile: ModelProfile, max_tokens: int) -> ModelProfile:
    from dataclasses import replace

    return replace(profile, max_tokens=max_tokens)


# ---------------------------------------------------------------------------------------------- hosted models' health

HOSTED_BACKOFF = (0.5, 1.0, 2.0, 4.0)  # seconds before the next call to a hosted model after 1, 2, 3, 4+ failures
HOSTED_FAILS_PAUSE = 4                 # failed calls in a row after which a hosted model is not called until resume


def _key_print(profile: ModelProfile) -> str:
    """A short hash of the key the profile uses now ("" without one): tells a new key from a refused one."""
    import hashlib

    try:
        key = profile.api_key() or ""
    except RuntimeError:
        key = ""
    return hashlib.sha256(key.encode()).hexdigest()[:16] if key else ""


class Health:
    """The session's view of each hosted model (Planner, helper and advisor calls; the Reactive loop keeps its own):
    after a failure the next call waits HOSTED_BACKOFF; HOSTED_FAILS_PAUSE failures in a row pause the model until
    resume() (you said resume, or a new task); a refused key (HTTP 401/403) turns it off for the session, until its
    key changes. Each of those is said once, in one plain line (through the spend ledger's notices), and later calls
    fail at once with that line, without a request."""

    def __init__(self, backoff: tuple = HOSTED_BACKOFF, pause_after: int = HOSTED_FAILS_PAUSE, sleep=time.sleep):
        self.backoff, self.pause_after, self.sleep = backoff, pause_after, sleep
        self._lock = threading.Lock()
        self._row: dict[tuple, int] = {}
        self._paused: dict[tuple, str] = {}
        self._off: dict[tuple, tuple[str, str, int]] = {}   # model -> (line, key print, status)

    @staticmethod
    def _key(profile: ModelProfile) -> tuple:
        return (profile.provider, profile.base_url, profile.model)

    def before(self, client, cancel: threading.Event | None = None) -> None:
        p = client.profile
        k = self._key(p)
        with self._lock:
            off, paused, row = self._off.get(k), self._paused.get(k), self._row.get(k, 0)
        if off is not None:
            if off[1] == _key_print(p):
                raise ModelError(off[0], off[2])
            with self._lock:
                self._off.pop(k, None)  # another key: try it
        if paused:
            raise ModelError(paused)
        if row:
            wait = self.backoff[min(row, len(self.backoff)) - 1] if self.backoff else 0.0
            if wait > 0:
                if cancel is not None:
                    cancel.wait(wait)
                else:
                    self.sleep(wait)

    def after(self, client, error: BaseException | None) -> None:
        from wingman.live import spend

        p = client.profile
        k = self._key(p)
        if error is None:
            with self._lock:
                self._row.pop(k, None)
            return
        if isinstance(error, spend.CapReached):
            return
        status = getattr(error, "status", 0)
        detail = str(error).lower()
        line = ""
        if status in (401, 403) and p.key_provider is not None and not ("moderation" in detail or
                                                                      "guardrail" in detail):
            # (a model the local Ollama app relays has no key of ours: signing in there is retried, not remembered)
            line = f"⛔ Off for this session until its key changes: {' '.join(str(error).split())[:300]}"
            with self._lock:
                self._off[k] = (line, _key_print(p), status)
                self._row.pop(k, None)
        else:
            with self._lock:
                row = self._row[k] = self._row.get(k, 0) + 1
                if row >= self.pause_after and k not in self._paused:
                    first = " ".join(str(error).split())[:120]
                    line = self._paused[k] = (f"⏸  {p.name} failed {row} times in a row ({first}), so Wingman stops "
                                              "calling it until you say resume or start a new task.")
        if line and not client.says_own_errors:
            spend.ledger()._notice(line)

    def resume(self) -> None:
        """You said resume, or a new task began: paused models are tried again (a refused key stays off)."""
        with self._lock:
            self._paused.clear()
            self._row.clear()


health = Health()
_CLIENTS: "weakref.WeakSet[_HttpClient]" = weakref.WeakSet()


def release_after_task(keep: set[str] = frozenset()) -> list[str]:
    """A task ended: every hosted client used since the last time lets go of its connections, and every local Ollama
    model used since then that is not in `keep` (the models the next task needs at once) is unloaded. Returns the
    local models unloaded. A client with a call in flight lets go when it ends; a local model in use is kept."""
    unloaded = []
    for client in list(_CLIENTS):
        box = client._box
        with box["lock"]:
            used, busy = box["used"], box["busy"]
        if not used:
            continue
        if not client.profile.local:
            client.release()
        elif client.profile.model not in keep and not busy and isinstance(client, OllamaClient):
            if client.unload():
                unloaded.append(client.profile.model)
            with box["lock"]:
                box["used"] = False
        else:
            with box["lock"]:
                box["used"] = False
    return sorted(set(unloaded))


def forget_clients() -> None:
    """Tests: no client made before counts as used by the next task."""
    _CLIENTS.clear()


CLIENTS = {"ollama": OllamaClient, "openai": OpenAICompatClient, "anthropic": AnthropicClient,
           "openrouter": OpenRouterClient, "ollama-cloud": OllamaClient}


def make_client(profile: ModelProfile, transport: httpx.BaseTransport | None = None) -> ModelClient:
    return CLIENTS[profile.provider](profile, transport)


def check_reachable(profile: ModelProfile, transport: httpx.BaseTransport | None = None) -> str:
    """Return a one-line status for `wingman doctor --models`. Never spends tokens: it only reads the
    provider's model list."""
    try:
        base = profile.base_url.rstrip("/")
        with http_client(timeout=5, transport=transport) as http:
            if profile.provider == "ollama-cloud":
                key = profile.api_key()
                r = http.post(f"{base}/api/show", json={"model": profile.model},
                              headers={"Authorization": f"Bearer {key}"} if key else {})
                if r.status_code == 200:
                    return "ready (model found, no tokens spent; the key is checked on the first call)"
                from wingman.secrets import redact

                return f"HTTP {r.status_code}: {redact(r.text)[:100]}"
            if profile.provider == "ollama":
                names = {m["name"] for m in http.get(f"{base}/api/tags").json().get("models", [])}
                if profile.model in names or f"{profile.model}:latest" in names:
                    return "ready"
                return f"Ollama is up but {profile.model} is not pulled (ollama pull {profile.model})"
            if profile.provider in ("openai", "openrouter"):
                key = profile.api_key()
                r = http.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"} if key else {})
                if r.status_code >= 400:
                    return f"HTTP {r.status_code}"
                ids = {m.get("id") for m in r.json().get("data", []) if isinstance(m, dict)}
                if ids and profile.model not in ids:
                    return f"up, but {profile.model} is not in its model list"
                return "ready"
            # Anthropic: reading the model is free and checks the key and the model id together.
            r = http.get(f"{base}/v1/models/{profile.model}",
                         headers={"x-api-key": profile.api_key() or "", "anthropic-version": ANTHROPIC_VERSION})
            if r.status_code == 200:
                return "ready (key and model checked, no tokens spent)"
            if r.status_code in (401, 403):
                return f"API key rejected (HTTP {r.status_code})"
            if r.status_code == 404:
                return f"unknown model {profile.model}"
            return f"HTTP {r.status_code}"
    except Exception as e:  # noqa: BLE001 - a status line, not control flow
        from wingman.secrets import redact

        return f"unavailable: {redact(tls_problem(e, urlsplit(profile.base_url).hostname or '') or str(e))}"
