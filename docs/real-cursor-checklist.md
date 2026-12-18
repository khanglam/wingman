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
7. **Exactly one browser window, with one tab.** Keys are matched to the watched window by window number and its
   page by title (see below). If Accessibility gives no number, the title alone decides (said once in the log), and
   two windows with the same title still look alike then; so do two tabs with the same title. At the start, frames
   take the frontmost window whose title matches.
8. **Nothing of another app floating over the target window,** and **notifications silenced.** A click whose point
   is under a banner, a chat window or the terminal is now refused (see below), so it no longer lands there, but
   the task stalls at that point instead.
9. **Input Monitoring permission for the app running Wingman** (the panel warns "Input Monitoring is off" if not).
   Without it, his moves, keys and gestures are not seen at all and Esc Esc does nothing, in the terminal too: only
   Ctrl+C in the terminal stops a run. The code now refuses the real cursor in that case (see below), so a run
   without the permission clicks nothing with his cursor; it pauses instead.
10. **Wingman's panel moved off the target window.** It is no longer a safety condition (see below), but a click
    whose point is under the panel (or a Wingman dialog) is refused, so the task stalls there.
11. **Tell him first,** and on a machine he has left to you, say in the log that his cursor will be used (handoff
    section 2).

## Now enforced in code (S2 branch)

