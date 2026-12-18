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
- no output cap (the round's profile had none either; see "Other findings").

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

## Other findings

- **The live output cap does not apply to `qwen3-vl-fast`.** `protocol.reactive_profile` caps the live brain at
  `min(profile.max_tokens, live_max_tokens)`. The profile's `max_tokens` is 0 ("the provider's default"), so the
  result is 0, and `num_predict: 0` reaches Ollama as no cap. Replies in the round and in these replays ran to 114
  tokens. This was not changed here, because it is outside these bugs.
