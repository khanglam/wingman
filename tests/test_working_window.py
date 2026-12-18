"""Stage 2 privacy: where a model runs (fails closed), the working window pinned by number, the guard on his pages
by identity, and the one function for every picture that may leave the Mac."""

import pytest

from fakes import FakeApp, live_session
from wingman.config import ModelProfile
from wingman.live import engine_parts
from wingman.model_list import Available

LOCAL = ModelProfile(name="vl", provider="ollama", model="qwen3-vl:30b-a3b-instruct-q4_K_M")


def _engine(tmp_path):
    sess, _, _ = live_session(tmp_path, [], FakeApp())
    return sess


def test_a_model_counts_as_local_only_when_the_local_ollama_lists_it_as_a_local_tag(tmp_path, monkeypatch):
    sess = _engine(tmp_path)
    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base, model: Available(model))
    assert sess.leaves_mac(LOCAL) is False
    sess._cloud_of = {}
    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base, model: Available(model, cloud=True))  # renamed
    assert sess.leaves_mac(LOCAL) is True                                       # cloud tag (ollama cp x:cloud y)
    sess._cloud_of = {}
    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base, model: None)
    assert sess.leaves_mac(LOCAL) is True  # not on disk: cannot be the local model it claims to be


def test_a_tag_list_that_cannot_be_read_means_the_model_leaves_the_mac(tmp_path, monkeypatch):
    sess = _engine(tmp_path)

    def unreadable(base, model):
        raise RuntimeError("Ollama is not running on this Mac")

    monkeypatch.setattr(engine_parts, "ollama_tag", unreadable)
    assert sess.leaves_mac(LOCAL) is True
    assert sess.leaves_mac(ModelProfile(name="c", provider="anthropic", model="x")) is True
    # another server on a localhost URL may be a proxy to a cloud API: local only when its profile is marked so
    assert sess.leaves_mac(ModelProfile(name="mlx", provider="openai", model="m", base_url="http://localhost:8080/v1")) \
        is True
    assert sess.leaves_mac(ModelProfile(name="mlx2", provider="openai", model="m", base_url="http://localhost:8080/v1",
                                        on_this_mac=True)) is False
    assert sess.leaves_mac(None) is True  # no profile to say where it runs


def test_where_a_model_runs_is_worked_out_again_for_every_task(tmp_path, monkeypatch):
    sess = _engine(tmp_path)
    cloud = {"now": False}
    monkeypatch.setattr(engine_parts, "ollama_tag", lambda base, model: Available(model, cloud=cloud["now"]))
    sess.submit_text("first")
    sess.tick(0)
    assert sess.leaves_mac(LOCAL) is False
    cloud["now"] = True  # renamed during the session
    sess._end_task("🛑 stopped for the test")
    sess.submit_text("second")
    sess.tick(0)
    assert sess.leaves_mac(LOCAL) is True


def test_the_tag_list_is_read_from_the_local_ollama_and_kept_a_few_seconds(monkeypatch):
    from wingman import model_list

    monkeypatch.undo()  # the real reader, with model_list's own seam faked
    reads = []

    def available(kind, base):
        reads.append((kind, base))
        return [Available("a:latest"), Available("b", cloud=True)], ""

    monkeypatch.setattr(model_list, "available", available)
    engine_parts._TAGS.clear()
    assert engine_parts.ollama_tag("http://localhost:11434", "a").id == "a:latest"
    assert engine_parts.ollama_tag("http://localhost:11434", "b").cloud
    assert engine_parts.ollama_tag("http://localhost:11434", "c") is None
    assert reads == [("ollama", "http://localhost:11434")]
    monkeypatch.setattr(model_list, "available", lambda kind, base: ([], "Ollama is not running on this Mac"))
    engine_parts._TAGS.clear()
    with pytest.raises(RuntimeError):
        engine_parts.ollama_tag("http://localhost:11434", "a")


# ---------------------------------------------------------------- fakes: an app with several windows, by number

import time  # noqa: E402

from PIL import Image  # noqa: E402

from wingman.perception import Element, Observation  # noqa: E402
from wingman.live.working_window import PinnedObserver, WindowInfo  # noqa: E402


