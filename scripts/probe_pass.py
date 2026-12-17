"""Time one live pass on a saved screen, per variant, with a real model: where do the seconds of a pass go?

    uv run python scripts/probe_pass.py capture --out /tmp/form-fixture      # the frontmost app, now
    uv run python scripts/probe_pass.py run /tmp/form-fixture --model qwen4 --request "fill in the form" --repeats 2

`capture` saves the app's element list (elements.json) and a screenshot of its window (screenshot.png). `run`
builds the prompt exactly as live mode does (system prompt, context, element lines) and streams one pass per
variant: text only, and with the screenshot. Each variant runs `--repeats` times in a row, so the first shows the
uncached cost and the rest the cached one. Prints, per run: seconds to the first complete line, total seconds,
prompt characters and the reply.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from pathlib import Path

from PIL import Image

from wingman.live.protocol import LiveContext, lines, live_system_prompt, reactive_profile, step_elements
from wingman.perception import Element, Geometry, Observation, draw_marks, resize_to_width


def save_fixture(out: Path, app: str, elements: list[Element], image: Image.Image | None,
                 window: tuple[float, float, float, float] | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    data = {"app": app, "window": window,
            "elements": [{k: getattr(e, k) for k in ("id", "role", "label", "value", "x", "y", "w", "h", "interactive",
                                                      "enabled")} for e in elements]}
    (out / "elements.json").write_text(json.dumps(data, indent=1))
    if image is not None:
        image.save(out / "screenshot.png")


def load_fixture(folder: Path) -> tuple[str, list[Element], Image.Image | None, tuple | None]:
    data = json.loads((folder / "elements.json").read_text())
    elements = [Element(**e) for e in data["elements"]]
    shot = folder / "screenshot.png"
    return data["app"], elements, Image.open(shot).convert("RGB") if shot.exists() else None, data.get("window")


def build_pass(app: str, elements: list[Element], image: Image.Image | None, window, request: str, width: int,
               with_image: bool, profile, max_batch: int = 3, max_elements: int = 150):
    """(system, prompt, image) for one pass, as the live session builds them (see build_context)."""
    system, ctx, marked = build_context(app, elements, image, window, request, width, with_image, profile, max_batch)
    return system, ctx.render(), marked


def build_context(app: str, elements: list[Element], image, window, request: str, width: int, with_image: bool,
                  profile, max_batch: int = 3, content: int | None = None):
    geo, marked = None, None
    if with_image and image is not None:
        img = resize_to_width(image, width)
        wx, wy, ww, wh = window or (0, 0, image.width, image.height)
        geo = Geometry(img.width, img.height, ww, wh, wx, wy)
        marked = draw_marks(img, elements, geo)
    obs = Observation(app, elements, geo, content=content)
    ctx = LiveContext(requests=[], new_speech_text=request, app=app, elements=step_elements(obs, marked is not None),
                      screen_size=(geo.image_w, geo.image_h) if geo else None)
    system = live_system_prompt(profile.vision, False, profile.coord_scale, max_batch)
    return system, ctx, marked


def breakdown(system: str, ctx: LiveContext, reported: int | None = None) -> str:
    """One line: the estimated tokens per part, and what the provider reported."""
    t = ctx.token_estimate(system)
    told = f"; reported input {reported}" if reported is not None else ""
    return (f"tokens (est.): system {t['system']}, request/lessons/skills {t['stable']}, elements {t['elements']}, "
            f"recent {t['recent']}, total {t['total']}{told}")


def time_pass(brain, system: str, prompt: str, image) -> tuple[float | None, float, list[str]]:
    cancel = threading.Event()
    started = time.monotonic()
    first, out = None, []
    for line in lines(brain.stream(system, prompt, image, None, cancel)):
        if first is None:
            first = time.monotonic() - started
        out.append(line)
    return first, time.monotonic() - started, out


def capture(out: Path) -> None:
    from wingman.live.screen_stream import grab_app_window
    from wingman.perception import MacObserver, frontmost_app

    app, pid = frontmost_app()
    obs = MacObserver().observe(vision=False, pid=pid)
    shot = grab_app_window(pid) if pid else None
    image, window = (shot[0], shot[1]) if shot else (None, None)
    save_fixture(out, obs.app or app, obs.elements, image, window)
    print(f"saved {len(obs.elements)} elements of {obs.app or app} and {'a' if image else 'no'} screenshot to {out}")


def run(folder: Path, model: str | None, request: str, repeats: int) -> None:
    from wingman.config import load_settings
    from wingman.live.brains import make_brain

    s = load_settings()
    profile = reactive_profile(s.profile(model or s.live_model), s.live_max_tokens)
    brain = make_brain(profile)
    if hasattr(brain, "load"):
        brain.load()
    app, elements, image, window = load_fixture(folder)
    variants = [("text only", False)] + ([("with screenshot", True)] if image is not None and profile.vision else [])
    print(f"model {profile.name} ({profile.model}), max_tokens {profile.max_tokens}, {len(elements)} elements")
    for name, with_image in variants:
        system, ctx, img = build_context(app, elements, image, window, request, s.live_screenshot_width,
                                         with_image, profile, s.live_max_batch)
        prompt = ctx.render()
        for i in range(repeats):
            first, total, reply = time_pass(brain, system, prompt, img)
            first_s = f"{first:.2f}s" if first is not None else "-"
            usage = getattr(getattr(brain, "client", None), "last_usage", None)
            print(f"{name:<16} run {i + 1}: first line {first_s}, total {total:.2f}s")
            print(f"    {breakdown(system, ctx, getattr(usage, 'input_tokens', None))}")
            for line in reply:
                print(f"    {line}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture", help="save the frontmost app's element list and window screenshot")
    c.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("run", help="time passes on a saved fixture")
    r.add_argument("fixture", type=Path)
    r.add_argument("--model")
    r.add_argument("--request", default="Fill in the form and press Submit.")
    r.add_argument("--repeats", type=int, default=2)
    args = ap.parse_args()
    if args.cmd == "capture":
        capture(args.out)
    else:
        run(args.fixture, args.model, args.request, args.repeats)


if __name__ == "__main__":
    main()
