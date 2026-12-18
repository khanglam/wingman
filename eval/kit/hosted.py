"""(b) Hosted reaction: the same click-or-wait decision over per-request calls and over a realtime session.

Ported from eval/evidence/2026-12-17/hosted/ (benchlib.py, bench.py, sim.py, rt.py, rt_sim.py, floor.py). The prompt,
frames, per-model options and the scoring are unchanged; the provider is a parameter and the spend cap is per run.

  timing        N calls per frame size on a fresh keep-alive connection (the first one is the cold call):
                ttfb / ttft / done, accuracy, false clicks, tokens, $/decision, and $/h if asked back to back
  sim           simulated reaction test: red until a random switch 1-3 s after the start, then green; the frame a
                request carries is the state when it is sent; reaction = 'click' text arrival - switch + 25 ms;
                k requests in flight, started `stagger` ms apart
  realtime      OpenAI Realtime over one WebSocket, out-of-band responses (conversation "none"), N per size
  realtime-sim  the reaction simulation over k Realtime sockets
  floor         where the time goes: TCP connect, a warm GET with no model, text-only 1-token completions

Every hosted command takes --max-spend (default $0.25) and stops before the call that would pass it; every call is
also admitted and charged by Wingman's spend ledger, so the owner's hourly and daily caps stop it too (common.Ledger).
"""

from __future__ import annotations

import json
import random
import threading
import time

from . import frames as F
from .common import Ledger, Result, SpendCapReached, pct
from .providers import PROVIDERS, Chat, Refused, guard, image_part, parse_price, provider

PROMPT = "Reply with exactly `click` if the box is green, otherwise `wait`."
CAPTURE_CLICK_MS = 25.0
OPTS = {  # per-model request options used on 2026-12-17 (bench.py / sim.py)
    ("openai", "gpt-4o-mini"): {"max_tokens": 2, "temperature": 0, "detail": "low"},
    ("openai", "gpt-4.1-mini"): {"max_tokens": 2, "temperature": 0},
    ("openai", "gpt-6.3-astra"): {"max_tokens": 200, "reasoning_effort": "low"},
}
DEFAULT_OPTS = {
    "openai": {"max_tokens": 16, "reasoning_effort": "none", "temperature": 0},
    "openrouter": {"max_tokens": 16, "temperature": 0},
    "anthropic": {"max_tokens": 16, "temperature": 0},
    "google": {"max_tokens": 16, "temperature": 0, "thinking_budget": 0},
    "ollama-cloud": {"max_tokens": 16, "temperature": 0},
    "ollama": {"max_tokens": 16, "temperature": 0},
}


def opts_for(pid: str, model: str, max_tokens: int | None = None) -> dict:
    o = dict(OPTS.get((pid, model)) or DEFAULT_OPTS.get(pid, {"max_tokens": 16, "temperature": 0}))
    if max_tokens is not None:
        o["max_tokens"] = max_tokens
    return o


def expected(state):
    return "click" if state == "green" else "wait"


def answer_of(text: str) -> str:
    t = (text or "").strip().strip("`").strip(".").lower()
    return "click" if t.startswith("click") else ("wait" if t.startswith("wait") else t)


def decide(chat: Chat, state: str, size: int, o: dict) -> dict:
    parts = [{"text": PROMPT}, image_part(F.hosted_png(state, size), detail=o.get("detail"), origin="synthetic")]
    r = chat.call(parts, o.get("max_tokens"), o, watch="click")
    r.update(state=state, size=size)
    if not r.get("error"):
        r["answer"] = answer_of(r.get("text", ""))
        r["correct"] = r["answer"] == expected(state)
    return r


def _chat(a, res: Result, ledger: Ledger, model: str, max_connections: int = 8) -> Chat:
    try:
        return Chat(a.provider, model, ledger=ledger, price=parse_price(a.price), allow_inspected=a.allow_inspected,
                    network=res.data["network"], max_connections=max_connections, rpm=a.rpm)
    except Refused as e:
        res.note(f"refused: {e}")
        res.save(ledger)
        raise SystemExit(str(e)) from None


