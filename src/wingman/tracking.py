"""Tracked numbers: numeric values shown on screen (XP, gold, a level, a score, items done) followed over a long task,
so the agent can tell whether it is getting better.

A tracker reads its number from an element's text (an element whose text contains the tracker's label, e.g. "XP
1,240" or label "Gold" with value "56"), or from a region of the window (game screens draw numbers on a canvas): the
region is cut from a window capture and read by a digit reader, Apple's Vision text recognition by default
(VisionReader, through PyObjC; measured in docs/experiments.md against the local screenshot model).

The series is kept in the run folder (tracked.jsonl, one line per sample) and summarised in memory with bounded
structures: the last value, earned growth per minute of work overall, per checkpoint segment and per strategy
version, resets and roll-overs (a level-up that sets an XP bar back to 0 counts what was earned, not a loss),
suspicious jumps (a misread "4200" for "420" is held until the next sample agrees) and unreadable samples.
"""

from __future__ import annotations

import io
import json
import re
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

NUMBER = re.compile(r"(?<![\w.])(-?\d{1,3}(?:[,\u202f ]\d{3})+|-?\d+(?:\.\d+)?)\s*([kKmM])?(?![\w])")
JUMP_FACTOR = 12.0        # a gain this many times the usual one (and over JUMP_MIN) waits for the next sample
JUMP_MIN = 50.0
STALL_SECONDS = 180.0     # no growth for this long (with readable samples): a notable event (an early checkpoint)
UNREADABLE_STREAK = 5     # this many unreadable samples in a row: the tracker is lost (proposed again)
SERIES = 240              # recent samples kept in memory per tracker


@dataclass
class TrackerSpec:
    name: str                       # what it is ("XP")
    label: str = ""                 # the text next to the number on screen ("XP", "Gold"): element trackers
    box: list | None = None         # [x, y, w, h] in window points, relative to the window's top-left: region trackers
    better: str = "up"              # up | down
    by: str = "model"               # model | you

    @property
    def region(self) -> bool:
        return bool(self.box)


def parse_number(text: str, label: str = "") -> float | None:
    """The number in a text, the one right after `label` when it is there ("Lv 3  XP 45/120" with label "XP" ->
    45), with thousands separators and k/M suffixes. None if there is none."""
    text = " ".join((text or "").split())
    if label:
        m = re.search(re.escape(label), text, re.IGNORECASE)
        if m:
            after = NUMBER.search(text, m.end())
            before = list(NUMBER.finditer(text, 0, m.start()))
            hit = after or (before[-1] if before else None)
            return _value(hit) if hit else None
    m = NUMBER.search(text)
    return _value(m) if m else None


def _value(m: re.Match) -> float:
    raw = re.sub(r"[,\u202f ]", "", m.group(1))
    v = float(raw)
    return v * {"k": 1e3, "m": 1e6}.get((m.group(2) or "").lower(), 1)


def read_elements(spec: TrackerSpec, elements) -> tuple[float | None, str]:
    """(value, the text it was read from) from the elements, for an element tracker."""
    want = spec.label.lower()
    for e in elements:
        text = " ".join(t for t in (e.label, e.value) if t)
        if want and want in text.lower():
            v = parse_number(text, spec.label)
            if v is not None:
                return v, text[:80]
    return None, ""


class VisionReader:
    """Digits from an image through Apple's Vision framework (VNRecognizeTextRequest, accurate level, no language
    correction), loaded with PyObjC at first use. `available` is False when it cannot be loaded."""

    def __init__(self):
        self._classes = None
        self.available = True

    def _load(self):
        if self._classes is None:
            import objc

            objc.loadBundle("Vision", {}, bundle_path="/System/Library/Frameworks/Vision.framework",
                            scan_classes=False)
            self._classes = (objc.lookUpClass("VNRecognizeTextRequest"), objc.lookUpClass("VNImageRequestHandler"))
        return self._classes

    def read(self, image) -> str:
        """All the text Vision finds in a PIL image, top to bottom, left to right."""
        return " ".join(t for t, _ in self.observations(image))

    def locate(self, image, label: str) -> tuple | None:
        """Where a label and its number are drawn: the box (x, y, w, h, in the image's pixels, top-left origin) of
        the line of text that has `label` followed by a number, or None. Used to place a region tracker on a screen
        with no readable elements, without asking a model for coordinates."""
        for text, box in self.observations(image):
            if label.lower() in text.lower() and parse_number(text, label) is not None:
                return box
        return None

    def observations(self, image) -> list[tuple[str, tuple]]:
        """[(text, (x, y, w, h) in the given image's pixels, top-left origin)], top to bottom, left to right."""
        from Foundation import NSData, NSDictionary

        try:
            request_cls, handler_cls = self._load()
        except Exception:  # noqa: BLE001 - no Vision: the caller falls back
            self.available = False
            raise
        width, height = image.width, image.height
        if image.height < 32:  # Vision reads small text better scaled up
            scale = 32 / image.height
            image = image.resize((max(1, round(image.width * scale)), 32))
        buf = io.BytesIO()
        image.convert("RGB").save(buf, "PNG")
        data = NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
        request = request_cls.alloc().init()
        request.setRecognitionLevel_(0)       # accurate
        request.setUsesLanguageCorrection_(False)
        handler = handler_cls.alloc().initWithData_options_(data, NSDictionary.dictionary())
        handler.performRequests_error_([request], None)
        found = []
        for r in request.results() or []:
            cands = r.topCandidates_(1)
            if cands:
                b = r.boundingBox()  # normalised, bottom-left origin
                x, w = b.origin.x * width, b.size.width * width
                h = b.size.height * height
                y = (1 - b.origin.y - b.size.height) * height
                found.append((round(y / 4), x, str(cands[0].string()), (x, y, w, h)))
        return [(t, box) for _, _, t, box in sorted(found, key=lambda f: (f[0], f[1]))]


