import json, glob, os
SC = os.environ.get("SPENDCHECK_DIR", "/tmp/spendcheck")
O = SC + "/out/"
files = {}
for f in sorted(glob.glob(SC + "/home/*/spend.json*")):
    try:
        d = json.load(open(f)); files[f.split("/home/")[1]] = sum(r["total"] for r in d["runs"].values())
    except Exception:
        files[f.split("/home/")[1]] = "unreadable (corrupted on purpose)"
for k, v in files.items(): print(k, v)
num = sum(v for v in files.values() if isinstance(v, float))
print("all scratch ledger files total", num)
oa = or_ = 0.0
# c1 (incl. smoke 2 calls/model)
c1 = json.load(open(O + "check1.json"))
oa += 0.0001844; or_ += 5.538e-05 + 4.65e-05
for n, v in c1.items():
    if isinstance(v, dict):
        s = sum(r["ledger"] for r in v["rows"]); oa += s if "oa" in n else 0; or_ += s if "or" in n else 0
c2 = json.load(open(O + "check2.json"))
for n, rows in c2.items():
    if isinstance(rows, list):
        s = sum(r["ledger_no_usage"] + r["paired_real"] for r in rows); oa += s if "oa" in n else 0; or_ += s if "or" in n else 0
c3 = json.load(open(O + "check3.json"))
for n, rows in c3.items():
    if isinstance(rows, list):
        s = sum(r["ledger"] for r in rows); oa += s if "oa" in n else 0; or_ += s if "or" in n else 0
c5 = json.load(open(O + "check5.json"))
for n, v in c5.items():
    if isinstance(v, dict):
        s = sum(r["ledger"] for r in v["rows"]); oa += s if "oa" in n else 0; or_ += s if "or" in n else 0
for h in ("c4-oa", "c4-par-oa"): oa += files[h + "/spend.json"]
for h in ("c4-or", "c4-par-or", "c4-par-or2", "fc-in-remove/spend.json", "fc-removed", "c6"):
    or_ += files[h if h.endswith(".json") else h + "/spend.json"]
print("ledger charged: openai", round(oa, 6), "openrouter", round(or_, 6), "sum", round(oa + or_, 6))
b = json.load(open(SC + "/budget.json"))
print("own budget (Tee; cancels/no-usage at worst case): openai", round(b["openai"], 6), "openrouter", round(b["openrouter"], 6))
