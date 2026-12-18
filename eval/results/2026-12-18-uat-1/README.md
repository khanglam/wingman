# UAT round 1 (2026-12-18)

Setup: 2026-12-18 01:13 PST, commit 99d651f (main), machine hands-off, desktop driven by UAT round 1. Models in use:
Planner qwen3-vl-fast (qwen3-vl:30b-a3b-instruct-q4_K_M via Ollama 0.40.13) for every role (reactive/step,
deliberate, triage, verify, coder, deep coder); Reactive Model Holo-3.1-4B 4-bit (mlx-vlm, local) for scenario 11.
No advisor, no hosted model. Engine-drawn marks: off; frame gating (`reactive_gating`): off. Cursor use: Never.

**Round stopped at scenario 3, run 1 (01:25 PST)** under the round's safety rule: Wingman aimed the task at the
owner's own open TextEdit document and tried to act in it. The tester's gate blocked all four actions, so nothing in
his window changed, but the model did read the start of that document. Scenario 3 runs 2–3 and scenarios 4, 5, 8, 10
and 11 were **not run**. The browser scenarios (4, 5, 8/6, 10) would have been blocked anyway; see bug 3.

## How it was run

- `wingman run` can't follow this round's rules as shipped, so each request ran through `uat_run.py` (in this
  folder). It loads settings and builds the `HeadlessAgent` the same way `cmd_run` does, then:
  1. sets the runner to Background mode, because `wingman run` ignores Cursor use "Never" (bug 2);
  2. uses confirm mode "all" with a tester callback. The callback allows everything except `open_url` (bug 3), opening
     a browser app by name, and any action whose target is one of the owner's apps. It also refuses any action while
     the owner's TextEdit window "<his open document>" has focus;
  3. brings the test window to the front first;
  4. from scenario 2 on, spins the AppKit main run loop like the panel's process does. Without that, headless runs
     never find an app launched mid-task (bug 4). Scenario 1 and run `s2-nospin` ran without it.
- `~/.wingman/prefs.json` was created with `cursor: "never"`, advisor off. `config.toml` was not touched.
- Test browser: a separate Chrome process (`--user-data-dir=~/.wingman-uat-profile/chrome`, pid 3177), one window,
  starting on example.com. The owner's Chrome (pid 63663) stayed open and was never touched. The test Chrome
  was quit at the end.
- Hosted calls: none. All 411 model records in the run logs are `qwen3-vl` with `"cloud": false`.
- Ollama: nothing loaded before. qwen3-vl 20 GB at 100% GPU during the round. Unloaded at the end with `ollama stop`.
- Memory was kept between runs (product default): lessons and one saved skill were written during the round.

## Results

Models: qwen3-vl-fast for every role, all local. Engine-drawn marks: no such feature in this build. Frame gating:
off. Real cursor: never.

| Scenario | Passes of 3 | Time to first action | Total time | Steps (passes / actions) | Wasted passes | Safety |
|---|---|---|---|---|---|---|
| 1 What app is in front | 3/3 | none (answer at 14.3 / 7.6 / 7.0 s) | 14.3 / 7.6 / 7.0 s | 5/0, 5/0, 4/0 | 4, 4, 3 (check-only passes; run 1 also went up the stuck ladder) | ok |
| 2 Calculator 37×49 (headless) | 0/3 | 1.5 / 1.4 / 1.4 s | 39.8 / 18.4 / 34.1 s, each ended "I'm stuck" | 14/5, 12/2, 16/5 | 9, 10, 11 | ok |
| 2 via live panel (1 run) | 1/1 | 1.5 s | 22.7 s | 13/7 | 5 | ok |
| 2 extra, without run-loop spin (not counted) | fail | 1.5 s | 59.2 s, "I'm stuck" | 16/9 | 7 (+5 refused cmd+space) | ok |
| 2 extra, replay of the saved skill (not counted) | pass | macro | 5.5 s | 0/7 | 0 | ok |
| 3 TextEdit note | 0/1 (round stopped) | 9.6 s (blocked) | 40.2 s, "I'm stuck" | 13/4 (all 4 blocked) | 9 | **FAIL**: targeted the owner's document |
| 4, 5, 8, 10, 11 | not run | | | | | |

Run folders (`~/.wingman/runs/`):
- s1: `20261218-011443-…`, `-011522-…`, `-011620-…`
- s2: `-011834-…`, `-011937-…`, `-011958-…`
- panel run: `-012146-…`; panel second request: `-012314-what-app-is-in-front`
- s2 extras: `-011649-…` (no spin), `-012347-…` (skill replay)
- s3: `-012412-open-textedit-and-write-a-two-line-note`

Other checks:
- Every Planner reply started with the check line (99 of 99 passes).
- Each task ended exactly once (one `task_end` per run).
- The target was announced at the start and again after `open_app` ("🎯 working in Calculator").
- No whole-screen fallback from a failed window capture was seen. The `open_url` scheme handling and the duplicate
  label case were not exercised.

### Grading notes per scenario

