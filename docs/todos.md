# To do

Open bugs and ideas from real runs. Runs are in `~/.wingman/runs/<folder>`; line numbers are `agent.log`'s.
Terms: macro (recorded inputs, replayed) · script (a program with logic) · controller (a script run as a closed loop)
· skill (any of these, saved) · tool (a function the model calls) · trigger ("when X, do Y", checked by the engine) ·
Reactive Model (fast, answers the current frame) · Planner Model (slow, goals, progress, memory, escalation).
Format: **Seen** (date, run) · **Evidence** (a log line or two) · **Cause** · **Fix** · **Status**.

## Bugs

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

## Enhancements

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
