"""The cloud advisor (advisor.py): when it is called and what it is sent, with a fake cloud model and a fake capture.
No real desktop, no network."""

import json

import httpx
import pytest
from PIL import Image

from fakes import FakeApp, FakeModel, live_session, run_until_idle
from wingman import advisor as adv
from wingman import author, secrets
from wingman.config import ModelProfile, Settings
from wingman.models import ModelError, Usage, make_client
from wingman.perception import Element, Geometry


class FakeCloud:
    """A cloud model: `replies` in order (a str, or a function of (system, text)); records each call."""

    def __init__(self, replies, model="claude-opus-5-5"):
        self.profile = ModelProfile(name="advisor (Anthropic claude-opus-5-5)", provider="anthropic", model=model,
                                    api_key_env="ANTHROPIC_API_KEY")
        self.replies = list(replies) if not callable(replies) else replies
        self.calls = []
        self.last_usage = None

    def stream(self, system, text, image_jpeg=None, cancel=None, *, stable="", temperature=None, max_tokens=None):
        self.calls.append({"system": system, "text": f"{stable}\n\n{text}" if stable else text, "image": image_jpeg})
        self.last_usage = Usage(input_tokens=1800, output_tokens=120, total_s=1.5)
        reply = self.replies(system, text) if callable(self.replies) else (self.replies.pop(0) if self.replies
                                                                            else "DIAGNOSIS: no idea.")
        yield reply

    def complete(self, system, text, image_jpeg=None, **_):
        return "".join(self.stream(system, text, image_jpeg))


SCREEN = (3024, 1964, 1512.0, 982.0)  # a 14" MacBook display: pixels and points


def fake_capture(calls=None):
    def capture(view, session, obs):
        if calls is not None:
            calls.append(view)
        w, h, pw, ph = SCREEN
        return Image.new("RGB", (w, h), (255, 255, 255)), Geometry(w, h, pw, ph), (
            "the whole screen" if view == "screen" else "the Counter window")
    return capture


class P:  # what prefs.json holds (wingman.prefs.Prefs has these fields)
    def __init__(self, model="anthropic", when="auto", view="screen", enabled=True):
        self.advisor_model, self.advisor_when, self.advisor_view, self.advisor_enabled = model, when, view, enabled


def counter_app():
    app = FakeApp(name="Counter")
    count = {"n": 0}

    def bump(a, action):
        count["n"] += 1
        a.elements[1].label = f"Count {count['n']}"

    app.add("AXButton", "Add", x=100, y=100, handler=bump)
    app.add("AXStaticText", "Count 0", x=100, y=140)
    app.add("AXButton", "Nothing", x=100, y=180)
    return app, count


def circling(n):
    return [[{"check": "the count is not 9 yet", "complete": False}, {"action": "click", "element": 3}]] * n


ADVICE = 'DIAGNOSIS: It keeps pressing "Nothing", which does nothing.\nPLAN:\n1. click "Add"\n2. click at (784, 522)'


def wired(tmp_path, passes, cloud, prefs=None, deliberate=None, asked=None, **settings):
    app, count = counter_app()
    sess, brain, logs = live_session(tmp_path, passes, app, deliberate=deliberate, **settings)
    shots = []
    sess.skills.advisor = adv.Advisor(sess.s, factory=lambda p: cloud, capture=fake_capture(shots),
                                      has_key=lambda p: True, prefs=(lambda: prefs) if prefs is not None else None)
    if asked is not None:
        sess.runner.confirm = lambda d, r: asked.append((d, r)) or asked_answer[0]
    return sess, brain, logs, app, count, shots


asked_answer = [True]


def records(sess):
    path = sess.run_dir / "run.jsonl"
    return [json.loads(l) for l in path.read_text().splitlines()]


# ---------------------------------------------------------------- choosing the advisor


