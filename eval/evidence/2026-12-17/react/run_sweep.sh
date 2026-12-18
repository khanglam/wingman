#!/bin/bash
# Reaction-time sweep, 30 trials per config, switch delay U(1,2) s. Output: results/react_sweep.jsonl
cd "$(dirname "$0")"
export HF_HOME=$PWD/hf HF_HUB_OFFLINE=1
OUT=results/react_sweep.jsonl
PY=.venv/bin/python
run() { # prompt backend repo mode size gate
  PROMPT=$1 BACKEND=$2 $PY react_sim.py "$3" "$4" "$5" 30 $OUT "$6" 1.0 2.0 2>&1 | grep '^{' ; }
L=mlx-community/LFM2.5-VL-450M-8bit; H8=mlx-community/Holo-3.1-0.8B-4bit; H4=mlx-community/Holo-3.1-4B-4bit; OF=exla-ai/offstage-macos-ground-v2-4b-mlx-8bit
run p0 mlx $L logit 256 x; run p0 mlx $L gen 256 x; run p0 mlx $L prefix 256 x; run p0 mlx $L logit crop64 x
run p0 mlx $L logit 512 x; run p0 mlx $L logit full x; run p0 mlx $L logit 256 gate; run p0 mlx $L rolling 256 x
run p2 mlx $H8 logit 256 x; run p2 mlx $H8 prefix 256 x; run p2 mlx $H8 prefix 256 gate
run p0 mlx $H4 logit 256 x; run p0 mlx $H4 gen 256 x; run p0 mlx $H4 prefix 256 x; run p0 mlx $H4 rolling 256 x
run p0 mlx $H4 prefix 256 gate; run p0 mlx $H4 logit 512 x; run p0 mlx $H4 prefix crop64 x
run p0 mlx $OF logit 256 x; run p0 mlx $OF prefix 256 x; run p0 mlx $OF prefix 256 gate
run p0 ollama minicpm-v4.6 logprob crop64 x; run p0 ollama minicpm-v4.6 gen crop64 x; run p0 ollama minicpm-v4.6 logprob 256 x; run p0 ollama minicpm-v4.6 logprob crop64 gate
OLLAMA_NUM_CTX=16384 run p0 ollama qwen4:35b-a3b-q4_K_M logprob crop64 x
OLLAMA_NUM_CTX=16384 run p0 ollama qwen4:35b-a3b-q4_K_M gen crop64 x
OLLAMA_NUM_CTX=16384 run p0 ollama qwen4:35b-a3b-q4_K_M logprob 256 x
OLLAMA_NUM_CTX=16384 run p0 ollama qwen4:35b-a3b-q4_K_M logprob crop64 gate
echo SWEEP_DONE
