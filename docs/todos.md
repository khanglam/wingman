# To do: bugs and enhancements

A running log of bugs found in real runs and ideas to improve Wingman. `docs/experiments.md` stays the record of
what was tried and measured; this file is what is still open.

Every entry gives:
- **Seen:** the date and the run folder(s) under `~/.wingman/runs/`
- **Context:** what was asked and the setup at the time
- **Evidence:** log lines quoted as printed (`agent.log`, the terminal), or a file
- **Cause:** where in the code, when known; "not yet confirmed" otherwise
- **Fix:** at the cause, not the symptom
- **Status:** open, workaround, handed to Fable, done

Newest first within each section. Items handed to the Fable session's phase plan are listed at the end with a
pointer only.

---

## Bugs

### High

#### B1. Two monitors: every full-screen capture sees only the main display

- **Seen:** 2026-12-17 · `20261217-190513-go-ahead-and-try-again-now-i-just-switch`,
  `20261217-180233-you-did-it-but-i-think-you-wrote-a-scrip`, `20261217-175909-chrome-and-open-a-new-tab-for-a-human-be`
- **Context:** Human Benchmark reaction test in Chrome. Khang was typing in Terminal at the same time. Display
  layout read with Quartz at the time:
  ```
  display 1 MAIN    0 0 1728 1117        Terminal       0   33 1729 1074
  display 4 second  1728 -84 1920 1080   Google Chrome  1728 -54 1920 1050
  ```
- **Evidence:** the brain, looking at what it was given, kept describing Terminal:
  ```
  190513 agent.log:165  💭 Terminal in front, not the reaction test page → next: Switch to Chrome, reload ...
  180233 agent.log:93   💭 Screen shows terminal, not the reaction time test page → next: Navigate to humanbenchmark.com ...
  175909 agent.log:42   💭 Screen shows terminal, not the reaction test page → next: Click the address bar, type the URL ...
  ```
  In 180233 the very next action, planned on that wrong picture, was a click that left the test and ended on an
  ad page and a Cloudflare check (see B6):
  ```
  agent.log:93  💭 Screen shows terminal, not the reaction time test page → next: Navigate to humanbenchmark.com ...
  agent.log:94  ▶ click element [13]  (2.5s)  → ok
  agent.log:97  💭 Cloudflare check in progress, need to wait → ...
  ```
