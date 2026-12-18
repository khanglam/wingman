"""In one process: the record changes under a running ledger. usage: corrupt|remove HOME"""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import harness as H
what, home = sys.argv[1], sys.argv[2]
H.setup(home)
from wingman.config import load_settings
from wingman.live import spend
from wingman.models import make_client
s = load_settings(); s.spend_hourly_cap, s.spend_soft_target, s.spend_daily_cap = 0.02, 0.01, 0.03
L = spend.configure(s); prof = s.profile("t-or-gemini"); tee = H.Tee(); c = make_client(prof, transport=tee)
res = {"what": what, "start_day": L.today(), "start_hour": L.last_hour()}
if what == "corrupt":
    L.path.write_text("{not json")
elif what == "remove":
    os.remove(L.path)
try:
    c.complete("You are a helpful assistant.", "Say hello in five words.", max_tokens=int(os.environ.get("MT", "20")))
    res["result"] = "sent"
except spend.CapReached as e:
    res["result"] = "refused"; res["cap"] = e.cap; res["line"] = str(e)
res["sent"] = tee.sent; res["file_exists_after"] = L.path.exists()
if L.path.exists():
    try:
        d = json.loads(L.path.read_text()); res["file_runs_after"] = len(d["runs"]); res["file_total_after"] = sum(r["total"] for r in d["runs"].values())
    except Exception as e:
        res["file_after"] = "unreadable"
print(json.dumps(res))
