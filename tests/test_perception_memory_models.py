import base64
import json

import httpx
import pytest
from PIL import Image

from wingman.config import ModelProfile
from wingman.memory import Memory
from wingman.models import ModelError, make_client
from wingman.perception import Element, Geometry, Observation, draw_marks, resize_to_width, to_jpeg


def test_geometry_round_trip_on_retina():
    g = Geometry(image_w=1280, image_h=800, points_w=1728, points_h=1080)
    assert g.to_points(640, 400) == (864, 540)
    assert g.to_image(*g.to_points(100, 50)) == pytest.approx((100, 50))


def test_element_at_prefers_the_smallest_hit():
    big = Element(1, "AXCell", "row", "", 0, 0, 500, 50)
    small = Element(2, "AXButton", "Reply", "", 400, 10, 40, 20)
    text = Element(3, "AXStaticText", "hi", "", 400, 10, 5, 5, interactive=False)
    obs = Observation("Mail", [big, small, text])
    assert obs.element_at(410, 15).id == 2
    assert obs.element_at(10, 10).id == 1
    assert obs.element_at(900, 900) is None


def test_element_line_clips_and_shows_value():
    to = "someone" + "@" + "example.com"
    e = Element(7, "AXTextField", "To:", to, 0, 0, 1, 1)
    assert e.line() == f'[7] TextField label="To:" value="{to}" x=0 y=0'


def test_marks_and_resize_and_jpeg():
    img = Image.new("RGB", (2560, 1600), "white")
    small = resize_to_width(img, 1280)
    assert small.size == (1280, 800)
    g = Geometry(1280, 800, 1280, 800)
    marked = draw_marks(small, [Element(1, "AXButton", "OK", "", 100, 100, 50, 20)], g)
    assert marked.getpixel((100, 100)) != (255, 255, 255)
    assert to_jpeg(marked)[:2] == b"\xff\xd8"


def test_lessons_dedupe_rank_and_filter_by_app(tmp_path):
    m = Memory(tmp_path)
    assert m.lesson_store.add("Safari", ["cmd+l focuses the address bar", "CMD+L focuses the address bar"], True) == 1
    m.lesson_store.add("Safari", ["clicking the tab strip is unreliable"], False)
    m.lesson_store.add("Notes", ["new note is cmd+n"], True)
    got = [l.prompt_line() for l in m.lesson_store.for_prompt("Safari")]
    assert got[0] == "(Safari) cmd+l focuses the address bar"  # successful runs first
    assert all("Notes" not in g for g in got)


def _capture(responses):
    seen = []

    def handler(request: httpx.Request):
        seen.append((str(request.url), dict(request.headers), json.loads(request.content)))
        return responses.pop(0)

    return seen, httpx.MockTransport(handler)


def test_ollama_payload_has_image_context_and_json_format():
    seen, t = _capture([httpx.Response(200, json={"message": {"content": '{"action":"wait"}'}})])
    c = make_client(ModelProfile(name="g", provider="ollama", model="gemma3:12b", think=False), t)
    assert c.complete("sys", "hello", b"JPEG") == '{"action":"wait"}'
    url, _, body = seen[0]
    assert url == "http://localhost:11434/api/chat"
    assert body["format"] == "json" and body["think"] is False and body["options"]["num_ctx"] == 16384
    assert body["messages"][1]["images"] == [base64.b64encode(b"JPEG").decode()]


def test_text_only_profile_never_sends_the_image():
    seen, t = _capture([httpx.Response(200, json={"message": {"content": "{}"}})])
    make_client(ModelProfile(name="q", provider="ollama", model="qwen3:8b", vision=False), t).complete("s", "u", b"J")
    assert "images" not in seen[0][2]["messages"][1]


