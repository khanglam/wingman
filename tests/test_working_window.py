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
from wingman.live.working_window import PinnedObserver, Tab, WindowInfo  # noqa: E402


class TabRef:
    """A tab's Accessibility element: the same object on every read (compared by identity), its title free to
    change."""

    role = "AXRadioButton"

    def __init__(self, title):
        self.title = title

    @property
    def label(self):
        return self.title


BUNDLES = {"TextEdit": "com.apple.TextEdit", "Calculator": "com.apple.calculator", "Mail": "com.apple.mail",
           "Preview": "com.apple.Preview", "Pages": "com.apple.iWork.Pages"}


class Windows(FakeApp):
    """An app whose windows have numbers: each its own elements (a browser's: a page, then its tabs), one focused.
    The observer reads a window by number (or the focused one), stamping its number, as perception does. cmd+n
    opens a new empty window (focused), cmd+t a "New Tab" (selected) in the focused window. running=False: not
    launched yet; open_app launches it, showing the windows `on_launch` makes (restored ones)."""

    def __init__(self, name="Google Chrome", pid=42, browser=True, bundle=None, running=True, on_launch=None):
        super().__init__(name=name, pid=pid)
        self.browser = browser
        self.bundle = bundle if bundle is not None else ("com.google.Chrome" if browser else BUNDLES.get(name, ""))
        self.running, self.on_launch = running, on_launch
        self.new_item = None  # unknown apps: "cmd+n" when its File menu has a New item on cmd+N
        self.wins: dict[int, dict] = {}
        self.focus = None
        self.reads: list[int] = []
        self.opens_tab = False  # open_url adds an "Example Domain" tab to the focused window, as browsers.open_in does

    def window(self, number, title, x=0, page=(), tabs=(), selected=None, kind=None, on=True, role="standard",
               parent=None):
        els = [Element(0, role, label, value, x + 20, 40 + 30 * i, 120, 20) for i, (role, label, value) in
               enumerate(page)]
        refs = [TabRef(t) for t in tabs]
        self.wins[number] = {"title": title, "box": (x, 0, 800, 600), "els": els, "tabs": refs,
                             "selected": next((r for r in refs if r.title == selected), None),
                             "kind": kind if kind is not None else ("page" if self.browser else ""), "on": on,
                             "role": role, "parent": parent}
        if self.focus is None:
            self.focus = number
        return els

    def tab_elements(self, number):
        w = self.wins[number]
        return [Element(0, "AXRadioButton", r.title, "1" if r is w["selected"] else "0", w["box"][0] + 100 * i, 5,
                        90, 20, ref=r) for i, r in enumerate(w["tabs"])]

    def observe(self, vision, pid=None, window=None):
        number = self.focus if window is None else window
        w = self.wins.get(number)
        if w is None:
            from wingman.perception import WindowGone

            raise WindowGone(f"window {number} is not open")
        self.reads.append(number)
        page = list(w["els"])
        els = [Element(i, e.role, e.label, e.value, e.x, e.y, e.w, e.h, ref=e if e.ref is None else e.ref,
                       secure=e.secure) for i, e in enumerate(page + self.tab_elements(number), start=1)]
        return Observation(self.name, els, pid=self.pid, content=len(page) if self.browser else None,
                           page=True if self.browser else None, window=number)

    def execute(self, action, point, pid=None, ref=None):
        super().execute(action, point, pid, ref)
        keys = (action.keys or "").replace(" ", "").lower()
        if action.kind == "open_app" and not self.running:
            self.running = True
            if self.on_launch:
                self.on_launch(self)
        elif action.kind == "key" and keys == "cmd+n":
            number = max(self.wins, default=0) + 1
            self.window(number, "Untitled", x=50, page=[("AXTextArea", "", "")] if not self.browser else (),
                        tabs=["New Tab"] if self.browser else (), selected="New Tab")
            self.focus = number
        elif action.kind == "key" and keys == "cmd+t":
            w = self.wins[self.focus]
            w["tabs"].append(TabRef("New Tab"))
            w["selected"] = w["tabs"][-1]
        elif action.kind == "click" and isinstance(ref, TabRef):
            win = next(w for w in self.wins.values() if ref in w["tabs"])
            win["selected"] = ref
        if action.kind == "open_url" and self.browser and self.running:  # executor.Opened: the process it went to
            from wingman.executor import Opened

            if self.opens_tab and self.focus in self.wins:  # a new tab in the most recent (focused) window
                w = self.wins[self.focus]
                w["tabs"].append(TabRef("Example Domain"))
                w["selected"] = w["tabs"][-1]
                return Opened(True, "open_url", "sent to that browser process", receiver=self.pid,
                              window="Example Domain", number=self.focus)
            return Opened(True, "open_url", "sent to that browser process", receiver=self.pid)


class Desk:
    """working_window.MacDesktop over a Windows app."""

    def __init__(self, app):
        self.app, self.captured = app, []

    def windows(self, pid):  # a browser window's title is its selected tab's
        a = self.app
        return [WindowInfo(n, w["selected"].title if w["selected"] is not None else w["title"], w["box"], w["on"])
                for n, w in a.wins.items()] if pid == a.pid and a.running else []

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

    def role(self, pid, number):
        w = self.app.wins[number]  # KeyError (a LookupError) when it is not open: cannot be told
        return w["role"], w["parent"]

    def apps_in_front(self):
        return [self.app.pid] if self.app.running and self.app.wins else []

    def bundle(self, pid):
        return self.app.bundle

    def tabs(self, pid, number):
        if not self.app.browser or number not in self.app.wins:
            return None
        w = self.app.wins[number]
        return [Tab(e.ref, e.value == "1", e.label, (e.x, e.y, e.w, e.h)) for e in self.app.tab_elements(number)]

    def new_item_keys(self, pid):
        return self.app.new_item


class Titles:
    """perception.MacWindows over a Windows app: Accessibility titles, the focused window first."""

    def __init__(self, app):
        self.app = app

    def running(self):
        return [(self.app.name, self.app.pid)] if self.app.running else []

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
    assert sess.control.paused.is_set()  # it said the window closed: "say resume to work in the window in front"
    sess.submit_text("resume")
    sess.tick(0)
    assert sess.working.number == 2 and sess.target_title.startswith("Other")


def test_resume_after_a_take_over_keeps_the_working_window_and_never_pins_his_window_by_itself(tmp_path):
    """Surviving mutant reestablish_switch, and F4: a resume after he took over keeps the working window even with
    his other window focused; with the working window gone and nobody asked, his window in front is not pinned."""
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Mail", x=900, page=[("AXStaticText", "Your bank statement", "")])
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "press Start on the reaction page")
    sess.task_active = True
    app.focus = 2  # he took over and clicked his mail window
    sess.control.paused.set()
    sess.submit_text("resume")
    sess.tick(0)
    assert sess.working.number == 1 and not sess.working.withheld
    del app.wins[1]  # then the working window closes while nobody was asked about it
    sess._reestablish_target("you took over")
    assert sess.working.number is None and sess.working.withheld and 2 not in app.reads[-1:]
    assert any("is one of yours, so I am not working in it" in line for line in logs)


# ---------------------------------------------------------------- 2b: the guard on his pages, by identity