def summarize_timing(rows: list[dict]) -> dict:
    warm = [r for r in rows if not r.get("cold") and not r.get("error")]
    cold = [r for r in rows if r.get("cold")]
    if not warm:
        return {"n": 0, "errors": len(rows)}
    done = [r.get("t_done") for r in warm if r.get("t_done")]
    cost = sum(r.get("cost", 0) for r in warm) / len(warm)
    d50 = pct(done, .5)
    return dict(
        n=len(warm), acc=sum(r["correct"] for r in warm) / len(warm),
        false_clicks=sum(1 for r in warm if r["answer"] == "click" and r["state"] != "green"),
        non_green=sum(1 for r in warm if r["state"] != "green"),
        missed_green=sum(1 for r in warm if r["state"] == "green" and r["answer"] != "click"),
        cost=cost, tin=sum(r.get("tin", 0) for r in warm) / len(warm),
        tout=sum(r.get("tout", 0) for r in warm) / len(warm),
        ttfb=[pct([r.get("ttfb") for r in warm], p) for p in (.5, .9)],
        ttft=[pct([r.get("ttft") for r in warm], p) for p in (.5, .9)],
        done=[pct(done, .5), pct(done, .9)], min_done=min(done) if done else None,
        max_done=max(done) if done else None, cold=cold[0].get("t_done") if cold else None,
        errors=sum(1 for r in rows if r.get("error")),
        usd_per_hour_back_to_back=(cost * 3_600_000 / d50) if d50 else None)


# ------------------------------------------------------------------------------------------------------ timing
def cmd_timing(a):
    sizes = [int(s) for s in a.sizes.split(",")]
    ledger = Ledger(a.max_spend, max_calls=a.max_calls)
    res = Result("hosted-timing", {"prompt": PROMPT, "sizes": sizes, "n": a.n, "frames": F.fingerprint()}, a.out, a.tag)
    res.data["spend"]["cap_usd"] = a.max_spend
    for model in a.models.split(","):
        o = opts_for(a.provider, model, a.max_tokens)
        res.model(a.provider, model, options=o, price_per_mtok=parse_price(a.price) or None)
        chat = _chat(a, res, ledger, model)  # fresh connection: the first call is the cold one
        first = True
        rows = []
        try:
            for size in sizes:
                for i in range(a.n):
                    r = decide(chat, F.HOSTED_STATES[i % 4], size, o)
                    r["cold"], first = first, False
                    rows.append(r)
                    res.row(r)
                    if r.get("error"):
                        print(model, size, "ERR", r["error"], flush=True)
                        if r.get("status") in (401, 403):
                            raise SystemExit("key rejected")
                        time.sleep(1)
                res.data["summary"][f"{model}|{size}"] = summarize_timing([x for x in rows if x["size"] == size])
                print(model, size, json.dumps(res.data["summary"][f"{model}|{size}"], default=str)[:300], flush=True)
                res.checkpoint()
        except SpendCapReached as e:
            res.note(str(e))
            print(e)
            break
        finally:
            chat.close()
    res.save(ledger)


# ------------------------------------------------------------------------------------------------------ sim
def cmd_sim(a):
    ledger = Ledger(a.max_spend, max_calls=a.max_calls)
    model, size, k, stagger = a.model, a.size, a.k, a.stagger
    o = opts_for(a.provider, model, a.max_tokens)
    res = Result("hosted-sim", {"prompt": PROMPT, "size": size, "k_in_flight": k, "stagger_ms": stagger,
                                "trials": a.trials, "switch_s": [1.0, 3.0], "capture_click_ms": CAPTURE_CLICK_MS,
                                "frames": F.fingerprint()}, a.out, a.tag)
    res.data["spend"]["cap_usd"] = a.max_spend
    res.model(a.provider, model, options=o)
    chat = _chat(a, res, ledger, model, max_connections=max(8, k))
    rng = random.Random(1217)
    watched_s = 0.0
    try:
        for _ in range(max(1, k)):  # warm the connection(s)
            decide(chat, "blue", size, o)
        for trial in range(a.trials):
            t_start = time.perf_counter()
            t_switch = t_start + rng.uniform(1.0, 3.0)
            lock = threading.Lock()
            st = {"click_at": None, "false_click": False, "calls": 0, "cost": 0.0, "stop": None}
            done = threading.Event()

            def one():
                ts = time.perf_counter()
                state = "green" if ts >= t_switch else "red"
                try:
                    r = decide(chat, state, size, o)
                except SpendCapReached as e:
                    st["stop"] = str(e)
                    done.set()
                    return
                with lock:
                    st["calls"] += 1
                    st["cost"] += r.get("cost", 0.0)
                    if r.get("answer") == "click" and not done.is_set():
                        if state == "red":
                            st["false_click"] = True
                        else:
                            st["click_at"] = ts + r["t_click"] / 1000
                        done.set()

            deadline = t_switch + 8
            if k == 1:
                while not done.is_set() and time.perf_counter() < deadline:
                    one()
            else:
                threads = []
                while not done.is_set() and time.perf_counter() < deadline:
                    th = threading.Thread(target=one)
                    th.start()
                    threads.append(th)
                    threads = [t for t in threads if t.is_alive()]
                    done.wait(stagger / 1000)
                    while len([t for t in threads if t.is_alive()]) >= k and not done.is_set():
                        done.wait(0.005)
                for th in threads:
                    th.join()
            watched_s += time.perf_counter() - t_start
            rec = {"trial": trial, "false_click": st["false_click"], "calls": st["calls"], "cost": st["cost"],
                   "reaction_ms": ((st["click_at"] - t_switch) * 1000 + CAPTURE_CLICK_MS) if st["click_at"] else None}
            res.row(rec)
            print(trial, rec["reaction_ms"] and round(rec["reaction_ms"]), "FALSE" if rec["false_click"] else "",
                  rec["calls"], flush=True)
            if st["stop"]:
                res.note(st["stop"])
                break
            time.sleep(0.3)
    except SpendCapReached as e:
        res.note(str(e))
    finally:
        chat.close()
    res.data["summary"] = summarize_sim(res.data["rows"], watched_s)
    res.save(ledger)


