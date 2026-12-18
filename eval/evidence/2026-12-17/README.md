# Evidence, 2026-12-17

Scripts and raw results behind the model decisions taken on 2026-12-17, copied as-is from scratch folders
(which a reboot clears) so nothing is lost. They are tidied into the evaluation kit separately; this folder is
the untouched record. Model weights, virtual environments and anything holding a key are not included.

- `react/`: local reaction test (MLX and Ollama models, synthetic red/green frames, loop designs, robustness).
- `hosted/`: hosted reaction latency (OpenAI per-request and realtime). `probe_or.py` was written for OpenRouter;
  do not run it on a network that inspects openrouter.ai.
- `pointing/`: offline pointing evaluation (gpt-4.1-mini: raw coordinates, grids, coarse-to-fine, marks).
  Only 12 sample frames are kept; `pointeval.py` regenerates the rest from its fixed seeds.
- `decide/`: the decision prompt research (106 cases, prompt versions, results per model).

Machine: Apple M3 Max, macOS 27.2, with qwen4 (35B) loaded in Ollama during most local runs.
