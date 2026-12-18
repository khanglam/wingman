# Planner arrangement on the M5 with 32 GB, 2026-12-18

The design runs a Planner beside the Reactive Model (Holo-3.1-4B, mlx-vlm). This folder measures three ways to do that:
(a) the local 30B Planner alone, switching models by task; (b) the local 30B beside Holo with a smaller context;
(c) a hosted Planner beside local Holo.

Local model: `qwen3-vl:30b-a3b-instruct-q4_K_M` (the `qwen3-vl-fast` profile), Ollama 0.40.13. Inputs were
generated or synthetic only. Nothing ran on the desktop: no Wingman app, browser, screen capture or input events.
Hosted calls sent text only: the decide cases and the fake Planner step, nothing about the owner or this machine.
Load average (1 min) during local runs was 0.7 to 2.9 and is shown per row. Apps open: Chrome, Discord, Terminal,
IntelliJ. **Frame gating OFF and engine-drawn marks OFF on every number**; neither applies to the text-only Planner
step and the decide set.

Scripts are in `scripts/` (`common.py`, `planner_prompt.py` for the fake page, one script per section, and
`make_tables.py`, which prints these tables from the jsonl files). The hosted runs are in `run_hosted.sh`.

## 1. Switch cost (`switch_cost.py`, `switch_cost.jsonl`), 5 repetitions

| Step | Median | Range |
|---|---|---|
| 30B load to first token (`ollama stop` done, Holo process exited 2 s before) | 1.90 s | 1.90 to 6.20 s (the 6.2 s was repetition 0, the only one from a long-idle state) |
| 30B load to first token, after Holo ran 100 decisions and exited | 2.15 s | 1.89 to 2.15 s |
| 30B first Planner step after load (cold prompt, 1540 tokens): first token / total | 1.94 / 2.22 s | 1.79 to 2.34 s |
| 30B unload (`ollama stop` until `ollama ps` is empty) | 0.10 s | 0.07 to 0.14 s |
| Holo: Python + mlx-vlm import (fresh process only) | 2.00 s | 1.55 to 2.05 s |
| Holo: `load()` | 0.85 s | 0.77 to 0.96 s |
| Holo: first decision after load (prefix warm-up + one decision) | 0.17 s | 0.16 to 0.19 s |
| Holo: unload in process (del, gc, `mx.clear_cache`); MLX active memory 3.09 GB to 0 | 0.07 s | |

Switching **Holo to Planner, up to its first useful step**: about 0.1 + 2.0 + 2.2 = **4.3 s**. Switching **Planner
to Holo** inside one process: about 0.1 + 0.85 + 0.17 = **1.1 s**, or 3.1 s with a fresh process.

Caveats:
- These are warm-disk loads. The model files can stay in the macOS file cache between repetitions; clearing it
  (`purge`) needs sudo and was not used.
- The labels overlap. From repetition 1 on, "cold" for each model ran about 2 s after the other model's process or
  runner had stopped. The two 30B conditions differ only in whether Holo made 100 decisions first, and the two Holo
  conditions are effectively the same. Read them as "load right after a switch". Only repetition 0's 6.2 s
  approaches a cold load.

## 2. Smaller context beside Holo (`ctx_fit.py`, `ctx_fit.jsonl`)

The method is planner_fit.py's, with one change: every phase starts clean. All Ollama models were unloaded, Holo
was started fresh (before the 30B loaded) and the machine settled for 5 s. Each phase ran 25 one-word decisions
(crop64, byte-unique), 10 Planner steps (the "newpage" kind from section 3, 1523 tokens read, 256 out) and 5
decode-speed runs. A phase lasts 150 to 265 s.

**Use the "swapped out" column.** It is pages written to swap during the phase (vm_stat delta). macOS does not hand
swap back after an unload, so the absolute "swap used" figures include what earlier phases left behind.

