#!/bin/sh
# Q3: hosted runs, in order, from eval/results/2026-12-18-m5-planner-2/. Reuses the previous folder's decide_run.py and
# planner_step_hosted.py unchanged. Spend ledger and the $0.50 OpenRouter cap are hosted.py's (SPEND_LEDGER outside the repo).
set -e
P=../2026-12-18-m5-planner/scripts
export SPEND_LEDGER=${SPEND_LEDGER:-/private/tmp/claude-501/s/236303350920/scratchpad/spend2.jsonl}
STRICT='{"temperature": 0, "reasoning": {"enabled": false}, "provider": {"data_collection": "deny", "zdr": true}}'
OPEN='{"temperature": 0, "reasoning": {"enabled": false}}'
uv run python scripts/routing_probe.py routing_probe.jsonl --n 10 --setting strict
uv run python scripts/routing_probe.py routing_probe.jsonl --n 10 --setting none
for X in "$STRICT" "$OPEN"; do
  uv run python $P/decide_run.py decide_hosted.jsonl openrouter qwen/qwen4-35b-a3b --extra "$X"
  uv run python $P/planner_step_hosted.py planner_step_hosted.jsonl openrouter qwen/qwen4-35b-a3b --extra "$X"
done