class Windows(FakeApp):
    """An app whose windows have numbers: each its own elements (a browser's: a page, then its tabs), one focused.
    The observer reads a window by number (or the focused one), stamping its number, as perception does. cmd+n
    opens a new empty window (focused), cmd+t a "New Tab" (selected) in the focused window."""

    def __init__(self, name="Google Chrome", pid=42, browser=True):
        super().__init__(name=name, pid=pid)
        self.browser = browser
        self.wins: dict[int, dict] = {}
        self.focus = None
        self.reads: list[int] = []

    def window(self, number, title, x=0, page=(), tabs=(), selected=None, kind=None, on=True):
        els = [Element(0, role, label, value, x + 20, 40 + 30 * i, 120, 20) for i, (role, label, value) in
               enumerate(page)]
        self.wins[number] = {"title": title, "box": (x, 0, 800, 600), "els": els, "tabs": list(tabs),
                             "selected": selected, "kind": kind if kind is not None else ("page" if self.browser
                                                                                         else ""), "on": on}
        if self.focus is None:
            self.focus = number
        return els

    def observe(self, vision, pid=None, window=None):
        number = self.focus if window is None else window
        w = self.wins.get(number)
        if w is None:
            from wingman.perception import WindowGone

            raise WindowGone(f"window {number} is not open")
        self.reads.append(number)
        page = list(w["els"])
        tabs = [Element(0, "AXRadioButton", t, "1" if t == w["selected"] else "0", w["box"][0] + 100 * i, 5, 90, 20)
                for i, t in enumerate(w["tabs"])]
        tab_refs = {t: e for t, e in zip(w["tabs"], tabs)}
        w["tab_refs"] = tab_refs
        els = [Element(i, e.role, e.label, e.value, e.x, e.y, e.w, e.h, ref=e, secure=e.secure)
               for i, e in enumerate(page + tabs, start=1)]
        return Observation(self.name, els, pid=self.pid, content=len(page) if self.browser else None,
                           page=True if self.browser else None, window=number)

    def execute(self, action, point, pid=None, ref=None):
        super().execute(action, point, pid, ref)
        keys = (action.keys or "").replace(" ", "").lower()
        if action.kind == "key" and keys == "cmd+n":
            number = max(self.wins) + 1
            self.window(number, "Untitled", x=50, page=[("AXTextArea", "", "")] if not self.browser else ())
            self.focus = number
        elif action.kind == "key" and keys == "cmd+t":
            w = self.wins[self.focus]
            w["tabs"].append("New Tab")
            w["selected"] = "New Tab"
        elif action.kind == "click" and ref is not None and ref.role == "AXRadioButton":
            self.wins[self.focus]["selected"] = ref.label


class Desk:
    """working_window.MacDesktop over a Windows app."""

    def __init__(self, app):
        self.app, self.captured = app, []

    def windows(self, pid):
        a = self.app
        return [WindowInfo(n, w["title"], w["box"], w["on"]) for n, w in a.wins.items()] if pid == a.pid else []

    def focused(self, pid):
        return self.app.focus

    def capture(self, pid, number):
        w = self.app.wins.get(number)
        if w is None or not w["on"]:
            return None
        self.captured.append(number)
        return Image.new("RGB", (800, 600), (250, 250, 250)), w["box"]

    def content(self, pid, number):
        return self.app.wins[number]["kind"]

    def off_screen(self, pid, number):
        return self.app.wins[number].get("off", "minimised")


class Titles:
    """perception.MacWindows over a Windows app: Accessibility titles, the focused window first."""

    def __init__(self, app):
        self.app = app

    def running(self):
        return [(self.app.name, self.app.pid)]

    def titles(self, pid):
        a = self.app
        order = sorted(a.wins, key=lambda n: n != a.focus)
        suffix = f" - {a.name}" if a.browser else ""
        return [a.wins[n]["title"] + suffix for n in order] if pid == a.pid else []

    def raise_window(self, pid, title):
        return True


def session(tmp_path, passes, app, **settings):
    from fakes import run_until_idle  # noqa: F401

    sess, brain, logs = live_session(tmp_path, passes, app, **settings)
    sess.windows, sess.desktop = Titles(app), Desk(app)
    sess.observer = PinnedObserver(app, sess.working)
    del sess._grab_window  # the engine's own: the pinned window by number
    return sess, brain, logs


def run(sess, text):
    from fakes import run_until_idle

    sess.submit_text(text)
    run_until_idle(sess)


def refused(logs):
    return [line for line in logs if line.startswith("🛡  not done:")]


# ---------------------------------------------------------------- 2a: the working window, pinned by number


