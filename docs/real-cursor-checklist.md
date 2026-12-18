# Pre-flight: a hands-off run with his real cursor

For a Reactive model run that may click with his cursor (live-mode cursor rule, handoff section 4). This list starts
from handoff section 7's conditions. The second part says what the code now enforces, so it is no longer something
the operator has to make sure of.

## The operator still makes sure of

1. **A known commit.** Write the commit hash in the log before starting.
2. **The switch on, cursor use not Never:** `reactive_real_cursor = true`, and Settings ▸ cursor use is "When nothing
   else works". If cursor use is "Never", that wins and nothing is clicked.
3. **A small action cap:** `reactive_max_actions` set to something small (for example 20), not 0.
4. **One request in flight:** `reactive_overlap = 1`.
5. **For a cloud model, a low hourly budget:** `reactive_budget_per_hour` well under the $5 default (for example 0.50).
6. **For a local model, downloaded first,** so the first decision is not slowed by loading it.
7. **Exactly one browser window, with one tab.** Keys are matched to the watched window by window number. If
   Accessibility gives no number, the title decides, and two windows with the same title still look alike then.
   At the start, frames take the frontmost window whose title matches.
8. **Nothing of another app floating over the target window,** and **notifications silenced.** Only Wingman's own
   windows are checked under a click point. A banner, a chat window or the terminal over the point would get the
   click.
9. **Input Monitoring permission for the app running Wingman** (the panel warns "Input Monitoring is off" if not).
   Without it, his moves, keys and gestures are not seen at all and Esc Esc does nothing, in the terminal too: only
   Ctrl+C in the terminal stops a run. The code now refuses the real cursor in that case (see below), so a run
   without the permission clicks nothing with his cursor; it pauses instead.
10. **Wingman's panel moved off the target window.** It is no longer a safety condition (see below), but a click
    whose point is under the panel is refused, so the task stalls there.
11. **Tell him first,** and on a machine he has left to you, say in the log that his cursor will be used (handoff
    section 2).

## Now enforced in code (S2 branch)

- **A click never lands on a Wingman window.** At click time, any visible window of Wingman's process under the
  point refuses the click, with one plain line per run. The window is checked at the engine's check, before the
  app is brought forward, and again just before each mouse-down. If the window list cannot be read, the click is
  refused too.
- **No real cursor without the input watcher.** If the event tap is not running (no Input Monitoring), a click with
  his cursor is refused with one plain line and the run pauses until "resume". If macOS switches the tap off for a
  moment during a cursor run (a timeout, or a secure prompt), that counts as his input: a click in progress is called
  off before its mouse-down, the cursor is given back and the log says why. A tap that does not come back on counts
  as off.
- **One authority for "he is active".** If he has used the mouse, the keyboard or the trackpad since the engine's
  check, the click is called off, at the latest just before the mouse-down is posted. There is no wait-then-click-anyway. The cursor is
  given back, and only "resume" returns it. Before the cursor is first taken in a run, it waits and says so.
- **His input around Wingman's own clicks counts.** Only Wingman's tagged events, and untagged mouse-moved events
  that did not move the pointer (at the point where Wingman put it), are ignored. His moves, clicks, scrolls and
  trackpad gestures count at any time.
- **Every decision is checked against the window now,** the first decision of a run included. A frame difference
  can only cancel a decision ("changed"), never cause one.
- **Dropped presses are visible.** Each one is written as it happens: a `reactive_drop` record with the reason in
  run.jsonl, plus a line in agent.log. The end record has `dropped_presses` and `dropped_actions`, and the benches
  report `dropped_presses` (the reaction task shows it next to `false_starts`).
- **Keys go only to the watched window,** matched by window number (title only as the fallback). The watched window
  is the first one captured, pinned for the run, so a same-titled window brought forward never becomes it. An
  unknown window gets no key.
- **Only the configured key is pressed.** Any other key from a model is dropped ("not the set key"), logged once
  per run and counted.

## Not yet verified on a real machine

The checks below were written and tested only with fakes. Check them once, watching, before relying on a hands-off
run:

- the panel and the marker's pill are found under a click point, and the marker's mark (click-through) is not;
- the focused window's number comes back from Accessibility (otherwise the title fallback is in use);
- gesture events reach the input watcher (pinch on the trackpad during a run gives the cursor back);
- a click by Wingman does not give the cursor back by itself (no untagged event of its own away from the click
  point or the pointer's home), and a small real move during the click does give it back.
