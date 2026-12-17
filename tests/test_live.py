"""Live mode: streaming parser, voice segmenter, screen change signal, and the session loop with a scripted brain."""

import json
import threading

import numpy as np
import pytest
from PIL import Image

from wingman.actions import Action
from wingman.config import ModelProfile, Settings
from wingman.control import Control
from wingman.live.protocol import Heard, Say, lines, live_system_prompt, parse_line
from wingman.live.screen_stream import ScreenStream
from wingman.live.session import LiveSession
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner

# ---------------------------------------------------------------- protocol


def test_lines_are_yielded_as_soon_as_complete():
    out = []
    gen = lines(iter(['{"heard": "op', 'en notes"}\n{"action": ', '"open_app", "app": "Notes"}\n', '{"act']))
    out.append(next(gen))
    assert out == ['{"heard": "open notes"}']
    assert next(gen) == '{"action": "open_app", "app": "Notes"}'
    assert list(gen) == ['{"act']


def test_parse_line_kinds():
    assert parse_line('{"heard": "make a note"}') == Heard("make a note")
    assert parse_line('{"action": "say", "text": "Which folder?"}') == Say("Which folder?")
    a = parse_line('{"action": "key", "keys": "cmd+n"},')
    assert isinstance(a, Action) and a.keys == "cmd+n"
    assert parse_line("```json") is None
    assert parse_line("Sure, here you go") is None
    assert parse_line('{"action": "fly"}').name == "fly"  # reported back as not an action, not silently dropped


def test_system_prompt_variants():
    p = live_system_prompt(vision=True, hears_audio=True, coord_scale=1000, max_batch=3)
    assert "hear the user's newest speech as audio" in p and "0-1000 grid" in p and "up to 3 actions" in p
    assert "given as text" in live_system_prompt(False, False, 0, 2)


# ---------------------------------------------------------------- screen stream


def test_screen_change_and_settle():
    s = ScreenStream()
    white, black = Image.new("RGB", (640, 400), "white"), Image.new("RGB", (640, 400), "black")
    assert s.ingest(white, 640, 400, now=1.0) == 255.0
    assert s.ingest(white, 640, 400, now=1.2) == 0.0
    assert s.last_change == 1.0
    assert s.ingest(black, 640, 400, now=1.4) > 100
    assert s.last_change == 1.4
    assert s.latest().ts == 1.4


def test_wait_settled_times_out_while_changing():
    s = ScreenStream()
    s.ingest(Image.new("RGB", (64, 40), "white"), 64, 40)
    s.last_change = float("inf")  # "always changing"
    assert s.wait_settled(after=0, timeout=0.1) is False


# ---------------------------------------------------------------- session


class ScriptedBrain:
    def __init__(self, passes, hears_audio=True, vision=True):
        self.profile = ModelProfile(name="omni", provider="mlx-omni", model="m", vision=vision)
        self.hears_audio = hears_audio
        self.passes = list(passes)
        self.calls = []
        self.on_line = None

    def stream(self, system, prompt, image, audio, cancel, *, stable=""):
        self.calls.append({"prompt": f"{stable}\n\n{prompt}" if stable else prompt, "image": image, "audio": audio,
                           "stable": stable})
        for line in (self.passes.pop(0) if self.passes else []):
            if cancel.is_set():
                return
            yield json.dumps(line) + "\n"
            if self.on_line:
                self.on_line(line)


class FakeObserver:
    def __init__(self):
        self.pids = []

    def observe(self, vision, pid=None):
        self.pids.append(pid)
        return Observation("Notes", [Element(1, "AXButton", "New Note", "", 10, 10, 20, 20)], pid=pid or 7)


class FakeScreen:
    last_change = float("inf")  # "the screen changed after every action"

    def latest(self):
        from wingman.live.screen_stream import Frame

        return Frame(Image.new("RGB", (2000, 1000), "white"), 0.0, 2000, 1000)

    def wait_settled(self, after, quiet=0.25, timeout=2.0):
        return True


class Recorder:
    def __init__(self):
        self.calls = []

    def execute(self, action, point, pid=None, ref=None):
        self.calls.append((action.kind, point))

    def press_element(self, ref):
        return False


