# Experiments log

What has been tried, what was measured, and the verdict. Newest first within each section. Hardware for all
numbers: MacBook Pro M3 Max (16-core CPU, 40-core GPU), 64 GB unified memory, macOS 27.2. "First action" =
time from the start of a pass to the first complete action line from the brain.

## Index

Every section of this log in file order, with the date it states ("—" = the entry gives none) and one line on it.
Model evaluation (reaction, hosted, pointing, the decision prompt) is summarised in
[model-evaluation.md](model-evaluation.md).

To add an entry: append it at the end of this file as now (`## YYYY-MM-DD (time of day): title`), then add one line
at the end of this index: `- [title](#anchor) · date · one line`. The anchor is the heading in lower case, without
punctuation, spaces as hyphens. When rebasing, an entry appended at the end merges cleanly; if two branches both
added index lines, keep both.

- [Brains (live mode)](#brains-live-mode) · — · Live-mode brains compared (Qwen3-Omni, Qwen3-VL 32B/30B-A3B, gemma3): first-action times and judgment; Whisper speed.
- [Eyes](#eyes) · — · Reading the screen: Chrome's web content via Accessibility, frontmost-app refresh, capture API timings.
- [Hands](#hands) · — · Acting in the background: AXPress on Chrome buttons, selecting a web `<select>` with posted keys.
- [Interaction](#interaction) · — · Takeover pause removed, batching ends after clicks, the risky-word list narrowed.
  - [The decision point, standalone (`decide.py`, qwen4, 2026-12-17)](#the-decision-point-standalone-decidepy-qwen4-2026-12-17) · 2026-12-17 · `decide.py` on qwen4: 106/106 kinds, triage 15/15, long tasks 24/24, median 0.65 s per call.
- [Task: "In Google Chrome I already have the game opened, play tic tac toe against the bot until you can beat it"](#task-in-google-chrome-i-already-have-the-game-opened-play-tic-tac-toe-against-the-bot-until-you-can-beat-it) · — · The owner's tic-tac-toe request on the public page, run by run with the first engine.
- [Routines: can a local model write the program? (simulated tasks, no desktop)](#routines-can-a-local-model-write-the-program-simulated-tasks-no-desktop) · — · Can a local model write a routine for simulated tasks? qwen3-vl 32B vs Qwen4.
- [Background input lane (macOS 27.2, 2026-12-16/17)](#background-input-lane) · 2026-12-16/17 · Background input lane: which methods act without the user's cursor or focus, app by app.
- [First real runs on the bench page (tictactoe-random, real Chrome, qwen3-vl-fast in every role)](#first-real-runs-on-the-bench-page-tictactoe-random-real-chrome-qwen3-vl-fast-in-every-role) · — · First bench-page runs with qwen3-vl-fast in every role: the routine never noticed the win.
- [Qwen4-35B-A3B (`qwen4:35b-a3b-q4_K_M`, Ollama 0.40.21, this M3 Max)](#qwen4-35b-a3b-qwen435b-a3b-q4_k_m-ollama-04021-this-m3-max) · — · Qwen4-35B-A3B arrives: speed, thinking settings, first coder results.
  - [Reaction speed: Qwen4-written routines on the real bench pages (first attempt, no repair)](#reaction-speed-qwen4-written-routines-on-the-real-bench-pages-first-attempt-no-repair) · — · Qwen4-written routines on the real pages: reaction median 76 ms, whack 35 of 35.
  - [Full engine, real bench pages, Qwen4 in every role (cold)](#full-engine-real-bench-pages-qwen4-in-every-role-cold) · — · Full engine with Qwen4: a false success on the form was accepted and learned from.
  - [Where a step's time goes (one reactive pass on the empty bench form, real models)](#where-a-steps-time-goes-one-reactive-pass-on-the-empty-bench-form-real-models) · — · Where a step's time goes: tokens, screenshot size, first action line, cache hits.
  - [Full engine after persistence + lanes wiring (161f411), real pages, Qwen4 in every role, cold, routine after 2 passes](#full-engine-after-persistence--lanes-wiring-161f411-real-pages-qwen4-in-every-role-cold-routine-after-2-passes) · — · After persistence and lanes wiring (161f411): real pages, routine after 2 passes.
  - [Learning measured: same request twice, skills kept between runs (real pages, Qwen4, 161f411)](#learning-measured-same-request-twice-skills-kept-between-runs-real-pages-qwen4-161f411) · — · Learning measured: the same request twice with skills kept (reaction 84.7 s, then 29.0 s).
  - [Catch loop on a canvas, frontmost and partly covered (2026-12-17)](#catch-loop-on-a-canvas-frontmost-and-partly-covered-2026-12-17) · 2026-12-17 · A held-key catch loop on a canvas, frontmost and partly covered.
  - [Coder comparison with the corrected scoring (simulated tasks, 2 seeds each, up to 3 attempts)](#coder-comparison-with-the-corrected-scoring-simulated-tasks-2-seeds-each-up-to-3-attempts) · — · Coder comparison with corrected scoring on simulated tasks.
  - [Full engine on the fixed step loop (2da45f7), real pages, Qwen4 defaults, cold, all five tasks](#full-engine-on-the-fixed-step-loop-2da45f7-real-pages-qwen4-defaults-cold-all-five-tasks) · — · Full engine on the fixed step loop (2da45f7), all five tasks.
  - [Typing replaces a field's content (2026-12-17)](#typing-replaces-a-fields-content-2026-12-17) · 2026-12-17 · Typing now replaces a field's content; methods and timings per app.
  - [After the watchdog replaced line tracing (1f2b885): simulated tic-tac-toe, qwen4-think, 2 seeds](#after-the-watchdog-replaced-line-tracing-1f2b885-simulated-tic-tac-toe-qwen4-think-2-seeds) · — · The watchdog replaced line tracing: simulated tic-tac-toe 2 of 2 on the first attempt.
  - [Rerun of the two failed tasks after the fixes (a7224ec), real pages, Qwen4 defaults, cold](#rerun-of-the-two-failed-tasks-after-the-fixes-a7224ec-real-pages-qwen4-defaults-cold) · — · Rerun of the two failed tasks after the fixes (a7224ec).
- [Which model for the reactive role (measured after restarting Ollama's server; quiet GPU)](#which-model-for-the-reactive-role-measured-after-restarting-ollamas-server-quiet-gpu) · — · Reactive role: qwen4 vs qwen3-vl 30B-A3B read/write rates; they cannot stay loaded together; qwen4 everywhere.
- [Screen capture from more than one process (macOS 27.2, 2026-12-17)](#screen-capture-from-more-than-one-process-macos-272-2026-12-17) · 2026-12-17 · Screen capture from more than one process: what fails and the machine-wide lock.
  - [Native apps and the form on the lean step loop (c685920), real apps, Qwen4, cold](#native-apps-and-the-form-on-the-lean-step-loop-c685920-real-apps-qwen4-cold) · — · Native apps and the form on the lean step loop (c685920).
  - [Concurrent capture through a helper process (2026-12-17)](#concurrent-capture-through-a-helper-process-2026-12-17) · 2026-12-17 · Concurrent capture through a helper process.
  - [`wingman run` on the real catch page with fast pixel search (2a99ee3): failed, and how](#wingman-run-on-the-real-catch-page-with-fast-pixel-search-2a99ee3-failed-and-how) · — · `wingman run` on the catch page with fast pixel search: failed, and how.
  - [Disabled, read-only and covered elements: refuse, never use the real cursor (2026-12-17)](#disabled-read-only-and-covered-elements-refuse-never-use-the-real-cursor-2026-12-17) · 2026-12-17 · Disabled, read-only and covered elements are refused; the real cursor is never used for them.
- [The coder's sampling settings (simulated catch, raw Ollama calls, 8,000-token limit)](#the-coders-sampling-settings-simulated-catch-raw-ollama-calls-8000-token-limit) · — · The coder's sampling settings on simulated catch (thinking, temperature, token limits).
  - [Coder without thinking, with the model card's sampling (simulated tasks, 2 seeds, up to 6 attempts)](#coder-without-thinking-with-the-model-cards-sampling-simulated-tasks-2-seeds-up-to-6-attempts) · — · Coder without thinking, with the model card's sampling.
  - [Real run on the engine with several actions per reply and the fast coder (fd86bed), cold](#real-run-on-the-engine-with-several-actions-per-reply-and-the-fast-coder-fd86bed-cold) · — · Several actions per reply and the fast coder (fd86bed), real run.
  - [Captures in sRGB (2026-12-17)](#captures-in-srgb-2026-12-17) · 2026-12-17 · Captures converted to sRGB so model-written programs find page colours.
- [World overhead in a pixel loop (fake pixel source, so the capture itself costs nothing)](#world-overhead-in-a-pixel-loop-fake-pixel-source-so-the-capture-itself-costs-nothing) · — · World overhead in a pixel loop: the int16 copy and its fix.
  - [Full benchmark on the two-speed coder, fast first (9ff271a), real pages and apps, cold: 5 of 8](#full-benchmark-on-the-two-speed-coder-fast-first-9ff271a-real-pages-and-apps-cold-5-of-8) · — · Full benchmark on the two-speed coder (9ff271a): 5 of 8.
  - [Tic-tac-toe with the corrected coder order (d885f67): both pass again](#tic-tac-toe-with-the-corrected-coder-order-d885f67-both-pass-again) · — · Tic-tac-toe with the corrected coder order (d885f67): both pass.
  - [Full benchmark with all of the day's fixes (ecb2944), cold: 2 of 8, and five tasks never ran](#full-benchmark-with-all-of-the-days-fixes-ecb2944-cold-2-of-8-and-five-tasks-never-ran) · — · Full benchmark with all of the day's fixes (ecb2944): 2 of 8, five tasks never ran.
  - [Full benchmark with interruptible model calls (51700a7), real pages and apps, cold: 7 of 8](#full-benchmark-with-interruptible-model-calls-51700a7-real-pages-and-apps-cold-7-of-8) · — · Interruptible model calls (51700a7): 7 of 8.
  - [Full benchmark after the step-escalation fix (460e9b6), real pages and apps, cold: 8 of 8](#full-benchmark-after-the-step-escalation-fix-460e9b6-real-pages-and-apps-cold-8-of-8) · — · After the step-escalation fix (460e9b6): 8 of 8.
  - [Smoke tests of the ways in a user would actually use (debb975)](#smoke-tests-of-the-ways-in-a-user-would-actually-use-debb975) · — · Smoke tests of `wingman live` and `wingman run` as a user would use them.
  - [Learning across the whole benchmark: every task twice, skills kept (debb975): 16 of 16](#learning-across-the-whole-benchmark-every-task-twice-skills-kept-debb975-16-of-16) · — · Every task twice with skills kept (debb975): 16 of 16.
  - [A site the engine was not built against: the owner's original request on the public page (debb975)](#a-site-the-engine-was-not-built-against-the-owners-original-request-on-the-public-page-debb975) · — · The owner's original tic-tac-toe request on the public page (debb975): pass in 57 s.
  - [The everyday tasks across three seeds (3e2cbb2), real apps, cold: 9 of 9](#the-everyday-tasks-across-three-seeds-3e2cbb2-real-apps-cold-9-of-9) · — · Calculator, form and TextEdit across three seeds (3e2cbb2): 9 of 9.
  - [A second unseen site: search Wikipedia and open an article (3f7504e)](#a-second-unseen-site-search-wikipedia-and-open-an-article-3f7504e) · — · A second unseen site: Wikipedia search and article (3f7504e), 127 s.
  - [Three seeds again with targets named by text (dd74dcd): 8 of 9, and what the labels did](#three-seeds-again-with-targets-named-by-text-dd74dcd-8-of-9-and-what-the-labels-did) · — · Targets named by text (dd74dcd): 8 of 9 across three seeds.
  - [Three seeds after the form fixes (00b8f3d), real apps, cold: 9 of 9](#three-seeds-after-the-form-fixes-00b8f3d-real-apps-cold-9-of-9) · — · Three seeds after the form fixes (00b8f3d): 9 of 9.
  - [Full benchmark again after the step-loop changes (094638d), cold: 8 of 8](#full-benchmark-again-after-the-step-loop-changes-094638d-cold-8-of-8) · — · Full benchmark after the step-loop changes (094638d): 8 of 8.
  - [Practice, first real run: the saved catch skill on the live page (78a4d17)](#practice-first-real-run-the-saved-catch-skill-on-the-live-page-78a4d17) · — · Practice, first real run on the live catch page: no better version kept.
  - [Practice at the harder speed (78a4d17): still no better version, and the same program varies a lot](#practice-at-the-harder-speed-78a4d17-still-no-better-version-and-the-same-program-varies-a-lot) · — · Practice at the harder speed: still no better version; the same program varies a lot.
  - [Wikipedia again on the current engine (6baf162): 25 s instead of 127 s](#wikipedia-again-on-the-current-engine-6baf162-25-s-instead-of-127-s) · — · Wikipedia on the current engine (6baf162): 25 s instead of 127 s.
  - [A learned skill reused with a different value, on a real site (6baf162)](#a-learned-skill-reused-with-a-different-value-on-a-real-site-6baf162) · — · A learned macro reused with a different value on Wikipedia: 6.5 s, no model call.
  - [A plain question about a real page (166eae2): answered, slowly](#a-plain-question-about-a-real-page-166eae2-answered-slowly) · — · A plain question about a real page (166eae2): answered, slowly.
  - [Incident: a test run acted on the owner's own browser tab (139de15)](#incident-a-test-run-acted-on-the-owners-own-browser-tab-139de15) · — · Incident: a test run acted on the owner's own browser tab (139de15).
  - [Scrolling web pages (2026-12-17)](#scrolling-web-pages-2026-12-17) · 2026-12-17 · Scrolling web pages: which methods move Chrome's page and which do not.
  - [Final full benchmark of the night (7b53b95), cold: 8 of 8](#final-full-benchmark-of-the-night-7b53b95-cold-8-of-8) · — · Final full benchmark of the night (7b53b95): 8 of 8.
  - [Real run, 2026-12-17 08:41: a game that was not open, played blind on the owner's tab](#real-run-2026-12-17-0841-a-game-that-was-not-open-played-blind-on-the-owners-tab) · 2026-12-17 · Real run 08:41: a game that was not open, played blind on the owner's tab.
  - [Real runs, 2026-12-17 09:24 and 09:30: a reaction test the routines never played](#real-runs-2026-12-17-0924-and-0930-a-reaction-test-the-routines-never-played) · 2026-12-17 · Real runs 09:24 and 09:30: the reaction test the routines never played.
  - [2026-12-17 (later): turn-based games are stepped, not programmed](#2026-12-17-later-turn-based-games-are-stepped-not-programmed) · 2026-12-17 · Turn-based games are stepped, not programmed.
  - [2026-12-17 (later still): stepping is the default; routines are rare](#2026-12-17-later-still-stepping-is-the-default-routines-are-rare) · 2026-12-17 · Stepping is the default; routines are rare.
  - [2026-12-17 (evening): acting sooner, and no model at all where none is needed](#2026-12-17-evening-acting-sooner-and-no-model-at-all-where-none-is-needed) · 2026-12-17 · Acting sooner: streamed lines, a no-model command table, first-action times.
- [The popover interface and the mode switch, rendered offscreen only (2026-12-17)](#the-popover-interface-and-the-mode-switch-rendered-offscreen-only-2026-12-17) · 2026-12-17 · The popover interface and the mode switch, rendered offscreen only.
- [2026-12-17 (night): lessons grounded in the run, scoped to the site, and taken from what you say](#2026-12-17-night-lessons-grounded-in-the-run-scoped-to-the-site-and-taken-from-what-you-say) · 2026-12-17 · Lessons grounded in the run, scoped to the site, taken from what you say.
- [2026-12-17 (night): a cloud advisor for when the local model is stuck, and later-state texts in routines](#2026-12-17-night-a-cloud-advisor-for-when-the-local-model-is-stuck-and-later-state-texts-in-routines) · 2026-12-17 · A cloud advisor for when the local model is stuck; later-state texts in routines.
- [2026-12-17 (late): the panel on screen, a plain live log, a Settings window, keys in the Keychain](#2026-12-17-late-the-panel-on-screen-a-plain-live-log-a-settings-window-keys-in-the-keychain) · 2026-12-17 · The panel on screen, a plain live log, a Settings window, keys in the Keychain.
- [2026-12-17 (night, later): long tasks that get better with time](#2026-12-17-night-later-long-tasks-that-get-better-with-time) · 2026-12-17 · Long tasks that get better with time: notebook, strategy pages, tracked numbers, checkpoints.
- [2026-12-17 (night): Return after typing into the address bar, and polite requests taken for questions](#2026-12-17-night-return-after-typing-into-the-address-bar-and-polite-requests-taken-for-questions) · 2026-12-17 · Return after typing into the address bar; polite requests no longer taken for questions.
- [2026-12-17 (night): words while you speak, and log lines you can read](#2026-12-17-night-words-while-you-speak-and-log-lines-you-can-read) · 2026-12-17 · Words while you speak, and log lines you can read.
- [2026-12-17 (night): cloud models in any role, and a model list Settings can edit](#2026-12-17-night-cloud-models-in-any-role-and-a-model-list-settings-can-edit) · 2026-12-17 · Cloud models in any role; a model list Settings can edit.
- [2026-12-17 (night): skills are for where they were learned; routines only where needed; HTTPS trusts the Mac](#2026-12-17-night-skills-are-for-where-they-were-learned-routines-only-where-needed-https-trusts-the-mac) · 2026-12-17 · Skills scoped to where they were learned; routines only where needed; HTTPS trusts the Mac.
  - [The model list: edit, delete from disk, pull (2026-12-17, late night)](#the-model-list-edit-delete-from-disk-pull-2026-12-17-late-night) · 2026-12-17 · The model list: edit, delete from disk, pull.
- [2026-12-17 (night): watch how I do it, and the two prompts that word it (text only, real local model)](#2026-12-17-night-watch-how-i-do-it-and-the-two-prompts-that-word-it-text-only-real-local-model) · 2026-12-17 · Watch how I do it: the two prompts that word a demonstration.
- [2026-12-17 (night): what is kept local stays local, whichever role a cloud model fills](#2026-12-17-night-what-is-kept-local-stays-local-whichever-role-a-cloud-model-fills) · 2026-12-17 · What is kept local stays local, whichever role a cloud model fills.
- [2026-12-17 (night, later): one form of data](#2026-12-17-night-later-one-form-of-data) · 2026-12-17 · One form of data: the local/cloud layer removed.
- [2026-12-17 (night, later still): Phase 1, deletions](#2026-12-17-night-later-still-phase-1-deletions) · 2026-12-17 · Phase 1 deletions (practice, watchers, pill UI, scout, removed bench pages).
- [2026-12-17 (night): watching a demonstration, attacked with keyless input (phase 0d)](#2026-12-17-night-watching-a-demonstration-attacked-with-keyless-input-phase-0d) · 2026-12-17 · Watching a demonstration, attacked with keyless input (phase 0d).
- [2026-12-17 (night, later still): Phase 1 follow-up: "wait" is the triage model's call, not the wording's](#2026-12-17-night-later-still-phase-1-follow-up-wait-is-the-triage-models-call-not-the-wordings) · 2026-12-17 · "wait" is the triage model's call, not the wording's.
- [2026-12-17 (night, later still): watching a demonstration, Phase 0 close-out: what counts as dictation](#2026-12-17-night-later-still-watching-a-demonstration-phase-0-close-out-what-counts-as-dictation) · 2026-12-17 · What counts as dictation for the input watcher.
- [2026-12-17 (night, later still): Phase 2 S1, the Reactive model (fast) on the bench reaction page, key lane](#2026-12-17-night-later-still-phase-2-s1-the-reactive-model-fast-on-the-bench-reaction-page-key-lane) · 2026-12-17 · Phase 2 S1: Holo, LFM and gpt-4.1-mini as the Reactive model on the real reaction page (key lane).
- [2026-12-17 (night, later still): S1 review fixes, the local model offline for real, and which replies are dropped](#2026-12-17-night-later-still-s1-review-fixes-the-local-model-offline-for-real-and-which-replies-are-dropped) · 2026-12-17 · S1 review fixes: the local model loads offline for real; which Reactive replies are dropped and why.

## Brains (live mode)

| Brain | Runtime | First action (warm) | Judgment | Verdict |
|---|---|---|---|---|
| Qwen3-Omni 30B-A3B 4-bit (`omni`) | mlx-vlm | 1.2–3 s at 768 px screenshots (2.0 s at 1280, 1.6 s at 1024) | **removed from the menu**. Weak: invented grocery items nobody asked for; ignored "don't navigate", retyped the URL and broke the page; lost tic-tac-toe on Easy without blocking an obvious row | fast but not trustworthy on its own |
| Qwen3-VL 32B Instruct q4_K_M (`qwen3-vl`) | Ollama | 10.5–13 s (24 s on the first pass after load) | not yet measured on a full task | too slow for "snappy" |
| Qwen3-VL 30B-A3B Instruct q4_K_M (`qwen3-vl-fast`) | Ollama | 3.5–4 s per pass (16 s on the first pass after load) | won tic-tac-toe in 3 moves, then did not notice the win and kept clicking the locked board | default brain |
| Qwen3-VL 32B in step mode (screenshot loop, coordinates) | Ollama | ~1.1 s per call with the same cached image; grounding test hit 1 of 4 targets (the 3 misses were near-identical tab titles) | — | coordinate clicking is unreliable; use element ids |
| gemma3 12B (step mode) | Ollama | ~3.7 s per step | nested its JSON wrongly until the prompt showed full examples | dropped |

Speech-to-text (`live/ears.py`, Whisper large-v3-turbo on MLX): 5.2 s of speech -> 0.26 s, word-perfect.

## Eyes

- **Chrome page content was invisible** to Accessibility: only toolbar, tabs and bookmarks were read, so the
  brain clicked the only thing it could see (the address bar). Setting `AXManualAccessibility` does nothing in
  Chrome (Electron only). Setting `AXEnhancedUserInterface` returns error -25208 but Chrome still builds its web
  tree ~1.5 s later. Fix: ask, then wait for an `AXWebArea` (perception.py). Page elements are now listed first.
- `NSWorkspace.frontmostApplication()` never updates in a CLI process without a running run loop, so Wingman kept
  reading Terminal while Calculator was in front, and typed into its own terminal. Fix: pump the run loop for
  10 ms before reading.
- Screen capture: `CGWindowListCreateImage` ~10 ms/frame, `CGDisplayCreateImage` ~19 ms, `screencapture` CLI
  ~107 ms. A background app's window can be captured on its own even when covered.
- mlx-vlm can reuse a cached prefix only when the new suffix is text (`_apc_suffix_is_text_only`), so a true
  "append frames to a persistent session" (Skydive's design) is not available; each pass re-reads one frame.

## Hands

- `AXPress` on Chrome web buttons works with Chrome in the background: no pointer movement, no focus change
  (verified on the tic-tac-toe board while Terminal was frontmost).
- Selecting an option in a web `<select>`: options exist only while the menu is open. Focusing it via
  Accessibility and typing the option name ("Medium") with keystrokes posted to Chrome's pid (Chrome in the
  background) DID work: the value read empty right after, but "Medium" a few seconds later. Not yet wrapped as a
  `select` action.
- Keystrokes posted to a background app's pid reach web content (see the select test above).

## Interaction

- Takeover-pause on any mouse movement aborted passes while the model was thinking; on clicks it fired when the
  user answered Wingman's own Allow dialog. Live mode now does not pause on user input at all (it works on its
  target app through Accessibility); Esc Esc and the stop button stop it.
- Batching several actions per pass let the brain play several tic-tac-toe moves without waiting for the bot.
  A batch now ends after every click, open_app and open_url.
- "Reset" on the risky-word list blocked resetting a game; narrowed to "factory reset" / "reset password".

### The decision point, standalone (`decide.py`, qwen4, 2026-12-17)

One decision per message (act, answer, about_agent, teach, control; act may be timed, ongoing or wait), as table,
then gate, then one call to `qwen4:35b-a3b-q4_K_M` in local Ollama with the research prompt (2,328 chars). Set:
`tests/data/decide_cases.json`, 106 cases; `uv run pytest -m realmodel`, one run, text only, not wired into the loop.

| | Result | Bar |
|---|---|---|
| kinds | 106/106 | 106/106 |
| triage set (kind, timed, wait) | 15/15 | 15/15 |
| long tasks (ongoing) | 24/24 | 23/24 |
| corrections (teach or not) | 16/16 | 16/16 |
| the owner's three sentences | 3/3 | 3/3 |
| calls / latency | 69 of 106; median 0.65 s, max 0.79 s | median ~0.72 s |

37 messages took no call (13 the table, 24 no gate with no task). 69 calls, not the research run's 71: "watch me"
left the mid-sentence teaching words (the recommended gate), so "watch me play and tell me who wins" and "watch me
type ... count my mistakes" are act with no call, as they should be. Long tasks 24/24 beats the research run's
23/24 by model variance, not by design: the miss there ("keep playing solitaire until you win", ongoing) matches the
"goes on" pattern, so the code guard on ongoing does not stop it. `asks_question` no longer reads "Do my taxes in
TurboTax" as a question ("do" counts only before a subject: "do you ...", "do any of these ..."); none of the 106
cases changed with it.

## Task: "In Google Chrome I already have the game opened, play tic tac toe against the bot until you can beat it"

Page: data.bangtech.com/algorithm/tic-tac-toe.htm. Bot = minimax with Easy (random) / Medium (75 % best move) /
Hard (90 %) / Unbeatable (100 %, cannot be beaten, only drawn). Board = 9 HTML buttons whose text is X / O / "".

| Run | Brain | Result |
|---|---|---|
| 1 | omni, before fixes | broke the difficulty menu (blank), played 3 moves in one batch, lost (no block on the bottom row), then looped on a denied Reset |
| 2 | omni, one move per pass, Reset allowed | **won** game 1 (~3 s per move), did not notice, clicked occupied squares, reset, stopped by the loop guard |
| 3 | qwen3-vl-fast | **won** in 3 moves (~3.5–4 s each), did not notice, clicked the locked board until the loop guard stopped it |

| 4 | qwen3-vl-fast + "nothing on screen changed" note | clicked occupied squares 38 times; the note was WRONG (a whole-screen 64x40 thumbnail missed one X appearing), so its correct moves were reported as no-ops; game was a draw and it never reset |
| 5 | qwen3-vl-fast, no-op detection from Accessibility state | resets and replays correctly; **won** game 1 ("Player (X) has won!" in its element list) but ignored it 3 passes, lost game 2 playing squares in reading order |
| 6 | qwen3-vl-fast + mandatory {"check", "complete"} line | ignored the check line entirely; played 5 games taking squares in reading order (no strategy), never won; passes slowed to 7–16 s because Chrome was in the background and the window-only capture is a fresh, larger image each pass |

| 7 | qwen3-vl (32B) | follows the check line and describes the state correctly ("AI (O) has won", resets at the right time), but plays weakly: lost 3 games, won 0 in 14 passes; ~26 s per pass with Chrome in the background (6–8 s on a few passes) |

Verdict so far: the plumbing works (reads the board, presses squares through Accessibility with Chrome in the
background, resets, detects no-ops), but Qwen3-VL 30B-A3B does not reason about the game state or act on a
visible "won" message. Qwen3-VL 32B understands the state and follows the protocol but still plays badly and is
far too slow. Neither local brain is good enough for this task; next lever is a frontier model.

## Routines: can a local model write the program? (simulated tasks, no desktop)

`uv run python scripts/probe_coder.py MODEL --seeds 1 2 -v`. The model gets the request and the screen as text,
writes `def run(w)`, and the simulation (not the program's own claim) decides whether it solved the task.

| Run | Coder | Task | Result |
|---|---|---|---|
| 1 | qwen3-vl (32B) | tic-tac-toe, random opponent | 0 of 3 attempts; ~2 min and ~175 lines per program; read the marks from `value` while they were in `label` |
| 2 | qwen3-vl-fast (30B-A3B) | tic-tac-toe, random opponent | 0 of 3 attempts; 4–12 s per program; filtered `label == "empty"` (the screen text printed "(empty)") and tested for messages that were never on screen ("You win") |
| 3 | qwen3-vl-fast, after the fixes below | tic-tac-toe random, seeds 1–2 | **solved 2 of 2 on the first attempt**, ~3 s per program, 30 lines |
| 4 | qwen3-vl-fast, after the fixes | paginated list (click Next until a row appears, open it), seeds 1–2 | **solved 2 of 2 on the first attempt**, 2–3 s per program, 13 lines |

What changed between runs 2 and 3: one text field per element (`el.text`, `w.find(text=...)`), a screen
description that prints an empty element literally as `text=""`, prompt rules against guessing the wording of
messages, and a grounding check that tells a repair which texts the program looked for that never appeared.
Verdict: the failures in runs 1–2 were caused by an ambiguous screen description, not by the model's ability to
write the loop. Not yet tested: a stronger opponent (the program has to play well, not just legally), and the
real page on the real desktop.

<a id="background-input-lane"></a>

## Background input lane (macOS 27.2, 2026-12-16/17)

Goal: act on an app without taking the user's cursor or keyboard focus. Targets: a local test page
(`scripts/probe_page.html`) in a separate Chrome process (own `--user-data-dir`, `--force-renderer-accessibility`),
a new TextEdit document, Calculator; another app (Terminal) frontmost throughout. Every row checked the cursor
position and the frontmost app before and after. Rerun: `uv run python scripts/probe_input.py [--foreground]`.
Latencies are medians of 20 unless noted; "page" latency = the page's event timestamp minus the call time.

| Capability | Background works? | Cursor moved? | Focus changed? | Median latency | Notes |
|---|---|---|---|---|---|
| Mouse click posted to pid (`CGEventPostToPid`) | **no** | no | no | - | Chrome canvas and DOM, Calculator, TextEdit; also with the target frontmost, with the window-under-pointer fields (91/92) set, with an `NSEvent` carrying the window number, and with every event-source state. Nothing arrives |
| Scroll wheel posted to pid | **no** | no | no | - | Chrome and TextEdit |
| AXPress on a web `<button>` / `<div onclick>` | yes | no | no | 3.6 / 3.4 ms (page) | Chrome fires mousedown/mouseup/click at offset (0,0) of the element, not at a point. A `<canvas>` offers no AXPress (only AXShowMenu, AXScrollToVisible) |
| AXPress on a native button (Calculator) | yes | no | no | 10 ms (AX read-back) | |
| Click at a point on a canvas | **no** | - | - | - | only the foreground lane (HID click): 489 ms including activation and restore; page got the exact offset |
| Right click as AXShowMenu | yes | no | no | - | page gets `contextmenu` at the element |
| Double click, drag | no background form found | | | | |
| Type into an empty field with AXValue | yes | no | no | 18 ms (page `input`) Chrome; 16 ms TextEdit | fires `input`; a reproduction of React's value tracker fired onChange 20/20 |
| Insert at the caret with AXSelectedText | native yes, Chrome **no** | no | no | 14 ms TextEdit | Chrome returns success and ignores it |
| Keys to pid, one character per event | yes | no | no | 13 ms per key (page); 23 chars in 115 ms | needs the element focused (AXFocused) AND its window main (below) |
| Multi-character unicode key event | TextEdit yes, Chrome **no** | | | | Chrome inserts nothing ("Hello" in one event gave ""); the old 16-char chunks in executor.type_text broke typing into Chrome |
| Keys follow AXMain, not AXFocused | yes | no | no | - | with two windows, keys went to the main window even after AXFocused on a field in the other; after AXMain (and AXRaise within the app when AXMain alone was ignored) they went to the target. No activation |
| cmd shortcuts posted to pid | **no** | | | | keydown reaches page JS (metaKey set), but menu key equivalents do not run: cmd+a selected nothing (Chrome, TextEdit), cmd+r did not reload |
| Shortcut as its menu item via AX | partly | no | no | - | File > New (cmd+n) worked in background TextEdit; Edit > Select All is `AXEnabled=false` while the app is inactive |
| Held key (key down, 500 ms, key up) to pid | yes | no | no | - | page saw holds of 511-518 ms, no auto-repeat. Same through the HID tap with Chrome frontmost (516 ms, no repeat): synthetic keys never auto-repeat |
| Two keys held at once | yes | | | | w 611 ms + a 401 ms both seen |
| Scroll: native scroll bar arrows (AXPress) / AXValue / page buttons | yes | no | no | 44 ms | scroll bar itself has no actions; its AXIncrementArrow/AXDecrementArrow/AXIncrementPage children do; AXValue (0-1) is settable |
| Scroll web content: focus the scroller, arrow/PageDown keys to pid | partly | no | no | - | works while the window is visible; in a FULLY covered Chrome window the scroll is applied only when it becomes visible again. A div with a focusable child is not itself focusable, so arrows then scroll the page instead |
| AXScrollToVisible on a web element | yes | no | no | - | brought an element inside a scrolled div into view (covered window) |
| Web `<select>`: focus + type the option name | yes | no | no | 55-60 ms (page `change`) | AXValue on it returns success and does nothing; options are not in the AX tree while closed. Type-ahead spans ~1 s, so a second pick typed sooner is read as one long name: the driver waits 1.1 s |
| Native pop-up button: AXPress, then AXPress the menu item | yes | no | no | 224 ms | the menu really opens on screen (above your windows, at the button) for ~0.3 s. Pressing the button again during the closing fade left a menu stuck open on screen until Esc was posted to the app |
| Range input / slider AXIncrement | yes | no | no | - | AXValue on a range input returns success and does nothing |
| AXRaise on a window | yes, no activation | no | no | - | raises it above other inactive apps' windows, still below the active app's |
| Un-minimize via AXMinimized=false | yes, no activation | | no | | |
| Capture a covered window (`CGWindowListCreateImage` by window id) + numpy pixel | yes | no | no | 20-21 ms at 2x (1520x1040 px); 16.5 ms 1x; 14-15 ms for a 60x60 pt region | ~45 Hz from one thread |
| Captured pixels fresh while covered | native yes (Calculator: 24-27 ms after the change); Chrome fully covered **no** | | | | Chrome stops painting a fully covered window: the capture shows the last frame from before (JS still runs). A partly visible window, or one on another display, was fresh 21-47 ms after a repaint |
| Capture a minimized window | **no** | | | | None both ways; keys posted to a minimized Chrome window are dropped too; AX reads still work |
| Accessibility read of the test page (`MacObserver.observe(vision=False, pid=)`) | yes | no | no | 27 ms | 39 elements |

Other findings:

- Chrome built no web Accessibility tree for a page that loaded or reloaded while its window was fully covered,
  even with `AXEnhancedUserInterface` set (waited 8 s); it appeared 0.26 s after the window became visible. A
  tree built while visible survived later covering. With `--force-renderer-accessibility` the first load was fine.
- `AXUIElementCopyElementAtPosition` on an app element sometimes returned the app's menu bar for a point inside its
  (covered, second-display) window. The executor now checks the hit and otherwise descends the app's windows.
- Pixel values are in the display's colour space: sRGB red read back as (234, 51, 35) on the built-in display and
  (255, 18, 18) on the external one.
- Opening a TextEdit document named through AppleScript (`make new document with properties {name: ...}`) made it
  read-only ("You don't own the file"); the probe uses unnamed documents.

Verdict: the background lane covers buttons, links, text entry, key presses (including held keys for games),
native scrolling, menus, pop-ups, sliders and window pixels, without moving the cursor or changing focus. What
needs the foreground lane on one desktop: a click or right-click at a precise point inside one element (canvas,
map, game board), double-click, drag, scroll-wheel semantics, and shortcuts that only exist as menu key
equivalents of items disabled while the app is inactive (cmd+a measured; cmd+c/v likely the same, not measured). Chrome windows should not be
fully covered while the agent works in them: rendering, scrolling and tree building pause.

**Correction to runs 3–4 above (same night):** the probe counted a run as solved whenever the simulated game
was won, even if the program never noticed and was only stopped by the budget. So "solved on the first attempt"
is not established for tic-tac-toe; the paginated-list result is less exposed to this but was scored the same
way. The probe is being changed to require both: the program finished by itself and the simulation agrees.

## First real runs on the bench page (tictactoe-random, real Chrome, qwen3-vl-fast in every role)

| Run | What ran | Result |
|---|---|---|
| 1 | `wingman bench tictactoe-random --fresh` | Stepped 8 passes at 3.6–5.8 s each (first click was Chrome's "Restore" bubble, a new Chrome process shows it), lost a game, pressed New game. Escalated to a routine at pass 8 as designed. The page recorded an X win at 51 s, but the routine never noticed: it made 71 invalid clicks on the finished board over 250 s until the 300 s task timeout. Bench score: success (ground truth: 1 win). Agent verdict: timed out. |
| 2 | one routine written and run directly on the page | Written in 3.5 s. It tested for "You win" / "You lose" (invented; the page says "X wins" / "O wins"), lost in 4 moves, then waited in `wait_change()` until the 120 s budget. No repair was triggered, so the grounding facts were never used. |

Verdict: reading the page (0.14 s, squares as `Row R column C: empty|X|O`), pressing squares and the escalation
to a routine all work on the real page. What fails is the end of the game: the model guesses the wording of
result messages, and a routine that waits forever or clicks a finished board was never stopped and repaired.
Next: stall detection for routines that stop making progress (with or without actions), so the repair loop
gets the texts that did appear.

## Qwen4-35B-A3B (`qwen4:35b-a3b-q4_K_M`, Ollama 0.40.21, this M3 Max)

- Speed, text only, warm: 79–86 tokens/s (45-token prompt read in 0.22 s). Thinking off and "low" were the same on
  a trivial prompt.
- With thinking left at the model's default, the routine reply held no program (the 2,500-token limit was
  spent before any code). With `think: "low"` and a 4,000-token limit it works.
- Coder, real bench page (tictactoe-random), first attempt, no repair: wrote a 65-line program in 48 s that parses
  the squares from their names, wins or blocks when it can, prefers the centre and corners, detects the end of a
  game from the board itself (not from a guessed message), starts a new game after a loss or a full board, and
  gives up with a reason if the page stops responding. Run: **won the first game in 2.2 s with 3 clicks, 0 invalid
  clicks**; the page's own report confirmed the win.
- Same task with qwen3-vl-fast as coder: 3.5 s to write, guessed "You win", lost and hung (above).

Verdict: Qwen4 with thinking "low" is the coder. Built-in profiles `qwen4` (thinking off) and `qwen4-think`
(low) added. Not yet measured: Qwen4 as the step-by-step reactive brain with screenshots, and the harder tasks.

### Reaction speed: Qwen4-written routines on the real bench pages (first attempt, no repair)

| Task | Time to write | Run | Result (from the page's own reports) |
|---|---|---|---|
| reaction (click when "Wait" becomes "GO", 10 trials) | 27 s | 28.8 s, 11 actions | 10 of 10, **0 false starts, median 76 ms**, p90 82 ms, best 60 ms |
| whack (click the TARGET square before it disappears, window 2000 → 250 ms) | 41 s | 24.6 s, 36 actions | **35 of 35 hits, 0 misses, 0 wrong clicks**, all 7 levels cleared including the 250 ms window, median reaction 117 ms |

Verdict: a routine reacts in about 60–120 ms on real pages with real buttons (read through Accessibility, press
through Accessibility), which a model deciding each step at 3–5 s could never do. These ran through a test script
(one write, one run), not yet through the full engine with stall detection, verification and saving.

### Full engine, real bench pages, Qwen4 in every role (cold)

| Run | Task | Result |
|---|---|---|
| A | form | Clicked "Full name", typed the name, email, "Basic" and the message in four passes (3.4–4.7 s each), never pressed Submit, then claimed the request was complete. The engine accepted the claim, saved a macro skill and three lessons. The page reported 0 submissions ("Not sent yet"). **A false success was accepted and learned from.** |
| B | tictactoe (medium opponent) | Waited, clicked the centre, then the task ended silently after a pass with no action (the opponent's turn), 20 s in. |

Verdict: the routine path is strong (above); the step loop around it is not. Fixes in progress: completion must
be confirmed by the deliberate model from on-screen evidence before a task ends or anything is learned; a pass
with no action waits and looks again instead of ending the task; a request that is a loop or a game goes
straight to a routine instead of 8 slow passes first.

### Where a step's time goes (one reactive pass on the empty bench form, real models)

| Brain | Screenshot | Input tokens | First action line | Total | Same prompt again (cached) |
|---|---|---|---|---|---|
| qwen4 | 768 px | 2476 | 3.56 s | 5.2 s | 0.47 s / 2.1 s |
| qwen4 | 512 px | 2265 | 2.92 s | 6.4 s | 0.26 s / 3.6 s |
| qwen4 | none | 1669 | 2.08 s | 3.8 s | 0.25 s / 1.9 s |
| qwen3-vl-fast | 768 px | 3144 | 12.4 s (first use after load) | 13.7 s | 0.27 s / 1.6 s |
| qwen3-vl-fast | none | 1555 | 1.34 s | 2.8 s | 0.23 s / 1.5 s |

- Almost all of a pass is reading the prompt (the image and any text not already cached), then 1.7–3.4 s writing
  130–270 output tokens at about 80 tokens/s. With the prompt cached the first line arrives in about 0.25 s.
- **Both models described the untouched, empty form as filled in or submitted.** The element list printed a
  field's value only when it was non-empty, so an empty field looked the same as one whose content was not shown.
  This is the likely cause of the false "done" in run A above.

Next: print every element's state literally (empty value, checked or unchecked, current choice), order the prompt
so the unchanging part is cached, and skip the screenshot when the element list is rich.

### Full engine after persistence + lanes wiring (161f411), real pages, Qwen4 in every role, cold, routine after 2 passes

| Task | Result (page's own reports) | Whole task | Notes |
|---|---|---|---|
| reaction | **success**: 10 of 10, 0 false starts, median 74 ms | 80 s | 17 s first pass (model load), then a routine was written and ran in 21 s. p90 is 3.4 s because one trial was clicked by the slow step loop before the routine existed. Skill saved. |
| tictactoe (medium opponent) | **success**: won the first game, 4 moves, 0 invalid clicks | 213 s | Triage is not built yet but the first pass went straight to a routine. First program had a syntax error ("'(' was never closed", probably a cut-off reply), two repairs, then a 3.2 s winning run. Almost all the time was writing. Skill saved. |
| whack | **failed the score**: 13 hits, 22 misses | 58 s | The step loop pressed Start, so the game ran for ~40 s while the routine was being written: 19 targets were missed before it started. Once running it hit 13 of the last 16 (median 177 ms). |

Verdict: end to end through the engine, with a local model only, two of three tasks pass and all three produce a
saved skill. The remaining loss is ordering: a real-time task must not be started by the step loop before its
routine exists. Triage (routine first for loops and games) addresses that; writing time (40–150 s) is now the
largest cost of a first run.

### Learning measured: same request twice, skills kept between runs (real pages, Qwen4, 161f411)

`WINGMAN_HOME=<empty dir> wingman bench reaction tictactoe --repeats 2`. Run 1 has nothing saved; run 2 finds the
skill run 1 saved and starts it with no model call ("⚡ I know this one").

| Task | Run 1 (learns) | Run 2 (uses the saved skill) |
|---|---|---|
| reaction | success, 84.7 s whole task; median 124 ms | success, **29.0 s** whole task; median 90 ms, 0 false starts |
| tictactoe (medium) | success, 71.4 s; routine written at the first attempt, won in 1.5 s | success, **48.0 s**; won at 15.2 s after two draws |

All four scored as success by the pages' own reports. Two defects showed up:
- In tictactoe run 2 the saved routine won at 15 s but did not notice, clicked the finished board 7 times and
  gave up at 37.6 s ("our clicks stopped registering"). The brain then confirmed "X wins". A saved routine that
  fails is only counted as a failure today; it should be repaired and saved as a new version.
- In tictactoe run 1 the step loop's first action was a click at coordinates (38, 129), which is the "Apps"
  button on Chrome's bookmarks bar, not the page. The element list includes the browser's own toolbar and the
  user's bookmarks; the brain should be kept on the page.

Screen capture during this run: 939 of 940 frames captured, none slower than 1 s (the two earlier startup
failures did not recur).

### Catch loop on a canvas, frontmost and partly covered (2026-12-17)

`scripts/probe_game_loop.py --seconds 10 --where frontmost,partly`: a 480x360 canvas (`scripts/probe_game.html`)
with a green square moving on a timetable and a blue paddle moved by held arrow keys, played for 10 s per run
through the real World -> ActionRunner -> MacExecutor path. Each iteration captures the canvas region, finds both
colours, and calls w.key_down / w.key_up on direction changes. Two capture variants were run: "world" (w.pixels +
PixelGrid.box) and "numpy" (pixels.WindowPixels + numpy masks). One display attached. "Partly covered" = our own
TextEdit window in front, over the left part of the canvas, with the Chrome window raised just below it. The
first partly-covered pass is discarded: the window was still fully covered during the world run (stale_risk True,
no keys seen). The rerun is shown.

| Condition | Variant | Loop rate | CPU (this process) | Key call -> page keydown (median, n) | Captured frame age | Empty captures |
|---|---|---|---|---|---|---|
| frontmost | world | 36.5 Hz | 24 % | 27.3 ms (25) | -5 ms | 0 / 366 |
| frontmost | numpy | 35.3 Hz | 22 % | 28.2 ms (25) | -5 ms | 0 / 354 |
| partly covered | world | 35.7 Hz | 24 % | 25.6 ms (27) | -11 ms | 0 / 358 |
| partly covered | numpy | 36.6 Hz | 22 % | 26.9 ms (26) | -13 ms | 0 / 367 |

Frame age is the capture start time minus the time at which the captured square position was drawn. It is
negative because the capture itself takes ~15-20 ms and returns a frame drawn during the call. So the picture is
the newest rendered frame, within about one display frame (16.7 ms), in both conditions. Earlier with the same
loop, the fully covered window gave frames hundreds of ms old (stale_risk True). Key latency here is through the
World path; the executor alone measured 0.5 ms (see above). About 5 direction changes per second at 36 Hz; with
almost no key calls the loop ran at 42-43 Hz.

Verdict: a canvas catch game is feasible for a routine at 30 Hz when the Chrome window is frontmost or only partly
covered. Captures are fresh and none came back empty. It is not feasible when the window is fully covered.

### Coder comparison with the corrected scoring (simulated tasks, 2 seeds each, up to 3 attempts)

A run counts as solved only if the program finished by itself (`w.done`) and the simulation agrees.
Temperature is 0, so both seeds of a task get the same first program; the seed only changes the opponent.

| Coder | pagination | tictactoe-random | tictactoe-medium | whack | Solved | Seconds per attempt |
|---|---|---|---|---|---|---|
| qwen4-think (thinking "low") | 2/2, 1 attempt | 2/2, 2 attempts | 0/2, stalled; last reply held no program | 2/2, 3 and 2 attempts | **6 of 8** | 3–5 (easy), 26–76 (games) |
| qwen4 (thinking off) | 2/2, 1 attempt | 0/2, stalled; returned the same program on every repair | 0/2, IndexError; same program again | 2/2, 2 attempts | 4 of 8 | 6–32 |
| qwen3-vl-fast | 2/2, 1 attempt | 2/2, 3 attempts | 0/2, gave up ("no empty cells but no win message either") | 2/2, 3 attempts | **6 of 8** | 2–22 |

- Thinking buys quality for Qwen4 (6 of 8 vs 4 of 8) at 4 times the writing time: on the tictactoe-medium prompt
  the first reply took 66 s and 3,795 output tokens with thinking "low" (about 3,000 of them thinking, 205 short
  of the 4,000 limit) against 14 s and 538 tokens with thinking off. It was not cut off there
  (`done_reason: stop`); whether the longer repair prompts are cut off is not confirmed.
- With temperature 0 a model that returns the same program once returns it again: the "same program" rule
  counts the attempt but cannot change the outcome.
- No coder solved the medium opponent in simulation, while qwen4-think beat the medium opponent on the real page
  in two separate runs tonight. The simulated opponent answers after 0.3 s of simulated time; whether the
  difference is the simulation's timing, the wording of the request or luck is not established.
- The earlier claim that qwen3-vl-fast solved 4 of 4 was scored wrongly (see the correction above). Scored
  properly it solves the same tasks, but needs 3 attempts for the games.

### Full engine on the fixed step loop (2da45f7), real pages, Qwen4 defaults, cold, all five tasks

`wingman bench form reaction whack tictactoe catch --fresh --keep DIR` with `qwen4-think` max_tokens 8000.
Screen capture: 3064 of 3064 frames. Scores are the pages' own reports.

| Task | Result | Whole task | What happened |
|---|---|---|---|
| form | **pass**: 5 of 5 fields | 119 s | Triage: steps. Filled and submitted, but the message was typed twice. The verifier rejected the claim from the screen ("the message was typed twice"); the agent reloaded the page, refilled, submitted; verified against "Thanks, your message was sent." |
| reaction | **pass**: 10 of 10, 0 false starts, median 58 ms, p90 87 ms | 72 s | Triage: routine, so no slow step clicked a trial first (p90 was 3.4 s before). |
| whack | **pass**: last game 35 hits, 0 misses | 150 s | First routine: about 5 hits, 30 misses. Repaired; second game perfect. The page's totals (40 hits, 30 misses) add both games. |
| tictactoe (medium) | **fail**: 0 wins, 1 loss | 305 s (timeout) | The coder wrote a correct full minimax. All three attempts were killed after about 1 s as "stalled: the routine looped without using the screen": the guard against CPU loops counts executed lines, and a full game-tree search from an empty board exceeds it. The advice step then got a wrong diagnosis (as a JSON blob), and stepping lost a game and ran out of time. |
| catch (canvas) | **fail**: caught 4 of 29, 0 key presses | 125 s (timeout) | The first routine (41 s to write) was a plausible 30 Hz pixel loop: found the canvas element, read pixels, thresholded red and green, held arrow keys. But its loop condition tested for a status text "Ready" that is not on the page, so it left the loop at once and reported success. The verifier rejected it (score 0, 29 s left). The repair was still being written at the 120 s limit, while the 30 s game ran out untouched. |

Causes found in the kept logs:
- **Tic-tac-toe is a regression caused by a guard, not by the model.** The same task passed twice earlier tonight
  with heuristic programs. A correct but compute-heavy program must be allowed to run.
- **The form's double typing:** the brain's reply is written against one reading of the screen. In one reply it
  typed the message, then wrote a check line still describing the old screen ("the message field is empty") and
  typed it again; typing appends, so the field held the text twice.
- **"Ready" should have been caught before the run:** a `w.find(text=...)` filter for a text that is not on screen
  is supposed to send the program back without running it. It ran. Not yet explained.
- The macro saved from the form run has 14 steps: it recorded the mistake, the reload and the redo.
- The first three form passes took 19–25 s to the first action, later ones 1.5–2.5 s. Another job (the
  connectors agent's cache measurements, which load a second model) was probably using the GPU at the same time;
  that is my scheduling, not established as a product problem. The whole-task times of this run are therefore
  not clean numbers.

Verdict: 3 of 5 pass, and the two fixes this run was meant to check (false "done" on the form, whack started
before its routine existed) are confirmed on the real pages. Next: replace the line-count guard with a time
budget that has no overhead, make typing into a field replace its content, end a batch when the brain
re-evaluates, find why the "Ready" filter was not caught, learn macros only from clean runs, and give the catch
task enough time for a second attempt.

**Correction to the catch result above:** the routine did not guess "Ready". Before Start was pressed the page's
status line read "Ready: 30 s, medium. Press Start." (confirmed in the page source of that commit), so the text
was on screen when the program was written and the pre-run check was right to let it through. The program's
mistake was logic: it treated the idle text as "the game is running", so once Start was pressed the text was gone
and the loop ended at once. The page's idle text now reads "Press Start to begin: ...", and the repair path (the
verifier rejected the false success) is what is meant to handle this kind of mistake; it ran out of time at 120 s.

### Typing replaces a field's content (2026-12-17)

Why: a brain typed the same message twice in one reply, and typing appended, so the field held it twice. A `type`
with a target element now sets the field's content (`Driver.set_text`, `MacExecutor.set_text`). Append is
explicit (`append=True`). Each attempt is read back, and `Outcome.verified` records the result.

Building blocks, tried first on prefilled fields: own Chrome process, test window fully covered; TextEdit in the
background.
- AXValue on a prefilled field replaces it. Web input, textarea and React-style input: the page had the new value
  5-6 ms later, and the React-style onChange fired. TextEdit text view and font-size combo box: 3-4 ms.
- AX read-back of a covered Chrome window is unreliable. The web input read back in 13 ms, but the textarea and
  the React-style input still read the old value after 2 s while the page had the new one. So a web mismatch
  counts as "unknown" (`verified=None`), not as a failure.
- AXSelectedTextRange over the whole value selects it, but needs the exact length. A range of (0, 1e6) is rejected
  by the text view (-25201) and ignored by Chrome. In a covered Chrome window the length known to Accessibility
  can be stale.
- cmd+up then cmd+shift+down posted to the pid select everything, whatever the length. These are text key
  bindings, not menu key equivalents. They worked in the web input, textarea, React-style input and the TextEdit
  text view, with the app in the background.
- AXFocused on the TextEdit combo box returns success but does not focus it. Keys would go elsewhere, so focus is
  now checked by read-back for native fields.

Order used for a replace: AXValue, then focus + select-all key bindings + typed text (background), then focus +
cmd+a + typed text through the HID tap (foreground). Each is idempotent, so a native read-back mismatch moves on
to the next method. The foreground method is skipped when the field cannot be focused, rather than typing into
whatever has focus. A final newline is a Return pressed after the content is set. Secure fields, append mode,
and multi-line text for a one-line field keep the keystroke path.

Measurement: each field prefilled with other text, then a replace-type of the same text twice in a row, 3 rounds,
through `MacExecutor.execute`. "AXValue avoided" forces the fallback, as when an app ignores AXValue. Value is
checked on the page for web fields and through AX for native ones. Latency is the median per call, including the
up-to-0.3 s read-back.

| Field | Value = text exactly once? | Method | Lane | Median latency | verified |
|---|---|---|---|---|---|
| web `<input>` | yes | ax_value | background | 29 ms | True |
| web `<input>`, AXValue avoided | yes | select_all_keys | background | 480 ms | True / None |
| web `<textarea>` | yes | ax_value | background | 44 ms | True / None |
| web `<textarea>`, AXValue avoided | yes | select_all_keys | background | 327 ms | True / None |
| web React-style input | yes | ax_value | background | 43 ms | True / None |
| web React-style input, AXValue avoided | yes | select_all_keys | background | 334 ms | True / None |
| TextEdit text view | yes | ax_value | background | 17 ms | True |
| TextEdit text view, AXValue avoided | yes | select_all_keys | background | 184 ms | True |
| TextEdit font-size combo box | yes | ax_value | background | 15 ms | True |
| TextEdit font-size combo box, AXValue avoided | **no** (refused, field untouched) | - | - | 82 ms | - |

Not possible in the background: replacing the text of a native combo box that ignores AXValue. It cannot be
focused through Accessibility, so neither the key bindings nor the foreground cmd+a can be aimed at it, and
set_text fails rather than typing elsewhere. Every other field replaced correctly in the background lane, with
no foreground use.

### After the watchdog replaced line tracing (1f2b885): simulated tic-tac-toe, qwen4-think, 2 seeds

| Task | Before (line-count guard) | After (time budget, no tracing) |
|---|---|---|
| tictactoe-medium | 0 of 2, three attempts each, ended "stalled" | **2 of 2, first attempt** (65–71 s to write, 54 lines) |
| tictactoe-random | 2 of 2, two attempts each | **2 of 2, first attempt** (41–42 s to write, 47 lines) |

Verdict: the guard, not the model, was failing these. It also explains the earlier puzzle that no coder solved
the medium opponent in simulation while qwen4-think beat it on the real page: programs that searched the game
tree were being killed. The real-page rerun of tic-tac-toe is still to do.

### Rerun of the two failed tasks after the fixes (a7224ec), real pages, Qwen4 defaults, cold

| Task | Result | Whole task | What happened |
|---|---|---|---|
| tictactoe (medium) | **pass**: won the first game, 4 moves, 0 invalid clicks | 62 s | Triage: routine. One program, first attempt, 4.5 s run; the verifier confirmed "X wins" from the board and the status text. Saved as `play_tictactoe_until_win`. The regression from the line-count guard is gone. |
| catch (canvas, 30 s game) | **fail** by the 50 % bar: caught 10, missed 19 (first game: 4 caught with the paddle idle) | 250 s | Attempt 1 ended at once (verifier: "score 0, 30 s remain"); attempt 2 gave up ("no Start button": it had become "Play again"); attempt 3 played a whole game from pixels with held arrow keys (14 key presses) and the verifier confirmed "Time up: caught 10, missed 19". Saved as `catch_falling_blocks_with_paddle`. |

- **First time a model-written program played a real-time canvas game from pixels here**: reading the canvas, finding
  red and green, holding keys. It more than doubled the idle score but is far from good.
- Why it is weak, from its code: every loop round reads the Accessibility tree twice (`w.find` for the end text
  and for the canvas element), then scans the pixel grid four times in Python (`find_color` twice for red, twice
  for green). 30 actions and 14 key presses in 30 s suggest a few rounds per second, against the 36 per second
  measured for a lean loop. Its control is also crude (aim at the lowest red, 12 px dead band).
- It clicked the canvas once with the real cursor (`hid_click`) to focus it, which was unnecessary: keys sent to
  the app reach the page.
- Not clean: during this run another agent's checks launched Calculator and TextEdit and brought them to the front
  (my scheduling), which may have covered the Chrome window for part of the game. Two screen captures took 30 s
  each, at the time a second process (my doctor run and capture test) was trying to capture.
- The verifier accepted the run because the request ("catch as many as you can until time is up") has no
  threshold; the benchmark's 50 % bar is the harness's.

Verdict: tic-tac-toe is fixed. Catch shows the whole chain works (triage, write, reject a false success, repair,
play, verify, save) but the program is slow per round. Next: make pixel searches fast inside Wingman, tell
authors to keep a real-time loop light, and let a saved routine be improved by practice against its own score.

## Which model for the reactive role (measured after restarting Ollama's server; quiet GPU)

| Prompt, nothing reusable | qwen4 (thinking off) | qwen3-vl 30B-A3B |
|---|---|---|
| ~630 tokens | 0.75 s | 0.49 s |
| ~1,240 tokens | 1.32 s | 0.93 s |
| ~2,460 tokens | 2.60 s | 1.96 s |
| ~4,880 tokens | 5.22 s | 4.74 s |
| Read rate | ~950 tokens/s | ~1,300 tokens/s |
| Output, 60 tokens | 54 tokens/s | 112 tokens/s |

- qwen3-vl reuses a shared prefix by itself (2,000 shared + 300 new tokens: 0.41 s; with a new 768 px image
  2.53 s against 4.65 s uncached). qwen4 needs the separate read of the stable part (stable=) to do the same
  when a screenshot is attached.
- **The two cannot stay loaded together on this machine.** Loaded sizes: qwen4 20.7 GiB, qwen3-vl 19.0 GiB.
  Ollama's scheduler checks free system RAM, not GPU memory, and evicts one to load the other, at any context
  size tried. Each switch costs a 5–10 s reload. OLLAMA_MAX_LOADED_MODELS is not the limit.
- Verdict: qwen4 in every role. qwen3-vl would start a step about 0.15 s sooner and writes twice as fast, but a
  single reload for the checker or coder costs more than 30 steps of that advantage, and its judgment was the
  weak point all night. It would only make sense filling every role.

Housekeeping that follows from this: `qwen3-vl:32b-instruct-q4_K_M` (20 GB; 2 minutes per program, 0 of 3 on
the first coder test, lost every game as the step brain) is removed from Ollama and its built-in profile is
gone. `qwen3-vl:30b-a3b-instruct-q4_K_M` stays installed as a fallback profile (`qwen3-vl-fast`).

## Screen capture from more than one process (macOS 27.2, 2026-12-17)

Symptom: Wingman processes sometimes failed at startup with "no screen frames", although Screen Recording was
granted, whenever another Wingman process was capturing. Method: small capture processes of our own
(scratchpad `worker.py`: one capture per period, each on a helper thread with a timeout so a hang is measured, not
suffered), started with staggered delays. B is the process that starts capturing later; A captured first. Main
display = `CGWindowListCreateImage` of the display bounds; window = one window by id; SCK = ScreenCaptureKit.

| A (captures first) | B (joins later) | B's first capture | A while B tries | After A exits |
|---|---|---|---|---|
| (none) | Python, display | 30-40 ms | - | - |
| Python, display 4 fps | Python, display | **hangs** (12 s timeout) | the capture in flight when B starts hangs too; later A captures work, except those overlapping B's retries | B's next attempt works at once (27 ms); B's already-hung call never returns |
| Python, display 1 fps / 30 fps | Python, display | hangs | same | |
| Python, window 4 fps | Python, display | hangs | same | |
| Python, window | Python, window | hangs | same | |
| Python, display | Python, `CGDisplayCreateImage` | hangs | same | |
| Python, captured once, then idle but alive | Python, display | **hangs** | - | |
| B started first, captured 3 s after A started | | hangs: the incumbent is whoever captured first, not whoever started first | | |
| `screencapture -x` CLI loop | Python, display | 44 ms, all fine | fine | |
| Python, display | `screencapture -x` CLI | fine (148-275 ms per shot) | fine | |
| compiled C program, display | Python, display | fine | fine | |
| Python, display | C program | fine | fine | |
| C program | **same C binary, same path** | **hangs** | A's captures stop | |
| C program | copy of that binary at another path (identical bytes and code hash) | fine | fine | |
| C program | rebuilt C binary (other code hash) | fine | fine | |
| Python (venv `python3.12`) | copy of the same interpreter at another path | fine | fine | |
| Python, SCK display 4 fps | Python, SCK display | hangs | same | |
| Python, legacy display | Python, SCK display | hangs | same | |
| Python, SCK display | Python, legacy display | hangs | same | |

Verdict: on macOS 27.2 only one process per executable path can capture the screen. This holds for
CGWindowListCreateImage, CGDisplayCreateImage and ScreenCaptureKit alike. As soon as a second process of the
same program captures, it gets nothing, and the incumbent's captures stall while the newcomer's call is pending.
The block lasts as long as the incumbent lives, even when it is idle, and a hung call never comes back.
Different programs coexist: the screencapture CLI, a C program, even a byte-identical copy of the binary at
another path. Every Wingman process runs the same resolved interpreter
(`~/.local/share/uv/python/cpython-3.12.12-macos-aarch64-none/bin/python3.12`), which is why a bench and a
second Wingman process collide. Not tested: two processes whose Screen Recording permission comes from different
responsible apps, because that would need a new permission grant, which prompts the owner. No permission prompt
appeared in any run. Also noted: the macOS 15+ SDK marks CGWindowListCreateImage obsoleted ("use
ScreenCaptureKit"); it still works through pyobjc.

ScreenCaptureKit (pyobjc-framework-ScreenCaptureKit 13.1, one process, no prompt):
- SCShareableContent: 40 ms, 198 windows.
- SCScreenshotManager display shot (3456x2234 px): median 30 ms, first 121 ms. One window: median 26 ms. Inside a
  4 fps loop the display shots took 99-150 ms.
- SCStream of one window (the canvas game page, frontmost, 60 fps cap, BGRA): 57.6 complete frames/s; buffers 0.5
  ms old at the callback. The square position drawn by the page reached the stream ~5 ms after it was drawn.
  This is the best pixel source for a game loop, but it does not help with several processes.

What was implemented: legacy capture stays (fastest single shots), now behind `pixels.capture`.
- A process-lifetime lock per executable: `~/.wingman/locks/capture-<hash of the interpreter path>.lock`, flock,
  dropped by the kernel when the holder exits. The holder's pid and command line are written into the file.
- A process that finds the lock taken gets CaptureBlocked naming the holder in ~0.2 s, instead of hanging and
  stalling the holder.
- Every capture call runs on a helper thread with a 2 s timeout (CaptureTimeout). While a hung call is still
  stuck, further calls fail at once instead of stacking stuck threads.
- ScreenStream sets `blocked` and `last_error` at once. wait_first_frame returns immediately when blocked, and the
  stream retries every 2 s, since the holder may exit.
- grab_app_window returns None on a capture error, so the session falls back to the full frame.
  WindowPixels.grab raises CaptureError.

Real-machine check with the guard: while a process held the lock, two more Wingman-style processes reported "another
process of this program is capturing the screen (pid N: …)" in 0.19 s and grab_main_display raised CaptureBlocked in
0.00 s. (The check overlapped a benchmark run that had just started; the holder's own frame rate was not measured
cleanly and is to be rechecked on a free desktop.)

### Native apps and the form on the lean step loop (c685920), real apps, Qwen4, cold

First real runs outside the browser, and the first with the smaller prompt and the stable prefix sent separately.

| Task | Result (ground truth read by the harness) | Whole task | What happened |
|---|---|---|---|
| textedit | **pass**: the document's text matches exactly | 9.7 s | Triage: steps. One typing action (both lines), verified from the text area's value. |
| form | **pass**: 5 of 5 fields, 1 submission | 25 s (was 119 s) | Five actions in two passes, verified, and a clean 5-step macro `fill_contact_form(message, email, full_name, plan)` saved. |
| calc (51 × 17) | **fail**: display 44,217 = 51 × 51 × 17 | 125 s (timeout) | Clicked 5, 1, Multiply, 1, then decided "the user typed 1 instead of 17", pressed All Clear and started over, twice. After 8 passes it asked for a routine; that one gave up on its own check (it read the "Last Expression" text as the display), and the repair ran out of time. |

- **Step time in the real loop: 1.0–1.7 s to the first action, 1.2–1.9 s per pass**, at about 750 estimated
  (1,000 reported) input tokens, without a screenshot. Earlier tonight a pass took 3.5–5 s.
- Why calc failed: every click ends the reply, so a number is entered one digit per pass, and at the pass after
  the first digit of 17 the model no longer knew the "1" was its own half-finished entry. It has no plan that
  survives from one pass to the next, and it may not batch clicks even when the buttons it needs stay put.
- One screen capture took 30 s: another agent's capture test overlapped this run for about 15 s (its check for a
  running benchmark was clear just before this one started).

Verdict: ordinary app work is now quick when a task is a handful of actions (10–25 s whole task). Multi-step
entry through single clicks is still fragile. Next: let a reply carry several clicks when their targets stay on
screen, and let the model leave itself a one-line plan for the next pass.

Recheck on a free desktop (no benchmark running), three processes with the guard:

| Process | Result |
|---|---|
| A: ScreenStream 4 fps for 10 s, captured first | first frame 0.21 s; grab_main_display 0.04 s; 40 frames in 10 s (no stall), never blocked |
| B, started 2 s later | refused in 0.17 s: "another process of this program is capturing the screen (pid …: real_guard.py A 10)"; grab_main_display CaptureBlocked in 0.00 s; 0 frames |
| C, started 2 s later, alongside B | same as B, 0.17 s |
| D, started after A exited | first frame 0.23 s, grab_main_display 0.03 s, 9 frames in 2 s |

Verdict: concurrent capture within one program is not possible on macOS 27.2, with the legacy API or with
ScreenCaptureKit. With the guard, the process that captures first keeps full speed, every later process gets an
immediate, explicit error naming the holder, and no capture call can hang a caller (2 s timeout).

### Concurrent capture through a helper process (2026-12-17)

Two fixes to the guard above.

1. The lock is machine-wide. It lives in `~/Library/Caches/wingman/locks/capture-<hash of the interpreter path>.lock`
   (fallback `$TMPDIR/wingman-<uid>/`) and no longer follows WINGMAN_HOME. Benchmarks with their own or temporary
   homes now see it.
2. Later processes capture through a helper instead of being refused.

What counts as "another program" for the one-capturer limit, tested with the venv python as incumbent:

| Newcomer interpreter | Result |
|---|---|
| hardlink to the interpreter (same volume) | hangs, the incumbent stalls (12 s) |
| symlink to the interpreter | hangs, the incumbent stalls |
| copy of the interpreter (50 KB launcher + `lib` symlink so it finds libpython and the stdlib) | captures in 10-33 ms; the incumbent unaffected (28/28 frames, max 53 ms) |

Design: the first process to capture holds the lock and captures directly, with no overhead. A process that finds
the lock held starts a helper (`wingman.capture_helper`) from a private copy of the interpreter at
`~/Library/Caches/wingman/helpers/<pid>/bin/python3.12`. The helper performs CGWindowListCreateImage and returns
BGRA pixels over its stdout pipe.
- A process that captured nothing yet and whose first direct capture hangs also switches to its helper (another
  program of this kind captures without the lock, e.g. an old checkout).
- Every request has a 2 s timeout (5 s for the first, which includes starting the helper). A helper that does
  not answer is killed and restarted on the next request.
- The helper exits when its parent's pipe closes. Its directory is removed at exit, and directories of dead
  parents are swept when a helper starts.
- `WINGMAN_CAPTURE_HELPER=0` restores the immediate refusal.

Measured in one process, median of 20:

| Capture | Direct | Through the helper |
|---|---|---|
| full display (3456x2234 px) | 22.5 ms | 32.5 ms (+10 ms, 30 MB over the pipe) |
| 480x360 pt window region (960x720 px) | 11.1 ms | 12.1 ms (+1 ms) |
| helper start + first full frame | - | 730 ms, once per process |

Three processes together (ScreenStream at 4 fps each, real code):

| Process | Result |
|---|---|
| A, first: direct | first frame 0.24 s, 32 frames in 8 s |
| B, 2 s later: helper | first frame 1.52 s, grab_main_display 0.10 s, 16 frames in 4 s |
| C, 2 s later: helper | first frame 1.11 s, grab_main_display 0.11 s, 16 frames in 4 s |

After the run the helper directory was empty. No permission prompt appeared. System Settings > Privacy & Security
> Screen & System Audio Recording listed no new entry (no "python"; Terminal.app as before), so the copies count
as the terminal that started them, like their parent.

Verdict: several Wingman processes can capture at once. The first one captures at full speed; the others cost
+1 ms per window region, +10 ms per full display, and ~0.7 s once at start.

### `wingman run` on the real catch page with fast pixel search (2a99ee3): failed, and how

Same request as the bench task, through `wingman run` with watchers on and a test home.

- Triage: routine. Three programs: (1) reported success without playing, rejected by the verifier; (2) gave up,
  "no Start button on screen" (the first program had pressed Start, the 30 s game ran out while the repair was
  being written, and the button now read "Play again"); (3) `TypeError: 'El' object is not subscriptable`.
  Attempts exhausted at 3.
- The ladder then asked for advice (which suggested methods that do not exist: `el.click()`,
  `el.type_keys("Left")`) and fell back to stepping: taps of left and right every 2 s for five games, 4–6 caught
  each, the same as an idle paddle.
- It took the real cursor several times: clicks on the canvas "to focus it", and on "Play again"/"Start" through
  `hid_click` although those are buttons (probably after an Accessibility press failed on a disabled button).
- It ended by creating a watcher ("when it finishes, say done") that nobody asked for, and the task ended as a
  success with exit code 0. No skill was saved.
- The routine attempts were not kept anywhere: outside `wingman bench --keep`, no run log is written.

Verdict: three attempts are too few for a real-time routine (the one success earlier also needed all three),
and when they run out the engine should not fall back to stepping on a real-time task, should not accept a
watch nobody asked for as a result, and should not take the cursor for a disabled button.

### Disabled, read-only and covered elements: refuse, never use the real cursor (2026-12-17)

Why: in a real catch-page run, the brain clicked the disabled "Start" button while the game ran, and the click went
through the foreground lane (hid_click) several times. Test page with disabled controls (own Chrome process,
window covered) and a new TextEdit document:

| Element | AXEnabled | AXPress returns | Page handler ran | AXValue settable | Driver before | Driver now |
|---|---|---|---|---|---|---|
| `<button disabled>` | false | 0 (success) | no | - | ax_press, "ok" (silent no-op) | refused "disabled" |
| `<button aria-disabled="true">` | false | 0 | **yes** (aria-disabled is advisory) | - | ax_press | refused "disabled" |
| `<div role=button aria-disabled="true">` | false | 0 | yes | - | ax_press | refused "disabled" |
| `<input disabled>` | false | - | - | false | ax_value, "ok", value unchanged | refused "disabled" |
| `<input readonly>` | true | - | - | false | ax_value, "ok", value unchanged | refused "read-only" |
| `<textarea readonly>` | true | - | - | false | ax_value, "ok", value unchanged | refused "read-only" |
| `<select disabled>` | false | - | - | - | type_select, "ok", value unchanged | refused "disabled" |
| enabled button / input / textarea / select / range | true | 0 | yes | input, textarea, select, range: true | unchanged | unchanged |
| TextEdit "document actions" menu button (greyed) | false | 0 | - | - | - | refused "disabled" |
| TextEdit text view, font-size combo box | none / true | - | - | true | unchanged | unchanged |

A disabled button alone never reached the foreground lane in this test. What did it in the run: the per-app
memory had learned `hid_click` for (Chrome, click) from a canvas click and then put it first for every click in
Chrome. Reproduced with the fake backend: canvas click → hid_click, then a plain button → hid_click. A learned
preference now reorders background methods only.

Rules now, before any method is tried:
- AXEnabled false on a control role means "disabled", refused. Not checked on images, groups and text, so a
  canvas cannot block clicks.
- A text field whose AXValue is not settable means "read-only", refused for replace and append alike.
- An element in a window with an open sheet, outside the sheet, means "dialog", refused. This one is a guard only:
  no sheet could be opened on a background TextEdit to measure it, because Save and Page Setup are disabled
  while the app is inactive.

Refused actions return Outcome(ok=False, refused=...). MacExecutor.execute raises lanes.Refused, whose message is
the sentence for the model:
- `that button is disabled right now; wait until it is enabled, or do something else` ("button" follows the role:
  field, text area, menu, checkbox, link, ...)
- `that field is read-only; its text cannot be changed`
- `a dialog is open over that window; answer or close the dialog first`

Falling through to a real click is still the plan when the element has no press action at all (a canvas, a game
board).

## The coder's sampling settings (simulated catch, raw Ollama calls, 8,000-token limit)

Wingman has been calling every model at temperature 0 with no other sampling setting. The probe on the simulated
catch game showed a first program that stopped early, then three repair replies in a row cut off at the token
limit, about two minutes each, yielding nothing.

| Call | Thinking | Sampling | Seconds | Ended | Output tokens | Thinking (chars) | Program |
|---|---|---|---|---|---|---|---|
| first write | low | temperature 0 (as today) | 59 | stop | 3,805 | 11,172 | 72 lines |
| first write | off | temperature 0 | 102 | **cut off** | 8,000 | 0 | 831 lines of runaway output |
| repair | low | temperature 0 (as today) | 95 | stop | 6,385 | 20,328 | 91 lines |
| repair | low | temperature 1.0, top_p 0.95 (the model card's thinking settings) | 140 | **cut off** | 8,000 | 30,952 | none |
| repair | low | temperature 0.6, top_p 0.95 | 125 | **cut off** | 8,000 | 30,198 | none |
| repair | off | temperature 0.7, top_p 0.8, presence_penalty 1.5 (the card's non-thinking settings) | **16** | stop | 874 | 0 | 89 lines |

- "Low" thinking is not low on a repair: about 20,000 characters of thinking before 3,000 of code, and any
  temperature above 0 pushed it past the limit with no code at all. The retry at temperature 0.7 added
  yesterday for a repeated program would therefore burn two minutes and return nothing when the coder is the
  thinking profile.
- With thinking off, temperature 0 ran away (831 lines), but the model card's non-thinking sampling gave a
  complete program in 16 s.
- Not yet known: whether programs written without thinking are as good. Earlier, thinking off at temperature 0
  solved 4 of 8 simulated runs against 6 of 8 with thinking; that comparison used the setting that runs away.

### Coder without thinking, with the model card's sampling (simulated tasks, 2 seeds, up to 6 attempts)

Profile: qwen4, thinking off, temperature 0.7, top_p 0.8, presence_penalty 1.5, 4,000-token limit. Not
deterministic, so each cell is one sample.

| Task | Thinking off + card sampling | Thinking "low", temperature 0 (earlier runs, after the watchdog) |
|---|---|---|
| pagination | 2 of 2, first attempt, 3–4 s | 2 of 2, first attempt, 3–5 s |
| tictactoe-random | 2 of 2, in 4 and 5 attempts (59 s and 86 s of writing) | 2 of 2, first attempt (41–42 s) |
| tictactoe-medium | 1 of 2 (3 attempts, 44 s; the other gave up after 6) | 2 of 2, first attempt (65–71 s) |
| whack | 1 of 2 (2 attempts, 21 s; the other kept stopping early) | 2 of 2, in 3 and 2 attempts (138 s and 82 s; before the watchdog) |
| catch | **2 of 2** (4 attempts, 65 s; and first attempt, 14 s) | 0 of 1: stopped early, then three repairs cut off at the token limit |
| Solved | 8 of 10 | 8 of 9 |

- An attempt without thinking takes 5–22 s; with thinking 40–140 s.
- Neither wins everywhere. Thinking gets logic-heavy programs right at the first attempt (tic-tac-toe) but its
  repairs are slow and can overflow; without thinking each attempt is cheap and the real-time loop (catch) gets
  solved, but logic takes several tries and two runs never got there.

Verdict: use both. Start with fast attempts without thinking; after a few failures give one attempt to the
thinking profile at temperature 0 with a larger limit; if that one is cut off, go back to fast attempts. Never
raise the temperature of a thinking call.

### Real run on the engine with several actions per reply and the fast coder (fd86bed), cold

`wingman bench calc textedit form catch --fresh --coder qwen4-code` (thinking off, the model card's sampling).
Screen capture: 802 of 802 frames, none slow. Nothing else was using the desktop or the GPU.

| Task | Result (ground truth) | Whole task | What happened |
|---|---|---|---|
| calc (51 × 17) | **pass**: display 867 | 22 s (failed at 125 s before) | One reply: 5, 1, Multiply, 1, 7, Equals. Verified from the display and "Last Expression". |
| textedit | **pass**: exact | 9.0 s | One typing action. Tear-down logged "closed 2 documents, quit TextEdit". |
| form | **pass**: 5 of 5, one submission | 26 s | Same as the last run. |
| catch | **fail**: caught 5 of 29, **0 key presses** | 136 s | Three programs in 14 s each: one sent back before running (it waited for "Game over", which is not on the page), one stalled, the third ran a whole game and was accepted. It never moved the paddle. |

- Why the third catch program pressed no keys: it only acted when it had found both red and green, and it
  never found green. Captures are in the display's colour space (measured earlier for red: (234, 51, 35)
  instead of (255, 0, 0)). Measured since (see "Captures in sRGB" below): the page's pure green read back as
  (117, 251, 76) on the built-in display, outside the tolerance of both greens it tried, (0, 255, 0) and (34, 177, 76). Its loop itself was lean (elements every 20 rounds) and
  ran at 9.7 rounds a second.
- The verifier accepted the run because the game did end and the request sets no score to reach. A program that
  was blind for a whole run was saved as a skill.
- The macro saved from calc is `multiply_calculator()` with no parameters: it replays 5, 1, ×, 1, 7, = whatever
  numbers a later request names.

Verdict: everyday tasks on native apps and the web pass in 9–26 s, including the one that failed before. For
pixel work two things are missing: colours that match what the page says (captures should be converted to
sRGB, and colours should be searchable by name), and a check that a program's searches actually found
something before its run counts.

### Captures in sRGB (2026-12-17)

Why: a model-written catch program never found the page's green, because captures came back in the display's
colour space. Test page: a canvas with nine pure sRGB swatches (own Chrome process, built-in display, Display
P3). Read back through pixels.WindowPixels:

| Page colour (sRGB) | Before (display values) | After (sRGB, default now) |
|---|---|---|
| red (255, 0, 0) | (234, 51, 35) | (255, 0, 0) |
| green (0, 255, 0) | (117, 251, 76) | (3, 255, 0) |
| blue (0, 0, 255) | (0, 0, 245) | (0, 0, 255) |
| yellow (255, 255, 0) | (255, 255, 84) | (255, 255, 0) |
| cyan (0, 255, 255) | (117, 251, 253) | (3, 255, 255) |
| magenta (255, 0, 255) | (234, 51, 247) | (255, 0, 255) |
| white, black, grey 128 | exact | exact |
| worst error | 117 | 3 |

Methods compared on those nine colours, cost on top of capture + bytes (median of 20):

| Method | Worst error | 480x360 pt region (960x720 px) | Full display (3456x2234 px) |
|---|---|---|---|
| Quartz: draw the captured CGImage into an sRGB bitmap context (colour-matched with the display's own profile) | 3 | +2.6 ms | +30 ms |
| numpy: Display P3 → sRGB matrix plus transfer curves (assumes a P3 display) | 4 | +22 ms | +215 ms |

Chosen: Quartz, inside the capture call (direct, and in the capture helper before the pixels cross the pipe). It
uses whatever profile the display has: an external display was measured earlier reading red as (255, 18, 18),
also corrected by this. Measured through the real code:

| Path | Region raw → sRGB | Full display raw → sRGB (PIL RGB image) |
|---|---|---|
| direct | 16.5 → 16.4 ms | 30.6 → 57.3 ms |
| through the capture helper | 15.0 → 20.3 ms | 51.5 → 73.4 ms |

Game loop (scripts/probe_game_loop.py, frontmost, World path, 10 s, alternating runs): raw 28.6 / 28.3 rounds/s,
sRGB 26.6 / 26.1 rounds/s, so the conversion costs ~2 rounds a second. The loop measured 36 rounds/s earlier
today; it is ~28 now with raw captures too, so that drop comes from changes on the World path since then, not
from the colours.

sRGB is the default for pixels.window_image, WindowPixels, grab_main_display and grab_app_window, and so for
ScreenStream frames and the live session's screenshots. `srgb=False` gives the raw display values.
Not converted: perception.capture_main_display (step mode) uses the screencapture command. Its PNG carries the
display's ICC profile, and PIL ignores it, so the step-mode screenshot still reads green as (117, 251, 76).
(Since removed: nothing called that function any more, and the one unused branch that did now takes its
screenshot from grab_main_display, which is sRGB.)

## World overhead in a pixel loop (fake pixel source, so the capture itself costs nothing)

The game-loop probe through the World had dropped from 36 rounds a second to about 28. Cause: the PixelGrid
rewrite for fast searches made an int16 copy of the whole full-resolution region for every exact-colour search.

| Step, per round (median of 300) | Before | After |
|---|---|---|
| w.pixels on a 480x360 pt region at 2x (copy, progress hash, colour tally) | 0.67 ms | 0.61 ms |
| box on one exact colour | 8.07 ms | 0.74 ms (includes splitting the channels once per grid) |
| box on a second exact colour | 8.22 ms | 0.18 ms |
| a key change | 0.003 ms | 0.003 ms |
| **whole round** | **17.0 ms** | **1.41 ms** |

With a colour name instead of an exact colour a round is 2.3 ms. Stall detection, halting and the grounding
counts are unchanged. Not yet remeasured on the real desktop.

### Full benchmark on the two-speed coder, fast first (9ff271a), real pages and apps, cold: 5 of 8

Default settings: reactive qwen4, coder qwen4-code with qwen4-think as the deep coder after three failed fast
attempts. Screen capture: 4,396 of 4,396 frames, none slow. This commit predates the blind-run check and colour
names.

| Task | Result (ground truth) | Whole task | Notes |
|---|---|---|---|
| reaction | **pass**: 10 of 10, 0 false starts, median 109 ms | 53 s | |
| whack | **pass**: 32 hits, 3 misses | 60 s | one program (150 s and two programs with the thinking coder) |
| form | **pass**: 5 of 5 | 25 s | |
| calc | **pass**: 867 | 44 s | |
| textedit | **pass**: exact | 14 s | tear-down: closed 2 documents, quit TextEdit |
| tictactoe (medium) | **fail**: 22 games, 0 wins, 19 losses, 3 draws | 304 s (timeout) | Attempt 1 was not run: it looked for "Play again" / "Restart", names the prompt itself had suggested, and the pre-run check rejected them as not on screen. Attempt 2 ran and played legally but badly until the timeout; nothing counted as a stall, so nothing was repaired. |
| tictactoe-random | **fail**: no moves registered | 304 s (timeout) | Attempt 1 refused for `import`; attempts 2 and 3 stalled; the deep attempt, a repair, was cut off at its 12,000-token limit; attempt 5 was running at the timeout. |
| catch | **fail**: caught 4 (the idle score), 0 key presses | 305 s (timeout) | The program waited for "Game over" / "Final score" / "Time's up" (the page says "Time up: ..."). It was warned once, came back, and ran: one action, then a long explicit wait that the stall rule allows, 267 s. |

Compared with the thinking coder writing first (earlier tonight): tic-tac-toe (medium) passed three times out of
four (62–213 s; the failure was the line-count guard), reaction passed (72–80 s), whack passed after a repair
(150 s), and catch got a program that played (10 of 29).

Verdict: "fast first, deep after three failures" is wrong for programs that need strategy, and a thinking
repair overflows where a thinking first write does not. Change to: the thinking coder writes the first program
from scratch, the fast coder does the repairs. Also: texts the prompt suggests must not be rejected by the
pre-run check; an `import` of an allowed module should be dropped, not refused; waiting for a text while the
screen stays still must count as a stall; and a program that keeps acting without getting anywhere needs a
periodic review.

### Tic-tac-toe with the corrected coder order (d885f67): both pass again

The thinking coder writes the first program; the fast coder repairs. Real pages, cold.

| Task | Result | Whole task | Notes |
|---|---|---|---|
| tictactoe-random | **pass**: won the first game, 4 moves | 54 s | one program, first attempt |
| tictactoe (medium) | **pass**: 1 win after 12 losses and 10 draws | 150 s | one program, first attempt; it kept starting new games for 94 s until it won, and reported its own score ("1 wins") |

Both failed in the previous full run with the fast coder first. The medium opponent was beaten by persistence
this time, not by good play: the earlier thinking-coder programs won it in the first game (62 s).

### Full benchmark with all of the day's fixes (ecb2944), cold: 2 of 8, and five tasks never ran

| Task | Result | Whole task | Notes |
|---|---|---|---|
| tictactoe (medium) | **pass**: won the first game, 4 moves | 56 s | deep coder, first program |
| tictactoe-random | **pass**: won the first game | 154 s | |
| reaction | **fail**: 6 of 10 trials | 185 s (180 s limit) | The deep coder's first program stalled (screen still for 20 s). Repair 1 claimed success after 7 trials and was rejected. Repairs 2 and 3 gave up with "No Start button found": the test was already under way, so the button read Wait/GO. A second deep write was in progress when the limit hit. |
| whack, catch, form, calc, textedit | **not attempted**: each ended in 5 s with nothing done | 5 s each | See below. |

- **Why five tasks never ran: an engine fault, not the tasks.** When the reaction task hit its limit, the session
  was inside a model call (the deep coder writing). Stopping the task does not interrupt a model call, so the
  session stayed busy; the next requests were handed to it while it was still busy, and each run returned after
  its 5 s grace without the request having been taken up. No request line appears in the log for any of the five.
- **Repairs start on a screen that is mid-task.** A program written as if the page were fresh ("no Start button"
  means fail) cannot recover a test that is already running.
- The 180 s limit for reaction was set when a first program took 15–45 s; with the deep coder writing first
  (about a minute) plus a 20 s stall, three repairs do not fit.

Verdict: this run measures a harness-and-engine fault more than the agent. Stopping a task must interrupt
whatever model call is in flight, and a new request must not be handed over, or reported as finished, before
the session has actually taken it up. The earlier per-task results stand (reaction, whack, form, calc and
textedit passed in the previous full run; both tic-tac-toe tasks pass here and in the rerun before).

### Full benchmark with interruptible model calls (51700a7), real pages and apps, cold: 7 of 8

Default settings, local models only: reactive qwen4, first programs by qwen4-think, repairs by qwen4-code.
One uninterrupted run; screen capture 2,369 of 2,369 frames, none slow; no task timed out except calc.

| Task | Result (ground truth) | Whole task | Notes |
|---|---|---|---|
| tictactoe (medium) | **pass**: won the first game, 4 moves | 77 s | first program |
| tictactoe-random | **pass**: won the first game, 3 moves | 76 s | first program |
| reaction | **pass**: 10 of 10, 0 false starts, **median 50 ms**, p90 68 ms | 72 s | first program |
| whack | **pass**: **35 of 35**, all 7 levels down to the 250 ms window, median 76 ms | 66 s | first program |
| catch (canvas, pixels, held keys) | **pass**: **caught 28, missed 1**, 46 key presses | 131 s | first program, no repair. First time catch has passed; the best before was 10 of 29. |
| form | **pass**: 5 of 5, one submission | 26 s | |
| textedit | **pass**: exact | 15 s | |
| calc (51 × 17) | **fail**: display 51 at the end | 124 s (120 s limit) | The step loop did it correctly, one click per pass, and pressed Equals on pass 8. At exactly 8 passes the engine asked for a routine instead of looking once more; the routine then cleared the display and ran out of time. |

- Every routine task was solved by the first program the thinking coder wrote.
- Why calc failed: `automate_after = 8` counts passes, not lack of progress. This time the model chose one click
  per reply (it may send six; it did in the two earlier passing runs), wasted two passes (one with no action,
  one with `"element": [6]`, which the parser rejected), and reached the count at the moment the task was done.
- What made catch work, compared with the blind run: captures in sRGB, colour names, and the corrected coder
  order. The blind-run check and the review did not need to fire.

Verdict: the best full run so far. The remaining failure is an engine rule: a request triaged as steps should
go to a routine only when it stops making progress, never because of a pass count, and never without first
checking whether it is already done.

### Full benchmark after the step-escalation fix (460e9b6), real pages and apps, cold: 8 of 8

Default settings, local models only (qwen4 for every role: steps with thinking off, first programs with thinking
"low", repairs with thinking off). One uninterrupted run; screen capture 2,451 of 2,451 frames, none slow; no
task timed out. Scores are the pages' and apps' own.

| Task | Result (ground truth) | Whole task | Notes |
|---|---|---|---|
| tictactoe (medium) | **pass**: won the first game it played, 4 moves | 212 s | The first program raised a TypeError; three fast repairs failed (TypeError, a forbidden `getattr`, an element misuse); the deep coder then wrote a fresh program, which won. First real run in which the repair-then-rewrite schedule acted. |
| tictactoe-random | **pass**: won the 4th game (2 losses, 1 draw) | 79 s | first program |
| reaction | **pass**: 10 of 10, 0 false starts, median 63 ms, p90 83 ms | 59 s | first program |
| whack | **pass**: 35 of 35, all 7 levels, median 80 ms | 57 s | first program |
| catch | **pass**: **caught 29 of 29**, 52 key presses | 126 s | first program |
| form | **pass**: 5 of 5, one submission | 26 s | |
| calc (51 × 17) | **pass**: 867 | 33 s | failed in the previous run on the pass-count rule |
| textedit | **pass**: exact | 13 s | |

Two full runs in a row on consecutive commits: 7 of 8, then 8 of 8. Catch: 28 of 29, then 29 of 29. Reaction
median 50 ms, then 63 ms. Whack 35 of 35 both times.

What this does not show: these are eight tasks on pages and apps built or chosen for the benchmark, one seed
each, run cold. A warm run (saved skills reused), other seeds, practice, watchers, and a site the engine has
never seen are not covered by this run.

### Smoke tests of the ways in a user would actually use (debb975)

- `wingman live` (the panel), started with an empty test home: "Ready · brain: qwen4 · hold Right ⌥ to talk"
  within 25 s, the input pill with the microphone and menu on screen, no error in its log, stopped cleanly and
  left no capture helper behind. Not tested: typing or speaking a request into the panel (that needs the real
  keyboard), and the "Speak replies" menu item.
- `wingman run "In Calculator, work out 12 times 9 and leave the result on the display."` from a shell, outside
  the benchmark: exit code 0 in about 20 s; All Clear, 1, 2, Multiply, 9, Equals; the verifier confirmed the
  display "108" and Last Expression "12 × 9" from a fresh read; a run folder was written under the home. My own
  independent read of the display failed on a mistake in my script, so the 108 rests on the verifier's read.
- `wingman doctor` from a second process while another Wingman was capturing: "a frame arrived", "ready".

### Learning across the whole benchmark: every task twice, skills kept (debb975): 16 of 16

`WINGMAN_HOME=<empty dir> wingman bench --repeats 2`. Run 1 of each task starts with whatever earlier tasks left
in the home; run 2 uses a new seed. Screen capture 4,613 of 4,613 frames. No run timed out.

| Task | Run 1 | Run 2 | Notes |
|---|---|---|---|
| tictactoe (medium) | pass, 62 s | pass, **30 s** | run 2: "⚡ I know this one: play_tictactoe_until_win()" |
| tictactoe-random | pass, **17 s** | pass, **11 s** | both reused the skill learned on the medium task (same request) |
| reaction | pass, 68 s, median 52 ms | pass, **28 s**, median 49 ms | saved skill |
| whack | pass, 323 s, 35 of 35 | pass, **29 s**, 35 of 35 | run 1 needed several attempts; run 2 the saved skill |
| catch | pass, 167 s, caught 27 of 29 | pass, 175 s, caught 23 of 29 | run 2 started the saved skill at once, but its first Start press did nothing (it went through the real cursor); the progress review fired at 1 min ("the game never started"), the step loop found Start disabled, the skill ran again and played. First real firing of the review and of a refusal. |
| form | pass, 19 s | pass, 19 s | different values each run; done by stepping both times |
| calc | pass, 52 s (51 × 17) | pass, 107 s (62 × 54) | run 2: the step brain clicked 5, 5 for 54 and kept clearing and retrying; after a rejected claim the deep coder wrote a routine that got 3,348. |
| textedit | pass, 16 s | pass, 18 s | different lines each run |

- Where a saved routine applied, the second run took 11–30 s instead of 62–323 s, with the same results.
- Catch shows the saved skill can start too soon after the page opens (no model call delays it): its first click
  did not take. It recovered by itself, but took as long as learning from scratch.
- calc run 2 shows the step brain picking a wrong element number for a digit (5 for 4) and not seeing it.
- The plan line ("next") is carried from pass to pass as intended.

### A site the engine was not built against: the owner's original request on the public page (debb975)

`wingman run "In Google Chrome I already have the game opened, play tic tac toe against the bot until you can beat it"`
on data.bangtech.com/algorithm/tic-tac-toe.htm, opened in a new Chrome window, empty test home, local models only.
This is the request and the page from the first night, where seven runs with the earlier engine never ended in
a recognised win.

| Run | Result | Whole task | What happened |
|---|---|---|---|
| 1 (nothing learned) | **pass**, exit code 0 | 57 s | Triage: routine. The deep coder's first program won the first game in 3 moves (3.3 s of play). The verifier confirmed "🎉 Player (X) has won!". Saved as `play_tictactoe_until_win`. |
| 2 (same request again, same window) | exit code 0, but **it did nothing** | 6 s | "⚡ I know this one": the saved routine looked at the board, which still showed the won game from run 1, reported success with 0 actions, and the verifier confirmed it from the same stale screen. |

- Checked independently of the agent: a separate read of the page and a screenshot show X, X, X down the left
  column, "🎉 Player (X) has won!", and the page's AI Level set to "Hard" (the page describes Hard as 90 % best
  move). The bot failed to block; that is its 10 %.
- Run 2 is a false success of a new kind: nothing was done, and the old result was accepted. The verifier was
  told the program took 0 actions and still said yes.

Verdict: the original request now works on the original page, cold, in under a minute. A program that takes no
action must not count as having done the task; that needs a rule in the engine, not a sentence in a prompt.

### The everyday tasks across three seeds (3e2cbb2), real apps, cold: 9 of 9

`wingman bench calc form textedit --repeats 3 --fresh`: different numbers, form values and text per seed.

| Task | Seed 1 | Seed 2 | Seed 3 |
|---|---|---|---|
| calc | pass, 42 s (51 × 17) | pass, 65 s (62 × 54) | pass, 49 s (96 × 48) |
| form | pass, 25 s | pass, 60 s, 2 submissions | pass, 40 s |
| textedit | pass, 12 s | pass, 14 s | pass, 18 s |

All nine verified and correct by ground truth. Not all by the short route:
- calc seed 2: the step brain again pressed 5 twice for 54, cleared, and asked for a routine; the routine's
  first version gave up on its own check, the repair got 3,348. The label cross-check did not engage: the model
  wrote `{"action": "click", "element": 11}` with no label at all, although the prompt's example shows one.
  Its own plan line said "Click 4, then Equals" on that same pass.
- form seed 2 (which needs the newsletter box ticked): the step brain filled the fields and stopped short of
  Submit; a routine finished it after the verifier rejected one attempt whose tick had not been applied.

Verdict: the ladder makes these tasks come out right, at two to three times the time of a clean pass. The wrong
element number is still the step brain's most common slip, and asking it to add the label as an extra field
does not work because it leaves the field out.

### A second unseen site: search Wikipedia and open an article (3f7504e)

`wingman run "On this Wikipedia page, search for Apollo 11 and open its article"` on the live en.wikipedia.org
main page in a new Chrome window, empty test home, local models only.

- **Pass**, exit code 0, 127 s. Checked independently: the tab's title is "Apollo 11 - Wikipedia" and its address
  https://en.wikipedia.org/wiki/Apollo_11.
- The route was the long one. Triage: steps. Pass 1 typed "Apollo 11" into the search field (3.6 s; 137 element
  lines, about 2,540 input tokens). Passes 2, 3 and 4 each wrote only a check line with a plan ("I need to click
  the Search button") and **no action line**, although `[6] Button text="Search"` was in the list. Three empty
  passes sent it up the ladder: the verifier said not done, the deep coder wrote a routine that gave up, the
  fast coder's repair searched and opened the article (12 actions, 55 s).
- At temperature 0 the same context gave the same reply without an action three times in a row; waiting and
  looking again changed nothing.

Verdict: the task was done correctly on a real, busy page, but a one-minute job took two. The step brain
stopping after its check line is a failure the engine should answer by changing the next prompt, not by
repeating it.

### Three seeds again with targets named by text (dd74dcd): 8 of 9, and what the labels did

| Task | Seed 1 | Seed 2 | Seed 3 | Before (3e2cbb2) |
|---|---|---|---|---|
| calc | pass, 35 s | pass, 39 s | pass, 18 s | 42, 65, 49 s |
| form | pass, 31 s | **fail**: plan not chosen, 4 of 5 fields | pass, 26 s | 25, 60, 40 s |
| textedit | pass, 19 s | pass, 41 s | pass, 18 s | 12, 14, 18 s |

- Across the nine runs only one routine had to be written (several in the run before); calc no longer needed one.
- The model wrote a label on 12 of its 54 element actions and a bare number on the other 42, although every
  example now shows a label. The plan-versus-number check had 18 opportunities and fired once.
- The form failure, from its run log: `{"action": "type", "label": "Full name", ...}` was refused because two
  elements show "Full name" (the caption and the field). Later, in one reply of five actions,
  `{"action": "select", "label": "Plan", "text": "Standard"}` was not carried out (the same caption-and-control
  ambiguity) but the rest of the reply was: the newsletter box, the message and **Submit**, with the plan unset.
  The brain then ended with a `say` line claiming success, which ends a task without verification.

Verdict: naming by text helps where numbers were being confused, but it added a failure: a caption and its
control share a text, an unresolved action did not stop the reply, and a submit went out after a skipped step.

### Three seeds after the form fixes (00b8f3d), real apps, cold: 9 of 9

| Task | Seed 1 | Seed 2 | Seed 3 | With labels only (dd74dcd) | Before labels (3e2cbb2) |
|---|---|---|---|---|---|
| calc | pass, 32 s | pass, 61 s | pass, 16 s | 35, 39, 18 s | 42, 65, 49 s |
| form | pass, 20 s | pass, 19 s | pass, 19 s | 31, fail, 26 s | 25, 60, 40 s |
| textedit | pass, 17 s | pass, 13 s | pass, 14 s | 19, 41, 18 s | 12, 14, 18 s |

- The form is now filled and submitted in 4–6 s after the request is taken up, one submission each, on all three
  seeds, including the one that needs the newsletter box ticked and the one that went out with the plan unset.
- The model named its target by text in 22 of 44 element actions (12 of 54 before).
- New mechanisms that acted for real: 5 nudged retries after a reply with no action; 1 reply cut short because
  an action in it was not carried out; 11 plan checks, none fired. Two routine attempts in the nine runs (calc
  seed 2, the slowest run at 61 s).

Verdict: across three seeds the everyday tasks pass, mostly by the short route, in 13–61 s.

### Full benchmark again after the step-loop changes (094638d), cold: 8 of 8

A regression check after labels, the nudge, the stop-the-reply rule and the no-action rule. One uninterrupted
run, 2,354 of 2,355 frames captured, no task timed out.

| Task | Result | Whole task |
|---|---|---|
| tictactoe (medium) | pass, won the first game | 57 s |
| tictactoe-random | pass, won the first game | 50 s |
| reaction | pass, 10 of 10, median 43 ms | 91 s |
| whack | pass, 35 of 35, median 41 ms | 55 s |
| catch | pass, caught 28 of 29 in its third game | 247 s |
| form | pass, 5 of 5 | 19 s |
| calc | pass, 867 | 47 s |
| textedit | pass, exact | 12 s |

Catch took the long road this time, and the repair machinery carried it: a warning for texts not on screen, an
early "done" rejected by the verifier (score 0, 29 s left), a forbidden `getattr`, `el.disabled` (elements have
no such attribute; programs want to know whether a button is enabled), a fresh program from the deep coder that
stalled, an identical repair retried at a higher temperature, and then a repair that played: 28 caught, 1 missed.

Three full cold runs on consecutive commits: 7 of 8, 8 of 8, 8 of 8. Catch in those: 28, 29 and 28 of 29.

### Practice, first real run: the saved catch skill on the live page (78a4d17)

`wingman practice catch_falling_blocks --rounds 3` with `score_from_screen = true`, on a copy of the home from
the learning run (the skill had scored 27 and 23 of 29 there), against the bench catch page at medium speed.

| Round | Current version (v1) | Candidate | Kept |
|---|---|---|---|
| 1 | 29 of 29 | "aim at the lowest red square, wider dead zone, check the end about once a second": 28 of 29 | v1 |
| 2 | 29 of 29 | "wait 0.01 s instead of 0.03 s, check the end less often": 27 of 29 | v1 |

It stopped after two rounds without a better version, as designed. The scores it read off the screen (29, 28,
29, 27) match the page's own reports for the four games. So the mechanism works on a real page: each version
is played and verified, the score comes from the screen, a candidate that scores lower is rejected, and the
skill is left as it was.

What it does not show: an improvement. The current version caught everything in both rounds, so there was
nothing to gain at this speed.

### Practice at the harder speed (78a4d17): still no better version, and the same program varies a lot

Same skill and command, catch page at `difficulty=hard` (faster squares, one every 0.7 s; 42 per game).

| Round | Current version (v1) | Candidate | Kept |
|---|---|---|---|
| 1 | 33 caught, 9 missed | "steer toward the average of all red squares": 26 caught | v1 |
| 2 | 39 caught, 3 missed | "dead zone 20 px instead of 6": 31 caught | v1 |

- Here there was room to improve (33 and 39 of 42), and both candidates were worse; both were rejected.
- The same program scored 33 in one game and 39 in the next. With that much spread, comparing one run of each
  version cannot tell a small gain from luck; `--confirm-runs 2` or more is needed for a fair comparison.
- Over the two practice sessions, four candidates from the fast coder were tried and none beat the program the
  thinking coder wrote first.

Verdict: practice is safe (it never made the skill worse and every score it used matches the page's), but it has
not yet produced an improvement in a real run. Whether it can depends on better change proposals, not on the
mechanism.

### Wikipedia again on the current engine (6baf162): 25 s instead of 127 s

`wingman run "On this Wikipedia page, search for Hubble Space Telescope and open its article"`, live site, new
window, empty test home.

- **Pass**, exit code 0, **25 s**: typed the query (3.8 s), clicked Search (3.0 s), and the verifier confirmed the
  article from its heading and infobox. Two actions, no routine. Checked independently: the tab is
  "Hubble Space Telescope - Wikipedia", https://en.wikipedia.org/wiki/Hubble_Space_Telescope.
- It saved a clean two-step macro with a parameter, `search_wikipedia(search_term)`.
- The earlier run of the same kind of request took 127 s because three replies had a plan and no action.

### A learned skill reused with a different value, on a real site (6baf162)

Same test home as the run above, a new Wikipedia window, a different article:
`wingman run "On this Wikipedia page, search for Voyager 1 and open its article"`.

- "⚡ I know this one: search_wikipedia(search_term)": the macro learned from the Hubble request was replayed with
  the new term in 1.9 s (2 actions), with no step-model call.
- **Pass**, exit code 0, **6.5 s** for the whole task, verified. Checked independently: the tab is
  "Voyager 1 - Wikipedia", https://en.wikipedia.org/wiki/Voyager_1.

The same kind of request on this site: 127 s (before the nudge), 25 s (current engine, first time), 6.5 s (with
the skill it learned). This is the first real run of a parameterised macro on a different value.

### A plain question about a real page (166eae2): answered, slowly

`wingman run "What is the launch date shown on this page?"` on the live Wikipedia article for the Hubble Space
Telescope, new window, empty test home.

- Ended `✅ answered: The launch date shown on the page is April 24, 1990, 12:33:17 UTC.`, exit code 0, outcome
  "answered", nothing learned from it, no routine written: the new handling of questions worked as designed.
- I did not check the answer against the page before closing the window. The date is the well-known launch date;
  the time of day is unverified.
- It took **132 s and 24 passes**. The launch date sits in the article's infobox, but the step prompt shows at most
  40 lines of static text, so the brain could not see it and went looking: several `scroll` actions failed
  ("could not scroll: ax_scroll_bar: no effect"), it pressed cmd+f and used the browser's own find, and got there.
- The advice step returned a meaningless token ("msg_bdrk2t3x7d6k…") which was shown as advice.

Verdict: questions are now handled as questions, but reading a long page is slow: the text the answer is in was
not in what the brain is shown, scrolling a web page often does nothing, and advice needs a sanity check.

### Incident: a test run acted on the owner's own browser tab (139de15)

What I intended: open a Wikipedia article in a new Chrome window and ask Wingman a question about it, to test
the new `find` action.

What happened: another agent's test Chrome process (its own user-data-dir) was running at the time. My
AppleScript "tell Google Chrome to make a new window" went to that process, so the article opened there. Wingman
itself picks the frontmost Chrome by name, which was the owner's, showing his Reddit thread. Between about
06:50 and 06:52 it acted on that tab: scroll-wheel events up and down through the real pointer, cmd+up, cmd+f
twice, the word "launch" typed into the browser's find bar, and a click on "Close find bar". It then stopped by
itself with "I'm stuck: The page is a Reddit comment thread ...", exit code 1.

What it did not do: it typed nothing into the page, submitted nothing, closed nothing and navigated nowhere.
Afterwards the find bar was closed and both of the owner's windows were present. The tab's scroll position is
not where he left it.

Cause: mine. I had told the other agent the desktop was free and then ran a real test anyway, with two Chrome
processes open. The `find` action itself was never exercised in this run (the brain used the browser's cmd+f).

What this shows about the product: a request that says "this page" is carried out on whatever window is in
front, and scrolling a web page currently goes through the real scroll wheel. Both are as designed; neither is
safe when the wrong window is in front.

### Scrolling web pages (2026-12-17)

Why: on a live Wikipedia article (Chrome frontmost), several `scroll` actions failed with "ax_scroll_bar: no
effect". Chrome's web area exposes no scroll bar to Accessibility: no AXScrollBar, no AXVerticalScrollBar, and
nothing settable except AXFocused (actions: AXShowMenu, AXScrollToVisible). The scroll-bar method could never work
there.

Methods on a long test page (own Chrome process; the page's scrollY polled from its title as ground truth).
"Background, visible" = our small TextEdit document frontmost, the Chrome window raised beside it; "partly" = that
document over part of it.

| Method | Covered | Background, visible | Partly covered | Frontmost | Amount |
|---|---|---|---|---|---|
| AXScrollToVisible on an element further down | yes | yes | yes | yes | to the element; ~60 ms |
| PageDown / PageUp to the pid (web area focused, or not, or focus in a text field) | held until uncovered | yes | yes | yes | 693 px (~90 % of the view) |
| Space to the pid | held | yes | yes | yes | 693 px |
| Arrow down to the pid (web area focused) | held | yes | yes | yes | 40 px |
| End to the pid | held | yes | yes | yes | to the bottom |
| cmd+down to the pid | no | no | no | no | - |
| real wheel, line units (foreground) | - | - | - | wrong direction | natural scrolling (on) flips line events: -10 lines scrolled up 120 px |
| real wheel, pixel units (foreground) | after bringing it forward: yes, ~270 ms | - | - | yes | exactly the pixels (-400 → 400 px down) |

Two traps found while measuring:
- Chrome reports elements scrolled out of view as clamped to the view's edge (height 1), so their positions do not
  change. Sticky and fixed elements (Wikipedia's sticky header, a floating widget) never move either.
- A real wheel into a window just brought forward lands ~0.3 s later, so its effect must be watched after the
  window is in front.

Implemented (Driver.scroll / Driver.scroll_to, MacExecutor.scroll_to):
- Web page, window not fully covered: focus the web area and post PageDown/PageUp (every 5 lines of dy) plus
  arrow keys (the rest) to the pid. Background lane.
- Web page, window fully covered: the real wheel in pixel units (120 px per line) through the foreground lane with
  the guard. Chrome holds keys sent to a covered page and applies them when it is uncovered, so keys first and then
  the wheel would scroll twice.
- Native view: the scroll bar's arrow buttons (background), then the real wheel.
- If a background method reached the view and nothing moved, the view is at its end: no real wheel, report it.
- Verification: positions of up to 8 elements whose top edge is inside the view (searched inside containers that
  span it), plus native scroll-bar values and visible text ranges. When nothing can be watched, a digest of a small
  1x capture of the view's middle. A real wheel is watched from inside the guard, after the window is in front.
- MacExecutor.scroll_to(ref, pid) is AXScrollToVisible, verified by the element's frame entering its view. It works
  even when the window is covered.
- The wheel (also the raw MacExecutor.scroll) now uses pixel units: the old line-unit wheel went the wrong way with
  natural scrolling on.

Results through MacExecutor.execute / scroll_to:

| Case | Test page | Wikipedia ("History of the United Kingdom", new window of the user's Chrome) |
|---|---|---|
| frontmost, dy=-5 / -2 / +5 | pid_scroll_keys, ok, 195-216 ms | pid_scroll_keys, ok, 177-308 ms |
| background visible, dy=-5 / -2 | pid_scroll_keys, ok, 215 ms | - |
| partly covered, dy=-5 / +5 | pid_scroll_keys, ok, ~200 ms | pid_scroll_keys, ok, 142-160 ms |
| fully covered, dy=-5 / -2 | hid_wheel (foreground, guard), ok, 530-770 ms, 600 / 240 px | hid_wheel (foreground), ok, 821 ms |
| scroll_to an element far down, any condition | ax_scroll_to_visible, verified, 55-75 ms | ax_scroll_to_visible, verified, 50-56 ms |
| dy=-5 at the bottom (visible) | refused to use the wheel, ok=False, ~0.9 s | - |
| TextEdit dy=-10 / +5 / at the end | ax_scroll_bar verified / verified / ok=False, no wheel | - |

Outcome details (MacExecutor.execute raises RuntimeError "could not scroll: <detail>"):
- `the page did not move; it is probably already at the bottom` (or `top` for dy > 0)
- `nothing moved; this view is probably already at the bottom, or it does not scroll` (native or unknown view)
- `this view cannot be scrolled from here: <methods tried>`
- scroll_to: `asked the app to scroll that element into view, but it is still not visible`,
  `that element cannot be scrolled into view`, `no element to scroll to`

### Final full benchmark of the night (7b53b95), cold: 8 of 8

With the window guard, the new web scrolling, `find`, and the practice changes in. One uninterrupted run on a
desktop with nothing else running; 1,593 of 1,593 frames captured; no task timed out. Every task logged its
target ("🎯 working in Google Chrome: Wingman bench: Catch - Google Chrome", "… Calculator: Calculator",
"… TextEdit: Untitled 2").

| Task | Result | Whole task |
|---|---|---|
| tictactoe (medium) | pass, won the first game | 75 s |
| tictactoe-random | pass, won the first game | 57 s |
| reaction | pass, 10 of 10, median 48 ms | 71 s |
| whack | pass, 35 of 35, median 70 ms | 51 s |
| catch | pass by the 50 % bar: caught 17 of 29 | 68 s |
| form | pass, 5 of 5 | 18 s |
| calc | pass, 867 | 35 s |
| textedit | pass, exact | 12 s |

Four full cold runs on consecutive states of the engine: 7, 8, 8 and 8 of 8. Catch in those: 28, 29, 28 and 17
of 29: the first program the coder writes varies in quality from run to run, and nothing yet makes a mediocre
but passing one better.

### Real run, 2026-12-17 08:41: a game that was not open, played blind on the owner's tab

Request, spoken in `wingman live`: "Can you go to Google Chrome and play tic-tac-toe against the bot until you can
win on medium difficulty?" No game was open. Chrome's front tab was the owner's Reddit thread (r/LocalLLaMA). Log
folder: `~/.wingman/runs/20261217-084159-can-you-go-to-google-chrome-and-play-tic/`.

- Triage said "routine" (11.6 s). The task went straight to the coder, with the Reddit tab as its screen.
- The deep coder wrote for 173.8 s (10,513 output tokens) and was cut off at its token limit. No program.
- The fast coder's first program was not run: the precheck found that its `w.find` texts ("You win", "You lose")
  matched nothing on screen.
- Its second program ran on the Reddit tab. Its first branch looks for a "Tic-Tac-Toe" tab and, failing that,
  types a Google search into the address bar. It took 6 actions in 21.1 s, four of them clicks with the real cursor
  in the Reddit window ("✋ using your cursor/keyboard for a moment in "Which lab right now releases …""). The owner
  stopped it by taking over.

Cause: a routine task was never stepped, so nothing got the game on screen before a program was written for it.
Triage only classified the request; it never looked at the window. No benchmark task covered this: every one starts
with its page already open, so the 8 of 8 results did not test it.

Fix at 8639f72: triage sees the window and says whether the routine's subject is there, with a setup goal if not.
The setup is stepped in a new tab and verified, the task re-targets to the window it left, and only then is a routine
written. If the setup fails there is no coder call. While the user's page is in front, typing (the address bar too),
page clicks and scrolls are refused.

Follow-up (after 8639f72): a saved skill that matched a request replayed at once on whatever window was in front,
with no check. A `play_tictactoe_until_win` learned on a game page would have replayed on the Reddit tab. Now,
before a saved skill replays:
- It is ready with no model call if it opens its own page, if the window in front has the title it was learned in,
  or if something it looks for is on the page. What it looks for is its `w.find` texts with their roles, or a
  macro's step targets up to its first open step. Matching is whole words, page only (the browser's toolbar and tabs
  do not count). The read reuses the one the fast path already makes, so the fast path has no extra call.
- If none of it is there, it is not ready. The setup goal kept with the skill runs first (triage is asked for one
  only if none was kept), then the skill replays in the set-up window, with the guard on the user's page. A failed
  setup ends the task with "… so I did not run the skill …": no replay, no coder call. A macro with no setup goal is
  stepped by the brain instead of replayed blind.
- A skill with nothing to look for asks triage.
- New skill-file fields: `needs` (what it looked for that was on screen in the run it was learned from), `window`
  and `setup`. Files without them load, and read what they look for off their program. After a verified run they
  are given the setup and window that worked.
- Logged as `skill_ready` in run.jsonl (ready, by, looked_for, found, setup) and a "🧰 <skill>: its subject is (not)
  on screen" line in agent.log.

Neither the fix nor the follow-up has run on the real desktop yet. Both are tested with fakes only (785 tests pass).
Known weak spot: readiness is a text match. One of a skill's texts on an unrelated page counts as ready, and a page
whose texts changed since the skill was learned counts as not ready, so it gets a setup it did not need.

### Real runs, 2026-12-17 09:24 and 09:30: a reaction test the routines never played

The owner's own Chrome tab showed humanbenchmark.com/tests/reactiontime (a blue box "click to start"; a click turns
it red, "wait for green"; 2-5 s later it turns green; a click then shows the time in ms; a click while red shows "Too
soon!"). Requests typed in `wingman live`. Log folders: `~/.wingman/runs/20261217-092438-on-my-chrome-tab-there-is-a-human-benchm/`
and `~/.wingman/runs/20261217-093010-can-you-try-again-now-please-now-that-we/`.

Run 1, "On my Chrome tab there is a human benchmark for reaction time. Can you try that? Try to get the best score
you can. Maybe under 100 ms?":
- Triage: routine, ready (5.2 s). The deep coder wrote the program in 85.9 s (3,131 tokens in, 5,305 out).
- The program took the lowest heading on the page between y+150 and the bottom as the test box. That was
  "Statistics", below the box. It clicked it 8 times in 63 s (real cursor, hid_click), never saw green ("no green
  appeared in time" each time), and noted "trial 0 gave 301 ms", a number read from static text near the window's
  centre, not a result of its own. The test never started.
- The review at 60 s said "not getting anywhere"; the owner took over first.

Run 2, "Can you try again now please, now that we're on a different model?" (a new task):
- That sentence became the goal for triage and for every coder call: nothing carried the previous request over.
  Triage said routine, ready (1.6 s), because the window still showed the test.
- The deep coder ran 190.2 s and was cut off at 12,000 output tokens with no program (the 08:41 run: 173.8 s).
- The fast coder (14.1 s) clicked the window's centre once and polled a 100 x 100 region there for green; it gave up
  after 47 s with the facts "green matched 0 of 100 times; red matched 0 of 100 times; what the captured regions
  mostly showed: blue 92 %, white 5 %, black 3 %" and "loop 2.1 rounds a second".
- The repair (17.2 s), given those facts, wrote essentially the same program: one click at the centre, then poll for
  green (in a 200 x 200 region this time). The owner stopped it after 1.4 s.
- A hand-written probe on the same page afterwards: `w.click_at(centre)` registered and `w.pixels` named the box
  "red" (9,530 of about 10,000 points) right after, so the hands and the eyes work there.

Causes (the design, not the model alone): the coder writes a whole program from one static read of the screen and
has never seen what any action does on it; a repair may ignore the measured evidence, so trial and error does not
converge; a deep write may think for minutes with nothing to show; and a follow-up is read on its own.

Changes, all general (nothing site- or game-specific):
1. **Trying before writing** (`live/scout.py`). Before the first program of a task triaged "routine" with no saved
   skill, the step brain is asked for the next action of the task, one at a time, at most `scout_actions` (2), within
   `scout_seconds` (30); `scout = false` turns it off. After each action Wingman samples the window every 0.2 s for 6 s
   (or what is left): texts added and removed, the window's three main colours (name, share, mean rgb), with the time
   of each change, what was acted on, the input lane, or "NOTHING changed". Every coder call of the task gets it as an
   "OBSERVED BY TRYING" block (capped at 1,400 characters). Logged as `scout` events in run.jsonl and one "🔭 try N:"
   line per observation in agent.log. Its actions go through the ActionRunner (safety gate, the guard on the user's
   own page). Never before a saved skill or for a steps task.
2. **A deep write is bounded before its first line of code**: `coder_think_tokens` (2500) and
   `coder_first_code_seconds` (60). Ollama streams thinking in `message.thinking`, apart from `message.content`
   (Ollama's thinking docs); the client counts one thinking token per streamed chunk, live, and the call is cancelled
   (the connection closed) the moment a limit is passed before any code. A client that reports no thinking is bounded
   by time. The fast coder then writes the program, with the observed block; deep writes end for the task, as after a
   cut-off.
3. **Follow-ups**: the session keeps the last request and how it ended; triage gets it as "PREVIOUS REQUEST" and
   returns `goal`, the request restated to stand alone. Setup, scout, coder, verifier, scoring and skill saving use the
   goal; a restated goal that matches a saved skill replays it. A goal is read only when a previous request was shown;
   replies without one behave as before.
4. **A repair must use the evidence**: before a program runs after a failed run, it is compared with that run's
   counts. If it repeats unchanged a search that matched 0 times (the same colour(s) in the same region, literal or the
   same expression; or the same `w.find` filters) after the same actions (kind, target expression and order, read from
   the source), and the scout did not see that colour or text appear, it is not run ("not run: it repeats the search that found nothing:
   …") and the repair is told so; if the next program repeats it again, the one after is written afresh (deep coder
   when it may still write) with the observed block and the facts. The pixel facts now lead with what was there ("the
   regions you captured showed blue 92 %; "green" matched 0 of 100 times").

Not checked: none of this has run on the real desktop. It is tested with fakes only (802 tests pass). Known limits:
run 2's repair would not have been refused by change 4, because it enlarged the region; only change 1's observations
and the reordered facts address that case. One streamed Ollama chunk is taken as one token, not measured.

Follow-up (after 50951f1): change 4 as first built refused the right repair. On the reaction page "green matched 0
times" because the click before the search never started the test; the right repair changes that click and keeps the
green search. The rule now refuses only when nothing that could change the search's outcome changed: the search is
unchanged AND the actions before it in the program (clicks, keys, typing: kind, target expression, order, in source
order) are unchanged. A search for a colour or text that the scout block shows appearing after an action is never
refused. Fakes only (806 tests pass); not run on the real desktop.

### 2026-12-17 (later): turn-based games are stepped, not programmed

Triage sent every game to "routine" ("a loop, a game, a reaction test, until…"), so "play tic-tac-toe until you
win" always began with a program being written. That was my rule, and it was too broad: a turn-based game leaves
seconds between moves, which the step loop has. The rule now says "routine" only when the task must react within a
second or two, or repeats the same thing dozens of times; turn-based games, including "until you win", are "steps"
(the existing ladder still escalates a steps task to a routine when stepping makes no progress).

Checked against the real model, model calls only, no desktop: 12 sample requests through `author.triage` on
`qwen4-think` with a Reddit window as the screen: 12 of 12 as intended (tic-tac-toe, chess and solitaire "until
you win" → steps; reaction test, whack-a-mole, catch, "150 rows" → routine; watch and answer unchanged), 2.4–10.6 s
per call. Not checked: the panel's default triage profile is the reactive model, not `qwen4-think`; and whether the
step brain can actually play tic-tac-toe on a real page (it reads elements as text; a board drawn on a canvas
needs the screenshot path). No real-desktop run.

### 2026-12-17 (later still): stepping is the default; routines are rare

Khang's direction: the agent should look at the real screen and decide; routines are for the rare automatable or
timed task. Triage now says "steps" is the default (turn-based games and repetition over a list included) and
"routine" only when the screen must be answered within a second or two, or the user asks for a script.

First rewording, real model, 15 sample requests: `qwen4` 7 of 15, `qwen4-think` 8 of 15: Calculator, a form, "scroll
down" and a booking all came back "routine". Cause: the reply example in the prompt still read `{"kind":
"routine", …}` and the model copied it once the kinds were described without keywords. With the example changed to
`"steps"`: 14 of 15 on both profiles (1.1–2.9 s per call); the miss is whack-a-mole → steps, which the ladder can
still escalate. Model calls only; no real-desktop run. Lesson: a prompt change is checked on the real model before
it is committed; the fake tests passed both wordings.

### 2026-12-17 (evening): acting sooner, and no model at all where none is needed

Direction: the step loop is the product; ordinary requests must feel responsive on a local model. Ideas were taken
from freefall (MIT; read only, not run): streamed lines run as they complete, a table of commands with no model call,
a re-check of the target before acting, "no visible change" feedback with a guard on repeated actions, and per-action
clocks. Wingman's own design was kept.

**Why first_line_s was close to total_s.** The passes with first_line_s ≈ total_s ≈ 10-14 s are in
`~/.wingman/live/20261216-2225*.jsonl` (2026-12-16, 22:26-22:31, an older engine): one-line replies with no check
line, so the whole pass was the wait for the first token. Today's passes (`runs/20261217-*`) show first_line_s
1.4-5.8 s. Nothing was buffered and thinking was off (`qwen4` has `think: false`): on the real model, text only,
lines arrived 0.2-0.3 s apart and each action ran as its line completed (the session already did this). What held
the first action back was what came before it:
- the triage call before the first pass: 1.2-3.3 s per call on warm qwen4 (mean 1.8 s over 15 sample requests;
  11.6 s and 5.2 s in this morning's real runs);
- the check line, which every reply writes first: 45-75 tokens, 0.9-1.2 s of writing after the first token (the
  first token itself came 0.7-1.1 s after the request). first_line_s is the time to that line, so it equals total_s
  for any reply of a check and one action.

**Changes.**
1. Step prompt: the check line is asked for "under 10 words" (the "next" plan kept), and `automate` is described as
   "a timed task: it must react within a second" instead of "a loop or a game". Still within 520 tokens (520). A line
   cut off at the output cap no longer runs (a JSON line usually fails to parse when cut, but one that parses is
   still unfinished), and the brain is told. Duplicate lines: one HTTP stream per reply, no retries, so no repeated
   chunks; repeated actions inside one reply were already dropped when nothing changed.
2. Instant requests (`live/instant.py`), before triage or any pass, no model call: scroll up/down (a bit), page
   up/down, scroll to the top/bottom (home/end), go back/forward, reload, new tab (cmd+[ / cmd+] / cmd+r / cmd+t, in
   a browser only), close tab (cmd+w, only a tab whose title Wingman's own tab showed and that was not one of the
   pages open before it opened one), find <text> (one read of the whole page, first match brought into view; no
   match goes to the model), open <bare domain>, open <installed app>, and "click/press/tap/open <label>" (whole
   words) or just the label (exact) when exactly one enabled control shows it. Stop, pause and resume act on the
   running task. Politeness and speech punctuation are stripped. Actions go through the ActionRunner; `instant`
   events in run.jsonl. The words alone decide whether the window is read at all, and the first pass reuses that
   read (≤ 0.5 s old), so a request that is not instant costs no extra read.
3. Triage only when hinted (`author.triage_hint`): a timed task or a script, a watch, a question, or (with a previous
   request) a follow-up. Otherwise "steps" with no call (`triage` event `by: "hints"`, 0 s). If the brain writes
   `automate` on such a task, triage is called then: "routine" takes the same path as at the start (setup first when
   not on screen); anything else escalates as it did after a "steps" verdict. A watch line on such a task is
   triaged per request, as before. `triage_always = true` restores the old call. Trade-off: a routine task with no
   hint word now spends one step pass before its routine (if the brain asks for one); a hint word on a step task
   costs the call, as before.
4. Per-action checks: before a reply's first action its target is read again on its own (`MacObserver.recheck`:
   role, text, place within 4 points); moved, changed or gone → not run, `stale_target` event, the brain told. Later
   actions were already re-read. After the reply, "nothing changed" now also needs the window's pixels unchanged:
   a 32 x 20 grid of mean colours (`live/change.py`), ignoring cells that changed between the read and the first
   action. Same-actions guard: the same action on the same target that changed nothing twice in a row is refused
   ("you did exactly this 2 times and nothing changed; do something else"); two refused passes in a row climb the
   escalation ladder (which used to be reached by three identical actions in a row, still in place).
5. Timing: each pass record carries `timing` (read_s, print_s, prompt_s, first_token_s, model_wait_s, check_s,
   first_action_s, model_s, actions_s, settle_s, total_s, all from the start of the pass), each action an `action`
   event (start_s, check_s, run_s, outcome, method, lane), and agent.log one line per pass
   ("⏱ pass 3: read 0.21 · first token 0.85 · first action 1.42 · model 1.90 · actions 0.31 · settle 0.40 · total
   2.62 s"), not shown in the panel.

**Measured with real model calls (qwen4, text only, synthetic screens; no desktop, no screenshots, no actions).**
- Step prompt, 14 requests (Calculator, a form, done-checks for both, a new tab, tic-tac-toe, a reaction test, a
  download watch, a question, Notes, Wi-Fi, a Wikipedia search, TextEdit, a wizard): old wording 13 of 14 as
  intended, new 13 of 14. First token to first action: 1.23-1.40 s with the old wording (four runs), 0.77-1.07 s
  with the new (two full runs; 0.80-0.87 s in three runs of a wording that differed only in the automate line).
  Misses: the old wording never answered the question with `say` (0 of 5 runs), the new one in 1 of 2. The reaction
  test got `automate` in 2 of 3 runs with the new wording (all runs with the old; 0 of 4 with "only if it must react
  in under a second", which was dropped); such requests carry a hint and get the triage call up front, which said
  "routine".
- Triage gate, the 15 requests of this afternoon's triage check: 6 get the call (mean 1.5 s), 9 skip it (they would
  have cost 16.0 s, mean 1.8 s each); final kinds right 14 of 15, the same miss as with the call (whack-a-mole, the
  model says "steps"). Benchmark requests: reaction, whack and catch get the call; tic-tac-toe, the form, Calculator
  and TextEdit do not.
- Request to first action through the real `LiveSession` with the real qwen4 brain and triage, driving a fake app
  (no desktop), two runs each, HEAD f0db86f versus this change: Calculator 2.8 and 3.1 s → 1.7 and 1.7 s; the form
  3.0 and 3.0 s → 1.4 and 1.6 s; a Wikipedia search 3.0 and 3.0 s → 1.6 and 1.7 s; "scroll down" 2.6 and 2.7 s →
  0.0 s (instant); "click Sign in" 3.0 and 3.0 s → 0.0 s (instant).

**Not checked.** None of this has run on the real desktop: the instant actions on real apps (home/end and the
browser keys sent to a background window, `scroll_to` for find, the installed-app list), `recheck` against real
Accessibility elements (Chrome clamps elements scrolled out of view, so their places do not change), the cost of
the two window captures per pass for the pixel print, and the timings of a real pass. Fakes only (833 tests pass).
Known limits: "close tab" tells Wingman's tab apart by window title; a "find" whose words appear on the page is
taken as a page search even if a task was meant; the hint words are English.

## The popover interface and the mode switch, rendered offscreen only (2026-12-17)

A second interface for `wingman live`, modelled on Freefall's menu-bar popover (MIT; layout and interaction only,
not its name, mark or colour): a menu-bar item, a panel with the ask box, a Dry-run / Background / Drive switch, the
task in progress as a step timeline with live timers, a Deny / Allow question inside the card, and Recent (read from
`~/.wingman/runs`, expandable by replaying a run log). A companion marker (a rounded diamond) sits beside the cursor
and glides to the point Wingman acts on. The pill stays (`ui = "pill"`, `--ui pill`, or Interface ▸ in the menu).

What was checked, and how: the views were built without ordering any window front, with no menu-bar item and no
marker windows, fed scripted session events, and drawn to PNG with `cacheDisplayInRect:toBitmapImageRep:` at 2x
(scratchpad script `render_ui.py`): idle (empty and with Recent), listening, thinking, working with 5 rows, waiting
for confirmation, error, done with the verifier's evidence, a 19-row timeline (scrolls, newest in view, "6 earlier
steps above"), a dry run, setup + scout + an aborted deep write + a running routine, a Background refusal while
paused; dark and light; the seven marker states; the menu-bar icon. Fixed from looking at them: the header state
and the mode line truncating, the confirm row repeating the reason, an opaque glow that made the marker read as a
badge, the "Done" pill cutting its word, a scroller over the durations, no Resume button when paused.

Not verified: it has **not been used live**. Nothing was shown on screen, so the following are untested: the
menu-bar item and opening the panel under it, typing in the panel while another app stays active (the same
non-activating panel as the pill, so expected to behave like it), Return answering a question, closing on a click
outside, the marker following the cursor and gliding (the movement math is unit-tested; the windows are not), its
animations (drawn at fixed phases only), its stop button and the click-through during Wingman's own clicks, the
capture anchor keeping the panel and marker out of screen captures, and dark/light switching while running.

Engine changes behind the switch (fakes-only tests in `tests/test_modes.py`): `ActionRunner.mode`. Dry-run: every
guard runs, nothing is carried out, nothing is asked, the task ends at its first decision, no routine is written,
no saved skill or watcher runs, nothing is scored, credited or learned. Background: `Driver.background_only` drops
the foreground methods (real click, keys, wheel, select-all) and refuses what only they could do
(`refused="foreground"`, the brain is told why); apps and pages open with `open -g`; a covered window is only
warned about; a named window is not raised. Drive: unchanged.

Same day, after the owner's first two real runs with the new engine: the transcript was cleaned at the causes, and
reasoning added. One line per action (the cursor use is a suffix: the foreground policy's and the runner's lines go
to agent.log); the window title is re-read every pass and before the cursor is used (it named the tic-tac-toe tab
after it had navigated to humanbenchmark.com); the checker's evidence was cut at 300 characters mid-word ("... plus")
and printed twice, now kept whole in the record and said once in plain words; "coordinates need a screenshot; this
model has no vision" was false for a vision model on a look sent without a screenshot (`vision = "auto"`), and the
same coordinates passed later only because that later look happened to carry one: now the message says the look had
no screenshot and the next look carries one. Thinking models' thinking (Ollama `message.thinking`) is kept in
`Usage.thinking` and recorded. Tested with fakes (`tests/test_transcript.py`); not yet seen in a live run.

## 2026-12-17 (night): lessons grounded in the run, scoped to the site, and taken from what you say

Khang asked to see what Wingman has learned and where it is kept, and to teach it by voice while it works.
`~/.wingman/lessons.json` held 21 lessons: three about Notes filed under "python3", generic advice the engine already
enforces ("verify by reading the page", "take a screenshot", "prefer element ids"), advice against the design
("prefer a scripted skill", "read the game logic"), a false claim ("such pages only accept one trial per load";
humanbenchmark.com showed "Click to keep going"), and lessons from failed runs about a missing API key.

**Why "python3".** The Notes request was typed into Wingman's own panel. `aim()` would not target Wingman's pid, so
`target_pid` stayed empty and the first passes read the frontmost app, the panel (process python3). The work was
done by a routine in Notes, which makes no brain passes, and `Task.app` was the app most read by brain passes:
python3 (run `20261217-085356-…`: `target` python3, then Notes; both passes show `FRONTMOST APP: python3`). Now
the app is the one the session last announced as its target when that is not Wingman's own process, and passes
that read Wingman's own window are not counted.

**Changes** (`lessons.py`, `skill_driver.py`, `author.py`, `memory.py`, `cli.py`; session.py: three one-line
edits, passing the observation to `context`, the app name to `set_target`, and "remember …" with no task to
`SkillDriver.remember`).
- Lessons come from facts read off the run's actions (`lessons.derive_facts`): refused or failed then something else
  worked; the same action changed nothing twice; a popup choice; a point click where no element was listed; the
  verifier's quoted success text (verified successes only, no numbers, not the request's words or the window
  title). The deliberate model phrases them (`author.phrase_lessons`); each lesson is checked
  (`lessons.rejection`) and falls back to the fact's template. Each keeps its run id and events.
- Scope app + site (host from the address field, `*.ext` from a document title) + optional kind (not yet filled
  in). Prompts get the matching ones, told-by-you first, then most specific and most recently confirmed, ≤ 150
  tokens; the prompt cache is per app and site.
- Lifecycle: confirmed when seen again or shown in a verified success; retired when contradicted, shown only in 3
  failed runs, or unused 90 days; merged by word overlap ≥ 0.6, the model asked between 0.25 and 0.6. The old list
  format loads as unverified (failed-run ones retired).
- Told by you: every utterance during a task is a `utterance` event (text, seconds in, the last 3 actions, the check
  line); the deliberate model decides correction/tip vs steering (`author.told_lesson`), on its own thread and not
  stopped by the next instruction; "remember / note that / next time / from now on" needs no model. Saved with
  source `told`, logged as `📝 Noted for <site>: …` (`SkillDriver.last_noted`, `noted` event); what was done after
  it is added to the lesson's evidence when the task ends. Only a later told lesson on the same point (word overlap
  ≥ 0.5, the model asked from 0.25) or `--forget` removes one.
- `wingman lessons [--all] [--forget ID] [--path]`; `lessons.summary(home, include_all)` returns the same grouping
  for the UI; `SkillDriver.last_learned` lists what the last task added, confirmed and retired (also a `lessons`
  event).

**Real model, text only, no desktop** (qwen4-think as deliberate, qwen4 as triage):
- Phrasing, facts replayed from the two real runs of 12:35-12:41: the first prompt asked for quoted labels as written,
  and the model's double quotes inside JSON broke the reply (`"Medium` cut off, the win text dropped); with single
  quotes in the prompt and "a text that shows success is worth a note", both runs phrased every fact in both tries
  (0.8-2.5 s). One phrasing per try was rejected and its template used ("…clicked by coordinates…", "…clickable by
  element id": both engine advice taken from the refusal text in the events).
- Correction vs steering, 16 utterances (8 teach, 8 steer): qwen4 13 of 16, missing the three short ones ("don't
  click that", "use the search box instead", "that's wrong, the button is at the bottom"); qwen4-think 16 of 16 in
  three runs (0.7-4.8 s), so the deliberate model judges. Its first wording added reasons nobody gave ("since
  resetting locks in the current level"); with "add nothing: no reason, consequence or 'since …'" none did in two runs.
- Same-point / same-meaning, 6 pairs: 3 of 6 at first because qwen4-think answers `{"answer": "yes"}`; read as
  yes/no anywhere in the reply, 6 of 6.

**Not checked.** No real-desktop run: reading the host from a real Chrome/Safari/Firefox address field, whether
utterance lessons help a later run, the told-lesson judge racing the end of a task (then its "what came next"
evidence is missing), and whether the templates read well in real prompts. The proposed cleaned version of the
owner's file is in the scratchpad for review, not applied. Fakes only (see the test count in the commit).

## 2026-12-17 (night): a cloud advisor for when the local model is stuck, and later-state texts in routines

Khang decided to add a much stronger cloud model as an advisor (Anthropic, OpenAI, OpenRouter or Ollama Cloud; key
entered once in Settings, kept in the Keychain), and that it sees the whole screen by default.

**What was built** (`advisor.py`; `models.py`, `config.py`, `perception.py`, `skill_driver.py`; three small hooks in
`session.py`).
- Providers. `openrouter` (OpenAI-compatible at `https://openrouter.ai/api/v1`, `X-OpenRouter-Title: Wingman`;
  mid-stream errors arrive as a chunk with an `error` object, which the OpenAI parser already raised on) and
  `ollama-cloud` (`https://ollama.com/api/chat` with `Authorization: Bearer`, the documented direct route; no local
  daemon). Every cloud call is retried once on a transient failure (connection, 408/409/429/5xx/529, honouring
  `retry-after` up to 10 s); a local server's calls are not. Cloud errors are said plainly ("Anthropic rejected the API
  key (HTTP 401); check or replace it in Settings"; rate limit or spend cap; out of credits; unknown model; "cannot reach
  ollama.com (no network, or Ollama Cloud is down)"), and every `ModelError` is passed through `secrets.redact`.
  `ModelProfile.api_key()` falls back to the key saved in Settings for any role, not only the advisor. OpenAI's own API
  now gets `max_completion_tokens` (and no temperature for a profile with an effort) from the first call: the real
  calls showed two free 400s otherwise.
- Defaults, looked up today: `claude-opus-5-5` (Anthropic's models overview and the API skill), `gpt-6.3-astra`
  (developers.openai.com models page: the flagship, image input), `anthropic/claude-opus-5.5` (openrouter.ai/api/v1/models),
  `kimi-k3.1-pro` (ollama.com/api/show: vision and thinking). Effort "medium" for Anthropic and OpenAI.
- When it is called: the ladder's rethink rung (it replaces the local second opinion), then a take-over of up to 6
  passes with the same step protocol and guards, then stop ("The advisor could not do it either"); and the first
  program of a routine (the fast local coder repairs; two failed repairs go back to it). At most 10 calls per task.
  "ask" uses the runner's confirmation once per task; "never" never.
- What is sent: the screenshot from `screen_stream.grab_main_display()` (which leaves out Wingman's own panel and
  marker) or the target window, scaled to a 1568-px long edge: the largest image every current Claude model reads
  without resizing it (Anthropic vision docs: standard tier 1568 px; high-resolution tier 2576 px), about one image
  pixel per point on a 14" MacBook. Password fields: perception now reads `AXSubrole` for text fields, so native and web
  password inputs (role AXTextField, subrole AXSecureTextField) are marked `secure`; their value is replaced by bullets
  at the source and their rectangles are blacked out before scaling. Each call: one transcript line, an `advisor` record
  in run.jsonl (the whole text, no image bytes), the image saved as `advisor-NN-<purpose>.jpg`.
- Advice that led to a verified success is saved as a lesson (source `advisor`) through `LessonStore.add`.

**Real calls** (OpenAI key from the environment; no screenshot of the real desktop: a drawn 3024 x 1964 fake screen
with an "Export settings" dialog and a blue "Continue" button, sent at 1568 x 1018). Settings' test call: "OK" in
3.2 s (20 input, 4 output tokens). Advice call at low effort, streamed in 48 chunks, first text 2.3 s, done 3.1 s,
2,360 input and 51 output tokens. Its reply followed the format; its one point, (1021, 669) on the screenshot, converted
to (985, 645) screen points: the button's centre exactly. No Anthropic, OpenRouter or Ollama Cloud key was present, so
those three were not called (request shapes are from their docs and tested against fakes).

**Not verified:** a real stuck task; whether the local model follows the plan; the take-over driving a real app;
the advisor writing a real routine; the "ask" card in the popover; Keychain reads in the running app; a password
field read from a real app (the subrole read is untested on a real tree).

**Later-state texts no longer refuse a routine** (the owner's 12:41 run, `20261217-124154-…`, read from its
`routine_attempt` events: 4 of 8 attempts on humanbenchmark's reaction test were refused unrun for `w.find(text="Click
to start")`, "Too soon", "Wait", "Click to keep going": texts of later states of the page). `grounding.precheck` now
holds a program back only when none of the texts it looks for is on screen, in the request, in the scout's block, or
seen by an earlier run in the same `develop` call; then the coder is warned once and the same reply runs. Attempt 2 of
that run is a test fixture and is accepted. The same run's scout contributed nothing (both actions refused); its block
claimed "OBSERVED BY TRYING … facts" all the same. Now a scout whose actions were all refused or changed nothing gives
one line, "TRIED FIRST, NOTHING OBSERVED: …". Fakes only.

## 2026-12-17 (late): the panel on screen, a plain live log, a Settings window, keys in the Keychain

After the owner's first live use of the popover: "keep only what's necessary, the live logs should be human-readable,
more detailed logs in a log file", plus "our own Settings page" with model selectors and secure key fields.

**The see-through panel was NSWindowSharingNone, not a drawing fault.** The popover and the marker were created with
`setSharingType_(0)` so that Wingman's own captures would leave them out. That setting hides a window from every
capture, the owner's screenshots included: a screenshot of the panel's area shows whatever is under it (his terminal).
Shown on screen and captured by window id (`screencapture -l`), the same panel window alternated ReadOnly / None /
ReadOnly / None: captured, "could not create image from window", captured, "could not create image from window".
With sharing allowed, the on-screen capture matches the offscreen render. The fix keeps it out of Wingman's own
captures another way: `screen_stream.grab_main_display()` now leaves out everything at or above the capture anchor by
default (`OWN_UI_ANCHOR`, set by the popover), which also covers `perception.observe(vision=True)` and the advisor's
whole-screen capture (it calls `grab_main_display()`). Checked on screen through window metadata only: the panel and
both marker windows were on screen and none of them was in the window list below the anchor.

Also found from his run of 12:58 (`~/.wingman/runs/20261217-125829-…`): prefs had `"mode": "background"` (the
panel's default, never chosen), so the click the reaction test needed was refused ("needs your real cursor … Background
mode never uses them") and the task wandered until he pressed Esc. Cursor use is now a setting, "Use my cursor and
keyboard: When nothing else works (default) / Never", and dry run a checkbox. `Prefs.load` resets a saved
`"background"` once, with a line in the log saying so, and drops the old key on the next save. The app does this at its
next start; the file was not touched here.

**The main panel** now holds the header (marker, Wingman, state, a gear for Settings), the ask box and the task card
(title, clock, Stop, the live log, "Open log ↗"). Removed from it: the Dry-run / Background / Drive switch and its
caption, Recent (moved to Settings ▸ History, the last 25 tasks with a "Log" button each), the optional raw transcript
pane, the "Asked …" line that repeated the title, and the shine on the header mark.

**The live log is the timeline's own wording, made plain** (`timeline.py`; no AppKit): actions in the past tense by the
visible name of their target, web addresses without the scheme, a point as "a spot in the window"; refusals reworded
(`timeline.reason`; otherwise the clause before the first ";", since what follows is advice to the model); a
duration only for actions, plus live timers; identical lines collapsed ("Waited 1 s ×3", times added); a second
opinion, the advisor's call and advice, and a "Noted for <site>: …" lesson as one line each; a rejected key named
by provider, clicking it opens Settings; the result in up to two lines; every line may wrap to two lines.
The 12:58 run's events, replayed, live log versus agent.log:

```
live log (the card)                                               agent.log (the same run, after this change)
The task requires interacting with a human benchmark test…        🧭 steps: The task requires interacting with …
No Human Benchmark visible; need to open it                       💭 No Human Benchmark visible; … → next: …
✓ Opened humanbenchmark.com/tests/reactiontime          0.2 s     ▶ open https://www.humanbenchmark.com/tests/reactiontime  (2.4s)  → ok
                                                                  ⏱ pass 1: read 0.01 · first token 1.26 · … · total 3.28 s
✓ Clicked “Human Benchmark - Reaction Time Test”        0.1 s     ▶ click element [16]  (6.2s)  → ok
                                                                     (stopped the reply there: something new appeared on screen; looking again)
✗ Click a spot in the window  it had to see the screen first,     ▶ click (1334, 770)  (4.5s)  → not done: coordinates need a screenshot, and this
  so it looks again                                                 look had none; use an element id, or look again
✗ Click a spot in the window  it needs your cursor, and cursor    ▶ click (384, 203)  (3.7s)  → not done: that needs your real cursor or keyboard
  use is set to Never in Settings                                   (click by hid_click), and Background mode never uses them; …
✗ Didn't do it  the page changed while it was thinking               (not done: [16] Image "To get missing image descript…" moved since you looked)
✗ ▸ Checked: not done yet  A completed trial with an actual …     🔎 not done yet: A completed trial with an actual measured reaction time …
✓ Handing it to a routine                                         🤖 writing a routine (deep) for: …
✗ Stopped: you pressed Esc twice                                  stopped: you pressed Esc twice
```

Before, agent.log held every action twice ("▶ Click at 384, 203: not done, … · thought 3.7 s" and "▶ click (384, 203)
(3.7s) → not done: …"), and "↻ … looking again" next to "(stopped the reply there: …)". The plain line now goes only
to the screen and the terminal (`session._out`), the technical one only to agent.log (`detail`); a fake-session test
counts one "▶" line per action in agent.log.

**Settings window** (`live/settings_window.py`, view-model `settings_model.py`): Models (one menu per role, Everyday
brain / Careful brain / Coder / Advisor, listing config profiles, local Ollama models from `/api/tags` with size and
a vision hint, and cloud providers for the Advisor; a Test button per role: one tiny text-only call, plain result),
API keys, Advisor (on/off, when, what it sees, what leaves the Mac), Behaviour, Memory (lessons and skills with Forget),
History. The Careful brain and Coder chosen there are applied to the running session's clients at once
(`SettingsActions`); the Everyday brain reloads the brain as before. The advisor prefs are stored as `advisor_model`
("provider:model"), `advisor_when`, `advisor_view` and `advisor_enabled`, which the advisor engine reads at each
decision; its Test button calls `advisor.test_key`.

**Keys** (`secrets.py`): Keychain generic passwords, service "wingman", account = provider id, through
Security.framework with ctypes (`SecKeychainAddGenericPassword` / `FindGenericPassword` / `ItemModify…` /
`ItemDelete`), so a key never appears on a command line. `has()` asks for no data, so it never decrypts or prompts;
`get()` falls back to the provider's environment variable; `redact()` hides known keys, key-shaped tokens and auth
header values. Checked against the real login Keychain with one item of its own only (service "wingman-selftest"):
created, read back, updated, read back, deleted, gone; `security find-generic-password` saw it while it existed (no
secret printed) and not after. No other real item was created, read or deleted.

**What was shown on screen** (each window for under two seconds, captured by window id only; no input posted, no app
driven, no task run, no model or Ollama called, fake Keychain): the panel with the 12:58 run in dark and light, the
panel with a running task and with a question, the marker (mark and pill, Working and Waiting for you) beside the
panel, and all six Settings tabs in light and dark (`ui2/onscreen/` in the scratchpad). Fixed from looking at them:
the plain reasons were cut off at 360 pt (lines now wrap to two), "Use my cursor and keyboard" and the model menus
were cut off (the window is wider, labels shorter), "Needs a Anthropic". The first capture right after start failed
because the menu-bar item had no position before the run loop ran (frame 0, 0), so the panel opened off screen; a
real click needs the item to exist, so this affects only a script that opens the panel at once.
The marker shows only states that tell you something: it is hidden while idle; thinking looks like working (the
shimmer and the trail are gone); paused looks like waiting for you.

**Not verified:** a real task with the new panel (nothing was driven); typing into the panel and the gear and
right-click menu by hand; the Settings window's controls by hand (Save/Remove a key, Test against a real model, Forget,
Record…); a key rejected by a real provider showing its line; whether the advisor statement stays true if the advisor
engine changes what it sends; the Settings window in the model's screenshots (it is a normal window below the anchor,
so a screenshot taken while it is open shows it, password fields as dots). Fakes only for the tests.

## 2026-12-17 (night, later): long tasks that get better with time

Khang's goal: hours-long sessions ("play this RPG and work out the best way to grind") that improve. Built, all
general (no game logic in `src/`):

- **Notebook** (`notebook.py`, tiers in `lessons.py`, file `lessons.json` v3; v2 and the old list still load). Notes
  are a second tier of the lessons store, retrieved per pass by BM25 (k1 1.2, b 0.75) over text + tags + topic
  against window title, screen texts, check line, plan, request; told-by-you first; `notes_tokens` 400, `notes_max`
  12. Placed in the prompt's stable part, sticky (replaced when at least half of the new top 3 are not shown, at
  most every 3 passes, or at a checkpoint). Lessons pushed past the per-app cap of 30 become notes; 400 notes per
  place. `Ranker` protocol for a later embedding ranker. Retrieval over 400 notes: 0.47 ms; a place with no notes:
  0.08 ms.
- **Strategy pages** (`strategy.py`, `strategies.json`): versions with the tracked rate under each, automatic rollback
  (judged after 300 s of work, 15 % margin).
- **Tracked numbers** (`tracking.py`): element text or a window region; Apple Vision (VNRecognizeTextRequest through
  `objc.loadBundle`, no new dependency) reads regions and locates a label's line on a window capture; roll-overs,
  held jumps, unreadable streaks, stalls; `tracked.jsonl` in the run folder.
- **Ongoing tasks** (`live/ongoing.py`, triage `ongoing`/`minutes`): no verifier "done"; time limit; checkpoints
  (facts → notes, model summary/notes/confirm/retire/strategy, history compaction to 8 lines, log rotation,
  screenshot, atomic `ongoing.json`); live-log line "N min: R X/min, up from P. ..."; routine progress review by
  rate; ladder reset on progress; advisor budget per hour.
- **Surviving hours**: IOKit assertion per task (`live/keepawake.py`); retries with backoff and waiting for a local
  Ollama, then a long task pauses; any exception in a tick no longer kills the session thread; `wingman resume`,
  "resume" typed or the panel's Resume; caps on `recent` (400 → 200), requests (50), trace (2000), utterances (50),
  macro recording (25), notes shown (20 places), World trace/notes/scores (2000/500); "you took over for 40 s".
- **No readable elements**: per-pass canvas hint with held keys (`"hold"`, ≤ 3 s, key_down/sleep/key_up in the
  runner), `_wait_for_change` by pixels, identical actions with a visible effect not counted as circles in long
  tasks or on screenshot passes over a poor element list.
- **Bench `grind`** (`grind.html`, `grind.logic.js`, `score_grind`): four areas (Ridge best per minute, offered last;
  Cave tempting per fight, ruinous on HP), Hat (decoy) and Sword (×1.5 XP, ½ HP loss, ¾ fight time), faints, levels
  that empty the XP bar. Score: last-third vs first-third XP/min, best area found and its share, useful item bought.
  Simulated players (node, 3 s per decision, 30 min): stays put 47.1 → 47.5 XP/min (ratio 1.01); explores and settles
  149.7 → 212.2 (1.42), Ridge and Sword found.
- UI: Settings ▸ Memory per place (lessons, notes, strategy, Reset), tracked numbers; `wingman notebook`.

**Real-model checks** (qwen4 / qwen4-think in Ollama on this M3 Max; model calls only, synthetic screens; nothing
captured from or done to the desktop):

- *Notes vs action choice and time* (reactive qwen4, text only, 10 step scenarios, 2 of which need a note to be
  right, one run each at temperature 0): stable placement, warm pass, first action median 0.95 / 1.04 / 1.08 / 1.16 /
  1.13 s at 0 / 150 / 400 / 800 / 1,600 tokens of notes; right 6 / 7 / 10 / 7 / 9 of 10 (the note-dependent ones 0 / 0
  / 2 / 1 / 2 of 2). The misses at every size are mostly replies with a check line and no action (the session nudges
  and retries those), not wrong actions; no trend with size. The pass right after the notes change (prefix read
  again): 1.79 / 2.49 / 3.03 / 3.07 / 4.14 s. Per-pass placement: first action 1.00 / 1.17 / 1.72 / 2.27 / 3.23 s, right
  8 / 7 / 9 / 9 / 9. Hence notes in the stable part, sticky, 400 tokens by default. Ten scenarios per cell is small.
- *Triage of long tasks* (qwen4, 24 requests, 12 each way): first wording 22 / 24 (missed "farm gold for 30 minutes",
  took "reaction test until under 200 ms" as long), and called 9 of 12 long tasks "routine". With examples for both
  sides: 24 / 24; adding "a long task is steps" to the prompt broke whack-a-mole (→ steps), so that sentence was
  dropped and a code rule steps a long task the model calls routine unless the request reads as timed (the existing
  timed hint). Final: 23 / 24 (the reaction-until miss), 1.5 s median per call; on 7 timed / ordinary requests 6 / 7
  (whack, reaction, catch routine; tic-tac-toe, form steps; grind steps + long, 30 min); the miss, "write a script
  that renames these 150 rows" → steps, misses with the previous prompt too. The gate fires on 12 / 12 long and 6 / 12
  other requests (those cost the call, as any hint does).
- *Digit reader*: Apple Vision on synthetic crops (5 fonts, 10-24 px at 2x, some halved, 4 colour schemes, labels
  and separators): 120 / 120 and 30 / 30 right, median 25-26 ms (first call ~100 ms). qwen4 with the crop: 30 / 30,
  median 0.41 s. Vision chosen: same accuracy here, 16× faster, no model call. Vision locating "XP" / "Gold" on three
  synthetic grind windows (2x) and reading the region: 6 / 6, 230-540 ms per locate + read.
- *Tracking proposal* (qwen4-think): with the number in an element: XP, label "XP", 1.1 s. On a canvas screenshot:
  XP, Lv, Gold with the right labels but no box (3.9 s), so the region comes from Vision locating the label.
- *Checkpoint* (qwen4-think, 3 synthetic stretches of a grind session): JSON readable 3 / 3, 7.6-7.9 s; 9 of 9 notes
  kept by the citation check; strategies concrete (stalled → sample each untried area; improving → farm the Ridge,
  buy the Sword; enough gold → buy the Sword).
- *Clicks from a screenshot alone* (qwen4, the step prompt with the canvas hint and no elements, a 1200 x 800 pt
  window at 768 x 512 px): 24 / 24 point clicks inside the asked button (100-148 x 40 pt), median 7.8 pt off, max
  47.7; first action median 1.83 s.
- *Request to first action* (`e2e_first_action.py`, real session and qwen4, fake app; second of two runs): before
  1.61 / 1.38 / 1.57 s, after 1.64 / 1.39 / 1.58 s (Calculator / form / Wikipedia); instant requests 0.0 s both.
- *Keep awake*, real IOKit: the assertion shows in `pmset -g assertions` while held (4.7-5.9 ms to take), is gone after
  release, and gone after the process was killed without releasing.

**Not run on the real desktop**: any long task, the grind benchmark, a checkpoint against a real screen, Vision on a
real window capture, a real crash and resume, an Ollama restart mid-task, hours of uptime, the Settings Memory changes
on screen. Whether play improves over a real session is not known. Fakes only for the session tests (991 tests pass).

## 2026-12-17 (night): Return after typing into the address bar, and polite requests taken for questions

From a real run (14:44, "In Chrome, can you try navigating to the same human benchmark test and see if you can get
under 500 milliseconds?"). It ended "I could not find that by reading this page ... and would have to keep using
your cursor; it shows: "Back"; "Forward"; "Reload"; "Home"".

- *A request taken for a question.* Triage said "steps", but `is_question()` also said yes for any request ending in
  "?" or starting with "can/could/will/would". After two actions with the real cursor, the question rule stopped the
  task with what the page shows (the browser's toolbar, as the page had no web area). The same rule kept a done
  claim after "can you ... ?" from being checked. Now triage's verdict decides when there is one, and otherwise the
  triage gate's own reading (`author.asks_question`: polite openings stripped, then "what / how / is / tell me ...").
  "It shows" lists the page's texts, not the toolbar. Stripping "can you" also turned "can you check what time my
  flight is?" into steps: with fakes it ended "✅ already done: <the verifier's evidence>", the verifier having been
  told nothing was done yet. So finding something out reads as a question too: check / see / find / look up /
  figure out / work out followed by what, which, who, when, where, why, how, whether or if ("check if the build
  passed", but not "check the box" or "find the settings and open them"); such a request now reaches triage as "a
  question" and ends "✅ answered: <the answer>".
- *Return after typing a URL did not navigate.* Passes 8-10 set the URL into "Address and search bar" (`ax_value`)
  and posted Return to the pid; the bar kept the text, the page never changed, every action said "ok". Setting
  AXValue does not focus a field, and keys posted to the app go to its focused element: the page, after the user
  had taken over. Measured on a test Chrome of my own (own `--user-data-dir`, in the background, the user's app in
  front throughout; a local http server's log as the sign that Chrome requested the typed URL, since the title of a
  covered window lags): the page focused, then type + Return as before: 0 / 6 navigated; the same with Return aimed
  at the bar (focused first): 6 / 6; the bar already focused: 6 / 6. Through `ActionRunner` with real reads (type by
  element, then a bare `{"action": "key", "keys": "Return"}`): 6 / 6. Fix: a plain key (no modifier) right after a
  type is aimed at the field typed into, found again in the current read by role and label; anything else in
  between (a wait aside), another app, or a shortcut, and the key goes where the focus is, as before.
- *The agent's window over yours.* Making the field's window main (AXMain, AXRaise) for that key raised it over a
  window of the same Chrome you work in: two windows of the test Chrome, the "user" one in front, type + Return into
  the other's address bar: the agent's window ended on top and main 6 / 6, both with Chrome in the background and
  with Chrome the frontmost app (the front app itself never changed). AXConfirm on the address bar (no raise)
  returned success and navigated 0 / 6. Now the window that was main is put back right after the key
  (`keep_main`): navigated 6 / 6 and the user's window on top and main afterwards 6 / 6, in both cases; with no
  pause before putting it back also 6 / 6 (background). The agent's window is still in front for about 0.1 s.
  One rule for every key path: the backend has a single `key_target(t)` (make the window main, focus the element,
  put the previous main window back on exit), used by keys, typing by keys, select-all keys, scroll keys, a field
  clicked by focusing it, a web <select> chosen by typing, and the foreground lane (`foreground` puts the main
  window back too). Recheck, typing a URL by keys (`pid_keys`) into the agent's window, then Return: navigated 6 / 6
  with Chrome in the background and 6 / 6 frontmost; 0.6 s after typing, the user's window was on top, main and
  focused 6 / 6, and on top after Return 12 / 12. The window that was main is put back only if the agent's window
  is still main after the key: a window you chose meanwhile stays in front (fakes only).
- *Did the page change?* Not added as a check: on the covered test window Chrome's Reload button never showed
  "Stop" during a load, the bar kept focus after a navigation, and the title lagged by up to 3 s, so none of these
  tells a load from a no-op reliably.
- *Not changed: routing to `open_url`.* `open_url` runs `open <url>`: the default browser, a new tab, perhaps another
  browser or profile than the window being worked in. Typing into the address bar now navigates the tab in front, so
  no prompt change was made (none measured).
- *The URL.* The model guessed "/reaction/test"; the earlier run (12:58) had opened
  humanbenchmark.com/tests/reactiontime, but it was stopped with Esc Esc, so nothing was learned, and `wingman live`
  was restarted at 14:36, so triage had no previous request (`"previous": null`). lessons.json is still the legacy
  list: no lesson names the site, and none of the legacy lessons passes `prompt_eligible`, hence no LESSONS block.
- *Seen, not fixed:* after the first navigation the page had no web area in any later read (passes 4-11). The test
  window shows the same when covered (`page=False` after a navigation through the bar), the known behaviour of a
  covered Chrome window; whether the user's window was covered then is not known.

## 2026-12-17 (night): words while you speak, and log lines you can read

**Words while you speak.** Before, holding the talk key showed only "Listening" in the header and a red mic; the ask
box kept its placeholder, and the words appeared only as the card's title after release and Whisper. For a brain
that cannot hear audio, the partial audio sent every second was dropped (the early pass runs only for brains that
hear audio).

Measured with recorded phrases (`say -o`, five sentences, 4.3-7.0 s, 16 kHz), fed at real-time pace in 30 ms blocks
like the microphone (scratchpad `stt/bench.py`; the real LiveWords inside the real PushToTalk in `stt/e2e.py`):

| | first words shown | updates while speaking | final text after release | word error of the final text | CPU |
|---|---|---|---|---|---|
| Apple SFSpeechRecognizer, on-device, partial results | 0.55-0.78 s after speech starts (0.8-0.97 s after the press, end to end) | 3.1-3.9 a second, one word at a time | 0.04-0.07 s | 3.6% mean: "opened" for "open" (twice), "side" for "site" | ~0.07 CPU-s per second of speech, including the speech daemons; no GPU |
| Whisper large-v3-turbo on the growing audio, every 0.5 s | ~0.5 s, in chunks | 1.1-2.0 a second, whole phrases | 0.26 s | 0% | 250 ms of GPU per update: half the GPU while you talk, competing with the local brain |
| Same, every 1.0 s | ~0.75 s | 0.8-1.0 a second | 0.26 s | 0% | 250 ms of GPU each second |

One cold start of the Apple recogniser (the first use in a while) took 2.6 s to its first word; afterwards
0.8-0.97 s, also after 2 minutes idle. No permission prompt appeared: `SFSpeechRecognizer.authorizationStatus()` stays
"not determined" and on-device recognition still runs (macOS 27.2, from the terminal).

Chosen: Apple's recogniser for the words shown while you speak (word by word, nearly free, off the GPU), Whisper
for the request as before (it got every word right; Apple's errors change meaning). `live/dictation.py`: LiveWords
gets each push-to-talk block, so there is one microphone stream; `Dictation` (no AppKit) is what the box shows:
listening, partial words (whole words unchanged since the last update firm, the rest lighter), released (the last
words stay), final (Whisper's text, from a panel-only `heard` event), cleared when the request is taken. Words from
other threads are coalesced to the newest before the main thread draws them,
and the field is read-only meanwhile. The box grows with its text, typed or spoken, up to four lines (past that
its newest lines stay in view, after "…"), easing to each new height in 0.16 s with the card moving along with its
bottom edge, and shrinks back once the request is sent. A brain
that hears audio gets the live words as the card's title instead of "Listening". The recogniser is woken at launch
with half a second of silence. The early pass on partial audio is unchanged.

**Log lines cut off.** Three causes. The timeline cut the text itself: "Said:" at 80 characters, the result at 220,
the title at 60. The card allowed two lines for everything. And heights were measured with
`boundingRectWithSize` while the label draws with its cell's padding, so a text measured as four lines needed five,
and its last line was cut. Now the timeline keeps the words whole; a line wraps to two lines, what it said and the
result to four, and a click opens a cut-off line in full (the title: two lines, click for all); heights come from
the label's own cell (`drawing.text_height`), so each label is exactly as tall as it draws. Rendered offscreen
(window image, never shown): the 12:58-style run with long "Said:" and "Couldn't finish" lines, closed and opened,
dark and light; the ask box listening, partial, refined, two lines, four lines with the start cut, final,
submitted, and typed text over three lines.

Not verified: the live microphone (the recogniser was fed files), the panel on screen while you talk, and a real
`wingman live` with the new pieces.

## 2026-12-17 (night): cloud models in any role, and a model list Settings can edit

The Settings dropdown labelled the local Ollama's cloud tags as local: "deepseek-v3.1:671b-cloud (local, 0 MB)",
"qwen3-coder:480b-cloud (local, 0 MB)". The local Ollama 0.40.21's `/api/tags` says what they are: each has
`"remote_host": "https://ollama.com:443"`, a size of a few hundred bytes, and `capabilities` (`completion`, `tools`,
`thinking`; no `vision`). `ModelProfile.local` now calls such a tag (`…:cloud`, `…-cloud`) cloud: labels, the "Nothing
leaves it" line (now only for models that really run here), a cloud call's retry and error words, and no extra
prompt-prefix call (a cache on this Mac only).

**Ollama Cloud, checked with the saved key** (Keychain, never printed): `GET https://ollama.com/api/tags` with
`Authorization: Bearer <key>` returned 29 models, each with `capabilities`; 27 can answer a prompt (two are
`decision` classifiers). 18 read images (deepseek-v4.1-flash and two dated variants, gemma4:31b, glm-5.3-flash,
glm-5.4, hy4, inkling-2-small, kimi-k2.6, kimi-k2.7-code, kimi-k3, kimi-k3.1-pro, mimo-v2.6-flash, mimo-v2.6-pro,
minimax-m3, minimax-m3.1-flash, mistral-large-4, muse-spark-open); 9 are text only (beam, deepseek-v4-pro:0813, ergo,
glm-5.2, glm-5.3, gpt-oss:20b and 120b, nemotron-3-super and -ultra).

**No latency could be measured.** Three tiny calls through Settings' Test path (`/api/chat`, thinking off):
gemma4:31b and kimi-k2.6 with a 64 px red square, minimax-m3.1-flash text only. All three returned HTTP 402, "Add usage
credits or subscribe": the account behind the key has no credits. The two cloud tags pulled into the local Ollama
returned HTTP 410: both models were retired on 2026-07-15. Both errors are now said plainly ("Ollama Cloud says the
account is out of credits", "Ollama has retired the model …"). First-token latency for a cloud Everyday brain is
still to be measured once the account has credits.

## 2026-12-17 (night): skills are for where they were learned; routines only where needed; HTTPS trusts the Mac

**The run** (`runs/20261217-145643-can-you-try-to-navigate-in-chrome-a-new`): "navigate in Chrome a new tab to play
tic-tac-toe against an easy bot". Stepping reached playtictactoe.org; the step prompt offered `play_tictactoe_until_win`
(learned on data.bangtech.com, recorded with `app: ""` and only a window title, so the app filter let it through
everywhere). The brain called it; it found no 9-square board and gave up (0 actions). `_repair_saved` then repaired
it for 285 s: 6 routine attempts, 100+ clicks with the user's cursor on a board it could not read. The advisor's code
call failed with `CERTIFICATE_VERIFY_FAILED`: ollama.com is re-signed here by a corporate inspection CA the macOS
Keychain trusts and Python's bundled list does not (api.openai.com is not intercepted). The skill stayed at v1; its
failed run was counted (fail_streak 1).

**Changes.**
- A skill keeps its site (`Skill.site`: host, "*.ext", "" = the whole app, None = not recorded) and `Skill.fits(app,
  site, title)` decides where it is offered (step prompt), replayed (fast path; off its site it runs its kept setup,
  else is stepped) and run (`run_skill` refuses off-site: no run, no count, no repair). New routines and macros save
  the site (a routine's from its program's last read, so a task with no pass has one). Old skills: the site is read
  from the run logs at session start (tab title and address in the same step prompt; a title seen with one host at
  least twice and 80 % of its sightings; placeholders like "New Tab" never). On this Mac that gives
  `play_tictactoe_until_win` data.bangtech.com (titles compared without the browser's name, unread counts and
  Chrome's "High memory usage" note; the files backed up to `skills/.backup-<date>/` first; unchanged run logs not
  read again). Without that evidence they stay off every page with a site (a title can be shared by two sites).
  A skill whose window cannot be read does not run.
- Routines only in a task that needs one (`Task.realtime`: triaged "routine", or a saved routine replayed for its own
  request). `automate()` refuses otherwise; the ladder for a stepped task is advice (the cloud advisor when set up,
  else the local deliberate model), then a stop that says what it is stuck on, why it stopped, its last tries and
  the help it got. A saved routine that fails in a stepped task is not repaired. The brain's own `automate` line stays
  ("a timed task: it must react within a second", unchanged, so no prompt measurement was needed): with no triage
  yet it triages, and "steps" is told to carry on step by step. Removed: the unchanged-pass escalation
  (`UNCHANGED_PASSES`, `_unchanged_passes`).
- Every outbound HTTPS client verifies against the macOS trust store (`truststore`, `net.py`); a certificate failure
  is said as such and not retried. Checked against the real network: `GET https://ollama.com` 200 through `net.get`;
  Ollama Cloud `check_reachable` "ready"; a `complete()` got past TLS and was answered HTTP 402 (the account behind
  the saved key has no credits).

Not verified: a live `wingman live` run of the same request after these changes.

### The model list: edit, delete from disk, pull (2026-12-17, late night)

Real check with one tiny model only, all-minilm (46 MB, not on this Mac before): the registry's manifest
(`GET registry.ollama.ai/v2/library/all-minilm/manifests/latest`) gave 45,960,996 bytes, and an unknown tag a 404
("Ollama's library has no model …"). `ollama.com/search` is HTML and `ollama.com/api/search` a 404, so pulling takes
a typed tag. A pull stopped at about 30% returned "cancelled" in 2.5 s and the model was not listed; the next pull
resumed from 17 MB and finished in 3.3 s (13-23 MB/s), with its manifest under `manifests-v2/ollama.com/library/`
(Ollama 0.40 writes both `manifests/` and `manifests-v2/`). It is an embedding model (capabilities `["embedding"]`),
so the first version of the list left it out entirely; such models are now kept and listed under "Pulled into
Ollama, not in the list" with Add… off. `DELETE /api/delete` removed it and its four blobs; the other four models
were untouched.

## 2026-12-17 (night): watch how I do it, and the two prompts that word it (text only, real local model)

A demonstration ends in one call, `author.SHOWN_SYSTEM`: the recorded steps go in, a read-back for the user, one to
three lessons and a short task name come out. Every lesson must name something recorded (a label, a key combination,
an address typed into the address bar or reached), else the steps' own wording is used. A reply to the read-back with
no task running that starts like a correction is judged by `author.SHOWN_REPLY_SYSTEM` ("is it about the
demonstration?"). Checked with `qwen4:35b-a3b-q4_K_M` in Ollama, text only, on recorded demonstrations built by hand
(`Shown` steps); no desktop.

**Run 1, the literal steps, five demonstrations, both profiles.** `qwen4` (thinking off) 1.7-2.3 s a call, `qwen4-think`
(thinking "low") 1.9-2.6 s. Both named the steps exactly. The thinking profile first told one of the assistant's own
earlier actions ("Sign in with Google") as the user's; after the prompt marked that section "not the user's steps" it
did not again. Lessons dropped by the grounding check: one made only from the user's narration ("typing a date into the
box doesn't work"), and "press 'Escape' to finish editing" (a key on its own names nothing). A single-quoted key such
as 'Escape' had been rejected as engine advice; `lessons.rejection` now strips single-quoted labels too.

**Run 2, the redacted steps, four demonstrations and six replies, `qwen4-think`.** What was typed was given only as its
kind ("typed an email address into TextField 'Email'", "typed into a password field", "typed a card number into
TextField 'Card number'"). 1.7-5.4 s a call. No reply named a typed value or guessed one: "You clicked 'Use email
instead', typed an email address into 'Email', pressed 'Tab', typed into the password field and pressed 'Return',
landing on app.acme.io/dashboard." The reply judge was right on 6 of 6 (0.7-3.0 s): "no, I used the search box", "you
also have to press Enter at the end" and "not that one, the second Next button" were taken as about the demonstration;
"Actually, open my calendar", "no, now check my email" and "actually what time is it" as new requests. In the session
"you also have to press Enter" never reaches the judge: it does not start like a correction.

**Run 3, the two-state wording, four demonstrations, `qwen4-think`.** After the first entry an element is named only
when it is a control whose label was seen before, else by role and place ("the fourth Button from the top"), and
what changed is a kind only ("a new page opened", "the list grew"). 2.0-4.1 s a call; no rejected wording. It kept to
the record: "You clicked 'Use email instead', typed an email address into 'Email', pressed 'Tab', typed into a
password field and pressed 'Return', which opened a new page; then you clicked the first Link from the top." It never
guessed a name for an element given by its place (the "Billing" link clicked after entry stayed "the first Link").
One lesson added a reading of its own ("…opens a new page, which is the signed-in state").

**Not measured:** recording on the real desktop (the input watcher, secure input, the light Accessibility reads, the
page address read in Chrome, Safari, Firefox and Arc). One read-only timing: a light focus read of Chrome in front took
0.18 ms median, 0.88 ms p99 and 22 ms at worst in 200, which is what `LAG_S` (100 ms) is set from.

## 2026-12-17 (night): what is kept local stays local, whichever role a cloud model fills

An independent review found two leaks. The only guard had been `advisor.LocalKept`, which wrapped advisor clients and
dropped prompt lines that exactly matched a lesson kept local. (1) While the advisor drove the steps, the steps you
showed were cut to hosts first, so a "Rule: <lesson kept local>" line no longer matched and was sent. (2) Settings now
lets a cloud model fill every role, and those clients were never wrapped: a cloud Everyday or Careful brain got lessons
kept local, the steps you showed in full, and the demonstration's wording prompts.

Now the guard is where the prompt is built, not a filter on what is sent. `models.leaves_mac(client)` (the client's
profile is not `ModelProfile.local`; anything without a profile counts as leaving) is asked by every builder of the
client it builds for. Lessons are read only through `LessonStore.for_prompt(..., off_machine=)`,
`Notebook.retrieve(..., off_machine=)` (both keyword-only and required) and `lessons.Judge` (the same-meaning check
when a lesson is saved), which apply `Lesson.seen_by`: its cloud form when it has one (built from a whitelist, so a
lesson kept local may have one too), else nothing for a lesson kept local and the text for any other. The
steps you showed are read through `Task.shown_for(off_machine)` (the whitelist form, or nothing). The step prompt's
lessons and notes are cached per brain (the advisor taking over gets its own), the checkpoint picks its writer before
its notes, the coder's lessons are cloud forms when either coder leaves the Mac, and `author.understand_shown` and
`shown_reply` raise on a client that leaves it. `LocalKept`, `keep_out` and `LessonStore.cloud_forms` are gone.

What a model writes after reading something kept local is kept local too: `Retrieved.local` says whether a prompt got
any local entry, and a checkpoint whose prompt had one (or a local strategy page) writes its notes as local notes with
no cloud form, its strategy version as local (`strategy.Version.local`, left out of a cloud brain's prompt), and keeps
its own summary out of the step history and the task's ending. **Not covered:** a program a local coder writes after
reading a local lesson (saved as a skill), and the local step brain's own check lines and plan, which the advisor
reads as "what it tried". Fakes only (`tests/test_cloud_safety.py`).

**Correction: the real skill file was changed with no backup.** The first version of the site backfill (before it
made a backup) ran when `wingman live` started at 15:46 and rewrote `~/.wingman/skills/play_tictactoe_until_win.json`,
adding `"site": "data.bangtech.com"`. No copy of the file as it was exists (there is no `skills/.backup-*` folder; the
backup was added afterwards). Nothing else in the file was changed by the backfill. It can be undone by hand: delete
the `"site"` line (the skill then reads as one from before sites were recorded, and stays off browser pages until its
site is known again). Later runs have rewritten the file for their own records (16:29). The backfill now copies every
file it will change to `skills/.backup-<date>/` first, tested through the session start-up path.

## 2026-12-17 (night, later): one form of data

The local/cloud layer above is gone. Demonstrations now record nothing derived from what you typed, so there is one
form of every lesson, note, strategy page and skill, and a cloud model in any role gets what a local model in that
role gets: the request, the screen it works on, and the same lessons, notes, history and check lines. Removed:
`Lesson.local` and `Lesson.cloud`, `Lesson.seen_by`, `lessons.Judge`, the `off_machine` arguments of
`LessonStore.for_prompt`, `Notebook.retrieve` and `SkillStore.for_prompt`, `Task.shown_cloud` and `shown_for`,
`Retrieved.local`, `strategy.Version.local`, the checkpoint taint, `Task.local`, `Skill.local` and its gates,
`said_by`, `author.local_only` and `models.leaves_mac`. `settings_model.leaves_mac(profile, local)` is now only for the
labels and the "what leaves this Mac" notes, and it also reads Ollama's `remote_host` from `/api/tags`, so a cloud
model copied under another name (`ollama cp glm-4.6:cloud myglm`) is labelled cloud. A localhost proxy is labelled
local. Files that still have the old fields load (the fields are ignored), and each is copied to `.backup-<date>/`
(`~/.wingman/.backup-<date>/lessons.json`, `skills/.backup-<date>/`) before the first rewrite drops them
(`tests/test_old_data.py`).

## 2026-12-17 (night, later still): Phase 1, deletions

Removed what nothing on the product list needs, with its tests, commands, settings and README text: practice and
`w.score`; watchers and the "watch" triage kind (a request that starts "tell me when ..." now gets one plain line
that it is not supported yet, with no model call); the pill UI, `live --terminal` and `wingman chat`; the scout
(trying a routine's first actions) and its OBSERVED BY TRYING block; the whack, catch and random tic-tac-toe bench
tasks and the coder probes; the audio-hearing brain (`mlx-omni`, Qwen3-Omni) with its early passes, `{"heard"}` line
and short-utterance Whisper split; the `qwen3-vl-fast` profile; dead settings (kept loadable through
`config.RETIRED`); unused code. The CLI is `live`, `run`, `doctor` (`--models`), `bench` and `memory` (one view, plus
`forget` and `remove`); a long task is offered when `live` starts and never resumes by itself. `sims.py` is now a test
fixture (`tests/sims.py`). Source: 29,834 -> 26,038 lines (`find src -name '*.py' | xargs cat | wc -l`, counted on
the branch rebased onto Phase 0c). Tests: 1,393 -> 1,284. The two latency scripts are `scripts/e2e_first_action.py`
and `scripts/speech_first_action.py`.

**Speech before deleting the audio path** (real Whisper large-v3-turbo through `live/ears.py`, real Qwen4, the real
`LiveSession`, a fake app, speech synthesised with `say`): transcribing 1.0-3.8 s of speech takes 0.23-0.24 s warm
(0.30 s once, with the model in contention), under the 0.5 s bar, so the path that skipped transcription was not
worth keeping. Speech end -> first action, second runs, before (Phase 0b) / after: "In Calculator, work out 51 times
17" 1.85 / 1.85 s; "Search Wikipedia for Voyager 1" 1.83 / 1.85 s; "click Sign in" (instant) 0.24 / 0.25 s. No shipped
profile used the audio path, so for every shipped brain the speech path is the same code before and after.

**Request -> first action** (`e2e_first_action.py`, second runs, Phase 0b / after): Calculator 1.60 / 1.61 s, form
1.39 / 1.40 s, Wikipedia 1.56 / 1.55 s, instant requests 0 / 0 s. The step prompt is byte-for-byte the same as before
for every brain (checked against the old `live_system_prompt` and `LiveContext.render`).

## 2026-12-17 (night): watching a demonstration, attacked with keyless input (phase 0d)

From this round, the focus seen in a text field at any moment the recorder looks (an event or a window read, whoever
put it there) is an entry, and so are Return and the arrows with a field focused, the dictation key (Fn, the mic key),
a moment macOS switched the input watcher off, and input that came too fast to read; a listen-only input watcher means
no CLEAN state at all. The many-seed attacks now sit behind `@pytest.mark.fuzz`; one run (`uv run pytest -m fuzz`):
81 tests, all passing, 54 s.

The reviewer's own attack scripts (r6), run once against this code:
- **In-flight matrix** (`inflight_mp.py`, 15 entry kinds x 5 points of a window read x 40 seeds, each against a
  baseline: 3,000 cells). 0 leaks for key, Tab, click into a field, ⌘V, a Paste menu item, ⌘\, drag, secure input,
  undo, redo and a keyless change of a field's length. Arrow: 0 when the field keeps the focus while the arrow is
  read (82 of 200 when the fake moves the focus away before the arrow's own read, which a real arrow cannot do while
  it picks a suggestion). Documented limits, as expected: a same-length keyless replacement with the focus not seen in
  the field, 15 of 40 per point (the seeds whose focus leaves); text in an editor the fake does not mark as editable
  (no text role, nothing settable, no editable ancestor), 40 of 40; text present in a page's very first read with the
  focus not seen in a field, 21 of 40 at the read's start, 0 at the later points.
- **Keyless cases** (`keyless.py`): K1, K1b, K2, K2b, K2c, K4 (both), K6 (both), K7 and K8 no leak; K9 (an editor not
  marked editable) and K10 (a page's first read) leak, as documented.
- **Session level** (`sess_scan.py`, 30 seeds each, every file under the home, the logs, events and prompts): K1 0
  of 30 in five of six runs, 1 of 30 in one (the "leak" was a 3-character piece of a random 400-character text that
  matched the lessons file's own field names in a run whose baseline had written no lesson: a flaw of the baseline
  diff, not text from the screen); K6 0 of 30; typed keys during a read 0 of 30.
- **Typed or spoken "watch me"** (`typed_watchme.py`): typing it in Wingman's own panel no longer counts as typing
  just before, so both start the same way and name the same steps.

## 2026-12-17 (night, later still): Phase 1 follow-up: "wait" is the triage model's call, not the wording's

The no-model "tell me when ..." check refused ordinary requests ("tell me when my next meeting is", "remind me to
buy milk tomorrow", "notify me in Slack settings"). It is gone. Such wording now only brings in the triage call
(a new hint, "something to wait for"), and the reply's new kind "wait" (a request to be told, or to act, once
something that has not happened yet happens) is answered with the one plain line. The triage reply example now
shows only "kind" and "reason"; "ready", "setup", "ongoing" and "minutes" are given only when they apply. The
routine line names whack-a-mole: with the shorter example the model called it turn-based.

Triage on Qwen4 (local Ollama, no screen, `TASK:` only), the same code path as a session, before (Phase 1) / after:
the 15 standing cases 14/15 / 15/15 (the miss before was "Tell me when the download finishes", which had no kind to
go to); the 8 swallowed wordings as negatives (must not be "wait") 8/8 / 8/8; 4 real wait requests ("tell me when
the download finishes", "let me know when Sam replies", "notify me when the build turns green", "when a new email
from my boss arrives, open it") 0/4 / 4/4. Two earlier wordings of the prompt were 14/15 and 7/8 (whack-a-mole as
steps; "let me know when the store opens" as wait) until scheduled and usual times were named as "answer".

Latency, back to back under the shared model lock, Phase 1 / after. Request -> first action
(`scripts/e2e_first_action.py`, second runs): Calculator 1.97 / 2.11 s, form 2.06 / 2.07 s, Wikipedia 2.26 / 2.25 s,
instant 0 / 0 s (all about 0.4 s slower than the earlier Phase 1 numbers for both, the Mac being busier). Speech end
-> first action (`scripts/speech_first_action.py`, alternating): one round 1.96 / 2.09 s, 1.91 / 1.90 s and 0.25 /
0.25 s; the next round, with the GPU busy (Whisper 0.31 s instead of 0.23 s), 3.63 / 3.53 s, 3.45 / 3.31 s and
0.31 / 0.33 s. No change from this follow-up on either path: none of these requests hints at triage.

## 2026-12-17 (night, later still): watching a demonstration, Phase 0 close-out: what counts as dictation

The input watcher handed on every system-defined event (type 14) as dictation. macOS sends type 14 for mouse-button
changes (`NX_SUBTYPE_AUX_MOUSE_BUTTONS`, 7) and for volume, brightness and media keys (`NX_SUBTYPE_AUX_CONTROL_BUTTONS`,
8, with `data1 = (NX_KEYTYPE_* << 16) | (key state << 8)`), so an ordinary click could end the clean state. Based only
on Apple's headers in the Command Line Tools SDK, with no recording of real input and no posted input:
- `IOKit/hidsystem/ev_keymap.h` lists `NX_KEYTYPE_*` 0 to 23 and 25 (sound, brightness, caps lock, help, power,
  mute, arrows, num lock, contrast, launch panel, eject, mirror, play, next, previous, fast, rewind, illumination,
  menu): **no dictation key type**. `IOLLEvent.h`, `HIToolbox/Events.h` and `IOHIDUsageTables.h` have no dictation
  entry either (`kHIDUsage_Csmr_VoiceCommand` 0xCF is a HID usage, not an event the tap sees).
- So no type-14 event is dictation any more, and the tap no longer asks for them.
- `Events.h` gives `kVK_Function` = 0x3F (63), and `IOLLEvent.h` `NX_SECONDARYFNMASK` = 0x800000
  (`kCGEventFlagMaskSecondaryFn`). Fn and Globe are the same key code on keyboards with Globe.
- Dictation now means Fn pressed twice within 1 s with no other key, modifier or click between (macOS's default
  shortcut). A lone Fn or Globe, Fn with an arrow, and a slow second press do not count. Globe pressed twice does
  count; it cannot be told apart from Fn twice at the tap.
- Not seen as dictation: another dictation shortcut, and the mic key on newer keyboards (thought to arrive as an
  ordinary key event, key code 176, which is not in the headers). What either puts in a field still counts as an
  entry through the focus seen in a field or a changed character count.

Hand checks for Khang on the real Mac, not done here: (1) Fn twice starts dictation and the watch turns after-entry;
(2) a single click, a volume key and a brightness key leave it clean; (3) what the mic key sends (a key event, key
code 176, or something else), and whether macOS's double-press window is inside 1 s.

## 2026-12-17 (night, later still): Phase 2 S1, the Reactive model (fast) on the bench reaction page, key lane

One engine loop (`live/engine.py`) with the model behind one interface (`Brain`: `open(emit)`, `observe(obs)`,
`inflight()`, `close()`, events at any time: action, say, propose_done; an optional per-frame `watch`). Frames come
from the in-process capture of the working window only (`WindowFrames`: `pixels.window_image` by window id, at 1 px
per point, under the capture lock), on whichever display it is on. Every action goes through `ActionRunner`. Two
Reactive models: `LocalReactive` (mlx-vlm in Wingman's process, 256 px of the whole window, the instruction's tokens
cached, a fresh request per frame) and `OpenAIReactive` (gpt-4.1-mini, streamed Chat Completions over one keep-alive
client, the changed region at 128 px, acts on the first word, metered from the usage that ends the stream).
`wingman run|live --brain fast`, `--reactive-model holo|lfm|openai`.

**Setup.** `scripts/reactive_bench.py`: the bench page (`reaction.html`, which now also takes Space or Return) in a
Chrome of its own (separate `--user-data-dir`, launched with `open -g`, closed by the pid it started), 20 trials per
row, keys posted to that Chrome's pid (the background key lane: `via: "key"` in every trial report; his cursor was
not touched). Window: 560 x 470 at the bottom-right corner of the secondary display, pushed past the edge with
Accessibility so about 140 x 110 pt showed; it stayed above his Chrome there (`covered_at_start: false`) and the
front app stayed Terminal. Chrome would not start smaller than 500 x 375 or off screen, and
`--force-device-scale-factor` made its window capture black. Frames were live: 18.4 frames/s considered, 32-56
changed frames per run, and the saved frames show Start, Wait, GO and a false-start message. M3 Max, the 35B not
loaded during these rows. rt = the page's own number (keydown minus the moment the text became GO).

| Reactive model | gating | in flight | rt p50 / p90 ms | false starts | misses >1.5 s | decision p50 / p95 ms | answered/s | cost |
|---|---|---|---|---|---|---|---|---|
| Holo-3.1-4B (local) | off | 1 | 329 / 556 | 0 | 1 | 170 / 387 | 4.2 | 0 |
| Holo-3.1-4B | on | 1 | 233 / 385 | 0 | 0 | 169 / 434 | 1.5 | 0 |
| LFM2.5-VL-450M (local) | off | 1 | 190 / 297 | 0 | 0 | 52 / 183 | 5.8 | 0 |
| LFM2.5-VL-450M | on | 1 | 123 / 225 | 0 | 0 | 50 / 189 | 1.6 | 0 |
| gpt-4.1-mini | off | 1 | 625 / 906 | 2 | 0 | 425 / 689 | 2.0 | $0.00021/trial, $0.25/h |
| gpt-4.1-mini | off | 2 | 726 / 895 | 0 | 0 | 467 / 691 | 3.3 | $0.00035/trial, $0.42/h |
| gpt-4.1-mini | off | 3 | 621 / 715 | 0 | 0 | 488 / 702 | 4.6 | $0.00046/trial, $0.57/h |

The hosted synthetic numbers for gpt-4.1-mini were 859/1013 ms at 1 in flight and 656/778 at 3. The 3-in-flight row
ran with the soft target raised to $2/h: at the default $0.50/h it drops to 1 in flight. Not run (the owner asked for
no more windows on his screen): gpt-4.1-mini with gating on, with a 64 px crop, and at 3 in flight with the default
soft target.

**Where the time goes** (medians, ms): Holo, gating off: GO to the frame that is sent 122 (waiting for the running
request, plus the frame period), capture to send 4, send to answer 171, answer to key 0.1, key to the page's handler
2. LFM, gating off: 111 / 4 / 50 / 0.1 / 2: the 8 Hz polling cap (`reactive_max_hz`), not the model, holds it back.
gpt-4.1-mini, 1 in flight: 194 / 4 / 427 / 0.1 / 2. Answer to key was 26-28 ms until the engine was woken by the
model's event instead of the next frame. Gating helps because the GPU is idle when GO arrives (Holo 329 -> 233,
LFM 190 -> 123); the reviewer saw the same on synthetic frames. Holo's decisions on real 256 x 215 frames take
166-170 ms where synthetic frames took 111-141. With gating on, an unchanged frame is still asked about once a second:
without that a wrong "wait" on a static GO was never revisited (2 trials in 150 s).

**Cold connection.** The first OpenAI call (TLS handshake) took 0.93 s; the warm ones 0.38-0.49 s. The connections
are warmed when the model opens, before any frame (one per request that may be in flight).

**The request's wording matters, per model** (rendered and captured frames of this page). The fixed instruction is
"Look at the screen. {request}. Reply with exactly one word: `press` or `wait`." ("`press` to press space now,
otherwise `wait`" missed every GO on Holo.) Holo got Start, GO and Wait right with "press when the big button shows
Start or GO; wait while it shows Wait" (Start 3/3, GO 11/11, Wait 0/30 pressed) and missed GO entirely with two other
wordings; LFM got "press only when the big button is green (GO) or grey (Start); wait while it is red (Wait)" right
(GO 10/11) and missed every GO with Holo's wording. gpt-4.1-mini was right with LFM's wording at 128 and 64 px
and wrong on 3 of 8 at 96 px (one sample each: the smallest size that stays correct is not settled). The bench rows
used each local model's own wording, and LFM's for OpenAI.

**No action results by default.** A "Last: Pressed space: ok" line after the image made LFM press on red frames
(6 of 15) and, in a real run, press twice per GO (9 false starts in 8 trials). `reactive_results` is 0; with "Already
done: ..." wording neither model pressed on red, but Holo then missed GO on one of the two samples.

**Under the 35B** (saved real frames, no window; both local models and Qwen4 35B loaded): free memory 81 % before,
22 % with all three; Ollama kept the 35B loaded (22 GB, 100 % GPU) and a qwen4 call answered before and after.
Decision p50 / p95 idle vs while the 35B generates: Holo 166 / 382 vs 187 / 373 ms, LFM 50 / 156 vs 60 / 139 ms.
The other way round costs more: the 35B streamed about 10 lines a second while a Reactive model ran back to back
(about 80 tokens/s alone).

**Spend and privacy.** Every OpenAI call is metered at list price ($0.40 / $0.10 cached / $1.60 per million tokens,
developers.openai.com/api/docs/pricing, read 2026-12-17): about 87 input tokens and 1 output token per frame at
128 px. The TLS check (certifi's public roots vs the Mac's store) passed for api.openai.com. Password fields are
blacked out before a frame is sent, and nothing is sent without a read of the window from the last 3 s.
(macOS's secure-input flag is not used: Terminal's Secure Keyboard Entry keeps it on with no password field in the
window, and it blocked every frame.) Development spend on the OpenAI key for S1: $0.023.

**Other numbers.** CPU of the whole Wingman process during a run: 10-25 % of one core (capture at 20 frames/s, the
grid print of each frame, the window read once a second). Request -> first action on the step path, unchanged
(`scripts/e2e_first_action.py`, the base commit and S1 alternated, second runs): Calculator 1.95 / 1.96 s, form 1.70
/ 1.67 s, Wikipedia 1.93 / 1.96 s, instant 0 / 0 s (all about 0.35 s slower than the earlier 1.6/1.4/1.55 for both:
the 35B was loaded with a 262,144-token context). mlx-vlm 0.8.5 is an optional extra (`fast-local`): 36 more packages
(transformers, datasets, pandas, pyarrow, opencv, fastapi, ...), +0.4 GB in the venv.

## 2026-12-17 (night, later still): S1 review fixes, the local model offline for real, and which replies are dropped

The S1 review's first items, fixed and tested with fakes (`tests/test_engine.py`): the local Reactive model loads its
folder from the Hugging Face cache with `HF_HUB_OFFLINE` set before any Hugging Face import; a key is pressed only
while the app's focused window is the watched one, and never when the task does not know its window; replies of
another run are dropped; only what the prompt offered is acted on; the real cursor waits while you use it and is
given back on any input.

**Offline, for real.** One warm load of `LocalReactive("holo")` (Holo-3.1-4B-4bit, mlx-vlm 0.8.5) in a process whose
`socket.socket.connect`, `socket.create_connection` and `getaddrinfo` refuse and list every non-loopback address,
then one decision on a saved 256 px frame of the bench page. This code: warm 5.7 s, decision 153 ms, loaded fully
offline: yes, blocked connection attempts: none. The same script on the S1 code (`ec7c75f`): blocked attempt
`('huggingface.co', 443)` (its `load(repo)` asked about the repo; the load then fell back to the cache).

**Which replies are dropped.** In the seconds after an action (a timed phase) a reply is dropped when the window has
visibly changed since the frame it decided on (the same grid print as the frame diff; a GO that went back to Wait),
or when it is older than `reactive_max_age` (0.3 s) or twice the model's median decision time, whichever is longer
(gpt-4.1-mini's ~450 ms decisions give 0.9 s). At any time a reply about a frame older than one whose reply was
already handled, or from before the last action, is dropped. Frame differences are only used to reject a decision,
never to make one. The end record has `dropped` by reason (`stale`, `changed`, `old`, `out of order`, `other run`,
`stopping`), and `scripts/reactive_bench.py` reports it next to each row's reaction numbers. The S1 bench rows above
were measured before these rules; not rerun.

## 2026-12-17 (night, later still): Phase 2 Track C, hands and network hygiene

All fakes: no window shown, his cursor not used, no desktop runs. The only cloud contact was one TLS handshake with
api.openai.com (allowed): not inspected on this network, which matches what S1 found.

- *Typing into Chrome's address field* (`175909`, `180233`: "could not type: no method applies", 9 times). The field
  completes the typed text inline ("humanbenchmark.com/reaction" reads back as ".../reaction/test"). Each read-back
  mismatch was saved as "this method is broken in Chrome" (`runner._typed_check` → `mark_failed`): hid_select_all at
  `175909:10`, then select_all_keys (the doubled URL at `:44`), then ax_value (`:49`). After that set_text had nothing
  left to try. Return was also pressed before the read-back, so the completed address was the one opened. It was not
  the key_target / main-window change. Fix: the suggestion after the typed text is removed with Delete and the field
  read again; Return comes after the check; a method seen failing is tried last, never dropped (background before
  his keyboard); a mismatch is saved only after two in a row. The test drives the real path, ActionRunner →
  MacExecutor → lanes.Driver, with a fake Accessibility backend that completes inline the way the omnibox does.
- *Human-verification checks* (`180233:100`: the brain clicked "Verify you are human"). `safety.human_check` matches
  on the target's frame (the address of the web area it is in: challenges.cloudflare.com, hcaptcha.com,
  google.com/recaptcha, recaptcha.net, arkoselabs.com, funcaptcha.com, captcha-delivery.com, px-cloud.net), on its
  words ("verify you are human", "I'm not a robot", captcha) and on a checkbox about being human or a robot. The
  runner refuses it for every brain and says one line, "That is a human-verification check (…): those are for you.
  Please do it yourself, then tell me to carry on.", then calls `runner.stop`. The session still has to wire
  `runner.stop` to end the task (asked of wingman-s2). Until then the brain is told to stop and ask.
- *Leaving the site after a click.* After a click in a browser the runner remembers the site; the next read (the next
  action, or `runner.notice(read)` if a loop calls it on every read) on another site gets one "↩️" line and Back
  (cmd+[). The action planned on the wrong page does not run. open_url / open_app count as going there on purpose.
  A link with no label is never clicked by its id, only by a position given on purpose.
- *Advisor key refused.* An HTTP 401/403 (now carried as `ModelError.status`) switches the advisor off for the
  session, with one line pointing to Settings ▸ API keys. It comes back once a different key is saved. Keys saved in
  Settings now win over environment variables (`ModelProfile.api_key`).
- *Cloud contact only on his action.* Add model… / Edit and picking a provider read no list; the List models button
  does. Opening Settings reads only this Mac's Ollama tags. The per-cloud-tag `/api/show`, which the local Ollama
  relays to ollama.com, now runs only on List models. Whisper loads from the Hugging Face cache by path with
  HF_HUB_OFFLINE=1 once the model is cached (mlx_whisper used to ask huggingface.co at every start); doctor says the
  cache path or that the model is not cached.
- *Inspected connections* (this work laptop's proxy re-signs openrouter.ai and ollama.com; api.openai.com is not
  re-signed). `net.inspection(host)`: two TLS handshakes, one against certifi's roots and one against the Mac's
  store if the first fails, no request and no key. Done once per host per session. Doctor checks each provider in
  use or with a saved key. Settings' key and model rows show only what the session already found and never check
  anything themselves. The live log says it once per host before the first send. Line: "Connections to openrouter.ai
  are inspected on this network: your key and what you send are visible to it." Tested against a TLS server on this
  machine with fake chains (tests/data/tls: a fake proxy root, a fake public root, an untrusted one); conftest
  refuses a test handshake with any non-local host. `doctor --get-reactive-model` now runs the check for
  huggingface.co first, sends no token and accepts only holo / lfm.
- *hidden_providers* (prefs.json, default empty): those providers are left out of Add model, the Advisor menu and
  doctor's checks. His prefs.json was not edited.

Tests: 1317 → 1353 passing (1 skipped). Not checked: a real Chrome omnibox (the Delete after an inline suggestion),
real iframe addresses for Turnstile / hCaptcha through `perception._web_area_above`, and the Settings sheet on
screen.

## 2026-12-17 (night, later still): Phase 2 Track B, the face: one event stream, two renderers

The panel and `agent.log` are now two renderers of the engine's one event stream (`live/events.py`, Track A's
schema): `live/face.py` turns events into the panel's header, task card and flow (no AppKit), `live/log_text.py`
writes the same events to `agent.log` as readable text (with timings, the acting model, lane and method, and every
model call's reply and reasoning), and `log_text.Renderers` fans one event out to both. `live/timeline.py` (the old
view-model fed by log lines, status details and legacy records) is gone; its plain-word helpers are in
`live/words.py`. The panel shows only what an event carries: the acting model chip (from `model`), Now and Next as
written (from `thought`), actions in plain verbs with repeats grouped and causes, a box per non-acting model call
with role, model, cloud mark, measured seconds, conclusion and reasoning, his input as bubbles, and the ending whole.

**Bounded growth** (fakes): 3,000 actions over three checkpoints with 50 live rows leave 50 rows and 3 summary lines,
and the summaries' counts plus the rows add up to 3,000; 200 checkpoints keep at most 24 summary lines.
**Coalescing:** 51 events from another thread schedule one main-thread call, which applies all 51 and draws once
(drawing at most every 0.1 s). **Click-through:** order on -> click -> off, also when the action raises, never for
background-lane work (fakes of the executor's `set_foreground_hooks` bracket, Track C's commit 0769926; on this
branch alone the live app's hook is a no-op until that lands).

**Renders**, offscreen only (the window drawn into a bitmap, never ordered front; `scripts/render_panel.py`): an
ordinary task, a stuck task with the helper's box opened, a long task after three checkpoints (detached, 520 x 860),
a demonstration with its read-back, and a failure ending, in both themes. Fixed from the first renders: the clock was
cut to "30:…" past ten minutes, the acting-model tag sat under the overlay scroller, and a half-scrolled row showed
cut just under Now and Next (the flow now starts at a whole row, and rows scrolled above its top edge fade out).

**Not verified:** anything on screen (dragging the header, resizing from the edges, the chip's menu, the restored
frame on a second display, click-through with real windows); the engine's own publishing (Track A's engine attaches
with `session.events.sink`, which app.py sets when the session has it); the demonstration read-back is tagged
"read-back" with Track A's `as_role` (engine.Metered, not on this branch yet; a fake checks the tag). Tests: 1,318 -> 1,316 selected (the
timeline's 28 and the old per-execute click-through test went; 16 for the face and the log, 4 for click-through,
7 more for the panel offscreen). UI source (timeline, popover, drawing, marker -> face, log_text, words, popover,
drawing, marker, click_through): 2,458 -> 2,835 lines, the agent.log renderer included.

## 2026-12-18: Track B brought onto the unified engine; last night's panel problems checked against the new panel

`wip/face-panel` (one commit on the old base) merged with main. The panel and `agent.log` render the engine's typed
stream: app.py passes `Renderers.publish` as the Engine's `sink`, turns the engine's own agent.log writing off, and
sends the lines no event carries (the engine's detail lines, and notices such as a pause or using your cursor) to
`LogFile.note`, so agent.log loses nothing. Click-through stays on the executor's foreground hooks (every real-cursor
action, the Reactive Model's too), and switches only the panel and the marker's pill, each through
`own_windows.set_passive`, as main's real-cursor rules expect (Settings or a dialog under a click still refuses it).

Last night's screenshots (`eval/results/2026-12-18-uat-1/shots/`, old panel) against the new one, fakes and offscreen
renders (`docs/panel/`, `scripts/render_panel.py`):
- "Next" cut with "…": Now, Next, check lines, actions, causes and call conclusions are never cut (they wrap).
- "Said:" and "Answered:" repeating one line: the ending's sentence is shown once. What it said just before (an
  answer, a read-back) and a refusal that ended the task (a human check) are folded into the ending; the outcome's
  own word is not repeated ("Answered: answered: …", "Stopped: stopped: …", "Waiting for your answer: waiting for your
  answer" are gone). The newest check line is the card's Now, not a second row (the engine sends `now` = the line).
- The last task's context in the next task: each event carries its task's number and the card takes only its own.
  Two real leaks found in the stream: the next task's `run_dir` arrives before its `task_start` (the old card's
  "Open log" was repointed to the new folder), and late `learned` lines. The words "Calculator result shown, but app
  is Chrome" were the model's own first check line (the previous task's ending is in its prompt on purpose, for "try
  again"): the panel shows it as written.
- "Done" as an element dump: when the result is a dump, the ending reads as the working model's own claim that it
  was done ("Done: Calculator shows 1,813 for 37×49."), or the dump made readable ("“Input” shows 1,813"), and
  "▸ Show what the check saw" opens the evidence as written. The same for a call box's JSON reply.
- The read-back: its box says "Read-back"; a "watch me" with no task running now publishes its own `task_start` and
  `task_end` (it had none, so its read-back, steps and ending never reached a card). The skill-naming call right after
  it is the Planner's and is labelled so.

Renders looked at, and fixed after looking: the model chip was cut ("gpt-4.1-mini · …") next to "Waiting for you"
(the name "Wingman" now gives way); a call's duration split over two lines ("3.3 / s"); boxes and bubbles ran under
the overlay scroller; an action interrupted by Stop kept its present tense ("Clicking “Clear”" with ✗); a failed task
said "Error" in the header and a stopped one was tinted as a failure.