def test_the_text_brain_reads_and_captures_the_pinned_window_even_when_another_is_focused(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Mail", x=900, page=[("AXStaticText", "Your bank statement", "")])

    def focus_mail(n):
        app.focus = 2  # he clicks over to his mail window while it works

    sess, brain, logs = session(tmp_path, [[{"action": "look"}], [{"action": "click", "label": "Start"}]], app,
                                vision="always")
    brain.on_pass = focus_mail
    run(sess, "press Start on the reaction page")
    assert sess.working.number == 1 and set(app.reads) == {1}
    assert all("bank statement" not in c["prompt"] for c in brain.calls)
    assert ("click", "Start", None) in app.log
    assert set(sess.desktop.captured) == {1}


def test_a_closed_working_window_is_said_and_the_task_waits_instead_of_moving_to_another(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Mail", x=900, page=[("AXButton", "Delete all", "")])

    def close_it(n):
        if n == 1:
            del app.wins[1]
            app.focus = 2

    sess, brain, logs = session(tmp_path, [[{"action": "wait", "seconds": 0.1}], [{"action": "click",
                                                                                 "label": "Delete all"}]], app)
    brain.on_pass = close_it
    run(sess, "press Start on the reaction page")
    assert len(brain.calls) == 1 and ("click", "Delete all", None) not in app.log and sess.control.paused.is_set()
    assert any("The window I was working in (“Reaction”) was closed" in line for line in logs)
    assert sess.working.number == 1


def test_a_minimised_working_window_is_said_too(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    sess, brain, logs = session(tmp_path, [[{"action": "wait", "seconds": 0.1}]] * 2, app)
    brain.on_pass = lambda n: app.wins[1].update(on=False)
    run(sess, "press Start on the reaction page")
    assert len(brain.calls) == 1 and any("(“Reaction”) is minimised." in line for line in logs)


def test_a_working_window_on_another_space_is_said_as_such_not_as_minimised(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    sess, brain, logs = session(tmp_path, [[{"action": "wait", "seconds": 0.1}]] * 2, app)
    brain.on_pass = lambda n: app.wins[1].update(on=False, off="space")
    run(sess, "press Start on the reaction page")
    assert any("(“Reaction”) is on another Space." in line for line in logs)
    assert not any("minimised" in line for line in logs)


def test_resume_after_the_window_closed_pins_the_window_in_front_and_announces_it(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Other", x=900, page=[("AXButton", "Go", "")])
    sess, brain, logs = session(tmp_path, [[{"action": "wait", "seconds": 0.1}]], app)
    brain.on_pass = lambda n: (app.wins.pop(1, None), setattr(app, "focus", 2)) if n == 1 else None
    run(sess, "press Start on the reaction page")
    sess._reestablish_target("you said resume")
    assert sess.working.number == 2 and sess.target_title.startswith("Other")


# ---------------------------------------------------------------- 2b: the guard on his pages, by identity


def test_one_window_many_tabs_his_tab_is_protected_and_the_tasks_new_tab_is_free(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], tabs=["Inbox - Gmail", "Reaction"],
               selected="Reaction")
    passes = [[{"action": "click", "label": "Inbox - Gmail"}], [{"action": "key", "keys": "cmd+t"}],
              [{"action": "click", "label": "Reaction"}], [{"action": "click", "label": "New Tab"}]]
    sess, brain, logs = session(tmp_path, passes, app)
    run(sess, "press Start on the reaction page")
    assert ("click", "Inbox - Gmail", None) not in app.log
    assert any("that is one of your own tabs (“Inbox - Gmail”)" in line for line in refused(logs))
    assert ("click", "Reaction", None) in app.log and ("click", "New Tab", None) in app.log


def test_two_windows_acting_on_the_other_one_is_refused(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Mail", x=900, page=[("AXButton", "Archive", "")])

    def focus_mail(n):
        if n == 2:
            app.focus = 2

    passes = [[{"action": "click", "label": "Start"}], [{"action": "key", "keys": "cmd+backspace"}]]
    sess, brain, logs = session(tmp_path, passes, app)
    brain.on_pass = focus_mail  # he clicked his mail window: a key now would go there
    run(sess, "press Start on the reaction page")
    assert [k for k, *_ in app.log] == ["click"] and ("click", "Start", None) in app.log
    assert len([line for line in refused(logs) if "another of your windows" in line]) == 1


def test_switch_to_my_tab_and_pause_it_is_allowed(tmp_path):
    app = Windows()
    app.window(1, "Docs", page=[("AXButton", "Pause", "")], tabs=["Lo-fi beats - YouTube", "Docs"], selected="Docs")
    sess, brain, logs = session(tmp_path, [[{"action": "click", "label": "Lo-fi beats - YouTube"}]], app)
    run(sess, "switch to my YouTube tab and pause it")
    assert ("click", "Lo-fi beats - YouTube", None) in app.log and not refused(logs)


def test_a_title_collision_never_refuses(tmp_path):
    """"New Tab" both his and the task's; the same article open in both windows: nothing refused for a title."""
    app = Windows()
    app.window(1, "Article - Site", page=[("AXButton", "Next page", "")], tabs=["New Tab", "Article - Site"],
               selected="Article - Site")
    app.window(2, "Article - Site", x=900, page=[("AXButton", "Next page", "")])
    passes = [[{"action": "key", "keys": "cmd+t"}], [{"action": "click", "label": "Article - Site"}],
              [{"action": "click", "element": 2}], [{"action": "click", "label": "Next page"}]]  # 2: his "New Tab"
    sess, brain, logs = session(tmp_path, passes, app)
    run(sess, "go to the next page of the article")
    assert not refused(logs)
    assert [label for _, label, _ in app.log if label] == ["Article - Site", "New Tab", "Next page"]


def test_background_mode_quoted_title_target_pins_and_guards_the_named_window(tmp_path):
    """Finding I: _resolve_target chose the named window, then _announce_target took the front window's title, so
    the named window was treated as his and the front one as the task's."""
    app = Windows()
    app.window(1, "Mail", page=[("AXButton", "Archive", "")])
    app.window(2, "Reaction", x=900, page=[("AXButton", "Start", "")])
    sess, brain, logs = session(tmp_path, [[{"action": "click", "label": "Start"}]], app)
    sess.runner.mode = "background"
    run(sess, 'press Start in the "Reaction" window')
    assert sess.working.number == 2 and sess.target_title.startswith("Reaction")
    assert ("click", "Start", None) in app.log and not refused(logs)
    assert set(app.reads) == {2}


def test_the_guard_refuses_a_reactive_click_on_another_window(tmp_path):
    from fakes import FakeScreen, ScriptedBrain
    from test_engine import ColourBrain, Frames
    from wingman.actions import Action
    from wingman.config import Settings
    from wingman.control import Control
    from wingman.live.headless import HeadlessAgent

    class Clicker(ColourBrain):
        tools = None

        def decide(self, obs):
            ev = super().decide(obs)
            app.focus = 2  # he clicked his mail window: a key now would land there
            ev.kind, ev.action = "action", Action("key", keys="e")
            return ev

    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Mail", x=900, page=[("AXButton", "Archive", "")])
    s = Settings(home=tmp_path, brain="fast", reactive_max_actions=1)
    logs = []
    a = HeadlessAgent(s, log=logs.append, brain=ScriptedBrain([]), observer=app, executor=app,
                      screen=FakeScreen(), control=Control(), clients=(None, None),
                      frontmost=lambda: ("Google Chrome", 42), poll=0.005, reactive=Clicker(), windows=Titles(app))
    e = a.session.engine
    e.desktop = Desk(app)
    e.observer = PinnedObserver(app, e.working)
    e.frames_for = lambda pid, title, fps: Frames(app=app)
    e.key_window = lambda pid: "Reaction - Google Chrome"
    e.k.fps = e.k.max_hz = 100
    deadline = time.monotonic() + 1.0
    e.stop_when = lambda: "enough" if time.monotonic() > deadline else ""
    try:
        a.run("press start", timeout=5)
    finally:
        a.close()
    assert app.log == []
    assert any("another of your windows" in line for line in logs)


# ---------------------------------------------------------------- 2c / 2e: the one picture function

CLOUD = ModelProfile(name="cloudy", provider="anthropic", model="m", vision=True)


def _picture_session(tmp_path):
    app = Windows(name="Mail", browser=False)
    app.window(1, "Sign in", page=[("AXSecureTextField", "Password", ""), ("AXButton", "Sign in", "")])
    app.wins[1]["els"][0].secure = True
    app.window(2, "Inbox", x=900, page=[("AXSecureTextField", "Other password", "")])
    sess, brain, logs = session(tmp_path, [], app)
    sess.target_pid = app.pid
    sess._announce_target()
    return sess, app, logs


def _black_at(picture, x, y):
    ix, iy = picture.geometry.to_image(x, y)
    return picture.image.getpixel((int(ix), int(iy))) == (0, 0, 0)


def test_a_picture_for_a_cloud_model_is_the_pinned_window_masked_from_a_read_taken_with_it(tmp_path):
    sess, app, logs = _picture_session(tmp_path)
    app.focus = 2  # he is in his other window now
    picture = sess.picture_for(CLOUD)
    assert picture is not None and set(sess.desktop.captured) == {1} and app.reads[-1] == 1
    assert picture.masked == 1 and _black_at(picture, 80, 50) and not _black_at(picture, 80, 110)


def test_a_cloud_model_never_gets_the_whole_screen_nor_anything_while_he_types_or_secure_input_is_on(tmp_path,
                                                                                                    monkeypatch):
    from wingman.live import screen_stream

    monkeypatch.setattr(screen_stream, "grab_main_display", lambda: (_ for _ in ()).throw(AssertionError("screen")))
    sess, app, logs = _picture_session(tmp_path)
    assert sess.picture_for(CLOUD, view="screen").what == "the Mail window"  # the window, never the screen
    sess.control.last_typed = time.monotonic()
    assert sess.picture_for(CLOUD) is None and logs[-1].endswith("you are typing")
    sess.control.last_typed = None
    sess.secure_input_pid = lambda: app.pid
    assert sess.picture_for(CLOUD) is None and "secure input is on" in logs[-1]
    logs.clear()
    sess._pictures_said.clear()
    sess.secure_input_pid = lambda: 4242  # another process holds it (a password typed in another app)
    assert sess.picture_for(CLOUD) is None and "secure input is on" in logs[-1]
    sess.secure_input_pid = lambda: (_ for _ in ()).throw(OSError("unreadable"))
    assert sess.picture_for(CLOUD) is None


def test_a_cloud_picture_is_withheld_when_the_read_is_not_of_the_captured_window_or_was_cut_short(tmp_path):
    from wingman.live import change

    sess, app, logs = _picture_session(tmp_path)
    fp = change.fingerprint(sess.desktop.capture(app.pid, 1)[0])  # the pixels did not change since the read
    other = app.observe(False, app.pid, window=2)
    assert sess.picture_for(CLOUD, read=other, fp=fp) is None  # a read of window 2, a capture of window 1
    assert logs[-1].endswith("cannot read the window it captures to black out password fields")
    cut = app.observe(False, app.pid, window=1)
    cut.cut_short = True
    assert sess.picture_for(CLOUD, read=cut, fp=fp) is None and "cut short" in logs[-1]
    del app.wins[1]
    assert sess.picture_for(CLOUD) is None


def test_a_local_model_gets_the_window_unmasked_and_may_see_the_screen(tmp_path, monkeypatch):
    from wingman.live import screen_stream

    monkeypatch.setattr(screen_stream, "grab_main_display", lambda: (Image.new("RGB", (100, 50)), 100.0, 50.0))
    sess, app, logs = _picture_session(tmp_path)
    picture = sess.picture_for(LOCAL)
    assert picture.masked == 0 and not _black_at(picture, 80, 50)
    assert sess.picture_for(LOCAL, view="screen").what == "the whole screen"


def test_the_trackers_picture_follows_where_the_tracking_model_runs_not_the_acting_brain(tmp_path):
    """A long task with a local acting brain and a cloud tracking model: the tracker's screenshot is the masked
    working window (picture_for, for the cloud model), not the acting brain's unmasked look."""
    from wingman.live.ongoing import Ongoing

    sess, app, logs = _picture_session(tmp_path)
    asked = []
    real = sess.picture_for
    sess.picture_for = lambda profile, **kw: asked.append(profile) or real(profile, **kw)
    sess.skills.submit = None
    task = sess.skills._task()
    ongoing = Ongoing(sess.skills, task, 10.0, None)
    jpeg, geometry = ongoing._picture(CLOUD)
    assert asked == [CLOUD] and jpeg is not None and geometry.origin_x == 0
    import io

    img = Image.open(io.BytesIO(jpeg))
    ix, iy = geometry.to_image(80, 50)
    assert max(img.getpixel((int(ix), int(iy)))) < 40  # the password field is black (JPEG: about)
    sess.control.last_typed = time.monotonic()
    assert ongoing._picture(CLOUD) == (None, None)


def test_track_x_too_asks_the_picture_function_for_the_tracking_model(tmp_path):
    from fakes import FakeModel
    from wingman.live.ongoing import Ongoing

    sess, app, logs = _picture_session(tmp_path)
    tracker = FakeModel(lambda system, text: '{"goal_kind": "x", "track": []}', "tracker")
    tracker.profile = CLOUD
    sess.skills.deliberate = tracker
    asked = []
    sess.picture_for = lambda profile, **kw: asked.append(profile) or None
    task = sess.skills._task()
    task.ongoing = Ongoing(sess.skills, task, 10.0, None)
    sess.skills._track_said(task, "track gold too")
    assert asked == [CLOUD]


def test_a_cloud_reactive_frame_waits_for_a_read_taken_with_it_and_pixels_unchanged_since(tmp_path):
    """2e: a cloud Reactive brain's frame is masked from a read taken with the capture, and only if a frame captured
    after that read shows the same pixels (a page scrolled meanwhile would put the boxes in the wrong place)."""
    from types import SimpleNamespace

    from wingman.live.frames import Shot

    sess, app, logs = _picture_session(tmp_path)
    reads = []

    class Els:
        def read_now(self):
            reads.append(1)

        def snapshot(self, window, box, number):
            return True, ["mask"]

    white, grey = Image.new("RGB", (200, 100), (255, 255, 255)), Image.new("RGB", (200, 100), (120, 120, 120))
    shot = Shot(white, 0, 0, 200, 100, 1.0, 1.0, number=1)
    later = {"img": white}
    frames = SimpleNamespace(next=lambda after, timeout: Shot(later["img"], 0, 0, 200, 100, 2.0, 2.0, number=1))
    st = SimpleNamespace(elements=Els(), frames=frames)
    assert sess._read_with_capture(st, shot, "Sign in", (0, 0, 200, 100), 1) == (True, ["mask"]) and reads == [1]
    later["img"] = grey  # it changed while the window was read
    assert sess._read_with_capture(st, shot, "Sign in", (0, 0, 200, 100), 1) == (False, [])


def test_a_read_by_number_is_fresh_only_for_that_window_number():
    from wingman.live.engine_parts import _Elements

    reads = iter([Observation("Mail", [], pid=7, window=1)] * 100)
    els = _Elements(lambda pid: next(reads), 7, time.monotonic)
    try:
        assert els.snapshot("Sign in", (0, 0, 1, 1), 1)[0] is True
        assert els.snapshot("Sign in", (0, 0, 1, 1), 2)[0] is False
        assert els.snapshot("Sign in", (0, 0, 1, 1), None)[0] is False  # the frame's window not known
    finally:
        els.stop()


# ---------------------------------------------------------------- 2g: his windows in any app


def _textedit(tmp_path, passes, focus_doc=1):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "notes.txt", page=[("AXTextArea", "", "his private note: call the bank")], kind="document")
    sess, brain, logs = session(tmp_path, passes, app)
    return sess, brain, logs, app


def test_open_textedit_and_write_makes_its_own_document_and_never_reads_or_touches_his(tmp_path):
    passes = [[{"action": "type", "label": "", "element": 1, "text": "hello from Wingman\nsecond line"}]]
    sess, brain, logs, app = _textedit(tmp_path, passes)
    run(sess, "Open TextEdit and write a two-line note saying hello from Wingman.")
    assert ("key", None, "cmd+n") == app.log[0]
    assert sess.working.number == 2 and set(app.reads) == {2}
    assert all("call the bank" not in c["prompt"] for c in brain.calls)
    assert app.wins[1]["els"][0].value == "his private note: call the bank"
    assert app.wins[2]["els"][0].value == "hello from Wingman\nsecond line"


def test_add_a_line_to_this_document_adopts_the_front_document(tmp_path):
    sess, brain, logs, app = _textedit(tmp_path, [])
    run(sess, "In TextEdit, add a line to this document")
    assert sess.working.number == 1 and ("key", None, "cmd+n") not in app.log


def test_a_request_naming_his_file_adopts_it(tmp_path):
    sess, brain, logs, app = _textedit(tmp_path, [])
    run(sess, "In TextEdit, in my notes.txt, add a line saying hi")
    assert sess.working.number == 1 and ("key", None, "cmd+n") not in app.log


def test_a_window_with_no_document_is_adopted(tmp_path):
    app = Windows(name="Calculator", pid=11, browser=False)
    app.window(1, "Calculator", page=[("AXButton", "2", "")], kind="")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "In Calculator, work out 2 plus 2")
    assert sess.working.number == 1 and app.log[:1] != [("key", None, "cmd+n")]


def test_when_it_cannot_make_its_own_window_it_says_so_and_asks(tmp_path):
    sess, brain, logs, app = _textedit(tmp_path, [])
    app.execute = lambda action, point, pid=None, ref=None: None  # cmd+n opens nothing
    run(sess, "Open TextEdit and write a note")
    assert sess.control.paused.is_set() and brain.calls == []
    assert any("is yours, so I did not work in it" in line for line in logs)
    assert app.reads == []


# ---------------------------------------------------------------- review fixes


def test_a_click_by_screenshot_pixels_is_judged_in_screen_points(tmp_path):
    from wingman.actions import Action
    from wingman.perception import Geometry

    app = Windows()
    app.window(1, "Mail", page=[("AXButton", "Archive", "")])
    app.window(2, "Reaction", x=900, page=[("AXButton", "Start", "")])
    app.focus = 2
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "press Start")
    sess.skills._task()  # as while the task runs
    obs = app.observe(False, app.pid, window=2)
    obs.geometry = Geometry(400, 300, 800.0, 600.0, 900.0, 0.0)  # the working window's screenshot, half size
    assert sess._guard_pages(Action("click", x=25, y=25), None, obs) == ""            # (950, 50): inside
    assert "another of your windows" in sess._guard_pages(Action("click_at", x=50, y=50), None, obs)  # points


def test_open_url_in_his_browser_window_opens_no_extra_tab(tmp_path):
    from wingman.actions import Action

    app = Windows()
    app.window(1, "Inbox - Gmail", page=[("AXButton", "Compose", "")], tabs=["Inbox - Gmail"],
               selected="Inbox - Gmail")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "look up the weather")
    sess.task_active = True
    sess._retarget(Action("open_url", url="https://example.com"))
    assert ("key", None, "cmd+t") not in app.log


def test_a_bare_this_or_an_earlier_tasks_words_do_not_adopt_his_document(tmp_path):
    sess, brain, logs, app = _textedit(tmp_path, [])
    sess.requests.append("add a line to this document")  # said in an earlier task of the session
    run(sess, "Open TextEdit and write a note about this weekend")
    assert ("key", None, "cmd+n") in app.log and sess.working.number == 2


def test_a_window_the_brain_opens_with_cmd_n_in_any_app_becomes_the_working_window(tmp_path):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Scratch", page=[("AXButton", "Format", "")], kind="")
    passes = [[{"action": "key", "keys": "cmd+n"}], [{"action": "type", "element": 1, "text": "hi"}]]
    sess, brain, logs = session(tmp_path, passes, app)
    run(sess, "make a new note saying hi")
    assert sess.working.number == 2 and app.wins[2]["els"][0].value == "hi"


def test_a_key_aimed_at_an_element_of_the_working_window_is_allowed_while_another_is_focused(tmp_path):
    from wingman.actions import Action

    app = Windows()
    app.window(1, "Reaction", page=[("AXTextField", "Name", "")])
    app.window(2, "Mail", x=900, page=[("AXButton", "Archive", "")])
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "type a name on the reaction page")
    sess.skills._task()  # as while the task runs
    obs = app.observe(False, app.pid, window=1)
    app.focus = 2
    field = obs.elements[0]
    assert sess._guard_pages(Action("key", keys="return", element=1), field, obs) == ""
    assert "another of your windows" in sess._guard_pages(Action("key", keys="return"), None, obs)