| num_ctx | Phase | Ollama size | Free % before / lowest | Swap used before / peak / after GB | **Swapped out during phase GB** | Swapped in GB | Decision med / p90 ms | Step first token med / p90 ms | Step total med / p90 ms | Decode tok/s | Holo decision med / p90 ms (n) | Load |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 16384 | alone | 20 GB | 85 / 9 | 5.13 / 6.09 / 6.09 | **2.33** | 1.28 | 3187 / 3252 | 1052 / 1999 | 1716 / 3144 | 49.0 | - | 1.32 |
| 16384 | +Holo idle | 20 GB | 84 / 9 | 5.95 / 10.44 / 10.43 | **7.38** | 2.57 | 3481 / 3511 | 1207 / 2238 | 1877 / 3393 | 49.0 | idle | 1.72 |
| 16384 | +Holo deciding | 20 GB | 73 / 5 | 5.60 / 8.68 / 8.63 | **5.75** | 2.42 | 4801 / 4889 | 1680 / 3211 | 3346 / 7085 | 19.2 | 149 / 427 (1201) | 2.77 |
| 8192 | alone | 19 GB | 84 / 11 | 5.83 / 5.82 / 5.34 | **0.04** | 0.57 | 3129 / 3157 | 992 / 1882 | 1641 / 3108 | 51.1 | - | 2.39 |
| 8192 | +Holo idle | 19 GB | 84 / 10 | 5.34 / 8.74 / 8.67 | **6.02** | 2.42 | 3281 / 3322 | 1114 / 2119 | 1770 / 3189 | 50.7 | idle | 1.00 |
| 8192 | +Holo deciding | 19 GB | 73 / 6 | 5.49 / 8.14 / 8.14 | **4.75** | 1.93 | 4507 / 4617 | 1606 / 2925 | 3206 / 6637 | 19.8 | 144 / 407 (1195) | 1.63 |
| 4096 | alone | 19 GB | 85 / 13 | 7.67 / 7.66 / 5.22 | **0.32** | 0.85 | 3218 / 3395 | 1068 / 1961 | 1716 / 3140 | 51.1 | - | 1.73 |
| 4096 | +Holo idle | 19 GB | 84 / 11 | 5.21 / 8.67 / 8.62 | **5.74** | 2.06 | 3258 / 3324 | 1081 / 2061 | 1737 / 3174 | 50.9 | idle | 1.59 |
| 4096 | +Holo deciding | 19 GB | 73 / 6 | 5.56 / 7.92 / 7.85 | **4.47** | 2.01 | 4518 / 4573 | 1580 / 3008 | 3202 / 6764 | 19.4 | 144 / 407 (1208) | 2.90 |

**A smaller context does not stop the swapping beside Holo.**
- Ollama's footprint only drops from 20 GB to 19 GB.
- Alone, 8192 and 4096 nearly stop swap writes (0.04 and 0.32 GB, against 2.33 GB at 16384).
- With Holo loaded, every context still writes 4.5 to 7.4 GB to swap per phase.
- With Holo deciding at every context:
  - Planner decode drops from about 50 to about 19 tok/s.
  - A Planner step's total time doubles: about 3.2 s median and 6.6 to 7.1 s p90.
  - Holo's p90 is 407 to 427 ms, against 91 ms alone (2026-12-17-m5).
- Loading the 30B beside an idle Holo took 7.7 to 8.1 s at 16384 and 8192.

All 25 decisions were right in every phase.

## 3. Why 64x64 becomes 1062 tokens, and the real Planner step (`tokens_split.py`, `planner_step_local.py`)

**Token split.** Single requests; every image was made byte-unique.

| Request | Prompt tokens | Prompt read ms |
|---|---|---|
| decision instruction p0, no image | 36 | 152 |
| one-space text, no image | 9 | 326 |
| one-space text + square image of any size from 32 to 1024 px (8 sizes) | **1035** | 2704 to 3040 |
| instruction + square image, any size 32 to 1024 | 1062 | 2753 to 3151 |
| one-space text + non-square image (64x32, 128x64, 1024x512) | 1069 | 3369 to 3468 |

**The image is about 1026 tokens whatever its size.** The text is 27 tokens. Ollama's Qwen3-VL resizes every image to
a fixed pixel budget, upscaling small ones, so cropping or shrinking frames buys nothing in this server. Any local
30B Planner look at a frame costs about 2.7 to 3.1 s of prompt reading alone. Not checked: whether another server
(mlx-vlm, llama.cpp with a min-pixels setting) avoids the upscaling.

