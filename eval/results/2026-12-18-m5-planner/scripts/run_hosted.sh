#!/bin/sh
# B5: every hosted run, in order. From eval/results/2026-12-18-m5-planner/. Spend is capped inside hosted.py.
set -e
S=scripts
run() { uv run python $S/decide_run.py decide_hosted.jsonl "$1" "$2" --extra "$3"; uv run python $S/planner_step_hosted.py planner_step_hosted.jsonl "$1" "$2" --extra "$3"; }
run openai gpt-4.1-mini '{"temperature": 0}'
run openai gpt-5.4-mini '{"reasoning_effort": "none"}'
run openrouter qwen/qwen4-35b-a3b '{"temperature": 0, "reasoning": {"enabled": false}}'
run openrouter google/gemini-2.5-flash-lite '{"temperature": 0}'
run openrouter qwen/qwen3-vl-30b-a3b-instruct '{"temperature": 0}'
