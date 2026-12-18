# Pre-flight: a hands-off run with his real cursor

For a Reactive model run that may click with his cursor (live-mode cursor rule, handoff section 4), and for any task
in Drive mode where the text brain, a skill or a controller may fall back to his real cursor, keyboard or scroll wheel
(the foreground lane). This list starts from handoff section 7's conditions. The second part says what the code now
enforces, so it is no longer something the operator has to make sure of.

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
   take the frontmost window whose title matches. A second window of the same app no longer lets a click or a key
   land in it (see below), but with the task's window number unknown it refuses every real click where the two
   overlap.
8. **Nothing floating over the target window,** and **notifications silenced.** A banner or an always-on-top window
   over the click point refuses the click before the app is brought forward; an ordinary window of another app (a
   chat window, the terminal) is moved behind the target by bringing the target app forward, so the click goes
   ahead, and is refused only if it is still on top afterwards. Either way the task stalls at that point instead of
   clicking elsewhere.
9. **Input Monitoring permission for the app running Wingman** (the panel warns "Input Monitoring is off" if not).
   Without it, his moves, keys and gestures are not seen at all and Esc Esc does nothing, in the terminal too: only
   Ctrl+C in the terminal stops a run. The code now refuses the real cursor, real keys and the real wheel on every
   path in that case (see below). The watcher is created once, when Wingman starts: after allowing the permission,
   restart Wingman ("resume" does not bring it back).
10. **Wingman's panel moved off the target window.** It is no longer a safety condition (see below), but a click
    whose point is under the panel (or a Wingman dialog) is refused, so the task stalls there.
11. **Tell him first,** and on a machine he has left to you, say in the log that his cursor will be used (handoff
    section 2).

## Now enforced in code (S2 branch)

The foreground lane is everything that uses his real cursor, keyboard or scroll wheel: real clicks (a Reactive
model's, the text brain's when only a real click works, a skill's or controller's `click_at`, the click that focuses
a point before typing there), real keys (typing and keys when posting to the app does not work, the last-resort
select-all) and real wheel steps. All of it goes through one place, `lanes.Driver`, and these checks apply to every
path unless a line says otherwise.

- **No foreground lane without the input watcher.** If the event tap is not running (no Input Monitoring, or macOS
  switched it off and it did not come back), nothing is done with the real cursor, keys or wheel, on any path: the
  action is refused with one line saying to allow Input Monitoring and restart Wingman, before anything is brought
  forward and before the etiquette's wait. A Reactive run also pauses on it. If macOS switches the tap off for a moment
  after an action began (a timeout, a secure prompt), the action is called off before its next mouse-down, key press
  or wheel step, and a Reactive run gives the cursor back and says why. A moment when the tap was off does not count
  as a quiet moment for the etiquette. An executor wired without the watcher refuses the foreground lane.
- **"He is active": two rules, by who acts.**
  - Reactive model: the engine's rule is the only one. If he has used the mouse, the keyboard or the trackpad since
    the engine's check, the action is called off, at the latest just before its mouse-down, key press or wheel step.
    There is no wait-then-go-ahead. The cursor is given back, and only "resume" returns it. Before the cursor is first
    taken in a run, it waits and says so.
  - Text brain, skills and controllers (Planner tasks): the etiquette's rule, unchanged. It waits up to 5 s for him
    to be quiet for 1.5 s; if he keeps working it goes ahead anyway and says so ("you kept working; using your
    cursor/keyboard anyway"). For 3 s after, his input pauses the task. This needs the watcher (above). It is the
    owner's rule to change.
- **The task's window, from the task.** The window every real click, key and wheel step must reach is the task's
  window by number, never the window found at the point: the engine pins the target app's focused window when it
  announces the target (at the start of a task, after opening an app or a page, after a setup) and lets go at the end
  of the task; a Reactive model's clicks use the watched window (the frames' pinned window). One hook,
  `pin_task_window`, sets it, for a caller that knows the task's window better.
