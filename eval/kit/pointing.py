"""Offline pointing evaluation for a vision "fast brain".

Synthetic frames of a 1440x900 pt window with known ground truth. No input is posted; nothing on the
desktop is touched. Each trial's scene comes from a fixed seed (task, index), so every method and
frame size sees the same scenes (paired comparison).

Tasks
  aim    one red circle, 12-120 pt, on a plain or a busy background (noise, clutter, similar-colour decoys)
  chimp  5-9 numbered tiles; "where is tile k"
  seq    sequence memory: L frames each flashing one tile of a 3x3 board, then the question frame
  vis    visual memory: one frame with N lit tiles of a 4x4 board, then the question frame

Methods (pointing)
  raw     coordinates in the frame (pixels, or normalised 0-1000 with raw1000)
  grid    harness draws a numbered CxR grid (labels only); model answers a cell number
  gridk   grid + keypad digit 1-9 for where inside the cell (one call)
  c2f     coarse-to-fine: grid cell on the full frame, then raw pixels on a zoomed crop of that cell
  marks   oracle: harness numbers every ground-truth object (stands in for Accessibility elements)
  cvmarks harness finds candidate blobs from pixels (`detect`, no ground truth) and numbers them; model answers a
          label; click = blob centroid. Suffixes: L letters, B bigger labels, X boxed outline, I label inside the
          box's top-left corner when the object is big enough (implies X). Recommended: cvmarksXI.
  grid/gridk/c2f take a label style: grid-ax-16x10 (column letters + row numbers in a margin), grid-center-8x5,
          or plain grid16x10 (number in each cell's top-left corner; systematically read one row off).
Memory tasks take raw | marks | marksI | marksA (A = the same labels on every frame, not only the answer frame).

Ported from eval/evidence/2026-12-17/pointing/pointeval.py: scenes, rendering, methods, prompts and scoring are
unchanged; the model is a parameter (any provider, including local MLX grounding models and local Ollama), the spend
cap is per run, and each run writes one dated result file instead of raw/*.jsonl.

Usage (python -m eval.kit pointing ...)
  frames OUT_DIR                                        # write sample frames
  run aim raw 1024 --provider openai --model gpt-4.1-mini --n 40 [--max-spend 0.25]
  report eval/results/<date>/pointing-*.json            # the evidence's two tables, from result files
"""
import base64, io, json, math, os, random, re, sys, threading, time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFont

WIN_W, WIN_H, BAR = 1440, 900, 52  # window in points; title bar height
BASE = 2  # base render: 2 px per pt (Retina-like), all views are cut from this
RED, ORANGE = (222, 34, 34), (250, 140, 20)
BLUE_BG = (43, 135, 209)
_lock = threading.Lock()


# ---------------------------------------------------------------- fonts
_fonts = {}


def font(px):
    px = max(6, int(px))
    if px not in _fonts:
        for p in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"):
            try:
                _fonts[px] = ImageFont.truetype(p, px)
                break
            except OSError:
                pass
        else:
            _fonts[px] = ImageFont.load_default()
    return _fonts[px]


# ---------------------------------------------------------------- scenes (all geometry in window points)
def _free(rng, objs, size, margin=8, tries=400):
    for _ in range(tries):
        x = rng.uniform(size / 2 + 6, WIN_W - size / 2 - 6)
        y = rng.uniform(BAR + size / 2 + 6, WIN_H - size / 2 - 6)
        if all(math.hypot(x - o["x"], y - o["y"]) > (size + o["d"]) / 2 + margin for o in objs):
            return x, y
    return None


def gen_aim(i):
    rng = random.Random(f"aim-{i}")
    busy = i % 2 == 1
    d = math.exp(rng.uniform(math.log(12), math.log(120)))
    objs = [{"kind": "circle", "color": RED, "d": d, "x": 0, "y": 0, "target": True}]
    objs[0]["x"], objs[0]["y"] = _free(rng, [], d)
    if busy:
        decoys = [("square", RED), ("circle", ORANGE), ("triangle", RED), ("ring", RED)]
        for _ in range(rng.randint(3, 6)):
            k, c = rng.choice(decoys)
            s = math.exp(rng.uniform(math.log(12), math.log(120)))
            p = _free(rng, objs, s)
            if p:
                objs.append({"kind": k, "color": c, "d": s, "x": p[0], "y": p[1]})
        palette = [(60, 120, 200), (40, 170, 90), (150, 80, 190), (230, 200, 40), (90, 90, 90), (30, 170, 180)]
        for _ in range(rng.randint(14, 26)):
            s = math.exp(rng.uniform(math.log(12), math.log(140)))
            p = _free(rng, objs, s)
            if p:
                objs.append({"kind": rng.choice(["circle", "square", "triangle"]), "color": rng.choice(palette),
                             "d": s, "x": p[0], "y": p[1]})
    return {"task": "aim", "i": i, "busy": busy, "title": "Aim Trainer", "objs": objs, "seed": f"aim-{i}",
            "ask": "the filled red circle"}


def gen_chimp(i):
    rng = random.Random(f"chimp-{i}")
    n = rng.randint(5, 9)
    t = rng.uniform(40, 100)
    objs = []
    for k in range(1, n + 1):
        p = _free(rng, objs, t * 1.42, margin=12)
        objs.append({"kind": "tile", "d": t, "x": p[0], "y": p[1], "num": k})
    k = rng.randint(1, n)
    for o in objs:
        o["target"] = o["num"] == k
    return {"task": "chimp", "i": i, "title": "Chimp Test", "bg": BLUE_BG, "objs": objs, "k": k,
            "seed": f"chimp-{i}", "ask": f"the tile showing the number {k}"}


