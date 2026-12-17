"""Per action: the target re-checked before acting, "nothing visibly changed" from elements and pixels (ignoring
what was already changing), a reply cut off at its output cap, and where each pass's time went. Fakes only."""

import json
from types import SimpleNamespace

from PIL import Image, ImageDraw

from fakes import FakeApp, live_session, run_until_idle
from wingman.config import ModelProfile
from wingman.live import change
from wingman.live.protocol import lines
from wingman.perception import Element

DONE = [{"action": "done", "summary": "x"}]


class Moving(FakeApp):
    """An app whose elements can be read again one at a time (MacObserver.recheck), as they are now."""

    def __init__(self, now=lambda el: el, **kw):
        super().__init__(**kw)
        self.now = now

    def recheck(self, el):
        return self.now(el)


def test_an_element_that_moved_or_went_since_the_brain_read_it_is_not_acted_on(tmp_path):
    app = Moving(now=lambda el: Element(el.id, el.role, el.label, el.value, el.x + 50, el.y, el.w, el.h))
    app.add("AXButton", "Go")
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "label": "Go"}, {"action": "key", "keys": "tab"}],
                                                DONE], app)
    sess.submit_text("press the go button please, then tab")
    run_until_idle(sess)
    assert app.log == []  # neither the click nor the key planned after it
    assert '[1] Button "Go" moved since you looked; look again' in brain.calls[1]["prompt"]
    app.now = lambda el: None
    sess.submit_text("press the go button again, then tab")
    brain.passes = [[{"action": "click", "label": "Go"}], DONE]
    run_until_idle(sess)
    assert app.log == [] and '[1] Button "Go" is gone since you looked' in brain.calls[-1]["prompt"]
    app.now = lambda el: el
    sess.submit_text("press the go button once more, then tab")
    brain.passes = [[{"action": "click", "label": "Go"}], DONE]
    run_until_idle(sess)
    assert app.log == [("click", "Go", None)]


def picture(*boxes):
    img = Image.new("RGB", (320, 200), "white")
    draw = ImageDraw.Draw(img)
    for box in boxes:
        draw.rectangle(box, fill="black")
    return img


SPINNER, PANEL = (0, 0, 40, 40), (160, 100, 320, 200)


def session_with_pixels(tmp_path, shots):
    app = FakeApp()
    app.add("AXButton", "Go")
    sess, brain, logs = live_session(tmp_path, [[{"action": "click", "label": "Go"}], DONE], app)
    shots = list(shots)
    sess._grab_window = lambda pid: (shots.pop(0) if len(shots) > 1 else shots[0], (0, 0, 320, 200))
    return sess, brain


def test_pixels_that_changed_count_as_a_change_when_the_elements_did_not(tmp_path):
    # the read, just before the click, the next read: a canvas that the click changed
    sess, brain = session_with_pixels(tmp_path, [picture(), picture(), picture(PANEL)])
    sess.submit_text("push the go button")  # "press go" would be an instant click
    run_until_idle(sess)
    assert "NOTHING changed" not in brain.calls[1]["prompt"]


def test_cells_that_were_already_changing_before_the_action_do_not_count(tmp_path):
    # a spinner turns while the model thinks (read -> just before acting) and after: that is not the click's doing
    sess, brain = session_with_pixels(tmp_path, [picture(), picture(SPINNER), picture()])
    sess.submit_text("push the go button")  # "press go" would be an instant click
    run_until_idle(sess)
    assert "NOTHING changed in the app" in brain.calls[1]["prompt"]


def test_change_compares_cell_by_cell():
    a, b = change.fingerprint(picture()), change.fingerprint(picture(SPINNER))
    busy = change.moving(a, b)
    assert busy.any() and not busy.all()
    assert change.changed(a, b) is True and change.changed(a, b, busy) is False
    assert change.changed(a, change.fingerprint(picture(SPINNER, PANEL)), busy) is True
    assert change.changed(None, b) is None and change.fingerprint(None) is None


