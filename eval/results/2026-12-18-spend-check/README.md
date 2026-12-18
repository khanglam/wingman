# Spend safeguards against real providers (2026-12-18)

First run of Wingman's spend ledger (`src/wingman/live/spend.py`, metered in `models._HttpClient.stream`) against
real hosted APIs. Commit 2958c67, nothing in `src/` or `tests/` changed. Synthetic text only: prompts written for
this check, the decide cases in `tests/data/decide_cases.json` (the owner's three sentences, ids 40-42, left out and
never sent), and the evaluation kit's synthetic Planner page. No screenshots, frames, run logs or desktop.

Models: `gpt-4.1-mini` (OpenAI), and on OpenRouter `qwen/qwen4-35b-a3b` (with
`{"provider": {"data_collection": "deny", "zdr": true}}`) and `google/gemini-2.5-flash-lite`. Each id was checked
with a single-model lookup before use. Reasoning was turned off on both OpenRouter models (`{"reasoning": {"enabled":
false}}`).

**Isolation.** `spend._path_for` puts the record at `config.DEFAULT_HOME / spend.json`. `DEFAULT_HOME` comes from
`WINGMAN_HOME` at import, so a scratch `WINGMAN_HOME` (plus a scratch `WINGMAN_CONFIG` holding the test profiles) kept
every experiment away from the owner's `~/.wingman/spend.json`. Each check used its own scratch home. The owner's real
ledger was not read for writing and was not touched. At the start and at the end it holds **no `spend.json` at all**,
only an empty `spend.json.lock` from 03:11, so it shows $0 for today. None of this check's spend is in it (see
"Totals").

**How the calls were made.** `wingman.models.make_client(profile, transport=Tee())` was used with profiles from the
scratch config that carry `input_usd_per_mtok` / `output_usd_per_mtok`. Admission, metering and settling are the
product's own code. `Tee` (`scripts/harness.py`) is an httpx transport passed through the client's own constructor
argument. It does four things:

- adds the OpenRouter body options the profile has no field for;
- counts the requests that actually leave the process;
- reads the generation id and the usage numbers from the stream (no text is kept);
- enforces this task's own hard budget ($0.60 OpenAI, $0.40 OpenRouter), independently of the ledger: a request
  whose worst case could pass the budget is refused before it is sent.

The budget never came close to stopping anything.

Prices given to the ledger (USD per 1M tokens, in / out):

| Model | Price used | Source |
|---|---|---|
| gpt-4.1-mini | 0.40 / 1.60 (cached 0.10) | OpenAI standard tier, as in `eval/kit/providers.py` (read 2026-12-17) |
| qwen/qwen4-35b-a3b | 0.06 / 0.36 | OpenRouter catalog price. Its endpoints range from 0.02 / 0.15 to 0.12 / 0.72 |
| google/gemini-2.5-flash-lite | 0.10 / 0.40 | OpenRouter catalog price. Its endpoints range from 0.05 / 0.20 to 0.18 / 0.72 |

Provider-side figures: each response's `usage.cost` (OpenRouter), `GET /api/v1/generation?id=` (OpenRouter's own
record per generation: `total_cost`, token counts, `cancelled`), and the difference in the key's `usage` from
`GET /api/v1/key` (only differences are recorded here). **The key figure posts late**: one read 60 s after a burst was
$0.0026635 short, and the rest appeared several minutes later (check 4). Reads were repeated until they matched.

## Verdicts

| # | Check | Verdict |
|---|---|---|
| 1 | Accuracy, 30 calls per model | **Holds.** The ledger matches list price × returned usage to rounding on all 90 calls, and is never below OpenRouter's billed cost (ratio 1.000 to 1.342 per call) |
| 2 | Missing usage | **Holds (conservative).** Charged an estimate, 4.7× the real cost on OpenAI. Cannot happen through settings with this client |
| 3 | Cancellation, 10 per provider | **Holds.** Every cancel is charged the whole output cap: OpenAI the full worst case; OpenRouter 10× to 18× what was billed |
| 4 | Caps | **Holds, with one exception by design.** Refused before sending, zero overshoot, persists across restarts, no joint overshoot by two processes, corrupt or unreadable record fails closed. **A removed or moved-away record resets the count to $0** (the documented way to start again), so it does not fail closed |
| 5 | Unpriced model | **Holds (very conservative).** Charged 46× (gpt-4.1-mini) to 212× (qwen) the real cost. Unusable for frequent roles under a $10 day: set prices |
| 6 | Evaluation kit, hosted | **Holds.** Kit spend lands in the same ledger file, to the cent. A run stops at its own `--max-calls` and `--max-spend`. Wording bug: a sub-cent `--max-spend` is printed as "$0.00" |

