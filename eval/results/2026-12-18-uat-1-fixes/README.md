# UAT round 1 fixes: measurements (2026-12-18)

Measurements behind the fixes on branch `wip/uat-fixes` for the bugs in `../2026-12-18-uat-1/README.md`.

Conditions:
- Local Ollama 0.40.13 only, with `qwen3-vl:30b-a3b-instruct-q4_K_M` (the `qwen3-vl-fast` profile). No hosted
  model and no network.
- Nothing ran on the desktop: no Wingman app, no `wingman live/run/bench`, no screen capture, no input events, no
  windows. The model was unloaded with `ollama stop` afterwards.
- Load average was about 1.4 to 1.5 at the start. Other agents were working on the machine.
- Prompts were taken from the round-1 run logs in `~/.wingman/runs/`. The TextEdit run
  (`20261218-012412-…`) was left out entirely, because its prompts hold text from the owner's document. The
  prompts themselves are not copied here. The scripts in `scripts/` rebuild them from the run logs
  (`REPLAY_DIR` = a scratch folder).

## Bug 4 (README bug 5): Planner replies that are only the check line

### What the run logs show (`scripts/classify.py`)

Round 1 has 86 Planner passes outside the TextEdit run (99 with it). Of these:
- 44 are a single `{"check": …, "complete": false, …}` line with no action.
- 4 are a complete check line, which is correct.
- 38 have an action.

All 44 check-only replies look the same:
- `finish` is `stop` (end of turn), never `length`.
- The reply is one line, with no newline after the closing brace.
- They used 25 to 44 output tokens, which is the check object itself.
- The streamed text (the `e:call` conclusion) is the same single line, so no following line was dropped by the
  parser.

So the model ended its turn right after closing the prefilled check object. It was not a stop sequence, not the
token cap, and not the parser.

| Split | Check-only rate (of passes that needed an action) |
|---|---|
| First pass of a task | 3/9 |
| Later passes | 41/73 |
| Right after "YOUR LAST REPLY HAD NO ACTION LINE" (sampled at 0.7) | 28/47 |
| Without that reminder | 16/35 |
| Screenshot attached | 3/12 |
| No screenshot | 41/70 |

The reminder did not help: replies after it were check-only more often, not less.

### Replay on the local model (`scripts/select.py`, `scripts/replay.py`, `scripts/table.py`)

The set is 30 real prompts with no screenshot (the screenshots were not kept in the run logs):
- all 15 passes of the "what app is in front" runs;
- 15 Calculator passes, evenly spaced over the four Calculator runs that were not the skill replay.

In round 1, 21 of these 30 were check-only, 3 were complete, and 6 acted.

Each prompt went through the real `OllamaClient` the way the live brain sends it:
- the live system prompt (skills and automate lines on, as in the round);
- the stable part as its own user message, after the one-off prime;
- the volatile part;
- JSON mode off;
- temperature 0, or 0.7 where the round had sampled warmer after a reminder;
- the live output cap, 300 tokens (`live_max_tokens`; the profile's unset `max_tokens` becomes 600 and the cap
  takes the smaller), as in the round.

Two repetitions per prompt, so 60 replies per variant. Each reply was scored with `protocol.lines` and
`parse_line`:
- "Usable" means the check line comes first, there are no bad lines, and the reply has an action or reports
  complete.
- "Originally no action" counts the 24 prompts whose round-1 reply had no action: 21 check-only and 3 complete.

| Variant | Check line first | Action line present | Complete reported | Usable | Usable, originally no action | Median s | p90 s |
|---|---|---|---|---|---|---|---|
| (a) prefill `{"check":` (as shipped) | 60/60 | 16/60 | 2/60 | **18/60** | 9/48 | 1.14 | 1.65 |
| (b) no prefill | 0/60 | 60/60 | 0/60 | 0/60 | 0/48 | 0.88 | 1.26 |
| (c) no prefill, `Line 1, always: {"check": …` | 16/60 | 50/60 | 0/60 | 6/60 | 4/48 | 1.14 | 1.55 |
| (d) prefill, and a check-only reply continued from `<reply>\n{"action":` | 60/60 | 58/60 | 2/60 | **60/60** | 48/48 | 1.69 | 2.24 |
| (e) prefill, plus a last user line "Reply with the check line, then on the next line the action for its next step." | 60/60 | 59/60 | 1/60 | 60/60 | 48/48 | 1.59 | 2.02 |