@dataclass
class TrackerState:
    """What is known of one tracker's series. Every field is bounded."""

    spec: TrackerSpec
    last: float | None = None
    last_at: float = 0.0            # active seconds at the last readable sample
    samples: int = 0
    unreadable: int = 0
    unreadable_streak: int = 0
    resets: int = 0
    earned: float = 0.0             # growth summed over the whole task (roll-overs counted as growth)
    seg_earned: float = 0.0         # ... since the last checkpoint
    seg_from: float = 0.0           # active seconds at the last checkpoint
    since_gain: float = 0.0         # active seconds at the last growth
    pending: float | None = None    # a suspicious jump, held for one more sample
    by_version: dict = field(default_factory=dict)  # strategy version -> [earned, active seconds]
    recent: deque = field(default_factory=lambda: deque(maxlen=SERIES))  # (active s, value)
    gains: deque = field(default_factory=lambda: deque(maxlen=50))       # recent positive steps, for the jump test

    def to_json(self) -> dict:
        return {"spec": asdict(self.spec), "last": self.last, "samples": self.samples, "unreadable": self.unreadable,
                "resets": self.resets, "earned": self.earned, "by_version": self.by_version,
                "rate": round(self.rate(self.last_at), 2) if self.last_at else 0.0}

    @classmethod
    def from_json(cls, d: dict) -> "TrackerState":
        spec = TrackerSpec(**{k: v for k, v in (d.get("spec") or {}).items() if k in TrackerSpec.__dataclass_fields__})
        st = cls(spec, last=d.get("last"), samples=int(d.get("samples", 0)), unreadable=int(d.get("unreadable", 0)),
                 resets=int(d.get("resets", 0)), earned=float(d.get("earned", 0.0)))
        st.by_version = {str(k): list(v) for k, v in (d.get("by_version") or {}).items()}
        return st

    def rate(self, active_s: float, since: float = 0.0) -> float:
        """Earned per minute of work since `since` (whole task: 0)."""
        span = active_s - since
        earned = self.earned if since <= 0 else self.seg_earned
        return earned / span * 60 if span > 1 else 0.0

    def stalled(self, active_s: float) -> bool:
        return self.samples >= 3 and active_s - self.since_gain >= STALL_SECONDS