def _board(cols, rows, tile, gap):
    bw, bh = cols * tile + (cols - 1) * gap, rows * tile + (rows - 1) * gap
    x0, y0 = (WIN_W - bw) / 2 + tile / 2, BAR + (WIN_H - BAR - bh) / 2 + tile / 2
    return [{"kind": "board", "d": tile, "x": x0 + c * (tile + gap), "y": y0 + r * (tile + gap), "idx": r * cols + c}
            for r in range(rows) for c in range(cols)]


def gen_seq(i):
    rng = random.Random(f"seq-{i}")
    L = 3 + i % 4  # 3..6
    tiles = _board(3, 3, 150, 18)
    order = [rng.randrange(9) for _ in range(L)]
    for a in range(1, L):  # no immediate repeats, as in the human game
        while order[a] == order[a - 1]:
            order[a] = rng.randrange(9)
    return {"task": "seq", "i": i, "title": "Sequence Memory", "bg": BLUE_BG, "objs": tiles, "answer": order,
            "seed": f"seq-{i}"}


def gen_vis(i):
    rng = random.Random(f"vis-{i}")
    n = 3 + i % 4  # 3..6 lit tiles
    tiles = _board(4, 4, 120, 14)
    lit = sorted(rng.sample(range(16), n))
    return {"task": "vis", "i": i, "title": "Visual Memory", "bg": BLUE_BG, "objs": tiles, "answer": lit,
            "seed": f"vis-{i}"}


GEN = {"aim": gen_aim, "chimp": gen_chimp, "seq": gen_seq, "vis": gen_vis}


# ---------------------------------------------------------------- rendering
def _shape(d, o, s, color=None):
    x, y, r = o["x"] * s, o["y"] * s, o["d"] * s / 2
    c = color or o.get("color")
    k = o["kind"]
    if k == "circle":
        d.ellipse((x - r, y - r, x + r, y + r), fill=c)
    elif k == "ring":
        d.ellipse((x - r, y - r, x + r, y + r), outline=c, width=max(2, int(r * 0.28)))
    elif k == "square":
        d.rectangle((x - r, y - r, x + r, y + r), fill=c)
    elif k == "triangle":
        d.polygon([(x, y - r), (x + r, y + r), (x - r, y + r)], fill=c)


def render(sc, lit=()):
    """Base image at BASE px/pt. `lit`: board tile indices drawn lit (memory tasks)."""
    s = BASE
    W, H = WIN_W * s, WIN_H * s
    if sc.get("busy"):
        rng = np.random.default_rng(int.from_bytes(sc["seed"].encode(), "little") % 2**32)
        low = rng.uniform(150, 245, size=(10, 16, 3)).astype(np.float32)
        img = np.asarray(Image.fromarray(low.astype(np.uint8)).resize((W, H), Image.BILINEAR), dtype=np.float32)
        img += rng.normal(0, 14, size=(H, W, 1)).astype(np.float32)
        im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    else:
        im = Image.new("RGB", (W, H), sc.get("bg", (238, 238, 240)))
    d = ImageDraw.Draw(im)
    # window chrome
    d.rectangle((0, 0, W, BAR * s), fill=(222, 225, 230))
    for j, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse(((14 + j * 22) * s, 18 * s, (28 + j * 22) * s, 32 * s), fill=c)
    d.text((100 * s, 14 * s), sc["title"], fill=(50, 50, 50), font=font(20 * s))
    for o in sc["objs"]:
        if o["kind"] == "tile":
            x, y, r = o["x"] * s, o["y"] * s, o["d"] * s / 2
            d.rounded_rectangle((x - r, y - r, x + r, y + r), radius=int(r * 0.15), fill=(250, 250, 250),
                                outline=(210, 225, 240), width=max(2, s * 2))
            f = font(o["d"] * s * 0.55)
            t = str(o["num"])
            tw = d.textlength(t, font=f)
            d.text((x - tw / 2, y - o["d"] * s * 0.33), t, fill=(30, 60, 110), font=f)
        elif o["kind"] == "board":
            x, y, r = o["x"] * s, o["y"] * s, o["d"] * s / 2
            c = (255, 255, 255) if o["idx"] in lit else (37, 115, 180)
            d.rounded_rectangle((x - r, y - r, x + r, y + r), radius=int(r * 0.12), fill=c)
        else:
            _shape(d, o, s)
    return im


class View:
    """A rendered frame: region (pt) of the window scaled to `out_w` px wide. Maps px <-> pt."""

    def __init__(self, base, region, out_w):
        self.x0, self.y0, self.w, self.h = region
        self.k = out_w / self.w  # px per pt in the output image
        crop = base.crop((int(self.x0 * BASE), int(self.y0 * BASE), int((self.x0 + self.w) * BASE),
                          int((self.y0 + self.h) * BASE)))
        self.img = crop.resize((out_w, round(self.h * self.k)), Image.LANCZOS)

    @property
    def size(self):
        return self.img.size

    def to_pt(self, px, py):
        return self.x0 + px / self.k, self.y0 + py / self.k

    def to_px(self, x, y):
        return (x - self.x0) * self.k, (y - self.y0) * self.k


def view_for(base, size, sc):
    """size: '512' / '1024' = whole window, long edge px; 'crop' = 512x320 pt region at 1 px/pt containing the target."""
    if size == "crop":
        t = next(o for o in sc["objs"] if o.get("target"))
        rng = random.Random(sc["seed"] + "-crop")
        w, h = 512, 320
        x0 = min(max(t["x"] - rng.uniform(t["d"] / 2 + 4, w - t["d"] / 2 - 4), 0), WIN_W - w)
        y0 = min(max(t["y"] - rng.uniform(t["d"] / 2 + 4, h - t["d"] / 2 - 4), 0), WIN_H - h)
        return View(base, (x0, y0, w, h), w)
    return View(base, (0, 0, WIN_W, WIN_H), int(size))