def test_profiles_from_settings_strings():
    s = Settings()
    s.models = {"claude": ModelProfile(name="claude", provider="anthropic", model="claude-opus-5-5",
                                       api_key_env="ANTHROPIC_API_KEY"),
                "qwen4": ModelProfile(name="qwen4", provider="ollama", model="qwen4:35b-a3b-q4_K_M")}
    p = adv.profile_for("anthropic", s)
    assert (p.provider, p.model, p.api_key_env, p.effort, p.fallbacks) == (
        "anthropic", "claude-opus-5-5", "ANTHROPIC_API_KEY", "medium", "default")
    p = adv.profile_for("openrouter:anthropic/claude-opus-5.5", s)
    assert (p.provider, p.model, p.base_url, p.key_provider) == (
        "openrouter", "anthropic/claude-opus-5.5", "https://openrouter.ai/api/v1", "openrouter")
    p = adv.profile_for("ollama-cloud:gpt-oss:120b", s)  # split at the first colon only
    assert (p.provider, p.model, p.base_url, p.api_key_env) == ("ollama-cloud", "gpt-oss:120b", "https://ollama.com",
                                                               "OLLAMA_API_KEY")
    assert adv.profile_for("openai", s).model == adv.DEFAULT_MODELS["openai"]
    assert adv.profile_for("claude", s).model == "claude-opus-5-5"  # a cloud profile from the config
    assert adv.profile_for("qwen4", s) is None  # a local profile is no advisor
    assert adv.profile_for("", s) is None and adv.profile_for("bogus:x", s) is None


def test_the_choice_comes_from_settings_then_the_config_and_needs_a_key(tmp_path, monkeypatch):
    for env in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    s = Settings(home=tmp_path, advisor_model="openai", advisor_view="window")
    keys = set()
    a = adv.Advisor(s, has_key=lambda p: p in keys)
    c = a.choice()  # no prefs.json: the config file decides
    assert c.profile is None and "add a OpenAI key in Settings" in c.why_not and not c.chose_none
    keys.add("openai")
    c = a.choice()
    assert c.profile.model == adv.DEFAULT_MODELS["openai"] and c.view == "window" and c.when == "auto"
    (tmp_path / "prefs.json").write_text(json.dumps({"advisor_model": "anthropic:claude-sonnet-5-5",
                                                     "advisor_when": "ask", "advisor_view": "screen"}))
    keys.add("anthropic")
    c = a.choice()
    assert (c.profile.model, c.when, c.view) == ("claude-sonnet-5-5", "ask", "screen")
    (tmp_path / "prefs.json").write_text(json.dumps({"advisor_model": "anthropic", "advisor_when": "never"}))
    assert a.choice().profile is None and a.choice().chose_none
    (tmp_path / "prefs.json").write_text(json.dumps({"advisor_model": "anthropic", "advisor_enabled": False}))
    assert a.choice().profile is None and a.choice().chose_none
    assert adv.Advisor(Settings(home=tmp_path / "x")).choice().why_not == adv.MISSING


