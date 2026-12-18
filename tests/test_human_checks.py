"""Human-verification checks are refused for every brain, and a click that leaves the site is noticed and undone.
From real runs (2026-12-17 `180233`: an empty link on an ad page, then "Verify you are human" clicked by the brain).
Fakes only: the runner is the one every brain's actions go through."""

from wingman.actions import Action
from wingman.lanes import Outcome
from wingman.perception import Element, Observation
from wingman.runner import ActionRunner
from wingman.safety import human_check


class Ex:
    def __init__(self):
        self.done = []

    def execute(self, action, point, pid=None, ref=None):
        self.done.append(action.describe())
        return Outcome(True, action.kind, "ax_press", "background")


def page(*elements, address="humanbenchmark.com/tests/reactiontime"):
    bar = Element(90, "AXTextField", "Address and search bar", address, 300, 20, 400, 24, ref="bar")
    return Observation("Google Chrome", [*elements, bar], pid=7, page=True)


def runner_with(frames=None):
    ex, logs, stops = Ex(), [], []
    r = ActionRunner(ex, lambda d, why: True, "risky", None, log=logs.append)
    r.stop = stops.append
    r.frame_url = lambda el: (frames or {}).get(el.id, "")
    return r, ex, logs, stops


def el(eid, role, label, value=""):
    return Element(eid, role, label, value, 100, 100 + eid * 30, 120, 24, ref=f"ref{eid}")


def test_a_cloudflare_check_is_refused_and_the_task_stops_with_one_line():
    r, ex, logs, stops = runner_with()
    out = r.run(Action("click", element=5), page(el(5, "AXCheckBox", "Verify you are human")))
    assert out.startswith("not done: a human-verification check") and "ask the user" in out
    assert ex.done == []
    assert stops == ["That is a human-verification check (“Verify you are human”): those are for you. Please do it "
                     "yourself, then tell me to carry on."]
    assert [line for line in logs if line.startswith("🛑")] == ["🛑 " + stops[0]]


def test_challenges_are_recognised_by_their_frame_even_without_words():
    frames = {3: "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/turnstile/if/ov2/abc",
              4: "https://newassets.hcaptcha.com/captcha/v1/abc/static/hcaptcha.html#frame=checkbox",
              6: "https://www.google.com/recaptcha/api2/anchor?ar=1&k=abc"}
    for eid, provider in ((3, "challenges.cloudflare.com"), (4, "hcaptcha.com"), (6, "google.com/recaptcha")):
        r, ex, _, stops = runner_with(frames)
        out = r.run(Action("click", element=eid), page(el(eid, "AXGroup", "")))
        assert f"from {provider}" in out and ex.done == [] and len(stops) == 1, eid


def test_by_words_role_and_kind():
    click = Action("click", element=1)
    assert human_check(click, el(1, "AXCheckBox", "I'm not a robot"))
    assert human_check(click, el(1, "AXButton", "hCaptcha checkbox. Select in order to trigger the challenge"))
    assert human_check(click, el(1, "AXCheckBox", "Confirm you are human"))
    assert human_check(Action("type", text="x", element=1), el(1, "AXTextField", "Enter the CAPTCHA"))
    assert human_check(click, el(1, "AXCheckBox", "human"))  # a checkbox about being human
    assert not human_check(click, el(1, "AXButton", "Human resources"))  # a button that merely says human
    assert not human_check(click, el(1, "AXLink", "Start the reaction test"))
    assert not human_check(Action("wait", seconds=1), el(1, "AXCheckBox", "Verify you are human"))
    assert not human_check(click, el(1, "AXButton", "Go"), "https://www.google.com/search?q=recaptcha")


def test_a_point_click_on_the_challenge_is_refused_too():
    r, ex, _, stops = runner_with()
    obs = page(el(5, "AXCheckBox", "Verify you are human"))
    from wingman.perception import Geometry

    obs.geometry = Geometry(1000, 1000, 1000, 1000)
    out = r.run(Action("click", x=150, y=262), obs)
    assert "human-verification" in out and ex.done == [] and stops