def test_one_window_many_tabs_his_tab_is_protected_and_the_tasks_new_tab_is_free(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], tabs=["Inbox - Gmail", "Reaction"],
               selected="Reaction")
    passes = [[{"action": "click", "element": 2}], [{"action": "key", "keys": "cmd+t"}],  # 2: his "Inbox - Gmail"
              [{"action": "click", "label": "Reaction"}], [{"action": "click", "label": "New Tab"}]]
    sess, brain, logs = session(tmp_path, passes, app)
    run(sess, "press Start on the reaction page")
    assert ("click", "Inbox - Gmail", None) not in app.log
    assert any("that is one of your own tabs; I leave it alone" in line for line in refused(logs))
    assert all("Gmail" not in c["prompt"] for c in brain.calls)  # his tab's title is not shown either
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


def test_tabs_are_told_apart_by_identity_never_by_a_title_his_and_the_tasks_share(tmp_path):
    """"New Tab" both his and the task's; the same article open in both windows: his "New Tab" (there at the first
    read) is refused, the task's own "New Tab" is not, whatever the titles."""
    app = Windows()
    app.window(1, "Article - Site", page=[("AXButton", "Next page", "")], tabs=["New Tab", "Article - Site"],
               selected="Article - Site")
    app.window(2, "Article - Site", x=900, page=[("AXButton", "Next page", "")])
    passes = [[{"action": "key", "keys": "cmd+t"}], [{"action": "click", "label": "Article - Site"}],
              [{"action": "click", "element": 2}], [{"action": "click", "element": 4}],
              [{"action": "click", "label": "Next page"}]]  # 2: his "New Tab"; 4: the task's
    sess, brain, logs = session(tmp_path, passes, app)
    run(sess, "go to the next page of the article")
    assert [line for line in refused(logs)] == ["🛡  not done: that is one of your own tabs; I leave it alone"]
    his, mine = app.wins[1]["tabs"][0], app.wins[1]["tabs"][2]
    assert his not in app.targets and mine in app.targets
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
            ev.kind, ev.action = "action", Action("key", keys="space")  # the task's key (engine holds it to that)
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
    sess._adopt(1)  # the window a task works in (he pointed at it)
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
    assert any("none appeared, so I did not work in yours" in line for line in logs)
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
    run(sess, "in this window, make a new note saying hi")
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
    e._adopt(1)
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


def _changing(sess):
    """Every capture differs from the last (a page that animates while it is read)."""
    shades = iter([(250, 250, 250), (10, 10, 10)] * 20)
    real = sess.desktop.capture
    sess.desktop.capture = lambda pid, n: (Image.new("RGB", (800, 600), next(shades)), real(pid, n)[1])


def _canvas_session(tmp_path, **settings):
    app = Windows(name="Google Chrome", browser=False)
    app.window(1, "Wickvale", page=[("AXImage", "", "")])  # a canvas game: nothing to type into
    sess, brain, logs = session(tmp_path, [], app, **settings)
    sess.target_pid = app.pid
    sess._adopt(1)
    sess._announce_target()
    return sess, app, logs


def test_a_form_that_changes_while_it_is_read_is_still_withheld_but_a_canvas_page_is_sent(tmp_path):
    sess, app, logs = _picture_session(tmp_path)  # a sign-in form: a password field
    _changing(sess)
    assert sess.picture_for(CLOUD) is None and "changed while it was read" in logs[-1]

    canvas, app, logs = _canvas_session(tmp_path / "canvas")
    _changing(canvas)
    picture = canvas.picture_for(CLOUD)
    assert picture is not None and not any("changed while it was read" in line for line in logs)


def test_a_canvas_page_that_showed_a_text_input_on_its_last_read_is_still_withheld(tmp_path):
    sess, app, logs = _canvas_session(tmp_path)
    sess.picture_for(CLOUD)
    app.wins[1]["els"].append(Element(0, "AXTextField", "Name", "", 20, 100, 120, 20))
    sess.picture_for(CLOUD)  # this read shows the field; the next one does not
    app.wins[1]["els"].pop()
    _changing(sess)
    assert sess.picture_for(CLOUD) is None and "changed while it was read" in logs[-1]


def test_with_cloud_pictures_always_a_change_while_it_is_read_never_withholds(tmp_path):
    app = Windows(name="Mail", browser=False)
    app.window(1, "Sign in", page=[("AXSecureTextField", "Password", ""), ("AXButton", "Sign in", "")])
    app.wins[1]["els"][0].secure = True
    sess, brain, logs = session(tmp_path, [], app, cloud_pictures="always")
    sess.target_pid = app.pid
    sess._adopt(1)
    sess._announce_target()
    _changing(sess)
    picture = sess.picture_for(CLOUD)
    assert picture is not None and picture.masked == 1  # the field read is still blacked out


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
    sess._cloud_shot = lambda st, shot: shot  # the window rule itself: tests/test_cloud_pictures.py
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


# ---------------------------------------------------------------- review 4: which window a request means

from wingman.live.place import meant  # noqa: E402

RUNNING = ["Google Chrome", "TextEdit", "Calculator"]
INSTALLED = ["Weather", "Notes", "Pages", "Preview", "Mail", "Safari", "Google Chrome", "TextEdit", "Calculator"]

# (request, kind, app, names): where.meant's rules; names route nothing and exempt nothing
MEANT = [
    ('scroll down', 'front', '', ()),
    ('add a line to this document', 'front', '', ()),
    ('summarise this page', 'front', '', ()),
    ('what does it say here?', 'front', '', ()),
    ('fill in the form on the current page', 'front', '', ()),
    ('In TextEdit, add a line to this document', 'app', 'TextEdit', ()),
    ('type this text: hello', 'front', '', ()),
    ('write this note: buy milk', 'front', '', ()),
    ('put this one at the top', 'front', '', ()),
    ("type 'this page is great' in the box", 'front', '', ()),
    ('reply to this email saying I agree with this page', 'front', '', ()),
    ('open a new tab', 'front', '', ()),
    ('go to the next page of the article', 'front', '', ()),
    ('look up the weather', 'front', '', ()),
    ('check the weather', 'front', '', ()),
    ('make a new note saying hi', 'new', 'Notes', ()),
    ('Open TextEdit and write a two-line note saying hello from Wingman.', 'new', 'TextEdit', ()),
    ('Open TextEdit and write a note about this weekend', 'new', 'TextEdit', ()),
    ('Open TextEdit and write this note: buy milk', 'new', 'TextEdit', ()),
    ('Open TextEdit and write a note saying add it to this document', 'new', 'TextEdit', ()),
    ('In Calculator, work out 2 plus 2', 'app', 'Calculator', ()),
    ('open Weather', 'app', 'Weather', ()),
    ('Open Pages and write a letter', 'new', 'Pages', ()),
    ('open Chrome and search for cats', 'app', 'Google Chrome', ()),
    ('go to example.com and find the price', 'url', '', ()),
    ('play lo-fi on YouTube', 'url', '', ()),
    ('open https://news.ycombinator.com in this tab', 'url', '', ()),
    ('switch to my YouTube tab and pause it', 'front', '', ('YouTube',)),
    ('press Start on the reaction page', 'front', '', ('reaction',)),
    ('press Start in the "Reaction" window', 'front', '', ('Reaction',)),
    ('In TextEdit, in my notes.txt, add a line saying hi', 'app', 'TextEdit', ('notes.txt',)),
    ('open the budget.xlsx file', 'front', '', ('budget.xlsx',)),
    ("search for 'my YouTube tab'", 'front', '', ()),
]


