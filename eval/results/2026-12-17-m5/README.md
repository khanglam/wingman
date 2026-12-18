# Results, 2026-12-17, Apple M5 with 32 GB

Re-measurement on the new machine of the offline tests in `eval/evidence/2026-12-17/`, and the Planner fit question
from `docs/handoff.md` section 8. Generated frames only: no screen capture, no input posted, no browser, no hosted
model called. Another agent's test run shared the machine, so every timing carries the load average beside it. Apps
open during the runs: IntelliJ, Chrome, Discord, Spotify, Terminal (about 5 GB together).

Frame gating: OFF unless a row says ON. Engine-drawn marks: OFF unless the method says `marks`.

## Planner fit (`scripts/planner_fit.py`, raw lines in `planner_fit.jsonl`)

Decision = the reaction page's red/green frame cut to `crop64`, instruction p0, one-word answer (num_predict 3),
think off, temperature 0, num_ctx 16384 (Wingman's Ollama default), 25 byte-unique frames per phase (Ollama caches
identical images). Qwen3-VL in Ollama turns even the 64x64 crop into 1062 prompt tokens, so the decision time is
nearly all prefill. Decode speed: 5 replies of 256 tokens about a 512-wide frame. Phases ran in order, so swap left
over from one phase is in the next one's starting number.

| Configuration | Ollama size | Free mem | Swap used | Decision median / p90 | Decode tok/s | Prefill tok/s | Load avg (1m) |
|---|---|---|---|---|---|---|---|
| nothing loaded (before 30B) | - | 87% | 3.18 GB | - | - | - | 3.02 |
| qwen3-vl 30B-A3B q4 alone | 20 GB | 12% | 6.81 GB | 3176 / 3246 ms | 50.3 | 302 | 2.94 |
| 30B + Holo-3.1-4B loaded, idle | 20 + 3.1 GB | 9% | 13.31 GB | 3486 / 3651 ms | 46.5 | 269 | 2.29 |
| 30B + Holo deciding in a loop | 20 + 3.4 GB | 6% | 15.24 GB | 5244 / 5595 ms | 18.4 | 193 | 2.18 |
| nothing loaded (before 8B) | - | 85% | 5.21 GB | - | - | - | 2.10 |
| qwen3-vl 8B q8 alone | 10 GB | 48% | 4.61 GB | 4456 / 4485 ms | 15.5 | 270 | 1.77 |
| 8B + Holo loaded, idle | 10 + 3.1 GB | 21% | 7.53 GB | 4123 / 4229 ms | 15.5 | 254 | 2.08 |
| 8B + Holo deciding in a loop | 10 + 3.4 GB | 17% | 7.32 GB | 5895 / 6162 ms | 7.6 | 190 | 1.56 |

Holo deciding in a loop beside the Planner (prefix, crop64): 158 / 455 ms median / p90 beside the 30B (900
decisions), 159 / 455 ms beside the 8B (1520). Alone it decides in 90 / 91 ms (below), so a busy Planner makes its
slow case 5 times slower.

The swap total grew from 4 GB to 16 GB during the 30B phases (macOS adds swap files as needed). Written to swap
(vm_stat swapouts, 16 KB pages): 5.3 GB while the 30B loaded and ran alone, then 22 GB more during the two Holo
phases (pages going out and coming back repeatedly). The 8B alone did not grow swap; beside Holo it did (swap used
+2.9 GB, 4.9 GB written, compressor 10 GB).

All 25 decisions were right in every phase (both Planners).

## Reactive Models, offline (`scripts/run_offline.sh`, log in `offline_run.log`)

Ollama models unloaded for these runs (none resident). Load average 0.9 to 2.0.

Per decision (`react/decide.jsonl`, `bench_decide.py`, 25 byte-unique frames: 5 of each page state):

| Model | Mode | Frame | Median / p90 ms | Right of 25 | Wrong clicks |
|---|---|---|---|---|---|
| LFM2.5-VL-450M-8bit | logit | 256 | 31.2 / 31.5 | 22 | 3 on "Too soon!" |
| LFM2.5-VL-450M-8bit | prefix | 256 | 30.9 / 31.4 | 23 | 2 on "Too soon!" |
| LFM2.5-VL-450M-8bit | gen | 256 | 35.3 / 36.1 | 19 | 5 "Too soon!", 1 result |
| LFM2.5-VL-450M-8bit | prefix | crop64 | 30.7 / 31.0 | 20 | 5 on "Too soon!" |
| Holo-3.1-4B-4bit | prefix | crop64 | 89.5 / 91.4 | 25 | 0 |
| Holo-3.1-4B-4bit | logit | crop64 | 104.3 / 105.7 | 25 | 0 |
| Holo-3.1-4B-4bit | gen | crop64 | 127.2 / 128.3 | 25 | 0 |
| Holo-3.1-4B-4bit | prefix | 256 | 104.2 / 104.8 | 25 | 0 |
| Offstage v2 4B 8-bit | prefix | 256 | 106.4 / 108.5 | 25 | 0 |

