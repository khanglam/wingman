# Model evaluation

How Wingman's models were chosen, how to measure them again on another Mac, and what is still open. Written so that
the owner, or an agent with no other context, can rerun every test and decide on better models.

**The rule for choosing a model** (the owner's): free or local first; pay only where the free choice costs a lot of
performance; a hard budget of $5 an hour.

## Contents

1. [Re-run on another computer: checklist](#1-re-run-on-another-computer-checklist)
2. [The kit](#2-the-kit)
3. [What each test measures and why](#3-what-each-test-measures-and-why)
4. [How to run each test](#4-how-to-run-each-test)
5. [How to read the results](#5-how-to-read-the-results)
6. [Results so far](#6-results-so-far) (2026-12-17 on an M3 Max; 2026-12-17/18 on an M5, [6.14](#614-results-on-the-m5-2026-12-17-and-18))
7. [Decisions taken and why](#7-decisions-taken-and-why)
8. [Not yet tested](#8-not-yet-tested)
9. [Known traps](#9-known-traps)
10. [Where the evidence is](#10-where-the-evidence-is)

**Status of the kit (2026-12-18).** Verified on the M3 Max with local models (2026-12-17): `react
decide/sim/robust/rolling/breakdown` (MLX and Ollama), `hosted timing --provider ollama`, `pointing run --provider
mlx`, `pointing report`, `pointing frames`, `frames`, `machine`. Smoke-run on the M5 (2026-12-18): `planner step
--provider ollama` (4 calls). Written and unit-tested with fake transports but **never run against a real hosted API**:
every `hosted` command with a hosted provider, `pointing run` / `decide` / `planner step` with a hosted provider, all
OpenRouter, Anthropic and Google paths. **Not run through the kit yet**: `hosted realtime`, `hosted realtime-sim`,
`hosted floor`, `decide --realmodel`, `decide --profile`, `page`, `first-action`, `planner fit`, `pointing ground`,
`replay` (the last four wrap the 2026-12-17/18 scripts that produced section 6.14, unchanged). Expect small fixes on
their first real run.

**The rule for numbers.** Every number states the machine and its load, and whether **engine-drawn marks** and
**frame gating** were on. Numbers from different machines, loads or settings are not compared without saying so.

## 1. Re-run on another computer: checklist

1. Clone the repository, then `uv sync --extra fast-local` (mlx-vlm 0.8.5; add `--extra voice` for the speech
   first-action test). Run every kit command from the repository root as
   `uv run --with scipy --with websockets --with requests python -m eval.kit ...` (scipy: set-of-marks detection;
   websockets: realtime sessions; requests: the local Ollama harness). Check: `uv run pytest eval/tests` (fake
   transports, no network; also part of the default `uv run pytest`). `uv run python -m eval.kit list --candidate
   PROVIDER:MODEL_ID` prints the tests that apply to a model and their commands.
2. Record the machine: `uv run python -m eval.kit machine` (chip, cores, GPU cores, RAM, macOS, what Ollama has
   loaded). Quit anything that uses the GPU and unload Ollama models you are not testing (`ollama stop MODEL`), or note
   them: an idle GPU has not been measured yet.
3. Check the network: `uv run python -m eval.kit tls api.openai.com openrouter.ai api.anthropic.com
   generativelanguage.googleapis.com ollama.com` (a handshake only, nothing is sent). Every hosted test refuses an
   `INSPECTED` host unless you pass `--allow-inspected HOST`. On a machine where a host must never be contacted, set
   `WINGMAN_EVAL_BLOCKED_HOSTS=openrouter.ai` (comma separated): the kit refuses it before connecting.
4. Keys: Settings → API keys (the macOS Keychain, read through `wingman.secrets`) or the environment:
   `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `OLLAMA_API_KEY`; Google only from `GEMINI_API_KEY` or
   `GOOGLE_API_KEY`. The kit never prints or writes a key.
5. Download the local models you will test (section 4, with sizes).
6. Run the tests in the order of section 4. Every hosted call is admitted and charged by Wingman's spend ledger, so
   the owner's hourly and daily caps apply, and every hosted test also stops at its own `--max-spend` (default $0.25
   a run) and `--max-calls`.
7. Results land in `eval/results/<date>/<test>-<time>-<chip>-<ram>gb.json`. Commit them, add a dated block to
   section 6 with the machine and conditions, and update section 7 if a decision changes.

First on a machine that can reach OpenRouter: the free candidates of section 8 on `hosted timing` at 128 and 256 px,
then `pointing` with set-of-marks, then `decide`.

## 2. The kit

`eval/kit/` ([eval/README.md](../eval/README.md)). A directory, not `wingman bench models`, because the kit must not
change the product: it carries optional dependencies the app does not need (mlx-vlm, scipy, websockets), synthetic
frame generators and evidence, and only reads from `src/` (`wingman.secrets`, `wingman.net`, `wingman.decide`,
`wingman.live.spend`, and the prompt and parser code the Planner tests use). It runs on its own:
`uv run python -m eval.kit --help`; no `wingman` command or app is involved.

- **Providers are a parameter** (`--provider`): `openai`, `openrouter`, `anthropic`, `google`, `ollama-cloud`,
  `ollama` (local), `mlx` (local, in-process). One streamed call per provider in `providers.py`, with the same timing
  fields for all (ttfb, ttft, when the answer word appeared, done).
- **TLS guard**: before the first call to a hosted host, `wingman.net.tls_inspected(host)` checks the certificate chain
  against certifi's public roots and the Mac's store (a handshake only). Verifies only with the Mac's store =
  inspected = refused unless `--allow-inspected HOST`. Recorded in the run's `network` notes.
- **Candidates** are given by you as provider + model id (`--provider P --model ID`, or `list --candidate P:ID`).
  The kit keeps no provider's model listing; do not commit one (listings can name an organisation's private models).
- **One spend authority**: every hosted call goes through Wingman's own spend ledger (`src/wingman/live/spend.py`,
  the same one that meters the app), under the role `evaluation`. Before a call is sent the ledger reserves the most
  it can cost and refuses it at the owner's hourly or daily cap (Settings ▸ Behaviour, default $5.00 an hour and
  $10.00 a day); after it, it charges the call from the returned token counts. The day and the hour are kept in
  `~/.wingman/spend.json`, so evaluation spend counts toward the same day as the app's, and the app sees it.
  On top of that each run has its own, tighter limit (`common.Ledger`): `--max-spend` (default $0.25; refused when
  the run's spend + calls in flight + this call's reservation could pass it) and `--max-calls`. The ledger needs a
  price to reserve a call: OpenAI list prices of 2026-12-17 are built in, anything else needs `--price IN,OUT` (USD
  per million tokens) or the kit refuses before contacting the provider. OpenRouter's own `usage.cost` is kept in
  each row as `provider_cost`. OpenRouter `:free` models cost 0 and are not metered (`--max-calls` still applies).
  The result's `spend` records the run's total, its limits, and the owner's hour and day totals at the end.
- **Privacy guard** (`eval/kit/privacy.py`): a hosted call carries only synthetic inputs or inputs recorded for the
  evaluation. Every image says where it came from; a live screen capture, or an image with no origin, is refused
  before anything is sent. Recorded prompts from `~/.wingman/runs` are replayed on a local model only (`replay`
  refuses to start unless the profile its scripts use is local; kit code that reads a run log in-process goes through
  `privacy.read_input`, after which that process makes no hosted call). The live page test (`page`) runs local models
  only. An Ollama model that leaves the Mac (a `-cloud`/`:cloud` tag, or `OLLAMA_HOST` on another machine) counts as
  hosted: it needs `--price` and goes through the ledger and the privacy guard. A price of `0,0` counts as no price in
  the ledger, which charges its high default ($15 / $75 per million tokens).
- **OpenRouter free tier**: `:free` models are paced at 20 requests a minute (`--rpm` to change); `--max-calls` stops a
  run at the daily quota.
- **Synthetic frames**: identical on every machine (fixed seeds, system fonts); the ported generators are
  byte-identical to the evidence's. Every result carries a fingerprint of the clean frames: different fingerprints on
  two machines mean their fonts rendered differently.

## 3. What each test measures and why

| Test | Measures | Why |
|---|---|---|
| (a) local reaction `react` | A local vision model decides "click" or "wait" on one synthetic frame of a reaction page: per-decision latency, accuracy, false clicks; a simulated reaction test (red until a random switch, then green); five loop designs; a robustness set; context growth | The Reactive model answers every frame: its decision time bounds reaction time, and one false click fails the test. Local and free is the first choice |
| (b) hosted reaction `hosted` | The same decision over per-request hosted calls and over an OpenAI Realtime session: latency, accuracy, cost per decision and per hour; the simulated test with 1-3 requests in flight | Whether paying buys speed or accuracy, and its cost against $5/h |
| (c) pointing `pointing` | Where a model would click, against ground truth: raw coordinates, grids, coarse-to-fine, set-of-marks (oracle or detected from pixels), by target size (12-120 pt) and background; memory games | Pointing would let the Reactive model click on canvases with no Accessibility elements |
| (d) decision set `decide` | `wingman/decide.py` (table, gate, one call) on 106 utterances: kind, timed, ongoing, wait; latency | Every message goes through it; a regression set for prompt or model changes |
| (e) real page `page` | The Reactive model through the real engine on the bench reaction page, keys posted to its own Chrome (key lane): the page's reaction times, false starts, misses, time split, cost | The only test with a real page, real capture and a real key press |
| (f) first action `first-action` | Request → first action and speech end → first action through the real session and models, fake app | The step path's responsiveness after a model change |
| (g) Planner `planner step`, `planner fit` | One Planner step on a synthetic 60-element page, sent as the live text brain sends it: first token and total for a cold prompt, a new page and a changed tail; whether the reply starts with the check line and is usable; cost per step and per hour. Fit: a local Planner's memory and swap alone and beside a Reactive Model | The Planner supervises every task: its step time, its check line (how it reports "done") and whether it fits beside Holo decide the arrangement |
| (h) replay `replay` | Real Planner prompts from Wingman's run logs replayed on the local Planner under reply set-ups (prefill, continuation, wording): check line, action, usable | Fake pages flatter wording changes (60/60 on the fake page, 16/60 on real prompts); local only |

## 4. How to run each test

`KIT` = `uv run --with scipy --with websockets --with requests python -m eval.kit`. `--out FILE` overrides the result
path; `--tag NAME` replaces the chip-RAM tag in its name.

### Downloads

| Model | Where | Size | Used by |
|---|---|---|---|
| `mlx-community/LFM2.5-VL-450M-8bit` | Hugging Face | 0.56 GB of files* | (a), (e) `lfm` |
| `mlx-community/Holo-3.1-4B-4bit` | Hugging Face | 3.05 GB of files* | (a), (e) `holo` |
| `mlx-community/Holo-3.1-0.8B-4bit` | Hugging Face | 0.64 GB | (a) |
| `exla-ai/offstage-macos-ground-v2-4b-mlx-8bit` | Hugging Face | 5.11 GB | (a), (c) local grounding |
| `mlx-community/Qwen3.5-0.8B-4bit`, `mlx-community/SmolVLM-256M-Instruct-bf16` | Hugging Face | 0.65 GB, 0.52 GB | (a), prompt comparison only |
| `minicpm-v4.6` | `ollama pull minicpm-v4.6` | 1.6 GB (`ollama list`) | (a) |
| `qwen4:35b-a3b-q4_K_M` | `ollama pull` | 36 GB (`ollama list`; 20.7 GiB loaded) | (a), (d), (f): the product's default |
| `mlx-community/whisper-large-v3-turbo` | Hugging Face (`--extra voice`) | 1.61 GB | (f) speech |

\* Snapshot files in the Hugging Face cache, measured 2026-12-17; the README quotes 3.7 GB (Holo) and 1.1 GB (LFM).
Download once with network:
`uv run python -c "from huggingface_hub import snapshot_download as d; d('mlx-community/LFM2.5-VL-450M-8bit')"`
(or `uv run wingman doctor --get-reactive-model holo|lfm`), then run with `HF_HUB_OFFLINE=1`.

### (a) Local reaction (verified)

```bash
KIT react decide --provider mlx --model mlx-community/LFM2.5-VL-450M-8bit --mode logit,prefix,gen,rolling --sizes 256,crop64,512 --reps 4
KIT react decide --provider ollama --model minicpm-v4.6 --mode logprob,gen --sizes crop64,256 --reps 2
KIT react sim --provider mlx --model mlx-community/LFM2.5-VL-450M-8bit --mode logit --size 256          # 30 trials, switch 2-5 s
KIT react sim --provider mlx --model mlx-community/Holo-3.1-4B-4bit --mode prefix --size 256 --gate
KIT react sim --provider ollama --model qwen4:35b-a3b-q4_K_M --mode logprob --size crop64 --num-ctx 16384
KIT react robust --provider mlx --model mlx-community/Holo-3.1-4B-4bit --mode prefix --size 256
KIT react rolling --model mlx-community/Holo-3.1-4B-4bit --n 240
KIT react breakdown --model mlx-community/Holo-3.1-4B-4bit --size 256
```

Modes: MLX `gen`, `logit`, `prefix`, `prefixgen`, `rolling`; Ollama `gen`, `tok1`, `logprob` (definitions at the top
of `eval/kit/react_local.py`). `--prompt p0|p1|p2` (p0 default). `--delay 1 2` reproduces the evidence's sweep.
Runtime (M3 Max): a 30-trial `sim` row about 50 s (switch 1-2 s) or 105 s (2-5 s); `robust` 400 decisions (15 s LFM,
50 s Holo 4B). Cost 0.

The M5 run of 2026-12-17 (`eval/results/2026-12-17-m5/scripts/run_offline.sh`) ran the evidence scripts directly;
the same tests through the kit, for a model:

```bash
KIT react decide --provider mlx --model MODEL --mode logit,prefix,gen --sizes 256,crop64 --reps 5   # bench_decide.py
KIT react sim --provider mlx --model MODEL --mode prefix --size 256 --gate                           # react_sim.py, gating ON
KIT react robust --provider mlx --model MODEL --mode prefix --size 256                                # robust.py
```

### (b) Hosted reaction (unit-tested; not yet run against a hosted API)

```bash
KIT hosted timing --provider openai --models gpt-4.1-mini,gpt-5.4-nano --sizes 512,256,128 --n 24
KIT hosted timing --provider openrouter --models nvidia/nemotron-3.5-super-vl:free --sizes 256,128 --n 12 --max-calls 50
KIT hosted timing --provider anthropic --models claude-haiku-5-5 --price IN,OUT --sizes 256,128
KIT hosted sim --provider openai --model gpt-4.1-mini --size 128 --trials 20 --k 1
KIT hosted sim --provider openai --model gpt-4.1-mini --size 128 --trials 15 --k 3 --stagger 167
KIT hosted realtime --model gpt-realtime-2.1-mini --sizes 512,256,128 --n 24          # not run yet
KIT hosted realtime-sim --model gpt-realtime-2.1-mini --size 256 --trials 15 --k 2    # not run yet
KIT hosted floor --provider openai --models gpt-4.1-mini,gpt-5.4-nano                 # not run yet
```

Runtime: `timing` about 50 s a model (3 sizes x 24); `sim` 1-2 min. Cost at 2026-12-17 prices: `timing` gpt-4.1-mini
$0.006; `sim` 20 trials $0.002 (k=1) to $0.004 (k=3); `realtime` about $0.018 a model; `realtime-sim` $0.02-0.07.
OpenRouter free tier: 50 requests a day (1,000 after $10 of credit), 20 a minute; the simulated test cannot run on it.
Gemini Live is not built.

### (c) Pointing (local verified; hosted unit-tested)

```bash
KIT pointing frames /tmp/pointing-frames
KIT pointing run aim cvmarksXI 768 --provider openai --model gpt-4.1-mini --n 80
KIT pointing run aim raw 1024 --provider openai --model gpt-4.1-mini --n 40
KIT pointing run chimp cvmarksX 768 --provider openai --model gpt-4.1-mini
KIT pointing run seq marksA 512 --provider openai --model gpt-4.1-mini
KIT pointing run aim raw 1024 --provider mlx --model exla-ai/offstage-macos-ground-v2-4b-mlx-8bit --n 40
KIT pointing report eval/results/<date>/pointing-*.json eval/results/2026-12-17-m5/pointing/raw/*.jsonl
KIT pointing ground OUT_DIR holo4b aim:raw:768 aim:marks:768 --n 80        # local grounding models, their own prompts
KIT pointing ground OUT_DIR offstage chimp:raw:768 seq:hybgt:512 --n 40
KIT pointing ground OUT_DIR --report                                       # results.md / results.json from OUT_DIR/raw
```

`pointing ground` runs the evidence's `dground.py` unchanged (through `eval/results/2026-12-17-m5/scripts/
run_dground.py`): Holo-3.1-4B, Holo-3.1-0.8B and Offstage with their model cards' prompt formats; `marks` uses the
same detected marks as `cvmarksXI` (engine-drawn marks ON); `hybgt` = the true row and column given, the model only
points. Local only.

Methods and label styles: top of `eval/kit/pointing.py`. Frame `512|768|1024` (whole 1440 x 900 pt window) or `crop`.
Fixed seeds: every model sees the same scenes. A 40-trial cell: 10-20 s with 4 workers (MLX one at a time); $0.005-0.05
for gpt-4.1-mini (the 46-cell grid of 2026-12-17 cost $0.81).

### (d) Decision set (wrapper not run yet)

```bash
uv run pytest -m realmodel tests/test_decide.py -s   # the committed test, local qwen4 (works today)
KIT decide --realmodel                               # the same, recorded as a result (not run yet)
KIT decide --profile qwen3-vl-fast                   # a configured local profile through the product's own client
KIT decide --provider openai --model gpt-4.1-mini    # any provider behind decide.py (not run yet)
KIT decide --provider openai --model gpt-5.4-mini --reasoning-effort none                       # as measured 2026-12-18
KIT decide --provider openrouter --model qwen/qwen4-35b-a3b --price IN,OUT --extra '{"reasoning": {"enabled": false}}'
```

`--profile` is how 2026-12-18-m5-planner ran its local row (`decide_run.py local`); `--provider` replaces its hosted
client (that client kept its own spend file outside the owner's ledger; the kit's goes through the ledger).

Bar: kinds 106/106, triage 15/15, long tasks >= 23/24, corrections 16/16, owner's three 3/3. About 71 calls, 1 min on
qwen4; about $0.02 on gpt-4.1-mini.

### (e) Real reaction page (wrapper not run yet; opens a window)

```bash
KIT page --models holo,lfm --trials 20 --yes-window
```

Runs `scripts/reactive_bench.py` per model (its own Chrome, a corner showing, keys posted to that Chrome). Only with
the owner's agreement. Wording as measured (`--goal auto`: Holo g2, LFM g1). 2-3 min a model. The model sees live
captures of the desktop, so the kit runs local models only here (the privacy guard); the gpt-4.1-mini rows of 6.11
were measured before that rule, with `scripts/reactive_bench.py --brain openai` directly. Hosted Reactive Models are
compared on synthetic frames with (b).

### (f) First-action latency (wrapper not run yet)

```bash
KIT first-action --which text --runs 2       # or directly: uv run python scripts/e2e_first_action.py (twice)
KIT first-action --which speech --runs 2     # scripts/speech_first_action.py, needs --extra voice
```

Fake app, no desktop; the configured qwen4 profiles; read the second run. Cost 0.

### (g) Planner Model (step: smoke-run locally; hosted unit-tested. fit: wraps the script of 6.14)

```bash
KIT planner step --provider ollama --model qwen3-vl:30b-a3b-instruct-q4_K_M                      # base, 3 kinds x 20
KIT planner step --provider ollama --model qwen3-vl:30b-a3b-instruct-q4_K_M --variant prefill    # the shipped prefill
KIT planner step --provider openai --model gpt-5.4-mini --reasoning-effort none --kinds newpage,tail
KIT planner step --provider openrouter --model qwen/qwen4-35b-a3b --price IN,OUT --kinds newpage,tail \
    --extra '{"reasoning": {"enabled": false}, "provider": {"data_collection": "deny", "zdr": true}}'
KIT planner fit --model qwen3-vl:30b-a3b-instruct-q4_K_M --reactive mlx-community/Holo-3.1-4B-4bit --n 25
```

`step`: the synthetic page is `eval/results/2026-12-18-m5-planner/scripts/planner_prompt.py` (Wingman's own
`live_system_prompt`, `LiveContext`, `step_elements` over 60 invented elements); variants and the scorer are those of
`2026-12-18-m5-planner-2/scripts/check_line.py`. Kinds: `cold` (nothing cached), `newpage` (system and stable part
cached), `tail` (only "what you did" and the plan changed). One unrecorded warm-up per kind; with Ollama the model is
unloaded first (`--keep-loaded` to skip), so no variant finds another's prompts cached. Temperature 0, 256 output
tokens, Ollama context 16,384. Read: first token = prompt reading (it falls on `tail` when the server's prefix cache
works); `check_first` and `usable` of n; `picks_best` of `picks` = a "Select flight k" click chose the cheapest nonstop
row (a hint, not a task score). Text only: gating and marks do not apply. About 63 calls a run (3 kinds); cost per
step and per hour of the measured hosted models: 6.14.

`fit`: runs `eval/results/2026-12-17-m5/scripts/planner_fit.py` unchanged: phases nothing loaded / Planner alone /
beside an idle Reactive Model / beside one deciding in a loop; per phase 25 one-word decisions on byte-unique crop64
frames, 5 decode-speed runs, free memory, swap used and vm_stat swap-outs. Read the swap-outs during a phase, not the
absolute swap (macOS does not hand swap back), and note everything else running. Takes 5-10 minutes and loads ~25 GB.

Not folded in, kept as the record of one question each: `ctx_fit.py` (smaller contexts beside Holo),
`switch_cost.py` (load and unload times), `tokens_split.py` (why an image is ~1026 tokens) are written for the
30B and Holo by name; `decide_local2.py` (JSON schema / prefill on the decide set) and the `fmt_*`/`w_*` variants
beyond what `planner step --variant` offers were one-off structural experiments; `routing_probe.py` (which OpenRouter
providers served a call) and the folders' own `hosted.py` client kept a spend file outside the owner's ledger: do not
run them; use `planner step` / `decide --provider` with `--extra` for the same request options.

### (h) Replay of recorded Planner prompts (local only; wraps the scripts of 6.14)

```bash
KIT replay select  --dir ~/wingman-replay            # prompts.json from ~/.wingman/runs (outside the repository)
KIT replay variant --dir ~/wingman-replay d_continue --reps 2
KIT replay brain   --dir ~/wingman-replay            # through the shipped ClientBrain
KIT replay table   --dir ~/wingman-replay
```

Runs `eval/results/2026-12-18-uat-1-fixes/scripts` unchanged (`select.py`, `replay.py`, `through_brain.py`,
`table.py`) on the `qwen3-vl-fast` profile; refuses a `--dir` inside the repository and a profile that is not local.
The prompts hold what was on the owner's screen: they are never sent to a hosted model and never committed. Variants:
`a_prefill` (as shipped before the fix), `b_none`, `c_wording`, `d_continue` (shipped), `e_prefill_hint`. `select.py`
picks UAT round 1's prompts by name; a later round needs its own selection.

## 5. How to read the results

One JSON file per run. Keys: `test`, `started`, `finished`, `commit`; `machine` (chip, cores, GPU cores, RAM, macOS,
load, Ollama loaded models); `network` (per hosted host: not inspected / inspected and allowed / refused);
`models` (provider, id, quantisation from the name, options, runtime versions); `settings` (prompt, sizes, modes,
trials, `frames` fingerprint); `summary` (the numbers); `rows` (every decision or trial); `spend` (USD, cap, requests,
rate per hour, over $5/h or not); `notes` (refusals, cap stops, errors).

- **Decision time**: frame sent → full answer; for streamed calls `t_click` is when "click" arrived (when the engine
  acts).
- **Reaction** (simulated): decision complete − switch + 25 ms for capture and click. In (e), the page's own number.
- **False click**: "click" on a non-green frame; in the simulation it fails the trial ("Too soon!"). `react decide`
  counts non-green (blue, too soon, result) and red separately.
- **$/h**: `usd_per_hour_back_to_back` = cost per decision x 3,600 / median decision time (k in flight: about k
  times); `usd_per_hour_watching` = spend over watching time in the simulations.
- **Pointing**: `hit` = inside the target; `err` in points (2000 = no answer); hits by size bin and background.
- Compare machines only when `settings.frames` match; note what else was loaded.
- **Planner step**: `first_token_ms` and `total_ms` are [median, p90] per kind; `check_first`, `usable`, `picks_best`
  are counts of n; `usd_per_hour_3s` / `_10s` = cost per step x 1,200 / 360.
- **Spend**: `spend.usd` is this run's total as the owner's ledger charged it; `owner_hour_usd` / `owner_day_usd` are
  the ledger's totals at the end (all of Wingman, not only this run).
- **State on every number** you copy out: machine, load average, other models loaded, whether engine-drawn marks and
  frame gating were on (results record them in `settings`; text-only tests say "n/a").

## 6. Results so far

All from 2026-12-17, copied from `eval/evidence/2026-12-17/` (recomputed with its own analysis scripts) and
`docs/experiments.md`.

**Machine and conditions.** MacBook Pro, Apple M3 Max (12 performance + 4 efficiency cores, 40-core GPU), 64 GB,
macOS 27.2; mlx-vlm 0.8.5, Ollama 0.40.21. During most local runs `qwen4:35b-a3b-q4_K_M` was loaded in Ollama (21 GB,
100% GPU, 16,384 context), plus `minicpm-v4.6` when under test; load average 2-6. Hosted calls to OpenAI from the same
Mac (Cloudflare edge in Los Angeles, TCP connect 15-25 ms); api.openai.com verified with the public roots (not
inspected). openrouter.ai could not be used from this machine: OpenRouter is untested.

**Labels.** *Simulated*: synthetic frames, no screen, no input. *Real page*: bench page in Chrome, real capture, real
keys. *Lane*: the key lane = keys posted to the app's process; no test so far used the cursor.

### 6.1 Local reaction, per decision (simulated)

256 px frame, prompt p0, 4 reps of 5 states (offstage 3); false clicks over non-green, misses over green.
Source `react/results/modes.jsonl`.

| Model (MLX) | Mode | Median ms | Accuracy | False clicks | Missed green | Prompt tokens |
|---|---|---|---|---|---|---|
| LFM2.5-VL-450M-8bit | logit | 33.9 | 1.00 | 0/16 | 0/4 | 118 |
| LFM2.5-VL-450M-8bit | prefix | 33.1 | 1.00 | 0/16 | 0/4 | 118 |
| LFM2.5-VL-450M-8bit | prefixgen | 35.3 | 0.85 | 3/16 | 0/4 | 118 |
| LFM2.5-VL-450M-8bit | gen | 36.1 | 0.85 | 3/16 | 0/4 | 118 |
| LFM2.5-VL-450M-8bit | rolling | 35.8 | 0.25 | 15/16 | 0/4 | 90 |
| Holo-3.1-0.8B-4bit | logit | 33.1 | 1.00 | 0/16 | 0/4 | 126 |
| Holo-3.1-0.8B-4bit | prefix | 30.7 | 1.00 | 0/16 | 0/4 | 126 |
| Holo-3.1-0.8B-4bit | rolling | 34.7 | 0.20 | 16/16 | 0/4 | 94 |
| Holo-3.1-4B-4bit | logit | 125.4 | 1.00 | 0/16 | 0/4 | 119 |
| Holo-3.1-4B-4bit | prefix | 106.3 | 1.00 | 0/16 | 0/4 | 119 |
| Holo-3.1-4B-4bit | prefixgen | 115.7 | 1.00 | 0/16 | 0/4 | 119 |
| Holo-3.1-4B-4bit | gen | 135.2 | 1.00 | 0/16 | 0/4 | 119 |
| Holo-3.1-4B-4bit | rolling | 117.9 | 0.80 | 0/16 | 4/4 | 94 |
| offstage-macos-ground-v2-4b-mlx-8bit | logit | 131.6 | 1.00 | 0/12 | 0/3 | 115 |
| offstage-macos-ground-v2-4b-mlx-8bit | prefix | 113.5 | 1.00 | 0/12 | 0/3 | 115 |
| offstage-macos-ground-v2-4b-mlx-8bit | rolling | 137.2 | 1.00 | 0/12 | 0/3 | 90 |

Frame size (one rep each; `sweep1.jsonl`, `prompt4b_p0.jsonl`, `ollama_qwen4.jsonl`): Qwen3.5-0.8B logit 267.7 ms
full frame (1,042 tokens), 52.1 at 512, 34.4 at 256, 31.4 at crop64; Holo-3.1-4B logit 238.2 at 512, 133.8 at 256,
134.1 at crop64; qwen4 35B (Ollama, logprob) 2016.5 full, 527.1 at 512, 379.1 at 256, 291.0 at crop64.

### 6.2 Local reaction, simulated reaction test

30 trials a row; no false clicks and no timeouts in any row. Final rounds: switch 2-5 s, 3 rounds interleaved, 90
trials (`react_final.jsonl`).

| Model | Runtime | Mode | Frame | Gate | Decision median ms | Reaction median ms [per round] | p90 | Best | Worst |
|---|---|---|---|---|---|---|---|---|---|
| LFM2.5-VL-450M-8bit | MLX | logit | 256 | - | 34.2 | 79.5 [80, 82, 72] | 94.2 | 60.2 | 183.7 |
| LFM2.5-VL-450M-8bit | MLX | prefix | 256 | yes | 57.4 | 83.2 [81, 81, 89] | 100.4 | 67.8 | 174.8 |
| Holo-3.1-4B-4bit | MLX | prefix | crop64 | - | 99.9 | 183.1 [190, 183, 179] | 263.3 | 124.7 | 470.6 |
| Holo-3.1-4B-4bit | MLX | prefix | 256 | yes | 141.2 | 166.9 [168, 167, 166] | 233.9 | 137.6 | 346.1 |
| minicpm-v4.6 | Ollama | logprob | crop64 | - | 103.9 | 175.3 [178, 162, 177] | 224.4 | 128.0 | 450.9 |
| qwen4:35b-a3b-q4_K_M | Ollama | logprob | crop64 | - | 289.6 | 428.7 [446, 429, 417] | 572.0 | 322.2 | 595.3 |

Sweep, switch 1-2 s, one run each (`react_sweep.jsonl`):

| Model | Mode | Frame | Gate | Decision median ms | Reaction median ms | p90 | Best | Worst |
|---|---|---|---|---|---|---|---|---|
| LFM2.5-VL-450M-8bit | logit | 256 | - | 33.9 | 73.7 | 92.2 | 60.5 | 92.8 |
| LFM2.5-VL-450M-8bit | gen | 256 | - | 36.1 | 82.3 | 94.9 | 61.2 | 99.9 |
| LFM2.5-VL-450M-8bit | prefix | 256 | - | 33.1 | 73.6 | 85.9 | 59.9 | 87.8 |
| LFM2.5-VL-450M-8bit | logit | crop64 | - | 33.0 | 76.2 | 88.2 | 59.2 | 90.4 |
| LFM2.5-VL-450M-8bit | logit | 512 | - | 51.7 | 100.5 | 175.9 | 69.2 | 191.6 |
| LFM2.5-VL-450M-8bit | logit | full | - | 366.8 | 571.3 | 864.2 | 381.2 | 1006.1 |
| LFM2.5-VL-450M-8bit | logit | 256 | yes | 62.6 | 88.3 | 107.4 | 67.5 | 215.5 |
| LFM2.5-VL-450M-8bit | rolling | 256 | - | 46.8 | 707.9 | 1439.3 | 66.8 | 1545.3 |
| Holo-3.1-0.8B-4bit (p2) | logit | 256 | - | 45.4 | 88.2 | 235.9 | 67.8 | 321.4 |
| Holo-3.1-0.8B-4bit (p2) | prefix | 256 | - | 43.1 | 99.9 | 217.4 | 57.5 | 250.7 |
| Holo-3.1-0.8B-4bit (p2) | prefix | 256 | yes | 60.8 | 87.1 | 171.4 | 69.8 | 258.7 |
| Holo-3.1-4B-4bit | logit | 256 | - | 159.5 | 250.2 | 322.3 | 152.0 | 531.2 |
| Holo-3.1-4B-4bit | gen | 256 | - | 141.3 | 238.9 | 295.6 | 171.5 | 298.0 |
| Holo-3.1-4B-4bit | prefix | 256 | - | 111.2 | 210.3 | 245.6 | 139.4 | 253.3 |
| Holo-3.1-4B-4bit | rolling | 256 | - | 151.1 | 4132.3 | 4588.7 | 3411.7 | 5076.8 |
| Holo-3.1-4B-4bit | prefix | 256 | yes | 130.7 | 156.6 | 167.3 | 145.5 | 168.3 |
| Holo-3.1-4B-4bit | logit | 512 | - | 211.4 | 357.2 | 448.5 | 248.7 | 453.8 |
| Holo-3.1-4B-4bit | prefix | crop64 | - | 100.0 | 171.6 | 216.1 | 127.4 | 220.4 |
| offstage-macos-ground-v2-4b-mlx-8bit | logit | 256 | - | 135.0 | 224.9 | 286.1 | 169.3 | 292.9 |
| offstage-macos-ground-v2-4b-mlx-8bit | prefix | 256 | - | 117.4 | 205.5 | 253.7 | 141.8 | 301.5 |
| offstage-macos-ground-v2-4b-mlx-8bit | prefix | 256 | yes | 135.8 | 161.1 | 173.0 | 152.4 | 174.3 |
| minicpm-v4.6 (Ollama) | logprob | crop64 | - | 107.4 | 140.6 | 175.8 | 46.5 | 230.7 |
| minicpm-v4.6 (Ollama) | gen | crop64 | - | 104.2 | 133.2 | 147.1 | 46.7 | 151.4 |
| minicpm-v4.6 (Ollama) | logprob | 256 | - | 108.8 | 144.8 | 156.2 | 47.7 | 229.5 |
| minicpm-v4.6 (Ollama) | logprob | crop64 | yes | 49.5 | 75.0 | 171.3 | 60.5 | 178.5 |
| qwen4:35b-a3b-q4_K_M (Ollama) | logprob | crop64 | - | 288.5 | 464.7 | 578.9 | 328.6 | 592.3 |
| qwen4:35b-a3b-q4_K_M (Ollama) | gen | crop64 | - | 320.9 | 514.0 | 651.5 | 349.1 | 1415.2 |
| qwen4:35b-a3b-q4_K_M (Ollama) | logprob | 256 | - | 373.5 | 694.3 | 2828.6 | 398.8 | 2978.5 |
| qwen4:35b-a3b-q4_K_M (Ollama) | logprob | crop64 | yes | 899.0 | 1085.3 | 2226.9 | 343.7 | 2393.0 |

The ungated minicpm sweep rows used a pool of 64 noisy frames against 2,059-2,339 frames judged, so Ollama's image
cache served repeats (final rounds: pools of 1,500 and 1,000). In the rolling rows 28/30 (LFM) and 30/30 (Holo) trials
needed more than one green frame.

### 6.3 Robustness and rolling context (simulated)

`react robust`, 256 px unless stated; wrong / cases (`robust.jsonl`).

| Model | Mode, prompt | red x200 | jitter red, green | shift red, green | popup red | popup green | JPEG q20 red, green | Median ms |
|---|---|---|---|---|---|---|---|---|
| LFM2.5-VL-450M-8bit | logit, p0 | 0/200 | 0/20, 0/20 | 0/10, 0/10 | 0/10 | 10/10 | 0/20, 0/20 | 33-34 |
| LFM2.5-VL-450M-8bit | prefix, p0 | 0/200 | 0/20, 0/20 | 0/10, 0/10 | 0/10 | 10/10 | 0/20, 0/20 | 33 |
| Holo-3.1-0.8B-4bit | logit, p2 | 0/200 | 0/20, 0/20 | 0/10, 0/10 | 0/10 | 10/10 | 0/20, 0/20 | 32-33 |
| Holo-3.1-4B-4bit | logit, p0 | 0/200 | 0/20, 0/20 | 0/10, 0/10 | 0/10 | 0/10 | 0/20, 0/20 | 124-128 |
| Holo-3.1-4B-4bit | prefix, p0 | 0/200 | 0/20, 0/20 | 0/10, 0/10 | 0/10 | 0/10 | 0/20, 0/20 | 105-106 |
| Holo-3.1-4B-4bit | prefix, p0, crop64 | 0/200 | 0/20, 0/20 | 0/10, 0/10 | 0/10 | 10/10 | 0/20, 0/20 | 100-102 |
| minicpm-v4.6 (Ollama) | logprob, p0, crop64 | 0/200 | 0/20, 0/20 | 0/10, 0/10 | 0/10 | 10/10 | 0/20, 0/20 | 100-103 (JPEG 11-13: cached) |

No model clicked on a red frame. Only Holo-3.1-4B on the whole 256 px frame still clicked with a cookie popup over
~40% of the green box.

Rolling context (240 frames, no reset, every 10th green; `rolling_growth.jsonl`): context 121 → 22,348 tokens (LFM),
122 → 23,305 (Holo-3.1-4B); median decision 35.8 → 47.9 ms (LFM), 119.8 → 164.4 ms (Holo) per block of 40. Every red
right, **none of the 24 green frames** right (0/4 in every block).

### 6.4 Prompt wording and image caching (simulated)

One rep of 5 states, 256 px, logit; accuracy, false clicks of 4 non-green (`prompt_p0/p1/p2.jsonl`, `prompt4b_*`):

| Model | p0 | p1 | p2 |
|---|---|---|---|
| LFM2.5-VL-450M-8bit | 1.00, 0/4 | 0.20, 4/4 | 0.20, 4/4 |
| Holo-3.1-0.8B-4bit | 0.40, 3/4 | 0.60, 2/4 | 1.00, 0/4 |
| Holo-3.1-4B-4bit | 1.00, 0/4 | - | 1.00, 0/4 |
| Qwen3.5-0.8B-4bit | 0.80, 0/4 (missed green) | 0.80, 0/4 (missed green) | 0.80, 0/4 (missed green) |
| SmolVLM-256M-Instruct-bf16 | 0.20, 4/4 | 0.20, 4/4 | 0.20, 4/4 |

p0: "Reaction test. Look at the large box. Reply with exactly one word: `click` if the box is green, otherwise
`wait`." p1 adds that blue screens are not the test and to ignore the words; p2 asks the colour first.

Ollama image cache (minicpm-v4.6, logprob, 256 px): 12.0 ms median with repeated image bytes
(`ollama_minicpm.jsonl`), 101.8 ms with byte-unique frames (`ollama_minicpm_uniq.jsonl`).

### 6.5 Hosted reaction, per decision (synthetic frames, real network)

24 calls a row on one keep-alive connection (23 at 512, whose first is the cold call); 512 px mock frame, 256 px, or
128 = the box cropped to 128 x 102. Options: `max_completion_tokens` 2 for gpt-4.1-mini and gpt-4o-mini (`detail: low`
for 4o-mini), 16 with `reasoning_effort: none` for the others. $/h back to back is derived. Source
`hosted/raw_timing.jsonl`, `raw_realtime.jsonl` via `hosted/analyze.py`.

| Model | Route | Frame | Cold ms | Done p50 / p90 ms | Accuracy | False clicks | Input tokens | $/decision | $/h back to back |
|---|---|---|---|---|---|---|---|---|---|
| gpt-4.1-mini | chat | 128 | - | 500 / 612 | 1.00 | 0/18 | 48 | 0.0000208 | 0.15 |
| gpt-4.1-mini | chat | 256 | - | 541 / 660 | 1.00 | 0/18 | 126 | 0.0000520 | 0.35 |
| gpt-4.1-mini | chat | 512 | 613 | 575 / 674 | 1.00 | 0/17 | 437 | 0.0001764 | 1.10 |
| gpt-4o-mini | chat | 128 | - | 685 / 812 | 1.00 | 0/18 | 2856 | 0.0004290 | 2.26 |
| gpt-4o-mini | chat | 256 | - | 673 / 911 | 1.00 | 0/18 | 2856 | 0.0004290 | 2.30 |
| gpt-4o-mini | chat | 512 | 774 | 696 / 956 | 1.00 | 0/17 | 2856 | 0.0004290 | 2.22 |
| gpt-5.4-mini | chat | 128 | - | 683 / 860 | 1.00 | 0/18 | 41 | 0.0000487 | 0.26 |
| gpt-5.4-mini | chat | 256 | - | 741 / 877 | 1.00 | 0/18 | 98 | 0.0000915 | 0.44 |
| gpt-5.4-mini | chat | 512 | 641 | 675 / 911 | 1.00 | 0/17 | 329 | 0.0002648 | 1.41 |
| gpt-5.4-nano | chat | 128 | - | 646 / 831 | 0.75 | 6/18 | 41 | 0.0000132 | 0.07 |
| gpt-5.4-nano | chat | 256 | - | 667 / 837 | 1.00 | 0/18 | 98 | 0.0000246 | 0.13 |
| gpt-5.4-nano | chat | 512 | 795 | 675 / 906 | 1.00 | 0/17 | 329 | 0.0000708 | 0.38 |
| gpt-5.6-luna | chat | 128 | - | 705 / 868 | 1.00 | 0/18 | 41 | 0.0000130 | 0.07 |
| gpt-5.6-luna | chat | 256 | - | 743 / 924 | 1.00 | 0/18 | 98 | 0.0000244 | 0.12 |
| gpt-5.6-luna | chat | 512 | 743 | 844 / 976 | 1.00 | 0/17 | 329 | 0.0000706 | 0.30 |
| gpt-6-luna | chat | 128 | - | 772 / 1027 | 1.00 | 0/18 | 41 | 0.0000061 | 0.03 |
| gpt-6-luna | chat | 256 | - | 870 / 1212 | 1.00 | 0/18 | 98 | 0.0000118 | 0.05 |
| gpt-6-luna | chat | 512 | 849 | 702 / 963 | 1.00 | 0/17 | 329 | 0.0000349 | 0.18 |
| gpt-6-sol | chat | 128 | - | 716 / 969 | 1.00 | 0/18 | 41 | 0.0001220 | 0.61 |
| gpt-6-sol | chat | 256 | - | 808 / 1031 | 1.00 | 0/18 | 98 | 0.0002360 | 1.05 |
| gpt-6-sol | chat | 512 | 732 | 852 / 1115 | 1.00 | 0/17 | 329 | 0.0006980 | 2.95 |
| gpt-6.1-terra | chat | 128 | - | 1235 / 1513 | 1.00 | 0/18 | 41 | 0.0000610 | 0.18 |
| gpt-6.1-terra | chat | 256 | - | 1496 / 2097 | 1.00 | 0/18 | 98 | 0.0001180 | 0.28 |
| gpt-6.1-terra | chat | 512 | 1912 | 1279 / 1915 | 1.00 | 0/17 | 329 | 0.0003490 | 0.98 |
| gpt-6.3-astra | chat | 128 | - | 1399 / 1528 | 1.00 | 0/3 | 41 | 0.0004880 | 1.26 |
| gpt-6.3-astra | chat | 512 | 1436 | 1465 / 2338 | 1.00 | 0/2 | 329 | 0.0027920 | 6.86 |
| gpt-realtime-2.1-mini | realtime | 128 | - | 418 / 462 | 1.00 | 0/18 | 253 | 0.0002540 | 2.19 |
| gpt-realtime-2.1-mini | realtime | 256 | - | 413 / 452 | 1.00 | 0/18 | 253 | 0.0002498 | 2.18 |
| gpt-realtime-2.1-mini | realtime | 512 | 495 | 409 / 452 | 1.00 | 0/17 | 253 | 0.0002504 | 2.20 |
| gpt-realtime-mini | realtime | 128 | - | 284 / 372 | 0.67 | 8/18 | 246 | 0.0002040 | 2.59 |
| gpt-realtime-mini | realtime | 256 | - | 341 / 447 | 0.96 | 1/18 | 246 | 0.0002040 | 2.16 |
| gpt-realtime-mini | realtime | 512 | 355 | 306 / 360 | 1.00 | 0/17 | 246 | 0.0002040 | 2.40 |

No row missed a green frame. Realtime: out-of-band responses on one WebSocket, `reasoning: minimal` for
gpt-realtime-2.1-mini.

### 6.6 Hosted reaction, simulated reaction test

Switch 1-3 s after the start; the frame is the state when sent; reaction = "click" arrival − switch + 25 ms.
Source `hosted/raw_sim.jsonl`.

| Model | Route | Frame | In flight | Stagger ms | Reaction p50 / p90 ms | False clicks / trials | No click | Calls a trial | $/trial |
|---|---|---|---|---|---|---|---|---|---|
| gpt-4.1-mini | chat | 128 | 1 | 0 | 859 / 1013 | 0/20 | 0 | 4.7 | 0.000097 |
| gpt-4.1-mini | chat | 128 | 2 | 250 | 729 / 1084 | 0/15 | 0 | 9.0 | 0.000187 |
| gpt-4.1-mini | chat | 128 | 3 | 167 | 656 / 778 | 0/15 | 0 | 12.5 | 0.000259 |
| gpt-5.4-nano | chat | 256 | 1 | 0 | 1096 / 1348 | 0/15 | 0 | 4.6 | 0.000113 |
| gpt-6-luna | chat | 512 | 1 | 0 | 1427 / 6981 | 0/15 | 1 | 4.2 | 0.000147 |
| gpt-realtime-2.1-mini | realtime | 256 | 1 | 432 | 631 / 707 | 0/15 | 0 | 6.1 | 0.001519 |
| gpt-realtime-2.1-mini | realtime | 256 | 2 | 190 | 415 / 517 | 0/15 | 0 | 13.9 | 0.003442 |
| gpt-realtime-2.1-mini | realtime | 256 | 3 | 142 | 493 / 611 | 1/15 | 0 | 18.3 | 0.004548 |
| gpt-realtime-mini | realtime | 512 | 1 | 319 | 531 / 712 | 4/20 | 0 | 6.7 | 0.001367 |
| gpt-realtime-mini | realtime | 512 | 2 | 157 | 335 / 438 | 5/20 | 0 | 13.3 | 0.002713 |
| gpt-realtime-mini | realtime | 512 | 3 | 102 | 292 / 418 | 8/15 | 0 | 16.6 | 0.003386 |

Derived per hour, asking continuously: gpt-4.1-mini at 128 px about $0.15 (k=1) to $0.45 (k=3);
gpt-realtime-2.1-mini about $2.2 a socket, $6.6 with three (over budget).

### 6.7 The per-request floor

`hosted/floor.json`, api.openai.com: TCP connect 15-25 ms; first GET on a new connection 1,050 ms (TLS); a warm
`GET /v1/models` (no model) 224-573 ms, median 382; text-only one-token completions 639 ms (gpt-4.1-mini), 556 ms
(gpt-5.4-nano), 671 ms (gpt-6-luna), `openai-processing-ms` about 370; gpt-4.1-mini image calls at 128 px 357-601 ms
(median 429), server processing 234-448 ms (median 273).

### 6.8 Pointing (gpt-4.1-mini, synthetic frames, offline scoring)

1440 x 900 pt window; hit = click inside the target; size bins in points (trials); lane: none (offline). Full 46-cell
table with p90 latency and tokens: `pointing/results.md`; spent $0.8078.

| Task | Method | Frame | n | Error p50 pt | Hit | 12-24 | 24-48 | 48-120 | Plain | Busy | Latency p50 ms | $/action |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| aim | raw | 1024 | 40 | 52 | 0.23 | 0.00 (15) | 0.00 (12) | 0.69 (13) | 0.15 | 0.30 | 1089 | 0.000437 |
| aim | raw | crop | 40 | 41 | 0.33 | 0.00 (15) | 0.17 (12) | 0.85 (13) | 0.25 | 0.40 | 811 | 0.000125 |
| aim | raw1000 | 1024 | 20 | 186 | 0.10 | 0.00 (8) | 0.00 (6) | 0.33 (6) | 0.00 | 0.20 | 911 | 0.000440 |
| aim | grid-ax-16x10 | 1024 | 40 | 44 | 0.23 | 0.00 (15) | 0.17 (12) | 0.54 (13) | 0.30 | 0.15 | 821 | 0.000515 |
| aim | gridk-ax-16x10 | 1024 | 20 | 49 | 0.25 | 0.00 (8) | 0.17 (6) | 0.67 (6) | 0.30 | 0.20 | 886 | 0.000543 |
| aim | c2f-ax-8x5 | 512 | 40 | 35 | 0.30 | 0.00 (15) | 0.25 (12) | 0.69 (13) | 0.30 | 0.30 | 1243 | 0.000361 |
| aim | marks (oracle) | 1024 | 40 | 0 | 0.90 | 0.93 (15) | 0.92 (12) | 0.85 (13) | 1.00 | 0.80 | 830 | 0.000432 |
| aim | cvmarks | 768 | 80 | 1 | 0.79 | 0.92 (26) | 0.85 (20) | 0.65 (34) | 1.00 | 0.72 | 722 | 0.000250 |
| aim | cvmarksX | 768 | 80 | 1 | 0.88 | 0.88 (26) | 0.90 (20) | 0.85 (34) | 1.00 | 0.83 | 773 | 0.000252 |
| aim | cvmarksXI | 768 | 80 | 1 | 0.90 | 0.81 (26) | 0.95 (20) | 0.94 (34) | 1.00 | 0.87 | 816 | 0.000257 |
| aim | cvmarksX | 1024 | 80 | 1 | 0.89 | 0.88 (26) | 0.95 (20) | 0.85 (34) | 1.00 | 0.85 | 970 | 0.000434 |
| aim | cvmarksX | 512 | 40 | 1 | 0.80 | 0.73 (15) | 0.83 (12) | 0.85 (13) | 1.00 | 0.60 | 805 | 0.000123 |
| chimp | raw | 1024 | 40 | 110 | 0.15 | - | 0.00 (5) | 0.17 (35) | 0.15 | - | 711 | 0.000438 |
| chimp | grid-ax-16x10 | 1024 | 40 | 34 | 0.53 | - | 0.40 (5) | 0.54 (35) | 0.53 | - | 695 | 0.000516 |
| chimp | c2f-ax-8x5 | 512 | 40 | 43 | 0.40 | - | 0.20 (5) | 0.43 (35) | 0.40 | - | 1207 | 0.000355 |
| chimp | cvmarksX | 768 | 40 | 0 | 1.00 | - | 1.00 (5) | 1.00 (35) | 1.00 | - | 609 | 0.000254 |
| chimp | cvmarksXI | 768 | 40 | 0 | 1.00 | - | 1.00 (5) | 1.00 (35) | 1.00 | - | 624 | 0.000258 |
| chimp | cvmarksLX | 512 | 40 | 0 | 0.95 | - | 1.00 (5) | 0.94 (35) | 0.95 | - | 568 | 0.000124 |

| Task | Method | Frame | n | Recall exact | Recall fraction | Latency p50 ms | $/answer |
|---|---|---|---|---|---|---|---|
| seq | raw | 512 | 40 | 0.00 | 0.08 | 853 | 0.000642 |
| seq | marks | 768 | 40 | 0.55 | 0.89 | 826 | 0.001339 |
| seq | marksI | 768 | 40 | 0.60 | 0.87 | 712 | 0.001342 |
| seq | marksA | 512 | 40 | 1.00 | 1.00 | 696 | 0.000631 |
| vis | raw | 512 | 40 | 0.00 | 0.08 | 754 | 0.000270 |
| vis | marks | 768 | 40 | 0.70 | 0.91 | 703 | 0.000514 |
| vis | marksA | 512 | 40 | 0.72 | 0.96 | 647 | 0.000256 |
| vis | marksA | 768 | 40 | 0.97 | 0.99 | 700 | 0.000517 |

Methods: `raw` pixels, `raw1000` 0-1000 scale; `grid-ax` lettered grid in a margin, `gridk` plus a keypad digit,
`c2f` grid then pixels on a zoomed crop; `marks` numbers every true object (oracle, like Accessibility elements);
`cvmarks` numbers blobs found from pixels (`X` boxed, `I` label inside, `L` letters); `marksA` labels on every frame.

### 6.9 Pointing with local models

Measured on the M5 (6.14, `eval/results/2026-12-17-m5/pointing/results.md`): Offstage hits 0.95 of aim targets at
768 px and 1.00 of chimp tiles; Holo-3.1-4B 0.72; accuracy as on the M3 Max (handoff section 10), 1.2 to 1.7 times
slower per click.

### 6.10 The decision prompt (text, real local model)

`qwen4:35b-a3b-q4_K_M`, local Ollama, 106 cases; pipeline = table, gate, then the call. Source `decide/*.jsonl` via
`decide/score.py`, and `docs/experiments.md`.

| Run | Prompt | Pipeline kinds | Model calls | Timed | Ongoing | Latency median / max |
|---|---|---|---|---|---|---|
| research v1 | example with every key, false | 104/106 | 93 | 45/47 | 56/63 | 0.84 / 1.03 s |
| research v2 | v1, sharper wording | 104/106 | 93 | 41/47 | 61/62 | 0.86 / 1.01 s |
| research v3 | example shows only true keys | 102/106 | 93 | 46/47 | 60/63 | 0.75 / 1.06 s |
| research v4 | v3 reworded (the product prompt) | 106/106 | 70 | 45/47 | 61/63 | 0.72 / 0.97 s |
| final, thinking off | v4, recommended gate | 106/106 | 71 | 46/47 | 61/63 | 0.72 / 0.97 s |
| final, thinking on | v4 | 103/106 | 71 | 47/47 | 63/63 | 1.56 / 10.16 s |
| `decide.py`, `pytest -m realmodel` | v4 (2,328 chars) | 106/106 | 69 | triage 15/15 | long 24/24 | 0.65 / 0.79 s |

Model alone on the cases it was called on: v2 "timed" 36/41, triage 12/14; v3 41/41, 14/14.

### 6.11 The real reaction page through the engine (real page, key lane)

From `docs/experiments.md` ("Phase 2 S1"): bench page in its own Chrome, 20 trials a row, keys posted to that Chrome
(`via: "key"`, cursor untouched), 18.4 frames/s considered, the 35B not loaded. rt = the page's own number.

| Reactive model | gating | in flight | rt p50 / p90 ms | false starts | misses >1.5 s | decision p50 / p95 ms | answered/s | cost |
|---|---|---|---|---|---|---|---|---|
| Holo-3.1-4B (local) | off | 1 | 329 / 556 | 0 | 1 | 170 / 387 | 4.2 | 0 |
| Holo-3.1-4B | on | 1 | 233 / 385 | 0 | 0 | 169 / 434 | 1.5 | 0 |
| LFM2.5-VL-450M (local) | off | 1 | 190 / 297 | 0 | 0 | 52 / 183 | 5.8 | 0 |
| LFM2.5-VL-450M | on | 1 | 123 / 225 | 0 | 0 | 50 / 189 | 1.6 | 0 |
| gpt-4.1-mini | off | 1 | 625 / 906 | 2 | 0 | 425 / 689 | 2.0 | $0.00021/trial, $0.25/h |
| gpt-4.1-mini | off | 2 | 726 / 895 | 0 | 0 | 467 / 691 | 3.3 | $0.00035/trial, $0.42/h |
| gpt-4.1-mini | off | 3 | 621 / 715 | 0 | 0 | 488 / 702 | 4.6 | $0.00046/trial, $0.57/h |

Time split (medians, ms; GO → frame sent / capture → send / send → answer / answer → key / key → handler): Holo
122 / 4 / 171 / 0.1 / 2; LFM 111 / 4 / 50 / 0.1 / 2 (the 8 Hz polling cap holds it back); gpt-4.1-mini 194 / 4 / 427 /
0.1 / 2. Under the 35B: Holo 166 / 382 ms idle vs 187 / 373 ms while the 35B generates; LFM 50 / 156 vs 60 / 139.
Measured before the S1 review's reply-dropping rules (not rerun).

### 6.12 First-action latency (real models, fake app)

From `docs/experiments.md`, second runs, qwen4:

| When | Calculator | Form | Wikipedia | Instant |
|---|---|---|---|---|
| Long-task pieces, before / after | 1.61 / 1.64 s | 1.38 / 1.39 s | 1.57 / 1.58 s | 0.0 s |
| Phase 0b / Phase 1 deletions | 1.60 / 1.61 s | 1.39 / 1.40 s | 1.56 / 1.55 s | 0 s |
| Phase 1 follow-up (Mac busier) | 1.97 / 2.11 s | 2.06 / 2.07 s | 2.26 / 2.25 s | 0 s |
| S1 base / S1 (35B at 262,144 context) | 1.95 / 1.96 s | 1.70 / 1.67 s | 1.93 / 1.96 s | 0 s |

Speech end → first action: Calculator 1.85 s, Wikipedia 1.83-1.85 s, instant 0.24-0.25 s (Phase 0b / Phase 1); GPU
busy 3.45-3.63 s. Whisper alone 0.23-0.24 s for 1.0-3.8 s of speech.

### 6.13 Spend

2026-12-17: hosted reaction $0.4386, pointing $0.8078, S1 development $0.023. OpenRouter $0.

### 6.14 Results on the M5, 2026-12-17 and 18

Copied from the READMEs of the results folders (not re-measured); each row names its folder under `eval/results/`,
where the method, the raw lines and the caveats are. **Machine**: Apple M5, 32 GB. Other agents and apps shared the
machine on every run; the load average is given per row. **Engine-drawn marks OFF and frame gating OFF** on every
row unless the row says otherwise; "n/a" for text-only tests. Times are median / p90.

| Test (kit command) | Model, set-up | Result | Conditions | Folder |
|---|---|---|---|---|
| Reactive, per decision (`react decide`) | Holo-3.1-4B-4bit, prefix, crop64 | 89.5 / 91.4 ms, 25/25 right | Ollama unloaded, load 0.9-2.0 | 2026-12-17-m5 |
| | LFM2.5-VL-450M-8bit, logit, 256 | 31.2 / 31.5 ms, 22/25 (3 clicks on "Too soon!") | same | 2026-12-17-m5 |
| | Offstage v2 4B 8-bit, prefix, 256 | 106.4 / 108.5 ms, 25/25 | same | 2026-12-17-m5 |
| Reactive, simulated reaction (`react sim`) | LFM logit 256 | 76.6 / 91.6 ms, 0 wrong clicks | gating OFF | 2026-12-17-m5 |
| | Holo prefix crop64 | 172.9 / 215.0 ms, 0 wrong | gating OFF | 2026-12-17-m5 |
| | Holo prefix 256 | 165.2 / 204.2 ms, 0 wrong | **gating ON** | 2026-12-17-m5 |
| Reactive, robustness (`react robust`) | Holo prefix 256 | 0 wrong in every case | | 2026-12-17-m5 |
| | Holo prefix crop64; LFM logit 256 | 0 wrong except occluded green: 10/10 wrong | | 2026-12-17-m5 |
| Pointing, aim (`pointing ground`) | Offstage raw, 768 / 512 | hit 0.95 / 0.86; 1881 / 1672 ms p50 | load 1.5-1.6 | 2026-12-17-m5 |
| | Holo-3.1-4B raw 768 / marks 768 | hit 0.72 / 0.72; 778 / 532 ms p50 | marks row: **engine-drawn marks ON** | 2026-12-17-m5 |
| Pointing, chimp (`pointing ground`) | Offstage raw 768; Holo marks 768 | hit 1.00; 0.65 | marks row: **marks ON** | 2026-12-17-m5 |
| Planner fit (`planner fit`) | qwen3-vl 30B-A3B q4 alone (20 GB) | decision 3176 / 3246 ms, decode 50.3 tok/s, swap used 6.81 GB | crop64, num_ctx 16384, load 2.94 | 2026-12-17-m5 |
| | 30B + Holo deciding in a loop | decision 5244 / 5595 ms, decode 18.4 tok/s; Holo 158 / 455 ms (90 / 91 alone) | load 2.18 | 2026-12-17-m5 |
| | qwen3-vl 8B q8 alone (10 GB) | decision 4456 / 4485 ms, decode 15.5 tok/s | load 1.77 | 2026-12-17-m5 |
| Planner beside Holo, smaller context (`ctx_fit.py`, not folded) | 30B at num_ctx 16384 / 8192 / 4096 + Holo | 4.5-7.4 GB swapped out per phase with Holo loaded; Holo p90 407-427 ms while deciding | load 1.0-2.9 | 2026-12-18-m5-planner |
| Switch cost (`switch_cost.py`, not folded) | 30B and Holo | Holo to Planner, first useful step about 4.3 s; Planner to Holo in one process about 1.1 s | warm disk | 2026-12-18-m5-planner |
| Image tokens (`tokens_split.py`, not folded) | 30B in Ollama | an image is about 1026 tokens whatever its size (32-1024 px) | | 2026-12-18-m5-planner |
| Planner step, local (`planner step`) | 30B, base: cold / newpage / tail | first token 2044 / 1153 / 290 ms med; total 2523 / 1797 / 604 ms med; check line first 4 / 6 / 3 of 20 | n/a; load 1.0-2.1 | 2026-12-18-m5-planner |
| | 30B, prefill `{"check":`, 3 kinds | check line first 60/60, usable 60/60 (base: 50/60 usable) | n/a; load 1.6-4.3 | 2026-12-18-m5-planner-2 |
| Planner step, hosted, newpage (`planner step`) | gpt-4.1-mini | first token 577 / 870 ms, total 919 / 1470 ms, check line 20/20, $0.73/h at a step every 3 s | n/a; one network | 2026-12-18-m5-planner |
| | gpt-5.4-mini, reasoning none | 569 / 798, 1033 / 1267 ms, 20/20, $1.68/h | n/a | 2026-12-18-m5-planner |
| | qwen/qwen4-35b-a3b (OpenRouter) | 322 / 593, 556 / 1035 ms, 18/20, $0.14/h | n/a | 2026-12-18-m5-planner |
| | same, `data_collection: deny`, `zdr: true` | 275 / 634, 600 / 1014 ms, 18/20, $0.14/h | n/a | 2026-12-18-m5-planner-2 |
| | google/gemini-2.5-flash-lite | 349 / 391, 512 / 868 ms, 20/20, $0.22/h | n/a | 2026-12-18-m5-planner |
| | qwen/qwen3-vl-30b-a3b-instruct (hosted) | 300 / 415, 531 / 1167 ms, 6/20, $0.30/h | n/a | 2026-12-18-m5-planner |
| Decide set (`decide`) | 30B local (`--profile qwen3-vl-fast`) | 94/106 kinds; triage 14, long 19, told 8, owner 3; 0.35 / 0.44 s a call | n/a | 2026-12-18-m5-planner |
| | gpt-4.1-mini / gpt-5.4-mini | 95 / **106** | n/a | 2026-12-18-m5-planner |
| | qwen4-35b, gemini-2.5-flash-lite, qwen3-vl-30b (OpenRouter) | **106** / 99 / 94 | n/a | 2026-12-18-m5-planner |
| | qwen4-35b under ZDR routing | 106 | n/a | 2026-12-18-m5-planner-2 |
| | 30B with a JSON schema / with prefill | 94 / 94 (same 12 misses) | n/a | 2026-12-18-m5-planner-2 |
| Local qwen4 | `qwen4:35b-a3b-q4_K_M` | not pullable on Ollama 0.40.13 (needs 0.40.21); 36.98 GB of files on a 32 GB Mac | | 2026-12-18-m5-planner-2 |
| Replay, real prompts (`replay variant`) | 30B, 30 prompts x 2: prefill / none / wording / continue / hint | usable 18 / 0 / 6 / **60** / 60 of 60; continue median 1.69 s | n/a; real UAT round 1 prompts, no screenshots; load 1.4-1.5 | 2026-12-18-uat-1-fixes |
| Replay through the shipped brain (`replay brain`) | 30B, ClientBrain with continuation | 30/30 usable, 19 continued, median 1.55 s | n/a | 2026-12-18-uat-1-fixes |
| Continuation variants (`continuation_variants.py`, record only) | none / `\n{"action":` / `\n{"` | question prompts ending with the answer 9 / 29 / 29 of 30; Calculator prompts acting 11 / 30 / 30 of 30 | n/a | 2026-12-18-uat-1-fixes |

The M5 is 1.2 to 1.7 times slower per click than the M3 Max for local pointing, with the same accuracy
(2026-12-17-m5). The fake-page wording that scored 60/60 (`w_line1`) wrote the check line 16 times in 60 on real
prompts (2026-12-18-uat-1-fixes): check a prompt change on real prompts before trusting the fake page.

## 7. Decisions taken and why

Against the rule (free or local first; pay only where free costs a lot; $5/h hard):

1. **The Reactive model is local by default: Holo-3.1-4B, with LFM2.5-VL-450M as the fast option.** Free, no network,
   and faster than the hosted model on the real page (rt p50 233-329 ms Holo, 123-190 ms LFM, 621-726 ms gpt-4.1-mini).
   Holo was right on every robustness case including the popup and is less wording-sensitive; LFM is 3x faster per
   decision but right only with its own wording.
2. **gpt-4.1-mini is the cloud Reactive model**: the fastest correct chat model at 128 px (500 ms p50) and cheap
   ($0.15/h back to back; $0.25-0.57/h on the page). Not chosen: gpt-5.4-nano (6/18 false clicks at 128), gpt-4o-mini
   (2,856 tokens per image), gpt-realtime-mini (false clicks), gpt-realtime-2.1-mini (~410 ms but ~$2.2/h a socket,
   $6.6/h with three). Product guard: `reactive_soft_per_hour` $0.50, `reactive_budget_per_hour` $5.00.
3. **A fresh request per frame with the instruction cached, one-word answer; no rolling context** (it missed every
   green). Gating is a setting, off by default; it helps when the GPU is idle at GO.
4. **Frames: 256 px of the window locally; the changed region at 128 px for gpt-4.1-mini.** Full frames cost 5-10x.
5. **No action results in the Reactive prompt** (`reactive_results = 0`): "Last: Pressed space" made LFM press on red.
6. **The cloud Reactive model points by element** (`pointing = "element"`): gpt-4.1-mini hit 0.23-0.33 with raw
   coordinates, 0.90 with numbered marks.
7. **The decision point: qwen4, thinking off, prompt v4**: 106/106 at 0.65-0.72 s median.
8. **qwen4 in every step role**: qwen3-vl 30B-A3B is 0.15 s quicker but both cannot stay loaded on 64 GB.

## 8. Not yet tested

- **OpenRouter** (unreachable from the evaluation machine; the kit's path is unit-tested with fakes only). Free
  candidates: `nvidia/nemotron-3.5-super-vl:free`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`,
  `google/gemma-4-26b-a4b-it:free`, `google/gemma-4-31b-it:free`. Documented free-tier limits: 20 requests a minute,
  50 a day, 1,000 a day after $10 of credit. A reasoning model may spend tokens thinking: raise `--max-tokens`.
- **Paid, not run**: Claude Haiku 5.5, Gemini Flash-Lite, Groq- or Cerebras-hosted vision models (OpenAI-compatible;
  via OpenRouter or a new provider entry). Pass `--price` for models the kit has no price for.
- **Gemini Live** (not built in the kit). **Anthropic** in any test.
- **An idle GPU**: every local number had qwen4 35B loaded.
- **Real-site runs** of the Reactive model (only the bench page so far).
- **Pointing with local models on the M3 Max through the kit** (the M5 numbers of 6.14 came from the scripts).
- The real page with gpt-4.1-mini gated, a 64 px crop, and 3 in flight at the default soft target.

## 9. Known traps

- **Rolling context makes models ignore green**: 0 of 24 greens right over 240 frames (LFM and Holo), every red right.
- **Prompt wording is model-specific**: p0 right for LFM and wrong for Holo-0.8B, p2 the reverse; on the real page each
  model needed its own wording. Keep wording with the model; try several on any new model.
- **Ollama caches byte-identical images**: 12 ms instead of 102. The kit makes local frames byte-unique (`uniq`) and
  uses a pool larger than the frames judged. The hosted test reuses identical frames (as measured on OpenAI): time
  local Ollama models with `react`, not `hosted --provider ollama`.
- **A copied JSON example biases the model**: with `{"kind": "act", "timed": false, "ongoing": false, "wait": false}`
  in the prompt, "timed" 36/41; with examples of true keys only, 41/41. The product prompt never shows a false key.
- **Per-request hosted calls have a ~400 ms floor**: a warm GET with no model is ~380 ms; image calls ~430 ms at best.
  Only overlap or a realtime session goes under it.
- **gpt-4.1-mini cannot output coordinates**: 0.23 hits on raw pixels, 0.10 on 0-1000, 0 under 24 pt. Use marks.
- **The realtime-mini model false-clicks**: `gpt-realtime-mini` 8/18 at 128 px and 4-8 per 15-20 simulated trials;
  `gpt-realtime-2.1-mini` did not (one in 15 at three sockets).
- **Machine load moves every local number**: a Planner deciding beside Holo made Holo's slow case 5 times slower
  (91 to 455 ms, 2026-12-17-m5). Record the load average and what else runs (the kit's `machine` record does), quit what you can, and never compare
  numbers taken under different loads without saying so.
- **Engine-drawn marks and frame gating change the numbers**: marks helped gpt-4.1-mini (0.23 to 0.90) and hurt the
  local grounding models; gating lowered reaction time on the real page (LFM 190 to 123 ms p50). Say on every number
  whether each was on (the owner has not ruled on either; acceptance runs use both OFF).
- **Qwen3-VL in Ollama reads any image as about 1026 tokens**: cropping or shrinking frames buys nothing in that
  server; a local 30B look at a frame costs 2.7 to 3.1 s of prompt reading (2026-12-18-m5-planner).
- **A fake page flatters wording**: the one-line wording that scored 60/60 on the synthetic page wrote the check line
  16 times in 60 on real prompts (2026-12-18-uat-1-fixes). Confirm prompt changes with `replay` on real prompts.
- **Thinking models need room**: qwen4 with thinking on spent a 2,500-token limit before writing code; on the decision
  set, calls up to 10 s.

## 10. Where the evidence is

`eval/evidence/2026-12-17/` (scripts and summaries only; the raw results, frames and logs it cites were not kept: rerun
the scripts, which use fixed seeds; do not edit): `react/` → `react ...`; `hosted/` (`benchlib.py`, `bench.py`,
`sim.py`, `rt.py`, `rt_sim.py`, `floor.py`, `analyze.py`; `probe_or.py` was written for OpenRouter and never run
there) → `hosted ...`; `pointing/` (`pointeval.py`, `dground.py`, `results.md`) → `pointing run` / `pointing ground`;
`decide/` (prompt research, `score.py`) → `decide` and `tests/test_decide.py`. The kit's unit tests check its frames and
scenes byte for byte against these scripts' generators.

`eval/results/` holds the M5 folders of 6.14, each with its README, raw lines and scripts (do not edit; they are the
record): `2026-12-17-m5/` (`planner_fit.py` → `planner fit`; `run_dground.py` → `pointing ground`; `run_offline.sh` →
`react ...`), `2026-12-18-m5-planner/` (`planner_prompt.py` and `planner_step_*.py` → `planner step`;
`decide_run.py` → `decide --profile` / `decide --provider`; `ctx_fit.py`, `switch_cost.py`, `tokens_split.py` record
only), `2026-12-18-m5-planner-2/` (`check_line.py` → `planner step --variant`; `decide_local2.py`, `routing_probe.py`,
`q1_pull.sh` record only), `2026-12-18-uat-1-fixes/` (`select.py`, `replay.py`, `through_brain.py`, `table.py` →
`replay`; `classify.py`, `refused*.py`, `continuation_variants.py` record only). New kit runs write
`eval/results/<date>/<test>-<time>-<chip>-<ram>gb.json`. The S1 real-page rows and first-action numbers are in [experiments.md](experiments.md);
open bugs and ideas in [todos.md](todos.md).