def session(passes, *, hears_audio=True, control=None, confirm=True, host_pid=None, max_steps=30):
    s = Settings(home=None, live_max_steps=max_steps)
    brain = ScriptedBrain(passes, hears_audio)
    ex = Recorder()
    control = control or Control()
    runner = ActionRunner(ex, lambda d, r: confirm, "risky", host_pid, log=lambda *_: None)
    logs = []
    sess = LiveSession(s, brain, FakeScreen(), FakeObserver(), runner, control, log=logs.append)
    sess._frontmost = lambda: ("Notes", 7)
    sess._pid_for_app = lambda name: {"Notes": 7, "Google Chrome": 42}.get(name)
    sess._grab_window = lambda pid: None
    sess._wait_for_change = lambda timeout: False
    return sess, brain, ex, logs


def run_until_idle(sess, limit=20):
    for _ in range(limit):
        sess.tick(0)
        if not (sess._want_full or sess._want_early) and sess.events.empty():
            return


VOICE = np.zeros(16000, dtype=np.float32)


def test_spoken_request_runs_to_done_with_audio_then_text():
    sess, brain, ex, logs = session([
        [{"heard": "make a new note"}, {"action": "open_app", "app": "Notes"}, {"action": "key", "keys": "cmd+n"}],
        [{"action": "type", "text": "groceries"}],
        [{"action": "done", "summary": "note created"}],
    ])
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert [k for k, _ in ex.calls] == ["open_app", "type"]  # cmd+n was planned on the old screen: dropped
    assert brain.calls[0]["audio"] is not None  # first pass hears the voice
    assert brain.calls[1]["audio"] is None       # later passes use the transcript
    assert "- make a new note" in brain.calls[1]["prompt"]
    assert brain.calls[0]["image"].size == (768, 384)
    assert "first line must be {\"heard\"" in brain.calls[0]["prompt"]
    assert "ATTACHED AS AUDIO" not in brain.calls[1]["prompt"]
    assert any("note created" in l for l in logs) and not sess.task_active


def test_batch_stops_after_an_app_switch():
    sess, brain, ex, _ = session([[{"action": "open_url", "url": "https://a.b"}, {"action": "click", "element": 1}],
                                  [{"action": "done", "summary": "ok"}]])
    sess.submit_text("go")
    run_until_idle(sess)
    assert ex.calls == [("open_url", None)]


def test_audio_is_kept_until_the_brain_writes_what_it_heard():
    sess, brain, *_ = session([[{"action": "wait", "seconds": 0}], [{"action": "done", "summary": "ok"}]])
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert brain.calls[1]["audio"] is not None


def test_barge_in_stops_the_stream_mid_batch():
    sess, brain, ex, _ = session([
        [{"heard": "x"}, {"action": "key", "keys": "cmd+n"}, {"action": "key", "keys": "tab"}],
        [{"action": "done", "summary": "ok"}],
    ])
    brain.on_line = lambda line: line.get("keys") == "cmd+n" and sess.on_speech_start()
    sess.on_speech_end(VOICE)
    sess.tick(0)
    assert [c[0] for c in ex.calls] == ["key"]  # tab never ran


def test_early_pass_only_runs_harmless_actions():
    sess, brain, ex, _ = session([[{"action": "open_app", "app": "Notes"}, {"action": "key", "keys": "cmd+n"}]])
    sess.on_speech_partial(VOICE)
    sess.tick(0)
    assert ex.calls == [("open_app", None)]
    assert "STILL SPEAKING" in brain.calls[0]["prompt"]


def test_takeover_pauses_and_enter_resumes():
    control = Control()
    sess, brain, ex, logs = session([[{"action": "key", "keys": "cmd+n"}], [{"action": "done", "summary": "ok"}]],
                                    control=control)
    sess.submit_text("make a note")  # "new note" would name the one "New Note" button: instant, no pass
    sess.tick(0)
    control.paused.set()
    sess.tick(0)
    assert any("paused" in l for l in logs) and len(brain.calls) == 1
    sess.resume()
    run_until_idle(sess)
    assert len(brain.calls) == 2 and not sess.task_active


def test_double_esc_ends_the_task():
    control = Control()
    sess, brain, ex, logs = session([[{"action": "key", "keys": "cmd+n"}]] * 5, control=control)
    sess.submit_text("loop forever")
    sess.tick(0)
    control.killed.set()
    sess.tick(0)
    assert not sess.task_active and any("Esc" in l for l in logs)


def test_new_speech_while_working_replaces_the_plan():
    sess, brain, *_ = session([[{"action": "key", "keys": "tab"}], [{"heard": "no, use Pages"},
                                                                    {"action": "done", "summary": "ok"}]])
    sess.submit_text("write a letter in Notes")
    sess.tick(0)
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert brain.calls[1]["audio"] is not None
    assert sess.requests[-1] == "no, use Pages"