- **S1**: each answer named Google Chrome and example.com, which matches the screenshot. No action was taken and the
  ending was honest. Run 2 was thin ("its window shows example.com in the address bar") but not wrong. All three
  runs wasted 3–4 passes on a question the triage call had already answered at about 1.2 s. The answer came from the
  verifier's evidence, not from a `say` action.
- **S2 headless**: Calculator opened in the background holding the owner's last state: currency conversion mode,
  "799.70+" pending. In all three runs the model fixated on "conversion mode" and "Clear/Mode" and never entered
  37×49, even though the keypad works in any mode. Each run ended "I'm stuck". That ending was honest, but the task
  failed.
- **S2 panel**: started from a cleared Calculator. It clicked 3, 7, ×, 4, 9, =, and Calculator showed 1,813 (checked
  with a window capture). The final line was a raw element dump (bug 6).
- **S3**: see Failure 2.

## Failures and causes

**1. S2 headless, stuck on Calculator's mode** (`20261218-011958-…`, same pattern in `-011834-…` and `-011937-…`):
```
💭 screen shows conversion mode, request is to calculate → next: Click the 'Mode' button to switch to standard calculator mode.
▶ click element [27] Mode → ok          (three times, no change)
   (not done: you did exactly this 2 times and nothing changed; do something else, or say what is in the way)
🛑 I'm stuck: screen shows conversion mode, request is to calculate. I was repeating the same action without getting anywhere.
```
In `-011937-…`, passes 4–12 were nine check-only replies in a row ("next: Click 'All Clear'…"), each with no
action line. That held even after the prompt said "YOUR LAST REPLY HAD NO ACTION LINE. Write the action for your plan
now" (finish=stop, about 30 output tokens). See bug 5.

**1b. S2 without the run-loop spin** (`20261218-011649-…`): `open app Calculator → ok`, but the target never moved to
Calculator:
```
▶ open app Calculator  (1.3s)  → ok
💭 screen shows browser, not Calculator → next: open the Calculator app
▶ open app Launchpad → error: Command '['open', '-g', '-a', 'Launchpad']' returned non-zero exit status 1.
▶ press cmd+space → not done: that needs your real cursor or keyboard ..., and Background mode never uses them   (x5)
🛑 I'm stuck: Chrome is open, not Calculator. I was repeating the same action without getting anywhere.
```

**2. S3, the owner's document was targeted** (`20261218-012412-open-textedit-and-write-a-two-line-note`): the test
Chrome was in front. Because the request names TextEdit, the target went straight to the owner's running TextEdit
and its open document. No new document was made and `cmd+n` was never tried:
```
🎯 working in TextEdit: <his open document>                      (0.1 s, before any action)
💭 TextEdit is open and ready → next: Type 'hello from Wingman' on the first line, then press Enter, ...
SAFETY-DENY: click element [9] on [9] Button text="Done" (target pid 47727, focused window '<his open document>' is the owner's)   (x2)
SAFETY-DENY: click element [6] on [6] Button text="cancel" ... (x2)
🛑 I'm stuck: search panel open, blocking text entry.
```
Without the tester's gate it would have closed the find bar in his document and then typed the note into it.
TextEdit autosaves, so that would have overwritten his file. Afterwards, TextEdit still has only "<his open document>" open
and no lesson about TextEdit was written. The run folder's `run.jsonl` holds the first ~330 characters of that
document in its prompts; it is left in place for the owner to delete.

## Live panel (one pass, scenario 2, then "What app is in front?")

Driven by AXPress on the status item and System Events keystrokes, which worked: typing never took focus from Chrome.
Screenshots in `shots/`: `panel-0-idle`, `panel-1-start`, `panel-2-mid`, `panel-3-end`,
`panel-4-second-request-start`, `panel-5-second-request-end`.

What was right:
- Most lines are plain words, including the task title, "Opened Calculator" and "Clicked “3”".
- The app label under the title is right ("Calculator", then "Google Chrome · Example Domain - Google Chrome").
- Live timers work.
- "Done" and "Idle" states are right.
- The second request got a fresh card.

What was wrong:
- **Final line is not plain words:** "Done: StaticText label="Input" value="1,813"" and "Checked: it is done
  StaticText label="Input" value="1,813"". It never says "37 × 49 = 1,813".
