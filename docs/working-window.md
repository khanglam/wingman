# Which window Wingman works in, and what it may change there

Every task works in one window, its **working window**. Two separate things decide what happens there:

1. **Where it starts** is worked out from your words (`src/wingman/live/where.py`, `place.py`). Words can be
   misread, so they only choose a place; they never give permission to change anything.
2. **The gate** (`yours.py`, inside `ActionRunner.run`) asks before the first change in a task to any window the
   task did not make and you did not point at by an act. Nothing in it comes from your words.

Tests: `tests/test_where.py` (about 400 requests), `test_asking_where.py`, `test_acts_not_words.py`,
`test_changes_ask_first.py`, `test_no_bypass.py`, `test_windows_that_appear.py`, `test_cloud_pictures.py`.

## Where it starts

| Your request | Where |
|---|---|
| A question that needs no window ("what time is it in Tokyo", "how do I take a screenshot", "thanks") | **No window**: answered from what it knows; nothing is adopted or read. To look something up it opens a window of its own. |
| A question about the screen ("what does this error mean", "what is this?") | The window in front. |
| Anything that makes nothing and names no app or site ("click the blue button", "check my email", "summarise this"), or names the app in front ("In TextEdit, make the title bold" with TextEdit in front) | The window in front. Reading it is free; the first change is asked about. A browser in front named for a page ("open Chrome and search for cats") gets a window of its own instead. |
| Making something in a named app ("Open TextEdit and write hello", even "…from here" with TextEdit in front) | A new document or window of its own in that app. |
| Another app that is not in front ("in Mail, archive the first email") | That app's main window, adopted (not a new message); a browser gets a new window unless the request acts on what it shows or quits it. "quit Safari" never opens a window first. |
| A web address or a site ("go to example.com", "play lo-fi on YouTube") | A new window of its own in the browser. |
| A window, tab or file you name ("my YouTube tab", "notes.txt", 'the "Budget" window') | That one; if none matches, it asks. |
| Making something with no app it can tell ("make a new note saying hi"), an app it does not know ("open Flurble"), or a bare "try again" with nothing before it | It **asks where** (below). |

With two apps, the one holding what you point at is the source: "copy this from Safari into Notes" works in the
Safari page in front, and Notes gets its place when the task goes there. "search for X" searches for X; X is never
an app.

**Follow-ups** ("try again", "again", "now make it bold", "undo that", "also …", "the same for …") keep the
previous task's window only if that task ended less than 2 minutes ago (`where.FOLLOW_UP_S`) and the same app is
still in front. "make it bigger" or "send it" (a dummy "it", or just short) is not a follow-up. A follow-up keeps
the place, never a yes, a pointing, or the previous task's "made": its first change there is asked about again.

## Asking where

> Where should I do this? 1 – in a new TextEdit document, 2 – in the window in front (TextEdit: your open
> document), or tell me the app.

The window in front is named by app and kind only, never by its title, and is not offered if you said no to
changing it. An unknown app adds *"I don't know an app called “Brave” on this Mac."* in front. With Wingman's own
terminal in front: *"The window in front is the terminal I'm running in — tell me the app."* Nothing is read while
it waits, and it waits without asking again.

Answers: a number it offered; "the front one", "this one", "the window in front" (that window is then pointed at);
"a new one", "new document"; an app's name ("TextEdit please", "in Notes"); "never mind", "forget it", "cancel" or
"no" (it ends: *"OK, I won't do that."*). "yes", "ok", "resume", "continue" or the panel's Resume choose nothing:
*"Which one? Say 1 or 2, or the app's name."* A number it did not offer: *"That isn't one of the choices. Say 1 or 2,
or the app's name."* A word or two it cannot place: *"I don't know an app called “Flurble”. Say 1 or 2, or the app's
name."* A new request of three words or more replaces the waiting one (*"Leaving that request for your new one."*);
the old request never runs. `wingman run` with no terminal attached ends at once with the question as its ending
and a non-zero exit status.