**The real Planner step.** This is the text brain's prompt as `live/session.py` builds it: `live_system_prompt` (vision
on, 0-1000 grid, batch 6), `LiveContext.stable_text()` and `volatile_text()`, sent as system / user / user like
`OllamaClient._request`. The elements are `step_elements` lines from 60 invented `Element`s: a made-up
flight-booking page in a browser, plus browser chrome. There is no screenshot. Each kind ran 20 trials after one
warm-up; temperature 0, at most 256 output tokens, num_ctx 16384, 30B alone.

The three kinds:
- **cold**: a nonce at the start of the system prompt, so nothing can be reused.
- **newpage**: the system prompt and the stable part are reused; the page and the recent actions changed. The first
  few element lines are also the same on every page.
- **tail**: the system prompt, the stable part and the page are all reused; only "what you did" and the plan changed.

| Kind | First token med / p90 ms | Total med / p90 ms | Prompt tokens | Output tokens med (max) | Check line first | Load |
|---|---|---|---|---|---|---|
| cold | 2044 / 2195 | 2523 / 4235 | 1540 | 16 (107) | 4/20 | 1.0 to 2.1 |
| newpage | 1153 / 1211 | 1797 / 3253 | 1510 | 31 (104) | 6/20 | 2.1 to 1.3 |
| tail | **290 / 299** | 604 / 1550 | 1511 | 16 (61) | 3/20 | 1.3 to 1.2 |

Prefix caching in Ollama works for this model. When only the tail changes, prompt reading drops from 2.0 s to 0.29
s; a new page still costs 1.15 s. Not included: the real client's one-off "prime" request
(`_prefix_request`), sent when the stable part changes.

**Quality flag.** qwen3-vl-fast mostly skips the required `{"check": ...}` first line and replies with actions only.
The hosted copy of the same model does the same (6 and 10 of 20). gpt-4.1-mini, gpt-5.4-mini and
gemini-2.5-flash-lite wrote it 20 of 20 times, and qwen4-35b 18 of 20. The check line is how the Planner reports
"done" and its plan.

## 4. Decide set (`decide_run.py`; `decide_local.jsonl`, `decide_hosted.jsonl`, per-case `*_cases.jsonl`)

This runs exactly what `tests/test_decide.py::test_the_measured_set_on_qwen4` runs: one warm-up call, then
`decide.decide` over all 106 cases, scored the same way. 69 of the 106 cases reach the model; the table and the gate
decide the rest. "Seconds" is decide()'s own wall time per call, network included.

The local run uses the real `OllamaClient` (JSON mode, max_tokens 1000). The hosted runs used a plain streamed
client with no `response_format`; every hosted reply still parsed as JSON.

| Model | Where | Kinds /106 | triage15 | long24 | told16 | owner /3 | Sec per call med / p90 | USD per case | USD for the set |
|---|---|---|---|---|---|---|---|---|---|
| qwen3-vl 30B-A3B (qwen3-vl-fast) | local | 94 | 14 | 19 | 8 | 3 | 0.35 / 0.44 | 0 | 0 |
| gpt-4.1-mini, temperature 0 | OpenAI | 95 | 15 | 23 | 8 | 3 | 0.63 / 0.82 | 0.000168 | 0.0180 |
| gpt-5.4-mini, reasoning_effort none | OpenAI | **106** | 15 | 24 | 16 | 3 | 0.57 / 0.73 | 0.000327 | 0.0352 |
| qwen/qwen4-35b-a3b, reasoning off | OpenRouter | **106** | 15 | 24 | 16 | 3 | 0.44 / 0.83 | 0.000017 | 0.0019 |
| google/gemini-2.5-flash-lite | OpenRouter | 99 | 12 | 21 | 10 | 3 | 0.45 / 0.52 | 0.000043 | 0.0046 |
| qwen/qwen3-vl-30b-a3b-instruct | OpenRouter | 94 | 14 | 20 | 8 | 3 | 0.35 / 0.57 | 0.000065 | 0.0069 |

