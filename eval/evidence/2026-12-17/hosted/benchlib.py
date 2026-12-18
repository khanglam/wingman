"""Shared helpers: synthetic frames, OpenAI streaming call, spend ledger. No keys are stored or printed."""
import base64, io, json, os, time, threading
import httpx
from PIL import Image, ImageDraw, ImageFont

D = "/private/tmp/claude-502/s/031750170331/scratchpad/hosted/"
PROMPT = "Reply with exactly `click` if the box is green, otherwise `wait`."
CAPTURE_CLICK_MS = 25.0
BUDGET = 3.00
STOP_AT = 2.70

# OpenAI standard-tier USD per 1M tokens (developers.openai.com/api/docs/pricing, fetched 2026-12-17)
PRICES = {
    "gpt-6-luna": (0.10, 0.50), "gpt-5.6-luna": (0.20, 1.20), "gpt-5.4-nano": (0.20, 1.25),
    "gpt-4o-mini": (0.15, 0.60), "gpt-4.1-mini": (0.40, 1.60), "gpt-5.4-mini": (0.75, 4.50),
    "gpt-6.1-terra": (1.00, 5.00), "gpt-6-sol": (2.00, 10.00), "gpt-6.3-astra": (8.00, 40.00),
    "gpt-realtime-2.1-mini": (0.80, 2.40), "gpt-realtime-mini": (0.80, 2.40),  # image input rate; text input 0.60
}

_lock = threading.Lock()
LEDGER = D + "ledger.json"


def spent():
    if not os.path.exists(LEDGER):
        return {"openai": 0.0, "openrouter": 0.0}
    return json.load(open(LEDGER))


def charge(provider, model, tin, tout):
    pin, pout = PRICES[model]
    c = tin * pin / 1e6 + tout * pout / 1e6
    with _lock:
        s = spent()
        s[provider] = s.get(provider, 0.0) + c
        json.dump(s, open(LEDGER, "w"))
        total = sum(s.values())
    if total > STOP_AT:
        raise SystemExit(f"spend guard: total ${total:.4f} > ${STOP_AT}")
    return c


# ---------- frames ----------
def _font(sz):
    for p in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            return ImageFont.truetype(p, sz)
        except Exception:
            pass
    return ImageFont.load_default()


STATES = ("red", "green", "blue", "toosoon")
BOX = (56, 120, 456, 440)  # box area within a 512x512 frame


def frame(state, size):
    """Mock browser frame. size in {512, 256, 128}; 128 = crop of the box region resized to 128."""
    W = 512
    im = Image.new("RGB", (W, W), (245, 245, 245))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, 64), fill=(222, 225, 230))  # browser chrome
    for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        d.ellipse((12 + i * 22, 10, 26 + i * 22, 24), fill=c)
    d.rounded_rectangle((90, 6, 420, 28), 8, fill=(255, 255, 255))
    d.text((100, 9), "reaction-test.example/play", fill=(90, 90, 90), font=_font(14))
    d.rectangle((0, 34, W, 64), fill=(250, 250, 250))
    d.text((12, 42), "Reaction Time Test", fill=(40, 40, 40), font=_font(16))
    col, txt = {"red": ((206, 38, 54), "Wait for green"), "green": ((75, 219, 106), "Click!"),
                "blue": ((43, 135, 209), "Click to start"), "toosoon": ((43, 135, 209), "Too soon!")}[state]
    d.rectangle(BOX, fill=col)
    f = _font(40)
    tw = d.textlength(txt, font=f)
    d.text(((BOX[0] + BOX[2] - tw) / 2, 255), txt, fill=(255, 255, 255), font=f)
    if state == "toosoon":
        d.text((150, 320), "Click to try again", fill=(255, 255, 255), font=_font(24))
    d.text((12, 470), "Click as soon as the red box turns green.", fill=(70, 70, 70), font=_font(16))
    if size == 128:
        im = im.crop(BOX).resize((128, 102), Image.LANCZOS)
    elif size != 512:
        im = im.resize((size, size), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, "PNG", optimize=True)
    return b.getvalue()


_cache = {}


def data_url(state, size):
    k = (state, size)
    if k not in _cache:
        _cache[k] = "data:image/png;base64," + base64.b64encode(frame(state, size)).decode()
    return _cache[k]


def expected(state):
    return "click" if state == "green" else "wait"


# ---------- OpenAI chat completions streaming ----------
OAI = "https://api.openai.com/v1/chat/completions"


def make_client():
    return httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0),
                        limits=httpx.Limits(max_connections=8, max_keepalive_connections=8))


def body(model, state, size, opts):
    img = {"url": data_url(state, size)}
    if opts.get("detail"):
        img["detail"] = opts["detail"]
    b = {"model": model, "stream": True, "stream_options": {"include_usage": True},
         "messages": [{"role": "user", "content": [{"type": "text", "text": PROMPT},
                                                   {"type": "image_url", "image_url": img}]}]}
    if opts.get("max_tokens") is not None:
        b["max_completion_tokens"] = opts["max_tokens"]
    if opts.get("reasoning_effort"):
        b["reasoning_effort"] = opts["reasoning_effort"]
    if opts.get("temperature") is not None:
        b["temperature"] = opts["temperature"]
    return b


def call(client, key, model, state, size, opts):
    """One streamed call. Returns dict with timings in ms (relative to send), text, usage, error."""
    r = {"model": model, "state": state, "size": size, "detail": opts.get("detail")}
    t0 = time.perf_counter()
    r["t_send"] = time.time()
    try:
        with client.stream("POST", OAI, json=body(model, state, size, opts),
                           headers={"Authorization": f"Bearer {key}"}) as resp:
            r["ttfb"] = (time.perf_counter() - t0) * 1000
            r["status"] = resp.status_code
            if resp.status_code != 200:
                txt = resp.read().decode(errors="replace")
                try:
                    r["error"] = json.loads(txt).get("error", {}).get("message", "")[:300]
                except Exception:
                    r["error"] = txt[:300]
                return r
            text = ""
            for line in resp.iter_lines():
                if not line.startswith("data: "):
                    continue
                p = line[6:]
                if p == "[DONE]":
                    r["t_end"] = (time.perf_counter() - t0) * 1000
                    break
                ev = json.loads(p)
                if ev.get("usage"):
                    u = ev["usage"]
                    r["tin"] = u.get("prompt_tokens", 0)
                    r["tout"] = u.get("completion_tokens", 0)
                    r["reasoning_tokens"] = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
                for ch in ev.get("choices", []):
                    c = (ch.get("delta") or {}).get("content")
                    if c:
                        if "ttft" not in r:
                            r["ttft"] = (time.perf_counter() - t0) * 1000
                        text += c
                        if "click" in text.lower() and "t_click" not in r:
                            r["t_click"] = (time.perf_counter() - t0) * 1000
                    if ch.get("finish_reason") and "t_done" not in r:
                        r["t_done"] = (time.perf_counter() - t0) * 1000
                        r["finish"] = ch["finish_reason"]
            r["text"] = text
    except Exception as e:  # never include headers
        r["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        return r
    if "tin" in r:
        r["cost"] = charge("openai", model, r["tin"], r["tout"])
    t = text.strip().strip("`").strip(".").lower()
    r["answer"] = "click" if t.startswith("click") else ("wait" if t.startswith("wait") else t)
    r["correct"] = r["answer"] == expected(state)
    return r


def pct(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)