COLS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def draw_grid(img, cols, rows, style="corner"):
    """Numbered grid, labels only. Returns (image, pad_px): with style 'ax' the image gets a margin of pad_px on
    every side holding column letters (top, bottom) and row numbers (left, right), so nothing is covered.
    'corner': number at each cell's top-left; 'center': number at each cell's centre, translucent."""
    W, H = img.size
    cw, ch = W / cols, H / rows
    pad = 0
    if style == "ax":
        pad = 18
        im = Image.new("RGB", (W + 2 * pad, H + 2 * pad), (255, 255, 255))
        im.paste(img, (pad, pad))
    else:
        im = img.copy()
    d = ImageDraw.Draw(im, "RGBA")
    for c in range(0 if pad else 1, cols + (1 if pad else 0)):
        d.line([(pad + c * cw, pad), (pad + c * cw, pad + H)], fill=(0, 0, 0, 150), width=1)
    for r in range(0 if pad else 1, rows + (1 if pad else 0)):
        d.line([(pad, pad + r * ch), (pad + W, pad + r * ch)], fill=(0, 0, 0, 150), width=1)
    if style == "ax":
        f = font(13)
        for c in range(cols):
            t = COLS[c]
            tw = d.textlength(t, font=f)
            for y in (2, pad + H + 2):
                d.text((pad + (c + .5) * cw - tw / 2, y), t, fill=(0, 0, 0), font=f)
        for r in range(rows):
            t = str(r + 1)
            tw = d.textlength(t, font=f)
            for x in ((pad - tw) / 2, pad + W + (pad - tw) / 2):
                d.text((x, pad + (r + .5) * ch - 7), t, fill=(0, 0, 0), font=f)
        return im, pad
    f = font(max(8, min(16, ch * 0.3)))
    for r in range(rows):
        for c in range(cols):
            t = str(r * cols + c + 1)
            tw = d.textlength(t, font=f)
            if style == "center":
                x, y = (c + .5) * cw - tw / 2, (r + .5) * ch - f.size / 2
                d.rectangle((x - 2, y, x + tw + 2, y + f.size + 2), fill=(255, 255, 255, 130))
                d.text((x, y), t, fill=(0, 0, 0, 200), font=f)
            else:
                d.rectangle((c * cw + 1, r * ch + 1, c * cw + tw + 4, r * ch + f.size + 3), fill=(255, 255, 255, 200))
                d.text((c * cw + 2, r * ch + 1), t, fill=(0, 0, 0, 255), font=f)
    return im, 0


def mark_label(n, letters=False):
    """1 -> '1' or 'A'; 27 -> 'AA' with letters."""
    if not letters:
        return str(n)
    t = ""
    while n:
        n, k = divmod(n - 1, 26)
        t = COLS[k] + t
    return t


def draw_marks(img, pts, letters=False, fpx=None, boxed=False, inside=False):
    """pts: list of (px, py, radius_px). Draws label n (1-based, or A, B, ...) beside a free corner of each object."""
    im = img.copy()
    d = ImageDraw.Draw(im, "RGBA")
    f = font(fpx or max(9, min(14, im.size[0] / 70)))
    boxes = []
    for n, (x, y, r) in enumerate(pts, 1):
        t = mark_label(n, letters)
        tw = d.textlength(t, font=f)
        bw, bh = tw + 4, f.size + 4
        # candidate spots around the object: top-left, top-right, bottom-left, bottom-right, left, right
        cands = [(x - r - bw, y - r - bh), (x + r, y - r - bh), (x - r - bw, y + r), (x + r, y + r),
                 (x - r - bw, y - bh / 2), (x + r, y - bh / 2)]
        if inside and 2 * r >= 2.5 * max(bw, bh):  # big enough: the label goes inside its own top-left corner
            cands = [(x - r + 2, y - r + 2)] + cands
        free = lambda c: all(c[0] + bw < b[0] or b[2] < c[0] or c[1] + bh < b[1] or b[3] < c[1] for b in boxes)
        lx, ly = next((c for c in cands if free(c)), cands[0])
        lx, ly = min(max(1, lx), im.size[0] - bw), min(max(1, ly), im.size[1] - bh)
        boxes.append((lx - 1, ly - 1, lx + bw, ly + bh))
        if boxed:  # outline the candidate and attach the label to the outline's corner
            q = r + 2
            d.rectangle((x - q, y - q, x + q, y + q), outline=(255, 230, 0, 255), width=2)
            d.rectangle((x - q - 1, y - q - 1, x + q + 1, y + q + 1), outline=(0, 0, 0, 255), width=1)
        d.rectangle((lx - 1, ly - 1, lx + tw + 2, ly + f.size + 2), fill=(255, 255, 0, 230), outline=(0, 0, 0, 255))
        d.text((lx + 1, ly), t, fill=(0, 0, 0, 255), font=f)
    return im


def data_url(im):
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()


# ---------------------------------------------------------------- API
class Stop(Exception):
    pass


def _parts(content):
    out = []
    for c in content:
        if c["type"] == "text":
            out.append({"text": c["text"]})
        else:
            url = c["image_url"]["url"]
            out.append({"image": base64.b64decode(url.split(",", 1)[1]), "mime": "image/png", "detail": None,
                        "origin": "synthetic"})  # every pointing frame is drawn from a fixed seed
    return out


