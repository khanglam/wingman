# eval/

The model-evaluation kit and its evidence. The guide (what each test measures, how to run it on a new Mac, the
results so far, the decisions, what is not tested yet) is [docs/model-evaluation.md](../docs/model-evaluation.md).

```
eval/
  kit/                   the kit: uv run python -m eval.kit --help
    common.py            machine record, dated result file, the run's limit over Wingman's spend ledger
    providers.py         one streamed call per provider; TLS-inspection guard; keys from the Keychain or env
    privacy.py           hosted calls carry only synthetic or recorded-for-eval inputs; run logs stay local
    frames.py            synthetic reaction frames (local 1280x800 page, hosted 512 px box)
    react_local.py       (a) local reaction: decide, sim, robust, rolling, breakdown
    hosted.py            (b) hosted reaction: timing, sim, realtime, realtime-sim, floor
    pointing.py          (c) pointing: frames, run, report
    decide_set.py        (d) the decision prompt regression set
    wrappers.py          (e) page (scripts/reactive_bench.py), (f) first-action (scripts/*_first_action.py)
    planner.py           (g) Planner step on a synthetic page; Planner fit (wraps results/2026-12-1[78]-m5*/scripts)
    replay.py            (h) recorded Planner prompts on the local Planner (wraps results/2026-12-18-uat-1-fixes)
  tests/                 unit tests with fake transports: uv run pytest eval/tests
  results/<date>/        one JSON file per run (created by the kit)
  results/2026-12-1*/    the M5 measurements: README, raw lines, scripts (the record; do not edit)
  evidence/2026-12-17/   the scripts and summaries behind the first decisions (raw results not kept; do not edit)
```

Why a directory and not `wingman bench models`: the kit must not change the product. It carries optional
dependencies the app does not need (mlx-vlm, scipy for set-of-marks detection, websockets for realtime sessions),
synthetic frame generators and evidence, and it only reads from `src/` (`wingman.secrets`, `wingman.net`,
`wingman.decide`, `wingman.live.spend`). `wingman bench` stays the product's task benchmark.

Safety: every hosted test refuses a host whose HTTPS is inspected unless run with `--allow-inspected HOST`, refuses
any host listed in `WINGMAN_EVAL_BLOCKED_HOSTS` before connecting, reads keys only from the Keychain
(`wingman.secrets`) or an environment variable, goes through Wingman's spend ledger (the owner's hourly and daily
caps, `~/.wingman/spend.json`), stops at its own `--max-spend` (default $0.25) and `--max-calls`, and sends only
synthetic or recorded-for-eval inputs (never a live screen capture, never anything from `~/.wingman/runs`).
