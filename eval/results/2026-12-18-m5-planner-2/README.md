# Planner on the M5 with 32 GB, part 2, 2026-12-18: qwen4 locally, the 30B's check line, qwen4 on OpenRouter under ZDR

This folder follows `../2026-12-18-m5-planner/` and reuses its scripts and methods so the numbers can be compared:
- the fake 60-element Planner step (`planner_prompt.py`, built from Wingman's own `live_system_prompt`,
  `LiveContext` and `step_elements`);
- the 106-case decide set (`decide_run.py`, scored as the `realmodel` test scores it);
- the hosted client with its spend cap (`hosted.py`).

New scripts are in `scripts/`. `make_tables.py` prints the tables below from the jsonl files.

Conditions:
- Three other agents were running pytest suites and one headless Chrome on this machine. Load average (1 min) was
  1.0 to 4.3, and is shown per row.
- Free memory with the 30B loaded was 9 to 20% (`kern.memorystatus_level`).
- System swap used was 4.3 to 7.6 GB and rose during the runs. Other processes share it, so none of it can be put
  down to Ollama; the per-phase swap-written method of part 1 was not needed, because Q1 never loaded a model.
- Timings are probably somewhat inflated against a quiet machine. Part 1's base rows were measured at load 1.0 to
  2.1, and today's base rows are within 2% of them in median, so the inflation looks small.
- Nothing ran on the desktop: no Wingman app, `wingman live/run/bench`, visible browser, screen capture or input
  events. All Ollama models were unloaded at the end.
- **Frame gating OFF and engine-drawn marks OFF**. Neither applies to the text-only step and the decide set.

## Q1. Does local qwen4 (`qwen4:35b-a3b-q4_K_M`) fit alone? No, and Ollama 0.40.13 cannot pull it (`q1_pull.sh`, `q1_pull.jsonl`)

`ollama pull qwen4:35b-a3b-q4_K_M` on Ollama 0.40.13 stopped at the manifest and downloaded nothing:

```
Error: pull model manifest: 412:
The model you are attempting to pull requires a newer version of Ollama.
```

The API (`/api/pull`) returns the same text. Ollama was not upgraded, reinstalled or reconfigured, so Q1 stops
here. No load, step, decide or image numbers exist for local qwen4 on this machine.

The registry's own files for the tag can be read without Ollama, and they settle the rest:

| Item | Value |
|---|---|
| Required Ollama (config blob, `"requires"`) | **0.40.21** (the doctor note's "reported" version is the registry's stated requirement) |
| Model family / size (config blob) | `qwen4exp`, `"model_type": "56.4B"`, Q4_K_M |
| Weights file `qwen4-35b-a3b-q4_K_M.gguf` | **36.08 GB** (36,078,191,648 bytes) |
| Vision projector `mmproj-qwen4-35b-a3b-bf16.gguf` | 0.90 GB |
| Params blob | includes `draft_num_predict: 4` (built-in draft decoding) |

**It cannot fit here even with a newer Ollama.** The files are 36.98 GB before any context, against 32 GB of RAM.
The handoff (section 8) says "about 21 GB loaded", and `docs/experiments.md` recorded 20.7 GiB on the M3 Max. The
tag as served today is a different, larger file. My guess is that it was re-pushed since, but no digest from the
M3 Max was kept to compare, so that stays unverified. The size and the "56.4B" both come from the registry; the
file was not downloaded.

## Q2. Can the 30B write the check line structurally? Yes: prefill the assistant turn (`check_line.py`)

**What the reply format allows.** The live brain (`live/brains.py ClientBrain`) turns JSON mode off, because the
reply is JSON Lines: a `{"check": ...}` line, then up to 6 action lines, each parsed and run as it streams in
(`protocol.lines` and `parse_line`). Ollama's `format` constrains the reply to one JSON value. A full-reply schema
therefore does not apply to this format, and the measurement shows it:
- `fmt_check` (a schema for the check object) gives the check line 20 of 20 times and nothing after it.
- `fmt_wrap` (one object holding check, complete, next and an `actions` array) works, but it is a protocol change.
  `src` would have to parse the object, and actions could no longer run line by line as they stream. It was
  measured only to see the ceiling.

**Method.**
- The fake Planner step and the same call as part 1's `planner_step_local.py`: temperature 0, seed 0, think off,
  256 output tokens at most, num_ctx 16384, the 30B alone.