The bar is qwen4 on the M3 Max: 106, 15, 23 or more, 16, 3.

The misses are mostly told16 corrections taken as act or control ("don't click that", "use the search box
instead"), plus "why did you click that?" taken as answer. The prompt was tuned on qwen4 (handoff: instruction
wording is model-specific), so the other models are scored on a prompt that was not tuned for them.

## 5. Planner step on hosted models (`planner_step_hosted.py`, `planner_step_hosted.jsonl`), text only

These are the same messages as section 3. Each kind ran 20 trials after a warm-up, with at most 256 output tokens.
Cost per hour is the mean cost per step times 1200 steps (one every 3 s) or 360 steps (one every 10 s).

| Model | Kind | First token med / p90 ms | Total med / p90 ms | Prompt / cached tokens med (max cached) | Output tokens med | Check line first | USD per step | USD/h at 3 s | USD/h at 10 s |
|---|---|---|---|---|---|---|---|---|---|
| gpt-4.1-mini | newpage | 577 / 870 | 919 / 1470 | 1415 / 0 (0) | 26 | 20/20 | 0.000609 | 0.73 | 0.22 |
| gpt-4.1-mini | tail | 535 / 731 | 913 / 1231 | 1418 / 0 (1152) | 27 | 20/20 | 0.000525 | 0.63 | 0.19 |
| gpt-5.4-mini | newpage | 569 / 798 | 1033 / 1267 | 1414 / 0 (0) | 74 | 20/20 | 0.001396 | 1.68 | 0.50 |
| gpt-5.4-mini | tail | 539 / 662 | 970 / 1074 | 1418 / 0 (0) | 72 | 20/20 | 0.001387 | 1.67 | 0.50 |
| qwen/qwen4-35b-a3b | newpage | 322 / 593 | 556 / 1035 | 1607 / 0 (0) | 78 | 18/20 | 0.000115 | 0.14 | 0.04 |
| qwen/qwen4-35b-a3b | tail | 274 / 672 | 574 / 1144 | 1608 / 384 (1472) | 77 | 18/20 | 0.000087 | 0.10 | 0.03 |
| google/gemini-2.5-flash-lite | newpage | 349 / 391 | 512 / 868 | 1580 / 0 (0) | 53 | 20/20 | 0.000185 | 0.22 | 0.07 |
| google/gemini-2.5-flash-lite | tail | 349 / 401 | 560 / 866 | 1581 / 508 (1016) | 72 | 20/20 | 0.000149 | 0.18 | 0.05 |
| qwen/qwen3-vl-30b-a3b-instruct | newpage | 300 / 415 | 531 / 1167 | 1510 / 0 (0) | 16 | 6/20 | 0.000249 | 0.30 | 0.09 |
| qwen/qwen3-vl-30b-a3b-instruct | tail | 326 / 450 | 1232 / 3071 | 1511 / 0 (0) | 54 | 10/20 | 0.000260 | 0.31 | 0.09 |

OpenAI's automatic prompt cache almost never hit on these back-to-back steps: one hit in 80. `prompt_cache_key` was
not tried. One gemini reply reached the 256-token cap; the real profile allows 600. The hosted rows have no load
average: they are network-bound, and some ran while ctx_fit.py was running locally.

**Models.**
- Every id was checked against each provider's model list before use. The listings are not kept.
- OpenAI prices are OpenAI's list prices as mirrored in OpenRouter's public listing; gpt-4.1-mini's matches
  `live/reactive.py`. OpenRouter costs are the `usage.cost` OpenRouter returned.
- gpt-5.4-mini is the "stronger" OpenAI model: newer than gpt-4.1-mini, and with reasoning off it starts as fast.
- Free models were not measured. `google/gemma-4-26b-a4b-it:free` returned 429 (rate-limited upstream) on every try,
  including about 75 s of retries, twice. Free tiers are not dependable enough for a supervising Planner.

## Spend (from returned usage; the ledger was kept outside the repo)

