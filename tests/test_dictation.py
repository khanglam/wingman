"""The words in the ask box while you speak (live/dictation.py), with fakes only: no microphone, no recogniser."""

import numpy as np

from wingman.live import dictation as dm
from wingman.live.dictation import Dictation, LiveWords, settled_prefix
from wingman.live.ptt import PushToTalk
from wingman.live.timeline import Timeline


def test_partial_words_are_replaced_as_the_recogniser_refines_them():
    d = Dictation()
    assert not d.visible(0)
    d.listen(0)
    assert (d.state, d.text, d.visible(0)) == ("listening", "", True)
    assert d.words("In chrome open", 0.4) and (d.state, d.settled) == ("partial", 0)
    assert d.words("In chrome opened the", 0.6)
    assert d.text[:d.settled] == "In chrome "  # "open" became "opened": that word is still moving
    assert d.words("In chrome opened the human ben", 0.8) and d.text[:d.settled] == "In chrome opened the "
    assert not d.words("In  chrome opened the human ben ", 0.9)  # nothing new to draw


def test_the_words_stay_on_release_until_the_final_transcript_replaces_them():
    d = Dictation()
    d.listen(0)
    d.words("search wikipedia for the printing", 1)
    d.release(2)
    assert d.state == "released" and d.text == "search wikipedia for the printing"
    assert d.words("Search Wikipedia for the printing press", 2.05)  # the recogniser's own last result still lands
    d.final("Search Wikipedia for the printing press.", 2.3)
    assert (d.state, d.settled) == ("final", len(d.text)) and d.visible(2.3)
    assert not d.words("late words", 2.4) and d.text == "Search Wikipedia for the printing press."
    assert not d.visible(2.3 + dm.HOLD_S + 0.1)  # nothing took it (a control word): it goes by itself


def test_nothing_caught_or_a_short_hold_clears_the_box():
    d = Dictation()
    d.listen(0)
    d.words("uh", 0.2)
    d.final("", 0.5)
    assert (d.state, d.text) == ("idle", "")
    d.listen(1)
    d.release(1.1)  # too short: no final transcript comes
    assert d.visible(1.1) and not d.visible(1.1 + dm.HOLD_S + 0.1)


def test_settled_prefix_counts_whole_unchanged_words():
    assert settled_prefix("", "hello") == 0
    assert settled_prefix("open the", "open the human") == len("open the ")
    assert settled_prefix("open the hum", "open the human") == len("open the ")
    assert settled_prefix("open the human", "open the human") == len("open the human")


def test_the_timeline_takes_the_final_transcript_and_clears_the_box_when_the_request_is_taken():
    t = Timeline(clock=lambda: 10.0)
    t.dictation.listen(1)
    t.dictation.words("open notes and make a new", 2)
    t.dictation.release(3)
    t.event({"event": "heard", "text": "Open Notes and make a new note."}, 3.3)
    assert (t.dictation.state, t.dictation.text) == ("final", "Open Notes and make a new note.")
    t.event({"event": "task_start", "request": "Open Notes and make a new note."}, 3.3)
    t.log("🗣  Open Notes and make a new note.", 3.3)
    assert t.dictation.state == "idle" and t.card.title == "Open Notes and make a new note"


def test_a_brain_that_hears_the_audio_gets_the_live_words_as_the_cards_title():
    t = Timeline(clock=lambda: 10.0)
    t.dictation.listen(1)
    t.dictation.words("play tic tac toe against the bot", 2)
    t.dictation.release(3)
    t.event({"event": "task_start", "request": "speech"}, 3.1)
    assert t.card.title == "Play tic tac toe against the bot" and t.card.request == ""
    assert t.dictation.state == "idle"
    t.event({"event": "task_start", "request": "speech"}, 9)
    assert t.card.title == "Listening"


def test_a_recogniser_that_cannot_start_leaves_listening_and_release_and_says_so_once():
    changes, lines = [], []
    words = LiveWords(lambda kind, text: changes.append((kind, text)), lines.append)

    def broken(take):
        raise RuntimeError("this Mac has no on-device speech recogniser for en-US")
    words._begin = broken
    for _ in range(2):
        words.start()
        words.feed(np.zeros(480, np.float32))
        words.finish()
    assert changes == [("listen", ""), ("release", "")] * 2
    assert len(lines) == 1 and "no live words" in lines[0]


def test_late_results_from_an_earlier_hold_are_dropped():
    changes = []
    words = LiveWords(lambda kind, text: changes.append((kind, text)))

    class Request:
        def endAudio(self):
            pass

    class Task:
        def cancel(self):
            pass

    takes = []
    words._begin = lambda take: (takes.append(take), (Request(), Task()))[1]
    words.start()
    words.finish()
    words.start()
    words._words(takes[0], "from the first hold")
    words._words(takes[1], "from this one")
    assert [c for c in changes if c[0] == "words"] == [("words", "from this one")]


class FakeWords:
    def __init__(self):
        self.calls = []

    def start(self):
        self.calls.append("start")

    def feed(self, block):
        self.calls.append(("feed", len(block)))

    def finish(self):
        self.calls.append("finish")


def test_push_to_talk_streams_every_block_to_the_words_and_finishes_even_a_short_hold():
    streams = []

    class Stream:
        def __init__(self, on_block):
            self.on_block = on_block

        def stop(self):
            pass

        def close(self):
            pass

    words = FakeWords()
    ended = []
    p = PushToTalk(lambda: None, lambda a: None, ended.append,
                   open_stream=lambda cb: streams.append(Stream(cb)) or streams[-1], words=words)
    p.press()
    streams[0].on_block(np.zeros(480, np.float32))
    streams[0].on_block(np.zeros(480, np.float32))
    p.release()  # held for far less than MIN_HOLD_S: no request, but the words still end
    assert words.calls == ["start", ("feed", 480), ("feed", 480), "finish"] and not ended


def test_preparing_wakes_the_recogniser_without_showing_anything():
    changes, appended = [], []

    class Request:
        ended = False

        def endAudio(self):
            Request.ended = True

    words = LiveWords(lambda kind, text: changes.append(kind))

    def begin(take):
        words._recogniser = object()
        return Request(), None
    words._begin = begin
    words._append = lambda request, block: appended.append(len(block))
    words.prepare()
    words.prepare()  # once is enough
    assert changes == [] and appended == [8000] and Request.ended
