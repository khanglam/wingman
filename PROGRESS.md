# Wingman progress

**Overnight rework · 19 December 2026** · [Design and release gates](Redesign.md) · [Run Wingman](README.md) · [Acceptance tasks](uat/README.md)

## What you can try

Open Wingman and hold your configured talk key or the microphone button. Try “On this screen, …” to include the current window with the first request when cloud pictures are enabled. The owl opens or folds the conversation. CC toggles captions. The red button stops work or hides the idle dock. Memory lets you search, correct and forget entries. Progress shows timing, provider usage, retained skills and controller runs.

## Measurements

| Check | Result | Limits |
| --- | --- | --- |
| Saved preference applied in a new session | 20/20 randomized browser layouts had the correct setting. First click median 1.118 s, p95 1.508 s, maximum 2.848 s. Finish median 2.345 s. | Live GPT‑6.2 Sol on a synthetic offline page with four tools. Screenshots and clicks went through headless Chrome. Real desktop overhead excluded. [Repeat](uat/bench_screen.py) |
| Warm local transcription | Median 375 ms, p95 397 ms over 20 clips. All four Stop clips recognized. | Five synthetic sentences at four speech rates. Microphone excluded. |
| Session cancellation | Median Stop 0.5 ms and redirect 1.3 ms in the latest 20 trials each. | [Stalled model simulation](uat/bench_session.py) with mocked key release. |
| Skill improvement | A model-authored batcher beat the baseline on five fresh paired cases. Median simulated cost fell from 9,620 to 2,372. | Reviewed the generated draft before running it against a separate grader. It was given the cost formula. |
| Memory and transfer | Tested migration, conditions, task overrides, duplicate evidence, correction, forget, failed drafts, rollback and rechecking a transferred snapshot. | Keyword retrieval can miss paraphrases. [Memory](src/wingman/memory.py) · [Practice](src/wingman/learning.py) |
| Cost reporting | A separate live selection exercise recorded four calls, 8,324 input and 379 output tokens. Provider returned zero cost. | Missing prices are counted separately. Provider reports do not establish actual billing. [Meter](src/wingman/metrics.py) |

## Game evaluation

[Archived controller replay](uat/replay_meadow.py) used 90 seconds per run, five seeds (11–15), two controllers and two color profiles. The [grader](uat/grade_vale.py) counted game events independently. All 20 trials had zero deaths.

| Capture profile | Baseline kills by seed | Later controller kills by seed |
| --- | --- | --- |
| Display P3, matching training | 3, 3, 3, 3, 3 | 9, 9, 9, 9, 9 |
| Browser sRGB | 3, 3, 3, 3, 3 | 3, 0, 0, 0, 0 |

The later controller relies on exact color values. The capture library now supports explicit ICC conversion. The archived code stays pinned for regression testing. New controllers should record their training profile and use the same one for inference.

A separate hand-written controller accepted and completed Wickvale quest 1 on seeds 1–3 in 17.77, 19.40 and 17.35 game seconds. Each run recorded six kills and zero deaths. A separate low-health test restored 12/50 HP to 50/50. This establishes a benchmark for a learned controller. Autonomous quest learning and sustained MMORPG play are open.

## Engineering checks

- 59 tests passed, including offscreen WebKit, voice state transitions, restart immediately after Stop, and dropping old pictures when cloud sharing is switched off. Run `uv run python -m unittest discover -s tests`.
- Wheel built with the new panel and runtime modules. Static checks passed. Removed stale voice code and replaced the machine-specific meadow grading script with a portable headless runner.
- Remaining desktop checks require Accessibility, Microphone and Speech Recognition. The test process has Screen Recording permission. Permissions can differ for the installed launcher.

## Revised Mac panel and retained skills

