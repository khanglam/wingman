"""Synthetic Human-Benchmark-like frames (PIL). No real screen is captured."""
import io
import random
from PIL import Image, ImageDraw, ImageFont, ImageFilter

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


def _font(size):
    for p in ["/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/SFNS.ttf",
              "/Library/Fonts/Arial.ttf"]:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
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


if __name__ == "__main__":
    import os, sys
    out = sys.argv[1] if len(sys.argv) > 1 else "frames_out"
    os.makedirs(out, exist_ok=True)
    for s in ["blue", "red", "green", "toosoon", "result"]:
        make_frame(s).save(f"{out}/{s}.png")
        for v in [512, 256, "crop128", "crop64"]:
            view(make_frame(s), v).save(f"{out}/{s}_{v}.png")
    make_frame("green", occlude=True).save(f"{out}/green_occluded.png")
    print("ok")


_NOISE_RNG = __import__("numpy").random.default_rng()  # unseeded: frames never repeat across runs (Ollama caches identical images)


def uniq(img):
    """Make a frame byte-unique (±1 level noise on ~2% of pixels) without changing what it shows.
    Defeats image/KV caches keyed on identical pixels, so every decision pays the full cost as a
    fresh real screenshot would."""
    import numpy as np
    a = np.asarray(img).astype(np.int16)
    m = _NOISE_RNG.random(a.shape[:2]) < 0.02
    a[m] += _NOISE_RNG.integers(-1, 2, size=(int(m.sum()), 3))
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