- **A click lands only in the target window.** One rule, in one place (lanes.Driver, for every click with the real
  cursor: the Reactive model's, the text brain's when only a real click works, and a skill's or controller's
  `click_at`): just before the pointer is moved, and again just before each mouse-down, the topmost window at the
  point that takes clicks must be the target window. Anything else refuses the click with one plain line (the same
  refusal is not repeated in a row): a Wingman window that takes clicks, a notification banner, another app's window, or
  nothing at all. Wingman's windows that let clicks through at that moment (the capture anchor, the marker's mark,
  the pill without its stop button, the panel during its click-through) are skipped; other apps' windows never are,
  transparent or not. If the window list cannot be read, the click is refused. What "the target window" is, per path:
  - Reactive model: the watched window, by window number (the frames' pinned window). If its number is unknown, as
    for the other paths below.
  - Text brain and skills or controllers: the window, by number, of the target app's element that Accessibility
    finds under the point (the one raised for the click).
  - If no window number can be had: the topmost window must not be Wingman's and must belong to the target app;
    which of the app's windows is on top is not checked, and the log says so once.
- **The order inside a click.** Where the click lands is checked before the pointer is moved and again before each
  press, on every path; for the Reactive model so are his input and the input watcher, and the window is also
  compared with the frame it decided on just before the pointer is moved (after the window reads and the activation that follow the decision;
  not after the move, where the pointer's hover would read as a change). If a click is called off, his pointer is
  only put back if it is still exactly where Wingman moved it: if he moved it, it stays where he put it. A double
  click stopped between its presses reports that it pressed once (not "did not click").
- **No real cursor without the input watcher.** If the event tap is not running (no Input Monitoring), a click with
  his cursor is refused with one plain line and the run pauses until "resume". If macOS switches the tap off for a
  moment during a cursor run (a timeout, or a secure prompt), that counts as his input: a click in progress is called
  off before its mouse-down, the cursor is given back and the log says why. A tap that does not come back on counts
  as off.
- **One authority for "he is active".** If he has used the mouse, the keyboard or the trackpad since the engine's
  check, the click is called off, at the latest just before the mouse-down is posted. There is no wait-then-click-anyway. The cursor is
  given back, and only "resume" returns it. Before the cursor is first taken in a run, it waits and says so.
- **His input around Wingman's own clicks counts.** Only Wingman's tagged events, and untagged mouse-moved events
  that did not move the pointer (no movement in the event, at the point where Wingman put it or where it already
  was), are ignored as Wingman's. Apart from those, his moves, clicks, scrolls and trackpad gestures count, also
  during a Wingman click, except: with the pointer over Wingman's own panel or marker, while one of Wingman's
  dialogs is open, and (pointer moves, clicks and scrolls only) for 0.3 s after he answers one. His key presses
  count except while one of Wingman's dialogs is open, the talk key itself, and a key pressed to record a new talk
  key; a modifier pressed alone does not count.
- **Every decision is checked against the window now,** the first decision of a run included, where the decision
  depends on it: around the action's point (40 points each way) when it has one, else the region the model was
  shown. A frame difference can only cancel a decision ("changed"), never cause one. A clock ticking elsewhere no
  longer cancels every decision; one inside what the model was shown (a model shown the whole window) still does.
- **A run that drops everything says so.** When every decision has been dropped for 10 s and at least 10 in a row,
  one "stalled" line names the reasons, a `reactive` `stall` record is written and the engine's `on_stall` hook is
  called (for the Planner side; nothing acts on it yet).
- **Dropped presses are visible.** Each one is written as it happens: a `reactive_drop` record with the reason in
  run.jsonl, plus a line in agent.log. The end record has `dropped_presses` and `dropped_actions`, and the benches
  report `dropped_presses` (the reaction task shows it next to `false_starts`). A late reply to an earlier run is
  counted against the run it answered (its record names that run), never against the run or request now going.
- **Keys go only to the watched window and the page it showed.** The focused window must have the watched window's
  number (the first one captured, pinned for the run, so a same-titled window brought forward never becomes it),
  and the words of its title (numbers, counters and marks left out) must be those of the title pinned for the run.
  A new tab or another tab selected in that window stops the keys, with one line, and pauses the run; "resume"
  re-establishes and announces the target, and the next run pins its title. A counter or number changing in the
  title is the same page. A title that cannot be read gets no key. Without a window number, the title alone
  decides, said once per run. An unknown window gets no key.
- **Only the task's key is pressed.** That is the configured key (`reactive_key`); with none configured, the key
  the Reactive model's prompt offers; with neither, no key at all. Any other key from a model, and a "press" with
  nothing to press, is dropped ("not the set key"), logged once per run and counted.

## Watched checks before the first real run

Everything above was written and tested with fakes only (no window server, no event tap, no Accessibility, no
model). These cannot be checked that way. Do each once, watching, with him told first, before relying on a
hands-off run, and write what was seen in the log:

1. **The window list's order and contents.** At a point inside the target Chrome window, the topmost window that
   `own_windows.landing` finds is that window, by the number the frames pinned; no invisible overlay of another
   app (menu-bar tools, window managers, screen-recording indicators) comes first and refuses every click.
2. **Wingman's windows under a point.** The panel and a Wingman dialog refuse a click; the marker's mark, the capture
   anchor and the pill without its stop button let it through; the pill with its stop button refuses it. During the
   panel's click-through (a text-brain click), the panel lets it through.
3. **A notification banner over the point** refuses the click (banner shown with notifications on, for this check).
4. **Window numbers from Accessibility.** The focused window's number (keys) and the number of the window of the
   element under a click point (text brain, skills) come back; otherwise the log says title-only matching or that
   the app's top window was not checked.
5. **The tap's state.** With Input Monitoring off for the app, a run refuses the cursor and pauses with its line.
   With it on, a forced tap timeout (a long stall of the main thread) gives the cursor back with the watcher line.
6. **His input during a click.** A small real move or a trackpad pinch during a Wingman click gives the cursor back;
   Wingman's own click does not give it back by itself (no untagged event of its own away from the click point or
   the pointer's home); a move during a click leaves his pointer where he put it (it is not put back).
7. **The pointer location after a move.** After Wingman's move, the pointer reads back at the click point within
   1 point (the put-back rule depends on it), on a Retina and a non-Retina display.
8. **The frame check before the move.** Activating the app and raising its window does not by itself read as a
   change around the click point (a click that should go through is not called off as "the window changed").
9. **Tabs.** In the watched window, a new tab and another tab selected each stop the keys and pause the run with
   one line; a page whose title only changes a counter keeps getting keys.
10. **The stall line** appears when a model shown the whole window keeps deciding late on a page with a running
    clock, and the run otherwise carries on as before.