class CutBrain:
    """A reply whose last line was cut off at the output cap (it parses, but the model was not done with it)."""

    hears_audio = False

    def __init__(self):
        self.profile = ModelProfile(name="r", provider="ollama", model="m")
        self.client = SimpleNamespace(last_usage=None)
        self.calls = []

    def stream(self, system, prompt, image, audio, cancel, *, stable=""):
        self.calls.append(f"{stable}\n\n{prompt}")
        if len(self.calls) == 1:
            self.client.last_usage = SimpleNamespace(finish="length", input_tokens=1, output_tokens=300)
            yield '{"action": "key", "keys": "tab"}\n{"action": "type", "label": "Name", "text": "Ada Lov'
            yield 'elace"}'
        else:
            self.client.last_usage = SimpleNamespace(finish="stop", input_tokens=1, output_tokens=10)
            yield json.dumps({"action": "done", "summary": "x", "success": False}) + "\n"


def test_a_line_cut_off_at_the_output_cap_never_runs_and_the_brain_is_told(tmp_path):
    app = FakeApp()
    app.add("AXTextField", "Name")
    sess, _, logs = live_session(tmp_path, [], app)
    sess.brain = brain = CutBrain()
    sess.submit_text("type my name")
    run_until_idle(sess)
    assert app.log == [("key", None, "tab")]
    assert "your reply was cut off; its last line did not run" in brain.calls[1]
    out, cut = list(lines(["a\nb"], cut=lambda: True, on_cut=lambda l: None)), []
    assert out == ["a"] and list(lines(["a\nb"], cut=lambda: False)) == ["a", "b"]
    list(lines(["a\nb"], cut=lambda: True, on_cut=cut.append))
    assert cut == ["b"]


class SlowBrain:
    """A brain that takes model time: 0.8 s to its first text, 0.3 s per line after it (on the session's clock)."""

    hears_audio = False

    def __init__(self, clock, passes):
        self.profile = ModelProfile(name="r", provider="ollama", model="m")
        self.clock, self.passes, self.calls = clock, list(passes), []

    def stream(self, system, prompt, image, audio, cancel, *, stable=""):
        self.calls.append(prompt)
        self.clock.sleep(0.8)
        for i, line in enumerate(self.passes.pop(0) if self.passes else []):
            if i:
                self.clock.sleep(0.3)
            yield json.dumps(line) + "\n"


def test_each_pass_records_where_its_time_went_and_each_action_its_own(tmp_path):
    app = FakeApp()
    app.add("AXButton", "Go")
    app.add("AXTextField", "Name")
    sess, _, logs = live_session(tmp_path, [], app)
    sess.brain = SlowBrain(sess.clock, [[{"check": "empty", "complete": False, "next": "type, then Go"},
                                         {"action": "type", "label": "Name", "text": "Ada"},
                                         {"action": "click", "label": "Go"}], DONE])
    sess.submit_text("type Ada and press Go")
    run_until_idle(sess)
    events = [json.loads(line) for line in (sess.run_dir / "run.jsonl").read_text().splitlines()]
    first = next(e for e in events if e["event"] == "pass")
    t = first["timing"]
    assert t["first_token_s"] == 0.8 and t["model_wait_s"] == 0.8  # the model reading its prompt
    assert t["check_s"] == 0.8 and t["first_action_s"] == 1.1  # the action ran as its line arrived, 0.3 s later
    assert t["model_s"] == 1.5 and t["executed"] == 2  # the typing's read-back took 0.1 s of it
    for key in ("read_s", "prompt_s", "actions_s", "settle_s", "total_s"):
        assert key in t, key
    actions = [e for e in events if e["event"] == "action"]
    assert [a["action"] for a in actions] == ["type 'Ada' into element [2]", "click element [1]"]
    assert [a["start_s"] for a in actions] == [1.1, 1.5] and actions[0]["in_pass"] == 1
    log = (sess.run_dir / "agent.log").read_text()
    assert "⏱ pass 1: read 0.00 · first token 0.80 · first action 1.10 · model 1.50" in log
    assert not any(l.startswith("⏱") for l in logs)  # timings go to agent.log, not to the panel
