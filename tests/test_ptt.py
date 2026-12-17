import time

import numpy as np

from wingman.live import ptt as ptt_mod
from wingman.live.ptt import PushToTalk


class FakeStream:
    def __init__(self, on_block):
        self.on_block = on_block
        self.closed = False

    def stop(self):
        pass

    def close(self):
        self.closed = True


def make(monkeypatch=None):
    events, streams = [], []

    def open_stream(on_block):
        s = FakeStream(on_block)
        streams.append(s)
        return s

    p = PushToTalk(lambda: events.append("start"), lambda a: events.append(("partial", len(a))),
                   lambda a: events.append(("end", len(a))), open_stream=open_stream)
    return p, events, streams


def test_hold_and_release_delivers_the_audio_and_closes_the_mic():
    p, events, streams = make()
    p.press()
    p._held_since -= 0.5  # pretend it was held for half a second
    streams[0].on_block(np.full(8000, 0.1, np.float32))
    p.release()
    assert events == ["start", ("end", 8000)]
    assert streams[0].closed and not p.holding


def test_a_tap_is_ignored():
    p, events, streams = make()
    p.press()
    streams[0].on_block(np.zeros(800, np.float32))
    p.release()
    assert events == ["start"]


def test_partials_while_holding(monkeypatch):
    monkeypatch.setattr(ptt_mod, "PARTIAL_EVERY_S", 0.05)
    p, events, streams = make()
    p.press()
    streams[0].on_block(np.zeros(1600, np.float32))
    time.sleep(0.35)
    p._held_since -= 1
    p.release()
    assert any(isinstance(e, tuple) and e[0] == "partial" for e in events)


def test_press_twice_opens_one_stream():
    p, events, streams = make()
    p.press()
    p.press()
    assert len(streams) == 1 and events == ["start"]
    p.release()
