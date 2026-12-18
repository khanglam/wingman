"""Print the README tables from the jsonl files in this folder. usage: make_tables.py (from the results folder)"""
import json, os


def rows(name):
    return [json.loads(l) for l in open(name)] if os.path.exists(name) else []


def mp(s, k="med"):
    return f"{s['med']:.0f} / {s['p90']:.0f}" if s else "-"


print("## Token split\n\n| Request | Prompt tokens | Prompt read ms |\n|---|---|---|")
for r in rows("tokens_split.jsonl"):
    print(f"| {r['name']} | {r['prompt_tokens']} | {r['srv_prompt_ms']:.0f} |")

print("\n## Switch cost\n")
summ = next((r["summary"] for r in rows("switch_cost.jsonl") if r.get("case") == "summary"), {})
for case, d in summ.items():
    print(f"- {case}: " + ", ".join(f"{k} {v['med']:.2f} (min {v['min']:.2f}, max {v['max']:.2f})"
                                   for k, v in d.items() if v))

print("\n## Planner step, local\n\n| Tag | Kind | TTFT med / p90 ms | Total med / p90 ms | Prompt tok | Out tok med | "
      "Check line first | Load |\n|---|---|---|---|---|---|---|---|")
for r in rows("planner_step_local.jsonl"):
    print(f"| {r['tag']} | {r['kind']} | {mp(r['ttft_ms'])} | {mp(r['total_ms'])} | {r['prompt_tokens']['med']:.0f} | "
          f"{r['out_tokens']['med']:.0f} | {r['valid_first_line']}/{r['n']} | {r['load_start']} |")

print("\n## Context fit\n\n| num_ctx | Phase | Ollama size | Free % before / min | Swap before / peak / after GB | "
      "Swapped out GB | Decision med / p90 ms | Step TTFT med / p90 | Step total med / p90 | Decode tok/s | "
      "Holo med / p90 ms (n) | Load before |\n|---|---|---|---|---|---|---|---|---|---|---|---|")
for r in rows("ctx_fit.jsonl"):
    b, a = r["mem_before"], r["mem_after"]
    size = " ".join(a["ollama_ps"][0].split()[2:4]) if a["ollama_ps"] else "-"
    h = r.get("reactive_decide")
    hs = f"{h['med']:.0f} / {h['p90']:.0f} ({h['n']})" if h and h.get("med") else ("idle" if r["phase"] == "+idle" else "-")
    d = r["decide"]
    print(f"| {r['num_ctx']} | {r['phase']} | {size} | {b['mem_free_pct']} / {r['min_free_pct']} | "
          f"{b['swap_used_gb']} / {r['peak_swap_gb']} / {a['swap_used_gb']} | {r['swapped_out_gb']} | "
          f"{d['total_med']:.0f} / {d['total_p90']:.0f} | {mp(r['step']['ttft_ms'])} | {mp(r['step']['total_ms'])} | "
          f"{r['speed']['decode_tok_s_med']:.1f} | {hs} | {b['load'].split()[0]} |")

print("\n## Decide set\n\n| Model | Kinds /106 | triage15 | long24 | told16 | owner | Calls | Sec med / p90 | "
      "USD per case | USD total |\n|---|---|---|---|---|---|---|---|---|---|")
for f in ("decide_local.jsonl", "decide_hosted.jsonl"):
    for r in rows(f):
        s = r["summary"]
        print(f"| {s['model']} | {s['kinds']} | {s['triage15']} | {s['long24']} | {s['told16']} | {s['owner']} | "
              f"{s['calls']} | {s['sec_med']:.2f} / {s['sec_p90']:.2f} | {s['usd_per_case']:.6f} | {s['usd_total']:.4f} |")

print("\n## Planner step, hosted\n\n| Model | Kind | TTFT med / p90 ms | Total med / p90 ms | Prompt / cached tok med | "
      "Out tok med | Check line first | USD per step | USD/h at 3 s | USD/h at 10 s |\n|---|---|---|---|---|---|---|---|---|---|")
for r in rows("planner_step_hosted.jsonl"):
    print(f"| {r['model']} | {r['kind']} | {mp(r['ttft_ms'])} | {mp(r['total_ms'])} | {r['prompt_tokens']['med']:.0f} / "
          f"{r['cached_tokens']['med']:.0f} | {r['out_tokens']['med']:.0f} | {r['valid_first_line']}/{r['n']} | "
          f"{r['usd_per_step']:.6f} | {r['usd_per_hour_3s']:.3f} | {r['usd_per_hour_10s']:.3f} |")