@pytest.mark.parametrize("request_, kind, app, said", MEANT)
def test_which_window_a_request_means(request_, kind, app, said):
    m = meant(request_, RUNNING, INSTALLED)
    assert (m.kind, m.app, m.names) == (kind, app, said)


def test_a_web_address_is_taken_whole_and_in_this_tab_is_noticed():
    assert meant("go to example.com/pricing.", RUNNING).url == "https://example.com/pricing"
    assert meant("open https://news.ycombinator.com in this tab", RUNNING).kind == "url"  # its own window


class Apps:
    """Several Windows apps at once: observer, executor, window titles and desktop for all of them."""

    name = "apps"

    def __init__(self, *apps):
        self.apps = {a.pid: a for a in apps}
        self.desks = {a.pid: Desk(a) for a in apps}
        self.log = [x for a in apps for x in a.log]

    def _app(self, pid):
        return self.apps.get(pid)

    def observe(self, vision, pid=None, window=None):
        return self.apps[pid].observe(vision, pid, window)

    def execute(self, action, point, pid=None, ref=None):
        app = next((a for a in self.apps.values() if a.name == action.app), None) if action.kind == "open_app" \
            else self.apps.get(pid)
        if action.kind == "open_url" and (app is None or not app.browser):  # the browser that handles addresses
            app = next((a for a in self.apps.values() if a.browser and a.running), None)
        if app is not None:
            return app.execute(action, point, pid, ref)

    def running(self):
        return [(a.name, a.pid) for a in self.apps.values() if a.running]

    def titles(self, pid):
        return Titles(self.apps[pid]).titles(pid) if pid in self.apps else []

    def raise_window(self, pid, title):
        return True

    def apps_in_front(self):  # the first app given is in front, then the others in order
        return [a.pid for a in self.apps.values() if a.running and a.wins]

    def __getattr__(self, name):  # the desktop's methods, by the pid they are given
        if name in ("windows", "focused", "capture", "content", "off_screen", "bundle", "tabs", "new_item_keys", "role"):
            return lambda pid, *a: getattr(self.desks[pid], name)(pid, *a) if pid in self.desks else (
                [] if name == "windows" else None)
        raise AttributeError(name)


def multi_session(tmp_path, passes, front, *others, **settings):
    apps = Apps(front, *others)
    sess, brain, logs = live_session(tmp_path, passes, apps, **settings)
    sess.windows = sess.desktop = apps
    sess.observer = PinnedObserver(apps, sess.working)
    sess._frontmost = lambda: (front.name, front.pid)
    sess._pid_for_app = lambda name: next((a.pid for a in apps.apps.values() if a.name == name and a.running), None)
    sess.apps = lambda: [a.name for a in apps.apps.values()]
    del sess._grab_window
    return sess, brain, logs


def on_disk(tmp_path) -> str:
    return "\n".join(p.read_text(errors="ignore") for p in tmp_path.rglob("*") if p.is_file())


def _his_chrome():
    chrome = Windows()
    chrome.window(1, "Inbox - Gmail", page=[("AXStaticText", "Your bank statement is ready", "")],
                  tabs=["Inbox - Gmail", "Bank - Statement"], selected="Inbox - Gmail")
    return chrome


def test_an_app_that_is_not_running_is_launched_and_nothing_of_the_window_in_front_is_read(tmp_path):
    """F1 / R1 / F14: "Open TextEdit and write..." with his Gmail in front and TextEdit not running: Gmail is never
    read (nor by the instant table, nor into a prompt or the run log); TextEdit's restored document is his; the task
    writes in a new document of its own, once TextEdit's first window has shown."""
    chrome = _his_chrome()
    launches = {"n": 0}

    def restore(app):  # its first window shows a moment after the launch
        launches["n"] += 1

    textedit = Windows(name="TextEdit", pid=9, browser=False, running=False, on_launch=restore)
    shown = {"after": 3}
    real_windows = Desk.windows

    def windows_late(self, pid):
        a = self.app
        if a is textedit and a.running and not a.wins:
            shown["after"] -= 1
            if shown["after"] <= 0:
                a.window(5, "notes.txt", page=[("AXTextArea", "", "his private note: call the bank")],
                         kind="document")
        return real_windows(self, pid)

    passes = [[{"action": "type", "element": 1, "text": "hello from Wingman"}]]
    sess, brain, logs = multi_session(tmp_path, passes, chrome, textedit)
    for d in sess.desktop.desks.values():
        d.windows = windows_late.__get__(d)
    run(sess, "Open TextEdit and write a note saying hello from Wingman")
    assert chrome.reads == [] and launches["n"] == 1
    assert set(textedit.reads) == {6} and textedit.wins[6]["els"][0].value == "hello from Wingman"
    assert textedit.wins[5]["els"][0].value == "his private note: call the bank"
    assert all("bank" not in c["prompt"] and "Gmail" not in c["prompt"] for c in brain.calls)
    disk = on_disk(tmp_path)
    assert "Gmail" not in disk and "bank" not in disk and "notes.txt" not in disk


def test_a_web_address_opens_in_a_window_of_the_tasks_own_and_his_window_is_never_read(tmp_path):
    """R2c / R3: with his browser running, a new window of the task's own is made first (cmd+n), then the page opens
    as a tab there (the browser's most recent window); his window, its tabs and their titles are never read, and his
    tabs stay as they were."""
    chrome = _his_chrome()
    chrome.opens_tab = True
    passes = [[{"action": "look"}]]
    sess, brain, logs = multi_session(tmp_path, passes, chrome)
    run(sess, "go to example.com and find the price")
    keys = [(k, v) for k, _, v in chrome.log]
    assert keys.index(("key", "cmd+n")) < keys.index(("open_url", "https://example.com"))
    assert keys.count(("open_url", "https://example.com")) == 1
    assert sess.working.number == 2 and 2 in sess.working.made and sess.working.his_tabs == []
    assert [t.title for t in chrome.wins[1]["tabs"]] == ["Inbox - Gmail", "Bank - Statement"]  # his: untouched
    assert set(chrome.reads) <= {2}
    assert all("bank" not in c["prompt"].lower() and "inbox" not in c["prompt"].lower() for c in brain.calls)


def test_a_page_that_lands_in_another_window_is_not_followed(tmp_path):
    """With the task's own window pinned, open_url's page must show there; one that appeared in his window instead is
    not followed, and that is said."""
    from wingman.actions import Action

    chrome = _his_chrome()
    chrome.opens_tab = True
    sess, brain, logs = multi_session(tmp_path, [], chrome)
    run(sess, "open Chrome in a new window and search for cats")
    assert sess.working.number == 2
    sess.task_active = True
    sess.skills._task()
    chrome.focus = 1  # he clicked his window: the browser's most recent window is his now
    obs = chrome.observe(False, chrome.pid, window=2)
    assert sess.runner.run(Action("open_url", url="https://example.com"), obs).startswith("ok")
    sess._retarget(Action("open_url", url="https://example.com"))
    assert sess.working.number == 2
    assert any("the page opened in another window, not the one I am working in, so I did not follow it" in line
               for line in logs)

def test_a_new_tab_that_never_shows_is_not_assumed(tmp_path):
    """F3: a new window asked for (cmd+n), nothing new seen: it says so and waits; it never works in his window."""
    chrome = _his_chrome()
    chrome.execute = lambda action, point, pid=None, ref=None: chrome.log.append((action.kind, None, action.keys))
    sess, brain, logs = multi_session(tmp_path, [[{"action": "click", "label": "Bank - Statement"}]], chrome)
    run(sess, "open Chrome in a new window and search for cats")
    assert ("key", None, "cmd+n") in chrome.log and chrome.reads == [] and brain.calls == []  # a window of its own
    assert sess.control.paused.is_set() and sess.working.withheld
    assert any("none appeared, so I did not work in yours" in line for line in logs)