- Replaced the earlier chat bar with a 236 × 56 voice dock. The separate AppKit caption panel ignores mouse events. The owl opens Chat, Memory, Progress and Settings on demand. The installed launcher was subsequently restarted to verify the window fix.
- All 64 tests passed including WebKit controls, native caption sizing and mouse handling offscreen. Ruff and git diff checks passed.
- Pending model calls now wait for push-to-talk corrections. In `uv run --with playwright python uat/bench_screen.py --voice`, synthesized speech through local Whisper and a live model changed Large to Medium before the pending click. Only Medium was clicked. Release to click took 1.397 s, verified finish 4.074 s. A fresh session applied Medium in 1.582 s and finished in 2.829 s. One pair in a headless browser with simulated audio input, no microphone or Apple live words.
- Started a 3,620 s headless Wickvale evaluation on seed 42 with the archived v3 controller, training display profile and two scheduled five-second input interruptions. Early observation at 189 s shows 66 XP and 9 kills, unchanged from 39 s. Investigate stalled progress.
- Added retained skill discovery in task context and practice apply. A fresh model session used a retained batching skill correctly after its draft was removed. Median local execution was 14.35 ms over 20 inputs, excluding model routing.

## Local execution, stalls and game transfer

- In Progress, retained skills can run directly on JSON input. WebKit sends the selected version hash to a background worker. It rejects changed snapshots and supports Stop. In 20 offscreen requests doubling integers via the native bridge, request to displayed result took 56.5 ms median, 58.8 ms p95 and 61.0 ms max. No model call. This is direct invocation with a prepared input.
- The 9 meadow kills exhaust the available enemies. The old controller kept attacking empty space. During wait, controllers that report a numeric progress field now stop after a configurable interval without improvement. Tests cover release, recording the cause, and continuing when the score rises. The old archived replay is independent of this mechanism.
- A live Sol session evaluated an exact-color baseline and proposed a new RGB health reader. I reviewed the proposed code before running it. `uv run --with playwright python uat/bench_health.py` compares the saved draft against the baseline, copies the retained skill and evaluates it again in a fresh task, removes the drafts, then tests on actual rendered Wickvale pixels. Median absolute fraction error fell from 0.525 to 0 and from 0.309 to 0 on two sets of five synthetic bars. On 20 game starts spanning five sizes and sRGB and Display P3, all 10 injured starts used one potion, all 10 healthy starts used none. The harness supplies the bar location and the potion threshold. No live model required for replay.
- 67 tests passed with local skills and stall handling. The installed launcher was subsequently restarted to verify the window fix.

## Recovery and model-directed quests

- Stop now releases only keys held by Wingman on their original process IDs. A child process records held keys so the parent can release them after forced termination. Test with mocked Quartz and a real controller subprocess passed under 250 ms. A live desktop timing still requires permissions.
- Long controller waits record checkpoints every ten seconds. Explicit resume uses the last report, task, original goal, follow-up corrections and attempted actions. Startup-only logs and truncated final records are covered. Unrelated new requests leave prior context behind.
- 70 Python tests passed together, plus a separate endurance-grader test and two Node simulation tests. Wheel built successfully.
- [Quest evaluation](uat/bench_quest.py) used live Sol with rendered pixels, a bounded action vocabulary and handwritten walking and combat. The model chose which actions to take and where to go. No model access to game internals. Seed 111 finished in 32.29 s with 7 calls, 7 kills and zero deaths. A route saved after independent hand-in verification completed on seeds 112–114 in 22.70, 22.37 and 20.22 s with zero calls and deaths.
- [Patrol mode](uat/wickvale/README.md) moves the quest giver and replenishes ordinary enemies. On seed 121 the fixed route killed six but failed to accept or deliver the quest. A fresh live planner recovered from the changed position and returned to Tamsin at x≈210 after checking the old position near x≈777. Verified hand-in at 31.65 game seconds, 33.88 s wall time, 10 calls, 6 kills and no deaths. One changed layout does not establish general navigation. The harness stores successful routes outside the app.
- The standard-mode archived endurance run is still in flight. It exhausted all nine enemies before the first minute. Its continued input cannot demonstrate productive hour-long play.

## Launcher and game trials