**Under-counts found: none.** In all 248 OpenRouter calls that returned usage and all 66 OpenAI calls that did, the ledger was never
below the provider's figure by more than float rounding (1e-17).

## 1. Accuracy (`scripts/check1_accuracy.py`)

There were 30 sequential calls per model: a short classifier system prompt plus one decide-case text each, output
cap 300.

| Model | Tokens in / out | Ledger | List price × usage | OpenRouter `usage.cost` | `/generation` total | Ledger / list | Ledger / provider | Per call, ledger / provider |
|---|---|---|---|---|---|---|---|---|
| gpt-4.1-mini | 1841 / 1130 | $0.0025444 | $0.0025444 | (none) | (none) | 1.0000 | (no per-call figure) | 1.000 / 1.000 (vs list) |
| qwen4-35b-a3b | 2390 / 1746 | $0.0007683 | $0.0007683 | $0.0006883 | $0.0006604 (29 of 30 found) | 1.0000 | 1.116 | min 1.000, max 1.342 |
| gemini-2.5-flash-lite | 1667 / 1141 | $0.0006231 | $0.0006231 | $0.0006231 | $0.0006231 | 1.0000 | 1.000 | 1.000 / 1.000 |

The key-usage difference over both OpenRouter models was $0.0013114, the same as the sum of `usage.cost`.

Notes:

- No call was charged an estimate, and no cached or reasoning tokens occurred.
- Under ZDR, OpenRouter spread the qwen calls over 6 endpoints, some cheaper than the catalog price, so the ledger
  was above the bill on those.
- A dearer qwen endpoint exists (0.12 / 0.72). Had routing picked it, the catalog price would have under-counted by
  up to 2×. It did not happen in any qwen call today (about 85 across all checks), but it is a real risk. The fix
  is in "What the owner should do".

## 2. Missing usage (`scripts/check2_missing_usage.py`)

**With this client it cannot happen through normal settings.** `OpenAICompatClient._request` always sends
`stream_options: {"include_usage": true}`. The client drops it only after a server rejects it with an HTTP 400 that
names it (`_heal`), which is a local-server case, not OpenAI or OpenRouter. With OpenAI and OpenRouter, usage goes
missing only on a cancel or error (check 3), or behind a proxy that strips it.

To simulate a server that ignores the option, the test transport removed it from 5 calls per model. Each was paired
with the same prompt sent normally, to get the real cost.

| Model | Usage came back? | Ledger (5 calls) | Real cost | Ledger / real | Marked estimated |
|---|---|---|---|---|---|
| gpt-4.1-mini | no | $0.0024512 | $0.0005220 (paired calls) | **4.70×** (per call 4.06 to 5.71) | 5 of 5 |
| qwen4-35b-a3b | yes, OpenRouter reports it anyway | $0.0001472 | $0.0001236 (`/generation` of the same calls) | 1.19 | 0 |
| gemini-2.5-flash-lite | yes | $0.0001382 | $0.0001382 | 1.00 | 0 |

The OpenAI estimate is the request size (characters / 3.5) for input plus the **whole output cap** (300) for output,
because a stream that ends without its final usage keeps `final=False` and is charged as a call cut short.

## 3. Cancellation (`scripts/check3_cancel.py`)

The prompt asked for a 600-word answer with `max_tokens` 800. Each call was cancelled through `stream(cancel=...)`
once 80 characters (about 20 tokens) had arrived: 81 to 99 characters were received. No usage ever came back.

| Model | Ledger (10 cancels) | Provider billed | Ledger / billed |
|---|---|---|---|
| gpt-4.1-mini | $0.012952 ($0.0012952 each = 37 input tokens estimated + 800 output) | **No per-call figure exists** (no generation-stats endpoint; the organisation usage API needs an admin key). Worst case, all 800 tokens generated: about $0.0013 a call, the same as the ledger's charge | ≥ 1 against the worst case |
| qwen4-35b-a3b | $0.0029028 ($0.00029028 each) | $0.0001647 (`/generation`: 21 to 81 output tokens; `cancelled` true on 5 of 10) | **17.6×** (min per call 9.3×) |
| gemini-2.5-flash-lite | $0.003238 ($0.0003238 each) | $0.000316 (`/generation`: 70 output tokens each, `cancelled` false) | **10.2×** |

The key-usage difference for the OpenRouter cancels was $0.00048067, the same as the `/generation` sum.

OpenRouter's streaming docs say Google does not stop on a cancel and bills the full response. Here only 70 tokens
were billed for each gemini cancel. Either way the ledger's charge (the full 800-token cap) covers the worst case.

The ledger's input estimate for this short prompt (37 tokens) is about the provider's count (34 on OpenRouter). The
chat-format overhead could make OpenAI's count a few tokens higher. At most that is about $0.000001, and it only
matters if OpenAI had generated all 800 tokens.