## Pointing, which only an act does

A window is **pointed** (changed without asking) only when:
(a) you chose it in answer to a question of Wingman's (a number, "the window in front", "use it");
(b) you showed it with "watch me";
(c) a harness pinned it (`pin_target`; the bench pins the window it put in front);
(d) its whole title is a name you gave as a window's name in quotes ('the "Budget" window', 'switch to "Budget"') or
as a file name ("notes.txt"), and then only that window. A quoted word to change or count ('change "Secret" to
"Public"') names no window.
"this document", "here", "click Save", a follow-up, resuming, or a window adopted because it was in front are not
pointing.

## The gate: changes ask first

Before the first change in a task to a window that the task did not make itself and that is not pointed, it asks
once for that window:

> I'm about to type into your open document in TextEdit. OK?

(the verb names the change: "press “Save” in", "click in", "paste into", "save", "close", "reload", "go back in",
"change a setting in"…; the kind is "document", "page" (a browser) or "window"). A yes covers that window for this
task only. A no refuses that window for every change for the rest of the task, and it asks where to work instead
without offering it again. No answer in time counts as no for that action, but the window is not refused.

- **A change** is typing, choosing or adjusting a value, pasting, any press or click on a control except a link, a
  tab the task opened, or a text field it focuses (so unlabelled icon buttons, checkboxes, radio buttons, pop-up
  menus, menu items are changes; a menu item is judged by the window that has the keyboard), any click by position,
  every key or shortcut except the arrows, page and home/end keys (alone or with shift), find (cmd+f/g), select all
  and copy (so Return, Delete, Space, Tab, Escape, cmd+arrows, opt+arrows, cmd+1..9, cmd+l, cmd+w/q/z/v/s/x/r/[/t/n
  are changes). Scrolling, reading and copying are not.
- **The task made it** only if it appeared within 1 s after the task's own action (2 s after its own new-window
  command), with no input of yours in between (and the input watcher running, so that your input could be seen), and
  is the focused window; a window that so appears holding a document (your file its action opened) is worked in but
  still asked about. A new window of its own in Finder, Terminal, iTerm or Mail shows your files, your shell or sends
  as you: asked about too. A window you opened during the task is yours.
- **Exempt apps** are a short list of tools by bundle id: Calculator, Dictionary, Chess. Everything else, Calendar,
  Reminders, Contacts, Photos, Finder and chat apps included, holds your content.
- **Fail closed**: an unreadable window list, a `content()` that raises, no window number (then it asks every
  time), nothing settled yet, an unreadable app id: all count as yours.
- The one action let through unasked is the engine's own new-window command (cmd+n in an app whose table entry is
  cmd+n) while nothing of yours is the target. The same key from a model, in your window, is asked about.
- A dry run says where it would ask: "…; it would ask you first: I'm about to …".

**No path around it**: every action of every model, skill, script, macro and demonstration replay goes through
`ActionRunner.run`; a script's held keys (`w.key_down`) too, with no Accessibility read per key.
`tests/test_no_bypass.py` reads all of `src/` and fails on any direct call to an executor or driver action method,
except a short list each justified there (letting go of held keys on stop, the bench harness's own setup).

## Windows that appear

After every action of the task's that can open a window (a press, a click, a key, a choice), the app's windows are
polled for up to the bound for a new focused one. A dialog that shows 300 ms after a click is the task's: the task
works there while it is open, then goes back. A window that shows later, unfocused, or after your own input is not
the task's; if an action meets it, it says *"A window opened that I can't be sure is mine — say “use it” or point
me at it."* and waits. (The Reactive Model's and scripts' actions are not polled after: for them such a window is
simply not acted in.) Tabs are told apart by their Accessibility element: one you open is yours.

## Pictures for models off the Mac