@pytest.mark.parametrize("name, bundle, said, kind, expect", [
    ("Preview", "com.apple.Preview", None, "document", "ask"),
    ("Pages", "com.apple.iWork.Pages", None, "document", "ask"),
    ("Calculator", "com.apple.calculator", None, "", "adopt"),
    ("Notes", "com.apple.Notes", None, "document", "adopt"),           # one main window over his library: adopted, said
    ("Mail", "com.apple.mail", None, "document", "cmd+n"),             # D6: a new message, never his mail viewer
    ("Scrivener", "com.example.scrivener", True, "document", "adopt"),  # D6: not in the table: asked once; never New
    ("Ledger", "com.example.ledger", False, "document", "no"),          # ... and he said no
    ("Tuner", "com.example.tuner", True, "", "adopt"),
    ("Vault", "com.example.vault", False, LookupError, "no"),
])
def test_its_own_place_is_made_by_the_apps_own_means(tmp_path, name, bundle, said, kind, expect):
    """R3 / F6 / F5 / D6: the table per app, not a blanket cmd+n; an app not in it is asked about once."""
    app = Windows(name=name, pid=21, browser=False, bundle=bundle)
    app.new_item = "cmd+n"  # a File menu with New on cmd+N: never used for an app not in the table
    app.window(1, "Mine", page=[("AXTextArea", "", "his words")], kind="document" if kind is LookupError else kind)
    sess, brain, logs = multi_session(tmp_path, [], app)
    asked = []
    sess.runner.confirm = lambda d, r: asked.append(d) or said
    if kind is LookupError:
        sess.desktop.desks[21].content = lambda pid, n: (_ for _ in ()).throw(LookupError("not matched"))
    run(sess, f"In {name}, write hello")
    keys = [k for kind_, _, k in app.log if kind_ == "key"]
    assert asked == ([f"I haven't worked in {name} before. Use its window?"] if said is not None else [])
    if expect == "adopt":
        assert sess.working.number == 1 and keys == []
        assert any("main window" in line for line in logs)
        if name == "Notes":
            assert any(line == "🪟 Working in Notes' main window; it shows your notes." for line in logs)
    elif expect == "cmd+n":
        assert keys == ["cmd+n"] and sess.working.number == 2 and 1 not in app.reads
    elif expect == "no":
        assert keys == [] and sess.working.withheld and app.reads == [] and not sess.task_active
        assert any(f"OK, I won't work in {name}'s window; nothing was changed." in line for line in logs)
    else:
        assert keys == [] and sess.working.withheld and app.reads == [] and sess.control.paused.is_set()
        assert any(f"I can't open a new {name} window of my own:" in line for line in logs)


def test_what_he_said_about_an_app_is_remembered_shown_and_forgotten(tmp_path):
    from wingman.cli import memory_report
    from wingman.settings_model import reset_place

    for i, expect_asked in enumerate((1, 0)):
        app = Windows(name="Scrivener", pid=21, browser=False, bundle="com.example.scrivener")
        app.window(1, "Mine", page=[("AXTextArea", "", "his words")], kind="document")
        sess, brain, logs = multi_session(tmp_path, [], app)
        sess.s.home = tmp_path
        asked = []

        def confirm(d, r):  # his own answer on the panel: remembered (G7)
            asked.append(d)
            return True

        confirm.asks_him = True
        sess.runner.confirm = confirm
        run(sess, "In Scrivener, write hello")
        assert len(asked) == expect_asked and sess.working.number == 1  # asked the first time only
    assert "Scrivener: works: -; you said: may use its window: yes" in memory_report(tmp_path)
    assert reset_place(tmp_path, "Scrivener", "") >= 1
    assert "may use its window" not in memory_report(tmp_path)


def test_a_dialog_the_task_opens_is_its_working_window_until_it_closes_then_it_goes_back(tmp_path):
    """R4 / F10: a window that appears after the task's own action is the task's: acting there is allowed, it is
    the working window while open (said once), and when it closes the task returns without a "was closed" pause."""
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "Draft", page=[("AXButton", "Save", "")], kind="")

    def save(a, action):
        a.window(7, "Save", x=100, page=[("AXButton", "Save", ""), ("AXTextField", "Save As", "")])
        a.focus = 7

    real = app.execute

    def execute(action, point, pid=None, ref=None):
        real(action, point, pid, ref)
        if action.kind == "click" and getattr(ref, "label", "") == "Save" and app.focus == 1:
            save(app, action)
        elif action.kind == "key" and action.keys == "return" and 7 in app.wins:
            del app.wins[7]
            app.focus = 1

    app.execute = execute
    passes = [[{"action": "click", "label": "Save"}], [{"action": "type", "label": "Save As", "text": "x"}],
              [{"action": "key", "keys": "return"}], [{"action": "wait", "seconds": 0.1}]]
    sess, brain, logs = session(tmp_path, passes, app)
    run(sess, "save this document")
    assert ("type", "Save As", "x") in app.log and not refused(logs)
    assert any("working in the “Save” window while it is open" in line for line in logs)
    assert sess.working.number == 1 and not any("was closed" in line for line in logs)
    assert not sess.control.paused.is_set()


def test_his_tab_in_front_is_never_read_and_the_task_goes_back_to_its_own(tmp_path):
    """R5 / F12: on every read, one of his tabs in front (he switched to it) is withheld from the model and the
    disk, said in one line, and the task's own tab is selected again; tab-switching keys are refused."""
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], tabs=["Bank - Statement", "Reaction"],
               selected="Reaction")
    app.wins[1]["els"].append(Element(0, "AXStaticText", "", "", 0, 0, 1, 1))

    def he_switches(n):
        if n == 1:
            app.wins[1]["selected"] = app.wins[1]["tabs"][0]

    real_observe = app.observe

    def observe(vision, pid=None, window=None):  # each tab its own page
        w = app.wins[1]
        w["els"][1].label = "balance 12,345" if w["selected"] is w["tabs"][0] else ""
        return real_observe(vision, pid, window)

    app.observe = observe

    passes = [[{"action": "key", "keys": "ctrl+tab"}], [{"action": "click", "label": "Start"}]]
    sess, brain, logs = session(tmp_path, passes, app)
    brain.on_pass = he_switches
    run(sess, "press Start on the reaction page")
    assert any("switching tabs with keys" in line for line in refused(logs))
    assert any("one of your own tabs is in front" in line for line in logs)
    assert app.wins[1]["selected"] is app.wins[1]["tabs"][1]  # back on the task's tab
    assert all("12,345" not in c["prompt"] for c in brain.calls) and "12,345" not in on_disk(tmp_path)
    assert ("click", "Start", None) in app.log


def test_a_name_must_be_whole_words_of_a_title(tmp_path):
    """Surviving mutant named_substring: "my Mail window" never names a window titled "Gmail"."""
    from wingman.actions import Action

    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Gmail", x=900, page=[("AXButton", "Archive", "")])
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "press Start on the reaction page, then check my Mail window")
    sess.skills._task()
    app.focus = 2
    assert "another of your windows" in sess._guard_pages(Action("key", keys="e"), None,
                                                          app.observe(False, app.pid, window=sess.working.number))