- **A click lands only in the task's window.** Just before the pointer is moved, and again just before each
  mouse-down, the topmost window at the point that takes clicks must be the task's window, and the app's element at
  the point must be in that window (with two of the app's windows overlapping, the one in front there may be his).
  Anything else refuses the click with one plain line (the same refusal is not repeated in a row): a Wingman window
  that takes clicks, a notification banner, another app's window, another window of the same app (its menus and
  pop-ups too: the window list cannot tell who opened one), or nothing at all. Wingman's windows that let clicks
  through at that moment (the capture anchor, the marker's mark, the pill without its stop button, the panel during
  its click-through) are skipped; other apps' windows never are, transparent or not. The windows at the point are
  read last, after the read of every window. If the window list cannot be read, the click is refused.
  - With the task's window number unknown: the topmost window must not be Wingman's and must belong to the target
    app, and the app must have only one ordinary window at the point; two or more refuse the click. When it goes, the
    log says once that which window it is was not checked.
- **Before the app is brought forward.** What bringing the app forward would not change is checked first, so a click
  refused anyway does not switch his front app: a banner or an always-on-top window over the point, any other app's
  window there when the app is already in front, and the app's element at the point in another window than the task's.
  An ordinary window of another app over the point is moved behind the target by bringing it forward, so it does not
  refuse here; the check after the activation decides.
- **Repeated refusals back off.** After two "covered" refusals in a row (a banner, another window over the point),
  real-cursor actions are refused at once, without bringing anything forward or reading anything, for 1 s, doubling
  with each further refusal up to 8 s. An action that goes through ends the row. For a Reactive model those refusals
  count toward the stall (below).
- **Real keys go only to the task's window.** Just before each real key press: the caller's rule (Reactive: he is
  quiet), the watcher, the target app in front, and its focused window is the task's window by number (with the
  number unknown, an app with more than one window refuses; with one, the log says what was not checked). Releases
  are never held back, so no key stays down.
- **The real wheel scrolls only the task's window.** Just before each wheel step (it moves his pointer to the point
  first): the caller's rule, the watcher, and the click's landing rule at the point.
- **The order inside a click.** The caller's rule and the watcher are asked before the foreground lane is entered;
  where it lands is checked before the activation (what it would not change), before the pointer is moved and before
  each press; for the Reactive model the window is also compared with the frame it decided on just before the
  pointer is moved (after the window reads and the activation that follow the decision; not after the move, where
  the pointer's hover would read as a change). If a click is called off, his pointer is only put back if it is still
  exactly where Wingman moved it: if he moved it, it stays where he put it. If it was called off because of his input
  (or input the watcher could not see), his front app is left as it is (he may have brought the app forward himself);
  otherwise his previous app comes back. A double click stopped between its presses reports that it pressed once.
- **His input around Wingman's own clicks counts.** Only Wingman's tagged events, and untagged mouse-moved events
  that did not move the pointer (no movement in the event, at the point where Wingman put it or where it already
  was), are ignored as Wingman's. Apart from those, his moves, clicks, scrolls and trackpad gestures count, also
  during a Wingman click, except: with the pointer over Wingman's own panel or marker, while one of Wingman's
  dialogs is open, and (pointer moves, clicks and scrolls only) for 0.3 s after he answers one. His key presses
  count except while one of Wingman's dialogs is open, the talk key itself, and a key pressed to record a new talk
  key; a modifier pressed alone does not count.
- **Every Reactive decision is checked against the window now,** the first decision of a run included: it is
  dropped ("changed") when a cell of the region the model was shown differs from the frame it decided on and that
  cell was stable before it. A cell that changed in at least 2 frame-to-frame differences in the 3 s before the
  decision's frame (a clock, a ticker, a blinking caret, an animation), or lies next to one, is ignored; one change is
  not enough to ignore a cell (it may be the change the decision answers). So a status lamp far from the click point
  that flips cancels the decision, and a corner clock does not, with the whole window shown. A frame difference can
  only cancel a decision, never cause one. **A constantly animated target cannot be protected by this check:** a
  change there looks like the clock's. Nor can a lamp that flipped twice in the 3 s before the decision, or one right
  beside a clock.
- **A run that drops everything says so.** When every decision has been dropped (too late, changed, refused as
  covered) for 10 s and at least 10 in a row, one "stalled" line names the reasons, a `reactive` `stall` record is
  written, the status shows it, and the engine's `on_stall` hook is called (for the Planner side). A cloud model's
  run pauses with one line instead of spending on it; "resume" carries on. The stretch ends only when a decision is
  acted on.
- **Dropped presses are visible.** Each one is written as it happens: a `reactive_drop` record with the reason in
  run.jsonl, plus a line in agent.log. The end record has `dropped_presses` and `dropped_actions`, and the benches
  report `dropped_presses` (the reaction task shows it next to `false_starts`). A late reply to an earlier run is
  counted against the run it answered (its record names that run), never against the run or request now going.
- **Reactive keys go only to the watched window and the page it showed.** The focused window must have the watched
  window's number (the first one captured, pinned for the run, so a same-titled window brought forward never becomes
  it), and its title must be the title pinned for the run, less the app's name at its end and an unread counter in
  parentheses or brackets ("(3) Inbox", "[12]", "(99+)"). Anything else that differs is another page ("Game 1" and
  "Game 2", "Score 12" and "Score 13", a mark like "●"), in any script: the keys stop, with one line, and the run
  pauses; "resume" re-establishes and announces the target, and the next run pins its title. A title that cannot be
  read, or is empty, gets no key and pauses too. Without a window number, the title alone decides, said once per run.
  An unknown window gets no key.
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
4. **Window numbers from Accessibility.** The focused window's number (Reactive keys, and the task's window pinned
   when the target is announced) and the number of the window of the element under a click point come back;
   otherwise the log says title-only matching, or that which window a click or key went to was not checked.