def test_an_unlabeled_link_is_not_clicked_by_id_but_can_be_by_position_on_purpose():
    r, ex, _, _ = runner_with()
    obs = page(el(15, "AXLink", ""), el(16, "AXLink", "Reaction Time"))
    out = r.run(Action("click", element=15), obs)
    assert out.startswith("not done: element [15] is a link with no label") and ex.done == []
    assert r.run(Action("click", element=16), obs) == "ok"
    from wingman.perception import Geometry

    obs.geometry = Geometry(1000, 1000, 1000, 1000)
    assert r.run(Action("click", x=150, y=562), obs) == "ok"  # by its position: on purpose
    assert r.run(Action("click", element=1), Observation("Finder", [el(1, "AXButton", "")], pid=3)) == "ok"


def test_a_click_that_leaves_the_site_is_said_once_and_undone_with_back():
    r, ex, logs, _ = runner_with()
    assert r.run(Action("click", element=16), page(el(16, "AXLink", "Sponsored"))) == "ok"
    ad = page(el(2, "AXButton", "Buy now"), address="https://ads.example.net/landing?id=1")
    out = r.run(Action("click", element=2), ad)
    assert out.startswith("not done: clicking “Sponsored” took the page from humanbenchmark.com to "
                          "ads.example.net") and "I went Back" in out
    assert ex.done == ["click element [16]", "press cmd+["]  # the action planned on the ad page did not run
    assert len([line for line in logs if line.startswith("↩️")]) == 1
    assert r.run(Action("click", element=16), page(el(16, "AXLink", "Docs"))) == "ok"  # back home: nothing to say


def test_same_site_moves_and_navigation_on_purpose_are_not_undone():
    r, ex, logs, _ = runner_with()
    r.run(Action("click", element=16), page(el(16, "AXLink", "Tests")))
    assert r.run(Action("click", element=3), page(el(3, "AXButton", "Start"),
                                                  address="https://www.humanbenchmark.com/dashboard")) == "ok"
    r.run(Action("click", element=16), page(el(16, "AXLink", "Elsewhere")))
    out = r.run(Action("open_url", url="https://humanbenchmark.com"), page(address="https://other.org/"))
    assert out == "ok" and "press cmd+[" not in ex.done  # it is going somewhere on purpose anyway
    assert any(line.startswith("↩️") for line in logs)


def test_a_page_still_loading_is_judged_on_a_later_read():
    r, ex, _, _ = runner_with()
    r.run(Action("click", element=16), page(el(16, "AXLink", "Sponsored")))
    assert r.notice(page(address="")) == ""  # no address yet
    assert "took the page from humanbenchmark.com to ads.example.net" in r.notice(
        page(address="ads.example.net/x"))
    assert ex.done[-1] == "press cmd+["


def _site_of(obs):
    return "ads" if "ads.example.net" in obs.elements[-1].value else "home"


def test_going_back_after_a_click_meets_the_same_checks_as_any_action():
    """Back is an action like any other (the design: every action goes through the same runner and checks): refused
    by the guard on your own pages, refused in Wingman's own console, and asked first when every action is."""
    ad = page(address="https://ads.example.net/landing")
    guarded, ex, _, _ = runner_with()
    ads_is_yours = lambda action, target, obs: "that is the user's own page" if _site_of(obs) == "ads" else ""  # noqa
    guarded.guard = ads_is_yours
    guarded.run(Action("click", element=16), page(el(16, "AXLink", "Sponsored")))
    assert "going Back did not work" in guarded.notice(ad) and ex.done == ["click element [16]"]

    own, ex, _, _ = runner_with()
    own.run(Action("click", element=16), page(el(16, "AXLink", "Sponsored")))
    own.host_pid = 7  # the page's window is now Wingman's own console
    assert "going Back did not work" in own.notice(ad) and ex.done == ["click element [16]"]

    asked = []
    ex = Ex()
    careful = ActionRunner(ex, lambda d, why: asked.append(d) or "Sponsored" in d, "all", None,
                           log=lambda line: None)  # you allow the click, and say no to going Back
    careful.frame_url = lambda el: ""
    careful.run(Action("click", element=16), page(el(16, "AXLink", "Sponsored")))
    asked.clear()
    ex.done.clear()
    assert "going Back did not work" in careful.notice(ad)
    assert asked == ["I'm about to go back in Google Chrome. OK?"] and ex.done == []


# --- the engine around the runner: a refused check ends the task once, and leaves nothing for the next request


class _Pages:
    """An observer whose page is whatever `self.obs` is now (a Chrome window, pid 7)."""

    def __init__(self, obs):
        self.obs = obs

    def observe(self, vision=False, pid=None):
        return self.obs