- Fixed opening a hidden, running Wingman. Explicit launch and reopen now show Chat on the pointer display and focus the composer, preserving drafts. Verified a 480 × 316 on-screen window on launch and verified macOS dispatched reopen to a hidden test app using the same delegate. The installed app reported voice ready and missing Accessibility and Screen Recording. Live typing into other apps and cursor control remain unverified.
- The 18 synthetic memory regression queries improved from 5 to 18 exact result sets. An independent small paraphrase probe still missed 4 of 6. A local macOS embedding prototype recovered 6 of 12 on a separate sample at similarity 0.6, with one false match. Automatic semantic matching remains disabled.
- [Game trials](uat/index.html) opens five modes. Each loaded a visible canvas in offline Chrome. The live planner completed Tidewatch seed 17 in 33 turns. Fixed replay on seed 120 failed with ten blocked moves. Both fresh and prior-lesson sessions on 120 completed in 31 turns without deaths. Five model calls fresh, four with a retained lesson. One pair cannot establish a learning advantage. Usage snapshots now wait briefly for late provider trailers in batch evaluations.
- [Wickvale expedition](uat/wickvale/README.md) tracks renewable waves and rune interruptions. Sol matched five game rune sequences from screenshots without a mistake. The local handwritten controller cleared two full waves on seed 27 in 25 seconds with two completed puzzles, 139 XP and no deaths. [Offline grading](uat/grade_expedition.py) separates movement metrics from XP gain.
- 87 Python tests, 9 Node tests and scoped Ruff checks passed.

- Added permission shortcuts and a **Check again** action for the next launch. Checked the WebKit controls separately and left the running session intact. macOS still reported an on-screen Wingman window four minutes after launch.
- Expedition seed 77 ran for three minutes with 18 clears, 18 solved rune puzzles, 1,247 XP, zero deaths and no keys held at the end. This measured a fixed controller. Level gains can affect the XP rate.

### Recovery and privacy checks

- Integrated the [health reader](uat/health/reader.py) into the local expedition controller. On seed 77, the first 120 seconds went from 13 healing potions consumed to zero with no deaths. The repeat cleared 11 waves, solved all 11 puzzles and finished with no held keys. XP fell from 792 to 740 in those two samples. This demonstrates less waste, with no claim of improved speed.
- Added a [five-seed comparison](uat/compare_expedition.py) using the same selection rule as local skill practice. It checks for input during a three-second pause and a kill after resumption. The first batch uses the earlier health logic for both policies. Separate hour-long runs are in progress on a finite map and renewable waves.
- Screenshot and demonstration paths now withhold frames when Accessibility is denied, the password scan times out, or a detected secure field cannot be located. Other private content can still be visible. Tested simulated failures, including the absence of saved frames. Changes apply after relaunch.
- 96 Python tests, nine Node tests and scoped Ruff checks passed. Live desktop input checks still need the installed app's Mac permissions.

### Task history and transfer

- **Memory → History** shows up to 20 evaluations for an outcome, including the lesson, source reference, date, verdict and whether it is current. Old databases cannot recover missing earlier text. Corrected preferences keep no previous text. Restart, migration, scope, deletion and WebKit checks passed. Changes take effect on the next launch.
- First screen capture and first completed desktop input or URL opening now have separate timings. Selecting an app and launching a program no longer count as completed input. Single-request terminal runs allow up to three seconds for outstanding provider usage after completion and report unfinished accounting. Stop skips that wait.
- Tidewatch seeds 120–124, fishing, Sol. Replaying all ten key histories verified fish deliveries without deaths. Both groups had a median of 29 turns. The lesson won once, tied three times and lost once. Some earlier runs predate outgoing memory instrumentation.
- [Fishing to mining](uat/tidewatch/README.md), seeds 201–205. Verified the expected presence or absence of the fishing lesson in all 53 outgoing contexts. Both arms delivered ore five times without dying. The lesson won two pairs and lost the comparison. Median turns were 30 fresh and 31 with memory. Median wall times were 9.607 and 9.647 seconds. Fresh used 27 calls and 87,741 input / 1,856 output tokens. With memory used 26 calls and 86,949 input / 2,111 output tokens. Provider-reported cost was zero, with no missing prices. The single lesson did not establish improved navigation.

- The first paired Wickvale evaluation finished. Across seeds 301–305, distance-aware targeting beat ground-first on all five pairs. Median XP rose from 198 to 257 over 42 seconds. All ten runs released input during the scheduled pause, resumed combat, solved a rune and cleared a wave with no deaths. Both policies were handwritten and used the same earlier health logic. Five fresh pairs with the improved health reader on seeds 401–405 also favored distance-aware targeting in every pair. Median XP rose from 188 to 309. That strategy is now the benchmark default. A separate 20-second headless Chrome trial on seed 601 measured 23.02 cycles per second.
- Combined checks passed with 105 Python tests, nine Node tests, scoped Ruff and whitespace validation.

