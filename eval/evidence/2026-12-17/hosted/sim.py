"""Simulated reaction test. Usage: sim.py MODEL SIZE TRIALS [K_INFLIGHT STAGGER_MS]  -> raw_sim.jsonl
Frame source: red until a random switch moment (1.0-3.0 s after trial start), then green.
The frame a request carries is the state at the instant the request is sent (capture assumed instant).
Reaction = (time the 'click' text arrives) - (switch moment) + 25 ms fixed for capture and click delivery."""
import sys, json, time, random, threading
sys.path.insert(0, "/private/tmp/claude-502/s/031750170331/scratchpad/hosted")
import benchlib as b
from wingman import secrets

MODEL, SIZE, TRIALS = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
K = int(sys.argv[4]) if len(sys.argv) > 4 else 1
STAGGER = float(sys.argv[5]) if len(sys.argv) > 5 else 0
OPTS = {"gpt-4o-mini": {"max_tokens": 2, "temperature": 0, "detail": "low"},
        "gpt-4.1-mini": {"max_tokens": 2, "temperature": 0}}.get(MODEL, {"max_tokens": 16, "reasoning_effort": "none", "temperature": 0})
key = secrets.get("openai")
client = b.make_client()
out = open(b.D + "raw_sim.jsonl", "a")
rng = random.Random(1217)
# warm the connection(s)
for _ in range(max(1, K)):
    b.call(client, key, MODEL, "blue", SIZE, OPTS)

for trial in range(TRIALS):
    t_start = time.perf_counter()
    t_switch = t_start + rng.uniform(1.0, 3.0)
    lock = threading.Lock()
    res = {"click_at": None, "false_click": False, "calls": 0, "cost": 0.0, "frames_after_switch": 0}
    done = threading.Event()

    def one():
        ts = time.perf_counter()
        st = "green" if ts >= t_switch else "red"
        r = b.call(client, key, MODEL, st, SIZE, OPTS)
        with lock:
            res["calls"] += 1
            res["cost"] += r.get("cost", 0.0)
            if st == "green":
                res["frames_after_switch"] += 1
            if r.get("answer") == "click" and not done.is_set():
                if st == "red":
                    res["false_click"] = True
                else:
                    res["click_at"] = ts + r["t_click"] / 1000
                done.set()

    deadline = t_switch + 8
    if K == 1:
        while not done.is_set() and time.perf_counter() < deadline:
            one()
    else:
        threads = []
        while not done.is_set() and time.perf_counter() < deadline:
            th = threading.Thread(target=one); th.start(); threads.append(th)
            threads = [t for t in threads if t.is_alive()]
            done.wait(STAGGER / 1000)
            while len([t for t in threads if t.is_alive()]) >= K and not done.is_set():
                done.wait(0.005)
        for th in threads:
            th.join()
    rec = {"model": MODEL, "size": SIZE, "k": K, "stagger_ms": STAGGER, "trial": trial,
           "false_click": res["false_click"], "calls": res["calls"], "cost": res["cost"],
           "reaction_ms": ((res["click_at"] - t_switch) * 1000 + b.CAPTURE_CLICK_MS) if res["click_at"] else None}
    out.write(json.dumps(rec) + "\n"); out.flush()
    print(trial, rec["reaction_ms"] and round(rec["reaction_ms"]), "FALSE" if rec["false_click"] else "", rec["calls"], flush=True)
    time.sleep(0.3)
print("spent", b.spent())