def test_pinning_another_window_takes_its_own_title_not_the_last_ones(tmp_path):
    """F20: the working window's title is the pinned window's, "" when it has none."""
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "notes.txt", page=[("AXTextArea", "", "")], kind="")
    app.window(2, "", x=50, page=[("AXTextArea", "", "")], kind="")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "add a line to this document")
    assert sess.working.title == "notes.txt"
    sess.working.mine.add(2)
    sess._resolved_number = 2
    sess._announce_target("a window it opened", opened=True)
    assert sess.working.number == 2 and sess.working.title == ""


def test_a_cold_launch_waits_for_the_apps_first_window_before_saying_it_has_none(tmp_path):
    """F14: Calculator not running; its window shows a moment after the launch: adopted (its main window), not
    "shows no window"."""
    chrome = _his_chrome()
    calc = Windows(name="Calculator", pid=11, browser=False, running=False)
    late = {"calls": 0}
    sess, brain, logs = multi_session(tmp_path, [], chrome, calc)
    desk = sess.desktop.desks[11]
    real = Desk.windows

    def windows(pid):
        if calc.running and not calc.wins:
            late["calls"] += 1
            if late["calls"] > 4:
                calc.window(1, "Calculator", page=[("AXButton", "2", "")], kind="")
        return real(desk, pid)

    desk.windows = windows
    run(sess, "In Calculator, work out 2 plus 2")
    assert sess.working.pid == 11 and sess.working.number == 1 and chrome.reads == []
    assert not any("shows no window" in line for line in logs)


def test_his_tabs_are_told_by_their_element_wherever_they_move():
    from wingman.live.working_window import WorkingWindow

    a, b = object(), object()
    ww = WorkingWindow(his_tabs=[(0, a)])
    assert ww.is_his_tab(3, a) is True    # his tab, moved
    assert ww.is_his_tab(0, b) is False   # a new tab now where his was
    ww.his_tabs = [(1, None)]             # no element to tell by: its position
    assert ww.is_his_tab(1, None) and not ww.is_his_tab(2, None)


def _opens_url_late(chrome, polls=3):
    """open_url in this fake: a new selected tab, shown only after a few looks at the window list."""
    real, pending = chrome.execute, {"n": None}

    def execute(action, point, pid=None, ref=None):
        out = Windows.execute(chrome, action, point, pid, ref)
        if action.kind == "open_url":
            pending["n"] = polls
        return out

    chrome.execute = execute
    return pending


def test_open_an_address_is_opened_once_and_the_tab_waited_for(tmp_path):
    """The instant table's "open <address>" opens it once (the start does not open it too), after a window of the
    task's own is made, and the new tab there is waited for before it is worked in; his window is never read."""
    chrome = _his_chrome()
    pending = _opens_url_late(chrome)
    sess, brain, logs = multi_session(tmp_path, [], chrome)
    desk = sess.desktop.desks[42]
    real = Desk.windows

    def windows(pid):
        if pending["n"] is not None:
            pending["n"] -= 1
            if pending["n"] <= 0:
                pending["n"] = None
                w = chrome.wins[chrome.focus]
                w["tabs"].append(TabRef("Example Domain"))
                w["selected"] = w["tabs"][-1]
        return real(desk, pid)

    desk.windows = windows
    run(sess, "open example.com")
    assert [k for k, _, _ in chrome.log].count("open_url") == 1 and ("key", None, "cmd+n") in chrome.log
    own = sess.working.number
    assert own == 2 and sess.working.task_tab[1] is chrome.wins[2]["tabs"][-1]
    assert len(chrome.wins[1]["tabs"]) == 2 and set(chrome.reads) <= {2}

def test_a_new_window_asked_for_is_waited_for_until_it_shows(tmp_path):
    """R3: after cmd+n the new window may take a moment: it is waited for, not given up on at once."""
    sess, brain, logs, app = _textedit(tmp_path, [])
    desk = sess.desktop
    real, seen = Desk.windows, {"n": 0}

    def windows(pid):
        out = real(desk, pid)
        if 2 in app.wins and seen["n"] < 5:
            seen["n"] += 1
            return [w for w in out if w.number != 2]
        return out

    desk.windows = windows
    run(sess, "Open TextEdit and write a note")
    assert sess.working.number == 2 and not sess.control.paused.is_set()


def test_nothing_is_captured_while_no_window_is_pinned_never_the_apps_front_window(tmp_path, monkeypatch):
    """F15: with a desktop, a capture of the target app with nothing pinned, or while withheld, is None; the app's
    front window (his) is never the fallback."""
    from wingman.live import screen_stream

    monkeypatch.setattr(screen_stream, "grab_app_window", lambda pid: (_ for _ in ()).throw(AssertionError("front")))
    sess, brain, logs, app = _textedit(tmp_path, [])
    app.execute = lambda action, point, pid=None, ref=None: None  # no window of its own can be made: withheld
    run(sess, "Open TextEdit and write a note")
    assert sess.working.withheld and sess._grab_window(app.pid) is None and sess.desktop.captured == []
    assert "notes.txt" not in on_disk(tmp_path)  # his document's title is not written (R7)


def test_skills_pixels_are_of_the_working_window_by_number_only(monkeypatch):
    """F16: world.WindowPixelSource captured the app's first window; pinned, it captures the working window by its
    number, and nothing when none is pinned."""
    from wingman import pixels
    from wingman.world import WindowPixelSource

    made = []

    class Fake:
        def __init__(self, pid, follow=False, **kw):
            self.pid, self.follow, self._wid = pid, follow, None
            made.append(self)

        def grab(self, region=None):
            return ("frame of", self._wid)

        def window(self):
            return self._wid, (0, 0, 10, 10)

    monkeypatch.setattr(pixels, "WindowPixels", Fake)
    src = WindowPixelSource()
    pinned = {7: 31}
    src.pinned = pinned.get
    assert src.grab(7) == ("frame of", 31) and made[-1].follow
    pinned[7] = 32  # pinned again (a dialog it opened)
    assert src.grab(7) == ("frame of", 32)
    assert src.grab(8) is None and src.window(8) is None  # nothing pinned for that app: no capture at all


def test_what_he_shows_it_is_read_from_the_window_he_is_in_and_becomes_the_working_window(tmp_path):
    """F17: a demonstration is him pointing: it is read from the window he works in (not the task's pinned one),
    and that window is the working window afterwards."""
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Shop", x=900, page=[("AXButton", "Buy", "")])
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "press Start on the reaction page")
    sess.task_active = True
    app.focus = 2  # he shows it how in the other window
    probe = sess.demo._make_probe()
    assert probe.read(app.pid).window == 2
    sess.demo._carry_on(None)
    assert sess.working.number == 2 and sess.target_title.startswith("Shop")


def test_remember_files_the_lesson_for_the_app_it_names_not_the_window_in_front_nor_the_last_tasks(tmp_path):
    app = Windows(name="TextEdit", pid=9, browser=False)
    app.window(1, "old.txt", page=[("AXTextArea", "", "")], kind="")
    app.window(2, "plan.md", x=50, page=[("AXTextArea", "", "")], kind="")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "add a line to this document")
    sess._end_task("🛑 stopped for the test")
    app.focus = 2
    noted = []
    sess.skills._noted = lambda app_, site, lesson, text, *a: noted.append((app_, site))
    sess.apps = lambda: ["TextEdit", "Notes"]
    reads = list(app.reads)
    assert sess.skills.remember("remember to use headings")
    assert noted[-1] == ("*", "") and app.reads == reads  # names no app: every app; D8: no read of the window
    assert sess.skills.remember("remember to use headings in Notes")
    assert noted[-1] == ("Notes", "") and app.reads == reads