class Tracking:
    """The trackers of one long task: add, sample, summarise, and write tracked.jsonl in the run folder."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self.states: dict[str, TrackerState] = {}
        self.events: deque = deque(maxlen=20)  # notable things (a reset, a jump held, a tracker lost), for checkpoints

    def add(self, spec: TrackerSpec) -> None:
        if spec.name and spec.name not in self.states:
            self.states[spec.name] = TrackerState(spec)

    def lost(self) -> list[str]:
        return [n for n, s in self.states.items() if s.unreadable_streak >= UNREADABLE_STREAK]

    def sample(self, name: str, value: float | None, active_s: float, version: int = 0, raw: str = "") -> str:
        """One reading. Returns what it was: "ok", "reset", "held" (a jump waiting for the next sample), "dropped"
        (the held jump was a misread), "unreadable"."""
        st = self.states[name]
        kind = "ok"
        if value is None:
            st.unreadable += 1
            st.unreadable_streak += 1
            kind = "unreadable"
            if st.unreadable_streak == UNREADABLE_STREAK:
                self.events.append(f"could not read {name} {UNREADABLE_STREAK} times in a row")
        else:
            st.unreadable_streak = 0
            kind = self._step(st, value, active_s, version)
        self._write({"t": round(self.clock(), 3), "active_s": round(active_s, 1), "name": name, "value": value,
                     "raw": raw[:60], "kind": kind, "v": version})
        return kind

    def _step(self, st: TrackerState, value: float, active_s: float, version: int) -> str:
        if st.last is None:
            st.last, st.last_at, st.since_gain = value, active_s, active_s
            st.samples += 1
            st.recent.append((active_s, value))
            return "ok"
        if st.pending is not None:  # a jump held last time: confirmed if this reading stays near it
            held, st.pending = st.pending, None
            if abs(value - held) <= max(abs(held) * 0.2, JUMP_MIN):
                self._gain(st, held - st.last, active_s, version)
                st.last = held
            else:
                self.events.append(f"{st.spec.name}: ignored a reading of {held:g} (the next one was {value:g})")
                if abs(value - st.last) > max(abs(st.last) * 0.5, JUMP_MIN):  # neither agrees: start again here
                    st.samples += 1
                    st.last, st.last_at = value, active_s
                    st.recent.append((active_s, value))
                    return "dropped"
        delta = value - st.last if st.spec.better == "up" else st.last - value
        kind = "ok"
        usual = sorted(st.gains)[len(st.gains) // 2] if st.gains else 0.0
        if delta > max(JUMP_FACTOR * max(usual, 1.0), JUMP_MIN) and st.samples >= 2:
            st.pending = value
            st.samples += 1
            return "held"
        if delta >= 0:
            self._gain(st, delta, active_s, version)
        elif st.spec.better == "up" and value <= abs(st.last) * 0.5:
            # a roll-over or a reset (a level-up empties the XP bar): what it shows now was earned since
            st.resets += 1
            self._gain(st, max(value, 0.0), active_s, version)
            self.events.append(f"{st.spec.name} went from {st.last:g} to {value:g}: counted as a roll-over")
            kind = "reset"
        st.last, st.last_at = value, active_s
        st.samples += 1
        st.recent.append((active_s, value))
        return kind

    @staticmethod
    def _gain(st: TrackerState, delta: float, active_s: float, version: int) -> None:
        if delta <= 0:
            return
        st.earned += delta
        st.seg_earned += delta
        st.since_gain = active_s
        st.gains.append(delta)
        acc = st.by_version.setdefault(str(version), [0.0, 0.0])
        acc[0] += delta

    def tick(self, version: int, seconds: float) -> None:
        """Active time under a strategy version (for per-version rates)."""
        for st in self.states.values():
            acc = st.by_version.setdefault(str(version), [0.0, 0.0])
            acc[1] += seconds

    def segment(self, active_s: float) -> dict[str, dict]:
        """Per tracker, the checkpoint's numbers: rate this segment, overall, last value; then starts a new segment."""
        out = {}
        for name, st in self.states.items():
            out[name] = {"rate": round(st.rate(active_s, st.seg_from), 1) if st.seg_from or st.seg_earned else
                         round(st.rate(active_s), 1),
                         "overall": round(st.rate(active_s), 1), "last": st.last, "earned": st.seg_earned,
                         "seconds": active_s - st.seg_from, "unreadable": st.unreadable, "resets": st.resets,
                         "stalled": st.stalled(active_s)}
            st.seg_earned, st.seg_from = 0.0, active_s
        return out

    def primary(self) -> TrackerState | None:
        """The tracker progress is judged by: the first one that has been read, else the first one."""
        read = [s for s in self.states.values() if s.samples]
        return read[0] if read else next(iter(self.states.values()), None)

    def line(self, active_s: float) -> str:
        """For the step prompt: 'TRACKED: XP 1240 (+420/min), Gold 56'."""
        parts = []
        for name, st in self.states.items():
            if st.last is None:
                continue
            rate = st.rate(active_s)
            parts.append(f"{name} {st.last:g}" + (f" (+{rate:.0f}/min)" if rate > 0 else ""))
        return ("TRACKED: " + ", ".join(parts)) if parts else ""

    def to_json(self) -> dict:
        return {n: s.to_json() for n, s in self.states.items()}

    @classmethod
    def from_json(cls, data: dict, path: Path | None = None) -> "Tracking":
        t = cls(path)
        for name, d in (data or {}).items():
            t.states[name] = TrackerState.from_json(d)
        return t

    def _write(self, record: dict) -> None:
        if self.path is None:
            return
        try:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except OSError:
            pass


def crop_region(image, geometry_scale: float, box: list) -> object:
    """The region [x, y, w, h] (window points) of a window capture whose pixels are `geometry_scale` per point, with
    a small margin so a digit at the edge is not cut."""
    x, y, w, h = (float(v) for v in box)
    m = 2.0
    left, top = max(0, round((x - m) * geometry_scale)), max(0, round((y - m) * geometry_scale))
    right = min(image.width, round((x + w + m) * geometry_scale))
    bottom = min(image.height, round((y + h + m) * geometry_scale))
    return image.crop((left, top, max(right, left + 1), max(bottom, top + 1)))
