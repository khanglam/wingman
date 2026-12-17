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
    e = Element(7, "AXTextField", "To:", "someone@example.com", 0, 0, 1, 1)
    assert e.line() == "[7] TextField \"To:\" value='someone@example.com'"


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
    assert m.add_lessons("Safari", ["cmd+l focuses the address bar", "CMD+L focuses the address bar"], True) == 1
    m.add_lessons("Safari", ["clicking the tab strip is unreliable"], False)
    m.add_lessons("Notes", ["new note is cmd+n"], True)
    got = m.lessons_for(["Safari"])
    assert got[0] == "(Safari) cmd+l focuses the address bar"  # successful runs first
    assert all("Notes" not in g for g in got)
    log = m.start_run("goal", "qwen3-vl-fast")
    log.write({"event": "step"})
    assert len(log.path.read_text().splitlines()) == 2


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
    assert body["system"] == "sys" and body["messages"][0]["content"][0]["type"] == "image"


def test_http_errors_become_model_errors():
    _, t = _capture([httpx.Response(500, text="boom")])
    with pytest.raises(ModelError, match="HTTP 500"):
        make_client(ModelProfile(name="g", provider="ollama", model="m"), t).complete("s", "u")
