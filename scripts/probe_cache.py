"""Does passing the stable part of the prompt separately let a local model reuse it while the screenshot changes?

    uv run python scripts/probe_cache.py --model qwen3-vl-fast --repeats 3

Runs two series through the real model client, each a cold first pass and then `--repeats` passes in which the
screenshot and the volatile text change (as they do every live pass) while the stable text stays the same:
  unsplit: stable + volatile in one prompt string (the old call)
  split:   stable passed as `stable=`, so it goes ahead of the volatile text and the image
Prints seconds to the first text and total seconds per pass. A fixed tiny control prompt is timed before and
after each series; if those differ by more than 30 % something else was using the GPU, so the series is retried.
"""

from __future__ import annotations

import argparse
import random
import time

from PIL import Image, ImageDraw

from wingman.config import load_settings
from wingman.models import make_client
from wingman.perception import to_jpeg

SYSTEM = ("You are Wingman, operating a Mac for the user. Write one JSON object per line, no other text. "
          "Use element ids from the list. ") * 12
CONTROL = "Reply with the single word ok. " + "The quick brown fox jumps over the lazy dog. " * 12


def control(client) -> float:
    """A small prompt, never cached (it starts with a fresh number), so its time tracks how busy the GPU is."""
    return timed(client, "Reply ok.", f"{random.random()} {CONTROL}")[1]


def words(n: int, seed: float) -> str:
    r = random.Random(seed)
    vocab = ["click", "field", "button", "note", "page", "name", "value", "list", "menu", "tab"]
    return " ".join(f"{r.choice(vocab)}{r.randint(0, 999)}" for _ in range(n))


def screenshot(n: int) -> bytes:
    img = Image.new("RGB", (768, 496), (200 + n * 7 % 50, 220, 255 - n * 11 % 60))
    d = ImageDraw.Draw(img)
    for row in range(8):
        d.text((20, 20 + 55 * row), f"pass {n} row {row}: Name [ {n * row} ] Email [      ] Submit", fill="black")
    return to_jpeg(img)


def timed(client, *args, **kwargs) -> tuple[float, float]:
    for _ in client.stream(*args, **kwargs):
        pass
    u = client.last_usage
    return u.first_text_s or u.total_s, u.total_s


def series(client, split: bool, repeats: int) -> list[tuple[float, float]]:
    seed = random.random()
    stable = "WHAT THE USER ASKED:\n- fill in the form\n\nLESSONS:\n" + words(700, seed)  # ~1200 tokens

    def one(n: int) -> tuple[float, float]:
        volatile = f"UI ELEMENTS (pass {n}):\n" + words(300, seed + n + 1)  # ~500 tokens, new every pass
        if split:
            return timed(client, SYSTEM, volatile, screenshot(n), stable=stable)
        return timed(client, SYSTEM, f"{stable}\n\n{volatile}", screenshot(n))

    return [one(n) for n in range(repeats + 1)]  # pass 0 is cold


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="qwen3-vl-fast")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--max-tokens", type=int, default=24)
    args = ap.parse_args()
    settings = load_settings()
    profile = settings.profile(args.model)
    profile.max_tokens, profile.json_mode = args.max_tokens, False
    client = make_client(profile)
    timed(client, "Reply ok.", "warm up")  # loads the model
    print(f"{args.model} ({profile.model})")
    for split in (False, True):
        for attempt in range(3):
            before = control(client)
            runs = series(client, split, args.repeats)
            after = control(client)
            steady = abs(after - before) <= 0.3 * max(before, after)
            if steady or attempt == 2:
                break
            print(f"  control moved {before:.2f}s -> {after:.2f}s; waiting and retrying")
            time.sleep(20)
        name = "split  " if split else "unsplit"
        print(f"  {name} control {before:.2f}s / {after:.2f}s{'' if steady else '  (NOT steady)'}")
        for n, (first, total) in enumerate(runs):
            label = "cold" if n == 0 else f"pass {n}"
            print(f"    {label:<7} first text {first:6.2f}s   total {total:6.2f}s")


if __name__ == "__main__":
    main()
