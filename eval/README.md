# eval/

The model-evaluation kit and its evidence. The guide (what each test measures, how to run it on a new Mac, the
results so far, the decisions, what is not tested yet) is [docs/model-evaluation.md](../docs/model-evaluation.md).

```
eval/
  kit/                   the kit: uv run python -m eval.kit --help
    common.py            machine record, dated result file, spend cap
    providers.py         one streamed call per provider; TLS-inspection guard; keys from the Keychain or env
    frames.py            synthetic reaction frames (local 1280x800 page, hosted 512 px box)
    react_local.py       (a) local reaction: decide, sim, robust, rolling, breakdown
    hosted.py            (b) hosted reaction: timing, sim, realtime, realtime-sim, floor
    pointing.py          (c) pointing: frames, run, report
    decide_set.py        (d) the decision prompt regression set
    wrappers.py          (e) page (scripts/reactive_bench.py), (f) first-action (scripts/*_first_action.py)
  tests/                 unit tests with fake transports: uv run pytest eval/tests
  results/<date>/        one JSON file per run (created by the kit)
  evidence/2026-12-17/   the untouched scripts and raw results behind the first decisions (do not edit)
```

Why a directory and not `wingman bench models`: the kit must not change the product. It carries optional
dependencies the app does not need (mlx-vlm, scipy for set-of-marks detection, websockets for realtime sessions),
synthetic frame generators and evidence, and it only reads from `src/` (`wingman.secrets`, `wingman.net`,
`wingman.decide`). `wingman bench` stays the product's task benchmark.

Safety: every hosted test refuses a host whose HTTPS is inspected unless run with `--allow-inspected HOST`, refuses
any host listed in `WINGMAN_EVAL_BLOCKED_HOSTS` before connecting, reads keys only from the Keychain
(`wingman.secrets`) or an environment variable, and stops at `--max-spend` (default $0.25).