| Key | Spent | Cap |
|---|---|---|
| OpenAI | **$0.1363** (gpt-4.1-mini $0.0422, gpt-5.4-mini $0.0941, probes included) | $1.00 |
| OpenRouter | **$0.0356** (qwen3-vl-30b $0.0177, gemini-2.5-flash-lite $0.0117, qwen4-35b $0.0062, probes included) | $0.50 |

One probe of `nvidia/nemotron-3.5-super-vl:free` returned a reply, but the script stopped before logging it (no
price entry). It was free.

## The three arrangements

| | (a) Local 30B alone, switch by task | (b) Local 30B beside Holo, num_ctx 4096 to 8192 | (c) Hosted Planner beside local Holo |
|---|---|---|---|
| Step latency | text step alone: 0.29 s first token on an unchanged screen, 1.15 s on a new page, 2.0 s cold; about 1.7 s total. A frame look costs at least 2.7 s more. Plus about 4.3 s for each Holo-to-Planner switch | about 1.6 s first token, 3.2 s median and 6.6 to 6.8 s p90 total while Holo decides | 0.3 to 0.6 s first token, 0.5 to 1.0 s median total (p90 0.9 to 1.5 s) |
| Memory | 20 GB with Holo unloaded; no swap writes at 8192 or 4096 | 4.5 to 6 GB written to swap per 2.5 to 4.5 min phase; Holo's p90 4.5 times slower (about 410 ms against 91 ms) | Holo 3.1 GB alone; the Planner uses no local memory |
| Cost per hour | $0 | $0 | gemini-2.5-flash-lite $0.18 to 0.22 at 3 s, $0.05 to 0.07 at 10 s; qwen4-35b (OpenRouter) $0.10 to 0.14 / $0.03 to 0.04; gpt-4.1-mini $0.63 to 0.73 / $0.19 to 0.22; gpt-5.4-mini $1.67 / $0.50 |
| Decide score | 94/106 | 94/106 | gpt-5.4-mini 106, qwen4-35b 106, gemini-lite 99, gpt-4.1-mini 95 |
| Cannot serve | **live supervision of a reactive phase** (it is not loaded while Holo runs, so no direction lines on a stall and no mid-phase "done" check without a 4 s or longer switch that stops Holo) | nothing in principle, but supervision is slow and it slows Holo's slow case 4.5 times | **offline or no-network use** |

## Recommendation

**(c): a hosted Planner beside local Holo for live phases, with (a), the local 30B switched in by task, as the
offline fallback.**
- **Hosted model:** gpt-5.4-mini with reasoning off. It scored 106/106 with the check line every time, at about 1 s
  per step, $0.50/h at one step every 10 s and $1.67/h at one every 3 s. Both are under the $5/h cap.
- **Cheaper option:** qwen/qwen4-35b-a3b on OpenRouter. Same score, a tenth of the price, about the same median,
  but a longer tail. It also routes through third-party providers, and that was not examined.
- **Why not (b):** it measurably costs the reactive loop (Holo p90 427 ms against 91 ms) and still swaps
  gigabytes, and a smaller context does not fix either.
- **Why not (a) alone:** it cannot supervise a live phase at all.

**What would change this:**
- Holo's p90 beside a busy 30B staying under 200 ms on the live reaction page, with no swap growth over a
  30-minute run. That would make (b) viable.
- A local Planner of 10 GB or less that scores 106 on the decide set and writes the check line. The 8B q8 was slower
  (2026-12-17-m5), so it would have to be another model.
- Hosted p90 over 2 s, or errors on real networks (all hosted numbers here come from one evening on one connection).
- The owner ruling that live phases must work offline.

## Unverified / limits

- No 30B load from a truly cold disk (no `purge`). The 6.2 s in repetition 0 is the only hint.
- The Planner step is a fake page; its replies' quality was judged only by the check-line format, not task
  correctness.
- Hosted latency comes from one network, over about 25 minutes. OpenAI caching did not engage; with
  `prompt_cache_key` it might, which would lower OpenAI's cost.
- In the decide set, the hosted client sent no JSON-format request, while the local client used Ollama's
  `format: json`. All hosted replies parsed, so this did not cost points here.
- Holo's in-process unload was measured in the test process, not in the Wingman app.
