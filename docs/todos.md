# Wingman: status and next steps

One page. Detail and old evidence are in git history (`git log -- docs/todos.md`).
How we work: real runs decide priorities; one agent per fix; an independent check only for code that can touch
Khang's files or windows; short docs.

## Works (real runs on this Mac, 2026-12-18)

- Calculator sum: pass; second run replays its saved skill (4 s of action).
- New TextEdit note, three lines: pass, 11 s, local model. His open documents are left alone.
- "What app is in front": pass, 11 s.
- Browser in a window of its own: opens, navigates, searches (Wikipedia article reached).
- Read a page and answer: pass in 19 s with gpt-6.3-astra; the local model gets stuck.
- Asks before changing a window of his (IntelliJ in front: asked, nothing changed).
- Spend caps: the hourly cap stopped a runaway task.

## Broken (found by real runs, in priority order)

1. No stuck detection for look/find loops: the two-app task (fact from Wikipedia into a TextEdit note) found the
   number, moved to TextEdit, lost its place and looped 67 passes for 41 minutes until the hourly cap.
   Run: `~/.wingman/runs/20261218-112345-find-the-population-of-iceland-on-wikipe`.
2. Moving between two apps in one task loses the working window (same run).
3. "Done" is accepted too easily by the local model (one line passed as "two lines"), and a skill is then saved
   from that wrong run and replayed. A skill must only be saved after a check by a model that can be trusted.
4. Local Planner (qwen3-vl 30B) is weak: cannot pick between two elements with the same label, fumbles
   Calculator's percent key. gpt-5.4-mini also failed the percent task.
5. The spend ledger prices an unlisted model (gpt-6.3-astra) at a high default, so the cap trips early; add real
   prices for the models in use.
6. Shortcut and menu allowlist (merged) and the working window have only been tested with fakes.
7. A bad model name in a config file crashes with a traceback.

## Not built or not tested

- Planner supervising the Reactive Model: checking "done", help when stuck, writing its own scripts (S3).
- Long tasks (hours), voice, the panel on the real screen, "watch me", scripts and macros.
- Repeat-task learning measured properly (five runs kept memory against five fresh).
- The RPG golden test (the Wickvale test game exists; Wingman has not played it).
- Real cursor: never used; 19 watched checks in `docs/real-cursor-checklist.md`.
- Clean-up: files over 800 lines, README as a product guide.

## Next three

1. Fix 1 and 2, then re-run the two-app task.
2. Fix 3 (save a skill only from a trusted check), then the repeat-task learning test.
3. First Wingman run on the Wickvale game.

## Khang decides

- Planner: local only, gpt-5.4-mini (about $0.50 to 1.67 an hour), qwen4 on OpenRouter with zero retention
  (about $0.03 to 0.14 an hour), or gpt-6.3-astra (best so far; price not yet looked up).
- Delete `~/.wingman/runs/20261218-012412-open-textedit-and-write-a-two-line-note/` (holds text of his document)?
- Keep or remove `~/.wingman/prefs.json` (cursor "never", made by the UAT tester).