def test_a_key_saved_in_settings_works_for_any_profile(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    p = ModelProfile(name="c", provider="anthropic", model="claude-opus-5-5", api_key_env="ANTHROPIC_API_KEY")
    with pytest.raises(RuntimeError, match="needs an API key: the ANTHROPIC_API_KEY environment variable or a key "
                                           "saved in Settings"):
        p.api_key()
    secrets.set("anthropic", "test-key-A1")
    assert p.api_key() == "test-key-A1"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert p.api_key() == "test-key-A1"  # what was set in Settings is what is used
    secrets.delete("anthropic")
    assert p.api_key() == "from-env"
    openai = ModelProfile(name="o", provider="openai", model="gpt-4.1-mini", api_key_env="OPENAI_API_KEY")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key-env")
    secrets.set("openai", "test-key-saved")
    assert openai.api_key() == "test-key-saved"
    assert ModelProfile(name="l", provider="ollama", model="q").api_key() is None  # a local server needs none


# ---------------------------------------------------------------- no advisor: exactly as before


def test_without_an_advisor_the_local_second_opinion_runs_and_one_quiet_line_says_one_could_help(tmp_path):
    app, _ = counter_app()
    advice = iter(["Click Add, not Nothing.", "Use the Add button nine times."])
    deliberate = FakeModel(lambda system, text: next(advice) if "stuck" in system else '{"lessons": []}')
    sess, brain, logs = live_session(tmp_path, circling(12), app, deliberate=deliberate)
    sess.submit_text("count to nine")
    run_until_idle(sess, limit=100)
    assert len([t for s, t in deliberate.prompts if "stuck" in s]) == 2 and len(brain.calls) == 12
    assert logs.count(f"   ({adv.MISSING})") == 1
    assert not any("advisor" in l and "Asked" in l for l in logs)


def test_never_means_no_call_and_no_suggestion(tmp_path):
    cloud = FakeCloud([ADVICE])
    deliberate = FakeModel(lambda s, t: "Click Add." if "stuck" in s else '{"lessons": []}')
    sess, brain, logs, *_ = wired(tmp_path, circling(12), cloud, prefs=P(when="never"), deliberate=deliberate)
    sess.submit_text("count to nine")
    run_until_idle(sess, limit=100)
    assert cloud.calls == [] and not any("an advisor could help" in l for l in logs)
    assert any("stuck" in s for s, _ in deliberate.prompts)


# ---------------------------------------------------------------- stuck: advice, then it takes over


def test_stuck_the_advisor_is_sent_the_screen_and_the_tries_and_its_plan_reaches_the_brain(tmp_path):
    cloud = FakeCloud([ADVICE])
    sess, brain, logs, app, _, shots = wired(tmp_path, circling(5), cloud, prefs=P(), advisor_takeover_passes=0)
    sess.submit_text("count to nine")
    run_until_idle(sess, limit=100)
    call = cloud.calls[0]
    assert call["system"] == adv.SYSTEM and shots == ["screen"]
    assert "REQUEST: count to nine" in call["text"] and "ITS OWN LAST LOOK AT THE SCREEN: the count is not 9" in call["text"]
    assert "Clicking “Nothing”" in call["text"] and "NOTHING changed" in call["text"]
    assert "THE SCREENSHOT (1568 x 1018 px) shows the whole screen" in call["text"]
    assert '[3] Button text="Nothing"' in call["text"]  # the element list, positions in the screenshot's pixels
    img = Image.open(__import__("io").BytesIO(call["image"]))
    assert img.size == (1568, 1018)
    # the plan, in the brain's next prompt; the point needs a screenshot (this brain has no vision)
    nxt = brain.calls[4]["prompt"]
    assert 'A stronger model looked at the screen. It keeps pressing "Nothing", which does nothing.' in nxt
    assert '1. click "Add" 2. click (a point you need a screenshot for' in nxt
    assert any(l.startswith("   2. click at screen point (") for l in logs)
    # what left the Mac: one plain line, the record without image bytes, and the image beside it
    assert any(l == "🧭 Asked the advisor (Anthropic claude-opus-5-5) for advice: sent a screenshot of the whole screen "
               "and the window's text" for l in logs)
    rec = next(r for r in records(sess) if r.get("event") == "advisor")
    assert rec["purpose"] == "advice" and rec["image"] == "advisor-01-advice.jpg" and rec["image_size"] == [1568, 1018]
    assert "REQUEST: count to nine" in rec["text"] and rec["system"] == adv.SYSTEM
    assert len(json.dumps(rec)) < 20_000  # the image bytes are not in the record
    assert Image.open(sess.run_dir / "advisor-01-advice.jpg").size == (1568, 1018)


def test_still_stuck_after_the_advice_it_drives_then_says_it_could_not_either(tmp_path):
    def cloud_reply(system, text):
        if system == adv.SYSTEM:
            return ADVICE
        return json.dumps({"check": "still not 9", "complete": False}) + "\n" + json.dumps(
            {"action": "click", "element": 3})
    cloud = FakeCloud(cloud_reply)
    deliberate = FakeModel(lambda s, t: '{"lessons": []}', name="deliberate")
    said = []
    sess, brain, logs, *_ = wired(tmp_path, circling(20), cloud, prefs=P(), deliberate=deliberate,
                                  advisor_takeover_passes=6)
    sess.say = said.append
    sess.submit_text("count to nine")
    run_until_idle(sess, limit=200)
    steps = [c for c in cloud.calls if c["system"] != adv.SYSTEM]
    assert 1 <= len(steps) <= 6 and all(c["image"] for c in steps)  # it sees every pass
    assert any("the advisor (Anthropic claude-opus-5-5) takes over for up to 6 passes" in l for l in logs)
    assert not sess.task_active and said and said[0].startswith("The advisor could not do it either. I'm stuck")
    assert not any("stuck" in s for s, _ in deliberate.prompts)  # it replaced the local second opinion
    assert sess.brain is brain  # the local brain is back


def test_with_a_coder_too_a_stepped_task_that_is_stuck_gets_the_advisors_advice_not_a_program(tmp_path):
    cloud = FakeCloud(lambda system, text: ADVICE if system == adv.SYSTEM else "```python\ndef run(w):\n    pass\n```")
    said = []
    sess, brain, logs, *_ = wired(tmp_path, circling(20), cloud, prefs=P(), advisor_takeover_passes=0)
    coder = FakeModel([], name="coder")
    sess.skills.coder = coder
    sess.say = said.append
    sess.submit_text("count to nine")
    run_until_idle(sess, limit=200)
    assert [c["system"] for c in cloud.calls] == [adv.SYSTEM] and coder.prompts == []
    assert not any("routine" in l for l in logs)
    assert said and said[0].startswith("I'm stuck: the count is not 9 yet. I was repeating the same action")
    assert said[0].endswith("Also tried: the advisor's advice.")


def form_app():
    app = FakeApp(name="Form")
    state = {"saved": None}

    def save(a, action):
        state["saved"] = a.elements[0].value
        a.elements[2].label = f"Saved {a.elements[0].value}"

    app.add("AXTextField", "Name", x=100, y=100)
    app.add("AXButton", "Save", x=100, y=140, handler=save)
    app.add("AXStaticText", "Not saved", x=100, y=180)
    app.add("AXButton", "Nothing", x=100, y=220)
    return app, state


def test_the_advisor_driving_can_finish_the_task_and_its_advice_becomes_a_lesson(tmp_path):
    def cloud_reply(system, text):
        if system == adv.SYSTEM:
            return 'DIAGNOSIS: "Nothing" does nothing here.\nPLAN:\n1. type "Ada" into "Name"\n2. click "Save"'
        if system == author.WRITE_SYSTEM:
            return "no program from me"
        if "Saved Ada" in text:
            return json.dumps({"check": "Saved Ada shown", "complete": True})
        return "\n".join(json.dumps(x) for x in [{"check": "filling", "complete": False},
                                                  {"action": "type", "label": "Name", "text": "Ada"},
                                                  {"action": "click", "label": "Save"}])

    def judge(system, text):
        if system == author.VERIFY_SYSTEM:
            return '{"complete": true, "evidence": "Saved Ada"}' if "Saved Ada" in text else \
                '{"complete": false, "missing": "not saved"}'
        return '{"lessons": []}'
    app, state = form_app()
    cloud = FakeCloud(cloud_reply)
    circle = [[{"check": "not saved yet", "complete": False}, {"action": "click", "element": 4}]] * 20
    sess, brain, logs = live_session(tmp_path, circle, app, deliberate=FakeModel(judge))
    sess.skills.advisor = adv.Advisor(sess.s, factory=lambda p: cloud, capture=fake_capture(),
                                      has_key=lambda p: True, prefs=lambda: P())
    sess.submit_text("save the name Ada")
    run_until_idle(sess, limit=200)
    assert state["saved"] == "Ada" and sess.skills.last_score["verified"] and sess.brain is brain
    assert any("takes over" in l for l in logs)
    mine = [l.text for l in sess.skills.memory.lesson_store.all() if l.source == "advisor"]
    assert mine == ['In Form, type "Ada" into "Name"; then click "Save".']
    assert any(l.startswith("📝 learned from the advisor:") for l in logs)


def test_ask_asks_once_per_task_and_no_means_local(tmp_path):
    cloud = FakeCloud([ADVICE])
    deliberate = FakeModel(lambda s, t: "Click Add." if "stuck" in s else '{"lessons": []}')
    asked = []
    asked_answer[0] = False
    try:
        sess, brain, logs, *_ = wired(tmp_path, circling(12), cloud, prefs=P(when="ask"), deliberate=deliberate,
                                      asked=asked)
        sess.submit_text("count to nine")
        run_until_idle(sess, limit=100)
    finally:
        asked_answer[0] = True
    # asked once in the task (stuck: a task being stepped gets advice, never a program), and after "no" never again
    assert len(asked) == 1 and asked[0][0] == "Wingman is stuck. Send the whole screen to Anthropic for advice?"
    assert cloud.calls == [] and any("stuck" in s for s, _ in deliberate.prompts)
    asked.clear()
    sess2, *_ = wired(tmp_path / "b", circling(12), FakeCloud([ADVICE]), prefs=P(when="ask"), asked=asked)
    sess2.submit_text("count to nine")
    run_until_idle(sess2, limit=100)
    assert asked == [("Wingman is stuck. Send the whole screen to Anthropic for advice?", "the advisor is a cloud model")]


def test_the_call_cap_holds_across_advice_and_takeover(tmp_path):
    def cloud_reply(system, text):
        return ADVICE if system == adv.SYSTEM else '{"check": "x", "complete": false}\n{"action": "click", "element": 3}'
    cloud = FakeCloud(cloud_reply)
    sess, *_ = wired(tmp_path, circling(30), cloud, prefs=P(), advisor_max_calls=3, advisor_takeover_passes=6)
    sess.submit_text("count to nine")
    run_until_idle(sess, limit=200)
    assert len(cloud.calls) <= 3 and not sess.task_active


def test_a_failed_advisor_call_falls_back_to_the_local_second_opinion(tmp_path):
    class Broken(FakeCloud):
        def stream(self, *a, **k):
            raise ModelError("advisor: Anthropic rejected the API key (HTTP 401); check or replace it in Settings")
            yield ""
    deliberate = FakeModel(lambda s, t: "Click Add." if "stuck" in s else '{"lessons": []}')
    sess, brain, logs, *_ = wired(tmp_path, circling(12), Broken([]), prefs=P(), deliberate=deliberate)
    sess.submit_text("count to nine")
    run_until_idle(sess, limit=100)
    assert any("the advisor could not help" in l and "rejected the API key" in l and "Settings" in l for l in logs)
    assert any("stuck" in s for s, _ in deliberate.prompts)


# ---------------------------------------------------------------- the screenshot: whole screen, masks, scale


def test_the_whole_screen_comes_from_screen_streams_capture_that_leaves_wingman_out(monkeypatch):
    from wingman.live import screen_stream

    called = []
    monkeypatch.setattr(screen_stream, "grab_main_display",
                        lambda *a, **k: called.append((a, k)) or (Image.new("RGB", (3024, 1964)), 1512.0, 982.0))
    img, geo, what = adv.capture_screen("screen", None, None)
    assert called == [((), {})] and what == "the whole screen" and (geo.points_w, geo.points_h) == (1512.0, 982.0)


def test_the_window_view_captures_only_the_target_window():
    class Sess:
        def _grab_window(self, pid):
            return Image.new("RGB", (1600, 1200)), (200.0, 100.0, 800.0, 600.0)
    from wingman.perception import Observation
    img, geo, what = adv.capture_screen("window", Sess(), Observation("Notes", [], pid=7))
    assert what == "the Notes window" and (geo.origin_x, geo.origin_y, geo.points_w) == (200.0, 100.0, 800.0)


def test_password_fields_are_blacked_out_and_their_values_never_in_the_text():
    me = "me" + "@" + "x.com"  # an email address, built here
    pw = Element(1, "AXTextField", "Password", "••••", 100, 50, 200, 20, secure=True)
    plain = Element(2, "AXTextField", "Email", me, 100, 100, 200, 20)
    assert 'SecureTextField label="Password" value="••••"' in pw.line()
    assert me in plain.line()
    image = Image.new("RGB", (1000, 500), (255, 255, 255))
    geo = Geometry(1000, 500, 500.0, 250.0)
    assert adv.mask_secure(image, [pw, plain], geo) == 1
    assert image.getpixel((300, 120)) == (0, 0, 0) and image.getpixel((300, 220)) == (255, 255, 255)
    a = adv.Advisor(Settings(), capture=lambda v, s, o: (Image.new("RGB", (3024, 1964), (255, 255, 255)),
                                                          Geometry(3024, 1964, 1512.0, 982.0), "the whole screen"))
    from wingman.perception import Observation
    small, geo2, _, masked = a.screenshot("screen", None, Observation("App", [pw]))
    assert masked == 1 and small.size == (1568, 1018) and small.getpixel(tuple(map(int, geo2.to_image(200, 60)))) == (0, 0, 0)


def test_a_point_on_the_advisors_scaled_screenshot_lands_on_the_right_screen_point_and_brain_pixel():
    # the advisor saw the whole 1512 x 982-point screen at 1568 x 1018
    shot = Geometry(1568, 1018, 1512.0, 982.0)
    advice = adv.parse_advice("DIAGNOSIS: The play area is a canvas.\nPLAN:\n1. click at (784, 509)\n"
                              "2. press return", shot)
    assert advice.steps == ["click {P0}", "press return"]
    x, y = advice.points[0]
    assert abs(x - 756.0) < 0.6 and abs(y - 491.0) < 0.6
    # the local brain's screenshot is the window at (300, 200) points, 800 x 600 points, drawn 768 x 576
    mine = Geometry(768, 576, 800.0, 600.0, 300.0, 200.0)
    assert "1. click at x=438, y=279 in your screenshot" in advice.render(mine)
    assert "on your 0-1000 grid" in advice.render(mine, coord_scale=1000)
    assert "at screen point (756, 491)" in advice.step_text(0)
    # a window view: the advisor's point is relative to the window's origin
    win = Geometry(800, 600, 400.0, 300.0, 100.0, 50.0)
    assert adv.parse_advice("PLAN:\n1. click x=400, y=300", win).points == [(300.0, 200.0)]


def test_replies_that_drift_from_the_format_are_still_read():
    a = adv.parse_advice("**Diagnosis:** the dialog is hidden behind the window.\n\n**Plan:**\n- press escape\n"
                         "- click \"OK\"", None)
    assert a.diagnosis == "the dialog is hidden behind the window." and a.steps == ["press escape", 'click "OK"']
    assert adv.parse_advice("The page needs a login first. 1. click \"Sign in\"", None).diagnosis


# ---------------------------------------------------------------- code: the advisor writes the first program


def test_the_advisor_writes_the_first_program_and_the_local_coder_repairs(tmp_path):
    from wingman.live.skill_driver import SkillDriver  # noqa: F401
    good = "```python\ndef run(w):\n    while not w.has_text('Count 3'):\n        w.click(w.find(text='Add')[0])\n" \
           "        w.wait_change(timeout=1)\n    w.done('Count 3')\n```"
    cloud = FakeCloud([good])
    coder = FakeModel([good], name="fast")
    # "as a script": triage says routine, so the program comes first; the one pass confirms it
    sess, brain, logs, app, count, _ = wired(tmp_path, [[{"check": "Count 3", "complete": True}]], cloud, prefs=P(),
                                             triage="routine")
    sess.skills.coder = coder
    sess.submit_text("press Add until the count is 3, as a script")
    run_until_idle(sess, limit=60)
    assert len(cloud.calls) == 1 and cloud.calls[0]["system"] == author.WRITE_SYSTEM and cloud.calls[0]["image"]
    assert "REQUEST:" in cloud.calls[0]["text"] and "SCREEN NOW" in cloud.calls[0]["text"]
    assert coder.prompts == [] and count["n"] == 3
    assert any("to write the program: sent a screenshot of the whole screen and the window's text with the routine "
               "API" in l for l in logs)


# ---------------------------------------------------------------- errors in plain words, keys never shown


def http(*responses):
    q = list(responses)
    return httpx.MockTransport(lambda request: q.pop(0))


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr("wingman.models.RETRY_WAIT", 0.0)


def test_a_rejected_key_names_the_provider_points_to_settings_and_never_shows_the_key(monkeypatch, no_wait):
    key = "sk-" + "ant-" + "api03-" + "SECRET" * 3  # provider-shaped, built here
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    p = adv.profile_for("anthropic", Settings())
    body = json.dumps({"type": "error", "error": {"type": "authentication_error",
                                                  "message": f"invalid x-api-key {key}"}})
    with pytest.raises(ModelError) as e:
        make_client(p, http(httpx.Response(401, text=body))).complete("s", "u")
    assert "Anthropic rejected the API key (HTTP 401); check or replace it in Settings" in str(e.value)
    assert key not in str(e.value) and "[key hidden]" in str(e.value)


def test_rate_limits_credits_and_outages_are_said_plainly_and_retried_once(monkeypatch, no_wait):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-A1")
    p = adv.profile_for("openrouter", Settings())
    seen = []

    def handler(request):
        seen.append(dict(request.headers))
        return httpx.Response(429, json={"error": {"code": 429, "message": "Rate limit exceeded"}})
    with pytest.raises(ModelError, match=r"OpenRouter is limiting requests right now \(HTTP 429"):
        make_client(p, httpx.MockTransport(handler)).complete("s", "u")
    assert len(seen) == 2 and seen[0]["x-openrouter-title"] == "Wingman"
    assert seen[0]["authorization"] == "Bearer test-key-A1"
    with pytest.raises(ModelError, match="out of credits"):
        make_client(p, http(httpx.Response(402, text='{"error": {"message": "Insufficient credits"}}'))).complete("s", "u")
    ok = ('data: {"choices": [{"index": 0, "delta": {"content": "fine"}}]}\n\ndata: [DONE]\n\n')
    r = make_client(p, http(httpx.Response(503, text="busy"),
                            httpx.Response(200, headers={"content-type": "text/event-stream"}, text=ok)))
    assert r.complete("s", "u") == "fine"  # the one retry worked


def test_no_network_says_so(monkeypatch, no_wait):
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key-A1")
    p = adv.profile_for("ollama-cloud", Settings())

    def down(request):
        raise httpx.ConnectError("nodename nor servname provided")
    with pytest.raises(ModelError, match=r"cannot reach ollama.com \(no network, or Ollama Cloud is down\)"):
        make_client(p, httpx.MockTransport(down)).complete("s", "u")


def test_ollama_cloud_sends_the_key_as_a_bearer_token_to_ollamas_own_chat_api(monkeypatch):
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    secrets.set("ollama-cloud", "test-key-O2")
    p = adv.profile_for("ollama-cloud", Settings())
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization"), json.loads(request.content)))
        return httpx.Response(200, headers={"content-type": "application/x-ndjson"},
                              text=json.dumps({"message": {"content": "OK"}, "done": True}) + "\n")
    assert make_client(p, httpx.MockTransport(handler)).complete("s", "u", b"\xff\xd8jpeg") == "OK"
    url, auth, payload = seen[0]
    assert url == "https://ollama.com/api/chat" and auth == "Bearer test-key-O2"
    assert payload["model"] == "kimi-k3.1-pro" and payload["messages"][-1]["images"]


def test_an_added_model_is_the_advisor_with_its_own_provider_key_and_thinking(monkeypatch):
    from wingman import model_list as ml
    from wingman.prefs import Prefs

    secrets.use_backend(secrets.FakeKeychain())
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    try:
        secrets.set("openrouter", "test-key-B2")
        s, prefs = Settings(), Prefs()
        ml.add(s, prefs, "nemotron-vl", ml.entry("openrouter", "nvidia/nemotron-3.5-super-vl:free", True,
                                                 effort="low"))
        p = adv.profile_for("nemotron-vl", s)
        assert (p.provider, p.model, p.effort, p.json_mode) == ("openrouter", "nvidia/nemotron-3.5-super-vl:free",
                                                                "low", False)
        assert p.max_tokens == s.advisor_max_tokens and s.models["nemotron-vl"].max_tokens == 600  # entry unchanged
        seen = []

        def handler(request):
            seen.append((str(request.url), request.headers.get("authorization"), json.loads(request.content)))
            return httpx.Response(200, json={"choices": [{"message": {"content": "DIAGNOSIS: x"},
                                                          "finish_reason": "stop"}]})
        assert make_client(p, httpx.MockTransport(handler)).complete("s", "u", b"\xff\xd8jpeg") == "DIAGNOSIS: x"
        url, auth, payload = seen[0]
        assert url == "https://openrouter.ai/api/v1/chat/completions" and auth == "Bearer test-key-B2"
        assert payload["reasoning_effort"] == "low" and payload["messages"][1]["content"][-1]["type"] == "image_url"
        from wingman.live import spend

        spend.use(spend.Spend())  # that call (no usage back, no prices set) counted past the soft target
        advisor = adv.Advisor(s, prefs=lambda: Prefs(advisor_model="nemotron-vl"))
        assert advisor.choice().profile.model == "nvidia/nemotron-3.5-super-vl:free"
        assert adv.profile_for("openai:gpt-6.3-astra", s).model == "gpt-6.3-astra"  # older choices still load
        ml.add(s, prefs, "text-only", ml.entry("openrouter", "some/text-model", False))
        assert adv.profile_for("text-only", s) is None  # it could not see the screenshot
    finally:
        secrets.use_backend(None)


def test_the_settings_test_button_uses_the_same_call_as_a_role(monkeypatch):
    from wingman import settings_model as sm

    made = []

    class Client:
        def stream(self, system, text, image=None, cancel=None, **kw):
            made.append(image is not None)
            yield "Red"
    monkeypatch.setattr("wingman.models.make_client", lambda p: Client())
    ok, said = sm.test_advisor("anthropic", Settings())
    assert ok and said.startswith("Works, and sees images") and made == [True]
    assert sm.test_advisor("nope:x", Settings()) == (False, "nope:x is not a cloud model that sees images.")

def test_a_refused_key_turns_the_advisor_off_for_the_session_with_one_line(tmp_path, monkeypatch):
    """From run `163031`: the advisor's 401 was retried at every stuck moment. Now the first refusal switches it off
    (one line pointing to Settings) until a different key is saved."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    secrets.set("anthropic", "test-key-wrong")
    calls = []

    def refusing(profile):
        cloud = FakeCloud([])

        def stream(*a, **k):
            calls.append(1)
            raise ModelError("Anthropic rejected the API key (HTTP 401); check or replace it in Settings", 401)
            yield ""
        cloud.stream = stream
        return cloud

    s = Settings(home=tmp_path, advisor_model="anthropic")
    a = adv.Advisor(s, factory=refusing)
    choice = a.choice()
    assert choice.profile is not None
    with pytest.raises(ModelError) as e:
        a.client(choice.profile).complete("s", "t")
    assert str(e.value) == ("The advisor is off for this session: Anthropic did not accept the key (HTTP 401). Check "
                            "it in Settings ▸ API keys.")
    off = a.choice()
    assert off.profile is None and off.chose_none and off.why_not == str(e.value)  # nothing more to suggest
    assert a.choice().profile is None and len(calls) == 1
    secrets.set("anthropic", "test-key-new")  # a new key saved in Settings
    assert a.choice().profile is not None


def test_other_errors_do_not_turn_the_advisor_off(tmp_path):
    def busy(profile):
        cloud = FakeCloud([])

        def stream(*a, **k):
            raise ModelError("Anthropic is limiting requests right now (HTTP 429)", 429)
            yield ""
        cloud.stream = stream
        return cloud

    a = adv.Advisor(Settings(home=tmp_path, advisor_model="anthropic"), factory=busy, has_key=lambda p: True)
    with pytest.raises(ModelError, match="429"):
        a.client(a.choice().profile).complete("s", "t")
    assert a.choice().profile is not None


def test_a_401_from_the_provider_carries_its_status_and_no_key(monkeypatch):
    key = "sk-" + "or-" + "v1-" + "abcdef" * 4  # provider-shaped, built here
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    p = adv.profile_for("openrouter", Settings())
    body = '{"error": {"message": "bad key %s"}}' % key
    client = make_client(p, httpx.MockTransport(lambda r: httpx.Response(401, text=body)))
    with pytest.raises(ModelError) as e:
        client.complete("s", "u")
    assert e.value.status == 401 and key[:15] not in str(e.value)