def chat(client, key, content, max_tokens):
    """One call through the kit's Chat (`client`; `key` unused). Same retry rule as on 2026-12-17: 429/5xx up to 3
    attempts. Returns the evidence's fields: text, ttfb_ms, ttft_ms, done_ms, tin, tout, cost, error."""
    from .common import SpendCapReached

    parts = _parts(content)
    for attempt in range(3):
        try:
            r = client.call(parts, max_tokens, {"temperature": 0})
        except SpendCapReached as e:
            raise Stop(str(e)) from None
        if r.get("error") and r.get("status") in (429, 500, 502, 503) and attempt < 2:
            time.sleep(2 + attempt * 3)
            continue
        if r.get("error") and r.get("status") is None and attempt < 2 and client.p.kind != "mlx":
            time.sleep(2)
            continue
        break
    out = {"text": r.get("text", "")}
    for a, b in (("ttfb", "ttfb_ms"), ("ttft", "ttft_ms"), ("t_done", "done_ms")):
        if r.get(a) is not None:
            out[b] = r[a]
    for k in ("tin", "tout", "cost", "error"):
        if r.get(k) is not None:
            out[k] = r[k]
    return out


def nums(text):
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", text or "")]


# ---------------------------------------------------------------- methods: return (point_pt or None, [call records])
def ask_text(sc):
    return sc["ask"]


def m_raw(client, key, sc, base, size, norm=False, alt=False):
    v = view_for(base, size, sc)
    W, H = v.size
    if alt:
        q = (f"The image is {W} pixels wide and {H} pixels tall. Where would you click to hit {ask_text(sc)}? "
             f"Reply with only the pixel position as x,y.")
    elif norm:
        q = (f"Find {ask_text(sc)} in this image. Give its centre as x,y on a 0-1000 scale "
             f"(0,0 top-left, 1000,1000 bottom-right). Reply with only x,y.")
    else:
        q = (f"Find {ask_text(sc)} in this {W}x{H} pixel image. Give its centre as x,y in pixels "
             f"(0,0 top-left). Reply with only x,y.")
    r = chat(client, key, [{"type": "text", "text": q}, {"type": "image_url", "image_url": {"url": data_url(v.img)}}], 12)
    n = nums(r["text"])
    if len(n) < 2:
        return None, [r]
    px, py = (n[0] * W / 1000, n[1] * H / 1000) if norm else (n[0], n[1])
    return v.to_pt(px, py), [r]


KEYPAD = ("Also say where in that cell it is, as a phone-keypad digit (1 top-left, 2 top-middle, 3 top-right, "
          "4 middle-left, 5 centre, 6 middle-right, 7 bottom-left, 8 bottom-middle, 9 bottom-right). ")


def _grid_q(sc, cols, rows, style, keypad=False):
    if style == "ax":
        q = (f"A {cols}x{rows} grid is drawn on the image. Columns are lettered A-{COLS[cols - 1]} along the top and "
             f"bottom edges; rows are numbered 1-{rows} along the left and right edges. Which cell contains the centre "
             f"of {ask_text(sc)}? ")
        return q + (KEYPAD + "Reply with only cell,digit, e.g. C7,5." if keypad else "Reply with only the cell, e.g. C7.")
    where = "at its centre" if style == "center" else "in its top-left corner"
    q = (f"A numbered {cols}x{rows} grid is drawn on the image; each cell's number is {where} "
         f"(1-{cols * rows}, row by row). Which cell contains the centre of {ask_text(sc)}? ")
    return q + (KEYPAD + "Reply with only cell,digit." if keypad else "Reply with only the cell number.")


def parse_cell(text, cols, rows, style):
    """-> (col, row, keypad digit or None) or None."""
    t = (text or "").strip()
    if style == "ax":
        m = re.search(r"\b([A-Za-z])\s*-?\s*(\d{1,2})\b(?:\s*,\s*(\d))?", t)
        if not m:
            return None
        c, r = COLS.find(m.group(1).upper()), int(m.group(2)) - 1
        k = int(m.group(3)) if m.group(3) else None
    else:
        n = nums(t)
        if not n:
            return None
        cell = int(n[0]) - 1
        c, r = cell % cols, cell // cols
        k = int(n[1]) if len(n) > 1 else None
        if not (0 <= cell < cols * rows):
            return None
    if not (0 <= c < cols and 0 <= r < rows):
        return None
    return c, r, (k if k and 1 <= k <= 9 else None)