def test_his_page_is_taken_as_in_front_when_the_focused_window_cannot_be_told(tmp_path):
    """Surviving mutant user_page_title_fallback: a setup's guard fails closed when the focused window cannot be
    read."""
    app = Windows()
    app.window(1, "Inbox - Gmail", page=[("AXButton", "Compose", "")])
    sess, brain, logs = session(tmp_path, [], app)
    sess.target_pid = app.pid
    sess.protect_user_pages()
    assert sess._user_page_in_front() is True
    sess.desktop.focused = lambda pid: (_ for _ in ()).throw(OSError("Accessibility did not answer"))
    assert sess._user_page_in_front() is True


def test_a_reactive_brain_is_never_shown_his_tab_and_the_task_goes_back_to_its_own(tmp_path):
    """R5 for the Reactive path: a frame while the last read found his tab in front is not asked about; the
    task's tab is selected again."""
    from types import SimpleNamespace

    from wingman.live.frames import Shot

    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], tabs=["Bank - Statement", "Reaction"],
               selected="Reaction")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "press Start on the reaction page")
    sess.task_active = True
    sess.observer.observe(False, app.pid)  # the task's tab, then he switches to his
    app.wins[1]["selected"] = app.wins[1]["tabs"][0]
    sess.observer.observe(False, app.pid)
    assert sess.working.his_tab_in_front
    white = Image.new("RGB", (200, 100), (255, 255, 255))
    frames = SimpleNamespace(next=lambda after, timeout: Shot(white, 0, 0, 200, 100, 1.0, 1.0, number=1))
    asked = []
    sess._may_ask = lambda st: asked.append(1) or True
    sess._panel = lambda st, force=False: None
    assert sess._next_frame(_frame_state(True, frames)) is None and asked == []
    assert app.wins[1]["selected"] is app.wins[1]["tabs"][1]


def test_an_app_the_brain_launches_mid_task_gets_its_own_document_and_its_restored_one_stays_his(tmp_path):
    """F4: the brain's own open_app of an app that was not running: the document it reopens at launch is his (never
    read); the task writes in a new document."""
    chrome = Windows()
    chrome.window(1, "Recipe", page=[("AXStaticText", "Pancakes", "")], tabs=["Recipe"], selected="Recipe")

    def restore(app):
        app.window(5, "diary.txt", page=[("AXTextArea", "", "dear diary, a secret")], kind="document")

    textedit = Windows(name="TextEdit", pid=9, browser=False, running=False, on_launch=restore)
    passes = [[{"action": "open_app", "app": "TextEdit"}], [{"action": "type", "element": 1, "text": "Pancakes"}]]
    sess, brain, logs = multi_session(tmp_path, passes, chrome, textedit)
    run(sess, "copy this page's title into a new note")
    assert 5 not in textedit.reads and textedit.wins[5]["els"][0].value == "dear diary, a secret"
    assert ("key", None, "cmd+n") in textedit.log and textedit.wins[6]["els"][0].value == "Pancakes"
    assert all("secret" not in c["prompt"] for c in brain.calls) and "diary" not in on_disk(tmp_path)


def test_a_document_the_app_reopens_late_at_launch_is_never_taken_for_the_tasks_new_one(tmp_path):
    """F4 / F14: TextEdit reopens his document a moment after launching, on top: the launch is waited out, so that
    document is his and the task's own is the window cmd+n opened."""
    chrome = Windows()
    chrome.window(1, "Recipe", page=[("AXStaticText", "Pancakes", "")], tabs=["Recipe"], selected="Recipe")
    textedit = Windows(name="TextEdit", pid=9, browser=False, running=False)
    passes = [[{"action": "open_app", "app": "TextEdit"}], [{"action": "type", "element": 1, "text": "Pancakes"}]]
    sess, brain, logs = multi_session(tmp_path, passes, chrome, textedit)
    desk, real, polls = sess.desktop.desks[9], Desk.windows, {"n": 0}

    def windows(pid):
        if textedit.running and 5 not in textedit.wins:
            polls["n"] += 1
            if polls["n"] == 3:  # his document, reopened on top
                textedit.window(5, "diary.txt", page=[("AXTextArea", "", "dear diary, a secret")], kind="document")
                textedit.focus = 5
        return real(desk, pid)

    desk.windows = windows
    run(sess, "copy this page's title into a new note")
    assert sess.working.number != 5 and 5 not in textedit.reads
    assert textedit.wins[5]["els"][0].value == "dear diary, a secret"


# ---------------------------------------------------------------- review 4, second read


def test_an_address_asked_for_in_another_app_never_pins_that_apps_window(tmp_path):
    """Second read #1: TextEdit in front, "go to github.com": the browser that opens it is waited on, never the app
    in front; his document is not taken for a new window of its own."""
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Secret plan.txt", page=[("AXTextArea", "", "the plan")], kind="document")
    chrome = Windows()
    chrome.window(3, "Inbox - Gmail", page=[("AXStaticText", "mail", "")], tabs=["Inbox - Gmail"],
                  selected="Inbox - Gmail")
    sess, brain, logs = multi_session(tmp_path, [], textedit, chrome)
    run(sess, "go to github.com and tell me the stars of react")
    assert 1 not in sess.working.mine and textedit.reads == []
    assert "Secret plan" not in on_disk(tmp_path)


def test_a_browser_launched_by_an_address_adopts_only_a_lone_new_tab_never_restored_ones(tmp_path):
    """Second read #1: a browser that was not running, launched by open_url, restores his window with tabs: no tab
    can be told for the task's, so it asks; launched with one window and one tab, that tab is the task's."""
    for restored, expect in ((["Bank", "Example"], None), (["Example"], 1)):
        textedit = Windows(name="TextEdit", pid=9, browser=False)
        textedit.window(1, "Draft", page=[("AXTextArea", "", "")], kind="")
        chrome = Windows(running=False)
        sess, brain, logs = multi_session(tmp_path / str(len(restored)), [], textedit, chrome)

        def execute(action, point, pid=None, ref=None, chrome=chrome, restored=restored):
            if action.kind == "open_url":
                chrome.running = True
                chrome.window(4, restored[-1], page=[("AXStaticText", "page", "")], tabs=restored,
                              selected=restored[-1])
                from wingman.executor import Opened

                return Opened(True, "open_url", "opened", receiver=chrome.pid)

        sess.windows.execute = execute
        sess.desktop.execute = execute
        run(sess, "go to example.com and read the heading")
        assert sess.working.number == (4 if expect else None)
        assert chrome.reads == ([] if expect is None else chrome.reads)


