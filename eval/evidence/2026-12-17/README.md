# Evidence, 2026-12-17

The scripts behind the model decisions taken on 2026-12-17, plus short written summaries. The raw result files,
sample frames and run logs they produced are not kept in the repository: re-run the scripts to produce them again
(the frame generators use fixed seeds). The measured numbers are summarised in `docs/handoff.md` and
`docs/experiments.md`. Model weights, virtual environments and anything holding a key are not included.

- `react/`: local reaction test (MLX and Ollama models, synthetic red/green frames, loop designs, robustness).
- `hosted/`: hosted reaction latency (OpenAI per-request and realtime). `probe_or.py` was written for OpenRouter;
  do not run it on a network that inspects openrouter.ai.
- `pointing/`: offline pointing evaluation (gpt-4.1-mini: raw coordinates, grids, coarse-to-fine, marks).
  `pointeval.py` regenerates its frames from fixed seeds.
- `decide/`: the decision prompt research (106 cases, prompt versions, results per model).

Machine: Apple M3 Max, macOS 27.2, with qwen4 (35B) loaded in Ollama during most local runs.