What the variants show:
- (a) reproduces the round: the check line is always there, and the action usually is not.
- (b) acts every time, but never writes the check line that the session's completion and plan handling need.
- (c), the wording that scored 60/60 on the fake 60-element page (`../2026-12-18-m5-planner-2/`), writes the check
  line only 16 times in 60 on real prompts.
- (d) and (e) tie on usable replies.

**Chosen: (d)**, as the per-profile setting `live_continue = '\n{"action":'` on `qwen3-vl-fast`. The reasons:
- It changes no wording, so nothing can flip with the next prompt edit, and other models are not affected.
- It only fires on a reply that is a check line with complete false and nothing else. The 18 replies that were
  already usable are unchanged by construction.
- Its cost falls only on the passes it rescues: a second call on a cached prompt, about +0.5 s median per rescued
  pass.

(e) was 0.1 s faster at the median, but it rewrites every pass's prompt, and it reported complete one time fewer.

**Through the shipped code** (`scripts/through_brain.py`, real `make_brain` → `ClientBrain` → `OllamaClient`, the
same 30 prompts, once each): 30/30 usable, 19 of them continued, median 1.55 s. The run log's pass record now has
`"continued": true` on such passes.

This also covers most of README bug 8 (Calculator in conversion mode). In run `-011937-…`, passes 4–12 planned
"Click 'All Clear'" without the action line. With (d), those prompts click All Clear, and prompt 27 enters
3, 7, ×, 4, 9 in one reply.

Limits:
- No screenshot replies were replayed.
- The prompts come from one round on two tasks.
- Whole-task numbers (passes per task, check-only rate) need the next UAT round on the desktop.

## Bug 5 (README bugs 7 and 8): actions re-proposed after a Background-mode refusal, and Calculator's mode

### What the prompt tells the model after a refusal

Run `-011649-…` is the one with five refused `cmd+space` presses. After a refusal, the only trace in the next prompt
is the WHAT YOU DID line. Each line there is cut at `RECENT_CHARS` (140). The refusal text starts with the method
detail, so the line the model saw was:

```
[Google Chrome] Pressing cmd+space -> not done: that needs your real cursor or keyboard (key by hid_keys, after ax_menu: no effect), and Ba…
```

"Background mode never uses them; do it another way" is cut off. Refused actions are not listed anywhere else, and
the line scrolls out after `STEP_RECENT` (6) newer lines.

The second opinion did get the full outcome strings (`sess.recent`, uncut), and still advised "use Spotlight
(cmd+space)". Its advice then sat in the stable part as "ADVICE (you were stuck; follow this now)".

The cascade started with README bug 4: "open app Calculator → ok", yet the target stayed on Chrome. The model
was right that Calculator was not on screen. That is fixed separately: the app list is now read from LaunchServices
by pid.

### Replays of that run's passes 9–16 (`scripts/refused.py`, `scripts/refused2.py`)

These are the 8 passes after the first refusal, 3 repetitions each, with the round's temperatures.

Through the shipped `ClientBrain` (prefill and continuation), "proposes cmd+space again" was:

| Variant | Proposes cmd+space | Reply acts |
|---|---|---|
| As logged | 24/24 | 24/24 |
| Plus a stable-part line `REFUSED IN BACKGROUND MODE (they need the user's cursor or keyboard; never propose them again): press cmd+space` | 24/24 | 24/24 |
| The refusal line reworded to say "Background mode never uses your real cursor or keyboard" first, so it survives the cut | 24/24 | 24/24 |

With the prefill only (no continuation; `refused_replay_prefill_only.jsonl`), it was 19/24 as logged and 16/24
with the line. The difference is replies that had no action at all, not replies that chose something else.

