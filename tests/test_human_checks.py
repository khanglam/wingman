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
