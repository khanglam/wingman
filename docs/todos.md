# To do

The working checklist. Order follows `docs/handoff.md` section 6. Tick a box only when the work is committed, the
suite is green and, for code, a fresh reviewer has read it from the code. Evidence for each bug and idea is in the
details sections below. Runs are in `~/.wingman/runs/<folder>`; line numbers are `agent.log`'s.

Marks: `[ ]` open · `[~]` in progress · `[x]` done · `[!]` blocked or waiting on Khang.
Terms: macro (recorded inputs, replayed) · script (a program with logic) · controller (a script run as a closed loop)
· skill (any of these, saved) · tool (a function the model calls) · trigger ("when X, do Y", checked by the engine) ·
Reactive Model (fast, answers the current frame) · Planner Model (slow, goals, progress, memory, escalation).

## 0. This machine (M5, 32 GB)

- [x] Install `mlx-vlm`; download Holo-3.1-4B and LFM2.5-VL-450M
- [x] Restore the `qwen3-vl-fast` profile so the roles resolve here; doctor says ready (merged to main)
- [x] Planner on this machine, chosen from `eval/results/2026-12-17-m5/` and `2026-12-18-m5-planner/` (marks and
      gating off; hosted calls were synthetic text only; spend $0.14 OpenAI, $0.04 OpenRouter):
  - Desktop tasks and offline use: the local 30B (`qwen3-vl-fast`) alone, never loaded beside Holo. A step is 0.3 s
    first token when only the tail of the prompt changed, 2.0 s cold; a look at a frame costs at least 2.7 s (every
    image is about 1,030 tokens). Decide set 94 of 106.
  - Live phases, where the Planner supervises the Reactive Model: a hosted Planner beside local Holo. Beside Holo
    the local 30B writes 4.5 to 6 GB to swap at any context size and makes Holo's slow case 4.5 times slower.
    Default hosted Planner: gpt-5.4-mini, reasoning off (106 of 106, about 1 s a step, $0.50 an hour at a step every
    10 s, $1.67 at every 3 s). Waits for stage 2's screenshot masking before it sees a real screen.
  - Reaction tasks: Holo alone.
  - Cannot serve: the local arrangement cannot supervise a live phase; the hosted one cannot work offline.
  - Switching: Holo to Planner about 4.3 s to its first useful step, Planner to Holo 1.1 s (warm disk).
- [x] Local qwen4 is out (`eval/results/2026-12-18-m5-planner-2/`): Ollama 0.40.13 refuses the pull (needs
      0.40.21), and the registry lists 36 GB of weights against 32 GB of memory. The handoff's "about 21 GB" does
      not match the current tag; unexplained
- [!] The `qwen4:35b-a3b-q4_K_M` tag appears to have changed under us: the registry now shows a 56.4B model, 36 GB,
      needing Ollama 0.40.21, where the M3 Max loaded 20.7 GiB. The code defaults (`config.py` qwen4, qwen4-think,
      qwen4-code), the handoff's setup table and the 106 bar in `tests/test_decide.py` all point at that tag, so a
      fresh install gets a different model or a refusal. The M3 Max's copy may be the only original left
  - [!] Khang, on the M3 Max, before anything re-pulls it: record `ollama list` (the ID) and
        `ollama show --modelfile qwen4:35b-a3b-q4_K_M`
  - [ ] Pin the default by digest or an exact tag; mark the 106 bar as measured on the old weights
- [x] Local 30B check line: prefill the assistant turn with `{"check":` in the Ollama client for the live brain
      (measured 60 of 60 with usable replies, against 13 of 60 unchanged; about 0.4 to 0.7 s later first action).
      One-line wording `Line 1, always:` did as well, kept as the fallback where a server will not continue a turn
- [ ] The local 30B's decide score stays 94 of 106 whatever the format (the same 12 misses, mostly corrections
      such as "don't click that" not taken as teaching); decide in S3 whether that call goes to a hosted model
- [ ] Khang's call, now concrete: qwen4-35b through OpenRouter restricted to no-retention providers
      (`data_collection: deny`, `zdr: true`) scores 106 of 106, about 0.6 s a step, $0.03 to $0.14 an hour, with no
      loss from the restriction; gpt-5.4-mini is one known provider at $0.50 to $1.67. Until he says, gpt-5.4-mini is
      the default and both are measured in UAT round 2. Whether providers honour no-retention is OpenRouter's claim
