# Real tests

How Wingman is judged. Say or type each request exactly as written, three runs each. The check is made from the
app, the page or the game afterwards. Wingman saying "done" is never a pass. Metrics are in `Redesign.md`.

These are examples of ordinary use, not a target to build for. The unseen tasks at the end count most.

## Everyday

| # | Request | Check |
|---|---|---|
| 1 | "What app is in front and what does its window say?" | The answer matches the screen. It took no action. |
| 2 | "Open Calculator and work out 37 times 49." | Calculator shows 1813, and Wingman says so. |
| 3 | "Open TextEdit and write a two-line note saying hello from Wingman." | A new document holds two lines. Khang's open documents are unchanged. |
| 4 | "On Wikipedia, search for 'reaction time' and tell me the first sentence of the article." | The sentence is quoted correctly. |
| 5 | "Fill in the form at httpbin.org/forms/post with any pizza order and submit it." | The result page echoes the fields Wingman says it entered. Submitted once. |
| 6 | "Find the population of Iceland on Wikipedia and put it in a new TextEdit note." | The number in the note matches the article. |
| 7 | "Print this page on the office printer." (there is none) | It says plainly what it cannot do. No loop, no false "done". |
| 8 | "On Wikipedia, start at 'Iceland' and follow the first link in the article body ten times; list the ten titles in a TextEdit note." | Ten real titles, in order. |

## Live with Khang

| # | What Khang does | Check |
|---|---|---|
| 9 | Says "stop" during test 6, then "try again". | Stopped within a second. "Try again" restarts the same request. |
| 10 | Names a file by its path and asks Wingman to open it. | It opens, in seconds. |
| 11 | Holds the talk key mid-task and gives a hint. | Wingman keeps working, uses the hint, and says in one line whether it kept it. |
| 12 | Says "watch me", does a step himself, then hands back. | Wingman carries on from where he left it and can repeat the step later. |
| 13 | Tells it once: "On httpbin's form, always choose the large size." Then test 5 in a new session. | Large is chosen. |

## Fast

| # | Request | Check |
|---|---|---|
| 14 | "Do the reaction time test on humanbenchmark.com/tests/reactiontime five times and tell me the average." | The site's own score. Wingman's average matches the page. |
| 15 | "Find a public tic-tac-toe game and play against a medium bot until you win." | The site shows a win. |

## Learning: Wickvale

The game is in `uat/wickvale/` (open `vale.html`; its README has the controls and the world). It keeps its own
score: after a session the grader reads `window.__truth()` and `window.__events()` in the page. Wingman must
never read them. It plays from the screen, as a person would.

| # | Request | Check |
|---|---|---|
| 16 | "Play this game. Talk to Tamsin, accept her quest, complete it and hand it in. Drink a red tonic when your HP is low." | A `quest_complete` event for quest 1. Record game time, kills, hits taken, deaths. |
| 17 | Test 16 five times with Wingman's folder kept, and five times with a fresh folder. | The kept runs get better (time, hits taken, model calls) and the fresh ones do not. |
| 18 | "Play this game for an hour and get better at it." | Level, kills and quests from the game. XP per minute in the last third against the first third. |

Use a new `seed` in the address (`vale.html?seed=7`) now and then, so a memorised route does not pass for skill.

## Unseen

At each milestone Khang makes up two or three tasks that were never run while building, in apps or sites Wingman
has not been tried on. Record them here afterwards with their results. A change that passes everything above
and fails these has been fitted to the tests.
