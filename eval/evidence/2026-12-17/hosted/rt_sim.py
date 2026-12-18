"""Simulated reaction test over Realtime WebSocket(s). Usage: rt_sim.py MODEL SIZE TRIALS K MAXTOK -> raw_sim.jsonl
K persistent sockets, each polling back-to-back, started staggered by (warm median / K) so a fresh frame goes out
roughly every median/K ms. Frame = state at send time. Reaction = click text arrival - switch + 25 ms."""
import sys, json, time, random, asyncio
sys.path.insert(0, "/private/tmp/claude-502/s/031750170331/scratchpad/hosted")
import benchlib as b
import websockets
from wingman import secrets

MODEL, SIZE, TRIALS, K, MAXTOK = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
REASON = {"reasoning": {"effort": "minimal"}} if "2.1" in MODEL else {}


async def open_ws(key):
    ws = await websockets.connect(f"wss://api.openai.com/v1/realtime?model={MODEL}",
                                  additional_headers={"Authorization": f"Bearer {key}"}, max_size=2**24)
    await ws.recv()
    await ws.send(json.dumps({"type": "session.update", "session": {"type": "realtime", "output_modalities": ["text"], "instructions": b.PROMPT, **REASON}}))
    while json.loads(await ws.recv())["type"] not in ("session.updated", "error"):
        pass
    return ws


async def decide(ws, st):
    content = [{"type": "input_image", "image_url": b.data_url(st, SIZE)}, {"type": "input_text", "text": b.PROMPT}]
    ts = time.perf_counter()
    await ws.send(json.dumps({"type": "response.create", "response": {"conversation": "none", "output_modalities": ["text"],
                  "max_output_tokens": MAXTOK, **REASON, "input": [{"type": "message", "role": "user", "content": content}]}}))
    text, t_click, cost = "", None, 0.0
    while True:
        ev = json.loads(await ws.recv())
        if ev["type"] == "response.output_text.delta":
            text += ev.get("delta", "")
            if t_click is None and "click" in text.lower():
                t_click = time.perf_counter()
        elif ev["type"] == "response.done":
            u = ev["response"].get("usage") or {}
            cost = b.charge("openai", MODEL, u.get("input_tokens", 0), u.get("output_tokens", 0))
            break
        elif ev["type"] == "error":
            raise RuntimeError(json.dumps(ev.get("error"))[:200])
    if t_click is None and text.strip().lower().startswith("click"):
        t_click = time.perf_counter()
    return ts, t_click, time.perf_counter() - ts, cost


async def main():
    key = secrets.get("openai")
    socks = [await open_ws(key) for _ in range(K)]
    durs = []
    for ws in socks:
        for _ in range(3):
            durs.append((await decide(ws, "blue"))[2])
    med = sorted(durs)[len(durs) // 2]
    stagger = med / K
    out = open(b.D + "raw_sim.jsonl", "a")
    rng = random.Random(1217)
    for trial in range(TRIALS):
        t_start = time.perf_counter()
        t_switch = t_start + rng.uniform(1.0, 3.0)
        res = {"click_at": None, "false": False, "calls": 0, "cost": 0.0}
        stop = asyncio.Event()

        async def worker(i, ws):
            await asyncio.sleep(i * stagger)
            while not stop.is_set() and time.perf_counter() < t_switch + 8:
                st = "green" if time.perf_counter() >= t_switch else "red"
                ts, tc, _, c = await decide(ws, st)
                res["calls"] += 1; res["cost"] += c
                if tc is not None and not stop.is_set():
                    if st == "red":
                        res["false"] = True
                    else:
                        res["click_at"] = tc
                    stop.set()

        await asyncio.gather(*(worker(i, ws) for i, ws in enumerate(socks)))
        rec = {"model": MODEL, "route": "realtime-ws", "size": SIZE, "k": K, "stagger_ms": round(stagger * 1000), "trial": trial,
               "false_click": res["false"], "calls": res["calls"], "cost": res["cost"],
               "reaction_ms": ((res["click_at"] - t_switch) * 1000 + b.CAPTURE_CLICK_MS) if res["click_at"] else None}
        out.write(json.dumps(rec) + "\n"); out.flush()
        print(trial, rec["reaction_ms"] and round(rec["reaction_ms"]), "FALSE" if rec["false_click"] else "", rec["calls"], flush=True)
        await asyncio.sleep(0.3)
    for ws in socks:
        await ws.close()
    print("spent", b.spent())

asyncio.run(main())