- 20 trials per kind after one unrecorded warm-up.
- Each variant starts with the model unloaded and reloaded. Ollama keeps several cached prompt slots, and base,
  fmt and prefill send identical prompts, so without this a later variant would look faster than it is.

**Scoring.** Every reply is read the way the session reads it, with `protocol.lines` and `parse_line`:
- *Check line first*: the first line is a Check.
- *Bad lines*: lines that parse to nothing, Invalid or Unknown. Examples: two objects on one line, or a trailing
  "(pass 24)".
- *Off-page labels*: actions whose label is on no element (for example, clicking the value "Price (lowest)").
- *Usable*: no bad line, no off-page label, and the reply acts or reports complete.
- *Picks cheapest nonstop*: of the replies that click a "Select flight k", how many chose the cheapest Nonstop row.
  The fake page's rows are known. This is a task-correctness hint.
- *Agrees with base*: the same first action as the unconstrained reply. It is low for every changed variant because
  the base reply was often wrong in shape (a ramble of 5 to 8 actions ending in a "say" that claims it reached
  payment), so it is not a quality measure on its own.

| Variant | Kind | Check line first | Usable | Bad lines | Off-page labels | Picks cheapest nonstop | Agrees with base | First token med / p90 ms | Total med / p90 ms | Out tokens med | Load (1/5/15 min) start to end | Free % start / end |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | cold | 4/20 | 16/20 | 6 | 1 | 11/13 | 20/20 | 2050 / 2170 | 2500 / 5309 | 16 | 1.64 1.38 1.50 to 1.19 1.28 1.45 | 15 / 9 |
| base | newpage | 6/20 | 16/20 | 6 | 2 | 11/13 | 20/20 | 1180 / 1221 | 1836 / 3332 | 31 | 1.17 1.27 1.45 to 1.39 1.32 1.46 | 9 / 11 |
| base | tail | 3/20 | 18/20 | 0 | 2 | 12/12 | 20/20 | 294 / 303 | 616 / 1600 | 16 | 1.39 1.32 1.46 to 1.78 1.40 1.48 | 10 / 9 |
| fmt_check | cold | 20/20 | 0/20 | 0 | 0 | 0/0 | 0/20 | 2074 / 2129 | 2879 / 3244 | 37 | 2.04 1.46 1.50 to 1.61 1.42 1.48 | 19 / 14 |
| fmt_check | newpage | 20/20 | 0/20 | 0 | 0 | 0/0 | 0/20 | 1084 / 1149 | 2055 / 2174 | 42 | 1.48 1.40 1.47 to 1.37 1.39 1.47 | 13 / 10 |
| fmt_check | tail | 20/20 | 0/20 | 0 | 0 | 0/0 | 0/20 | 314 / 336 | 1236 / 1477 | 40 | 1.37 1.39 1.47 to 1.97 1.52 1.51 | 10 / 10 |
| fmt_wrap | cold | 20/20 | 20/20 | 0 | 0 | 17/20 | 11/20 | 2195 / 2297 | 3460 / 3896 | 56 | 1.89 1.51 1.51 to 2.50 1.78 1.60 | 19 / 9 |
| fmt_wrap | newpage | 20/20 | 20/20 | 0 | 0 | 16/20 | 10/20 | 1124 / 1171 | 2490 / 2617 | 62 | 2.30 1.75 1.59 to 2.54 1.90 1.66 | 9 / 10 |
| fmt_wrap | tail | 20/20 | 20/20 | 0 | 0 | 20/20 | 10/20 | 297 / 306 | 1604 / 1736 | 60 | 2.54 1.90 1.66 to 1.94 1.81 1.63 | 10 / 9 |
| **prefill** | cold | **20/20** | **20/20** | 0 | 0 | 15/20 | 11/20 | 2088 / 2166 | 2976 / 3369 | 44 | 1.79 1.78 1.62 to 1.71 1.75 1.62 | 19 / 14 |
| **prefill** | newpage | **20/20** | **20/20** | 0 | 0 | 18/20 | 9/20 | 1072 / 1129 | 2054 / 2158 | 48 | 1.57 1.72 1.61 to 1.88 1.80 1.65 | 13 / 10 |
| **prefill** | tail | **20/20** | **20/20** | 0 | 0 | 20/20 | 10/20 | 302 / 316 | 1272 / 1387 | 46 | 1.88 1.80 1.65 to 4.25 2.34 1.84 | 10 / 9 |
| **w_line1** | cold | **20/20** | **20/20** | 0 | 0 | 16/20 | 11/20 | 2089 / 2186 | 3154 / 3433 | 51 | 3.99 2.31 1.84 to 1.83 2.03 1.77 | 20 / 13 |
| **w_line1** | newpage | **20/20** | **20/20** | 0 | 0 | 17/20 | 7/20 | 1042 / 1132 | 2032 / 2232 | 50 | 1.76 2.01 1.76 to 1.46 1.91 1.74 | 13 / 10 |
| **w_line1** | tail | **20/20** | **20/20** | 0 | 0 | 20/20 | 10/20 | 290 / 298 | 1262 / 1376 | 47 | 1.34 1.88 1.73 to 2.49 2.11 1.81 | 10 / 9 |
| w_end_sys | cold | 20/20 | 20/20 | 0 | 0 | 17/20 | 10/20 | 2070 / 2121 | 3132 / 3641 | 54 | 2.37 2.10 1.81 to 1.74 1.93 1.76 | 20 / 15 |
| w_end_sys | newpage | 13/20 | 20/20 | 0 | 0 | 14/15 | 13/20 | 1018 / 1067 | 2038 / 2209 | 50 | 1.68 1.92 1.76 to 1.24 1.78 1.71 | 14 / 9 |
| w_end_sys | tail | 12/20 | 19/20 | 0 | 1 | 14/14 | 17/20 | 282 / 292 | 1244 / 1360 | 48 | 1.38 1.80 1.72 to 1.05 1.70 1.69 | 9 / 10 |
| w_end_user | cold | 19/20 | 19/20 | 2 | 0 | 16/19 | 11/20 | 2030 / 2073 | 3066 / 3387 | 52 | 1.20 1.72 1.69 to 1.95 1.81 1.72 | 19 / 10 |
| w_end_user | newpage | 14/20 | 18/20 | 4 | 1 | 13/16 | 13/20 | 1016 / 1094 | 1982 / 2527 | 47 | 2.04 1.83 1.73 to 2.30 1.91 1.77 | 10 / 10 |
| w_end_user | tail | 15/20 | 19/20 | 3 | 0 | 18/18 | 11/20 | 320 / 326 | 1246 / 1367 | 47 | 2.30 1.91 1.77 to 1.65 1.79 1.73 | 10 / 9 |