def test_a_cloud_reactive_frame_is_not_sent_from_a_read_cut_short(tmp_path):
    from types import SimpleNamespace

    from wingman.live.frames import Shot

    sess, app, logs = _picture_session(tmp_path)
    white = Image.new("RGB", (200, 100), (255, 255, 255))
    els = SimpleNamespace(read_now=lambda: Observation("Mail", [], pid=9, cut_short=True),
                          snapshot=lambda *a: (True, []))
    frames = SimpleNamespace(next=lambda after, timeout: Shot(white, 0, 0, 200, 100, 2.0, 2.0, number=1))
    shot = Shot(white, 0, 0, 200, 100, 1.0, 1.0, number=1)
    assert sess._read_with_capture(SimpleNamespace(elements=els, frames=frames), shot, "x", (0, 0, 200, 100), 1) \
        == (False, [])


def test_an_engine_given_a_desktop_reads_and_captures_by_the_pinned_number_itself(tmp_path):
    from fakes import FakeClock, FakeScreen, ScriptedBrain
    from wingman.config import Settings
    from wingman.control import Control
    from wingman.live.engine import Engine
    from wingman.runner import ActionRunner

    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Mail", x=900)
    runner = ActionRunner(app, lambda d, r: True, "risky", None, log=lambda *_: None)
    e = Engine(Settings(home=tmp_path), ScriptedBrain([]), FakeScreen(), app, runner, Control(), log=lambda l: None,
               clock=FakeClock(), windows=Titles(app), desktop=Desk(app))
    assert isinstance(e.observer, PinnedObserver)
    e.target_pid = app.pid
    e._frontmost = lambda: (app.name, app.pid)
    e._announce_target()
    app.focus = 2
    assert e.observer.observe(False, app.pid).window == 1 and e._grab_window(app.pid)[1] == (0, 0, 800, 600)


