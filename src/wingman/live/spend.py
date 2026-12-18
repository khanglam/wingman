"""What a cloud model costs, from the usage each call returns, at the profile's list prices (models.cost_usd).

One Spend lives as long as the engine (the session's total and the rate over the last hour); each task's own share is
kept apart (task_total). A call that returns no usage (a stream cut after its answer) is charged an estimate from its
request size, never 0. The hard cap reserves, for each call still in flight, the most a call has cost so far (at the
start a conservative estimate), so overlapping calls cannot overshoot it.
"""

from __future__ import annotations

import time
from collections import deque
from typing import Callable

RATE_WINDOW_S = 60.0
START_INPUT_TOKENS = 1500   # the reserve per call in flight before any call was metered: a generous frame and prompt
START_OUTPUT_TOKENS = 16


class Spend:
    def __init__(self, profile, clock: Callable[[], float] = time.monotonic):
        self.profile = profile
        self.clock = clock
        self.started = clock()
        self.total = 0.0
        self.task_total = 0.0
        self.calls = 0
        self.estimated = 0       # calls charged an estimate (no usage came back)
        self.tokens_in = 0
        self.tokens_out = 0
        self.tokens_cached = 0
        self.worst = 0.0         # the most one call has cost
        self._log: deque = deque()   # (when, cost) for the last hour

    def begin_task(self) -> None:
        self.task_total = 0.0

    def estimate(self, input_tokens: int, output_tokens: int = START_OUTPUT_TOKENS) -> float:
        from wingman.models import Usage, cost_usd

        if self.profile is None:
            return 0.0
        return cost_usd(Usage(input_tokens=input_tokens, output_tokens=output_tokens), self.profile)

    def charge(self, usage, request_tokens: int = 0) -> float:
        """Meter one call: from its usage, or (none came back) an estimate from its request size."""
        from wingman.models import cost_usd

        if self.profile is None or (usage is None and not request_tokens):
            return 0.0
        if usage is None:
            cost = self.estimate(request_tokens)
            self.estimated += 1
            self.tokens_in += request_tokens
        else:
            cost = cost_usd(usage, self.profile)
            self.tokens_in += usage.input_tokens or 0
            self.tokens_out += usage.output_tokens or 0
            self.tokens_cached += getattr(usage, "cache_read_tokens", 0) or 0
        now = self.clock()
        self.total += cost
        self.task_total += cost
        self.calls += 1
        self.worst = max(self.worst, cost)
        self._log.append((now, cost))
        while self._log and now - self._log[0][0] > 3600:
            self._log.popleft()
        return cost

    def reserve(self) -> float:
        """What one call still in flight may cost, for the hard cap: the worst call so far, or the start estimate."""
        return max(self.worst, self.estimate(START_INPUT_TOKENS))

    def last_hour(self) -> float:
        now = self.clock()
        return sum(c for t, c in self._log if now - t <= 3600)

    def per_hour(self) -> float:
        """The current rate: what the last minute cost, as dollars an hour (the whole run while it is shorter,
        counted as at least 20 s)."""
        now = self.clock()
        span = max(20.0, min(RATE_WINDOW_S, now - self.started))
        return sum(c for t, c in self._log if now - t <= span) * 3600 / span

    def mean_call(self) -> float:
        return self.total / self.calls if self.calls else 0.0
