#!/bin/bash
# Offline reaction and pointing tests on generated frames, M5 32 GB. Ollama models unloaded first (none resident).
# Mirrors evidence/2026-12-17/react/run_final.sh (30 trials, switch delay U(2,5) s) and the pointing track (d).
# Frame gating: as named per run ('gate' = ON, 'x' = OFF). Engine-drawn marks: OFF except the 'marks' pointing jobs.
set -u
R=$(cd "$(dirname "$0")/.." && pwd)
E=$(cd "$R/../../evidence/2026-12-17" && pwd)
export HF_HUB_OFFLINE=1
PY=python
L=mlx-community/LFM2.5-VL-450M-8bit; H4=mlx-community/Holo-3.1-4B-4bit; OF=exla-ai/offstage-macos-ground-v2-4b-mlx-8bit
mkdir -p "$R/react" "$R/pointing"
for m in $(ollama ps | tail -n +2 | awk '{print $1}'); do ollama stop "$m"; done
echo "START $(date +%T) $(uptime | sed 's/.*averages://')"; ollama ps
# 1. per-decision latency, 25 decisions per cell (5 reps x 5 states), byte-unique frames
for spec in "$L logit,prefix,gen 256,crop64" "$H4 prefix,logit,gen crop64,256" "$OF prefix 256"; do
  set -- $spec; PROMPT=p0 $PY "$E/react/bench_decide.py" "$1" "$2" "$3" 5 "$R/react/decide.jsonl" 2>&1 | grep -v -i warning
done
# 2. reaction loop, 30 trials per run, 2 rounds
run() { PROMPT=$1 BACKEND=$2 $PY "$E/react/react_sim.py" "$3" "$4" "$5" 30 "$R/react/react_final.jsonl" "$6" 2.0 5.0 2>&1 | grep '^{' ; }
for round in 1 2; do
  echo "ROUND $round $(date +%T) $(uptime | sed 's/.*averages://')"
  run p0 mlx $L logit 256 x
  run p0 mlx $L prefix 256 gate
  run p0 mlx $H4 prefix crop64 x
  run p0 mlx $H4 prefix 256 gate
done
$PY "$E/react/analyze.py" "$R/react/react_final.jsonl" | tee "$R/react/react_table.txt"
# 3. robustness
PROMPT=p0 $PY "$E/react/robust.py" $H4 prefix crop64 "$R/react/robust.jsonl" 2>&1 | grep -v -i warning
PROMPT=p0 $PY "$E/react/robust.py" $L logit 256 "$R/react/robust.jsonl" 2>&1 | grep -v -i warning
# 4. pointing (d): local grounding models on pointeval's seeded scenes
$PY "$R/scripts/run_dground.py" "$R/pointing" holo4b aim:raw:768 aim:marks:768 --n 80
$PY "$R/scripts/run_dground.py" "$R/pointing" holo4b chimp:raw:768 chimp:marks:768 seq:hybgt:512 --n 40
$PY "$R/scripts/run_dground.py" "$R/pointing" offstage aim:raw:512 aim:raw:768 --n 80
$PY "$R/scripts/run_dground.py" "$R/pointing" offstage chimp:raw:768 seq:hybgt:512 --n 40
$PY "$R/scripts/run_dground.py" "$R/pointing" --report
echo "DONE $(date +%T) $(uptime | sed 's/.*averages://')"