def _engine_on(obs, passes, ex=None):
    import json

    from wingman.config import ModelProfile, Settings
    from wingman.control import Control
    from wingman.live.engine import Engine

    class Brain:
        profile = ModelProfile(name="brain", provider="ollama", model="m", vision=False)

        def __init__(self):
            self.passes, self.calls = list(passes), []

        def stream(self, system, prompt, image, cancel, *, stable=""):
            self.calls.append(prompt)
            for line in (self.passes.pop(0) if self.passes else []):
                yield json.dumps(line) + "\n"

    ex = ex or Ex()
    runner = ActionRunner(ex, lambda d, why: True, "risky", None, log=lambda *_: None)
    runner.frame_url = lambda el: ""
    events, logs = [], []
    pages = _Pages(obs)
    e = Engine(Settings(home=None), Brain(), None, pages, runner, Control(), log=logs.append, sink=events.append)
    e._frontmost = lambda: ("Google Chrome", 7)
    e._grab_window = lambda pid: None
    e._wait_for_change = lambda timeout: False
    return e, ex, events, logs, pages


def _ticks(e, n=6):
    for _ in range(n):
        e.tick(0)


def test_a_refused_human_check_ends_the_task_once_and_the_next_request_starts_clean():
    from wingman.live import events as ev

    check = page(el(5, "AXCheckBox", "Verify you are human"), el(6, "AXButton", "Go"))
    e, ex, events, logs, pages = _engine_on(check, [[{"action": "click", "element": 5},
                                                      {"action": "click", "element": 6}],
                                                     [{"action": "click", "element": 6}]])
    finished, finish = [], e.skills.finish
    e.skills.finish = lambda ok, why: finished.append(why) or finish(ok, why)
    e.submit_text("start the reaction test")
    _ticks(e)
    assert len(finished) == 1
    assert not e.task_active and ex.done == []  # neither the check nor the action after it ran
    ends = [x for x in events if isinstance(x, ev.TaskEnd)]
    assert len(ends) == 1 and "human-verification" in ends[0].result
    assert e.skills.task is None  # no record of the refused click left for the next request to inherit
    starts = [x.id for x in events if isinstance(x, ev.ActionStart)]
    assert starts == [x.id for x in events if isinstance(x, ev.ActionEnd)]
    pages.obs = page(el(6, "AXButton", "Go"))  # you did the check yourself
    e.submit_text("carry on with the reaction test")
    e.tick(0)
    task = e.skills.task
    assert ex.done == ["click element [6]"]
    assert task is not None and task.actions == 1 and [(s.kind, s.target) for s in task.trace] == [("click", "Go")]


def test_a_click_that_ended_a_task_never_presses_back_in_the_next_one():
    """The last click of a task is not checked against the next task's page: you may have gone elsewhere since."""
    home = page(el(16, "AXLink", "Docs"))
    e, ex, *_, pages = _engine_on(home, [[{"action": "click", "element": 16}, {"action": "done", "summary": "ok"}],
                                          [{"action": "say", "text": "hello"}]])
    e.submit_text("summarise the release notes")
    _ticks(e)
    assert not e.task_active and ex.done == ["click element [16]"]
    pages.obs = page(el(2, "AXButton", "Inbox"), address="https://mail.example.com/")  # you went to your mail
    e.submit_text("what is on this page")
    _ticks(e, 2)
    assert "press cmd+[" not in ex.done


def test_after_you_take_over_and_navigate_resuming_never_presses_back():
    home = page(el(16, "AXLink", "Docs"))
    e, ex, *_, pages = _engine_on(home, [[{"action": "click", "element": 16}],
                                          [{"action": "say", "text": "hello"}]])
    e.submit_text("summarise the release notes")
    e.tick(0)
    assert ex.done == ["click element [16]"] and e.task_active
    e.control.paused.set()  # you took over
    e.tick(0)
    pages.obs = page(el(2, "AXButton", "Inbox"), address="https://mail.example.com/")  # and went elsewhere
    e.resume()
    _ticks(e, 2)
    assert "press cmd+[" not in ex.done


def test_going_back_leaves_the_runners_record_of_the_last_action_as_it_was():
    """runner.last feeds the no-effect verdict and the ActionEnd's lane: it stays the click's, not Back's."""
    r, ex, _, _ = runner_with()
    r.run(Action("click", element=16), page(el(16, "AXLink", "Sponsored")))
    clicked = r.last
    assert "I went Back" in r.notice(page(address="https://ads.example.net/landing"))
    assert ex.done[-1] == "press cmd+[" and r.last is clicked
