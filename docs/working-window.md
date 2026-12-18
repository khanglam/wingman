# Which window Wingman works in

Every task works in one window, its **working window**. Wingman never reads or changes your other windows and
tabs unless your request points at them. Code: `src/wingman/live/place.py` (the decision and the per-app table),
`src/wingman/live/working_window.py` (the pin, the guard, the picture). Tests: `tests/test_working_window.py`.

## The rules

**R1. Nothing is read until the working window is settled.** Until then nothing of a window that was open
before the task is read: no element read, no screenshot, no instant-table read, nothing in a prompt or a file.
While it waits, the window is *withheld*: reads come back empty and nothing is captured.

**R2. Which window your request means** (`place.meant`, checked against a table of 33 requests):

| Your request | Working window |
|---|---|
| names no app and no site ("scroll down", "click Submit") | the window in front when you asked |
| points at it: "this document", "the current page", "the front window", "here" | the window in front when you asked |
| names a window, tab or file: a quote, "my YouTube tab", "notes.txt" | that one (a tab: switched to by the tab strip alone) |
| gives a web address or names a site ("example.com", "on YouTube") | a window of its own in the browser, the page a tab there |
| names an app ("Open TextEdit and write...", "In Calculator...") | a place of its own in that app (R3) |

- Pointing words count only with a window noun (document, page, tab, file, note, email...). They never count
  inside quotes or in the text to type: "type this text: hello", "write this note: buy milk", "put this one at the
  top", "a note saying I like this page" do not point at a window.
- Names come only from a quote, "my / the" + title words + a window noun, or a file name. Never "new", "next",
  "other" and the like ("open a new tab" names nothing).
- An app counts as named if it is running (any spelling) or installed and written as its name ("open Weather";
  "check the weather" is not the Weather app).
- Pointing wins over a named app: "copy this page into TextEdit" works in the page in front; TextEdit gets a
  place of its own when it is opened.
- A web address opens in a tab of the task's own window, never by navigating one of your tabs, unless you say "in
  this tab". With the browser running and no window of the task's in it, that window is made first (cmd+n), so the
  page opens there (it is the browser's most recent window); open_url (browsers.open_in) is the one thing that
  opens a page, and the page counts only if it shows in the working window (the window open_url saw it in, or a new
  tab there told by its element). A page that lands in another window is not followed, and that is said. A browser
  that was not running is launched by open_url: if it reopens your windows at launch, no tab can be told for
  Wingman's, so it asks (one window with one tab is taken as the address's). When the working window is one of
  yours that you pointed at ("this page", "my YouTube tab"), further pages open as tabs in it, and R5 guards your
  tabs there.

**R3. A place of its own, by the app's own means** (table below). After the command Wingman waits until the new
window (a new window number) or new tab (a selected tab that was not there, told by its Accessibility element,
never by title) is actually seen, up to 3 s (15 s after launching the app). If none shows, it says so in one line
and waits. An app that is not running is launched first; its first window is waited for, and the windows it
reopens by itself at launch are yours.

**R4. Windows that appear during the task.** A window of the app that appears after one of Wingman's own actions
(a Save dialog, a sheet, a compose window, a new document, a popup) is the task's. If it is the one in front, it
is the working window while it is open ("working in the “Save” window while it is open"), and when it closes
Wingman goes back to the window it came from without stopping. No automatic step ever moves the task to a window of
yours on its own: if the working window disappears, Wingman says so and waits. "Resume" after it asked means the
window in front. Showing it how ("watch me") is pointing: the window you showed it in becomes the working window.

**R5. Your tabs.** Only a window of yours that your request points at has tabs of yours in the working window (a
window the task made has none: your windows are simply other windows, never read, captured or acted in). Your tabs
are the tabs in the working window at its first read (by Accessibility element, by position where there is none). On
every read, if one of your tabs is in front and your request did not name it, nothing of it is read or written;
Wingman says so in one line and selects its own tab again. Your tabs' titles are shown to the model as "(one of your
tabs)", and a picture of that window for a model that leaves the Mac has its tab strip blacked out (nothing is sent
while one of your tabs is in front or the strip cannot be located). Clicking one of your tabs, and tab-switching
keys (ctrl+tab, cmd+1–9, cmd+opt+arrows, cmd+shift+[ ]), are refused unless your request names the tab.

**R6. When it cannot tell, it is yours.** A window that cannot be matched to its window number, or whose content
cannot be told, is treated as yours. A browser read that came back without its tab strip is not passed on while
you have tabs there. Whether an unknown app's window holds a document is told from what it has (a document
attribute, a text area), never by reading what it holds.

**R7. Nothing of yours on disk.** The run log, the agent log, the panel's events, saved skills and lessons carry
only the titles of windows it works in (adopted or its own). Refusals do not name your pages.

**R8. Input goes only to the working window.** The working window's number is the one window every real click,
key and wheel step must reach (none at all while it is withheld), and keys posted to the app with no element go only
while it has the keyboard; how each input is checked, and when, is in `docs/real-cursor-checklist.md` ("The task's
window is the working window"). A resumed long task carries on in the window it had (its saved number and title), or
asks; it never makes a new place.

## How each app gives it a place of its own

| App | What it does |
|---|---|
| TextEdit, Script Editor, Word, Excel, PowerPoint, Terminal, iTerm, Finder, Stickies | cmd+n: a new document or window |
| Chrome, Safari, Firefox, Edge, Brave, Arc, Vivaldi, Opera | cmd+n: a new window of its own; its pages then open as tabs there |
| Calculator, System Settings, Notes, Mail, Messages, Calendar, Reminders, Music, Photos, Podcasts, App Store, Maps, Weather, Clock, Activity Monitor, Contacts, FaceTime, TV, Books, Home, Shortcuts, Slack, Discord, Telegram, WhatsApp, Teams, Zoom, Spotify | its main window is adopted, and said: it has no other |
| Preview | asks: it has no empty document to open |
| Pages, Numbers, Keynote | asks: a new document starts with a template to choose |
| VS Code, Sublime Text, BBEdit | asks: a new file opens in your window, next to your files |
| Xcode | asks: a new file asks for a template and a place to save it |
| any other app | its window holds no document (a tool): adopted. Else cmd+n if its File menu has a New item on cmd+N (read through Accessibility); else it asks |

"Asks" means: one plain line saying why, then it waits. Open a window yourself and say resume, or say which window
to use.

## What was checked on a real Mac, and what was not

Checked read-only on a Chrome started for the purpose (its own profile, nothing typed or clicked): tabs are
`AXRadioButton`s under an `AXTabGroup`; the same tab's element compares equal across reads and different tabs do
not; tab titles change by themselves (Chrome appends "- Memory usage - 15.8 MB"), so titles cannot tell tabs apart;
the File menu's items and their shortcuts can be read; reading a window's tabs takes about 12 ms.

Not checked, because it needs input sent to an app: that a sheet or a Save panel shows up as a new window number
(Wingman treats it either way: as a new window, or as part of the window it is attached to); that clicking a tab
through Accessibility selects it in every browser; how long apps take to show a window after cmd+n.
