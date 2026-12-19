"""Track provider-reported usage even when a turn is interrupted or retried."""
import math
import os
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Condition

current_meter = ContextVar("current_meter", default=None)
request_cancelled = ContextVar("request_cancelled", default=None)


class Meter:
    def __init__(self, emit):
        self.emit = emit
        self.lock = Condition()
        self.pending = 0
        self.totals = dict(calls=0, input_tokens=0, output_tokens=0, cost_usd=0.0, unpriced=0)

    def snapshot(self, timeout=0.0):
        """Optionally drain usage trailers in batch jobs. Live UI never waits."""
        with self.lock:
            self.lock.wait_for(lambda: self.pending == 0, timeout)
            return dict(self.totals, pending=self.pending)

    def record(self, model, usage):
        price = usage.get("cost")
        priced = type(price) in (int, float) and math.isfinite(price) and price >= 0
        with self.lock:
            self.totals["calls"] += 1
            self.totals["unpriced"] += int(not priced)
            if priced:
                self.totals["cost_usd"] += price
            for src, dest in (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens")):
                count = usage.get(src)
                if type(count) is int and count >= 0:
                    self.totals[dest] += count
            self.emit("usage", model=model, **self.totals)


@contextmanager
def measure(model):
    cancelled = request_cancelled.get()
    if cancelled and cancelled.is_set():
        raise RuntimeError("Request superseded")
    usage = {}
    meter = current_meter.get()
    if meter is not None:
        with meter.lock:
            meter.pending += 1
    try:
        yield usage
    finally:
        if meter is not None:
            try:
                meter.record(model, usage)
            finally:
                with meter.lock:
                    meter.pending -= 1
                    meter.lock.notify_all()
        elif os.environ.get("WINGMAN_REPORT_USAGE") == "1":
            from wingman.lib import report

            report(wingman_usage=usage, model=model)