- **Cause:** `screen_stream.grab_main_display()` (`screen_stream.py:127`) captures `CGMainDisplayID()` only. It
  feeds:
  - the screen stream (`ScreenStream._grab`, `screen_stream.py:46`), used for the brain's screenshot whenever the
    target app is frontmost (`session._screenshot`, `session.py:1371`), so with Chrome in front on display 4 the
    brain gets display 1 = Terminal;
  - the advisor's "whole screen" view (`advisor.capture_screen`, `advisor.py:248`), so the advisor never sees the
    target app (B2);
  - change detection ("something new appeared on screen; looking again"), which compares pixels of the wrong
    display (Terminal scrolling Wingman's own log).

  Not yet confirmed: a click by position planned on a main-display screenshot maps to main-display coordinates
  and would land on Terminal.
- **Fix:** capture the target window whenever the target pid is known, frontmost or not; when the screen is really
  needed, capture the display that holds the target window and map clicks with that display's origin; run change
  detection on that display.
- **Status:** open; Fable (2026-12-17) asked the building session to fix it in Phase 2 S1's capture path, since
  every brain depends on frames of the right window on the right display. Workaround: keep the window Wingman works
  in on the display with the menu bar (or make the external monitor the main display in System Settings → Displays
  → Arrange).

#### B2. The advisor's "whole screen" view sends whatever is on the main display

- **Seen:** 2026-12-17 · `20261217-190513-go-ahead-and-try-again-now-i-just-switch`
- **Context:** stuck on the reaction test, it asked the advisor (OpenAI `gpt-6.2-sol`). prefs:
  `"advisor_view": "screen"`. Terminal (this Claude Code session) filled the main display; Chrome was on the second
  one (B1).
- **Evidence:**
  ```
  agent.log:40  🧭 Asked the advisor (OpenAI gpt-6.2-sol) for advice: sent a screenshot of the whole screen and the window's text
  agent.log:41  💡 advisor: The Terminal shows that switching the Careful brain or Coder can save the new model without
                activating it in the running session; Wingman Live needs a one-time restart to load the fix, while the…
  ```
  The image sent is saved in the run folder: `advisor-01-advice.jpg`. It shows Claude Code's reply about the
  Settings fix, a code diff, the tab names of the other Claude sessions and the cost line. No keys or passwords
  are visible. It went to OpenAI.
- **Cause:** `advisor.capture_screen` (`advisor.py:248`) with `view == "screen"` grabs the main display;
  only the target window is captured with `view == "window"`.
- **Fix:** default the advisor to the target window. If a wider view is ever kept, it must be the display holding
  the target window with other apps' windows masked, and the Settings text must say it can include other apps.
- **Status:** open. Quick relief: switch Settings → Advisor → what it sees to the window.

#### B3. Chrome's address-bar autocomplete poisons the typing methods, and it is saved to disk

- **Seen:** 2026-12-17 · `20261217-175909-chrome-and-open-a-new-tab-for-a-human-be`,
  `20261217-180233-you-did-it-but-i-think-you-wrote-a-scrip`, `20261217-190808-what-was-your-best-time-what-do-you-thin`
- **Context:** opening humanbenchmark.com by typing into Chrome's address bar. Chrome's history held
  `humanbenchmark.com/reaction/test`.
- **Evidence:**
  ```
  175909 agent.log:11  ▶ type 'humanbenchmark.com/reaction' into element [12]  (2.1s)  → typed, but the field still shows 'humanbenchmark.com/reaction/test'
  175909 agent.log:44  ▶ type 'https://humanbenchmark.com/reaction' into element [13]  (2.3s)  → typed, but the field still shows 'https://humanbenchmark.com/reactionhttps://humanbenchmark.c…'
  175909 agent.log:49  ▶ type 'https://humanbenchmark.com/reaction' into element [8]  (2.6s)  → typed, but the field still shows 'https://humanbenchmark.com/reaction/test'
  175909 agent.log:54  ▶ type 'https://humanbenchmark.com/reaction' into element [10]  (2.6s)  → error: could not type: no method applies
  180233 agent.log:108 ▶ type 'humanbenchmark.com' into element [13]  (1.6s)  → error: could not type: no method applies
  ```
  "no method applies" appears 7 times in 180233 alone. Each Enter after an autocompleted field loaded the 404 page
  `humanbenchmark.com/reaction/test`. Saved state, `~/.wingman/capabilities.json`, entry `com.google.Chrome`:
  ```
  {"kind": "type", "lane": "background", "method": "ax_value",        "ok": false, "at": 1797559209.623}
  {"kind": "type", "lane": "background", "method": "select_all_keys", "ok": false, "at": 1797559205.958}
  ```
- **Cause:** the field held the typed text plus Chrome's inline suggestion, so the read-back differed. The runner
  took that to mean the method does not work (`runner.py:254` → `driver.mark_failed`), which adds it to the
  per-app avoid list (`lanes.py:338`) and saves it (`capabilities.merge`). With both replace methods avoided for
  all of Chrome, `set_text` has nothing left to try (`lanes.py:448`: "no method applies").
- **Fix:** a field holding the typed text plus a suffix is autocomplete, not a broken method: press Delete to drop
  the suggestion, then Enter. One read-back mismatch must not join the saved avoid list. Navigate with open_url,
  not by typing into the omnibox. Clear the two saved entries.
- **Status:** open. Until the saved entries are removed, typing in Chrome keeps failing in new runs.

#### B4. The brain's screenshot silently falls back to the whole screen

- **Seen:** 2026-12-17 · same runs as B1
- **Context:** Wingman working in Chrome while another app is frontmost.
- **Evidence:** the same "Screen shows terminal" passes as B1. There is no log line saying which capture a pass
  used, so it cannot be told from the log whether the window grab failed or the stream frame was used.
- **Cause:** `session._screenshot` (`session.py:1371`): when the target is not frontmost it calls
  `grab_app_window`; when that returns None it falls through to the full-screen frame with no note. When the target
  is frontmost it uses the stream frame directly (main display only, B1).
- **Fix:** retry the window capture, or tell the brain "could not see <app>" rather than showing it another app.
  Record in run.jsonl which capture each pass used.
- **Status:** open.

### Medium

#### B5. The repeat guard misses loops whose steps vary a little

- **Seen:** 2026-12-17 · `20261217-180233-you-did-it-but-i-think-you-wrote-a-scrip`
- **Context:** the B3 typing failures, retried for minutes until Khang pressed Esc twice.
- **Evidence:**
  ```
  agent.log:130  ▶ press cmd+a  (2.9s)  → ok (used your cursor/keyboard: hid_keys)
  agent.log:137  ▶ type 'humanbenchmark.com' into element [40]  (2.7s)  → error: could not type: no method applies
  agent.log:144  ▶ press cmd+a  (1.8s)  → ok (used your cursor/keyboard: hid_keys)
  agent.log:145  ▶ type 'humanbenchmark.com' into element [40]  (2.2s)  → error: could not type: no method applies
  agent.log:153  ▶ type 'humanbenchmark.com' into element [40]  (2.2s)  → error: could not type: no method applies
  agent.log:160  ▶ press cmd+a  (3.8s)  → ok (used your cursor/keyboard: hid_keys)
  agent.log:161  ▶ type 'humanbenchmark.com' into element [40]  (4.2s)  → error: could not type: no method applies
  ```
- **Cause:** `_futile` (`session.py:721`) counts one identical action that changed nothing. Here a click on the
  address bar or a cmd+a came between the failures, so the type action never repeated back to back.
- **Fix:** count repeated failures of the same kind toward the same goal, not only identical single actions.
- **Status:** open.

#### B6. It clicked an unlabeled link on an ad-heavy page, and passed a Cloudflare check by itself

- **Seen:** 2026-12-17 · `20261217-180233-you-did-it-but-i-think-you-wrote-a-scrip`
- **Context:** humanbenchmark.com shows BestBuy ads around the test.
- **Evidence:**
  ```
  terminal  ▶ Clicked the empty link at its spot · thought 1.9 s
  agent.log:94   ▶ click element [13]  (2.5s)  → ok        (planned on a picture of Terminal, B1)
  agent.log:97   💭 Cloudflare check in progress, need to wait → ...
  agent.log:100  💭 Cloudflare challenge blocking - need to verify → next: Click the Cloudflare verify checkbox ...
  agent.log:101  ▶ click element [5]  (1.7s)  → ok
  terminal  ▶ Clicked “Verify you are human” · thought 1.7 s
  ```
- **Cause:** nothing stops a click on a link with no label, and a human-verification check is treated as an
  ordinary control.
- **Fix:** avoid unlabeled links on pages with ads (or require a screenshot of what it is); a "verify you are human"
  check stops and asks.
- **Status:** open.

#### B7. The same text on two elements costs a pass every time

- **Seen:** 2026-12-17 · `20261217-190513-go-ahead-and-try-again-now-i-just-switch` (8 times),
  `20261217-180233-you-did-it-but-i-think-you-wrote-a-scrip`
- **Context:** Human Benchmark repeats each label on a heading and its clickable container.
- **Evidence:**
  ```
  190513 agent.log:19   (not done: 2 elements show "Click!" ([9], [10]): add "element")
  190513 agent.log:58   (not done: 2 elements show "Click to keep going" ([13], [14]): add "element")
  190513 agent.log:86   (not done: 2 elements show "Click anywhere to start." ([14], [15]): add "element")
  ```
  On a reaction test each lost pass is 2 to 3 s.
- **Cause:** a click by text with more than one match is refused, and the brain has to answer again with an id.
- **Fix:** when the matches are the same control (a label inside its clickable container), pick the clickable,
  topmost one; otherwise show the matching ids together in the prompt so the brain names one the first time.
- **Status:** open.

#### B8. open_url without a scheme fails

- **Seen:** 2026-12-17 · `20261217-190513-go-ahead-and-try-again-now-i-just-switch`
- **Evidence:**
  ```
  agent.log:195  ▶ open humanbenchmark.com/reaction  (1.6s)  → error: Command '['open', 'humanbenchmark.com/reaction']' returned non-zero exit status 1.
  ```
- **Cause:** macOS `open` treats a bare host as a file path.
- **Fix:** add `https://` when the URL has no scheme.
- **Status:** open.

#### B9. Coordinate clicks without a screenshot waste a pass

- **Seen:** 2026-12-17 · `20261217-180233-you-did-it-but-i-think-you-wrote-a-scrip`
- **Evidence:**
  ```
  agent.log:10  ▶ click (1340, 400)  (2.0s)  → not done: coordinates need a screenshot, and this look had none; use an element id, or look again
  agent.log:71  ▶ click (1191, 231)  (2.1s)  → not done: coordinates need a screenshot, and this look had none; use an element id, or look again
  ```
- **Cause:** `_wants_screenshot` (`session.py:1354`) sends one only when the elements are few, nothing changed, or
  the brain asked; the reaction page has enough elements to skip it.
- **Fix:** when the brain's last reply used coordinates, or the request is a timed or visual task, send the
  screenshot with the next pass.
- **Status:** open.

#### B10. Junk lessons from text that was on screen all along

- **Seen:** 2026-12-17 · `20261217-170533-can-you-try-to-go-to-google-chrome-there`,
  `20261217-162738-can-you-navigate-to-google-chrome-open-u`
- **Evidence:**
  ```
  170533 agent.log:47  · On tictoe.org, “CPU” is shown once it is done
  162738 agent.log:64  · On data.bangtech.com, “s in a line and message” is shown once it is done
  ```
  "CPU" is on tictoe.org's scoreboard for the whole game; "s in a line and message" is a fragment of the run's own
  summary ("board filled with X's in a line and message ...").
- **Cause:** not yet confirmed; the completion-sign extraction (lessons.py / skill_driver learning) accepts text
  that was present before the end, and substrings of the summary.
- **Fix:** a completion sign must be a whole label that appeared at the end and was absent at the start.
- **Status:** open (also handed to Fable with the junk-lesson item).

### Low

#### B11. Rotating ads count as page changes

- **Seen:** 2026-12-17 · `20261217-175909-chrome-and-open-a-new-tab-for-a-human-be`
- **Evidence:**
  ```
  agent.log:104  🔭 try 1: click on Link "Start" at 2258,740: +2.2 s: removed "/BestBuy_2026_F2_Headline_GiftReadyDeals"
  agent.log:105  🔭 try 1: click on Link "Start" at 2258,740: +4.7 s: removed "/BestBuy_2026_F3_Headline_Save_Up_to_50_"
  ```
- **Cause:** the scout records every element change after its click as an effect, including ad frames rotating
  on their own.
- **Fix:** leave out changes inside ad frames, or changes that also happen without any action.
- **Status:** open.

---

## Enhancements

#### E1. Reflexes: fast reactions the model arms and the engine runs

- **Seen:** 2026-12-17 · `20261217-175909-chrome-and-open-a-new-tab-for-a-human-be` (routine),
  `20261217-180233-you-did-it-but-i-think-you-wrote-a-scrip` and `20261217-190513-…` (no routine)
- **Context:** Khang asked for the reaction test "purely on your reaction time … real live streaming", no routine.
- **Evidence:**
  ```
  175909 agent.log:131  🤖 ran a routine -> finished: The reaction test shows 158ms; fastest observed: 141 ms.  (22.1s, 10 actions)
  180233 agent.log:30   💭 Test shows 6831ms result ...      agent.log:60  💭 Test shows 9988ms ...
  180233 agent.log:80   💭 Test shows 6891ms result ...
  190513 terminal       💭 Screen shows 21361ms result ...   💭 Score is 7493ms ...   💭 Screen shows 4823ms result ...
  180233 agent.log:84   ⏱ pass 44: read 0.07 · first token 0.99 · first action 2.04 · model 2.13 · ... total 2.67 s
  ```
- **Why:** each look-think-act pass of today's step loop takes 2 to 4 s, so it cannot react in under 500 ms.
  Watchers (`watchers.py`) check every few seconds and hand the step back to the agent. Correction (Fable,
  2026-12-17): a fast brain deciding on every frame can be quick: measured on this Mac on synthetic frames,
  Holo-3.1-4B about 170–210 ms, a 450M model about 80 ms, hosted gpt-4.1-mini 650–860 ms; real-page numbers still to
  come. Khang's rule for the reaction test: it is passed by the model reacting. Reflexes and code still matter for
  tens-of-milliseconds control and for hours of play where asking a model every frame is waste.
- **Idea:** a trigger the engine checks at frame rate ("when this box turns green, click it"), armed by the model
  in one line. Not a written routine.
- **Status:** open.

#### E2. Say honestly what it cannot do

- **Seen:** 2026-12-17 · same runs as E1
- **Context:** asked to beat 500 ms without a routine, it tried for minutes; asked "What was your best time? Why
  can't you be your best time?" (`20261217-190808-…`), it started typing a URL instead of answering.
- **Idea:** it knows its own pass times (`⏱ pass …` lines). It should say "a look takes 2 to 3 s, so I can't react
  under 500 ms this way" before trying, and answer questions about itself (see Fable's Phase 2 item).
- **Status:** open; the question-answering part is handed to Fable.

#### E3. A live streaming model, Skydive-style

- **Seen:** 2026-12-17 · research, no run
- **Context:** OpenAI Skydive streams desktop video and voice into one persistent session (GPT-6.1 Terra, no public
  API). `docs/experiments.md` ("Eyes"): mlx-vlm cannot append frames to a session, so each pass re-reads one frame.
- **Candidates:** `gemini-4-live` as the everyday live model (video about $0.002/min at 1 fps, audio in
  $0.005/min, free tier 65k tokens/min); MiniCPM-o 4.5 via llama.cpp-omni as the local one (to test: appending frames
  to a session, click precision). The advisor need not stream (Astra, Sol or Opus on a snapshot when stuck).
- **Cautions:** on Google's free tier the content (the screen) may be used to improve their products; use the paid
  tier and the target window only. Tool calls on the Live models are not stated on the pricing page; confirm with
  one test call. Sources: aistudio.google.com/docs/models, /pricing, /rate-limits (read 2026-12-17).
- **Reference:** Freefall's Live mode (github.com/walidboulanouar/freefall): one realtime model with act, find,
  check, say and task tools; long work goes to the planner. It is a preview and cloud only.
- **Status:** open; trials wait until after the simplification freeze.

#### E4. A fast decision model for yes/no checks

- **Seen:** 2026-12-17 · research
- **Idea:** "Is it done? Is it risky? Was that speech for me?" on a model built for it, not the main brain.
  `gemini-decision-2`: $0.10 per 1M input, no output tokens, free tier 200 RPM / 10,000 RPD. Freefall measured 736 ms
  for five such checks against 2,619 ms to first text on the main model (single run, its README).
- **Status:** open.

#### E5. Six timings per action

- **Seen:** 2026-12-17 · research
- **Idea:** after Freefall: log observation, transport, inference, dispatch, app response and feedback for each
  action, so "why is it slow" is measured. Wingman's `⏱ pass` line already has read, first token, model, actions
  and settle.
- **Status:** open.

#### E6. A controller layer for real-time games (lessons from Hooky)

- **Seen:** 2026-12-17 · research: hooky.bot (home page, /download, /legal/terms), a MapleStory Classic bot for
  macOS and Windows
- **Context:** Khang asked whether Wingman could eventually play games the way such bots do.
- **Evidence (from its site):** it reads the screen and presses keys ("The game's memory is never touched");
  monsters are "recognised from the game's own art", maps from "the game's own minimap", text with "the game's own
  font"; auto dodge "after weighing about 500 moves in a few milliseconds"; "Confirms each drink took within a
  second"; "About four seconds of walking and jumping on a new map" to measure it; the game window must be
  1366 × 796; a click in the game or F12 stops it; an AI assistant can drive it only through "Hooky's own buttons"
  (a CLI). The recognition method is not stated. It says plainly that automation breaks MapleStory's terms and
  accounts can be banned.
- **Lessons:**
  1. Two speeds: a frame-rate engine does perception and control in code; the slow brain plans and only presses
     the engine's buttons. Wingman's equivalent is E1 (reflexes), grown into per-game controllers the agent writes
     and tunes.
  2. Exact references beat guessing: templates of the target's own visuals, matched every frame, are fast and
     certain where a VLM is slow and approximate. Wingman could learn templates from its own screenshots of a game
     window (a privacy decision: Fable ruled out crops in demonstrations, so this needs its own rule).
  3. A parsed state each frame (board, positions, health) instead of "look and guess".
  4. Calibrate once: a fixed window size makes coordinates stable; Wingman could size the target window itself.
  5. Every action verified within a second; on trouble, park in a safe state and alert (never mid-purchase).
  6. Narrow and deep: one game, many tuned features. A general agent gets there per game, by learning a
     controller, not by reasoning frame by frame.
- **Goal (Khang, 2026-12-17, restated):** Wingman handles any long, complex task, learns from it, and creates
  routines, scripts, controllers or tools whenever it decides they help it succeed: it figures the game out by
  watching, by Khang's demonstration or by trying things, learns from mistakes and keeps improving. "A useful,
  snappy and all-purpose Jarvis-like agent that learns, trains and improves at its tasks." Agent-written
  controllers are a first-class path, not a rare exception (this supersedes the earlier "routines only for timed
  tasks" rule).
- **Scope (advice, not a product rule):** Khang chose not to add a scope rule: "Don't add that rule because I
  thought of using complex RPG games as good examples to test wingman." Our advice stands as advice: online games
  whose terms forbid automation can get accounts banned (Hooky's own site says so for MapleStory), so prefer
  single-player or offline games for tests. Fable's and Claude's own limit: we won't design features whose purpose
  is to evade a game's cheat detection.
- **Fable's design position (2026-12-17, reply to Khang's question):**
  - New fact: the fast brain need not be a ~1 fps stream. Measured that day on this Mac (synthetic red/green
    frames, the model deciding every frame): Holo-3.1-4B local 167–210 ms median (passed every robustness case), a
    450M model ~80 ms (fragile), qwen4 ~430 ms (small frame, one-word answer), hosted gpt-4.1-mini 650–860 ms. Not
    yet on the real page. A controller is for what that still cannot do: continuous control at tens of
    milliseconds, movement and rotations, hours of repetitive play.
  - Architecture: the routine machinery grown up, entering the new design as a Brain (observations in, actions
    out, written by the agent rather than being a model), so there is one loop and one set of safety checks.
    Parts: reflexes (E1), state reading (tracked numbers, template matches, region reads), the program in the
    restricted interpreter and World API. Written by the helper (the local coder failed it in five real runs that
    day), from watching, demonstration and trying. It runs only inside states it declares it recognises; anything
    else (an unknown screen, a number going the wrong way, a reflex that fires and changes nothing, a stall) makes
    it yield to the fast/careful brain, which handles it and resumes or rewrites it. The supervisor judges "is it
    working" from engine facts (rate per minute, deaths, stalls), never from the controller's claims. Saved as a
    skill only after a verified run, scoped to the game. Khang's acceptance rule stands: the Human Benchmark
    reaction test is passed by the model reacting, not by a controller.
  - Reference images: allowed, separately from demonstrations (which stay image-free). Cut by the agent from its
    own captures of the task's window; only while no text has been entered in that window during the task and no
    secure input is active; small regions (sprite, icon, UI art), never whole frames; stored only in that skill's
    folder, listed and deletable via `memory show/remove` and Settings; used by the engine for matching, never put
    in prompts or lessons.
  - Scope: Fable proposed product rules here; Khang declined them (see Scope above). What remains is Fable's
    limit on its own work: no features designed to evade cheat detection. Open question from Fable: which game
    Khang has in mind as the "golden test".
  - Order: after the Phase 2 loop (S1 fast brain → S2 text brain in the engine → S3 supervisor/Help/decision → S4
    brain pick); E1 reflexes first, then the authored controller, then templates. Not before the freeze lifts.
- **Status:** open; not scheduled. Depends on E1, B1 and the Phase 2 loop.

---

## Handed to the Fable session (its phase plan)

- Talking to the agent about itself, and one place that decides what an utterance is (Phase 2.1 and 2.2), with
  three real test sentences.
- Demonstrations as one recorder; "watch me" inside a sentence (2.2); hold the key and narrate (first after the
  freeze).
- The panel: detachable, resizable, nothing cut with "…" (Phase 2.5).
- From `20261217-163031-how-about-this-next-tic-tac-toe-game-i-c`: the `look` loop never counting as futile
  ("Take a screenshot to see the current board" 61 times), the advisor's rejected key retried every time
  (agent.log:211, :320 "OpenRouter rejected the API key (HTTP 401)"), Finder or Terminal left in front after a
  takeover, and junk lessons (Phase 2 and 4).

## Done

- 2026-12-17 · a8dad67 · Settings: changing the Careful brain or Coder mid-session raised
  `ImportError: cannot import name 'stoppable' from 'wingman.live.skill_driver'` in the wingman-roles thread and
  changed nothing. The role wiring is now one method, `SkillDriver.set_roles`, and a test covers it.