# ---------------------------------------------------------------- review 4: cloud pictures


def test_a_looks_read_is_used_for_the_mask_only_while_the_capture_shows_the_pixels_it_was_taken_with(tmp_path):
    """F7: the look's read is a moment old; a page that scrolled since has its password field elsewhere. A capture
    that differs from the print taken with the read means a new read, between two captures that agree."""
    from wingman.live import change

    sess, app, logs = _picture_session(tmp_path)
    stale = app.observe(False, app.pid, window=1)
    stale.elements[0].y += 300  # where the field was before the page scrolled
    old_print = change.fingerprint(Image.new("RGB", (800, 600), (10, 10, 10)))
    reads = len(app.reads)
    picture = sess.picture_for(CLOUD, read=stale, fp=old_print)
    assert picture is not None and len(app.reads) == reads + 1  # read again
    assert _black_at(picture, 80, 50) and picture.read is not stale

    shades = iter([(250, 250, 250), (10, 10, 10)] * 5)  # it keeps changing while it is read
    real = sess.desktop.capture
    sess.desktop.capture = lambda pid, n: (Image.new("RGB", (800, 600), next(shades)), real(pid, n)[1])
    assert sess.picture_for(CLOUD) is None and "changed while it was read" in logs[-1]


def test_an_ollama_base_url_ending_in_v1_reads_the_tag_list_at_its_root_and_the_cache_is_bounded(monkeypatch):
    from wingman import model_list

    monkeypatch.undo()  # the real reader, with model_list's own seam faked
    asked = []
    monkeypatch.setattr(model_list, "available", lambda kind, base: (asked.append(base), ([Available("a:latest")], ""))[1])
    engine_parts._TAGS.clear()
    assert engine_parts.ollama_tag("http://localhost:11434/v1", "a") is not None
    assert asked == ["http://localhost:11434"]
    for i in range(engine_parts.TAGS_MAX + 5):
        engine_parts.ollama_tag(f"http://localhost:{1000 + i}", "a")
    assert len(engine_parts._TAGS) <= engine_parts.TAGS_MAX


