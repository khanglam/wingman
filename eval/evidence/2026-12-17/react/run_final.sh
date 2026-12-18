#!/bin/bash
# Final reaction runs: 30 trials per run, switch delay U(2,5) s (as the real test), 3 rounds interleaved in time.
cd "$(dirname "$0")"
export HF_HOME=$PWD/hf HF_HUB_OFFLINE=1
OUT=results/react_final.jsonl
PY=.venv/bin/python
run() { PROMPT=$1 BACKEND=$2 $PY react_sim.py "$3" "$4" "$5" 30 $OUT "$6" 2.0 5.0 2>&1 | grep '^{' ; }
L=mlx-community/LFM2.5-VL-450M-8bit; H4=mlx-community/Holo-3.1-4B-4bit
for round in 1 2 3; do
  echo "ROUND $round $(date +%T) $(uptime | sed 's/.*averages://')"; ollama ps | tail -n +2
  run p0 mlx $L logit 256 x
  run p0 mlx $L prefix 256 gate
  run p0 mlx $H4 prefix crop64 x
  run p0 mlx $H4 prefix 256 gate
  NPOOL=1500 run p0 ollama minicpm-v4.6 logprob crop64 x
  NPOOL=1000 OLLAMA_NUM_CTX=16384 run p0 ollama qwen4:35b-a3b-q4_K_M logprob crop64 x
done
echo FINAL_DONE