def m_grid(client, key, sc, base, size, cols, rows, style="corner", keypad=False):
    v = view_for(base, size, sc)
    W, H = v.size
    im, pad = draw_grid(v.img, cols, rows, style)
    r = chat(client, key, [{"type": "text", "text": _grid_q(sc, cols, rows, style, keypad)},
                           {"type": "image_url", "image_url": {"url": data_url(im)}}], 10)
    p = parse_cell(r["text"], cols, rows, style)
    if p is None:
        return None, [r]
    c, rr, k = p
    fx, fy = 0.5, 0.5
    if keypad and k:
        fx, fy = ((k - 1) % 3) / 3 + 1 / 6, ((k - 1) // 3) / 3 + 1 / 6
    return v.to_pt((c + fx) * W / cols, (rr + fy) * H / rows), [r]


def m_c2f(client, key, sc, base, size, cols=8, rows=5, style="corner", zoom_px=512):
    v = view_for(base, size, sc)
    p1, calls = m_grid(client, key, sc, base, size, cols, rows, style)
    if p1 is None:
        return None, calls
    cw, ch = v.w / cols, v.h / rows
    side = 2 * max(cw, ch)  # crop = the cell plus half a cell on every side, square
    x0 = min(max(p1[0] - side / 2, 0), WIN_W - side)
    y0 = min(max(p1[1] - side / 2, 0), WIN_H - side)
    z = View(base, (x0, y0, side, side), zoom_px)
    W, H = z.size
    q = (f"This {W}x{H} pixel image is a zoomed part of a window. Find {ask_text(sc)} and give its centre as x,y in "
         f"pixels (0,0 top-left). If it is not in the image, reply none. Reply with only x,y or none.")
    r = chat(client, key, [{"type": "text", "text": q}, {"type": "image_url", "image_url": {"url": data_url(z.img)}}], 12)
    calls.append(r)
    n = nums(r["text"])
    if len(n) < 2:
        return p1, calls  # fall back to the coarse cell centre
    return z.to_pt(n[0], n[1]), calls


def detect(base, top=BAR):
    """Candidate objects from pixels only (no ground truth): edges -> filled blobs -> centroids.
    Works on the capture at 1 px/pt. `top`: content top in pt (from the window's Accessibility frame).
    Returns [(x_pt, y_pt, half_size_pt)]."""
    from scipy import ndimage as ndi
    a = np.asarray(base.resize((WIN_W, WIN_H), Image.BILINEAR), dtype=np.float32)
    g = ndi.gaussian_filter(a, sigma=(1.5, 1.5, 0))
    mag = np.max(np.hypot(ndi.sobel(g, 0), ndi.sobel(g, 1)), axis=2)
    m = mag > 60
    m[:top + 6] = False  # the chrome/content boundary is an edge, not an object
    m = ndi.binary_closing(m, iterations=2)
    m = ndi.binary_fill_holes(m)
    lab, n = ndi.label(m)
    out = []
    for k, sl in enumerate(ndi.find_objects(lab), 1):
        ys, xs = sl
        h, w = ys.stop - ys.start, xs.stop - xs.start
        area = int((lab[sl] == k).sum())
        if area < 40 or max(h, w) < 8 or max(h, w) > 5 * min(h, w) or area < 0.25 * h * w:
            continue  # specks, lines and outlines-only fragments
        cy, cx = ndi.center_of_mass(lab[sl] == k)
        out.append((float(xs.start + cx), float(ys.start + cy), max(h, w) / 2))
    return out


def m_cvmarks(client, key, sc, base, size, letters=False, fpx=None, boxed=False, inside=False):
    """Marks on candidates the harness found from pixels (`detect`); the click goes to the chosen blob's centroid."""
    v = view_for(base, size, sc)
    cands = [c for c in detect(base) if v.x0 <= c[0] <= v.x0 + v.w and v.y0 <= c[1] <= v.y0 + v.h]
    if not cands:
        return None, []
    random.Random(sc["seed"] + "-cv").shuffle(cands)
    pts = [(*v.to_px(x, y), r * v.k) for x, y, r in cands]
    what = "letter" if letters else "number"
    where = ("is outlined by a yellow box with a {w} label inside its top-left corner, or touching a corner of the box "
             "if the object is small" if inside else
             "is outlined by a yellow box with a {w} label touching one of the box's corners" if boxed
             else "has a yellow {w} label right next to one of its corners").format(w=what)
    q = (f"Each object in the image {where}. Which {what} labels "
         f"{ask_text(sc)}? Reply with only the {what}.")
    r = chat(client, key, [{"type": "text", "text": q},
                           {"type": "image_url", "image_url": {"url": data_url(draw_marks(v.img, pts, letters, fpx, boxed, inside))}}], 4)
    labels = {mark_label(j, letters): j - 1 for j in range(1, len(cands) + 1)}
    m = re.search(r"[A-Za-z]+" if letters else r"\d+", r["text"] or "")
    j = labels.get(m.group(0).upper()) if m else None
    if j is None:
        return None, [r]
    x, y, _ = cands[j]
    return (x, y), [r]


def m_marks(client, key, sc, base, size):
    v = view_for(base, size, sc)
    order = list(range(len(sc["objs"])))
    random.Random(sc["seed"] + "-marks").shuffle(order)  # label numbers carry no hint
    pts = [(*v.to_px(sc["objs"][j]["x"], sc["objs"][j]["y"]), sc["objs"][j]["d"] * v.k / 2) for j in order]
    q = (f"Each object in the image has a yellow number label right next to one of its corners. Which number labels {ask_text(sc)}? "
         f"Reply with only the number.")
    r = chat(client, key, [{"type": "text", "text": q}, {"type": "image_url", "image_url": {"url": data_url(draw_marks(v.img, pts))}}], 4)
    n = nums(r["text"])
    if not n or not (1 <= n[0] <= len(order)):
        return None, [r]
    o = sc["objs"][order[int(n[0]) - 1]]
    return (o["x"], o["y"]), [r]


def point_method(name):
    """'raw', 'raw1000', 'grid8x5', 'gridk16x10', 'c2f8x5', 'marks'."""
    if name == "raw":
        return lambda c, k, sc, b, s: m_raw(c, k, sc, b, s)
    if name == "rawalt":
        return lambda c, k, sc, b, s: m_raw(c, k, sc, b, s, alt=True)
    if name == "raw1000":
        return lambda c, k, sc, b, s: m_raw(c, k, sc, b, s, norm=True)
    if name == "marks":
        return m_marks
    m = re.fullmatch(r"cvmarks(L)?(B)?(X)?(I)?", name)
    if m:
        return lambda c, k, sc, b, s: m_cvmarks(c, k, sc, b, s, letters=bool(m.group(1)), fpx=13 if m.group(2) else None,
                                                boxed=bool(m.group(3) or m.group(4)), inside=bool(m.group(4)))
    m = re.fullmatch(r"(gridk|grid|c2f)(?:-(corner|center|ax)-)?(\d+)x(\d+)", name)
    kind, style, cols, rows = m.group(1), m.group(2) or "corner", int(m.group(3)), int(m.group(4))
    if kind == "c2f":
        return lambda c, k, sc, b, s: m_c2f(c, k, sc, b, s, cols, rows, style)
    return lambda c, k, sc, b, s: m_grid(c, k, sc, b, s, cols, rows, style, keypad=kind == "gridk")


# ---------------------------------------------------------------- scoring
def hit(o, x, y):
    r = o["d"] / 2
    if o["kind"] in ("circle", "ring"):
        return math.hypot(x - o["x"], y - o["y"]) <= r
    return abs(x - o["x"]) <= r and abs(y - o["y"]) <= r


def which_tile(sc, x, y):
    for o in sc["objs"]:
        if hit(o, x, y):
            return o["idx"]
    return None


# ---------------------------------------------------------------- trials
def trial_point(client, key, task, method, size, i):
    sc = GEN[task](i)
    base = render(sc)
    p, calls = point_method(method)(client, key, sc, base, size)
    t = next(o for o in sc["objs"] if o.get("target"))
    rec = {"task": task, "method": method, "size": size, "i": i, "d": t["d"], "busy": sc.get("busy", False),
           "tx": t["x"], "ty": t["y"], "calls": calls, "pred": p}
    if p:
        rec["err"] = math.hypot(p[0] - t["x"], p[1] - t["y"])
        rec["hit"] = hit(t, *p)
    else:
        rec["err"], rec["hit"] = None, False
    return rec


def trial_memory(client, key, task, method, size, i):
    """method: 'raw' (click points in the last frame) or 'marks' (harness numbers the tiles in the last frame)."""
    sc = GEN[task](i)
    frames = [render(sc, lit=(j,)) for j in sc["answer"]] if task == "seq" else [render(sc, lit=sc["answer"])]
    frames.append(render(sc))
    views = [View(b, (0, 0, WIN_W, WIN_H), int(size)) for b in frames]
    last = views[-1]
    W, H = last.size
    tiles = sc["objs"]
    if method.startswith("marks"):
        pts = [(*last.to_px(o["x"], o["y"]), o["d"] * last.k / 2) for o in tiles]
        last_img = draw_marks(last.img, pts, boxed=True, inside=method in ("marksI", "marksA"))
    else:
        last_img = last.img
    if task == "seq":
        intro = (f"These are {len(views)} consecutive frames of a memory game. In each of the first {len(views) - 1} "
                 f"frames one tile flashes white. The last frame is the board waiting for your answer: "
                 f"click the tiles that flashed, in the order they flashed.")
    else:
        intro = ("These are 2 consecutive frames of a memory game. The first frame shows some tiles lit white. "
                 "The last frame is the board waiting for your answer: click every tile that was lit.")
    if method.startswith("marks"):
        tail = (("In every frame" if method == "marksA" else "In the last frame")
                + " each tile is outlined by a yellow box with a number label"
                + (" inside its top-left corner. " if method in ("marksI", "marksA") else ". ")
                + "Reply with only the tile numbers, comma separated.")
    else:
        tail = (f"Reply with only the click points in the last frame ({W}x{H} pixels, 0,0 top-left) "
                f"as x,y pairs separated by semicolons.")
    content = [{"type": "text", "text": intro}]
    for j, v in enumerate(views):
        content.append({"type": "text", "text": f"Frame {j + 1}:"})
        if j == len(views) - 1:
            im = last_img
        elif method == "marksA":  # the same labels on every frame (labelling only)
            im = draw_marks(v.img, [(*v.to_px(o["x"], o["y"]), o["d"] * v.k / 2) for o in tiles], boxed=True, inside=True)
        else:
            im = v.img
        content.append({"type": "image_url", "image_url": {"url": data_url(im)}})
    content.append({"type": "text", "text": tail})
    r = chat(client, key, content, 80)
    n = nums(r["text"])
    clicks = []
    if method.startswith("marks"):
        clicks = [int(x) - 1 if 1 <= x <= len(tiles) else None for x in n]
        in_tile = None
    else:
        pts = [last.to_pt(n[a], n[a + 1]) for a in range(0, len(n) - 1, 2)]
        clicks = [which_tile(sc, *p) for p in pts]
        in_tile = sum(c is not None for c in clicks) / len(clicks) if clicks else 0.0
    ans = sc["answer"]
    if task == "seq":
        ok = clicks == ans
        pos = sum(1 for a, b in zip(clicks, ans) if a == b) / len(ans)
    else:
        ok = sorted(c for c in clicks if c is not None) == ans and len(clicks) == len(ans)
        pos = len(set(c for c in clicks if c is not None) & set(ans)) / len(ans)
    return {"task": task, "method": method, "size": size, "i": i, "L": len(ans), "answer": ans, "clicks": clicks,
            "recall_ok": ok, "recall_frac": pos, "clicks_in_a_tile": in_tile, "calls": [r]}




# ---------------------------------------------------------------- run (one cell: task x method x frame size)
def cmd_run(a):
    from .common import Ledger, Result
    from .providers import Chat, Refused, parse_price

    ledger = Ledger(a.max_spend, max_calls=a.max_calls)
    res = Result("pointing", {"task": a.task, "method": a.method, "size": a.size, "n": a.n, "start": a.start,
                              "busy_only": a.busy_only, "window_pt": [WIN_W, WIN_H], "base_px_per_pt": BASE},
                 a.out, a.tag)
    res.data["spend"]["cap_usd"] = a.max_spend
    local = a.provider in ("mlx", "ollama")
    try:
        client = Chat(a.provider, a.model, ledger=ledger, price=parse_price(a.price),
                      allow_inspected=a.allow_inspected, network=res.data["network"], timeout=60.0,
                      max_connections=a.workers, rpm=a.rpm)
    except Refused as e:
        res.note(f"refused: {e}")
        res.save(ledger)
        raise SystemExit(str(e)) from None
    res.model(a.provider, a.model, temperature=0)
    workers = 1 if a.provider == "mlx" else a.workers  # mlx runs on one thread
    todo = [i for i in range(a.start, a.start + a.n) if not (a.busy_only and i % 2 == 0)]
    fn = trial_memory if a.task in ("seq", "vis") else trial_point
    stop = threading.Event()

    def one(i):
        if stop.is_set():
            return
        try:
            rec = fn(client, None, a.task, a.method, a.size, i)
        except Stop as e:
            stop.set()
            res.note(str(e))
            print(e)
            return
        if any("error" in c for c in rec["calls"]):
            print("error", i, [c.get("error") for c in rec["calls"]])
            return
        rec["model"] = f"{a.provider}/{a.model}"
        res.row(rec)

    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, todo))
    res.data["summary"] = summarize(res.data["rows"]) if res.data["rows"] else {}
    client.close()
    print(f"{len(res.data['rows'])} of {len(todo)} trials, spent ${ledger.spent:.4f}" + (" (local)" if local else ""))
    res.save(ledger)


