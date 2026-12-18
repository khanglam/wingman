# Wingman handoff (2026-12-17, end of day)

This is the one document to start from on a new machine. It is temporary: once the work below has moved on, fold
what is still true into the README and delete it. It is written for a session with none of the earlier context.

Read this, then `README.md`. The full record of what was tried and measured is `docs/experiments.md`; the backlog of
bugs and ideas from real runs is `docs/todos.md`; the event schema is `docs/events.md` (on the S2 branch).

## 1. What Wingman is for

The owner (Khang) wants a Jarvis-like partner that runs his Mac the way he does:

- it watches the real screen and decides, in any app, and feels quick (his reference is OpenAI's Skydive);
- its input stays separate from his keyboard and mouse wherever that is possible;
- local models first, better models pluggable, a strong cloud model for help when stuck;
- it keeps going until the task is done or he stops it, including sessions that last hours;
- it learns and remembers per app and site: from its own runs, from what he tells it, and from watching him do it;
- it may write macros, scripts, controllers or tools for itself whenever it judges they help it succeed, then test,
  supervise and improve them;
- he talks to it by voice and reads a clean, plain-language panel.

He judges it on ordinary open-ended requests typed or spoken into the panel, and on a ladder of real tests (section 6),
not on our own benchmark pages. His final test is a long, complex task such as navigating a role-playing game world
and interacting with it.

## 2. How to work

- **You build; decide and verify carefully.** The earlier setup had one session building and another reviewing every
  step independently. If you work alone, get an independent read of each step from a fresh subagent that is given the
  code, not your conclusion.
- Commit as you go, with messages that say what was tried and measured. **Never push: he pushes.** No AI attribution
  lines in commits.
- Fix causes, not symptoms. Do not add features he did not ask for; put ideas in `docs/todos.md`.
- **Measure before building, and on real pages.** Yesterday's benchmark passed 8 of 8 on our own pages and his first
  real requests failed. Fake tests passed a prompt rewording that scored 7 of 15 on the real model. Any prompt change
  is checked on the real model and recorded with numbers.
- **Only one thing drives the real desktop at a time. Nothing shows a window or takes his cursor without telling him
  first.** A test window that appeared over his work cost goodwill. On a machine he has left to you, say so in the log.
- Prefer quick existing tests on public sites over home-made pages. Kept home-made pages: the reaction page (already
  in use, for regression numbers) and the grind game (nothing public measures improvement over a session).
- Do not turn advice into product rules without his say-so, and do not stack questions for him: decide, tell him
  what you chose and why, and let him overrule.
- **Never commit provider account data, or literals shaped like personal data or keys** (section 9).
- Tests use fakes; `uv run pytest -q` must be green at every commit on main. Markers `fuzz` and `realmodel` are
  excluded by default. Never delete or loosen a safety or privacy test to make something pass.

Vocabulary he fixed: **macro** (recorded inputs replayed as-is), **script** (a program with logic; older code and
saved files say "routine"), **controller** (a script or model running a closed loop), **skill** (a saved macro, script
or controller), **tool** (a function the model can call), **trigger** ("when X is seen, do Y", checked by the engine),
**Reactive Model (Fast)** and **Planner Model (Slow)**.

## 3. Where things stand

Done and reviewed on main:

- **Phase 0, privacy of "watch how I do it".** A demonstration records what he did, never what the screen said after
  he started entering text. Six review rounds; keyboard typing, paste, fill-by-shortcut and drags are protected
  (0 leaks in roughly 17,000 attack runs). Not guaranteed: text entered with no key event (dictation by a shortcut
  other than Fn Fn, autofill, a page filling a field) in some situations, text already on screen before he said
  "watch me", and personal details a page shows as ordinary buttons. The README lists both sides. Cost: once a text
  field has focus, later steps are described by role and position ("the second button"), so demonstrations teach less.
- **Phase 1, deletions.** About 3,700 lines removed: practice mode, watchers, the pill UI, `wingman chat`, the scout,
  the audio-hearing path, extra commands. CLI is `live`, `run`, `doctor`, `bench`, `memory`.
- **Phase 2, slice S1.** `live/engine.py` and `live/reactive.py`: a Reactive Model behind `--brain fast`
  (`--reactive-model holo|lfm|openai`), with a spend meter and the two-monitor capture fix. Review fixes 1–6 are on
  main. A final verification found it safe for a strictly hands-off real-cursor run only under the conditions in
  section 7, with the gaps listed there still open.
- **Track C** (input and network): human-verification challenges refused, leaving the task's site noticed, address-bar
  typing fixed, a rejected helper key disables the helper, no cloud contact without his action, an indicator for
  inspected connections, `hidden_providers`, Keychain before environment variables.
- **Track D**: `decide.py`, the single decision for "what kind of request is this" (act · answer about the screen ·
  about the agent · teach · control), standalone and not yet wired in. 106 of 106 on the real local model, one run.

In progress, on branches (see section 10 for the list at the stop):

- **S2** (`wip/s2-textbrain`): the event stream (`docs/events.md`, `live/events.py`), `live/text_brain.py`,
  `live/frames.py`, `live/spend.py`, the Brain protocol. Committed but not yet used by the app. The unified engine is a
  draft whose last part was lost at the stop. Next: finish the engine, delete `session.py`, switch app, headless,
  tests and scripts to it, get the suite green, then measure first-action and speech latency against the base commit.
- **Track B** (`wip/face-panel`): the new panel, finished, held until S2 lands because it removes the old log path.
- **Track E** (`wip/eval-kit`): a model-evaluation kit. The test scripts are already on main under
  `eval/evidence/2026-12-17/` (scripts and summaries only; raw results were trimmed, so three kit tests that compare
  against them need adjusting).
- **App bundle** (`wip/app-bundle`): `make app-adhoc` builds; `make app` (a local signing identity in its own
  keychain, so permissions survive rebuilds) is written and never run. Running it is his decision.

Not started: S3, S4, the restructure, the stability pass, the real-site ladder.

## 4. The design he approved

One loop; models behind one protocol (`Brain`: `open(emit)`, `observe(obs)`, `inflight()`, `close()`, optional
`watch()` for a model that holds a session open or a controller on its own clock). Every action from any model goes
through the same runner and checks.

1. **Watching.** The screen is captured continuously; the engine notices change and sends only the changed part of
   the working window, scaled down.
2. **Reactive Model (Fast).** A small model looks at each change and answers at once with one short action. No
   explanation first. It never claims a task is done; it proposes.
3. **Planner Model (Slow).** A bigger model alongside. On a timer and on stall signals from the engine it checks the
   task is on track and gives the Reactive Model direction as one versioned line; it owns "done", lessons and notes,
   checkpoints, and writing scripts. For ordinary desktop tasks (forms, apps with real buttons) it simply does the work
   itself, reading the app's elements as text, as today.
4. **Getting help.** If both are stuck: advice from a strong cloud model, then that model drives a few steps, then
   Wingman tells him in one plain line what it needs and waits. It does not just stop.
5. **Safety.** Confirmations for risky actions, protection of pages he is using, cursor etiquette, refusal of
   human-verification challenges: the same for every model.

Further points settled:

- **Decision point** (`decide.py`): a short table for unambiguous control words and instant requests (no model call),
  then one call. A question about the agent itself ("what are you stuck on?") pauses the task and is answered from
  facts the engine recorded, with the model only wording them, so it cannot deny being stuck. Follow-ups ("try again")
  must still resolve to the previous request.
- **Scripts and controllers** are a first-class tool. The Planner decides to write one from engine evidence (a
  repeating pattern, a timed phase the models cannot keep up with, a tracked number a steadier policy would move, or
  he asks). One writer: the helper model. Inputs: the stretch it replaces, notes for that place, what he told and
  showed it. Dry run on recorded frames, then a supervised trial; saved only after a verified success; kept, rewritten
  once, or dropped on measured results. It runs as a Brain and hands control back on anything it does not recognise.
  It says in one line why it is writing one.
- **Live-mode cursor rule** (provisional, his decision): on a canvas or game the Reactive Model may use his real
  cursor, because background clicks do not arrive there. It says so once, stops the instant he moves the mouse or
  presses a key, and resumes only when he says "resume". One switch, logged. He wants to see it and may change it.
- **Cloud frames**: only the working window, never the whole screen; password fields masked; announced once with a
  cloud mark on those actions; nothing sent while he is typing. Local models make no network calls at run time.
- **Budget**: hard cap $5 per hour for a cloud Reactive Model, soft target about $0.50; throttle near the target,
  pause with a plain line at the cap.
- **Panel**: one event stream, two renderers (panel and log file). Thought lines, plain action rows, a box per other
  model call (role, model, local or cloud, duration, conclusion, expandable reasoning), his input as bubbles, an
  untruncated ending, "Now / Next" exactly as the model wrote them (no invented plan), movable and resizable.

## 5. What was measured, and the model choices

He delegated model choice: use whatever tests best; free and local first; pay only where free costs a lot of
performance; hard cap $5 per hour. All numbers below are from an M3 Max with 64 GB and must be re-measured on any
other machine. Scripts and summaries: `eval/evidence/2026-12-17/` (raw results are not kept; re-run to reproduce).

Reaction, model deciding on every frame, our reaction page, real browser, keys delivered in the background
(20 trials, typical / slow cases, frame gating off):

| Reactive Model | Reaction | Notes |
|---|---|---|
| LFM2.5-VL-450M, local, 1.1 GB | 190 / 297 ms | Fastest; fragile: misses a partly covered box, sensitive to wording |
| Holo-3.1-4B, local, 3.7 GB | 329 / 556 ms | Passed every robustness check offline; the 8 Hz look-rate cap adds about 110 ms |
| gpt-4.1-mini, hosted | 625 / 906 ms | About $0.25 per hour at one request in flight |

Offline, on generated frames, the same local models decide in about 35 to 140 ms; the current 35B model in about
290 ms with a small frame and a one-word answer. A hosted per-request call has a floor near 400 ms whatever the
model; a model held on an open realtime connection reached 415 ms typical at about $4 per hour.

Pointing, offline on generated frames: gpt-4.1-mini cannot output positions (23 to 33% hits). With numbered marks
drawn by the engine it reaches 90%. The local grounding model Offstage (`exla-ai/offstage-macos-ground-v2-4b`,
about 6 GB) points straight from the frame: 96% on aim targets, 100% on numbered tiles, about 1.2 s per click, too
slow for reaction tasks. Holo-3.1-4B points at 71%. No model recalls a flashed sequence on its own.

Choices in force (change them when real-page results say so):

- Reactive Model: local Holo-3.1-4B by default, gpt-4.1-mini as the cloud option.
- Pointing: a model names the target and Offstage points; app-reported elements are used where they exist.
- Planner Model: local Qwen4-35B. Helper: the OpenAI model set as advisor. Speech: Whisper (about 0.24 s).
- For acceptance runs: engine-drawn marks from pixels OFF, frame gating OFF. Both are switches. He has not ruled on
  either; state on every number which were on. A frame difference may only cancel a stale decision, never cause one.

Traps found: appending frames to one growing context makes models keep answering "wait"; instruction wording is
model-specific and one extra line can flip a small model; Ollama caches byte-identical images, which flatters
timings; a JSON example in a prompt gets copied; small "realtime-mini" class models click on red.

## 6. The plan from here, in order

1. **Finish S2.** Fold in the S1 review items still open: password safety for cloud frames (send none while he is
   typing or a secure field is active; read fields from the captured window; say when nothing can be masked), arm the
   guard on his pages for every task, close models after a task, back off and stop a failing model, cost per task,
   per-model instruction wording, tighter cap accounting. Then the section 7 gaps.
2. **Merge Track B** (panel) on top of S2 and look at it on a real screen.
3. **S3: the Planner as supervisor.** Verification of "done"; the help sequence ending in asking him; `decide.py`
   wired in (run its real-model set three times and report the spread); answering about itself from engine facts;
   script authoring; a self-check of the Reactive Model's instruction on a few captured frames before a live phase.
4. **S4.** Automatic choice between models per situation, logged and shown; the grind game as the test of
   improvement across script versions.
5. **Restructure** (no source file over about 800 lines; README as a product guide) and a **stability pass** over the
   whole app: state between tasks, stop during every kind of call, resources released, corrupt data files at startup,
   every user-visible message in plain words.
6. **The acceptance ladder on real sites**, the model deciding every time, the site's own score as the result:
   reaction time on humanbenchmark.com, Aim Trainer, Sequence or Visual Memory, Chimp Test, a turn-based game against
   a computer, the grind game, then a real RPG (reach a character, talk, accept a quest; walking a 3D world is the
   stretch). He has not said which RPG; ask once, do not design around a guess.
7. **After that**: narrated demonstrations (hold the talk key and speak while acting; same recorder, his words as
   timed events), triggers and controllers for real-time games, naming a dialog's own buttons in demonstrations and
   replayable clicks on drawn boards, chat mode, better voices, the app bundle, search in the log.

Bugs from his real runs still to close in the old step loop until S2 replaces it: passes that think and do nothing,
a missing screenshot costing a pass, losing the target window after he takes over. Details in `docs/todos.md`.

## 7. Before any run with his real cursor

The S1 loop was verified safe for a real-cursor run only when the machine is truly hands-off, with these conditions:
a known commit; `reactive_real_cursor` on and cursor use not "Never"; a small action cap; one request in flight; for
a cloud model a low hourly budget; the local model downloaded first; exactly one browser window with one tab;
nothing floating over it; Wingman's own panel moved off that window; notifications silenced.

Open gaps to fix on the S2 branch before relying on it:

- real-cursor clicks bypass the click-through for Wingman's own windows, so a click can land on its panel;
- a race between the engine's "is he active" check and the older etiquette code can end in the old behaviour of
  clicking anyway after 5 seconds;
- the stale-decision check only applies within 6 seconds of the last action, so the first decision of a run is
  unprotected (a late press on red was reproduced);
- dropped decisions are silent during a run and the bench does not count dropped presses, which can hide false starts;
- the key-target check matches windows by title only;
- the engine does not force the configured key if a future model emits another;
- his pointer events are discarded for about 0.2 to 0.3 s around each Wingman click; trackpad gestures are not seen.

## 8. Setting up a new Mac

```
brew install uv ollama
git clone <repo> && cd wingman
uv sync --extra voice            # add --extra fast-local for a local Reactive Model (mlx-vlm)
uv run wingman doctor            # says what is missing and how to fix each
```

| Model | Size | Role | How |
|---|---|---|---|
| Qwen4-35B-A3B q4 | about 21 GB loaded | Planner, step-by-step work | `ollama pull qwen4:35b-a3b-q4_K_M` |
| Holo-3.1-4B 4-bit | 3.7 GB | Reactive Model, default | `uv run wingman doctor --get-reactive-model holo` |
| LFM2.5-VL-450M 8-bit | 1.1 GB | Reactive Model, fastest | `uv run wingman doctor --get-reactive-model lfm` |
| Whisper large-v3-turbo | about 1.6 GB | Speech to text | on first voice use, then offline |

Permissions, granted to the app that runs Wingman (the terminal, or the app bundle), then restart it: Accessibility,
Screen Recording, Input Monitoring, Microphone. macOS asks interactively, so he has to do this once.

Keys go in Settings ▸ API keys (Keychain only). Use a personal key on a personal machine. `~/.wingman` holds lessons,
notes, saved skills, per-app input methods and prefs; copy it to keep what Wingman learned, or start fresh.

The next machine is an Apple M5 with 32 GB that can be left running overnight. Expect differences:

- **Memory.** The 35B Planner probably does not fit beside a Reactive Model, macOS and a browser in 32 GB. Untested
  options: a smaller local Planner, a cloud Planner with a local Reactive Model, or the Reactive Model alone for
  reaction tasks. Measure before choosing.
- **Speed.** Every latency number above is from the M3 Max. Re-run the tests in `eval/evidence/2026-12-17/`.
- **macOS behaviour** found on the old machine and to be re-checked: mouse events posted to a background app do not
  arrive; only one process per executable may capture the screen.
- **Network.** If the new machine's network does not inspect HTTPS, OpenRouter's free and cheap vision models become
  testable. Run `wingman doctor` first; it reports, per provider, whether the connection is inspected.

Overnight, unattended: nobody else on the desktop; display awake; a dedicated browser profile; spend caps set. Order:
the offline reaction and pointing tests, the live reaction page for each Reactive Model, then the real-site ladder as
far as the code supports, one site at a time. Write dated results under `eval/results/`, commit locally, never push.
On a failure: stop, record the run folder and last log lines in `docs/todos.md`, and do not work around a safety rule.

## 9. The old machine and sensitive data

- The old machine is a work laptop whose network inspects some HTTPS traffic. openrouter.ai was inspected and must
  not be contacted from it; api.openai.com was not inspected. The OpenAI key in that laptop's Keychain belongs to his
  employer's organisation: do not copy it; use a personal key.
- A push from that laptop was blocked by the company's cloud-security proxy ("blocked in accordance with your company
  policy", on the upload itself; reads were allowed). The block named no file or pattern, so it is not known whether
  it was the content or simply uploading to a personal repository from a work device. Do not try to get around such a
  block; that is a question for the company's IT, and his to raise.
- Independently of the block, the unpushed history held things that must not be in this repository: a provider's
  model list that named the employer's internal models, test strings shaped like personal identifiers and bank
  numbers, and test values shaped like real API keys. History since the last successful push (4c21977) was rewritten
  to remove them, so commit ids quoted in older notes for that range no longer exist.
- Rule from now on: never commit a provider's account or model listing, organisation or account identifiers, or any
  literal shaped like a personal identifier, card or bank number, phone number or provider key. Where a test needs
  such a shape, build the value at run time from parts, or use a string that matches no real pattern.

## 10. Branches at the stop

Commit ids changed in the history clean-up; use `git branch -vv` and each branch's last commit message.

| Branch | State at the stop |
|---|---|
| `main` | Green. Phases 0 and 1, S1 with review fixes 1–6, Track C, Track D, the evidence folder. |
| `wip/s2-textbrain` | Suite passes, S2 not wired in. Holds the events commit, `text_brain.py`, `frames.py`, `spend.py`, the Brain protocol and `wip/s2/engine_draft.py.txt`. The draft's last part (task state, the element reader with captured-window reads, helpers, `attach_engine`) was lost and must be rewritten. Then: delete `session.py`, switch app, headless, tests, fakes and scripts to the engine (the inputs queue is renamed from events to inputs), go green, measure. Review items written in the draft but not live: cloud-frame password safety, the guard on his pages, closing models, backing off a failing model, the post-action frame rule; cost accounting is in `spend.py`. Still open: per-model instruction wording, wiring `runner.stop` and `runner.notice` so a human-verification refusal ends the task, and the section 7 gaps. |
| `wip/face-panel` | Finished, tests pass. Merge after S2. Known gap: the demonstration read-back shows labelled as the planner. |
| `wip/eval-kit` | Was still being written at the stop; check its last commit message. |
| `wip/app-bundle` | Makefile and `packaging/` only. `make app-adhoc` built and verified; `make app` never run. |

Pointing detail for S3/S4 (from `eval/evidence/2026-12-17/pointing/results.md`): Offstage at 768 px hits 96% of aim
targets (plain 100%, busy 93%, error 3 to 5 points, about 1.2 s) and 86% at 512 px; Holo-3.1-4B 71%; all local
models are useless at 256 px for pointing. Engine-drawn marks hurt the local models (Offstage drops to 51%) and only
help gpt-4.1-mini. With gpt-4.1-mini naming a grid position and Offstage pointing, sequence memory scored 65%,
limited by recall, with pointing right every time.

## 11. Decisions that are his, still open

- Whether engine-drawn marks and frame gating are allowed on his acceptance runs.
- Which RPG the final test uses.
- Whether to run `make app` (it creates a keychain on the machine).
- Whether to keep the live-mode cursor rule once he has seen it.
