# Which window Wingman works in, and what it may change there

Every task works in one window, its **working window**. Two separate things decide what happens there:

1. **Where it starts** is worked out from your words (`src/wingman/live/where.py`, `place.py`). Words only choose a
   place; they never give permission to change anything.
2. **The gate** (`yours.py`, inside `ActionRunner.run`) asks before the first change to a window of yours. Nothing
   in it comes from your words.

Whose a window or tab is (the task's to work in, to change unasked, to send a picture of) is answered in one place:
`WorkingWindow` in `working_window.py` ("whose a window or tab is": `usable`, `is_his`, `unsure_of`,
`changed_unasked`, `own_picture`, `his_tab`). Every layer asks it.

Tests: `tests/test_where.py`, `test_asking_where.py`, `test_changes_ask_first.py`, `test_gate_held_keys.py`,
`test_app_wide_commands.py`, `test_gate_gaps.py`,
`test_windows_that_appear.py`, `test_question_count.py`, `test_acts_not_words.py`, `test_no_bypass.py`,
`test_no_bypass_planted.py`, `test_cloud_pictures.py`.

## Where a task starts

These rules apply in order (`where.meant`):

1. A harness pin, or "watch me": that window.
2. **App names first**, the longest name first ("Google Chrome", "Microsoft Word", "System Settings"). An app name
   is never a site or a search term. "open <a word that is no app>" asks (below).
3. **A web address or a site** ("go to example.com", "play lo-fi on YouTube"): a new browser window of its own.
   A site named as a tab ("my YouTube tab") is a name, not an address.
4. **An app named**: the app after in/into/to/with/using, or the only one named. If the request makes something
   there (write, compose, draft, "a new …", "make/create/add/start a …"), a new window or document of its own in that
   app; otherwise that app's main window. Reading from one app into another ("copy the address from Safari and
   paste it in Notes") starts in the source app's window; the task moves to the other app when the model opens it.
5. **No app named, but a standard kind of thing**: an email → Mail, a message or "text Sam …" → Messages, a reminder
   → Reminders, an event, meeting or calendar → Calendar, a note → Notes, writing with nothing to write in ("write a
   poem") → a new TextEdit document. Not when the request points at the screen ("this email").
6. **No window**: a plain question ("how do I …", "what is …", "remind me what …", "translate '…' to …") or a request
   to Wingman itself ("help", "use the local model", "stop listening", "thanks", "yes" with nothing waiting). It is
   answered from what the model knows; nothing is read.
7. **Everything else: the window in front.** If that is the terminal Wingman runs in, the window behind it; if
   there is none, it says *"The only window in front is the terminal I'm running in, so there is nothing for me to
   work in. Click the window you mean and ask again."* A request naming one of your browser tabs switches to that
   tab before anything is read (the click is a change like any other).

The model is never sent a prompt without a real window: if there is none to read, the task ends with *"I have no
window to work in, so I stopped."*

**Follow-ups** ("try again", "now make it bold", "undo that", "also …") keep the previous task's window only if
that task ended less than 2 minutes ago and the same app is still in front. A follow-up keeps the place, never a
yes or anything else that exempts.

How an app gives it a place (`place.OWN_PLACE`): TextEdit, Script Editor, Word, Excel, PowerPoint, Terminal, iTerm,
Finder, Stickies, Mail and the browsers make a new window or document with cmd+n; Calculator, System Settings,
Notes, Messages, Calendar, Reminders, Music, Photos and other library apps have one main window, adopted and said
("Working in Notes' main window; it shows your notes."); Preview, Pages, Numbers, Keynote, VS Code, Sublime Text,
BBEdit and Xcode cannot make one of their own (it says why and waits). Any other app: it asks once *"I haven't worked
in Stocks before. Use its window?"*, naming the window when the app has several (*"Use its window “Watchlist”?"*;
remembered per app; a no ends the task plainly).

## The where-question

Only for an app name it does not know:

> I don't know an app called “chrom” on this Mac. Did you mean Chrome?

(or *"Which app should I use?"* when nothing is close). Nothing is read while it waits, and it is not asked again.
Any reply is first taken as an answer: an app's name anywhere in it ("write it in notes instead please"), "yes" to
the suggestion, "a new one" (in the app in front), "this one" or "the window in front" (adopted, still asked
about before a change), or "no", "never mind", "cancel", "stop" (it ends: *"OK, I won't do that."*; the panel's Stop
too). Anything else asks once more (*"I didn't catch an app name. Which app should I use? Say its name, or “never
mind”."*), then the request ends with a sentence. A reply is never run as a task of its own.

## The gate: changes ask first

In a window that is yours, **everything is a change** except reading, scrolling (the scroll action and
AXScrollToVisible) and waiting: every click (links and text fields included), every key and shortcut (arrows, page
keys, cmd+f/g/a/c included), held keys, menu items, choosing a value. Before the first change in a task to such a
window it asks once:

> I'm about to type “Dear Sam,” into your open document in TextEdit. OK?

The verb names the change ("press “Send” in", "save", "close", "paste into", "type “…” into": the text to be typed,
on one line, shortened to about 60 characters, never a password field's; any other key "make changes in"); a button
is named by its label, never its value; the window's title is added when the app has several windows. A yes covers
that window for the rest of the task; in a browser, that window **and the tab in front**: another tab in front (when
the answer arrives or at any later change) is asked about again. When the tab in front cannot be told (no tab strip
read, as in Arc, or none selected), no yes is kept: every change in that window asks again. A **no** ends the task
with one sentence: *"OK, I didn't change anything in your open document in TextEdit. You can ask me to do it in a new
document instead."* No answer in time ends it the same way (*"I didn't get an answer, …"*), without refusing the
window. A no is refused at every layer (the gate and the guard) for the rest of the task, and a no or no answer
**shuts the gate**: any action that still arrives (a queued Reactive decision, a script still running) is refused by
the gate itself until a new task starts. With no task running the gate refuses every action; the one exception is a
Reactive decision of a run with no task at all (`engine_frames._run_decision`, `st.hosted` false), which only tests
drive (`tests/test_engine.py`, `tests/test_real_cursor_safety.py`): src runs the Reactive loop inside a task.

**Shortcuts and menu items: an allowlist, failing closed** (`yours.ALLOWED_KEYS`, `ALLOWED_MENU`). A key with cmd,
ctrl, opt or fn, or a menu item (by the item chosen: a `select`'s text too), goes on by the window rules only if it is
on a short list of within-the-window commands (copy, paste, cut, undo/redo, select all, bold/italic/underline, find,
save, close, reload, zoom, cmd+t, cmd+l, cmd/opt+arrows). Anything else (quit, log out, Close All, Merge All Windows,
a label in another language, a key that cannot be read) asks one question naming it, every time, in every window,
the task's own too: *"I'm about to press cmd+q in TextEdit. OK?"*. A yes is for that one action (in a window of his
it also covers the window). cmd+w or Close in a browser window the task made asks while a tab of his is in it; a tab
cmd+shift+t brings back is his. This is the gate, so it holds under `--confirm never`.

A window is **exempt** (changed without asking) only by an act, never by words (quotes and file names included):

- the task made it: a window of the engine's own new-window step, except in Finder, Terminal, iTerm and Mail (their
  new windows show your files, your shell, or send as you); a sheet hanging from such a window; a later standard
  window holding no document that its own action opened in an app where it already made one. In a browser window it
  made, a tab you opened there (or one that appeared since the last read), or one cmd+shift+t brought back, is yours;
- you chose it answering Wingman's own question about it: a yes to "Use its window?" just now, or "use it" (only
  those exact words) about a window that opened that it can't be sure of;
- "watch me", or a harness pin;
- a standard window of Calculator, Dictionary or Chess (never their panels or sheets).

Anything else that appears is yours: a Save or Open panel or a sheet over your window, any panel (Get Info, a
settings panel), a document its action opened, anything in an app where the task made no window. Whatever cannot be told counts as yours: a role or content that cannot be read, no window number (then it
asks every time), nothing settled yet.

A key, typing or a menu item with no element is judged by the window that has the keyboard at the moment of acting;
if that cannot be told it is yours. **Held keys** (key_down, key_up, hold repeats), and only they, read which window
has the keyboard (and its front tab) at most every 250 ms, and again after any decision (a yes, a no, its own new
window): 2000 held keys over 10 seconds make 41 focus reads and 42 tab reads (with the fakes, about 8 µs per key for
the whole runner). So for up to 250 ms after he clicks into another window of the same app, or switches tabs, held
keys may still go to the window that had the keyboard at the last read, if that one was exempt or confirmed; nothing
shorter is promised. Every other action, a Reactive run's clicks and keys included, reads afresh: 2000 Reactive
clicks make 2002 tab reads (about 46 µs per click with the fakes; a real Accessibility read costs more and is not
measured here). If the focused window cannot be read, held keys go only into an exempt or confirmed
window that had the keyboard at the last read that could tell; otherwise *"I can't tell which window has the
keyboard, so I'm not pressing keys there."*

When the gate asks about an action that the risky-label confirmation would also ask about ("Send", "Delete",
"Submit"), it is **one card**. The risky-label confirmation is otherwise unchanged, in plain words: *"I'm about to
press “Send” in Mail. OK?"*

The one action let through unasked is the engine's own new-window command while nothing of yours is the target. A
dry run says where it would ask.

open_url opens http, https and about:blank; never a browser's own pages (chrome://, about:config, edge://, arc://,
brave://, an extension's), which hold your passwords, history and settings (`browsers.check_address`).

**No path around it**: every action of every model, skill, script, macro and demonstration replay goes through
`ActionRunner.run`. `tests/test_no_bypass.py` reads all of `src/` and fails on any direct or aliased call to an
executor or driver action method, raw input calls (Quartz, Accessibility), AppleScript keystrokes, opening URLs
through NSWorkspace or `browsers.send`, `driver.run`, `runner._execute` or a driver's backend, except a short list
each justified there.

## Windows that appear

Nothing waits after an action. A new window of the working app is looked for at the next read and before the next
action, until the next action: the focused one, with no input of yours since that action began (and the input
watcher on), is where the task works while it is open, then it goes back. It is the task's own only by the rules
above. Any other new window is one it can't be sure of; an action that meets it says *"A window opened that I
can't be sure is mine — to have me work in it, click it, then say “use it”."* and waits.

## `wingman run`

With a terminal, questions come as a dialog showing the same sentence. With no terminal (a script or a pipe), any
question (where, the gate, "Use its window?", pictures) ends the task at once with the question as its ending and
*"To run it without a question, name the app in the request (“in TextEdit, …”), or run wingman run in a terminal so
you can answer."*; no dialog is shown, and the exit status is 2 (a failure is 1).

## Pictures for models off the Mac

One rule (`yours._cloud_frame_why`) for the text brain's pictures and the Reactive frames: only the working window;
password fields masked; nothing while you type or secure input is on. A window the task made: nothing until its own
page has loaded. Any other window: only for an app you allowed (asked once, remembered), with your tabs' strip and
the bookmarks bar blacked out, or nothing is sent.

## Only verifiable on a real Mac

These are implemented and tested with fakes, but not checked against real apps (that needs input sent to apps or
windows shown): that a sheet is listed by Quartz as its own window and found as an `AXSheet` child of its window
with that number (`MacDesktop.role`); which apps give their Save, Open, Get Info and Settings windows a subrole other
than `AXStandardWindow`; the front-to-back order of `MacDesktop.apps_in_front`; whether a 250 ms old focus answer is
ever wrong for held keys in practice; the card's focus and arming behaviour; `wingman run`'s dialog and exit status
from a real script.

## Known limits

- Settings or Get Info windows may qualify as "a standard window holding no document" its own action opened (made):
  needs a real Mac to tell their subroles.
- Scrolling a web page sent as arrow or page keys is a change (asked about); only the scroll action is not.
- open_url may add its tab to his front browser window (the browser's most recent window).
- The bench harness's confirm answers yes for any window, so a bench run never exercises a no.
- Pictures of a Save sheet on a window the task made follow the made window's rule (no rule of their own).