# ---------------------------------------------------------------- report
def pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


SIZE_BINS = [(12, 24), (24, 48), (48, 121)]


def summarize(recs):
    """The evidence report's numbers for one cell (unchanged definitions)."""
    task, method, size = recs[0]["task"], recs[0]["method"], recs[0]["size"]
    lat = [sum(c.get("done_ms", 0) for c in r["calls"]) for r in recs]
    cost = [sum(c.get("cost", 0) for c in r["calls"]) for r in recs]
    tin = [sum(c.get("tin", 0) or 0 for c in r["calls"]) for r in recs]
    row = {"model": recs[0].get("model", "openai/gpt-4.1-mini"), "task": task, "method": method, "size": size,
           "n": len(recs), "lat_p50": pct(lat, .5), "lat_p90": pct(lat, .9), "cost_mean": sum(cost) / len(cost),
           "tin_mean": sum(tin) / len(tin), "calls": sum(len(r["calls"]) for r in recs) / len(recs)}
    if task in ("seq", "vis"):
        row["recall_exact"] = sum(r["recall_ok"] for r in recs) / len(recs)
        row["recall_frac"] = sum(r["recall_frac"] for r in recs) / len(recs)
        it = [r["clicks_in_a_tile"] for r in recs if r["clicks_in_a_tile"] is not None]
        row["clicks_in_tile"] = sum(it) / len(it) if it else None
        byL = {}
        for r in recs:
            byL.setdefault(r["L"], []).append(r["recall_ok"])
        row["recall_by_L"] = {L: sum(v) / len(v) for L, v in sorted(byL.items())}
    else:
        errs = [r["err"] if r["err"] is not None else 2000 for r in recs]
        row["err_p50"], row["err_p90"] = pct(errs, .5), pct(errs, .9)
        row["hit"] = sum(r["hit"] for r in recs) / len(recs)
        row["noanswer"] = sum(r["pred"] is None for r in recs)
        for lo, hi in SIZE_BINS:
            b = [r for r in recs if lo <= r["d"] < hi]
            row[f"hit_{lo}-{min(hi, 120)}"] = (sum(r["hit"] for r in b) / len(b), len(b)) if b else None
        for bg in (False, True):
            b = [r for r in recs if r["busy"] == bg]
            row["hit_busy" if bg else "hit_plain"] = sum(r["hit"] for r in b) / len(b) if b else None
    return row


