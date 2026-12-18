"""The spend ledger: what every call that leaves the Mac costs, and the caps that stop them.

One ledger per process (`ledger()`), fed by the model clients themselves (models._HttpClient.stream): whatever makes
a hosted call (the Reactive model, a hosted text brain, the advisor, the careful / coder / triage / checking roles,
script authoring, a Settings test) is admitted here before it is sent and charged here when it ends.

- Price: from the usage the provider returned, at the profile's list prices (models.cost_usd). A token count the
  provider did not return is filled with a conservative estimate (the request's size for input, the call's output
  cap for output), so a call that was answered is never charged $0. A profile with no prices set is charged at
  DEFAULT_PRICES, said once. A request the server refused (an HTTP error) or that never reached it bills nothing:
  its reservation is released.
- Caps: a rolling hour (hard, default $5.00), a soft target per hour ($0.50: the Reactive loop slows near it and the
  advisor waits past it; the local models carry on) and a calendar day (hard, default $10.00). Each call in flight
  holds a reservation of the most it can cost, so parallel calls cannot overshoot a cap. At a hard cap no hosted call
  is started (CapReached, with one plain line). Only he raises a cap, in Settings or the config file.
- The day and the last hour are kept in <home>/spend.json, so a restart resets neither. A record that cannot be read
  counts as the cap reached (fails closed), and the line says how to start again. A record that can be read but not
  written (a read-only home) is counted from in memory for the session, starting from its day total, said once.
  A clock set back across midnight never resets the day's spend.
- An hourly or daily cap of $0 means hosted models are off (state "off", said once), not a pause.
- Per task: begin_task() .. task_spend(): the task's hosted cost by role and model, and the day's running total.
"""

from __future__ import annotations

import errno
import fcntl
import json
import math
import os
import threading
import time
import weakref
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from wingman.models import ModelError

RATE_WINDOW_S = 60.0
HOUR_S = 3600.0
START_INPUT_TOKENS = 1500   # a request's size when nothing better is known: a generous frame and prompt
START_OUTPUT_TOKENS = 16
# Prices (USD per million tokens, input / output) for a hosted profile that has none set: at or above the list price
# of the dearest models Settings offers, so an unpriced model is never counted as cheaper than it is.
DEFAULT_PRICES = (15.0, 75.0)
IMAGE_TOKENS = 1600         # an image whose size cannot be read: about a 1568 px screenshot
FILE_NAME = "spend.json"
RESERVED_S = 600.0          # another process's calls in flight count this long after it last wrote (then: it died)
BUCKET_S = 30.0             # the record keeps a run's last hour in buckets this long (a small file at 8 calls a second)
HOURLY_CAP, SOFT_TARGET, DAILY_CAP = 5.00, 0.50, 10.00


class CapReached(ModelError):
    """No hosted call was started: a hard cap is reached (cap: "hourly", "daily", or "ledger" when the record cannot
    be read). The message is the one plain line to say."""

    def __init__(self, line: str, cap: str):
        super().__init__(line)
        self.cap = cap


@dataclass
class Ticket:
    """One hosted call in flight: what it reserved against the caps until it is settled."""

    id: int
    profile: object
    role: str
    input_tokens: int
    amount: float


def money(x: float) -> str:
    """$5.00, $0.123, $0.0004, <$0.0001, $0."""
    if x <= 0:
        return "$0"
    if x >= 0.995:
        return f"${x:.2f}"
    if x >= 0.01:
        return f"${x:.3f}"
    return f"${x:.4f}" if x >= 0.00005 else "<$0.0001"


def _today(when: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(when))


def request_tokens(*texts: str, image: bytes | None = None) -> int:
    """About how many tokens a request is: its text at 3.5 characters a token (more than English prose, ~4), plus the
    image at width x height / 750 (Anthropic's rule; the others are close), read from the JPEG."""
    n = math.ceil(sum(len(t or "") for t in texts) / 3.5)
    if image:
        try:
            import io

            from PIL import Image

            with Image.open(io.BytesIO(image)) as im:
                w, h = im.size
            n += max(85, math.ceil(w * h / 750))
        except Exception:  # noqa: BLE001 - not an image PIL reads: the generous default
            n += IMAGE_TOKENS
    return n