5. **The tap's state.** With Input Monitoring off for the app, a run refuses the cursor and pauses with its line
   (saying to restart Wingman). With it on, a forced tap timeout (a long stall of the main thread) gives the cursor
   back with the watcher line.
6. **His input during a click.** A small real move or a trackpad pinch during a Wingman click gives the cursor back;
   Wingman's own click does not give it back by itself (no untagged event of its own away from the click point or
   the pointer's home); a move during a click leaves his pointer where he put it (it is not put back).
7. **The pointer location after a move.** After Wingman's move, the pointer reads back at the click point within
   1 point (the put-back rule depends on it), on a Retina and a non-Retina display.
8. **The frame check before the move.** Activating the app and raising its window does not by itself read as a
   change in what the model was shown (a click that should go through is not called off as "the window changed").
9. **Tabs.** In the watched window, a new tab and another tab selected each stop the keys and pause the run with
   one line; a page whose title only changes a counter keeps getting keys.
10. **The stall line and the clock.** A model shown the whole window, deciding late on a page with a running clock,
    is not stalled by the clock; a status lamp elsewhere on the page that flips after a decision cancels it.
11. **A Planner or skill click with Input Monitoring off.** In Drive mode, with Input Monitoring off for the app, a
    text-brain task on a canvas (where only a real click works) and a skill's `click_at` are each refused with the
    restart line; nothing is brought forward and the pointer does not move. Real keys and the real wheel likewise.
12. **A second browser window overlapping the click point.** With a second window of the same browser in front of
    the task's window at the point, a real click is refused before the app is brought forward (the element there is
    in the other window), and his window is not raised. With the task's window number unknown (check the log), the
    click is refused as two windows at the point.
13. **The target app behind the terminal.** With the terminal over the target window at the click point, bringing
    the target app forward moves the terminal behind it and the click lands in the task's window; then his terminal
    comes back to the front. With the target app already in front and the terminal floating over the point (an
    always-on-top setting), the click is refused before anything is brought forward.
14. **A menu or pop-up of the target app over the point** (an open select, an autocomplete list) refuses the click
    as another window on top; note which window layer it has (this decides whether such menus could ever be told
    apart safely).