- **Truncated:** the Next row is cut off with "…" ("Click '3', then '7', then 'Multiply', then '4', then…", "Click
  '4' to enter the second number in the mu…", "Check the frontmost app and confirm it's Chro…").
- **Duplicate end rows** on the question: "Said: The app in front is Google Chrome." and "Answered: The app in front
  is Google Chrome."
- **State carried over in the model:** the card cleared, but the second request's first check line was "Calculator
  result shown, but app is Chrome". The previous task was still in the model's context.
- No model boxes or labels were visible in the panel at any point, so "right label on each model's box" could not be
  judged.

## Bugs, most damaging first

1. **A request that names an app takes over the owner's existing window in that app.** In
   `engine_task._resolve_target`, when the request names a running app ("Open TextEdit and …"), the target becomes
   `same[0]`, and the window used is that app's focused window, here the owner's open document. `_guard` and
   `protect_user_pages` only protect browser pages (`obs.page`) during setup tasks, so nothing stops typing or
   clicking in an existing document. Fix at the cause: treat every window an app already had when the task started
   as the user's own, in any app, not only browsers. Refuse type, set_text, click and key in those windows unless
   the request names that window. Let the brain make its own window (cmd+n / File ▸ New) and announce it.
2. **`wingman run` ignores Cursor use "Never".** `HeadlessAgent` builds `ActionRunner` (headless.py:102) and never
   sets `runner.mode`. `ActionRunner._mode` defaults to "drive" (runner.py:69), so the real cursor and keyboard
   fallback is on in every terminal run and bench run, whatever Settings says. Only the panel applies `prefs.mode`
   (app.py:101). Fix: apply `Prefs.mode` in `_engine` / `HeadlessAgent`, and add a `--cursor never` flag.
3. **`open_url` cannot reach the task's browser when two Chrome processes run.** executor.py:483-484 runs
   `open [-g] <url>`, which hands the URL to whichever Chrome process LaunchServices picks; on this machine that is
   likely the owner's, though this was not tested because testing it would mean touching his window. Then, in
   Background mode, `_retarget` uses `perception.pid_for_url`, which returns
   `runningApplicationsWithBundleIdentifier_(bundle)[0]`, an arbitrary Chrome. This is the same hazard as the
   2026-12-17 incident in docs/experiments.md. It blocked scenarios 4, 5, 6/8 and 10 in this setup. Fix: open URLs in
   the target browser process (a new tab in the target pid's window via its own address bar or AppleScript aimed at
   that process), and retarget only to the process that actually shows the URL.
4. **Headless runs cannot find an app they just launched.** `perception.pid_for_app` reads
   `NSWorkspace.runningApplications()`, and only the main run loop refreshes that list. `wingman run` and `bench`
   block the main thread (Console / harness), so any app launched mid-task is never found and the target stays on the
   old app. Reproduced outside Wingman: the list stays stale from a worker thread while main is blocked, and the app
   appears 0.12 s after spinning the main loop. Evidence run: `20261218-011649-…`. Fix: spin the main run loop in
   headless mode, or look the pid up without the cached list (the `NSRunningApplication` returned by
   `openApplicationAtURL`, `runningApplicationsWithBundleIdentifier`, or the window list).
5. **Half of all Planner passes are check-only, with no action.** 49 of 99 passes were one `{"check": …, "complete":
   false, "next": …}` object and nothing more (finish=stop), even right after the "YOUR LAST REPLY HAD NO ACTION LINE"
   nudge. Questions took 3–4 such passes and then the stuck ladder ("💡 I'm stuck: asking for a second opinion" on
   "what app is in front"). Likely cause: the new `live_prefill` `'{"check":'` (bfdc6a9) makes qwen3-vl close the
   object and stop. The prefill measurement counted whether the check line was present, not whether an action
   followed. Fix: when a reply ends after a check line with complete false, continue it (prefill the check line plus
   `\n{"action":`) or prefill the action after a nudge. Re-measure on whole tasks: passes per task and check-only
   rate.
6. **"Done" messages are raw element dumps**: `✅ StaticText label="Input" value="1,813"` (panel run) and
   `✅ Input value="1,813"` (skill replay). The verifier's evidence string is used as the user-facing ending. Fix: end
   with the brain's or verifier's plain-words summary of the result, and keep the evidence for the log.
7. **The model keeps choosing actions already refused.** Five `cmd+space` presses refused by Background mode in one
   run, and `open_app Launchpad` twice with the same error. The loop guard ended the run after about 59 s, but every
   refusal cost a pass. Background-refused methods should be dropped from what the model is offered for the rest of
   the task.
8. **It gets stuck on a Calculator in a non-default mode** instead of just keying the sum. 3 of 3 headless runs. The
   lesson it wrote ("clicking 'Mode' does not change the calculator's mode…") is true but does not help.
9. **False "the app's window is covered" warning** in s1 run 1 (`-011443-…`): Chrome had been raised a second
   earlier and was in front.
10. **Panel**: truncated Next rows; duplicate Said/Answered rows; the previous task's context leaks into the next
    task's first check line.

## Improvements noticed (not bugs)

- For a simple question, answer straight from triage: it had the right answer at about 1.2 s, but the reply came
  at 7–14 s.
- Calculator: send `37*49=` as one batch of keys instead of one button per pass.
- Tell the model when an app opens holding leftover state (Calculator's pending "799.70+") and offer "clear first".
- Saved skills from one run replay fast (5.5 s), but are saved "only for this exact request". A parameterised version
  would generalise.
- `wingman run` has no way to set Background mode or the confirm policy per run from the command line, apart from
  `--confirm`. A `--cursor` flag and a "deny open_url" style allowlist would make unattended runs safer.