def summarize_sim(rows, watched_s):
    re_ = [r["reaction_ms"] for r in rows if r["reaction_ms"] is not None]
    cost = sum(r["cost"] for r in rows)
    return dict(n=len(rows), reaction=[pct(re_, .5), pct(re_, .9)], min=min(re_) if re_ else None,
                max=max(re_) if re_ else None, false_clicks=sum(r["false_click"] for r in rows),
                no_click=sum(1 for r in rows if r["reaction_ms"] is None and not r["false_click"]),
                calls=sum(r["calls"] for r in rows) / len(rows) if rows else 0,
                cost=cost / len(rows) if rows else 0,
                usd_per_hour_watching=(cost / watched_s * 3600) if watched_s else None)


# ------------------------------------------------------------------------------------------------------ realtime
def _rt_guard(a, res, ledger):
    if a.provider != "openai":
        raise SystemExit("realtime sessions are implemented for OpenAI only (Gemini Live: not yet built or tested)")
    try:
        guard(PROVIDERS["openai"], a.allow_inspected, network=res.data["network"])
        from .providers import api_key

        return api_key(PROVIDERS["openai"])
    except Refused as e:
        res.note(f"refused: {e}")
        res.save(ledger)
        raise SystemExit(str(e)) from None


def _rt_price(model, price):
    from .providers import price_of

    p = price_of("openai", model, parse_price(price))
    if p is None:
        raise SystemExit(f"no price known for {model}: pass --price IN,OUT")
    return p


def _rt_profile(model, price, max_tokens):
    """What the owner's spend ledger prices one realtime response by."""
    from types import SimpleNamespace

    return SimpleNamespace(name=f"openai/{model} realtime (evaluation)", model=f"openai/{model}",
                           input_usd_per_mtok=price[0], output_usd_per_mtok=price[1], cached_input_usd_per_mtok=None,
                           max_tokens=max_tokens or 16)


def _rt_check(png: bytes) -> None:
    """The privacy guard, as for every other hosted call (the frame is drawn by the kit)."""
    from . import privacy

    privacy.check_hosted([{"text": PROMPT}, image_part(png, origin="synthetic")], PROMPT)


def _rt_tokens(png: bytes) -> int:
    from wingman.live.spend import request_tokens

    return request_tokens(PROMPT, PROMPT) + request_tokens(image=png)


def _rt_usage(u: dict | None):
    from wingman.models import Usage

    u = u or {}
    return Usage(input_tokens=u.get("input_tokens"), output_tokens=u.get("output_tokens"))


def _ssl():
    from wingman import net

    return net.system_trust()