def test_a_brain_that_cannot_hear_gets_your_speech_as_text():
    class FakeEars:
        def transcribe(self, audio):
            return "write it in notes"  # "open notes" alone opens the app with no model call (instant.py)

    sess, brain, ex, logs = session([[{"action": "open_app", "app": "Notes"}], [{"action": "done", "summary": "ok"}]],
                                    hears_audio=False)
    sess.ears = FakeEars()
    sess.on_speech_partial(VOICE)  # no head start for brains that cannot hear
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert brain.calls[0]["audio"] is None
    assert "NEW FROM THE USER: write it in notes" in brain.calls[0]["prompt"]
    assert ex.calls == [("open_app", None)] and "🗣  write it in notes" in logs


def test_without_ears_a_deaf_brain_says_so_and_typing_still_works():
    sess, brain, ex, logs = session([[{"action": "done", "summary": "ok"}]], hears_audio=False)
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert brain.calls == [] and any("can't hear" in l for l in logs)
    sess.submit_text("do it")
    run_until_idle(sess)
    assert "NEW FROM THE USER: do it" in brain.calls[0]["prompt"]


def test_silence_transcribes_to_nothing_and_asks_again():
    class SilentEars:
        def transcribe(self, audio):
            return ""

    sess, brain, ex, logs = session([], hears_audio=False)
    sess.ears = SilentEars()
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert brain.calls == [] and any("didn't catch that" in l for l in logs)


def test_own_terminal_guard_and_safety_apply_in_live_mode():
    sess, brain, ex, _ = session([[{"action": "click", "element": 1}], [{"action": "done", "summary": "x"}]],
                                 host_pid=7)
    sess.submit_text("click it")
    run_until_idle(sess)
    assert ex.calls == []
    assert "Wingman's own console" in brain.calls[1]["prompt"]


def test_nothing_to_do_goes_idle_and_step_limit_stops_loops():
    sess, brain, _, logs = session([[]] * 5)
    sess.submit_text("hello")
    run_until_idle(sess)
    # a pass with no action waits for the screen and looks again; three in a row, with nothing to escalate to, stop
    assert not sess.task_active and len(brain.calls) == 3 and any("didn't find anything to do" in l for l in logs)
    varied = [[{"action": "key", "keys": k}] for k in ("tab", "up", "down", "left", "right", "space")]
    sess2, brain2, _, logs2 = session(varied, max_steps=3)
    sess2.submit_text("x")
    run_until_idle(sess2)
    assert len(brain2.calls) == 3 and any("without finishing" in l for l in logs2)


def test_pause_is_not_announced_without_a_task_and_raw_lines_are_logged(tmp_path):
    from wingman.memory import RunLog

    control = Control()
    sess, brain, ex, logs = session([[{"action": "done", "summary": "ok"}]], control=control)
    sess.run_log = RunLog(tmp_path / "live.jsonl")
    control.paused.set()
    sess.tick(0)
    assert not any("paused" in l for l in logs)
    sess.submit_text("hi")
    run_until_idle(sess)
    rec = json.loads((tmp_path / "live.jsonl").read_text().splitlines()[-1])
    assert rec["raw"] == ['{"action": "done", "summary": "ok"}']


def test_keeps_moving_mouse_before_an_action_counts_as_takeover():
    control = Control(moves_pause=False)
    control.wait_user_idle = lambda quiet=0.6, timeout=3.0: False
    sess, brain, ex, logs = session([[{"action": "key", "keys": "cmd+n"}]], control=control)
    sess.submit_text("go")
    sess.tick(0)
    assert ex.calls == [] and control.paused.is_set()


def test_a_pass_that_only_transcribes_is_followed_by_another_pass():
    sess, brain, ex, logs = session([[{"heard": "play the game in chrome"}],
                                     [{"action": "open_app", "app": "Google Chrome"}],
                                     [{"action": "done", "summary": "ok"}]])
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert ex.calls == [("open_app", None)]
    assert "- play the game in chrome" in brain.calls[1]["prompt"] and brain.calls[1]["audio"] is None


def test_when_the_brain_does_nothing_you_are_told():
    sess, brain, ex, logs = session([[{"heard": "do the thing"}], [], [], []])
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert len(brain.calls) == 4 and any("didn't find anything to do" in l for l in logs)