def test_the_tag_list_is_read_again_once_it_is_older_than_a_few_seconds(monkeypatch):
    import time as clock

    from wingman import model_list

    monkeypatch.undo()
    now = {"t": 1000.0}
    monkeypatch.setattr(clock, "monotonic", lambda: now["t"])
    reads = []
    monkeypatch.setattr(model_list, "available", lambda kind, base: (reads.append(1), ([Available("a")], ""))[1])
    engine_parts._TAGS.clear()
    engine_parts.ollama_tag("http://localhost:11434", "a")
    engine_parts.ollama_tag("http://localhost:11434", "a")
    assert len(reads) == 1
    now["t"] += engine_parts.TAGS_KEEP_S + 1
    engine_parts.ollama_tag("http://localhost:11434", "a")
    assert len(reads) == 2


def _frame_state(cloud, frames, elements=None):
    from types import SimpleNamespace

    return SimpleNamespace(frames=frames, last_shot=0.0, frame_count=0, diff=SimpleNamespace(update=lambda s: True,
                           shown=lambda: None), brain=SimpleNamespace(cloud=cloud, watch=None, name="b",
                           provider="p"), acted_at=None, settling=False, changed_since_ask=False, title="Sign in",
                           elements=elements, hosted=True, idle="", private="", empty_said=False)