def cmd_realtime(a):
    import asyncio

    import websockets

    ledger = Ledger(a.max_spend, max_calls=a.max_calls)
    sizes = [int(s) for s in a.sizes.split(",")]
    reason = {"reasoning": {"effort": "minimal"}} if "2.1" in a.model else {}
    res = Result("hosted-realtime", {"prompt": PROMPT, "sizes": sizes, "n": a.n, "max_output_tokens": a.max_tokens,
                                     "reasoning": reason, "frames": F.fingerprint()}, a.out, a.tag)
    res.data["spend"]["cap_usd"] = a.max_spend
    res.model("openai", a.model, route="realtime-ws (out-of-band, conversation none)")
    key = _rt_guard(a, res, ledger)
    price = _rt_price(a.model, a.price)

    async def main():
        t0 = time.perf_counter()
        ws = await websockets.connect(f"wss://api.openai.com/v1/realtime?model={a.model}", ssl=_ssl(),
                                      additional_headers={"Authorization": f"Bearer {key}"}, max_size=2**24)
        t_conn = (time.perf_counter() - t0) * 1000
        await ws.recv()
        await ws.send(json.dumps({"type": "session.update", "session": {
            "type": "realtime", "output_modalities": ["text"], "instructions": PROMPT, **reason}}))
        while json.loads(await ws.recv())["type"] not in ("session.updated", "error"):
            pass
        first = True
        for size in sizes:
            for i in range(a.n):
                st = F.HOSTED_STATES[i % 4]
                png = F.hosted_png(st, size)
                _rt_check(png)
                ticket = ledger.allow(_rt_profile(a.model, price, a.max_tokens), _rt_tokens(png))
                url = "data:image/png;base64," + __import__("base64").b64encode(png).decode()
                content = [{"type": "input_image", "image_url": url}, {"type": "input_text", "text": PROMPT}]
                r = {"model": a.model, "route": "realtime-ws", "state": st, "size": size, "cold": first,
                     "connect_ms": t_conn if first else None}
                first = False
                ts = time.perf_counter()
                text, settled = "", False
                try:
                    await ws.send(json.dumps({"type": "response.create", "response": {
                        "conversation": "none", "output_modalities": ["text"], "max_output_tokens": a.max_tokens,
                        **reason, "input": [{"type": "message", "role": "user", "content": content}]}}))
                    while True:
                        ev = json.loads(await ws.recv())
                        t = ev["type"]
                        if t == "response.output_text.delta":
                            r.setdefault("ttft", (time.perf_counter() - ts) * 1000)
                            text += ev.get("delta", "")
                            if "click" in text.lower() and "t_click" not in r:
                                r["t_click"] = (time.perf_counter() - ts) * 1000
                        elif t == "response.created" and "ttfb" not in r:
                            r["ttfb"] = (time.perf_counter() - ts) * 1000
                        elif t == "error":
                            r["error"] = json.dumps(ev.get("error"))[:300]
                            r["cost"] = ledger.charge(ticket, None, answered="ttfb" in r)  # taken once created
                            settled = True
                            break
                        elif t == "response.done":
                            r["t_done"] = (time.perf_counter() - ts) * 1000
                            u = ev["response"].get("usage") or {}
                            r["tin"], r["tout"], r["usage"] = u.get("input_tokens", 0), u.get("output_tokens", 0), u
                            r["cost"] = ledger.charge(ticket, _rt_usage(u))
                            settled = True
                            break
                finally:
                    if not settled:  # cut off mid-response: the provider may have read it, so it is charged
                        ledger.charge(ticket, None)
                r["text"] = text
                r["answer"] = answer_of(text)
                r["correct"] = r["answer"] == expected(st)
                res.row(r)
                print(size, st, repr(text), round(r.get("ttft", -1)), round(r.get("t_done", -1)), flush=True)
                if r.get("error"):
                    return
            res.data["summary"][f"{a.model}|realtime-ws|{size}"] = summarize_timing(
                [x for x in res.data["rows"] if x["size"] == size])
            res.checkpoint()
        await ws.close()

    try:
        asyncio.run(main())
    except SpendCapReached as e:
        res.note(str(e))
    res.save(ledger)


