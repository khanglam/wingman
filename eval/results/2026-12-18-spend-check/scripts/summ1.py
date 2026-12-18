import os
import json
d = json.load(open(os.environ.get("SPENDCHECK_DIR", "/tmp/spendcheck") + "/out/check1.json"))
for k, v in d.items():
    if not isinstance(v, dict):
        print(k, v); continue
    rows = v["rows"]
    L = sum(r["ledger"] for r in rows); P = sum(r["usage_price"] or 0 for r in rows)
    C = sum(r["usage_cost"] or 0 for r in rows); G = sum(r.get("gen_cost") or 0 for r in rows)
    ratios_p = [r["ledger"] / r["usage_price"] for r in rows if r["usage_price"]]
    ratios_c = [r["ledger"] / r["usage_cost"] for r in rows if r.get("usage_cost")]
    ratios_g = [r["ledger"] / r["gen_cost"] for r in rows if r.get("gen_cost")]
    under = [ (r["i"], r["ledger"], r.get("usage_cost"), r.get("gen_cost"), r.get("gen_provider")) for r in rows
              if (r.get("usage_cost") and r["ledger"] < r["usage_cost"] - 1e-9) or (r["usage_price"] and r["ledger"] < r["usage_price"] - 1e-9)]
    provs = {}
    for r in rows: provs[r.get("gen_provider")] = provs.get(r.get("gen_provider"), 0) + 1
    print(k, "n", len(rows), "sent", v["sent"], f"ledger {L:.7f} list {P:.7f} usage.cost {C:.7f} gen {G:.7f}",
          f"L/list {L/P:.4f}" if P else "", f"L/cost {L/C:.4f}" if C else "", f"L/gen {L/G:.4f}" if G else "",
          "per-call L/list min/max", (round(min(ratios_p),4), round(max(ratios_p),4)) if ratios_p else None,
          "L/cost min/max", (round(min(ratios_c),4), round(max(ratios_c),4)) if ratios_c else None,
          "L/gen min/max", (round(min(ratios_g),4), round(max(ratios_g),4)) if ratios_g else None,
          "estimated", sum(r["estimated"] for r in rows), "cached", sum(r["cached"] or 0 for r in rows),
          "reasoning", sum(r["reasoning"] or 0 for r in rows), "providers", provs, "under", under,
          "tin", sum(r['tin'] or 0 for r in rows), "tout", sum(r['tout'] or 0 for r in rows))
