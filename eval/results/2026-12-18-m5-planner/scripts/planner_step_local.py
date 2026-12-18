"""A3b: time per realistic Planner step on the local qwen3-vl 30B (Ollama), from the fake page in planner_prompt.py.

Kinds (20 trials each, after one warm-up step of the same kind that is not recorded):
  cold     nothing reusable (nonce at the start of the system prompt)
  newpage  system + stable reused; the page (element lines) and what it did changed
  tail     system + stable + page reused; only what it did and its plan changed
Each trial: one /api/chat call, temperature 0, think off, num_predict 256 (the reply is the check line plus
actions), keep_alive 15m. Reported: client time to first token (~ prompt reading) and total, Ollama's prompt tokens
and prompt_eval_count (tokens actually read: a cached prefix is not counted), output tokens. No screenshot: frame
gating and marks not applicable. The real client also sends a one-off "prime" request when the stable part changes
(models.OllamaClient._prefix_request); it is not in these numbers.
usage: planner_step_local.py OUT.jsonl [--num-ctx 16384] [--n 20] [--tag x]
"""
import argparse, json
from common import BIG, chat, summ, writer, load_avg, snapshot
from planner_prompt import messages

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--num-ctx", type=int, default=16384)
ap.add_argument("--n", type=int, default=20)
ap.add_argument("--tag", default="")
ap.add_argument("--kinds", default="cold,newpage,tail")
a = ap.parse_args()
rec = writer(a.out)


def valid_first_line(text):
    first = next((l for l in text.splitlines() if l.strip()), "")
    try:
        return "check" in json.loads(first)
    except Exception:
        return False


chat([{"role": "user", "content": "hi"}], num_ctx=a.num_ctx, num_predict=1)  # make sure it is loaded
for kind in a.kinds.split(","):
    chat(messages(kind, 999), num_ctx=a.num_ctx, num_predict=256)  # warm-up, not recorded
    rows = []
    l0 = load_avg()
    for i in range(a.n):
        r = chat(messages(kind, i), num_ctx=a.num_ctx, num_predict=256)
        r["valid"] = valid_first_line(r["text"])
        rows.append(r)
    summary = dict(tag=a.tag, model=BIG, num_ctx=a.num_ctx, kind=kind, n=a.n, load_start=l0, load_end=load_avg(),
                   ttft_ms=summ([r["ttft_ms"] for r in rows]), total_ms=summ([r["total_ms"] for r in rows]),
                   srv_prompt_ms=summ([r["srv_prompt_ms"] for r in rows]),
                   prompt_tokens=summ([r["prompt_tokens"] for r in rows]),
                   out_tokens=summ([r["out_tokens"] for r in rows]),
                   valid_first_line=sum(r["valid"] for r in rows), example=rows[0]["text"][:400],
                   ollama_ps=snapshot()["ollama_ps"])
    rec(**summary)
    print(json.dumps(summary), flush=True)