Peak MLX memory: LFM 1.07 GB, Holo 3.44 GB, Offstage 5.43 GB.

Simulated reaction loop (`react/react_final.jsonl`, `react/react_table.txt`, `react_sim.py`, 2 rounds x 30 trials,
switch after U(2,5) s, 15 ms capture + 10 ms click added). This is not the live reaction page: the M3 Max's live
numbers (190 / 297 ms LFM, 329 / 556 ms Holo) include real capture and the look-rate cap, so compare these only with
the same simulation.

| Model | Mode | Frame | Gating | Reaction median / p90 ms | Wrong clicks / red frames judged |
|---|---|---|---|---|---|
| LFM2.5-VL-450M-8bit | logit | 256 | OFF | 76.6 / 91.6 | 0 / 5764 |
| LFM2.5-VL-450M-8bit | prefix | 256 | ON | 79.9 / 87.8 | 0 / 60 |
| Holo-3.1-4B-4bit | prefix | crop64 | OFF | 172.9 / 215.0 | 0 / 2055 |
| Holo-3.1-4B-4bit | prefix | 256 | ON | 165.2 / 204.2 | 0 / 60 |

Robustness (`react/robust.jsonl`, `robust.py`; wrong of n):

| Model, mode, frame | 200 red | jitter | shift | JPEG q20 | occluded red | occluded green |
|---|---|---|---|---|---|---|
| Holo prefix crop64 | 0/200 | 0/40 | 0/20 | 0/40 | 0/10 | 10/10 |
| Holo prefix 256 | 0/200 | 0/40 | 0/20 | 0/40 | 0/10 | 0/10 |
| LFM logit 256 | 0/200 | 0/40 | 0/20 | 0/40 | 0/10 | 10/10 |

Holo's crop64 miss is the view, not the model: the 400x400 crop around the box centre lies almost entirely under the
popup. At 256 Holo sees the green around it and passes. LFM misses the partly covered box at 256, as on the M3 Max.

## Pointing, offline (`pointing/results.md`, `run_dground.py` running `dground.py` unchanged)

Seeded scenes from `pointeval.py`, same as the M3 Max run. Load average 1.5 to 1.6.

| Task | Model, method | Frame | n | Hit | M3 Max hit | Latency p50 / p90 ms | M3 Max p50 |
|---|---|---|---|---|---|---|---|
| aim | holo4b raw | 768 | 80 | 0.72 | 0.71 | 778 / 789 | 594 |
| aim | holo4b marks | 768 | 80 | 0.72 | 0.72 | 532 / 549 | 469 |
| aim | offstage raw | 512 | 80 | 0.86 | 0.86 | 1672 / 1683 | 899 |
| aim | offstage raw | 768 | 80 | 0.95 | 0.96 | 1881 / 1898 | 1158 |
| chimp | holo4b raw | 768 | 40 | 1.00 | 1.00 | 804 / 808 | 663 |
| chimp | holo4b marks | 768 | 40 | 0.65 | 0.65 | 524 / 528 | 508 |
| chimp | offstage raw | 768 | 40 | 1.00 | 1.00 | 1929 / 1951 | 1162 |
| seq | holo4b hybgt (true row/column, local points) | 512 | 40 | 1.00 exact | 1.00 | 2716 per answer | 2119 |
| seq | offstage hybgt | 512 | 40 | 1.00 exact | 1.00 | 7667 per answer | 4448 |

Accuracy matches the M3 Max; the M5 is 1.2 to 1.7 times slower per click (Offstage the most).

## Not run

- Hosted tests (`hosted/`, pointing methods a-c with gpt-4.1-mini, `hyb` memory runs that need its answers): no
  hosted calls allowed tonight.
- `decide/` prompt research: it runs the decision prompts against the Planner and hosted models; not part of this
  setup pass.
- Holo-3.1-0.8B and minicpm-v4.6 from the sweep: not downloaded (not in the setup table).
- Live reaction page and real sites: need the desktop.