- [ ] Not measured: free OpenRouter models (rate-limited), truly cold disk loads, hosted latency on another network
- [x] Offline reaction and pointing re-run: Holo 90 ms and 25 of 25, LFM 31 ms and 22 of 25 (clicks on "Too
      soon!"); pointing accuracy as on the M3 Max, 1.2 to 1.7 times slower (Offstage 95%, 1.9 s)
- [ ] Live reaction page per Reactive Model, background keys (Holo, LFM, hosted); cost recorded
- [ ] Try OpenRouter's free and cheap vision models (connection is not inspected here)
- [x] Chrome Automation permission for the terminal (granted 2026-12-17)

## 1. S2: one engine

Stage 1, the engine replaces the old loop:
- [x] Finish the engine from the draft; rewrite the lost part (task state, element reader, helpers, `attach_engine`)
- [x] Switch app, headless, tests, fakes and scripts to it; rename the inputs queue
- [x] Delete `session.py`; suite green
- [x] Independent review of stage 1 (2026-12-17): the text loop matches the old one, no safety check loosened
- [x] Review fixes (eight commits, 1450 passed): a refused human check leaves a task record the next request inherits; the reaction
      bench uses the wrong model attribute; Back can be pressed with no decision after a task ends; event ids not
      thread-safe and unpaired action events; a masking race; tests reaching the real system; the draft file
- [x] Fresh read of the fix commits (2026-12-18): seven of eight sound, each new test fails without its fix
- [x] The held gap and the related endings fixed and reviewed (2026-12-18): one ending per task on every path
- [x] Merged to local main (2026-12-18, 1504 passed): the every-task guard arming taken back out; the local
      Planner's check line prefilled (real model through the real client: 20 of 20, against 4 of 20 without)
- [ ] Re-check the old-loop bugs against the engine: B1, B4, B5, B9, and the three in handoff section 6 (passes that
      think and do nothing, a missing screenshot costing a pass, losing the target window after he takes over)

Stage 2, the S1 review items. No hosted model sees a real screenshot until the working-window items are done and
reviewed (spend, closing models and wording come after):
- [~] Third review of the working window (2026-12-18, 90 mutations, ~145 requests tried): the mechanics hold on the
      real Mac (a new window in 0.1 s, a new tab told by identity, a save sheet as its own window), but the word
      rules still default to his front window when they do not recognise a request ("Please do this: open
      TextEdit…", "Open Text Edit", "summarize my Slack messages" going to Messages, "try again"). Third round
      changes the shape: front window only on positive evidence, otherwise ask one question; follow-ups keep their
      place; a change to a window of his that was not pointed at is confirmed first, whatever the wording; windows
      and tabs he opens during a task are his; cloud pictures of adopted windows need his say per app
- [~] Fourth review (2026-12-18, 41 mutations, ~200 requests): not mergeable. The write confirmation was switched
      off by the same word rules it backs up ("Open TextEdit and write hello from here" typed into his document
      with no question); "continue" as an answer adopted his window, even after he said no; scripts' held keys
      skipped the gate; hosted Reactive frames skipped the cloud rule; it would ask on 25 to 35% of first requests.
      Fourth round: the exemption comes only from acts (his choice, "watch me", a harness pin, an exact named
      window), the gate is strict and fails closed, and in return the front window becomes the default for
      requests that make nothing, so he is asked far less
- [~] Fourth round built (2026-12-18, branch wip/s2-textbrain to ab8e9ea, 3027 passed, not merged): exemption only
      by acts; strict fail-closed gate; held keys through the runner plus a whole-codebase no-bypass scan; hosted
      Reactive frames under the cloud-picture rule; where-question asked for 9 of the reviewer's 203 requests
      (4.4%). Left open by the author: links are exempt from the gate; with no task active the gate lets
      everything through. Not polled for new windows: Reactive Model and script actions. Fifth review running
      in two halves (gate safety; asking and usability). Nothing merges before it passes.
- [~] Fifth review (2026-12-18, two reviewers, 35 mutations, 212 new requests): not mergeable. Safety: links were
      exempt from the gate (Sign out, Delete in his page pressed unasked); "moving" keys and cmd+g/shift+a
      counted as no change though they edit sliders, selections and documents; a file name mentioned as
      content pointed his window; a key with no element was judged by the read's window, so a refused window
      could be reached; one yes covered every tab; new Finder windows and Save panels counted as the task's;
      the no-bypass scan missed 15 of 16 planted bypasses; 6 real mutation gaps. No live path acts with no
      task active (not a blocker). Usability: "Google Chrome" read as a Google search; copy-from-one-app
      opens an empty window in the source app; where-answers of 3+ words dropped the request; `wingman run`
      from its own terminal dead-ends; a blocking 1 s wait after every click or key; up to 3 questions per task;
      ~16% of requests ask. Evidence: scratchpad r11/gate and r11/use (not committed)
- [~] Fifth round running: simpler rules. In his window everything but reading and scrolling is a change;
      words never exempt (naming a window only routes to it); the where-question only for an app name it
      can't resolve; app names matched before sites; a short noun table (mail, message, reminder, event,
      note); new windows detected at the next read, no blocking wait; one card when the gate and the risky
      label meet; piped run ends with exit 2. Sixth review follows; nothing merges before it passes.
- [~] Fifth round built (branch to 81ba19d, 2786 passed) and sixth review (2026-12-18, safety only, 61 mutations):
      not mergeable, two must-fix. M1: an app-wide command from a window the task made (Close All, Quit, Hide,
      Minimize All) closes or hides his windows unasked; this hole is older than the branch and is on main too.
      M2: when the tab can't be identified (normal in Arc) one yes covers every tab. Should-fix: Replace on a
      Save sheet overwrites his file unasked; the 250 ms focus cache lets a Reactive click or held key land in
      his tab or window; no latch after a no; cards no longer show the text to be typed; chrome:// pages
      allowed; unnamed "Use its window?". The rest of the gate held; no test protection was weakened.
      Evidence: scratchpad r13 (not committed)
- [x] Fix round for those items (F1-F11) built and merged to local main (ee5466a, 2853 passed). Merged although
      the check below found holes, because every one of them is also on the old main and the branch closes
      many more; the merge gate is "strictly safer than main, nothing weakened", the gate for driving his
      desktop is "no known hole", and that one is still shut
- [!] Check of the fixes (2026-12-18, 34 mutations): four holes, all from a window the task made: Log Out keys
      (cmd+shift+q, cmd+opt+shift+q) sent unasked; `select` on a menu-bar item ("Quit TextEdit") judged by the
      element's label, not the item chosen; a made browser window with his tab behind the front one closed
      unasked; Merge All Windows. Also: a held cmd+shift+t hands the reopened tab to the task; typed text shown
      and logged for a password field when there is no element; card text not cleaned of control characters;
      an address typed into the address bar is unchecked. Evidence: scratchpad r15 (not committed)
- [ ] Stopped at Khang's request (2026-12-18 10:45) to reassess; not built. Design ready, brief in the session:
      replace the list of dangerous commands with an allowlist, fail closed: any shortcut or menu-bar item
      not on a short list of within-the-window commands asks every time. Branch wip/gate-allowlist exists at
      main with no changes. The four holes above are open on main. No unattended desktop run until closed.
- [ ] Known limits to verify on the real Mac with Khang: Settings/Get Info windows counted as the task's;
      web scroll sent as arrow keys; held keys' 250 ms focus window; 3 questions to reply to an email.
- [~] One working window per task, pinned by window number: the Planner reads and captures that window, not
      whichever is focused (review: with a hosted Planner, clicking over to another window of the same app sent
      that window, e.g. mail, to the cloud)
- [~] The guard rebuilt on identity: his other windows by number, his start-time tabs by title, except a tab he
      names and tabs the task opened; never a refusal on a title collision
- [~] One function for every picture that leaves the Mac, decided by where the receiving model runs: also the
      advisor (its default view is the whole main display), the long-task tracker and "track X too"
- [~] Cloud detection fails closed (today a renamed Ollama cloud model counts as local)
- [~] Mask boxes from a read taken with the capture; a password field never dropped by an element cap
- [ ] Cloud frames: none sent while he is typing or a secure field is active; fields read from the captured window;
      say when nothing can be masked
- [ ] Guard on his pages armed for every task (review: for the Reactive Model it is armed but never fires, because
      its element read drops the page; Planner tasks are only protected during setup)
- [ ] A cloud Reactive Model keeps getting frames when the page title changes or is empty (review: it goes idle)
- [ ] Planner screenshots sent to a hosted model are password-masked (today nothing is masked)
- [x] Calls that return no usage are charged an estimate, never $0 (review: the estimate path is dead)
- [ ] With gating off, decide and test the rule after an action (the S1 "wait for a changed frame or 0.5 s" is gone)
- [ ] The runner's Back press after a click leaves the site skips the guard, the human check and confirmation
      (`runner.py:175-201`); route it through the same checks as any action
- [ ] A task ended by `_failure` publishes no TaskEnd, releases no keys and writes no attempts (`engine_task.py`)
- [ ] Doctor warns that qwen4 needs a newer Ollama even when no role uses qwen4
- [ ] Tests for the untested paths: secure-input and typing refusals, auth and errors-in-a-row pauses, 3-read
      masking, typed task and model events, call events from Metered
- [x] Models closed after a task (hosted connections dropped; one-off local models unloaded; Planner and
      Reactive Model kept loaded)
- [x] Back off and stop a failing model (tests; the same for a hosted Planner and helper)
- [x] Cost per task; tighter cap accounting
- [x] (merged 2026-12-18, 1714 passed; under independent review with the panel and the UAT fixes) Spend caps as a safeguard over every hosted call (Reactive, Planner, helper, advisor): the hourly cap, plus a
      total cap per day (default $10, a setting); pause with one plain line at either; shown in the panel
- [ ] Per-model instruction wording (checked on the real model, numbers recorded)
- [ ] `runner.stop` and `runner.notice` wired, so a human-verification refusal ends the task

Stage 3, before any real-cursor run (handoff section 7), in progress on `wip/s2-cursor`:
- [ ] Real-cursor clicks cannot land on Wingman's own windows
- [ ] No race between the engine's "is he active" check and the old etiquette code (no click after 5 s)
- [ ] The first decision of a run is covered by the stale-decision check
- [ ] Dropped decisions are logged; the bench counts dropped presses
- [ ] Key-target check matches more than the window title
- [ ] The engine forces the configured key
- [ ] His pointer events are not lost around a Wingman click; trackpad gestures seen
- [x] Seven gaps fixed on `wip/s2-cursor` and independently reviewed (2026-12-18): not mergeable yet
- [x] First review fixes done and reviewed again (2026-12-18; 44 mutations, 39 caught): safe to merge with the
      real cursor off by default; a watched session is reasonable; unattended is not yet
- [x] Third round reviewed and merged to local main (2026-12-18, 1580 passed; 53 mutations, every one that matters
      caught). The real cursor for the Reactive Model stays off by default
- [ ] Before a watched real-cursor session: a refused key release leaves a key down for up to 5 s and its
      auto-release can go to another app (`lanes.py`); typing is checked once per string, not per character; the
      checklist wrongly says releases are never held back and that the window comes "from the task"
- [ ] Before an unattended run: the task window given to the driver is the app's focused window when the target is
      announced, which can be his document, and it is never re-pinned when the task opens a window (real input
      into the task's own new window is then refused, into his allowed). Join it to the working window
- [ ] Soon: refusals for menus, pop-ups and new windows should tell the model what to do instead; the startup
      Input Monitoring warning should say real cursor and keys are off; the noise tolerance (a third) is
      untested; delete the unused raw executor methods; back-off carries over between tasks
- [ ] Animated game canvas: the whole region counts as noise, so the frame check protects nothing there (stated in
      the checklist); a page whose title tracks the score pauses keys on every change
- [!] Khang's call: with the watcher healthy, Planner tasks using his cursor still wait for a quiet moment and go
      ahead anyway after 5 s. On main today because Cursor use defaults to "fallback"; left as it is
- [ ] Watched checks on a real Mac before the first real-cursor run (`docs/real-cursor-checklist.md`): panel under
      the click point refused; pinch and a small real move give the cursor back; twenty hands-off clicks give
      nothing back; Esc Esc with Chrome in front stops the run. Needs Khang at the machine
- [ ] Independent review of stages 2 and 3; merge to local main
- [ ] Measure first-action and speech latency against the base commit

## 2. Panel (Track B)

- [x] The new panel is on local main (2026-12-18, 1595 passed), rendered from the event stream
- [x] Read-back labelled as itself; U8 and U9 fixed (plain endings, nothing cut, one line per ending, a card takes
      only its own task's events)
- [x] Seventeen off-screen renders in `docs/panel/` (no window shown); wording and layout pass done
- [x] Review of the combined main and its fixes merged (2026-12-18, 1825 passed): a hosted call that did not end
      with its final usage is charged conservatively, for every provider; one function writes the cursor lane, so
      "Never" chosen mid-run holds; a new tab is accepted only for the page's site, or at the deadline only if it
      is the single new tab and he touched nothing; addresses go through an allowlist; engine notices reach the
      panel; late learning is stamped with its own task; panel polish
- [x] Spend ledger checked against real providers (2026-12-18, `eval/results/2026-12-18-spend-check/`; 314 calls,
      about $0.06 OpenAI and $0.06 OpenRouter): never charged less than the provider billed; equal to list price
      on all 90 normal calls; refused before sending at a cap with $0 overshoot; a restart and two processes
      still refuse; corrupt or unreadable records fail closed; a cancelled call is charged its whole output cap
      (10 to 18 times what was billed)
- [ ] Moving or deleting `spend.json` resets the day to $0 (by design; a running process can also rewrite it
      without another run's total). Decide whether a missing record after spend was seen should fail closed
- [ ] OpenRouter: a model's catalog price can be below its dearest endpoint (qwen4: half), so the ledger could
      under-count by up to twice if routing picked it; price at the dearest endpoint or pin providers
- [ ] An unpriced model is charged 46 to 212 times its real cost, so cheap models need prices set to be usable;
      ship prices for the models Wingman recommends
- [ ] Not checked on real providers: images, cached-prompt pricing, hidden thinking, Anthropic, Google direct
- [ ] A cancelled gpt-4.1-mini Reactive request is charged its whole output cap (safe, but it will make the
      hourly figure run ahead of the real bill); a site that redirects to another domain is only accepted at the
      8 s deadline
- [ ] Spend: learning left over from the last task counts toward the next task's figure
- [!] Khang looks at it on a real screen

## 3. S3: the Planner as supervisor

- [ ] Verification of "done"
- [ ] Help sequence: cloud advice, cloud drives a few steps, then one plain line to Khang and wait
- [ ] `decide.py` wired in; its real-model set run three times, spread reported
- [ ] Answers about itself from engine facts (E2)
- [ ] Script and controller authoring (E6): dry run on recorded frames, supervised trial, saved after a verified success
- [ ] Self-check of the Reactive Model's instruction on captured frames before a live phase

## 4. S4

- [ ] Automatic choice between models per situation, logged and shown
- [ ] The grind game as the test of improvement across script versions

## 5. Restructure and stability

- [ ] No source file over about 800 lines
- [ ] README as a product guide; fold what is still true from `docs/handoff.md` into it and delete the handoff
- [ ] Stability pass: state between tasks, stop during every kind of call, resources released, corrupt data files
      at startup, every user-visible message in plain words
- [x] Eval kit merged (2026-12-18): `uv run python -m eval.kit`, guide in `docs/model-evaluation.md`; hosted
      calls go through the owner's spend ledger; hosted calls refuse live screen captures and run logs. No hosted
      path has been run against a real API yet

## 6. Acceptance ladder on real sites

The model decides every time; the site's own score is the result. State on every number whether marks and frame
gating were on. Real cursor only after section 1 stage 3 is reviewed.

- [ ] Reaction time, humanbenchmark.com
- [ ] Aim Trainer
- [ ] Sequence or Visual Memory
- [ ] Chimp Test
- [ ] A turn-based game against a computer
- [ ] The grind game
- [ ] A real RPG: reach a character, talk, accept a quest (stretch: walk a 3D world)
  - Shortlist from page reads only, none run yet (2026-12-17). First pick: Paperstory
    (`giminycricket0.itch.io/paperstory`): single-player HTML5 side-scroller, own setting, ropes, ladders, doors,
    HP/MP potions, no network once loaded, save export for resets. To check on load: that it runs here, and whether
    potions have a keyboard key. Second: Maplelike (`gretagarbok.itch.io/maplelike`), keys 1/2/3 are potions.
    Lighter fallback: Castaway on archive.org under Ruffle (top-down; dying in the field ends the game).
  - [ ] Smoke-test the first pick in the dedicated browser profile
  - [x] The lasting regression game is built and on main: Wickvale (`src/wingman/bench/pages/vale.*`, bench task
        `vale`; README beside it). Four one-screen maps, two quests, ropes, tonics on Q and W, two telegraphed
        attacks, a mini-boss; seeded and deterministic; hidden state for grading (HP, kills, faints, the HP at which
        each tonic was drunk). Proven by scripted players under node, not yet by Wingman
  - [ ] Wickvale with Wingman: can it see and play it; feel at real speed; keys in a focused tab. In a covered or
        hidden window Chrome slows the game to about quarter speed
  - [ ] Graded tasks, in order: accept the first quest; defeat five Snapbeetles without fainting; drink a tonic
        below 30% HP every time; hand in quest 1; reach Ashmaw
  - [ ] `vale` is in the default `wingman bench` list with a 15-minute limit; decide whether long tasks are opt-in

## 7. After that

- [ ] Narrated demonstrations (hold the talk key and speak while acting)
- [ ] Triggers (E1) and controllers for real-time games
- [ ] Naming a dialog's own buttons in demonstrations; replayable clicks on drawn boards
- [ ] Chat mode; better voices; search in the log
- [ ] App bundle (`wip/app-bundle`)
- [ ] E3 live streaming model · E4 fast yes/no model · E5 six timings per action

## UAT: ordinary requests, as a user would type them

Grading is in `docs/uat.md`. Run after each stage lands (first round after S2 stage 1 and section 0). `wingman run` for most scenarios, the live
panel driven by keystrokes and screenshots for panel behaviour. Harmless tasks only: no logins, purchases or messages.
Results in `eval/results/<date>-uat/`; each failure becomes a bug below with its run folder.

- [ ] Write the scenario list, easy to hard (screen question, open app and site, public demo form, two-app task,
      question about itself, stop and "try again", a human-verification refusal, a long task, the reaction page)
- [ ] Learning: a tough task run five times in a row with memory kept, against the same task with a fresh
      `~/.wingman` each time; steps, time, wasted passes and passes compared from run 1 to run 5
- [ ] Recall: the log shows which lesson or note was used and where; lessons written are true and specific (B10);
      a wrong lesson gets corrected; something Khang told it once is applied in a later session; a lesson from one
      task helps a similar task on the same site
- [ ] Model table: each scenario per Planner and Reactive Model candidate (local and hosted); passes of 3, time, cost
- [ ] Per role, the cheapest model that passes: local first; a paid model only where local fails the scenario or
      loses a lot; cost per hour stated beside the gain
- [!] Round 1 stopped at scenario 3 (2026-12-18, `eval/results/2026-12-18-uat-1/`): a request naming TextEdit
      went for an open document of Khang's. The tester's gate blocked all four actions and nothing in it changed,
      but its first 330 or so characters are in that run's `run.jsonl` under `~/.wingman/runs/` (local model only;
      left for Khang to delete). Scenario 1 passed 3 of 3; scenario 2 0 of 3 typed, 1 of 1 through the panel;
      4, 5, 8, 10, 11 not run
- [ ] Round 1 again after the fixes below, with none of Khang's documents or browser windows open
  - Blocked while his own apps are open and the working-window third round is unmerged. The reaction bench also
    gets no frames on that branch (its pinned window is withheld); being fixed with it
  - Launching an app with `open -g` still brought it in front of his windows (seen in the review's probe)
- [ ] Round 2 after S2 stages 2 and 3 and the panel: hosted candidates join; paid against local compared
- [ ] Round 3 after S3

## Open bugs

From UAT round 1 (most damaging first). U2 to U7 are merged to local main (2026-12-18, 1647 passed); the second
round of fixes has not had its own independent read yet (it goes into the review of the combined result):
- Review of the fixes: opening a page can report success with no new tab and then act in a tab that was already
  open; with no browser of its own the task follows the page into his browser; redirects and non-web addresses
  always fail after 8 s; the consent dialog can block for 60 s mid-task; a config-file "never" is lost in the
  panel; the forced action line makes question tasks repeat their answer without ending
- Working-window review (same night): the near-miss still happens in other wordings (an app that is not running,
  "type this text: …", a new tab assumed to have opened); windows that appear during a task (alerts, open
  panels, compose windows) were unreadable, which would break a large share of ordinary tasks; his tabs were
  protected by title only. The rule being implemented is written up in `docs/working-window.md` (on the branch)
- U5 measured on 30 real prompts, twice each: the prefill alone gave 18 of 60 usable replies; continuing a
  check-only reply once from `{"action":` gives 60 of 60 (`eval/results/2026-12-18-uat-1-fixes/`)
- Model limits, not bugs (local 30B): proposes a refused action again 24 of 24 times whatever the wording;
  picks Calculator's Mode button
- [~] U1 A request naming an app takes over that app's existing window, including his documents
      (`engine_task._resolve_target`); with the working-window work
- [x] U2 `wingman run` and `bench` ignore Cursor use "Never" (only the panel applies it)
- [x] U3 `open_url` lands in whichever browser instance macOS picks when two are running, then acts in the first
      one found; also B8 (no scheme)
- [x] U4 A headless run cannot see an app launched during the task
- [x] U5 Half the local Planner's passes (49 of 99) were only the check line with no action; the prefill is the
      suspect. It was measured on whether the line appears, not on whether an action follows
- [x] U6 It re-proposes actions that were just refused; gets stuck on an app's leftover state (Calculator in
      another mode)
- [x] U7 A false "the app's window is covered" warning
- [ ] U8 "Done" messages are raw element dumps (`StaticText label="Input" value="1,813"`)
- [ ] U9 Panel: "Next" rows cut off with "…"; "Said:" and "Answered:" repeat one line; the last task's context
      shows in the next task's first check line
- [!] U10 `wingman run` cannot take "try again" after a stop (the process exits). Khang's call: it would change
      the command from "one request, then exit" to staying open for follow-ups after a failure
- [ ] Browser permission: `wingman doctor --ask-automation` asks for it ahead of time; mid-task nothing is sent
      without it. Twelve checks need a real browser (listed in the fix report; next UAT round)
- [ ] No output cap on the local Planner's live replies (a computed cap of 0 reaches Ollama as none); the second
      opinion is forced into JSON though its prompt asks for plain text, so its advice is recorded empty; the
      refusal explanation is cut at 140 characters before the part that says what to do instead
- [ ] The tester created `~/.wingman/prefs.json` (cursor "never", advisor off); Khang to keep or remove

- [ ] B1 Two monitors: displays left of or above the main one unverified
- [ ] B2 The advisor's whole-screen view sends the main display (default to the target window)
- [ ] B4 A failed window capture silently becomes the whole screen
- [ ] B5 The repeat guard misses loops whose steps vary
- [ ] B7 The same label on two elements costs a pass each time
- [ ] B8 `open_url` without a scheme fails
- [ ] B9 Coordinate clicks without a screenshot waste a pass
- [ ] B10 Junk lessons from text that was always on screen
- [ ] B11 Rotating ads count as page changes
- [ ] The test suite takes real display-awake holds from macOS ("Wingman is working on a task"); tests must fake them
- [ ] From run `163031`: the `look` loop (61 looks); Finder or Terminal left in front
- [x] B3 Chrome autocomplete saved typing methods as broken (Track C)
- [x] B6 Clicked an unlabeled link, then a Cloudflare check (Track C)

## Khang's decisions

- [x] Which RPG the final test uses: Wingman's lead picks one (2026-12-17). A single-player 2D browser game with real-time combat (hit monsters, drink a potion when HP is low); a lighter 2D world is fine. Fallback if no good public candidate: a subagent builds an original 2D side-scrolling RPG with that style of mechanics (platforms, ropes, monsters, HP and potions, portals between maps), own art and names
- [!] Whether engine-drawn marks and frame gating are allowed on acceptance runs
- [!] Whether to run `make app` (it creates a keychain on the machine)
- [!] Whether to keep the live-mode cursor rule once he has seen it

## Bug details

### High

**B1. Two monitors: full-screen captures see only the main display**
- Seen: 2026-12-17 · `190513`, `180233`, `175909` (Chrome on the second display, Terminal on the main one)
- Evidence: `190513:165 💭 Terminal in front, not the reaction test page`; in `180233:93-97` a click planned on
  that picture led to an ad page and a Cloudflare check.
- Cause: `grab_main_display()` (`screen_stream.py:127`) captures `CGMainDisplayID()` only. It feeds the brain's
  screenshot when the target is frontmost (`session.py:1371`), the advisor's whole-screen view and change detection.
- Fix: capture the target window; when the screen is needed, the display holding it, with that display's origin for
  clicks; change detection on that display.
- Status: fixed for the new engine in Phase 2 S1 (frames from the working window on whichever display it is on, per-display origin and scale; fake second-display test). Real displays left of or above the main one are unverified. The old step loop (session.py) still uses the main-display grab until S2 moves it into the engine.

**B2. The advisor's whole-screen view sends whatever is on the main display**
- Seen: 2026-12-17 · `190513` (prefs `advisor_view: "screen"`)
- Evidence: `190513:41 💡 advisor: The Terminal shows that switching the Careful brain or Coder…`;
  `advisor-01-advice.jpg` is the Claude Code terminal (code, session names). Sent to OpenAI.
- Cause: `advisor.capture_screen` (`advisor.py:248`) grabs the main display for `view == "screen"`.
- Fix: default to the target window.
- Status: open. Relief: set Settings → Advisor → what it sees to the window.

**B3. Chrome autocomplete gets typing methods saved as broken**
- Seen: 2026-12-17 · `175909`, `180233`, `190808`
- Evidence: `175909:11 → typed, but the field still shows 'humanbenchmark.com/reaction/test'`; then
  `→ error: could not type: no method applies` (7 times in `180233`). `~/.wingman/capabilities.json`, Chrome:
  `type · ax_value · ok: false`, `type · select_all_keys · ok: false`.
- Cause: the suffix Chrome filled in made the read-back differ; `runner.py:254` → `mark_failed` (`lanes.py:338`)
  saves the method as broken for all of Chrome, leaving `set_text` nothing to try.
- Fix: typed text plus a suffix is autocomplete (press Delete); one mismatch must not be saved; navigate with
  open_url. Clear the two saved entries.
- Status: fixed in Track C (`0769926`). Two causes: each read-back mismatch saved the method as broken, so after three
  set_text had none ("no method applies"); and Return was pressed before the read-back, opening the completed address.
  Now the suggestion after the typed text is removed with Delete, Return comes after the check, a method seen failing
  is tried last (background before your keyboard) rather than dropped, and a mismatch is saved only after two in a
  row. The two old entries in `capabilities.json` no longer block typing (tried last); deleting them is still
  tidier. open_url without a scheme (B8) is not changed.

**B4. A failed window capture silently becomes the whole screen**
- Seen: 2026-12-17 · same runs as B1
- Cause: `session._screenshot` (`session.py:1371`) falls back to the full-screen frame with no note.
- Fix: retry, or tell the brain it could not see the app; log which capture each pass used.
- Status: open.

### Medium

**B5. The repeat guard misses loops whose steps vary**
- Seen: 2026-12-17 · `180233:130-161` (cmd+a → type fails, about 6 rounds until Esc Esc)
- Cause: `_futile` (`session.py:721`) only counts identical actions back to back.
- Fix: count repeated failures toward the same goal. · Status: open.

**B6. Clicked an unlabeled link on an ad page, then a Cloudflare check by itself**
- Seen: 2026-12-17 · `180233` (`▶ Clicked the empty link at its spot`; `:100-101` clicked "Verify you are human")
- Fix: avoid unlabeled links on ad-heavy pages; stop and ask at human-verification checks.
- Status: fixed in Track C (`b53bf64`): human-verification checks (by frame origin, words, role) are refused in the
  runner for every brain, with one line asking him to do it (`runner.stop` ends the task once the session wires it);
  a link with no label is clicked only by position; a click that lands on another site is said in one line and
  undone with Back (`runner.notice`).

**B7. The same label on two elements costs a pass each time**
- Seen: 2026-12-17 · `190513:19` `(not done: 2 elements show "Click!" ([9], [10]): add "element")`, 8 times
- Fix: when the matches are one control (label inside its clickable box), pick the clickable one. · Status: open.

**B8. open_url without a scheme fails**
- Seen: 2026-12-17 · `190513:195` `open humanbenchmark.com/reaction → returned non-zero exit status 1`
- Fix: add `https://` when there is no scheme. · Status: open.

**B9. Coordinate clicks without a screenshot waste a pass**
- Seen: 2026-12-17 · `180233:10, :71` `coordinates need a screenshot, and this look had none`
- Cause: `_wants_screenshot` (`session.py:1354`) skips it when the page has enough elements.
- Fix: send one when the last reply used coordinates or the task is visual. · Status: open.

**B10. Junk lessons from text that was always on screen**
- Seen: 2026-12-17 · `170533:47` `“CPU” is shown once it is done`; `162738:64` `“s in a line and message”…`
- Fix: a completion sign must be a whole label that appeared at the end. · Status: open (also with Fable).

### Low

**B11. Rotating ads count as page changes**
- Seen: 2026-12-17 · `175909:104` `removed "/BestBuy_2026_F2_Headline_GiftReadyDeals"` after the scout's click
- Fix: ignore changes in ad frames, or changes that happen without any action. · Status: open.

## Enhancement details

**E1. Triggers: "when X is seen, do Y", armed by the model, checked by the engine at frame rate**
- Evidence: reaction test 158 ms with a script (`175909:131`); 4,823–21,361 ms with today's step loop, 2–4 s per pass
  (`180233:84 ⏱ … total 2.67 s`).
- Note: a Reactive Model (fast) deciding on every frame can be quick (Fable, synthetic frames: Holo-3.1-4B ~170–210 ms, a 450M
  model ~80 ms, gpt-4.1-mini 650–860 ms). Khang's rule: the reaction test is passed by the model reacting. Triggers
  are for tens-of-milliseconds control and long play.

**E2. Say what it cannot do, and answer questions about itself**
- Evidence: `190808` "What was your best time? Why can't you…" → it typed a URL instead of answering.
- Note: the question part is in Fable's Phase 2.

**E3. A live streaming model (Skydive-style)**
- Candidates: `gemini-4-live` (video ~$0.002/min, audio ~$0.005/min, free tier); MiniCPM-o 4.5 local (test frame
  appending and click precision). The advisor need not stream.
- Cautions: Google's free tier may use the content (the screen): use paid and the target window only. Confirm tool
  calls on Live. Reference: Freefall's Live mode.

**E4. A fast decision model for yes/no checks** ("done?", "risky?", "for me?")
- `gemini-decision-2`: $0.10 per 1M input, free 200 RPM. Freefall: 736 ms for five checks against 2.6 s on the main
  model.

**E5. Six timings per action** (after Freefall): observation, transport, inference, dispatch, app response, feedback.

**E6. Agent-written game controllers**
- Goal (Khang): handle any long, complex task, learn from it, and write macros, scripts, controllers or tools
  whenever they help; figure games out by watching, demonstration or trying. Controllers are first-class.
- Lessons from Hooky (a MapleStory Classic bot, site only): a frame-rate engine plays in code while the AI only
  presses its buttons; exact reference images of the game's own art; position from the minimap; every action
  verified within a second; park safely on trouble; fixed window size.
- Fable's design: a controller (a script run as a closed loop: observe, act, repeat) is one more brain on the loop
  (triggers + state reading + a script in the sandbox), written by the cloud helper, runs only in states it recognises and otherwise hands back; judged by
  engine facts (rate, deaths, stalls); saved after a verified run. Reference images: small regions cut from its own
  window captures before any text entry, kept in the skill's folder, never in prompts.
- Scope: advice, not a rule (Khang wants complex RPGs as tests). Online games may ban automation. Our limit: no
  features meant to evade cheat detection. Open: which game is the "golden test"?
- Order: after Phase 2's loop; E1 (triggers) first, then controllers, then reference images.

## With Fable (pointers only)

- Talking to the agent; one place that decides what an utterance is (Phase 2.1, 2.2).
- Demonstrations as one recorder; "watch me" inside a sentence; hold the key and narrate (after the freeze).
- Detachable, resizable panel (Phase 2.5).
- From `163031`: the `look` loop (61 looks), Finder/Terminal left in front, junk lessons. (The advisor's 401 key
  retried: fixed in Track C, `a4b9c7f`: a refused key turns the advisor off for the session with one line.)

## Done

- 2026-12-17 · `a8dad67` · Changing the Careful brain or Coder in Settings raised ImportError (`stoppable`) and
  changed nothing (the Planner Model's role); now `SkillDriver.set_roles`.
