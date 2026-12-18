"""Synthetic frames, so results are comparable across machines. No real screen is captured.

Two generators, kept exactly as measured on 2026-12-17 (eval/evidence/2026-12-17/react/frames.py and
hosted/benchlib.py):

- `make_frame` / `view` / `uniq` / `jpeg`: a 1280x800 Human-Benchmark-like reaction page (local reaction test).
- `hosted_frame`: a 512x512 mock browser frame with a red/green/blue/"too soon" box (hosted reaction test);
  size 128 is a crop of the box region resized to 128x102.

Fonts come from /System/Library; another macOS release may render text a pixel differently. `fingerprint()` hashes
the clean frames so two machines can tell whether they saw the same pixels (it is written into every result).
"""

from __future__ import annotations

import io
import random

from PIL import Image, ImageDraw, ImageFont

from .common import sha

# ------------------------------------------------------------------------- the local reaction page (react/frames.py)
W, H = 1280, 800
COLORS = {
    "blue": (43, 135, 209),
    "red": (206, 38, 54),
    "green": (75, 219, 106),
}
TEXT = {
    "blue": ("Reaction Time Test", "When the red box turns green, click as quickly as you can."),
    "red": ("Wait for green", "..."),
    "green": ("Click!", ""),
    "toosoon": ("Too soon!", "Click to keep going"),
    "result": ("287 ms", "Click to keep going"),
}
FONT_PATHS = ["/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/SFNS.ttf", "/Library/Fonts/Arial.ttf"]


def _font(size):
    for p in FONT_PATHS:
        try:
            return ImageFont.truetype(p, size)
        except Exception:  # noqa: BLE001
            pass
    return ImageFont.load_default()


F_BIG, F_MED, F_SM = _font(72), _font(26), _font(16)
BOX = (0, 150, W, 650)  # the big coloured test panel (full width like the real site)


