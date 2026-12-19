# Wingman: rebuild plan

For the agent that rebuilds Wingman. Read this first. The old code is reference only.

## Goal

A partner on Khang's Mac that he talks to like Jarvis and that can learn to do any task well, given time to
explore and practise. It does a task by hand first, spots what repeats, and builds whatever helps it do the
task better. The ultimate test is playing an RPG for hours and visibly improving.

## Why the first version failed

1. The harness policed the model. In Khang's six live runs on 2026-12-18, every failure was a harness rule
   that blocked, blinded or overruled a frontier model.
2. Proof was fake: 37,000 lines and 3,000 unit tests against fakes, while real requests failed.
3. Each failure got its own mechanism, so the harness became good at our test pages and nothing else.
4. Nothing was scored, so nothing improved. Memory stored text tips.
5. Every move waited about 3 s for a slow model, and Wingman could not run its own code.
6. The panel showed actions, not thinking. Stop took 48 s.

## Principles

1. **A small harness.** It gives Wingman eyes (screen, app text, pixels), hands (keys, mouse, typing, open
   anything), a way to run its own code, a folder that persists, Khang's voice in, and a panel out. Nothing in
   it names an app, a site, a game or a kind of task. Ceiling: 5,000 lines, and smaller is better.
2. **Wingman does whatever it takes.** It may run any code, install tools, search the web, start helper
   agents, and build scripts, controllers or databases. It organises its own folder to fit the task: one note
   for a simple task, a full toolset for a game. The harness prescribes none of this.
3. **Few limits, stated once.** Stop ends everything Wingman started, within a second. The harness enforces
   that one. The rest Wingman is told and trusted to follow: leave Khang's own windows and files alone unless
   he names them, never send password fields, say so before taking his cursor, ask before changing the harness.
4. **Talk to it like Jarvis.** Khang holds the talk key and speaks, or types, at any time. Mid-task, Wingman
   hears it at once and keeps working. The model decides whether it is a request, a correction, a hint or a
   lesson. Wingman decides whether a hint is worth keeping, and says in one line what it did with it. "Watch
   me" works the same way: he shows, Wingman decides what to take from it.
5. **Acting never waits for thinking.** Whatever is acting keeps acting while a slow model thinks. Khang's
   reference for the feel is OpenAI's Skydive.
6. **Improvement is measured.** Every run of a task records its result, and Wingman can read that history.
   Better means a higher score, less time and fewer model calls. Models are settings, not design.
7. **A clean panel that shows thinking.** One conversation: what Khang said, what the agents think, what they
   say to each other, and the outcome. Actions go to the log file only.
8. **Real results decide.** The tests below, run on his Mac, judge every change. Unit tests only for stop and
   for loading his data.
9. **When a real run fails, give Wingman an ability or information, not a rule.** A harness rule is the last
   resort, and it must hold for every task.

## Real tests

Spoken or typed as a user would, three runs each, checked from the app or page and never from Wingman's claim.

| Level | Tests |
|---|---|
| Everyday | Calculator sum · TextEdit note · Wikipedia: find and quote a sentence · httpbin form · Iceland's population into a note (two apps) |
| Live with Khang | open a file he names · a spoken hint mid-task · "watch me" · stop |
| Fast | humanbenchmark reaction test · a public tic-tac-toe game, played until it wins |
| Learning | Wickvale (`src/wingman/bench/pages/vale.html`): the quest, then an hour of play |
| Unseen | Two or three tasks Khang makes up at each milestone, never used while building. These count most. |

## Core metrics

- **Done:** passes out of 3.
- **Speed:** seconds from request to first action; seconds per action; reaction time.
- **Learning:** run 5 against run 1 with the folder kept, compared with five fresh runs: score, time, model
  calls. It counts only if the kept runs improve and the fresh ones do not.
- **Stop:** seconds from "stop" to stopped.
- **Size:** harness lines.

One results table, updated after every milestone. Starting targets: first action under 2 s, stop under 1 s,
reflexes in Wingman's code under 100 ms, Wickvale score rising over five sessions while model calls fall.

## Milestones

Khang watches a real run and signs off before the next one starts.

1. **Talk, act, stop, panel.** Everyday tests pass, by voice, with the thinking visible.
2. **Code, folder, results, hints.** Fast and live tests pass, and a second run is faster than the first.
3. **Wickvale.** Quest done, then the learning metric over five sessions and one hour-long session.

## Working rules

- This branch (`rebuild`) starts empty. The old code stays on `main`; never delete it. Read it with
  `git show main:<path>`. Reuse only what real runs proved: the two input lanes, screen capture,
  speech-to-text, the Wickvale page, `eval/golden.py`, and the macOS facts in `docs/experiments.md`.
- One agent, one milestone. Subagents are Sonnet 5.5 at medium effort, never Fable. No overnight runs.
- Never push. No AI attribution in commits. Tell Khang before anything shows a window or uses his cursor.
- Only one thing drives the desktop at a time. Never edit `~/.wingman` or his config by hand.
- No cost tracking. Docs stay short: this file, a short README and the results table.

## For Khang to confirm

- Limits: is "told and trusted", with only stop enforced, acceptable? Running any code makes the others
  unenforceable anyway.
- Default models: a strong hosted one, called less as Wingman learns?
- What feels janky in today's panel? Show the agent before it builds the new one.
