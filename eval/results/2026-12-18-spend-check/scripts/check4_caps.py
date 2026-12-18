"""Check 4: caps hourly $0.02, daily $0.03 on a scratch ledger.
usage: check4_caps.py MODE PROFILE HOME [THREADS]
  loop     calls until refused, then 3 more attempts (each must be refused with nothing sent)
  restart  a fresh process: one attempt (must be refused, nothing sent)
  parallel THREADS threads each calling until refused (start together with another process: START file)
  probe    one attempt, reporting what happens (used after corrupting / removing the record)
Prints one JSON line."""
import json, os, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
mode, pname, home = sys.argv[1], sys.argv[2], sys.argv[3]
threads = int(sys.argv[4]) if len(sys.argv) > 4 else 1
H.setup(home)
from wingman.config import load_settings
from wingman.live import spend
from wingman.models import make_client

settings = load_settings()
settings.spend_hourly_cap, settings.spend_soft_target, settings.spend_daily_cap = tuple(float(x) for x in os.environ.get("CAPS", "0.02,0.01,0.03").split(","))
L = spend.configure(settings)
assert str(L.path).startswith(str(H.SC))
prof = settings.profile(pname)
SYSTEM = "You are a helpful assistant."
PROMPT = "Write a 700-word essay on the history of the printing press."
tee = H.Tee()
res = {"mode": mode, "profile": pname, "pid": os.getpid(), "calls": 0, "refusals": [], "errors": []}
lock = threading.Lock()


def one(client):
    try:
        client.complete(SYSTEM, PROMPT, max_tokens=1000)
        with lock:
            res["calls"] += 1
        return True
    except spend.CapReached as e:
        with lock:
            res["refusals"].append({"cap": e.cap, "line": str(e), "sent_so_far": tee.sent})
        return False
    except H.BudgetStop as e:
        with lock:
            res["errors"].append(f"BudgetStop: {e}")
        return False
    except Exception as e:  # noqa: BLE001
        with lock:
            res["errors"].append(f"{type(e).__name__}: {str(e)[:200]}")
        return False


if mode == "loop":
    c = make_client(prof, transport=tee)
    while one(c):
        pass
    sent_at_refusal = tee.sent
    for _ in range(3):
        one(c)
    res["sent_at_first_refusal"], res["sent_after_3_more"] = sent_at_refusal, tee.sent
elif mode in ("restart", "probe"):
    c = make_client(prof, transport=tee)
    one(c)
elif mode == "parallel":
    start = float(open(H.SC / "START").read())
    while time.time() < start:
        time.sleep(0.005)

    def worker():
        c = make_client(prof, transport=tee)
        while one(c):
            pass
    ts = [threading.Thread(target=worker) for _ in range(threads)]
    [t.start() for t in ts]; [t.join() for t in ts]
res["sent"] = tee.sent
res["reservation_per_call"] = L.estimate(spend.request_tokens(SYSTEM, PROMPT), 1000, prof)
res["max_worst_actual"] = max(L._worst.values()) if L._worst else 0
res["own_total"] = L.total
res["ledger_hour"] = L.last_hour(); res["ledger_day"] = L.today()
res["usage_cost_sum"] = sum((r.get("usage") or {}).get("cost") or 0 for r in tee.records)
res["usage_price_sum"] = sum(H.provider_cost(prof.model, r.get("usage")) or 0 for r in tee.records)
res["broken"] = L.broken
res["notices"] = L.notices
print(json.dumps(res))