For the second opinion, the call before pass 13 was rebuilt from the logged prompt and full outcome strings, 6
times each way, with and without an "IT CANNOT DO THESE HERE (Background mode refused them …): press cmd+space"
block. Neither version advised cmd+space. The rebuilt call does not reproduce the logged advice (the screen
description it got then was not logged), so this says nothing either way.

**Conclusion:** neither wording changes the choice on this model, so neither was kept in `src`.
- Re-proposing a refused `cmd+space` is the model's judgment, reinforced by its own second opinion's advice.
- The cut refusal line is a real defect in what the engine means to say. Fixing it is a one-line reorder of
  `lanes.NEEDS_CURSOR`, measured above at no effect on this model. It was left out because another branch is
  working in `lanes.py`.

### Calculator in conversion mode (README bug 8)

In `-011937-…`, passes 4–12 were check-only replies whose plan was "Click 'All Clear'". The model had the right
next step, and the replies stopped before it (bug 4 above). Replayed with the continuation, those prompts click
All Clear, and a later prompt keys 3, 7, ×, 4, 9 in one reply. What remains is the model's choice of "Mode"
first, which is its judgment: three clicks on a popup button that changes nothing in the background, then the loop
guard.

## Review: does the continuation end a question, or say the answer again on every pass?

A review found that on the "what app is in front" prompts the continued reply was mostly a `say` with no `done`
(15 of 21), and read that as the answer being spoken again on each pass. That reading leaves out the engine. A
reply with a `say` and no other action, on a request that asks to be told something (`skills.is_question`), ends
the task as "answered" (`engine_looks._after_reply`): there is no next pass. Round 1's run `-012314-…` ended
exactly that way ("✅ answered: The app in front is Google Chrome."). None of the 15 question prompts had the
answer said already (their WHAT YOU DID is "(nothing yet)"), so "the answer was given and it says it again" is not
a state these prompts reach; a said answer is not added to WHAT YOU DID, because the task is over.

Measured again (`scripts/continuation_variants.py`, results in `continuation_variants.jsonl`): the same 30
prompts through the shipped `ClientBrain` on the local model (prefill on, the round's temperatures, the 300-token
cap), 2 repetitions, 60 replies per variant. Each reply is scored by what the engine does with it: it ends the task
(a complete check, `done`, or a `say` on a question), it acts, or nothing. "Ends with the answer" also requires
the ending text to name Chrome, which is the app in front in all 15 question prompts. None of the 15 Calculator
prompts shows the result, so the right reply there acts.

| Variant | Question prompts: ends with the answer | How they ended | Calculator prompts: acts | Continued | Median s |
|---|---|---|---|---|---|
| (a) no continuation | 9/30 | nothing 21, complete 5, answered 4 | 11/30 (nothing 19) | 0 | 1.19 |
| (d) continue from `\n{"action":` (shipped) | 29/30 | answered 19, done 6, complete 4, look 1 | 30/30 | 42 | 1.60 |
| (g) continue from `\n{"` (the model picks an action or another check) | 29/30 | answered 20, done 6, complete 3, look 1 | 30/30 | 39 | 1.67 |

The one question reply in (d) and (g) that does not end is `{"action": "look"}` (it asks for a screenshot).

**Decision: keep (d).** It ends a question with the answer as often as (g) and acts on every Calculator prompt;
(g) buys nothing and is not what was shipped and measured first. A check-only reply is not treated by the engine
as "the goal is met": all 21 round-1 check-only replies said `"complete": false`, and their check text describes
the screen, not an answer.

Fixed in the same review, in `ClientBrain` (tests in `tests/test_models_streaming.py`):
- "continued" was set before the second reply was known to continue the first; a fresh reply (not used) left it
  true. It is set only when the second reply's text is used.
- The second stream is closed explicitly however it ends (a stop, a fresh reply, the reader stopping early). In
  CPython a dropped generator closes at once anyway; an explicit close does not depend on that.
- The pass record kept the second call's prompt tokens only; prompt, cache and thinking tokens now add up both calls.
- A stop during the second call ends it at the next chunk; a stop before it, or a first reply cut at its output cap,
  starts no second call.

The model was unloaded with `ollama stop` afterwards. No desktop, no hosted model.