The base rows reproduce part 1 exactly (4, 6 and 3 of 20; the run is deterministic at temperature 0 and seed 0).

**(b) Prefill works on Ollama 0.40.13 with this model.** A trailing assistant message `{"check":` is continued, not
answered as a new turn. The text picks up mid-object (` "screen shows ...", "complete": false, ...}`), and the
prompt grows by 4 tokens. Results:
- Check line first: 60 of 60.
- Usable: 60 of 60, with no bad lines and no off-page labels, against 50 of 60 usable and 12 bad lines for base.
- Picks the cheapest nonstop in 53 of 60 picking replies (88%), against base's 34 of 38 (89%): no worse. An
  independent review of the scorer found that the table's pick column also counts clicks the session would never
  run, because they come after a refused action. Counted the session's way, base is 29 of 33 (88%), and prefill and
  w_line1 stay at 53 of 60.
- The rambles and "say" claims are gone. 58 of 60 replies are a check line and one action, against base, where 10 of 60 replies ran to 3 to 8
  actions and 4 ended in a "say".

The cost is the check line itself, about 30 more output tokens, or roughly +0.4 to +0.7 s total per step at about
50 tok/s. The first *action* arrives that much later. First token (prompt reading) does not change.

**(c) Smallest wording change: `w_line1`, one line, for this model only.** In `LIVE_SYSTEM`, replace

```
First: {"check": "<under 10 words: screen vs request>", "complete": false, "next": "<rest of plan>"}
```

with

```
Line 1, always: {"check": "<under 10 words: screen vs request>", "complete": false, "next": "<rest of plan>"}
```