### Local voice and visual route planning

- Installed Kokoro v1.0 and checked both weight files. Settings now offers Heart, Bella, Michael, Fenrir, Emma, the Mac voice and a Preview control. Heart is the initial local choice. The running app is untouched until quit and relaunch. The first audio buffer took 747 ms cold and a median of 298 ms across 19 warm short phrases on the M5, maximum 392 ms warm. Measured with real synthesis and a silent test sink. Confirmed the output device accepts 24 kHz mono. Audible onset and perceived quality still need a listening check.
- A truncated planner draft exposed an output-limit handling bug. Single completions now reject truncation. A live session can retry in shorter steps while preserving executed actions.
- After reviewing a Sol-authored [route planner](uat/navigation/route.py), I tested it through practice, copy and re-evaluation on fish and ore. See [the benchmark](uat/bench_navigation.py). The planner receives a reference map image, the current map image and a contract. Five cases per contract passed. Separate browser exports verified 19/20 new deliveries, median planning 121.55 ms. Seed 806 failed after a death. This is an initial baseline with a supplied map format and search hint.

### Recovery, responsiveness and quitting

- The reviewed model revision accounted for enemy attacks and healing. It recovered the baseline failure on seed 615 while matching the four other outcomes. The selected revision delivered on island 806 and 16 fresh ore islands. After simplifying the turn model, the planner passed the original 20 maps and a further 20 fresh browser trials, median planning 136.6 ms on the fresh set. These runs use original local game fixtures and a supplied starting board.
- Practice now tests up to ten prior failures or pinned seeds separately from five fresh cases. A failed regression vetoes promotion. Passing it cannot count as a new win. The Tidewatch evaluator pins 806, which passed in 24 turns.
- Moved microphone startup and teardown off the UI thread. [Listening acknowledgment](uat/bench_listening.py) took 4.02 ms median and 4.24 ms p95 over 20 offscreen WebKit DOM checks with simulated 150 ms microphone startup. This excludes hardware event dispatch and display scanout. Synthetic speech through Whisper and Sol redirected the pending click in 1.432 s. A new session applied the corrected preference in 1.792 s.
- The menu bar sparkle already offers Quit Wingman. Added a separate Quit Wingman button in Settings for the next launch. The idle handset hides the panel. Tested the WebKit button and mocked native termination without quitting the user's app. The complete suite passed 119 tests before adding this test, then 20 panel and voice tests passed.

- Added a [Finder quit helper](scripts/quit_wingman.command) for older builds when the status icon is hidden. It checks the bundle identifier and exact installation path before requesting normal termination. Shell syntax and simulated target selection passed. The active user session was left untouched.

### Native launcher and branch promotion

- The script launcher had no native main bundle identifier and its menu item measured 38 × 0 points. Replaced it with a signed native executable using the project's Python environment. In an isolated app the menu item measured 38 × 39 at the top of the display, and its menu exposed Show or hide Wingman, Stop and Quit Wingman. A macOS quit request stopped a real test controller, released two simulated held keys and ran cleanup. The helper now services the Mac event loop while waiting for exit. Installed the new launcher and left the user's app closed.
- The new version moves to `main`. Version 1 is preserved at `fe458c8` on `deprecated`, including the four local commits beyond the previous GitHub default. Original development tip `ecae55e` remains in the new version's history.

- Pre-promotion checks passed with 120 Python tests, 9 game tests, scoped Ruff and staged whitespace checks. The archived endurance run released input at both scheduled pauses and resumed after 5.083 and 5.100 seconds with no held keys. Its map was already empty. The separate renewable run is still in progress.

## Next verification

1. Verify the live desktop path under granted permissions, including global Stop, focus and cursor restoration.
2. Repeat the voice correction test using real audio and on-screen Mac controls.
3. Compare autonomous learning against a fresh start on unfamiliar tasks and test prolonged gameplay, including recovery and transfer.
