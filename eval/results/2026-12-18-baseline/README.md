# Harness baseline, 2026-12-18 (tag harness-baseline-2026-12-18, ebc4dff)

| measure | value |
|---|---|
| src lines (`src/**/*.py`) | 39,118 |
| files over 800 lines | 14: skill_driver 2094, demonstration 1517, popover 1495, lanes 1062, author 1041, engine 1022, world 1005, models 997, place 964, working_window 932, lessons 902, executor 897, engine_frames 846, engine_task 841 |
| vulture ≥60% findings | 145 (6 at 100%); 88 after dropping Cocoa selector / HTTP handler names. List: vulture.txt |
| unit tests | 3025 passed, 82 deselected, 148 s |

vulture cannot parse `actions.py:41` as written (a `# type:` comment); the counts come from a copy with that comment reworded.

Real scenarios: `uv run python eval/golden.py LABEL` (see `--list`). Wickvale baseline = bench labels frozen-1/2/3:
242 s $0.63 win, 156 s $0.72 win, cut off at 320 s $0.87. The other scenarios: not run yet (daily spend cap reached).