def report_md(rows):
    md = ["| model | task | method | frame | n | err p50 pt | err p90 pt | hit | hit 12-24 | hit 24-48 | hit 48-120 | plain | busy | lat p50 ms | lat p90 ms | in tok | $/action |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    f = lambda x, d=0: "-" if x is None else f"{x:.{d}f}"  # noqa: E731
    for r in rows:
        if r["task"] in ("seq", "vis"):
            continue
        hb = lambda k: "-" if not r.get(k) else f"{r[k][0]:.2f} ({r[k][1]})"  # noqa: E731
        md.append(f"| {r['model']} | {r['task']} | {r['method']} | {r['size']} | {r['n']} | {f(r['err_p50'])} | {f(r['err_p90'])} | "
                  f"{f(r['hit'], 2)} | {hb('hit_12-24')} | {hb('hit_24-48')} | {hb('hit_48-120')} | {f(r['hit_plain'], 2)} | "
                  f"{f(r['hit_busy'], 2)} | {f(r['lat_p50'])} | {f(r['lat_p90'])} | {f(r['tin_mean'])} | {r['cost_mean']:.6f} |")
    md += ["", "| model | task | method | frame | n | recall exact | recall frac | clicks in a tile | exact by length | lat p50 ms | in tok | $/answer |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["task"] not in ("seq", "vis"):
            continue
        md.append(f"| {r['model']} | {r['task']} | {r['method']} | {r['size']} | {r['n']} | {r['recall_exact']:.2f} | {r['recall_frac']:.2f} | "
                  f"{f(r['clicks_in_tile'], 2)} | {', '.join(f'{L}:{v:.2f}' for L, v in r['recall_by_L'].items())} | "
                  f"{f(r['lat_p50'])} | {f(r['tin_mean'])} | {r['cost_mean']:.6f} |")
    return "\n".join(md)


def cmd_report(a):
    """Tables from result files (this kit's JSON) or from the evidence's raw/*.jsonl files."""
    groups = {}
    for path in a.files:
        if path.endswith(".jsonl"):
            recs = [json.loads(l) for l in open(path)]
        else:
            recs = json.load(open(path))["rows"]
        for r in recs:
            groups.setdefault((r.get("model", "openai/gpt-4.1-mini"), r["task"], r["method"], r["size"]), []).append(r)
    rows = [summarize(v) for _, v in sorted(groups.items())]
    print(report_md(rows))


GROUND_SCRIPT = "eval/results/2026-12-17-m5/scripts/run_dground.py"


def cmd_ground(a):
    """Local grounding models (Holo, Offstage) with their own prompt formats: the evidence's dground.py, run unchanged
    through run_dground.py, its raw files and report written to OUT_DIR (`ground OUT_DIR --report` makes
    results.md / results.json from them). Local only, no network, no cost."""
    import subprocess

    from .common import REPO

    if not a.report and not (a.model and a.jobs):
        raise SystemExit("pass MODEL and at least one TASK:METHOD:SIZE job, or --report")
    args = ["--report"] if a.report else [a.model, *a.jobs, "--n", str(a.n)]
    env = dict(os.environ, HF_HUB_OFFLINE=os.environ.get("HF_HUB_OFFLINE", "1"))
    code = subprocess.run([sys.executable, GROUND_SCRIPT, os.path.abspath(a.out_dir), *args], cwd=REPO,
                          env=env).returncode
    if code:
        raise SystemExit(code)


def cmd_frames(a):
    out = a.dir
    os.makedirs(out, exist_ok=True)
    for task, idx in (("aim", [0, 1, 3]), ("chimp", [0, 1])):
        for i in idx:
            sc = GEN[task](i)
            base = render(sc)
            for size in ("512", "1024", "crop"):
                v = view_for(base, size, sc)
                v.img.save(f"{out}/{task}{i}_{size}.png")
            v = view_for(base, "1024", sc)
            draw_grid(v.img, 16, 10)[0].save(f"{out}/{task}{i}_1024_grid16x10.png")
            draw_grid(view_for(base, "512", sc).img, 8, 5)[0].save(f"{out}/{task}{i}_512_grid8x5.png")
            pts = [(*v.to_px(o["x"], o["y"]), o["d"] * v.k / 2) for o in sc["objs"]]
            draw_marks(v.img, pts).save(f"{out}/{task}{i}_1024_marks.png")
            for st in ("center", "ax"):
                draw_grid(v.img, 16, 10, st)[0].save(f"{out}/{task}{i}_1024_grid-{st}-16x10.png")
                draw_grid(view_for(base, "512", sc).img, 8, 5, st)[0].save(f"{out}/{task}{i}_512_grid-{st}-8x5.png")
    for task in ("seq", "vis"):
        sc = GEN[task](2)
        fr = [render(sc, lit=(j,)) for j in sc["answer"]] if task == "seq" else [render(sc, lit=sc["answer"])]
        for j, b in enumerate(fr + [render(sc)]):
            View(b, (0, 0, WIN_W, WIN_H), 512).img.save(f"{out}/{task}2_f{j}.png")
    print(out)


def add_parser(sub):
    from .providers import PROVIDERS

    p = sub.add_parser("pointing", help="(c) pointing: raw coordinates, grids, coarse-to-fine, set-of-marks")
    s = p.add_subparsers(dest="sub", required=True)
    q = s.add_parser("frames", help="write sample frames")
    q.add_argument("dir")
    q.set_defaults(fn=cmd_frames)
    q = s.add_parser("run", help="one cell: TASK METHOD SIZE")
    q.add_argument("task", choices=sorted(GEN))
    q.add_argument("method", help="raw | raw1000 | rawalt | marks | cvmarks[L][B][X][I] | grid|gridk|c2f[-ax|-center]-CxR"
                                  " | (seq/vis) raw | marks | marksI | marksA")
    q.add_argument("size", help="512 | 768 | 1024 | crop")
    q.add_argument("--provider", default="openai", choices=sorted(PROVIDERS))
    q.add_argument("--model", default="gpt-4.1-mini")
    q.add_argument("--n", type=int, default=40)
    q.add_argument("--start", type=int, default=0)
    q.add_argument("--workers", type=int, default=4)
    q.add_argument("--busy-only", action="store_true", help="aim: only the busy-background (odd) scenes")
    q.add_argument("--max-spend", type=float, default=0.25)
    q.add_argument("--allow-inspected", action="append", default=[], metavar="HOST")
    q.add_argument("--price", help="IN,OUT USD per 1M tokens")
    q.add_argument("--rpm", type=float, help="requests per minute (OpenRouter :free models: 20 by default)")
    q.add_argument("--max-calls", type=int, help="stop after this many requests (OpenRouter free tier: 50 a day)")
    q.add_argument("--out")
    q.add_argument("--tag")
    q.set_defaults(fn=cmd_run)
    q = s.add_parser("ground", help="local grounding models (holo4b, holo08b, offstage): raw, marks, hybgt")
    q.add_argument("out_dir")
    q.add_argument("model", nargs="?", choices=["holo4b", "holo08b", "offstage"])
    q.add_argument("jobs", nargs="*", help="task:method:size, e.g. aim:raw:768 chimp:marks:768 seq:hybgt:512")
    q.add_argument("--n", type=int, default=40)
    q.add_argument("--report", action="store_true", help="results.md / results.json from OUT_DIR/raw")
    q.set_defaults(fn=cmd_ground)
    q = s.add_parser("report", help="tables from result files or evidence raw/*.jsonl")
    q.add_argument("files", nargs="+")
    q.set_defaults(fn=cmd_report)