def test_a_cloud_reactive_brains_frame_is_masked_from_a_read_taken_with_it_a_local_ones_from_the_last(tmp_path):
    """Surviving mutant rwc_not_used: the cloud path must take its read with the capture (_read_with_capture)."""
    from types import SimpleNamespace

    from wingman.live.frames import Shot

    sess, app, logs = _picture_session(tmp_path)
    white = Image.new("RGB", (200, 100), (255, 255, 255))
    frames = SimpleNamespace(next=lambda after, timeout: Shot(white, 0, 0, 200, 100, 1.0, 1.0, number=1))
    with_capture, snapshots = [], []
    sess._read_with_capture = lambda st, shot, window, box, number: (with_capture.append(1), (True, []))[1]
    els = SimpleNamespace(snapshot=lambda *a: (snapshots.append(1), (True, []))[1])
    sess._panel = lambda st, force=False: None
    sess._may_ask = lambda st: True
    sess._private_ok = lambda st, fresh: True
    sess._observation = lambda st, shot, masked: "obs"
    sess.k.gating = False
    assert sess._next_frame(_frame_state(True, frames, els)) == "obs" and with_capture == [1] and snapshots == []
    assert sess._next_frame(_frame_state(False, frames, els)) == "obs" and with_capture == [1] and snapshots == [1]


def test_the_reactive_path_says_when_the_working_window_closed_and_waits(tmp_path):
    """F13: frames stop when the working window closes; the Reactive path said nothing and idled forever."""
    from types import SimpleNamespace

    sess, app, logs = _picture_session(tmp_path)
    sess.task_active = True
    del app.wins[1]
    st = _frame_state(False, SimpleNamespace(next=lambda after, timeout: None, visible=False))
    assert sess._next_frame(st) is None
    assert sess.control.paused.is_set() and any("(“Sign in”) was closed" in line for line in logs)