def test_openai_compat_retries_without_response_format(monkeypatch):
    monkeypatch.setenv("K", "secret")
    seen, t = _capture([
        httpx.Response(400, text="response_format not supported"),
        httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}),
    ])
    p = ModelProfile(name="lm", provider="openai", model="m", base_url="http://x/v1", api_key_env="K")
    assert make_client(p, t).complete("s", "u", b"J") == "ok"
    assert "response_format" in seen[0][2] and "response_format" not in seen[1][2]
    assert seen[0][1]["authorization"] == "Bearer secret"
    assert seen[0][2]["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_anthropic_payload(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    seen, t = _capture([httpx.Response(200, json={"content": [{"type": "text", "text": "{}"}]})])
    p = ModelProfile(name="c", provider="anthropic", model="claude-sonnet-5-5", api_key_env="ANTHROPIC_API_KEY")
    assert make_client(p, t).complete("sys", "u", b"J") == "{}"
    url, headers, body = seen[0]
    assert url == "https://api.anthropic.com/v1/messages" and headers["x-api-key"] == "k"
    assert body["system"] == [{"type": "text", "text": "sys", "cache_control": {"type": "ephemeral"}}]
    assert body["messages"][0]["content"][0]["type"] == "image"


def test_http_errors_become_model_errors():
    _, t = _capture([httpx.Response(500, text="boom")])
    with pytest.raises(ModelError, match="HTTP 500"):
        make_client(ModelProfile(name="g", provider="ollama", model="m"), t).complete("s", "u")


def bench_form(filled: bool) -> list[Element]:
    """The bench contact form's fields as Chrome's Accessibility tree shows them, empty or filled in."""
    v = (lambda text: text) if filled else (lambda text: "")
    return [
        Element(1, "AXTextField", "Full name", v("Ada Park"), 0, 0, 200, 20),
        Element(2, "AXTextField", "Email", v("ada.park" + "@" + "example.com"), 0, 30, 200, 20),
        Element(3, "AXPopUpButton", "Plan", "Premium" if filled else "Basic", 0, 60, 200, 20),
        Element(4, "AXCheckBox", "Newsletter", "1" if filled else "0", 0, 90, 20, 20),
        Element(5, "AXTextArea", "Message", v("Please call me back."), 0, 120, 200, 60),
        Element(6, "AXButton", "Submit", "", 0, 200, 80, 24, enabled=filled),
    ]


def test_an_empty_and_a_filled_form_render_differently_for_every_field():
    empty = [e.line() for e in bench_form(False)]
    filled = [e.line() for e in bench_form(True)]
    assert all(a != b for a, b in zip(empty, filled))
    assert empty == ['[1] TextField label="Full name" value="" x=100 y=10',
                     '[2] TextField label="Email" value="" x=100 y=40',
                     '[3] PopUpButton label="Plan" value="Basic" x=100 y=70',
                     '[4] CheckBox label="Newsletter" unchecked x=10 y=100',
                     '[5] TextArea label="Message" value="" x=100 y=150',
                     '[6] Button text="Submit" disabled x=40 y=212']
    assert filled[3] == '[4] CheckBox label="Newsletter" checked x=10 y=100'
    assert filled[4] == '[5] TextArea label="Message" value="Please call me back." x=100 y=150'


def test_the_world_shows_the_same_literal_lines():
    from wingman.runner import ActionRunner
    from wingman.world import World

    class Form:
        def observe(self, vision, pid=None):
            return Observation("Chrome", bench_form(False), pid=1)

    w = World(Form(), ActionRunner(None, lambda d, r: True, "risky", log=lambda *_: None), pid=1)
    assert w.describe().splitlines() == [e.line() for e in bench_form(False)]


class _FakeRunningApp:
    def __init__(self, name, policy=0):
        self.name, self.policy = name, policy

    def localizedName(self):
        return self.name

    def isTerminated(self):
        return False

    def activationPolicy(self):
        return self.policy


def test_an_app_launched_during_a_task_is_found_without_the_main_run_loop(monkeypatch):
    """NSWorkspace's running-apps list only updates on the main thread's run loop, which `wingman run` and the
    benchmark block: "open app Calculator → ok" and the target stayed on Chrome (UAT round 1). The lookup asks the
    kernel for the processes and LaunchServices for each one instead, so a launch shows up from any thread."""
    import threading

    from wingman import perception

    launched = {"now": False}
    records = {900001: _FakeRunningApp("Wingman Test Calculator"), 900002: _FakeRunningApp("helper", policy=2)}
    polls = []

    def pids():
        polls.append(1)
        if len(polls) >= 2:
            launched["now"] = True  # it finishes launching between two polls
        return [900002] + ([900001] if launched["now"] else [])

    monkeypatch.setattr(perception, "_all_pids", pids)
    monkeypatch.setattr(perception, "_app_for_pid", records.get)
    found = {}
    worker = threading.Thread(target=lambda: found.update(pid=perception.pid_for_app("wingman test calculator.app")))
    worker.start()
    worker.join(5)
    assert found["pid"] == 900001 and len(polls) >= 2
    assert perception.running_apps() == [("Wingman Test Calculator", 900001)]  # the background-only helper is not


def test_the_process_list_comes_from_the_kernel():
    import os

    from wingman import perception

    pids = perception._all_pids()
    assert os.getpid() in pids and pids == sorted(pids)


class _FakeApp(_FakeRunningApp):
    def __init__(self, name, active=False, bundle=""):
        super().__init__(name)
        self.active, self.bundle = active, bundle

    def isActive(self):
        return self.active

    def bundleIdentifier(self):
        return self.bundle


def test_the_app_in_front_and_a_browsers_processes_come_from_the_kernel_listing_from_any_thread(monkeypatch,
                                                                                         real_browser_code):
    """NSWorkspace's frontmostApplication and runningApplicationsWithBundleIdentifier_ are updated by notifications
    on the main thread's run loop, which `wingman run` blocks; the executor restores focus to what frontmost_app
    says, and open_url sends pages to the processes handlers() lists. Both read the same fresh listing as
    running_apps."""
    import sys
    import threading
    import types

    from wingman import perception
    from wingman.browsers import MacBrowsers

    records = {900001: _FakeApp("Wingman Test Browser", bundle="test.wingman.browser"),
               900003: _FakeApp("Wingman Test Editor", active=True, bundle="test.wingman.editor"),
               900004: _FakeApp("Wingman Test Browser", bundle="test.wingman.browser")}
    monkeypatch.setattr(perception, "_all_pids", lambda: sorted(records))
    monkeypatch.setattr(perception, "_app_for_pid", records.get)

    class URL:
        @staticmethod
        def URLWithString_(s):
            return s

    class Workspace:
        @staticmethod
        def sharedWorkspace():
            return Workspace

        @staticmethod
        def URLForApplicationToOpenURL_(url):
            return "/Applications/Wingman Test Browser.app"

    class Bundle:
        @staticmethod
        def bundleWithURL_(path):
            return types.SimpleNamespace(bundleIdentifier=lambda: "test.wingman.browser")

    fake = types.SimpleNamespace(NSURL=URL, NSWorkspace=Workspace, NSBundle=Bundle)
    monkeypatch.setitem(sys.modules, "AppKit", fake)
    got = {}
    worker = threading.Thread(target=lambda: got.update(front=perception.frontmost_app(),
                                                        handlers=MacBrowsers().handlers("https://example.com")))
    worker.start()
    worker.join(5)
    assert got == {"front": ("Wingman Test Editor", 900003), "handlers": [900001, 900004]}
    records[900003].active = False
    assert perception.frontmost_app() == ("", None)
