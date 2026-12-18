"""Where the time goes: TCP RTT, warm GET round trip (no model), text-only 1-token completion vs image completion."""
import sys, json, time, socket, statistics
sys.path.insert(0, "/private/tmp/claude-502/s/031750170331/scratchpad/hosted")
import benchlib as b
from wingman import secrets

key = secrets.get("openai")
out = {}
ip = socket.gethostbyname("api.openai.com")
tcp = []
for _ in range(10):
    t = time.perf_counter(); s = socket.create_connection((ip, 443), timeout=5); tcp.append((time.perf_counter() - t) * 1e3); s.close()
out["ip"] = ip
out["tcp_connect_ms"] = sorted(tcp)
c = b.make_client()
H = {"Authorization": f"Bearer {key}"}
t = time.perf_counter(); c.get("https://api.openai.com/v1/models/gpt-6-luna", headers=H); out["cold_get_ms"] = (time.perf_counter() - t) * 1e3
g = []
for _ in range(15):
    t = time.perf_counter(); r = c.get("https://api.openai.com/v1/models/gpt-6-luna", headers=H); g.append((time.perf_counter() - t) * 1e3)
out["warm_get_models_ms"] = sorted(g)
out["resp_headers_sample"] = {k: v for k, v in r.headers.items() if k.lower() in ("server", "cf-ray", "openai-processing-ms", "x-envoy-upstream-service-time")}

# text-only completion (no image) through the same streaming path
def text_call(model, opts):
    bd = {"model": model, "stream": True, "messages": [{"role": "user", "content": "Reply with exactly `wait`."}], "stream_options": {"include_usage": True}}
    bd.update({"max_completion_tokens": opts["max_tokens"]})
    if opts.get("reasoning_effort"): bd["reasoning_effort"] = opts["reasoning_effort"]
    if opts.get("temperature") is not None: bd["temperature"] = opts["temperature"]
    t0 = time.perf_counter(); rr = {}
    with c.stream("POST", b.OAI, json=bd, headers=H) as resp:
        rr["ttfb"] = (time.perf_counter() - t0) * 1e3
        rr["proc_ms"] = resp.headers.get("openai-processing-ms")
        for line in resp.iter_lines():
            if line.startswith("data: ") and line[6:] != "[DONE]":
                ev = json.loads(line[6:])
                if ev.get("usage"):
                    b.charge("openai", model, ev["usage"]["prompt_tokens"], ev["usage"]["completion_tokens"])
                for ch in ev.get("choices", []):
                    if (ch.get("delta") or {}).get("content") and "ttft" not in rr:
                        rr["ttft"] = (time.perf_counter() - t0) * 1e3
    rr["done"] = (time.perf_counter() - t0) * 1e3
    return rr

for m, o in [("gpt-6-luna", {"max_tokens": 16, "reasoning_effort": "none", "temperature": 0}),
             ("gpt-4.1-mini", {"max_tokens": 2, "temperature": 0}),
             ("gpt-5.4-nano", {"max_tokens": 16, "reasoning_effort": "none", "temperature": 0})]:
    text_call(m, o)
    rs = [text_call(m, o) for _ in range(12)]
    out[f"text_only_{m}"] = {k: statistics.median(float(r[k]) for r in rs if r.get(k)) for k in ("ttfb", "ttft", "done", "proc_ms")}
# processing-ms header on image calls
pm = []
for st in b.STATES * 3:
    t0 = time.perf_counter()
    with c.stream("POST", b.OAI, json=b.body("gpt-4.1-mini", st, 128, {"max_tokens": 2, "temperature": 0}), headers=H) as resp:
        p = resp.headers.get("openai-processing-ms")
        for line in resp.iter_lines():
            if line.startswith("data: ") and line[6:] != "[DONE]":
                ev = json.loads(line[6:])
                if ev.get("usage"):
                    b.charge("openai", "gpt-4.1-mini", ev["usage"]["prompt_tokens"], ev["usage"]["completion_tokens"])
    pm.append(((time.perf_counter() - t0) * 1e3, p))
out["image_call_4.1mini_128_total_vs_processing_ms"] = pm
json.dump(out, open(b.D + "floor.json", "w"), indent=1)
print(json.dumps({k: v for k, v in out.items()}, indent=1, default=str)[:3500])
