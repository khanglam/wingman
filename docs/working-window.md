# Which window Wingman works in

Every task works in one window, its **working window**. Wingman never reads or changes your other windows and
tabs unless your request points at them, and when it cannot tell what you mean, **it asks** — it never falls back
to the window in front. Code: `src/wingman/live/where.py` (the words), `place.py` (settling the place, the per-app
table), `yours.py` (changes and pictures), `working_window.py` (the pin and the guard). Tests:
`tests/test_where.py` (184 requests), `test_asking_where.py`, `test_changes_ask_first.py`,
`test_windows_that_appear.py`, `test_cloud_pictures.py`, `test_working_window.py`.

## The rules

**D1. Fail toward asking.** Nothing of a window that was open before the task is read until the place is settled.

- The window in front only on positive evidence: a pointing word with a window noun ("this page", "the current
  document", "that email"), "here", an on-screen question ("what does this say", "what's on my screen"), or a direct
  UI instruction with no app, site or making in it ("click Save", "scroll down", "close this", "type hi in the
  search box").
- A window, tab or file you name (a quote, "my YouTube tab", "the document called Budget", "notes.txt"): that one;
  if no such window is open, it asks.
- A web address or a site: a window of its own in the browser. An app it can resolve: a place of its own there.
- Everything else asks one question with the concrete choices, and reads nothing meanwhile: *"Where should I do
  this? 1 – in a new TextEdit document, 2 – in the window in front (TextEdit: your open document), or tell me the
  app."* The window in front is named by app and kind only, never its title. Your answer (a number, "the window in
  front", "new", an app, an address) settles it and the request goes on without retyping.
- A colon marks text to type only after a typing verb or "this X:" ("type: …", "write this note: …"); "Please do
  this: …" and "Note: …" are not text to type.

**D2. Follow-ups keep their place.** "try again", "now make it bold", "undo that" (and any short request right after
another) work in the previous task's window if it is still open; if it is gone, the previous request's decision is
made again. With no previous request they are asked about.

**D3. App names.** One function (`where.app_in`) for everyone. An app is named after "open", "launch", "in", "on",
"use", "with", "switch to"…, as "the X app", or written as its proper name; words that are also app names (notes,
messages, mail, music, photos, maps, home, clock, preview, pages…) are just words otherwise. "Text Edit",
"textedit", "Brave", "Chrome", "VS Code", "Word" all resolve; ties are broken the same way every time (running,
then shorter, then alphabetical). "X.txt", "X.app" and e-mail addresses are never apps or sites. "open Flurble"
with no Flurble asks ("I don't know an app called “Flurble” on this Mac…").

**D4. Changes to your windows ask first, whatever the wording.** The first typing, value change, editing key or
button, paste, save or send into a window that was open before the task and holds your content asks once for that
window: *"I'm about to type into your open document in TextEdit. OK?"* — unless you pointed at it (a window noun,
"here", a name, choosing it when asked, resume after being asked, "watch me", a harness pin). "No" withholds it and
asks where instead. Reading the window in front after a "front" decision stays allowed. It sits in
`ActionRunner.run`, so every brain, skill, script and the instant table is held to it.

**D5. Windows and tabs that appear.** A new window is the task's only if it appeared within 1 s of the task's own
action ending (2 s after its own cmd+n), you gave no input meanwhile, and it is the focused one. A long action does
not widen that. Anything else is yours: not read, captured or acted in. Tabs are tracked by identity on every read:
one you open later, in any window, is yours.

**D6. Apps.** Each app gets a place of its own by its own means (table below). Mail gets a new message window. A
library or chat app's main window is adopted with one line saying what it shows ("Working in Notes' main window; it
shows your notes."). An app not in the table is never sent a New command; it asks once *"I haven't worked in Stocks
before. Use its window?"* and remembers per app (`~/.wingman/capabilities.json`, shown by `wingman memory`, forgotten
by `wingman memory forget --place APP`).

**D7. Pictures for models off the Mac fail closed.** Only the working window, password fields masked, nothing while
you type. A window of yours: only for an app you allowed (asked once: *"May I send pictures of your Safari windows to
models that run off this Mac? I'll remember this for Safari."*), with the tab strip located and blacked out, never
with one of your tabs in front. A browser window the task made: nothing of its start page (your most-visited sites,
account, bookmarks) until its own page has loaded. The bookmarks bar is blacked out, or nothing is sent.

**D8. Smaller guarantees.** No read with no app named while anything is withheld or a task is active. With your
terminal (where Wingman runs) in front it says so: *"The window in front is the terminal I'm running in — tell me
the app."* A sheet on the working window counts as that window for keys. "remember …" files its lesson from the
window's title and address, not a read of it. Input goes only to the working window (`docs/real-cursor-checklist.md`).

## Ten requests and what happens

| You say | What happens |
|---|---|
| "summarise this page" | Reads the page in front (pointing). |
| "click the blue button" | Works in the window in front; before a change there it asks once (D4). |
| "Open TextEdit and write hello" | A new TextEdit document of its own; yours are never read. |
| "Please do this: open TextEdit and write hello" | The same: the colon is not text to type. |
| "make a new note saying hi" | Asks where (1 – new document in the app in front, 2 – the window in front, or an app). |
| "open Brave and search for cats" (no Brave) | "I don't know an app called “Brave” on this Mac." and the same question. |
| "summarize my Slack messages" | Never the Messages app; a window or tab named Slack, else it asks. |
| "try again" after a task | The previous task's window; if it closed, that task's decision again; never the front one. |
| "go to example.com" | A new window of its own in the browser, the page there; your tabs untouched. |
| "In Stocks, show Apple" | Asks once whether it may use Stocks' window, and remembers. |

## How each app gives it a place of its own

| App | What it does |
|---|---|
| TextEdit, Script Editor, Word, Excel, PowerPoint, Terminal, iTerm, Finder, Stickies, Mail | cmd+n: a new document, window or message |
| Chrome, Safari, Firefox, Edge, Brave, Arc, Vivaldi, Opera | cmd+n: a new window of its own; its pages open as tabs there |
| Calculator, System Settings, Notes, Messages, Calendar, Reminders, Music, Photos, Podcasts, App Store, Maps, Weather, Clock, Activity Monitor, Contacts, FaceTime, TV, Books, Home, Shortcuts, Slack, Discord, Telegram, WhatsApp, Teams, Zoom, Spotify | its main window is adopted, and what it shows is said |
| Preview, Pages, Numbers, Keynote, VS Code, Sublime Text, BBEdit, Xcode | asks: no empty document of its own, or a new one opens in your window |
| any other app | asks once whether to use its window (remembered); never a New command |

## What was checked on a real Mac, and what was not

Checked read-only on a Chrome started for the purpose: tabs are `AXRadioButton`s under an `AXTabGroup`, the same
tab's element compares equal across reads, tab titles change by themselves (so tabs are told by element, never
title), File menus and their shortcuts can be read. Not checked, because it needs input sent to an app: that a sheet
reports `AXRole` `AXSheet` with its window as `AXParent`; how long apps take to show a window after cmd+n (the 2 s
bound); how each browser labels its bookmarks bar (looked for as a toolbar or group named Bookmarks or Favorites).