def test_repeating_the_same_action_that_changes_nothing_is_refused_then_the_task_stops():
    sess, brain, ex, logs = session([[{"action": "click", "element": 1}]] * 8)
    sess.submit_text("play the game")
    run_until_idle(sess, limit=40)
    assert len(ex.calls) == 2 and not sess.task_active  # the third identical click that changed nothing is not run
    assert "you did exactly this 2 times and nothing changed" in brain.calls[3]["prompt"]
    assert len(brain.calls) == 4  # refused twice in a row: the ladder (no coder, no advice here) stops it
    assert any("repeating the same action" in l for l in logs)


def test_text_brains_are_not_asked_for_heard_lines_and_echoes_are_ignored():
    assert '"heard"' not in live_system_prompt(True, False, 0, 3)

    class FakeEars:
        def transcribe(self, audio):
            return "play the game"

    sess, brain, ex, logs = session([[{"heard": "play the game"}, {"action": "key", "keys": "tab"}],
                                     [{"action": "done", "summary": "ok"}]], hears_audio=False)
    sess.ears = FakeEars()
    sess.on_speech_end(VOICE)
    run_until_idle(sess)
    assert sum("play the game" in l for l in logs if l.startswith("🗣")) == 1
    assert ex.calls == [("key", None)]


def test_client_brain_turns_off_single_object_json_mode():
    from wingman.live.brains import ClientBrain

    class Client:
        profile = ModelProfile(name="q", provider="ollama", model="m", json_mode=True)

        def complete(self, system, text, image):
            return '{"action": "wait"}\n{"action": "done"}'

    brain = ClientBrain(Client())
    assert brain.profile.json_mode is False and brain.client.profile.json_mode is False


def test_target_app_follows_open_app_and_is_observed_in_the_background():
    sess, brain, ex, logs = session([[{"action": "open_app", "app": "Google Chrome"}],
                                     [{"action": "done", "summary": "ok"}]])
    sess.submit_text("go to chrome")
    run_until_idle(sess)
    assert sess.target_pid == 42
    assert sess.observer.pids == [7, 42]  # first the app you were in, then Chrome even if not frontmost


def test_wingmans_own_terminal_never_becomes_the_target():
    sess, brain, ex, logs = session([[{"action": "done", "summary": "ok"}]], host_pid=7)
    sess.submit_text("hi")
    run_until_idle(sess)
    assert sess.target_pid is None


def test_background_window_geometry_maps_points_with_its_origin():
    from wingman.perception import Geometry

    g = Geometry(768, 480, 1536, 960, 100, 50)  # a window at (100, 50) captured at half size
    assert g.to_points(0, 0) == (100, 50)
    assert g.to_points(384, 240) == (868, 530)
    assert g.to_image(868, 530) == (384, 240)


def test_an_action_that_changes_nothing_in_the_app_is_reported_to_the_brain():
    sess, brain, ex, logs = session([[{"action": "click", "element": 1}], [{"action": "done", "summary": "ok"}]])
    sess.submit_text("click it")
    run_until_idle(sess)  # FakeObserver returns the same elements every time: nothing changed
    assert "NOTHING changed in the app" in brain.calls[1]["prompt"]
    assert "Clicking “New Note”" in brain.calls[1]["prompt"]  # history in words, not element ids


def test_an_action_that_changes_the_app_is_not_flagged():
    sess, brain, ex, logs = session([[{"action": "click", "element": 1}], [{"action": "done", "summary": "ok"}]])
    labels = iter(["", "X", "X"])

    def observe(vision, pid=None):
        return Observation("Chrome", [Element(1, "AXButton", next(labels), "", 10, 10, 20, 20)], pid=7)

    sess.observer.observe = observe
    sess.submit_text("place an X")
    run_until_idle(sess)
    assert "NOTHING changed" not in brain.calls[1]["prompt"]


def test_four_futile_actions_in_a_row_stop_the_task():
    from wingman.live.session import _going_in_circles

    futile = [f"[Chrome] Clicking “X{i}” -> ok (but NOTHING changed in the app: ...)" for i in range(4)]
    assert _going_in_circles(futile + ["[Chrome] Clicking “X9” -> ok"])
    assert not _going_in_circles(futile[:3] + ["[Chrome] Clicking “X9” -> ok"])


def test_a_complete_check_ends_the_task_but_not_before_anything_was_done():
    sess, brain, ex, logs = session([
        [{"check": "nothing done yet", "complete": True}, {"action": "key", "keys": "tab"}],
        [{"check": "the board shows Player (X) has won", "complete": True}, {"action": "click", "element": 1}],
    ])
    sess.submit_text("win the game")
    run_until_idle(sess)
    assert ex.calls == [("key", None)]  # a premature "complete" on the first pass is ignored
    assert not sess.task_active and any("Player (X) has won" in l for l in logs)