It scores the same as prefill: 60 of 60 check lines, 60 of 60 usable, 53 of 60 cheapest picks, and the same
timing. The other two candidates were weaker:
- `w_end_sys`, a line appended to the system prompt ("Every reply starts with the check line, even when the next
  action is obvious."): 45 of 60.
- `w_end_user`, a line at the end of the user message ("Reply now: the check line first, then the actions."): 48 of
  60, and bad lines remained.

The wording is not in `src/`: it is a candidate. It changes the system prompt, which every model shares, so it
needs per-model handling, or a re-check on qwen4 and the hosted models before it applies to them.

**Decide set with structural options (`decide_local2.py`).** The decide reply is a single JSON object, so a schema
does apply there. Three runs on the real `OllamaClient`, through part 1's `decide_run.py` unchanged:
- `json`: unchanged (`format: "json"`), today's baseline.
- `schema`: `format` is a JSON schema with `kind` limited to the five kinds and optional booleans.
- `prefill`: no format, with a trailing assistant message `{"kind": "`.

| Run | Kinds /106 | triage15 | long24 | told16 | owner /3 | Sec per call med / p90 | Load at start |
|---|---|---|---|---|---|---|---|
| qwen3-vl-fast, json (baseline) | 94 | 14 | 19 | 8 | 3 | 0.347 / 0.406 | 1.73 |
| qwen3-vl-fast, schema | 94 | 14 | 19 | 8 | 3 | 0.359 / 0.420 | 1.67 |
| qwen3-vl-fast, prefill | 94 | 14 | 20 | 8 | 3 | 0.318 / 0.353 | 1.82 |

All three runs miss the same 12 cases, and they match part 1's misses. Six are told16 corrections taken as act,
two are told16 corrections taken as control, and three are acts taken as teach. A further act ("stop doing that and
open Notes") is taken as control. These misses are judgment, not format, and no structural option touches them.

The Planner wording candidate does not touch the decide prompt (`decide.SYSTEM` is separate), so it cannot move
the decide set. The `json` re-run confirms the set is unchanged today: 94, with identical misses.

## Q3. qwen/qwen4-35b-a3b on OpenRouter under the strictest no-retention setting (`routing_probe.py`, `run_hosted.sh`)

**Documented settings.** These come from OpenRouter's provider-routing and ZDR documentation, fetched 2026-12-18.
The `provider` request object has:
- `data_collection: "deny"`: only providers that do not collect user data.
- `zdr: true`: only Zero Data Retention endpoints. It works as an OR with the account and guardrail settings, so a
  request can only tighten them. It also admits "Safety Retention" endpoints unless the account or guardrail is set
  to "ZDR only", and that is an account setting, not a request field.
- `only`, `ignore` and `order` with `allow_fallbacks`: provider allow and deny lists.

The docs say in-memory prompt caching is not counted as retention. The strictest per-request setting is therefore
`{"data_collection": "deny", "zdr": true}`, and that is what was used. Account settings were not changed. No
`only` list was set, because a fixed provider list would be a choice of vendor, and that is the owner's.

**What the API returned, in general terms.** These listings were read and not kept:
- OpenRouter's ZDR endpoint list (`/api/v1/endpoints/zdr`) has 12 of this model's 17 endpoints, from 10 providers.
- None of the 12 is marked Safety Retention, so for this model today `zdr: true` already means ZDR only.
- The ZDR endpoints run fp4, fp8 or bf16 builds, at $0.02 to $0.12 per million input tokens.

| Routing probe (10 newpage steps each) | Served | Served by a ZDR-listed provider | Distinct providers |
|---|---|---|---|
| `data_collection: "deny"`, `zdr: true` | 10/10 | **10/10** | 6 |
| default (no `provider` object) | 10/10 | 8/10 | 6 |

**The model is still served under the restriction.** Default routing sent 2 of 10 calls to providers outside the
ZDR list. Scores and timings under the restriction are below, from part 1's scripts unchanged (temperature 0,
reasoning off, 256 output tokens at most for the step, 1000 for decide), with today's default routing beside them.

| Routing | Kinds /106 | triage15 | long24 | told16 | owner /3 | Sec per call med / p90 | USD for the set |
|---|---|---|---|---|---|---|---|
| data_collection deny + zdr | **106** | 15 | 23 | 16 | 3 | 0.400 / 0.773 | 0.00214 |
| default | **106** | 15 | 24 | 16 | 3 | 0.382 / 0.644 | 0.00188 |

| Routing | Kind | First token med / p90 ms | Total med / p90 ms | Prompt / cached tokens med (max cached) | Out tokens med | Check line first | USD per step | USD/h at 3 s | USD/h at 10 s |
|---|---|---|---|---|---|---|---|---|---|
| data_collection deny + zdr | newpage | 275 / 634 | 600 / 1014 | 1607 / 0 (0) | 77 | 18/20 | 0.000119 | 0.14 | 0.04 |
| data_collection deny + zdr | tail | 290 / 617 | 536 / 1070 | 1608 / 1152 (1152) | 82 | 17/20 | 0.000079 | 0.10 | 0.03 |
| default | newpage | 465 / 882 | 735 / 1251 | 1607 / 0 (0) | 66 | 19/20 | 0.000115 | 0.14 | 0.04 |
| default | tail | 284 / 972 | 681 / 1988 | 1608 / 960 (1600) | 79 | 17/20 | 0.000079 | 0.10 | 0.03 |

The restriction costs nothing measurable. The scores are the same: long24 23 against 24 is one case, at the bar of
23 or more, and the providers differ between calls. Cost per step is the same, and latency is no worse; the
restricted run happened to be faster. qwen4 still skips the check line in 2 or 3 of 20 steps. Prefill was not
tried on the hosted model.

**Spend (from returned `usage.cost`; ledger outside the repo): OpenRouter $0.0147 in 244 calls** (routing probe
$0.0023, decide $0.0040, Planner step $0.0084), against the $0.50 cap. The endpoint listings are free. There were
no OpenAI calls.

## Recommendation

- **Local Planner on this machine: the 30B (qwen3-vl-fast) with prefill.**
  - qwen4 alone is out: Ollama 0.40.13 refuses the tag, and today's tag is 37 GB of files on a 32 GB machine.
  - Prefill and the one-line wording tied on the check line (60 of 60), usability (60 of 60) and row choice.
  - Prefill is preferred because it does not depend on wording that can flip with the next prompt edit (handoff:
    "one extra line can flip a small model"), and it leaves the shared system prompt alone.
  - In code it is a trailing assistant message in `OllamaClient._request` for the live brain, with the prefix put
    back in front of the streamed text before `protocol.lines`. That is a `src` change for the owner to approve;
    it was not made.
  - The wording (`w_line1`) is the fallback for servers that do not continue an assistant turn.
  - Neither fixes the decide set's 94/106: the told16 misses are judgment.
- **Cheaper hosted option: qwen/qwen4-35b-a3b on OpenRouter with `provider: {"data_collection": "deny", "zdr":
  true}`.**
  - 106/106 on the decide set.
  - Step medians 0.54 to 0.60 s total, p90 about 1.0 to 1.1 s.
  - $0.10 to $0.14 per hour at one step every 3 s.
  - Every call stayed on ZDR-listed providers, at no measurable cost in score, price or speed.
  - It still misses the check line 2 or 3 times in 20.

## Unverified / limits

- The scorer (`common2.score`) is stricter than the session in one way: lines that parse to nothing count as bad,
  where the session skips them. It is more lenient in two: it matches labels by substring, and it lists actions
  past a stop point, such as a refused action, a second check or a look. The independent review found these
  affect only base and the w_end_* rows (about 10 usable flags and 7 picks), not prefill or w_line1. Its `acts`
  and `agree` fields count non-action lines too; neither is used for a conclusion.
- The local calls send `think: false`; the live client sends no `think` field for this profile.

- The registry sizes are not checked against a download. The tag was not pulled (the 412 stops it), so the 36.08 GB
  and "56.4B" are the registry's numbers.
- Why the M3 Max saw 20.7 GiB is unknown; whether the tag changed cannot be checked without the old digest.
- Whether qwen4 would run on a newer Ollama here was not tried, by instruction. Its size says it would not fit in
  RAM anyway.
- The 10-minute sustained swap test for qwen4 was not run, because there was no model to run.
- Prefill and wording were measured on the fake page only, at 256 output tokens; the real profile allows 600.
  - "Picks cheapest nonstop" is a hint, not a task score: it counts only replies that click a Select button and
    ignores whether the form should have been fixed first.
  - Prefill was not tried with a screenshot attached, nor with the client's one-off prime request
    (`_prefix_request`).
- Whether a ZDR provider honours ZDR is OpenRouter's statement, not something tested here. "Served by a ZDR-listed
  provider" compares the provider name in each response with the ZDR list.
- Hosted latency is one network over about 10 minutes, with six providers in rotation.
- Memory and timing come from a busy machine (three pytest agents and a headless Chrome). System swap rose from 4.3
  to about 7.5 GB during the local runs, and that cannot be put down to Ollama.