def test_a_named_tab_is_not_pinned_or_written_before_the_switch(tmp_path):
    """Second read #2: the window is pinned (and its title written) only once the named tab is in front; a tab
    that is not found leaves nothing pinned and nothing read."""
    app = Windows()
    app.window(1, "Bank statement", page=[("AXStaticText", "balance 12,345", "")],
               tabs=["Lo-fi beats - YouTube", "Bank statement"], selected="Bank statement")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "switch to my YouTube tab and pause it")
    assert "Bank statement" not in on_disk(tmp_path) and sess.working.number == 1
    app2 = Windows(pid=43)
    app2.window(1, "Bank statement", page=[("AXStaticText", "balance 12,345", "")],
                tabs=["Mail", "Bank statement"], selected="Bank statement")
    sess2, brain2, logs2 = session(tmp_path / "b", [], app2)
    run(sess2, "switch to my YouTube tab and pause it")
    assert sess2.working.withheld and app2.reads == [] and "Bank statement" not in on_disk(tmp_path / "b")


def test_pointing_at_the_page_in_front_while_naming_another_app_adopts_the_page_not_his_document(tmp_path):
    """Second read #3: "copy this page into TextEdit" with Chrome in front: the page is the working window; his
    TextEdit document is not adopted."""
    chrome = Windows()
    chrome.window(1, "Recipe", page=[("AXStaticText", "Pancakes", "")], tabs=["Recipe"], selected="Recipe")
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(5, "diary.txt", page=[("AXTextArea", "", "dear diary")], kind="document")
    sess, brain, logs = multi_session(tmp_path, [], chrome, textedit)
    run(sess, "copy this page into TextEdit")
    assert (sess.working.pid, sess.working.number) == (42, 1) and textedit.reads == []


def test_a_launched_app_that_cannot_give_a_place_is_not_read(tmp_path):
    """Second read #4: Preview launched (not running) reopens his PDF; it asks, and nothing of Preview is read
    by anything after (the skills' first read included)."""
    chrome = _his_chrome()

    def restore(app):
        app.window(5, "tax return.pdf", page=[("AXStaticText", "income 99,000", "")], kind="document")

    preview = Windows(name="Preview", pid=13, browser=False, running=False, on_launch=restore)
    sess, brain, logs = multi_session(tmp_path, [], chrome, preview)
    run(sess, "Open Preview and make a new document")
    assert preview.reads == [] and chrome.reads == [] and sess.control.paused.is_set()


def test_a_browser_read_without_its_tab_strip_is_withheld_while_he_has_tabs(tmp_path):
    """Second read #5: a read cut short before the tab strip cannot say which tab is in front: not passed on."""
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")], tabs=["Bank", "Reaction"], selected="Reaction")
    sess, brain, logs = session(tmp_path, [], app)
    run(sess, "press Start on the reaction page")
    assert sess.working.his_tabs
    app.tab_elements = lambda number: []  # the strip is not in this read
    assert sess.observer.observe(False, app.pid).elements == [] and sess.working.his_tab_in_front


def test_a_key_with_no_element_goes_only_to_the_working_window_and_none_while_nothing_is_settled(tmp_path):
    from types import SimpleNamespace

    from wingman.actions import Action

    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    app.window(2, "Mail", x=900, page=[("AXButton", "Archive", "")])
    sess, brain, logs = session(tmp_path, [], app)
    sess.skills.task = SimpleNamespace(requests=[])
    sess.task_active, sess.target_pid = True, 42
    obs = Observation("Google Chrome", [], pid=42)
    sess._withhold_window(42)  # nothing settled yet: his window 1 is in front
    why = sess._guard_pages(Action("key", keys="space"), None, obs)
    assert "not settled which window" in why
    assert "not settled" in sess._guard_pages(Action("key", keys="cmd+w"), None, obs)  # an app menu's key too
    assert sess._guard_pages(Action("key", keys="cmd+n"), None, obs) == ""  # its own place: a new window
    assert "not settled" in sess._guard_pages(Action("key", keys="cmd+t"), None, obs)  # a tab in his window
    sess.working.withheld, sess.working.number, sess.working.title = False, 1, "Reaction"
    app.focus = 1
    assert sess._guard_pages(Action("key", keys="space"), None, obs) == ""
    app.focus = 2
    why = sess._guard_pages(Action("type", text="hello"), None, obs)
    assert "another of your windows has the keyboard" in why and why.startswith("Aim the keys at an element")
    app.focus = None  # which window has the keyboard cannot be told
    assert "can't tell which window has the keyboard" in sess._guard_pages(Action("key", keys="space"), None, obs)


def test_a_stop_typed_while_it_waits_for_a_launch_is_taken_between_polls(tmp_path):
    """A launch waits up to LAUNCH_WAIT_S for the app; a "stop" typed meanwhile ends the wait at the next poll and the
    task, instead of after the wait."""
    chrome = _his_chrome()
    calc = Windows(name="Calculator", pid=11, browser=False, running=False)
    sess, brain, logs = multi_session(tmp_path, [], chrome, calc)
    polls = []

    def never_starts(name):
        polls.append(name)
        if len(polls) == 2:
            sess.submit_text("stop")  # he types stop while it waits
        return None

    sess._pid_for_app = never_starts
    run(sess, "In Calculator, work out 2 plus 2")
    assert 2 <= len(polls) <= 3  # not polled for the whole 15 s
    assert not any("did not start" in line for line in logs)
    assert not sess.task_active and chrome.reads == []


def test_a_message_typed_while_it_waits_for_its_new_tab_is_taken_and_said(tmp_path):
    from wingman.live import place

    chrome = Windows()
    chrome.window(1, "Mail", tabs=["Mail"], selected="Mail")
    sess, brain, logs = session(tmp_path, [], chrome)
    looks = []
    real = sess._new_tab_or_window

    def never_appears(pid, before, only=None):
        looks.append(1)
        if len(looks) == 2:
            sess.submit_text("actually use the window in front")
        return None

    sess._new_tab_or_window = never_appears
    sess.submit_text("open example.com")
    sess.tick(0)
    assert 2 <= len(looks) <= 3 and len(looks) * 0.1 < place.OWN_WAIT_S
    assert any("I stopped waiting for my new window or tab" in line for line in logs)
    assert not any("none appeared" in line for line in logs)
    assert real is not None and not sess.inputs.empty()  # what he typed is taken next


def test_the_panels_resume_or_model_menu_does_not_cut_a_wait_short(tmp_path):
    chrome = Windows()
    chrome.window(1, "Mail", tabs=["Mail"], selected="Mail")
    sess, brain, logs = session(tmp_path, [], chrome)
    looks = []

    def never_appears(pid, before, only=None):
        looks.append(1)
        if len(looks) == 2:
            sess.resume()  # the panel's resume button: not something he typed or said
        return None

    sess._new_tab_or_window = never_appears
    sess.submit_text("open example.com")
    sess.tick(0)
    assert len(looks) > 3 and not any("I stopped waiting" in line for line in logs)
    assert any("none appeared" in line for line in logs)


def test_a_correction_keeps_the_settled_working_window_whatever_app_is_in_front(tmp_path):
    app = Windows()
    app.window(1, "Reaction", page=[("AXButton", "Start", "")])
    sess, brain, logs = session(tmp_path, [[{"action": "wait", "seconds": 0.1}]] * 3, app)
    run(sess, "press Start on the reaction page")
    sess.task_active = True
    sess._frontmost = lambda: ("Safari", 77)  # his Safari in front when he corrects it
    sess._new_instruction("no, the other button")
    assert sess.target_pid == 42 and sess.working.number == 1


def _resume_session(tmp_path, app):
    sess, brain, logs = session(tmp_path, [[{"action": "wait", "seconds": 0.1}]] * 3, app)
    opened = []
    real = sess._own_place_in
    sess._own_place_in = lambda pid, launched=False: (opened.append(pid), real(pid, launched))
    sess._open_url_place = lambda url, pid: opened.append(url)
    return sess, logs, opened


