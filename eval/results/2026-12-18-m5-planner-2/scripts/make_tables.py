"""Prints the README tables from the jsonl files in this folder. usage: make_tables.py (from the results folder)"""
import json, os

def rows(p):
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []

print("| Variant | Kind | Check line first | Usable | Bad lines | Off-page labels | Picks cheapest nonstop | Agrees with base | First token med / p90 ms | Total med / p90 ms | Out tokens med | Load | Free % start/end |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for r in rows("check_line.jsonl"):
    print(f"| {r['variant']} | {r['kind']} | {r['check_first']}/20 | {r['usable']}/20 | {r['bad_lines']} | {r['off_page']} | "
          f"{r['picks_best']}/{r['picks']} | {r['agree']}/20 | {r['ttft_ms']['med']:.0f} / {r['ttft_ms']['p90']:.0f} | "
          f"{r['total_ms']['med']:.0f} / {r['total_ms']['p90']:.0f} | {r['out_tokens']['med']:.0f} | "
          f"{r['load_start']} to {r['load_end']} | {r['free_pct'][0]} / {r['free_pct'][1]} |")
print()
print("| Run | Kinds /106 | triage15 | long24 | told16 | owner /3 | Sec per call med / p90 | USD for the set |")
print("|---|---|---|---|---|---|---|---|")
for f in ("decide_local_json.jsonl", "decide_local_schema.jsonl", "decide_local_prefill.jsonl", "decide_hosted.jsonl"):
    for r in rows(f):
        s = r["summary"]
        tag = (("data_collection deny + zdr" if "provider" in s["extra"] else "default routing")
               if f == "decide_hosted.jsonl" else f[len("decide_local_"):-6])
        print(f"| {s['model']} {tag} | {s['kinds']} | {s['triage15']} | {s['long24']} | {s['told16']} | "
              f"{s['owner']} | {s['sec_med']} / {s['sec_p90']} | {s['usd_total']} |")
print()
print("| Routing | Kind | First token med / p90 ms | Total med / p90 ms | Prompt / cached tokens med (max cached) | Out tokens med | Check line first | USD per step | USD/h at 3 s | USD/h at 10 s |")
print("|---|---|---|---|---|---|---|---|---|---|")
for r in rows("planner_step_hosted.jsonl"):
    tag = "data_collection deny + zdr" if "provider" in r["extra"] else "default"
    print(f"| {tag} | {r['kind']} | {r['ttft_ms']['med']:.0f} / {r['ttft_ms']['p90']:.0f} | {r['total_ms']['med']:.0f} / "
          f"{r['total_ms']['p90']:.0f} | {r['prompt_tokens']['med']:.0f} / {r['cached_tokens']['med']:.0f} "
          f"({r['cached_tokens']['max']:.0f}) | {r['out_tokens']['med']:.0f} | {r['valid_first_line']}/20 | "
          f"{r['usd_per_step']:.6f} | {r['usd_per_hour_3s']} | {r['usd_per_hour_10s']} |")