One rule (`yours._cloud_frame_why`) for the text brain's pictures and the Reactive Model's frames: only the working
window; password fields masked; nothing while you type or secure input is on. A window the task made: nothing until
its own page has loaded. Any other window: only for an app you allowed (*"May I send pictures of your Safari windows
to models that run off this Mac? I'll remember this for Safari."*), with the tab strip located and blacked out (or
nothing sent), never with one of your tabs in front. The bookmarks bar is blacked out, or nothing is sent.

## Per-app answers

"I haven't worked in Stocks before. Use its window?" (an app not in the table below) and the pictures question are
remembered per app in `~/.wingman/capabilities.json`, shown by `wingman memory` and forgotten by
`wingman memory forget --place APP`. Only your own yes or no is kept: never an answer from a run that confirms by
itself (the bench, a dry run, tests), and never a timeout ("not now": asked again next time).

## The confirmation card

The panel's card shows the gate's own sentence. It does not take a keystroke you were typing: the panel is not made
the key window if you typed in the last 3 seconds (then a click answers), and Return counts as Allow only after the
card has been up for 1 second.

## Ten requests and what happens (your TextEdit document in front unless said)

| You say | What happens |
|---|---|
| "what time is it in Tokyo" | Answered; no window read, nothing asked. |
| "summarise this page" (Safari in front) | Reads the page in front; nothing changes, nothing asked. |
| "click the blue button" (Safari in front) | Asks *"I'm about to press “blue” in your open page in Safari. OK?"* |
| "Open TextEdit and write hello from here" | A new TextEdit document of its own; yours is not read; nothing asked. |
| "check my email" | Reads the window in front; before typing there: *"I'm about to type into your open document in TextEdit. OK?"* |
| "make a new note saying hi" | *"Where should I do this? 1 – in a new TextEdit document, 2 – in the window in front (TextEdit: your open document), or tell me the app."* |
| "open Brave and search for cats" (no Brave) | *"I don't know an app called “Brave” on this Mac. Where should I do this? …"* |
| 'in the "Secret plan" window, add a line' | That window, pointed by the quoted name: changed without asking. |
| "go to example.com" | A new browser window of its own, the page there; your tabs untouched. |
| "In Stocks, show Apple" | *"I haven't worked in Stocks before. Use its window?"*, remembered; the first change there is asked about. |

## How each app gives it a place of its own

| App | When the request makes something | Otherwise |
|---|---|---|
| TextEdit, Script Editor, Word, Excel, PowerPoint, Terminal, iTerm, Finder, Stickies, Mail | cmd+n: a new document, window or message | its window in front, adopted |
| Chrome, Safari, Firefox, Edge, Brave, Arc, Vivaldi, Opera | cmd+n: a new window; its pages open as tabs there | the same, unless the request acts on the page or quits: then the window in front |
| Calculator, System Settings, Notes, Messages, Calendar, Reminders, Music, Photos, Podcasts, App Store, Maps, Weather, Clock, Activity Monitor, Contacts, FaceTime, TV, Books, Home, Shortcuts, Slack, Discord, Telegram, WhatsApp, Teams, Zoom, Spotify | its main window, adopted, and what it shows is said ("Working in Notes' main window; it shows your notes.") | the same |
| Preview, Pages, Numbers, Keynote, VS Code, Sublime Text, BBEdit, Xcode | it says it cannot open a new one of its own there and waits | its window in front, adopted |
| any other app | asks once whether to use its window (remembered); never a New command | the same |

An adopted window is never pointed: its first change is asked about (except in Calculator, Dictionary, Chess).

## What was checked on a real Mac, and what was not

Checked read-only on a Chrome started for the purpose: tabs are `AXRadioButton`s under an `AXTabGroup`, the same
tab's element compares equal across reads, tab titles change by themselves, File menus and their shortcuts can be
read. Not checked, because it needs input sent to an app or the panel shown: that a sheet reports `AXSheet` with
its window as parent; how long apps take to show a window after cmd+n or a click (the 1 s and 2 s bounds); how each
browser labels its bookmarks bar; the card's focus and arming behaviour; `wingman run` from a script.
