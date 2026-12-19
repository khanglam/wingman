# The engine's event stream

What renderers (the panel, `agent.log`) consume. Types: `src/wingman/live/events.py` (one module, frozen
dataclasses). The engine (`live/engine.py`) publishes every event through one `events.Stream`: each goes to one sink,
`sink(event)` (a renderer's own publish, which fans out), and to the task's `run.jsonl` as
`{"event": "e:<kind>", "ts": ..., ...fields}`. `events.read_jsonl(path)` replays a run as the same events, so a
finished task renders the same rows it did live.

Every event has `kind` (class constant), `ts` (wall clock, `time.time()`, rounded to ms) and `task` (the task's number
in this session, 0 between tasks; background learning's events carry the task it was submitted for, `events.from_task`). Text is plain and untruncated; renderers shorten. Nothing here is coordinates,
element ids or JSON meant for a person, except `Call.conclusion` (an acting model's reply is a few JSON lines) and
`ActionEnd.outcome` (the runner's own words, for `agent.log`).

| kind | fields | when |
|---|---|---|
| `task_start` | request, app, window, site | a request became a task (site: a page's host, `*.ext`, or "") |
| `task_end` | outcome, result, learned, cost, spend, day_cost | outcome: `done` · `answered` · `already_done` · `failed` · `stopped` · `waiting` · `dry_run`; result: one sentence, untruncated; learned: lines (may be empty); cost: the task's hosted spend (USD, list prices; 0 for a local-only task); spend: the same by role and model, items `{role, model, cost, calls, estimated}` (estimated: calls whose usage came back incomplete, filled with a high estimate); day_cost: today's hosted spend after it |
| `learned` | lines | background learning finished for the last task (skills saved, lessons kept) |
| `status` | state, detail | idle · listening · thinking · loading · acting · watching · waiting · confirm · paused · error · done · stopped · observing |
| `target` | app, window, pid, why | the window a task works in (its working window, pinned by window number: `live/working_window.py`): set, changed (it opened an app, a page or its own new window, because the one open was his), re-established after a take-over or resume |
| `run_dir` | path | the task's folder (the card's "Open log") |
| `model` | role, name, where, reason | the acting model (header chip): at every task start and on every switch. role: `text brain` or `reactive model`; where: `local` or `cloud` (from `settings_model.leaves_mac`); reason: `default`, `--brain fast`, `you picked it`, `the advisor takes over`, `the advisor hands back` |
| `call_start` | id, role, model, cloud | a model call began (live timer) |
| `call` | id, role, model, cloud, seconds, conclusion, reasoning, first_token_s, error | every model call, finished, the acting model's too. role: `text brain`, `reactive model`, `triage`, `checking`, `careful`, `coder`, `deep coder`, `advisor`, `read-back` (a demonstration's wording of what you showed). cloud: what it was sent left the Mac. seconds: measured. reasoning: the thinking it returned, or `None` |
| `thought` | text, now, next, complete, model | the working model's check line as written: now (what the screen shows vs the request) and next (the rest of its plan). complete is its claim; `task_end` says whether the check agreed |
| `spend` | model, cost, per_hour | a cloud model's running cost (USD, list prices) and rate |
| `budget` | hour, day, per_hour, hourly_cap, soft_target, daily_cap, state, cap, line, task_cost | spend on every hosted call against the caps (`live/spend.py`): spent in the last hour and today, the current task's spend so far (task_cost), the rate (the last minute as dollars an hour), the caps. state: `ok` · `throttled` (at the soft target: fewer Reactive requests, the advisor waits) · `paused` (cap: `hourly` · `daily` · `ledger`, the spend record unreadable; line: the plain line said) · `off` (an hourly or daily cap of $0: hosted models are off, local work carries on; cap `off`, line said once; no pause banner). With every `model` event, on a change of state, and at most every 2 s while calls are charged |
| `action_start` | id, said, tool, target, point, model, by | a tool call about to run. said: present tense, the target by its visible name ("Clicking “Start”"); tool: the action kind; target: plain words; point: screen point for the marker; by: `text brain`, `reactive model`, `instant`, `skill` |
| `action_end` | id, said, ok, cause, outcome, lane, method, real_cursor, model, seconds, point | its result, paired by id. cause: why not, plain ("" when ok); lane: `background` / `foreground`; real_cursor: it used your cursor or keyboard |
| `say` | text, asking | Wingman to you; asking: it waits for your answer |
| `notice` | what, line | one of the engine's own lines that no other event carries, in plain words (agent.log adds its mark): what is `cursor` (using or giving back your cursor) · `model_error` (a model call failed mid-task and is tried again) · `model_server` (the local model server is not answering, or answers again) · `input_monitoring` (off: Esc Esc and the talk key cannot work) · `not_heard` (speech gave no words) · `unfinished_task` (a saved long task, at startup) · `no_finish` (a task that goes on until you stop it) · `took_over` (how long you had it). task: its task, 0 between tasks (the panel then shows it in place of the hint) |
| `rule_fired` | name, what, pass_no | a rule over the model's reply acted (`repeat_in_reply`, `dead_scroll`, `batch_limit`, `batch_broken`, `later_dropped`, `reply_cut`, `claim_rejected`, `stuck_rung`); rules that already write their own record (`same_actions`, `stale_target`, `plan_check`, `reactive_drop`, the `pass` record's `nudged` / `continued`) do not repeat here |
| `guidance` | text, source | advice the working model now follows: `careful` (second opinion), `advisor` |
| `user` | text, spoken, as_ | what you typed or said: `request`, `correction` (during a task) or `control` (stop, pause, resume, watch me, done) |
| `confirm` / `confirmed` | question, reason / ok | it asks before a risky action, and your answer |
| `checkpoint` | index, line, strategy, numbers | a long task's checkpoint: the summary line, the strategy page, tracked numbers (name -> value text) |
| `demonstration` | stage, steps, readback | watching you: start · end · cancelled · understood |

Rules the engine keeps:
- One `task_start` and one `task_end` per task (a "watch me" with no task running is a task of its own); every `action_start` gets one `action_end` with the same id (a
  refusal before input is an `action_end` with `ok: false` and its cause).
- `model` before the first `call` or action of a task; again on a switch, with the reason.
- `call` for every model call the engine or the Planner side (`live/skill_driver.py` today) makes; the cloud flag
  is computed once per model and task from its profile and, for an Ollama model, this Mac's Ollama tag list (a
  localhost server counts as local; a list that cannot be read, or a tag not there, counts as cloud).
- A hard cap's line is said once per task (again after you say resume), however its amounts move; `budget` carries
  the state for the panel to show, `task_end` the task's own share.
- Records from parts that do not publish yet (long-task checkpoints, demonstrations, the ladder's advice) are
  turned into events by `events.from_legacy` as they are recorded.

Renderers: `live/face.py` (the panel's view; `popover.py` draws it) and `live/log_text.py` (`agent.log`), both fed
by `log_text.Renderers`, the stream's sink in `live/app.py`. The legacy dict records (`Engine.on_event`) still go to
`run.jsonl` for parts that do not publish typed events yet; no renderer reads them.