class Spend:
    """The ledger. `profile`: the prices for a charge that names none."""

    def __init__(self, profile=None, clock: Callable[[], float] = time.time, *, hourly: float = HOURLY_CAP,
                 soft: float = SOFT_TARGET, daily: float = DAILY_CAP, path: Path | None = None):
        self.profile = profile
        self.clock = clock
        self.hourly, self.soft, self.daily = float(hourly), float(soft), float(daily)
        self.path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        self.started = clock()
        self.total = 0.0         # this session
        self.task_total = 0.0
        self.calls = 0
        self.estimated = 0       # calls charged an estimate for a token count the provider did not return
        self.tokens_in = 0
        self.tokens_out = 0
        self.tokens_cached = 0
        self._worst: dict[str, float] = {}   # the most one call of each model has cost
        self._log: deque = deque()   # (when, cost) of this process's calls in the last hour, wall clock
        self.day = _today(self.started)
        self.own_day = 0.0           # this process's spend today
        # Other Wingman runs today (earlier ones, or one running beside this), from the record: their calls in the
        # last hour and their spend today. Each run keeps its own entry there (_save), so none is counted twice.
        self._others_hour: list[tuple[float, float]] = []
        self._others_day = 0.0
        self._others_flight: list[tuple[float, float]] = []  # (as of, reserved): their calls in flight, per run
        self._seen_sig = None        # the record as this process last read or wrote it (mtime, size)
        self._run_id = f"{os.getpid()}-{os.urandom(4).hex()}"
        self.broken = ""         # the line, when the record cannot be read: every hosted call is refused
        self._broken_sig = None
        self._reserved: dict[int, Ticket] = {}
        self._ids = 0
        self._task: dict[tuple[str, str], dict] = {}
        self._unpriced: set[str] = set()
        self._write_said = False
        self.read_only = False   # the record can be read but not written here: counted in memory from its totals
        self._off_said = False
        self.notices: list[str] = []   # plain lines said once (an unpriced model, a record that cannot be written)
        self._listeners: list = []
        self._load()

    # ------------------------------------------------------------------ settings and listeners

    def set_caps(self, hourly: float, soft: float, daily: float) -> None:
        with self._lock:
            self.hourly, self.soft, self.daily = float(hourly), float(soft), float(daily)
        self._tell("spend")

    def listen(self, fn: Callable[[str, str], None]) -> None:
        """fn(kind, line) on a change: "spend" (a call was charged or settled; line ""), "notice" (a plain line to say
        once) or "cap" (a hard cap is reached: its line). A bound method is held weakly."""
        ref = weakref.WeakMethod(fn) if hasattr(fn, "__self__") else (lambda f=fn: f)
        with self._lock:
            self._listeners.append(ref)

    def _tell(self, kind: str, line: str = "") -> None:
        with self._lock:
            self._listeners = [r for r in self._listeners if r() is not None]
            listeners = [r() for r in self._listeners]
        for fn in listeners:
            try:
                fn(kind, line)
            except Exception:  # noqa: BLE001 - a listener's hiccup never stops a call
                pass

    def _notice(self, line: str) -> None:
        self.notices.append(line)
        self._tell("notice", line)

    # ------------------------------------------------------------------ prices

    def _prices(self, profile):
        """The profile's prices, or DEFAULT_PRICES (said once per model) when it has none."""
        profile = profile if profile is not None else self.profile
        default = SimpleNamespace(input_usd_per_mtok=DEFAULT_PRICES[0], output_usd_per_mtok=DEFAULT_PRICES[1],
                                  cached_input_usd_per_mtok=None)
        if profile is None:
            return default
        if float(getattr(profile, "input_usd_per_mtok", 0.0) or 0.0) or \
                float(getattr(profile, "output_usd_per_mtok", 0.0) or 0.0):
            return profile
        name = str(getattr(profile, "name", "") or getattr(profile, "model", "") or "a model")
        with self._lock:
            new = name not in self._unpriced
            self._unpriced.add(name)
        if new:
            self._notice(f"💲 {name} has no prices set, so its calls are counted at ${DEFAULT_PRICES[0]:.0f} in and "
                         f"${DEFAULT_PRICES[1]:.0f} out per million tokens (a high default) until its prices are set "
                         "in its model entry.")
        return default

    def _out_cap(self, profile) -> int:
        profile = profile if profile is not None else self.profile
        return int(getattr(profile, "max_tokens", 0) or 0) or START_OUTPUT_TOKENS

    def estimate(self, input_tokens: int, output_tokens: int = START_OUTPUT_TOKENS, profile=None) -> float:
        from wingman.models import Usage, cost_usd

        return cost_usd(Usage(input_tokens=input_tokens, output_tokens=output_tokens), self._prices(profile))

    def reserve(self, profile=None) -> float:
        """The most one call of `profile` may cost before its size is known: the start estimate with its whole output
        cap, or the dearest call so far."""
        model = str(getattr(profile if profile is not None else self.profile, "model", "") or "")
        return max(self._worst.get(model, 0.0), self.estimate(START_INPUT_TOKENS, self._out_cap(profile), profile))

    # ------------------------------------------------------------------ admitting and charging

    def admit(self, profile, input_tokens: int, role: str = "") -> Ticket:
        """Before a hosted call is sent: reserve the most it can cost (its request as measured, its whole output cap),
        or refuse it with CapReached when that could pass a hard cap."""
        amount = self.estimate(input_tokens, self._out_cap(profile), profile)
        with self._lock:
            self._refresh_others()
            self._roll()
            line, cap = self._blocked(amount)
            if line:
                refused = CapReached(line, cap)
            else:
                self._ids += 1
                ticket = Ticket(self._ids, profile, role, input_tokens, amount)
                self._reserved[ticket.id] = ticket
                self._save(self.clock())  # other processes count this call's reservation too
        if line:
            self._tell("cap", line)
            raise refused
        return ticket

    def settle(self, ticket: Ticket, usage, answered: bool = True) -> float:
        """A call ended; its reservation goes. answered: the server took the request (else it refused it or was never
        reached: no charge)."""
        if not answered:
            with self._lock:
                self._reserved.pop(ticket.id, None)
                self._save(self.clock())
            self._tell("spend")
            return 0.0
        return self._charge(usage, ticket.input_tokens, ticket.profile, ticket.role, ticket.id)

    def charge(self, usage, request_tokens: int = 0, profile=None, role: str = "") -> float:
        """Meter one call that was not admitted here (a brain that reports its own usage): from its usage, or (none
        came back) an estimate from its request size, never $0."""
        return self._charge(usage, request_tokens or START_INPUT_TOKENS, profile, role)

    def _charge(self, usage, input_estimate: int, profile, role: str, ticket: int | None = None) -> float:
        from wingman.models import Usage, cost_usd

        profile = profile if profile is not None else self.profile
        got_in = getattr(usage, "input_tokens", None) if usage is not None else None
        got_out = getattr(usage, "output_tokens", None) if usage is not None else None
        estimated = got_in is None or got_out is None
        out = got_out if got_out is not None else self._out_cap(profile)
        if getattr(usage, "final", None) is False:
            # It did not end with the provider's final usage (cancelled, or an error mid-stream): what it reported
            # so far is provisional, and the provider bills what was generated, thinking included. Charged the
            # larger of that and the text received (plus a little still on its way); for a model that may think
            # unseen, its whole output cap.
            estimated = True
            seen = math.ceil(int(getattr(usage, "received_chars", 0) or 0) / 3.5) + START_OUTPUT_TOKENS
            guess = max(seen, self._out_cap(profile)) if getattr(usage, "may_think", True) else seen
            out = max(got_out or 0, guess)
        filled = Usage(input_tokens=got_in if got_in is not None else input_estimate,
                       output_tokens=out,
                       cache_read_tokens=getattr(usage, "cache_read_tokens", None),
                       cache_write_tokens=getattr(usage, "cache_write_tokens", None))
        cost = cost_usd(filled, self._prices(profile))
        if usage is not None:
            try:
                usage.charged = cost  # metered: whoever sees this usage next does not charge it again
            except AttributeError:
                pass
        model = str(getattr(profile, "model", "") or getattr(profile, "name", "") or "?")
        role = role or str(getattr(profile, "name", "") or "hosted call")
        with self._lock:  # the reservation goes as the charge comes, so no admit in between sees neither
            self._reserved.pop(ticket, None)
            now = self.clock()
            self._roll(now)
            self.total += cost
            self.task_total += cost
            self.calls += 1
            self.estimated += estimated
            self.tokens_in += filled.input_tokens or 0
            self.tokens_out += filled.output_tokens or 0
            self.tokens_cached += filled.cache_read_tokens or 0
            self._worst[model] = max(self._worst.get(model, 0.0), cost)
            b = self._task.setdefault((role, model), {"role": role, "model": model, "cost": 0.0, "calls": 0,
                                                      "estimated": 0})
            b["cost"] += cost
            b["calls"] += 1
            b["estimated"] += estimated
            self._log.append((now, cost))
            self.own_day += cost
            self._save(now)
            line, _ = self._blocked(0.0)
        self._tell("spend")
        if line:
            self._tell("cap", line)
        return cost

    # ------------------------------------------------------------------ reading

    @property
    def day_total(self) -> float:
        return self.own_day + self._others_day

    def _hour_calls(self) -> list[tuple[float, float]]:
        return [*self._log, *self._others_hour]

    def last_hour(self) -> float:
        with self._lock:
            now = self.clock()
            return sum(c for t, c in self._hour_calls() if now - t <= HOUR_S)

    def today(self) -> float:
        with self._lock:
            self._roll()
            return self.day_total

    def per_hour(self) -> float:
        """The current rate: what the last minute cost, as dollars an hour (the whole run while it is shorter,
        counted as at least 20 s)."""
        with self._lock:
            now = self.clock()
            span = max(20.0, min(RATE_WINDOW_S, now - self.started))
            return sum(c for t, c in self._log if now - t <= span) * 3600 / span

    def mean_call(self) -> float:
        return self.total / self.calls if self.calls else 0.0

    def reserved(self) -> float:
        with self._lock:
            return sum(t.amount for t in self._reserved.values())

    def throttled(self) -> bool:
        """At or past the soft target in the last hour: slow down, and use a local model where there is one."""
        hour = self.last_hour()
        return hour >= self.soft if self.soft > 0 else hour > 0

    def blocked(self, profile=None, more: int = 0) -> str:
        """The plain line when a hard cap is reached, or (with `profile`) when one more call of it, at its start
        estimate, could pass one on top of the calls in flight and `more` calls about to start; else ""."""
        with self._lock:
            self._roll()
            return self._blocked(self.reserve(profile) * (1 + more) if profile is not None else 0.0)[0]

    def _blocked(self, extra: float) -> tuple[str, str]:
        """(line, cap): a new call reserving `extra` could pass a cap (extra 0: a cap is reached now)."""
        if self.broken:
            return self.broken, "ledger"
        if off := self._off():
            return off, "off"
        hour, day = self.last_hour(), self.day_total
        now = self.clock()
        flight = sum(r for at, r in self._others_flight if now - at <= RESERVED_S)  # a run that died stops counting
        pending = self.reserved() + flight + extra if extra else 0.0
        if (hour + pending > self.hourly) if extra else hour >= self.hourly:
            near = "" if hour >= self.hourly else ", and the next call could pass it"
            return (f"⏸  Paused: hosted models reached the hourly cap ({money(self.hourly)}: {money(hour)} spent in "
                    f"the last hour{near}). Wait {self._frees_in(pending)}, raise the cap in Settings ▸ Behaviour, "
                    "or carry on with a local model and say resume.", "hourly")
        if (day + pending > self.daily) if extra else day >= self.daily:
            near = "" if day >= self.daily else ", and the next call could pass it"
            return (f"⏸  Paused: hosted models reached today's cap ({money(self.daily)}: {money(day)} spent "
                    f"today{near}). Wait until midnight, raise the cap in Settings ▸ Behaviour, or carry on with a "
                    "local model and say resume.", "daily")
        return "", ""

    def _off(self) -> str:
        """The plain line when a cap of $0 turns hosted models off (not a pause: local models carry on), else ""."""
        which = "hourly cap" if self.hourly <= 0 else "daily cap" if self.daily <= 0 else ""
        if not which:
            return ""
        return (f"Hosted models are off: the {which} is $0. Local models carry on; to use a hosted model, raise it in "
                "Settings ▸ Behaviour.")

    def _frees_in(self, pending: float) -> str:
        """How long until the last hour's spend leaves room again (the oldest calls leave the hour first)."""
        now, left = self.clock(), self.last_hour() + pending
        for t, c in sorted(self._hour_calls()):
            left -= c
            if left < self.hourly:
                return f"about {max(1, math.ceil(max(t + HOUR_S - now, 0.0) / 60))} min"
        return "up to an hour"

    def state(self) -> dict:
        """For the panel: spent this hour and today, the rate, the caps, and "ok" / "throttled" / "paused" (cap: which
        one, line: what was said) / "off" (a cap of $0: hosted models are off, said once), and task_cost: the current
        task's spend so far."""
        with self._lock:
            self._roll()
            line, cap = self._blocked(0.0)
            per = self.per_hour()
            slow = self.throttled() or (self.soft > 0 and per >= self.soft)
            state = ("off" if cap == "off" else "paused") if line else "throttled" if slow else "ok"
            tell = state == "off" and not self._off_said
            self._off_said = state == "off"
            out = {"hour": round(self.last_hour(), 4), "day": round(self.day_total, 4), "per_hour": round(per, 3),
                   "hourly_cap": self.hourly, "soft_target": self.soft, "daily_cap": self.daily,
                   "state": state, "cap": cap, "line": line, "task_cost": round(self.task_total, 4)}
        if tell:
            self._notice(line)
        return out

    # ------------------------------------------------------------------ per task

    def begin_task(self) -> None:
        with self._lock:
            self.task_total = 0.0
            self._task = {}

    def task_spend(self) -> dict:
        """This task's hosted spend: {"cost", "by": [{"role", "model", "cost", "calls", "estimated"}], "day"}."""
        with self._lock:
            by = [dict(b, cost=round(b["cost"], 6)) for b in sorted(self._task.values(), key=lambda b: -b["cost"])]
            return {"cost": round(self.task_total, 6), "by": by, "day": round(self.today(), 6)}

    # ------------------------------------------------------------------ the day record (<home>/spend.json)

    def _roll(self, now: float | None = None) -> None:
        self._heal()
        now = self.clock() if now is None else now
        today = _today(now)
        if today > self.day:  # a new day starts at $0 (the rolling hour goes on across midnight); a clock set back
            self.day, self.own_day, self._others_day = today, 0.0, 0.0  # keeps the later day and its larger total
        while self._log and now - self._log[0][0] > HOUR_S:
            self._log.popleft()

    def _read(self) -> dict | None:
        """The record as written ({"runs": {run: {"day", "total", "hour": [[when, cost], ...]}}}); None when there is
        none yet; ValueError (why) when it cannot be read."""
        assert self.path is not None
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as e:
            raise ValueError(f"it cannot be opened: {getattr(e, 'strerror', None) or e}") from e
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ValueError("it is not valid JSON") from e

        def amount(v) -> bool:
            return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0

        runs = data.get("runs") if isinstance(data, dict) else None
        if not isinstance(runs, dict):
            raise ValueError("it does not list Wingman's runs")
        self._seen_sig = self._sig()
        for run in runs.values():
            if not isinstance(run, dict) or not isinstance(run.get("day"), str):
                raise ValueError("a run in it does not say which day it is for")
            if not amount(run.get("total")):
                raise ValueError("a run's total in it is not an amount of money")
            hour = run.get("hour", [])
            if not isinstance(hour, list) or not all(isinstance(x, list) and len(x) == 2 and all(map(amount, x))
                                                     for x in hour):
                raise ValueError("a run's last hour in it is not a list of calls")
            if not all(amount(run.get(k, 0)) for k in ("reserved", "at")):
                raise ValueError("a run's calls in flight in it are not an amount of money")
        return data

    def _refresh_others(self) -> None:
        """Just before a call is admitted: what other Wingman processes spent and have in flight, read again whenever
        the record changed since this process last read or wrote it (a stat: cheap)."""
        now = self.clock()
        if self.path is None or self.broken or self._sig() == self._seen_sig:
            return
        try:
            self.path.stat()
            data = self._read_locked()
        except FileNotFoundError:
            return
        except ValueError as e:
            self._fail_closed(str(e))
            return
        except OSError as e:
            self._fail_closed(f"its lock cannot be taken: {e.strerror or e}")
            return
        self._others(data, now)

    def _read_locked(self) -> dict | None:
        """The record, read under its lock; in a home that cannot be written to (no lock file can be made there), read
        without it, and this session counts in memory from what it holds (read_only, said once)."""
        try:
            with self._locked():
                return self._read()
        except Spend._NoLock:
            data = self._read()
            if not self.read_only:
                self.read_only = True
                runs = (data or {}).get("runs") or {}
                day = sum(float(r["total"]) for r in runs.values() if r["day"] == max(_today(self.clock()), self.day))
                self._notice(f"⚠️  The spend record {self.path} can be read but not written here, so this session "
                             f"counts spend in memory from today's recorded {money(day)}; a restart would not know "
                             "this session's spend.")
            return data

    def _others(self, data: dict | None, now: float) -> dict:
        """The other runs in the record, and what they add up to now (their calls in the last hour, today's total)."""
        runs = {k: v for k, v in ((data or {}).get("runs") or {}).items() if k != self._run_id}
        today = max(_today(now), self.day)  # a clock set back across midnight: still the later day
        self._others_hour = [(float(t), float(c)) for r in runs.values() for t, c in r.get("hour", [])
                             if now - t <= HOUR_S]
        self._others_day = sum(float(r["total"]) for r in runs.values() if r["day"] == today)
        self._others_flight = [(float(r.get("at", 0)), float(r.get("reserved", 0))) for r in runs.values()
                               if r.get("reserved")]
        # a run with nothing left in the last hour and from another day says nothing any more
        return {k: v for k, v in runs.items() if v["day"] == today or any(now - t <= HOUR_S for t, _ in v["hour"])}

    def _sig(self):
        try:
            st = self.path.stat()
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def _heal(self) -> None:
        """A broken record is read again once the file changed (he moved it away or put it right)."""
        if self.broken and self.path is not None and self._sig() != self._broken_sig:
            self.broken = ""
            self._load()

    def _fail_closed(self, why: str) -> None:
        self._broken_sig = self._sig()
        self.broken = (f"⏸  Paused: the spend record {self.path} cannot be read ({why}), so today's cap counts as "
                       "reached and no hosted model is called. To start the count again, move that file away (for "
                       f"example rename it to {FILE_NAME}.old), then say resume.")

    def _load(self) -> None:
        if self.path is None:
            return
        now = self.clock()
        self.day = _today(now)
        try:
            self.path.stat()
        except FileNotFoundError:  # no record yet: nothing to read (and no lock file made for it)
            return
        except OSError:
            pass  # there, but not readable: _read says why, and it fails closed
        try:
            data = self._read_locked()
        except ValueError as e:
            self._fail_closed(str(e))
            return
        except OSError as e:  # its lock cannot be taken: what it holds cannot be trusted either
            self._fail_closed(f"its lock cannot be taken: {e.strerror or e}")
            return
        self._others(data, now)

    def reload(self) -> None:
        """Read the record again (he moved a broken one away and said resume)."""
        with self._lock:
            self.broken = ""
            self._load()
        self._tell("spend")

    def _save(self, now: float) -> None:
        """This run's entry in the record (its spend today, its calls in the last hour in BUCKET_S buckets, each
        dated by its last call so it leaves the hour late, never early, and what its calls in flight reserve, as of
        `at`), written under a file lock beside the other runs' entries, which are read again meanwhile."""
        if self.path is None or self.broken or self.read_only:
            return
        try:
            with self._locked():
                try:
                    data = self._read()
                except ValueError as e:
                    self._fail_closed(str(e))
                    return
                runs = self._others(data, now)
                buckets: dict[int, list[float]] = {}
                for t, c in self._log:
                    b = buckets.setdefault(int(t // BUCKET_S), [t, 0.0])
                    b[0], b[1] = max(b[0], t), b[1] + c
                runs[self._run_id] = {"day": self.day, "total": round(self.own_day, 8),
                                      "hour": [[round(t, 3), round(c, 8)] for t, c in sorted(buckets.values())],
                                      "reserved": round(sum(t.amount for t in self._reserved.values()), 8),
                                      "at": round(now, 3)}
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(json.dumps({"runs": runs}), encoding="utf-8")
                os.replace(tmp, self.path)
                self._seen_sig = self._sig()
        except OSError as e:
            if not self._write_said:
                self._write_said = True
                self._notice(f"⚠️  The spend record {self.path} cannot be written ({e.strerror or e}): today's spend "
                             "is still counted while Wingman runs, but a restart would not know it.")

    class _NoLock(OSError):
        """The lock file cannot be made: the home is read-only (or not ours to write)."""

    class _FileLock:
        def __init__(self, path: Path):
            self.path = path

        def __enter__(self):
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.f = open(self.path, "a")  # noqa: SIM115 - held for the block
            except OSError as e:
                if e.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
                    raise Spend._NoLock(e.errno, e.strerror) from e
                raise
            fcntl.flock(self.f, fcntl.LOCK_EX)
            return self

        def __exit__(self, *exc):
            fcntl.flock(self.f, fcntl.LOCK_UN)
            self.f.close()

    def _locked(self) -> "Spend._FileLock":
        assert self.path is not None
        return Spend._FileLock(self.path.with_name(self.path.name + ".lock"))


def cap_of(line: str) -> str:
    """Which cap a pause line is about ("hourly", "daily", "ledger"), else the line itself: a cap is said once however
    its amounts move."""
    for key, words in (("hourly", "the hourly cap ("), ("daily", "today's cap ("), ("ledger", "the spend record ")):
        if line.startswith("⏸  Paused: ") and words in line:
            return key
    return "off" if line.startswith("Hosted models are off: ") else line


def soft_line(hour: float, per_hour: float, soft: float) -> str:
    """The plain line for the soft target (state "throttled"): which limit, how much, and what he can do."""
    if soft <= 0:  # a target of $0: every hosted call is past it; no "$0.00 an hour" to show
        return ("Slowing down: the spend target is $0, so hosted models are used as little as possible: fewer "
                "requests go out and the advisor waits. Raise “Slow down above” in Settings ▸ Behaviour, or carry on "
                "with a local model.")
    spent = f"${hour:.2f} spent in the last hour" if hour >= soft else f"spending ${per_hour:.2f} an hour"
    return (f"Slowing down: hosted models are at the spend target (${soft:.2f} an hour: {spent}), so fewer requests "
            "go out and the advisor waits. Wait for the hour's spend to fall, raise “Slow down above” in Settings ▸ "
            "Behaviour, or carry on with a local model.")


def task_line(spent: dict) -> str:
    """A task's hosted spend in one line (`wingman run`): what it cost by role and model, and today's total."""
    from wingman.live.words import role_words  # the panel's names for the roles, never the internal ones

    cost, by, day = float(spent.get("cost") or 0.0), spent.get("by") or [], float(spent.get("day") or 0.0)
    if not by:
        return f"hosted spend: $0 (local models only) · today {money(day)}"
    parts = ", ".join(f"{role_words(b['role'])} {b['model']} {money(b['cost'])}" + (f" ×{b['calls']}" if b["calls"] > 1 else "")
                      + (" (estimated)" if b.get("estimated") else "") for b in by)
    return f"hosted spend: {money(cost)} ({parts}) · today {money(day)}"


# ---------------------------------------------------------------------------------------------- the process's ledger

_ledger: Spend | None = None
_ledger_lock = threading.Lock()
_roles = threading.local()


def _path_for(home) -> Path | None:
    """Where the day record lives: in his own home folder (~/.wingman, or WINGMAN_HOME), whatever home a run uses
    for its memory (the benchmark's fresh ones spend from the same day); None (kept in memory only) for no home."""
    from wingman.config import DEFAULT_HOME

    return DEFAULT_HOME / FILE_NAME if home is not None else None


def ledger() -> Spend:
    """The process's ledger (until configure() is called: the default home and caps)."""
    global _ledger
    with _ledger_lock:
        if _ledger is None:
            _ledger = Spend(path=_path_for("~"))
        return _ledger


def configure(settings) -> Spend:
    """The ledger for these settings: their home's record and their caps (the same ledger again for the same home,
    with the caps updated)."""
    global _ledger
    path = _path_for(getattr(settings, "home", None))
    caps = (settings.spend_hourly_cap, settings.spend_soft_target, settings.spend_daily_cap)
    with _ledger_lock:
        if _ledger is None or _ledger.path != path:
            _ledger = Spend(path=path, hourly=caps[0], soft=caps[1], daily=caps[2])
            return _ledger
        current = _ledger
    current.set_caps(*caps)
    return current


def use(ledger_: Spend | None) -> None:
    """Install a ledger (tests: one in memory)."""
    global _ledger
    with _ledger_lock:
        _ledger = ledger_


def role() -> str:
    """The role of the model call this thread is making ("" when no caller said: the client's own)."""
    stack = getattr(_roles, "stack", None)
    return stack[-1] if stack else ""


def push_role(name: str) -> None:
    if not hasattr(_roles, "stack"):
        _roles.stack = []
    _roles.stack.append(name)


def pop_role(name: str) -> None:
    stack = getattr(_roles, "stack", None) or []
    for i in range(len(stack) - 1, -1, -1):
        if stack[i] == name:
            del stack[i]
            return