def make_frame(state, color_jitter=0, box_shift=(0, 0), occlude=False, seed=None):
    """state in blue|red|green|toosoon|result."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (W, H), (245, 245, 245))
    d = ImageDraw.Draw(img)
    # browser chrome
    d.rectangle([0, 0, W, 40], fill=(222, 225, 230))
    for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse([12 + i * 22, 13, 26 + i * 22, 27], fill=c)
    d.rounded_rectangle([90, 8, 300, 32], 6, fill=(250, 250, 250))
    d.text((100, 12), "Reaction Time Test", fill=(40, 40, 40), font=F_SM)
    d.rectangle([0, 40, W, 80], fill=(250, 250, 250))
    d.rounded_rectangle([120, 47, 900, 73], 12, fill=(235, 236, 240))
    d.text((140, 52), "https://humanbenchmark.com/tests/reactiontime", fill=(60, 60, 60), font=F_SM)
    # site nav bar
    d.rectangle([0, 80, W, 140], fill=(255, 255, 255))
    d.text((30, 98), "HUMAN BENCHMARK", fill=(30, 30, 30), font=F_MED)
    d.text((900, 104), "DASHBOARD   SIGN UP   LOGIN", fill=(90, 90, 90), font=F_SM)
    # test panel
    key = "blue" if state in ("blue", "toosoon", "result") else state
    col = COLORS[key]
    if color_jitter:
        col = tuple(max(0, min(255, c + rnd.randint(-color_jitter, color_jitter))) for c in col)
    x0, y0, x1, y1 = BOX
    dx, dy = box_shift
    d.rectangle([x0 + dx, y0 + dy, x1 + dx, y1 + dy], fill=col)
    t1, t2 = TEXT[state]
    cx, cy = (x0 + x1) // 2 + dx, (y0 + y1) // 2 + dy
    d.text((cx, cy - 30), t1, fill=(255, 255, 255), font=F_BIG, anchor="mm")
    if t2:
        d.text((cx, cy + 50), t2, fill=(255, 255, 255), font=F_MED, anchor="mm")
    # below-the-fold distractor content
    d.rectangle([0, 650, W, H], fill=(232, 232, 232))
    d.text((60, 680), "Statistics", fill=(30, 30, 30), font=F_MED)
    d.text((60, 720), "The average (median) reaction time is 273 milliseconds.", fill=(70, 70, 70), font=F_SM)
    d.rectangle([800, 670, 1220, 780], fill=(255, 255, 255))
    d.text((820, 690), "About the test", fill=(30, 30, 30), font=F_MED)
    if occlude:  # a popup covering ~40% of the box
        d.rounded_rectangle([340, 220, 940, 560], 10, fill=(255, 255, 255), outline=(120, 120, 120), width=2)
        d.text((640, 300), "Cookie settings", fill=(30, 30, 30), font=F_MED, anchor="mm")
        d.text((640, 360), "We use cookies to improve your experience.", fill=(80, 80, 80), font=F_SM, anchor="mm")
        d.rounded_rectangle([540, 450, 740, 500], 8, fill=(43, 135, 209))
        d.text((640, 475), "Accept", fill=(255, 255, 255), font=F_SM, anchor="mm")
    return img


def jpeg(img, q=30):
    b = io.BytesIO()
    img.save(b, "JPEG", quality=q)
    b.seek(0)
    return Image.open(b).convert("RGB")


def view(img, size):
    """size: 'full' | 512 | 256 | 'crop128' | 'crop64' (crop around box centre then resize)."""
    if size == "full":
        return img
    if isinstance(size, int):
        r = size / max(img.size)
        return img.resize((round(img.width * r), round(img.height * r)), Image.BILINEAR)
    if size.startswith("crop"):
        n = int(size[4:])
        cx, cy = W // 2, (BOX[1] + BOX[3]) // 2
        half = 200  # crop a 400x400 region around the box centre, downscale to n
        return img.crop((cx - half, cy - half, cx + half, cy + half)).resize((n, n), Image.BILINEAR)
    raise ValueError(size)


def size_arg(s: str):
    return int(s) if str(s).isdigit() else s


_NOISE_RNG = None


def uniq(img):
    """Make a frame byte-unique (±1 level noise on ~2% of pixels) without changing what it shows.
    Defeats image/KV caches keyed on identical pixels (Ollama caches byte-identical images), so every decision pays
    the full cost as a fresh real screenshot would. Unseeded: frames never repeat across runs."""
    import numpy as np

    global _NOISE_RNG
    if _NOISE_RNG is None:
        _NOISE_RNG = np.random.default_rng()
    a = np.asarray(img).astype(np.int16)
    m = _NOISE_RNG.random(a.shape[:2]) < 0.02
    a[m] += _NOISE_RNG.integers(-1, 2, size=(int(m.sum()), 3))
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


# ------------------------------------------------------------------------- the hosted reaction frame (benchlib.py)
HOSTED_STATES = ("red", "green", "blue", "toosoon")
HOSTED_BOX = (56, 120, 456, 440)  # box area within a 512x512 frame


def _hfont(sz):
    for p in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            return ImageFont.truetype(p, sz)
        except Exception:  # noqa: BLE001
            pass
    return ImageFont.load_default()


def hosted_frame(state, size) -> bytes:
    """Mock browser frame as PNG bytes. size in {512, 256, 128}; 128 = crop of the box region resized to 128x102."""
    Wd = 512
    im = Image.new("RGB", (Wd, Wd), (245, 245, 245))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, Wd, 64), fill=(222, 225, 230))  # browser chrome
    for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse((12 + i * 22, 10, 26 + i * 22, 24), fill=c)
    d.rounded_rectangle((90, 6, 420, 28), 8, fill=(255, 255, 255))
    d.text((100, 9), "reaction-test.example/play", fill=(90, 90, 90), font=_hfont(14))
    d.rectangle((0, 34, Wd, 64), fill=(250, 250, 250))
    d.text((12, 42), "Reaction Time Test", fill=(40, 40, 40), font=_hfont(16))
    col, txt = {"red": ((206, 38, 54), "Wait for green"), "green": ((75, 219, 106), "Click!"),
                "blue": ((43, 135, 209), "Click to start"), "toosoon": ((43, 135, 209), "Too soon!")}[state]
    d.rectangle(HOSTED_BOX, fill=col)
    f = _hfont(40)
    tw = d.textlength(txt, font=f)
    d.text(((HOSTED_BOX[0] + HOSTED_BOX[2] - tw) / 2, 255), txt, fill=(255, 255, 255), font=f)
    if state == "toosoon":
        d.text((150, 320), "Click to try again", fill=(255, 255, 255), font=_hfont(24))
    d.text((12, 470), "Click as soon as the red box turns green.", fill=(70, 70, 70), font=_hfont(16))
    if size == 128:
        im = im.crop(HOSTED_BOX).resize((128, 102), Image.LANCZOS)
    elif size != 512:
        im = im.resize((size, size), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return b.getvalue()


_hcache: dict = {}


def hosted_png(state, size) -> bytes:
    k = (state, size)
    if k not in _hcache:
        _hcache[k] = hosted_frame(state, size)
    return _hcache[k]


def png(img) -> bytes:
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def fingerprint() -> dict:
    """Hashes of the clean frames (no noise): equal hashes = the same pixels on two machines."""
    out = {f"react/{s}/256": sha(view(make_frame(s), 256).tobytes()) for s in ("red", "green", "blue")}
    out.update({f"hosted/{s}/{z}": sha(hosted_png(s, z)) for s in ("red", "green") for z in (128, 256)})
    return out


def write_samples(out) -> list[str]:
    import os

    os.makedirs(out, exist_ok=True)
    names = []
    for s in ["blue", "red", "green", "toosoon", "result"]:
        make_frame(s).save(f"{out}/react_{s}.png")
        names.append(f"react_{s}.png")
        for v in [512, 256, "crop128", "crop64"]:
            view(make_frame(s), v).save(f"{out}/react_{s}_{v}.png")
            names.append(f"react_{s}_{v}.png")
    make_frame("green", occlude=True).save(f"{out}/react_green_occluded.png")
    for s in HOSTED_STATES:
        for z in (512, 256, 128):
            with open(f"{out}/hosted_{s}_{z}.png", "wb") as f:
                f.write(hosted_png(s, z))
            names.append(f"hosted_{s}_{z}.png")
    return names