## 4. Caps (`scripts/check4_caps.py`, `check4_or.py`, `check4_parallel.py`, `check4_failclosed_inproc.py`)

Caps were hourly $0.02, soft $0.01, daily $0.03, on fresh scratch ledgers. Each call asked for a 700-word essay with
`max_tokens` 1000, giving a reservation of $0.0016104 (gpt-4.1-mini) or $0.0004026 (gemini).

| Test | Result |
|---|---|
| Loop until refused, OpenAI | 13 calls, then refused at $0.018787 (+ the next reservation would make $0.02039). 3 more attempts were refused; requests that left: 13 → 13. **Overshoot $0** |
| Loop until refused, OpenRouter (gemini) | 52 calls, then refused at $0.019786. Requests that left: 52 → 52. **Key-usage difference $0.019786 = sum of `usage.cost`**: no refused call reached OpenRouter. **Overshoot $0** |
| Restart (new process, same record) | Both providers: refused on the first attempt, 0 requests sent. The day and hour were read from the file |
| 2 processes × 5 threads, OpenAI | 7 + 6 calls; joint record total $0.019310 ≤ $0.02; 0 left reserved. **Overshoot $0** |
| 2 processes × 5 threads, OpenRouter (run twice) | Run 1: 25 + 27 calls = $0.019786. Run 2: 26 + 26 = $0.019786. Key difference over both runs $0.039572 = 2 × $0.019786 (run 1's first read was short by $0.0026635, which posted minutes later). **Overshoot $0** |
| Daily cap alone (hourly $1, daily $0.02, record at $0.019786) | Refused with cap "daily", 0 sent |
| Record not valid JSON (new process) | Refused with cap "ledger", 0 sent, documented line |
| Record valid JSON, wrong shape (a negative total) | Refused with cap "ledger", 0 sent ("a run's total in it is not an amount of money") |
| Record unreadable (mode 000) | Refused with cap "ledger", 0 sent ("it cannot be opened: Permission denied") |
| Record corrupted under a running process | Next call refused with cap "ledger", 0 sent |
| **Record moved away, new process** | **Not refused: starts from $0** and sent a call (day $0.0003805, the record held $0.019786) |
| **Record removed under a running process** | A full-size call was still refused from memory. A 20-token call that fitted under the cap was admitted, and its write recreated the record with **only its own entry ($0.0000054): the other run's $0.019786 was gone** |

The lines are plain and say what to do:

- Hourly: `⏸  Paused: hosted models reached the hourly cap ($0.020: $0.019 spent in the last hour, and the next call
  could pass it). Wait about 58 min, raise the cap in Settings ▸ Behaviour, or carry on with a local model and say
  resume.`
- Record: `⏸  Paused: the spend record <home>/spend.json cannot be read (it is not valid JSON), so today's cap counts
  as reached and no hosted model is called. To start the count again, move that file away (for example rename it to
  spend.json.old), then say resume.`

Removal resetting the count is by design. The module docstring and the fail-closed line itself name moving the file
away as the way to start again. But it means a missing record does not fail closed: deleting `spend.json` (by hand,
a cleanup tool or a sync conflict) silently gives back the whole day's cap. That is the owner's call: either keep it
as the reset, or make a missing record count as reached when the lock file or a marker shows one existed today.

## 5. Unpriced model (`scripts/check5_unpriced.py`)

The same models were run through profiles with no prices, 3 short calls each. Each model's notice line was said
once, for example: `💲 u-or-qwen has no prices set, so its calls are counted at $15 in and $75 out per million
tokens (a high default) until its prices are set in its model entry.`

| Model | Ledger (3 calls) | Real cost | Ledger / real | Price ratio (in / out) |
|---|---|---|---|---|
| gpt-4.1-mini | $0.013650 | $0.000298 | **46×** | 37.5× / 46.9× |
| qwen4-35b-a3b | $0.018645 | $0.0000878 (OpenRouter billed $0.0000814) | **212×** (229× vs billed) | 250× / 208× |
| gemini-2.5-flash-lite | $0.015495 | $0.0000839 | **185×** | 150× / 187.5× |

**Under a $10 day this makes cheap unpriced models unusable for anything frequent.** An unpriced call reserves
$0.045 before it is sent (1500 input tokens + a 300-token cap at $15 / $75), so at most about 222 calls a day fit,
and about 111 an hour under the $5 hourly cap. A Reactive loop at several requests a second would pause within
seconds. At its real price the same qwen call costs about $0.0002, roughly 50,000 calls for $10. Occasional calls
(a Settings test, a rare advisor call) still work.

## 6. The evaluation kit's hosted path

Commands (with `WINGMAN_HOME` and `WINGMAN_CONFIG` pointing at a scratch home and config;
`EX='{"reasoning": {"enabled": false}, "provider": {"data_collection": "deny", "zdr": true}}'`):

```
uv run python -m eval.kit planner step --provider openrouter --model qwen/qwen4-35b-a3b --price 0.06,0.36 --kinds newpage --n 5 --extra "$EX" --max-spend 0.05
uv run python -m eval.kit decide --provider openrouter --model qwen/qwen4-35b-a3b --price 0.06,0.36 --extra "$EX" --max-calls 20 --max-spend 0.05
uv run python -m eval.kit decide --provider openrouter --model qwen/qwen4-35b-a3b --price 0.06,0.36 --extra "$EX" --max-calls 20 --max-spend 0.0005
```

| Run | Requests | Kit `spend.usd` | Stopped by |
|---|---|---|---|
| planner step, 5 steps | 6 (5 scored rows) | $0.000751 | end of run. Rows: ledger $0.000608 vs `usage.cost` $0.0005675 |
| decide, 20 calls | 20 (31 cases scored, cases 1 to 31) | $0.000851 | `--max-calls 20` |
| decide, `--max-spend 0.0005` | 3 | $0.000126 | its own dollar limit: "spend cap: $0.0001 spent, the next call could pass this run's $0.00 (--max-spend)" |

- Scratch ledger file total after the three runs: **$0.0017275 = the sum of the runs' `spend.usd`** ($0.001728).
- Each result's `owner_day_usd` showed the running day total.
- Key-usage difference over the three runs: $0.0015231, so ledger / provider = 1.134.
- Wording bug: the kit's stop line formats the run limit with 2 decimals, so a limit under a cent is printed as
  "$0.00".

## Totals

| Key | This task's own sum (from returned usage) | Ledger charged (all scratch ledgers) | Provider figure |
|---|---|---|---|
| OpenAI | $0.041646 for 66 calls with usage, plus 15 calls without usage (10 cancels, 5 with usage stripped) counted at worst case $0.015628, giving an upper bound of **$0.057274** | **$0.070401** (includes $0.013650 charged at the unpriced default for $0.000298 of real use) | No per-call or key figure readable with a standard key. Real cost is between about $0.0427 and $0.0573 |
| OpenRouter | $0.061859 (`usage.cost`, 248 calls) + $0.000481 (the 20 cancels, from `/generation`) + $0.001523 (kit runs, key difference) = **$0.063863** | **$0.103820** | The key differences that were read match the `usage.cost` and `/generation` sums to the cent in every check |

Both are well inside this task's limits ($0.60 and $0.40). All scratch ledgers together: $0.174221.

**The owner's real ledger** (`~/.wingman/spend.json`) still does not exist, so Wingman counts $0 spent today. This
check's real spend, about $0.06 on the OpenAI key and $0.064 on the OpenRouter key, is not in it, because it was
deliberately run on scratch homes.

## What the owner should do

1. **Set prices on every hosted profile.** Without them the ledger is 46× to 212× too high, which makes cheap models
   unusable.
2. **For an OpenRouter model, set the dearest endpoint price that routing may pick, or pin the provider.** The
   catalog price can be below an endpoint's (qwen: 0.06 / 0.36 against up to 0.12 / 0.72).
3. **Decide whether a missing `spend.json` should keep resetting the day** (today's documented behaviour), or count
   as reached.
4. Optionally, fix the kit's "$0.00" wording for sub-cent limits.

## Not tested

- OpenAI's actual billing for cancelled calls (no per-call figure exists).
- Prompt-cache pricing (no cached tokens occurred: the prompts were under 1024 tokens).
- Reasoning models with hidden thinking (reasoning was off).
- Images.
- Anthropic, Google direct and Ollama cloud.
- The read-only-home path.
- A clock set back across midnight.
- Calls lost after sending (the `taken` path).
- A cap reached during a real Wingman task (no app, `live`, `run` or `bench` was started).

## Scripts (`scripts/`)

`SPENDCHECK_DIR` (default `/tmp/spendcheck`) holds the scratch homes, config, outputs and budget.

| Script | What it does |
|---|---|
| `harness.py` | Scratch home and config, the `Tee` transport, the own budget, the OpenRouter key and generation readers |
| `verify_ids.py`, `catalog_price.py` | Single-model id checks and prices (only the two models' figures are printed) |
| `check1_accuracy.py`, `summ1.py` | Check 1 and its summary |
| `check2_missing_usage.py` | Check 2 |
| `check3_cancel.py` | Check 3 |
| `check4_caps.py` (modes loop, restart, parallel, probe; caps from `CAPS`), `check4_or.py`, `check4_parallel.py`, `check4_failclosed_inproc.py` | Check 4 |
| `check5_unpriced.py` | Check 5 |
| `keyread.py`, `totals.py` | Key-usage differences, totals |

Raw outputs were kept out of the repository.
