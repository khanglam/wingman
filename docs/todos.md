# To do: bugs and enhancements

A running log of bugs found in real runs and ideas to improve Wingman. Newest first within each section. Each
entry says what happened, the evidence, and the fix at the cause. Items handed to the Fable session's phase plan are
listed at the end with a pointer only. `docs/experiments.md` stays the record of what was tried and measured.

## Bugs

### High

- **Two monitors: every full-screen capture sees only the main display.** (found 2026-12-17)
  `screen_stream.grab_main_display()` uses `CGMainDisplayID()`, and both the screen stream and the advisor's
  "whole screen" use it. With Chrome on the second display and Terminal on the main one:
  - the brain's screenshot uses the stream frame whenever the target app is frontmost (`session._screenshot`), so it
    got Terminal ("Terminal in front, not the reaction test page", run 20261217-190513, pass 108);
  - the advisor never sees the target app;
  - "nothing changed / something new appeared" compares pixels of the wrong display (Terminal scrolling Wingman's
    own log);
  - a click by position from a main-display screenshot would map to main-display coordinates (not yet confirmed).

  Fix: capture the target window whenever the target pid is known, frontmost or not; when the screen is really
  needed, capture the display that holds the target window and map clicks with that display's origin; run change
  detection on that same display. Workaround until then: keep the working window on the display with the menu bar.

- **The advisor's "whole screen" view sends whatever is on the main display.** (2026-12-17)
  prefs `advisor_view: "screen"`. The advisor screenshot in run 20261217-190513 (`advisor-01-advice.jpg`) is
  Khang's Claude Code terminal: code, session names, costs. It went to OpenAI, and the advice was about that text
  ("The Terminal shows that switching the Careful brain…"). Fix: default to the target window; at most, the display
  holding it, with other apps' windows masked.

- **Chrome's address-bar autocomplete poisons the typing methods, and it is saved.** (2026-12-17)
  Typing `humanbenchmark.com/reaction` made the field show `…/reaction/test` (inline autocomplete). The runner took
  the mismatch to mean the method is broken (`runner.py` → `driver.mark_failed`, `lanes.py:338`) and saved it per
  app: `~/.wingman/capabilities.json` has Chrome `type · ax_value · ok: false` and `type · select_all_keys · ok:
  false`. With those avoided, typing in Chrome fails with "could not type: no method applies" (about 12 times in
  one run), and the next Enter loads the autocompleted 404 page. Fix: a field holding the typed text plus a suffix
  is autocomplete, not a broken method (press Delete to drop the suggestion); one mismatch must not join the
  saved avoid list; navigate with open_url, not by typing into the omnibox. Also clear those two saved entries.

- **The brain's screenshot silently falls back to the whole screen.** (2026-12-17)
  When `grab_app_window` returns None, `_screenshot` uses the full-screen frame with no note, so the brain is shown
  another app's window and reasons about it. Fix: retry the window capture or tell the brain it could not see the
  app; record in run.jsonl which capture each pass used.

### Medium

- **The repeat guard misses varied loops.** (2026-12-17) "Click the address bar → cmd+a → type: no method applies"
  repeated about 6 times; each round differed slightly, so `_futile` never matched. Count repeated failures toward
  the same goal, not only identical single actions.

- **It clicks unlabeled links on ad-heavy pages, and passed a Cloudflare check by itself.** (2026-12-17) "Clicked
  the empty link at its spot" on humanbenchmark.com opened an ad, then it clicked "Verify you are human". Unlabeled
  links on pages with ads should be avoided; a human-verification check should stop and ask.

- **open_url without a scheme fails.** (2026-12-17) `open humanbenchmark.com/reaction` exited with status 1. Add
  `https://` when no scheme is given.

- **The same text on two elements costs a pass every time.** (2026-12-17) "not done: 2 elements show "Click!"
  ([9], [10]): add "element"" appeared about 8 times in one run, on Click!, Click to keep going and Click anywhere
  to start. When the duplicates are the same control (a heading and its container), pick the visible, topmost one,
  or show the ids together in the prompt so the brain names one the first time.

- **Coordinate clicks without a screenshot waste a pass.** (2026-12-17) "coordinates need a screenshot, and this
  look had none" twice. When the elements are poor (canvas, custom UI), send the screenshot with that pass.

- **Junk lessons from text that was always on screen.** (2026-12-17) "On tictoe.org, “CPU” is shown once it is
  done", "On data.bangtech.com, “s in a line and message” is shown once it is done". A completion sign must be text
  that appeared at the end, as a whole label, not a word present all along or a fragment of the summary.

### Low

- **Rotating ads count as page changes.** (2026-12-17) The scout's setup clicks logged removed
  "/BestBuy_2026_F2_Headline_…" images as effects of its click. Changes in ad frames should not count as effects.

## Enhancements

- **Reflexes: fast reactions the model arms and the engine runs.** (2026-12-17) The reaction test without a
  routine scored 4,823 to 21,361 ms (each look-think-act pass is 2 to 4 s); with a routine, 158 ms. A live
  streaming model at about 1 frame/s would still be about 1 to 1.5 s. Sub-second reactions need a trigger the engine
  checks at frame rate ("when this box turns green, click it"), armed in one line by the model. Not a written
  routine, and faster than watchers (`watchers.py` checks every few seconds and hands the step back to the agent).

- **Say honestly what it cannot do.** (2026-12-17) Asked to beat 500 ms with no routine, it should have said that a
  look takes 2 to 3 s, so it cannot, rather than trying for minutes.

- **A live streaming model, Skydive-style.** (2026-12-17) Skydive streams desktop video and voice into one
  persistent session (no public API). Candidates: `gemini-4-live` (video about $0.002/min at 1 fps, audio $0.005/min,
  free tier) as the everyday live model; MiniCPM-o 4.5 via llama.cpp-omni as the local one (to test: appending
  frames to a session, click precision). The advisor does not need to stream (Astra, Sol or Opus on a snapshot).
  Free tier: Google may use the content, which means the screen; use the paid tier and the target window only.
  Confirm tool calls on Live with one test call. Freefall's Live mode is the reference design (realtime model
  with act/find/check/say/task tools, handing long work to the planner).

- **A fast decision model for yes/no checks.** (2026-12-17) "Is it done? Is it risky? Was that speech for me?" on a
  model built for it (`gemini-decision-2`: $0.10 per 1M input, free 200 RPM / 10,000 RPD), not the main brain.
  Freefall measured 736 ms for five such checks against 2.6 s to first text on the main model.

- **Six timings per action.** (2026-12-17) After Freefall: observation, transport, inference, dispatch, app
  response, feedback, so "why is it slow" is measured.

## Handed to the Fable session (its phase plan)

- Talking to the agent about itself; one place that decides what an utterance is (Phase 2.1 and 2.2), with three
  real test sentences.
- Demonstrations as one recorder; "watch me" inside a sentence (2.2); hold the key and narrate (first after the
  freeze).
- The panel: detachable, resizable, nothing cut with "…" (Phase 2.5).
- The `look` loop never counting as futile, the advisor's 401 key retried every time, Finder or Terminal left in
  front after a takeover, junk lessons (for Phase 2 and 4).

## Done

- 2026-12-17 · a8dad67 · Settings: changing the Careful brain or Coder mid-session raised ImportError and changed
  nothing; the role wiring is now one method (`SkillDriver.set_roles`).