def test_a_resumed_long_task_carries_on_in_the_window_it_had_and_opens_no_new_place(tmp_path):
    app = Windows()
    app.window(1, "Mail", tabs=["Mail"], selected="Mail")
    app.window(2, "Game", x=900, tabs=["Game"], selected="Game")
    app.focus = 1  # his mail in front after the restart
    sess, logs, opened = _resume_session(tmp_path, app)
    tabs = len(app.wins[2]["tabs"]) + len(app.wins[1]["tabs"])
    sess.resume_saved({"goal": "grind XP on example.com until I stop you", "minutes": 0, "app": "Google Chrome",
                       "title": "Game - Google Chrome", "window": 2})
    assert opened == [] and len(app.wins[2]["tabs"]) + len(app.wins[1]["tabs"]) == tabs and len(app.wins) == 2
    assert sess.working.number == 2 and not sess.working.withheld


def test_a_resumed_long_task_whose_window_cannot_be_found_asks_and_reads_nothing_of_his(tmp_path):
    app = Windows()
    app.window(1, "Mail", tabs=["Mail"], selected="Mail")
    app.window(3, "Game", x=900, tabs=["Game"], selected="Game")  # the same title, another window: never by title
    sess, logs, opened = _resume_session(tmp_path, app)
    sess.resume_saved({"goal": "grind XP on example.com until I stop you", "minutes": 0, "app": "Google Chrome",
                       "title": "Game - Google Chrome", "window": 2})
    assert opened == [] and len(app.wins) == 2 and len(app.wins[1]["tabs"]) == 1
    assert sess.working.withheld and sess.control.paused.is_set()
    assert any("I could not find the Google Chrome window “Game”" in line for line in logs)
    assert app.reads == []


def test_a_cloud_picture_of_his_window_with_his_tabs_has_the_tab_strip_blacked_out_or_is_withheld(tmp_path):
    """He points at his browser window ("this page"): it is the working window and holds tabs of his. A picture for a
    cloud model blacks out its tab strip; with the strip not in the read, or his tab in front, nothing is sent."""
    app = Windows()
    app.window(1, "Lo-fi beats", page=[("AXButton", "Play", "")], tabs=["Lo-fi beats", "Bank - Statement"],
               selected="Lo-fi beats")
    sess, brain, logs = session(tmp_path, [], app)
    sess.target_pid = app.pid
    sess._adopt(1)
    sess._announce_target()
    sess.observer.observe(False, app.pid)  # its first read: the tab not in front is his
    assert sess.working.his_tabs
    picture = sess.picture_for(CLOUD)
    assert picture is not None and _black_at(picture, 150, 15) and _black_at(picture, 5, 15)  # the whole strip
    assert not _black_at(picture, 80, 50)  # the page is not
    sess.working.his_tabs = [(1, None)]
    app.tab_elements = lambda number: []  # a read without its tab strip
    logs.clear()
    assert sess.picture_for(CLOUD) is None
    assert any("not sending" in line for line in logs)


def test_a_page_is_never_followed_while_nothing_is_pinned(tmp_path):
    from wingman.executor import Opened

    app = Windows()
    app.window(1, "Mail", tabs=["Mail"], selected="Mail")
    sess, brain, logs = session(tmp_path, [], app)
    sess.task_active, sess.target_pid = True, 42
    sess._withhold_window(42)
    assert sess._follow_page(Opened(True, "open_url", "sent", receiver=42), {}, "ok") is False
    assert sess.working.withheld and sess.working.number is None


def test_two_apps_in_one_task_get_their_own_windows_and_going_back_finds_its_page_still_readable(tmp_path):
    """A real run went to TextEdit after reading a page, came back with open_app Chrome, got a second, never-loaded
    window of its own instead of the one with its page, and could read nothing for the rest of the task."""
    from wingman.perception import Element as El

    chrome = _his_chrome()
    chrome.opens_tab = True
    base = chrome.execute

    def execute(action, point, pid=None, ref=None):
        out = base(action, point, pid, ref)
        if action.kind == "open_url":  # the page loads in the tab it opened
            chrome.wins[chrome.focus]["els"] = [El(0, "AXHeading", "Example Domain heading", "", 20, 40, 200, 20)]
        return out

    chrome.execute = execute
    textedit = Windows(name="TextEdit", pid=9, browser=False)
    textedit.window(1, "Untitled 4", page=[("AXTextArea", "", "his draft")], kind="document")
    passes = [[{"action": "open_url", "url": "https://example.com"}],
              [{"action": "open_app", "app": "TextEdit"}],
              [{"action": "open_app", "app": "Google Chrome"}],
              [{"action": "look"}]]
    sess, brain, logs = multi_session(tmp_path, passes, chrome, textedit)
    run(sess, "go to example.com and put its heading in a new TextEdit note")
    chrome_keys = [(k, v) for k, _, v in chrome.log]
    assert chrome_keys.count(("key", "cmd+n")) == 1  # its one window: never a second, blank one
    assert ("key", None, "cmd+n") in textedit.log and 1 not in textedit.reads  # its own document, never his
    assert "YOU ARE WORKING IN: TextEdit" in brain.calls[2]["prompt"]
    assert "Example Domain heading" in brain.calls[3]["prompt"]  # its own window, its page still loaded
    assert "YOU ARE WORKING IN: Google Chrome" in brain.calls[3]["prompt"]
    assert sess.working.pid == chrome.pid and sess.working.number == 2


@pytest.mark.parametrize("new_tab", [False, True])
def test_the_first_read_after_its_page_loads_in_the_window_it_made_takes_every_tab_there_for_its_own(tmp_path,
                                                                                                      new_tab):
    """Real run (step brain): browsers.load_in put the page in the made window, Chrome's tab element there was a new
    one (or load_in added a tab), he was using the computer meanwhile, and the first read took the front tab for one
    of his: "One of your own tabs is in front ... I cannot find my tab", the task ended. No tab of his was ever seen
    in that window, so every tab at the first read after its own load is the task's."""
    from wingman.executor import Opened
    from wingman.perception import Element as El

    chrome = _his_chrome()
    base = chrome.execute

    def execute(action, point, pid=None, ref=None):
        out = base(action, point, pid, ref)
        if action.kind == "open_url":  # load_in: the page in the window the task made, not in his (focused or not)
            w = chrome.wins[2]
            page = TabRef("Example Domain")
            w["tabs"] = (w["tabs"] if new_tab else []) + [page]
            w["selected"] = page
            w["els"] = [El(0, "AXHeading", "Example Domain heading", "", 20, 40, 200, 20)]
            sess.control.last_user_input = time.monotonic() + 10  # he was using the computer meanwhile
            return Opened(True, "open_url", "loaded in the task's own window", receiver=chrome.pid,
                          window="Example Domain", number=2)
        return out

    chrome.execute = execute
    sess, brain, logs = multi_session(tmp_path, [[{"action": "look"}], [{"action": "done", "summary": "ok", "success": True}]], chrome)
    run(sess, "go to example.com and find the price")
    assert not any("One of your own tabs" in line for line in logs)
    assert not sess.working.his_tab_in_front and sess.working.number == 2
    assert any("Example Domain heading" in c["prompt"] for c in brain.calls)
    assert [t.title for t in chrome.wins[1]["tabs"]] == ["Inbox - Gmail", "Bank - Statement"]