def cmd_realtime_sim(a):
    import asyncio
    import base64

    import websockets

    ledger = Ledger(a.max_spend, max_calls=a.max_calls)
    reason = {"reasoning": {"effort": "minimal"}} if "2.1" in a.model else {}
    res = Result("hosted-realtime-sim", {"prompt": PROMPT, "size": a.size, "k_sockets": a.k, "trials": a.trials,
                                         "max_output_tokens": a.max_tokens, "switch_s": [1.0, 3.0],
                                         "capture_click_ms": CAPTURE_CLICK_MS, "frames": F.fingerprint()}, a.out, a.tag)
    res.data["spend"]["cap_usd"] = a.max_spend
    res.model("openai", a.model, route="realtime-ws")
    key = _rt_guard(a, res, ledger)
    price = _rt_price(a.model, a.price)
    watched = [0.0]

    async def open_ws():
        ws = await websockets.connect(f"wss://api.openai.com/v1/realtime?model={a.model}", ssl=_ssl(),
                                      additional_headers={"Authorization": f"Bearer {key}"}, max_size=2**24)
        await ws.recv()
        await ws.send(json.dumps({"type": "session.update", "session": {
            "type": "realtime", "output_modalities": ["text"], "instructions": PROMPT, **reason}}))
        while json.loads(await ws.recv())["type"] not in ("session.updated", "error"):
            pass
        return ws

    async def decide_rt(ws, st):
        png = F.hosted_png(st, a.size)
        _rt_check(png)
        ticket = ledger.allow(_rt_profile(a.model, price, a.max_tokens), _rt_tokens(png))
        url = "data:image/png;base64," + base64.b64encode(png).decode()
        content = [{"type": "input_image", "image_url": url}, {"type": "input_text", "text": PROMPT}]
        ts = time.perf_counter()
        text, t_click, cost, settled, created = "", None, 0.0, False, False
        try:
            await ws.send(json.dumps({"type": "response.create", "response": {
                "conversation": "none", "output_modalities": ["text"], "max_output_tokens": a.max_tokens, **reason,
                "input": [{"type": "message", "role": "user", "content": content}]}}))
            while True:
                ev = json.loads(await ws.recv())
                if ev["type"] == "response.output_text.delta":
                    text += ev.get("delta", "")
                    if t_click is None and "click" in text.lower():
                        t_click = time.perf_counter()
                elif ev["type"] == "response.done":
                    cost = ledger.charge(ticket, _rt_usage(ev["response"].get("usage")))
                    settled = True
                    break
                elif ev["type"] == "response.created":
                    created = True
                elif ev["type"] == "error":
                    ledger.charge(ticket, None, answered=created)  # the server had taken it once created
                    settled = True
                    raise RuntimeError(json.dumps(ev.get("error"))[:200])
        finally:
            if not settled:  # cut off mid-response: the provider may have read it, so it is charged
                ledger.charge(ticket, None)
        if t_click is None and text.strip().lower().startswith("click"):
            t_click = time.perf_counter()
        return ts, t_click, time.perf_counter() - ts, cost

    async def main():
        socks = [await open_ws() for _ in range(a.k)]
        durs = []
        for ws in socks:
            for _ in range(3):
                durs.append((await decide_rt(ws, "blue"))[2])
        med = sorted(durs)[len(durs) // 2]
        stagger = med / a.k
        res.data["settings"]["stagger_ms"] = round(stagger * 1000)
        rng = random.Random(1217)
        for trial in range(a.trials):
            t_start = time.perf_counter()
            t_switch = t_start + rng.uniform(1.0, 3.0)
            st = {"click_at": None, "false": False, "calls": 0, "cost": 0.0}
            stop = asyncio.Event()

            async def worker(i, ws):
                await asyncio.sleep(i * stagger)
                while not stop.is_set() and time.perf_counter() < t_switch + 8:
                    state = "green" if time.perf_counter() >= t_switch else "red"
                    _, tc, _, c = await decide_rt(ws, state)
                    st["calls"] += 1
                    st["cost"] += c
                    if tc is not None and not stop.is_set():
                        if state == "red":
                            st["false"] = True
                        else:
                            st["click_at"] = tc
                        stop.set()

            await asyncio.gather(*(worker(i, ws) for i, ws in enumerate(socks)))
            watched[0] += time.perf_counter() - t_start
            rec = {"trial": trial, "false_click": st["false"], "calls": st["calls"], "cost": st["cost"],
                   "reaction_ms": ((st["click_at"] - t_switch) * 1000 + CAPTURE_CLICK_MS) if st["click_at"] else None}
            res.row(rec)
            print(trial, rec["reaction_ms"] and round(rec["reaction_ms"]), "FALSE" if rec["false_click"] else "",
                  rec["calls"], flush=True)
            await asyncio.sleep(0.3)
        for ws in socks:
            await ws.close()

    try:
        asyncio.run(main())
    except SpendCapReached as e:
        res.note(str(e))
    res.data["summary"] = summarize_sim(res.data["rows"], watched[0])
    res.save(ledger)


# ------------------------------------------------------------------------------------------------------ floor
def cmd_floor(a):
    import socket
    import statistics

    p = provider(a.provider)
    if p.local:
        raise SystemExit("floor is for hosted providers")
    ledger = Ledger(a.max_spend, max_calls=a.max_calls)
    res = Result("hosted-floor", {"text_models": a.models}, a.out, a.tag)
    res.data["spend"]["cap_usd"] = a.max_spend
    out = res.data["summary"]
    chats = {}
    try:
        for m in a.models.split(","):
            chats[m] = _chat(a, res, ledger, m)
        ip = socket.gethostbyname(p.host)
        tcp = []
        for _ in range(10):
            t = time.perf_counter()
            s = socket.create_connection((ip, 443), timeout=5)
            tcp.append((time.perf_counter() - t) * 1e3)
            s.close()
        out["tcp_connect_ms"] = sorted(tcp)
        if p.kind == "openai":
            c = next(iter(chats.values()))
            url = f"{p.base}/models"
            H = {"Authorization": f"Bearer {c.key}", **p.headers}
            t = time.perf_counter()
            c.http.get(url, headers=H)
            out["cold_get_ms"] = (time.perf_counter() - t) * 1e3
            g = []
            for _ in range(15):
                t = time.perf_counter()
                c.http.get(url, headers=H)
                g.append((time.perf_counter() - t) * 1e3)
            out["warm_get_models_ms"] = sorted(g)
        for m, chat in chats.items():
            o = opts_for(a.provider, m)
            chat.call([{"text": "Reply with exactly `wait`."}], o.get("max_tokens"), o)
            rs = [chat.call([{"text": "Reply with exactly `wait`."}], o.get("max_tokens"), o) for _ in range(12)]
            out[f"text_only_{m}"] = {k: statistics.median(float(r[k]) for r in rs if r.get(k))
                                     for k in ("ttfb", "ttft", "t_done") if any(r.get(k) for r in rs)}
            res.model(a.provider, m, options=o)
    except SpendCapReached as e:
        res.note(str(e))
    finally:
        for c in chats.values():
            c.close()
    print(json.dumps(out, indent=1, default=str)[:2000])
    res.save(ledger)


def add_parser(sub):
    p = sub.add_parser("hosted", help="(b) hosted reaction: per-request calls and realtime sessions, spend-capped")
    s = p.add_subparsers(dest="sub", required=True)

    def common(q, realtime=False):
        q.add_argument("--provider", default="openai", choices=[k for k, v in PROVIDERS.items() if v.kind != "mlx"])
        q.add_argument("--max-spend", type=float, default=0.25, help="USD for this run (default 0.25)")
        q.add_argument("--allow-inspected", action="append", default=[], metavar="HOST")
        q.add_argument("--price", help="IN,OUT USD per 1M tokens when the kit does not know the model's price")
        q.add_argument("--rpm", type=float, help="requests per minute (OpenRouter :free models: 20 by default)")
        q.add_argument("--max-calls", type=int, help="stop after this many requests (OpenRouter free tier: 50 a day)")
        q.add_argument("--max-tokens", type=int, default=16 if realtime else None)
        q.add_argument("--out")
        q.add_argument("--tag")

    q = s.add_parser("timing", help="latency distribution per model and frame size")
    common(q)
    q.add_argument("--models", required=True, help="comma list")
    q.add_argument("--sizes", default="512,256,128")
    q.add_argument("--n", type=int, default=24)
    q.set_defaults(fn=cmd_timing)
    q = s.add_parser("sim", help="simulated reaction test over per-request calls")
    common(q)
    q.add_argument("--model", required=True)
    q.add_argument("--size", type=int, default=128)
    q.add_argument("--trials", type=int, default=20)
    q.add_argument("--k", type=int, default=1, help="requests in flight")
    q.add_argument("--stagger", type=float, default=0, help="ms between request starts when k > 1")
    q.set_defaults(fn=cmd_sim)
    q = s.add_parser("realtime", help="OpenAI Realtime: decision latency over one socket")
    common(q, realtime=True)
    q.add_argument("--model", default="gpt-realtime-2.1-mini")
    q.add_argument("--sizes", default="512,256,128")
    q.add_argument("--n", type=int, default=24)
    q.set_defaults(fn=cmd_realtime)
    q = s.add_parser("realtime-sim", help="the reaction simulation over k Realtime sockets")
    common(q, realtime=True)
    q.add_argument("--model", default="gpt-realtime-2.1-mini")
    q.add_argument("--size", type=int, default=256)
    q.add_argument("--trials", type=int, default=15)
    q.add_argument("--k", type=int, default=1)
    q.set_defaults(fn=cmd_realtime_sim)
    q = s.add_parser("floor", help="network and per-request floor")
    common(q)
    q.add_argument("--models", default="gpt-4.1-mini")
    q.set_defaults(fn=cmd_floor)
