# Harness after cleanup areas a–c, 2026-12-18 (compare: ../2026-12-18-baseline)

| measure | baseline | after |
|---|---|---|
| src lines | 39,118 | 39,037 (+133 / −214) |
| files over 800 lines | 15 | 15 (no file split: area d not approved) |
| vulture ≥60% (excluding Cocoa/HTTP names) | 145 (88) | 122 (65) |
| unit tests | 3025, 148 s | 3025, 152 s plain; 27 s with `-n auto` |

| area | kept? | net src | what |
|---|---|---|---|
| a dead code | kept | −122 | vulture findings; the gate's test-only `_bare_run` (tests start a task) |
| b2 stuck | kept | −2 | four detectors shared one ladder step; they watch different states, so thresholds stay |
| b1 windows | kept | +23 | whose a window or tab is: one block on WorkingWindow (was decided in five places); page-opening paths are not duplicates |
| c rules | kept | +20 | 21 Planner rules classified (rules.md), kept by default for a cheaper Planner; each logs `e:rule_fired`; the in-reply repeat dropper no longer drops keys, scrolls, typing into the focus (runs 104655, 112345); dead guidance fields out |

Real scenarios before/after (pinned models, eval/golden.py): not run yet.
