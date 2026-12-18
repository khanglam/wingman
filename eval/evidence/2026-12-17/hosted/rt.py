"""Realtime API (WebSocket) decision latency. Usage: rt.py MODEL N SIZE[,SIZE]  -> raw_realtime.jsonl"""
import sys, json, time, asyncio
sys.path.insert(0, "/private/tmp/claude-502/s/031750170331/scratchpad/hosted")
import benchlib as b
import websockets
from wingman import secrets

MODEL = sys.argv[1]
N = int(sys.argv[2])
SIZES = [int(s) for s in sys.argv[3].split(",")]
MAXTOK = int(sys.argv[4]) if len(sys.argv) > 4 else 16
REASON = {"reasoning": {"effort": "minimal"}} if "2.1" in MODEL else {}


async def main():
    key = secrets.get("openai")
    url = f"wss://api.openai.com/v1/realtime?model={MODEL}"
    t0 = time.perf_counter()
    out = open(b.D + "raw_realtime.jsonl", "a")
    try:
        ws = await websockets.connect(url, additional_headers={"Authorization": f"Bearer {key}"}, max_size=2**24)
    except Exception as e:
        print("connect failed:", type(e).__name__, str(e)[:200]); return
    t_conn = (time.perf_counter() - t0) * 1000
    ev = json.loads(await ws.recv())
    print("first event", ev.get("type"), "connect ms", round(t_conn))
    await ws.send(json.dumps({"type": "session.update", "session": {
        "type": "realtime", "output_modalities": ["text"], "instructions": b.PROMPT, **REASON}}))
    while True:
        ev = json.loads(await ws.recv())
        if ev["type"] in ("session.updated", "error"):
            print(ev["type"], json.dumps(ev.get("error", ""))[:300]); break
    mode = "oob"
    first = True
    for size in SIZES:
        for i in range(N):
            st = b.STATES[i % 4]
            content = [{"type": "input_image", "image_url": b.data_url(st, size)},
                       {"type": "input_text", "text": b.PROMPT}]
            r = {"model": MODEL, "route": "realtime-ws", "state": st, "size": size, "cold": first, "connect_ms": t_conn if first else None}
            first = False
            ts = time.perf_counter()
            if mode == "oob":
                await ws.send(json.dumps({"type": "response.create", "response": {
                    "conversation": "none", "output_modalities": ["text"], "max_output_tokens": MAXTOK, **REASON,
                    "input": [{"type": "message", "role": "user", "content": content}]}}))
            else:
                await ws.send(json.dumps({"type": "conversation.item.create", "item": {"type": "message", "role": "user", "content": content}}))
                await ws.send(json.dumps({"type": "response.create", "response": {"output_modalities": ["text"], "max_output_tokens": 3}}))
            text = ""
            while True:
                ev = json.loads(await ws.recv())
                t = ev["type"]
                if t == "response.output_text.delta":
                    if "ttft" not in r:
                        r["ttft"] = (time.perf_counter() - ts) * 1000
                    text += ev.get("delta", "")
                    if "click" in text.lower() and "t_click" not in r:
                        r["t_click"] = (time.perf_counter() - ts) * 1000
                elif t == "response.created" and "ttfb" not in r:
                    r["ttfb"] = (time.perf_counter() - ts) * 1000
                elif t == "error":
                    r["error"] = json.dumps(ev.get("error"))[:300]
                    print("ERR", r["error"]); break
                elif t == "response.done":
                    r["t_done"] = (time.perf_counter() - ts) * 1000
                    resp = ev["response"]
                    u = resp.get("usage") or {}
                    r["tin"] = u.get("input_tokens", 0); r["tout"] = u.get("output_tokens", 0)
                    r["usage"] = u
                    r["status"] = resp.get("status"); r["status_details"] = resp.get("status_details")
                    break
            r["text"] = text
            if "tin" in r:
                r["cost"] = b.charge("openai", MODEL, r["tin"], r["tout"])
            tt = text.strip().strip("`").lower()
            r["answer"] = "click" if tt.startswith("click") else ("wait" if tt.startswith("wait") else tt)
            r["correct"] = r["answer"] == b.expected(st)
            out.write(json.dumps(r) + "\n"); out.flush()
            print(size, st, repr(text), round(r.get("ttft", -1)), round(r.get("t_done", -1)), r.get("tin"), r.get("tout"), flush=True)
            if r.get("error"):
                return
    await ws.close()
    print("spent", b.spent())

asyncio.run(main())
