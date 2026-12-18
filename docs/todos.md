# Wingman: status and next steps

One page. Detail and old evidence are in git history (`git log -- docs/todos.md`).
How we work: real runs decide priorities; one agent per fix; an independent check only for code that can touch
Khang's files or windows; short docs.

## Works (real runs on this Mac, 2026-12-18)

- Calculator sums: pass; an exact repeat replays its saved skill (14 s, then 8 s, then 7 s).
- New TextEdit notes: pass in about 10 s, local model. His open documents are left alone.
- Told once: "end every TextEdit note with …" is filed for TextEdit and followed in a new session (22 s).
- "What app is in front": pass, 11 s.
- Browser in a window of its own while he uses the Mac: opens, navigates, searches.
- Read a page and answer: pass in 19 s with gpt-6.3-astra; the local model gets stuck.
- Asks before changing a window of his (IntelliJ in front: asked, nothing changed).
- A task that goes nowhere ends itself with a plain line (130 s; the fast model's run in 70 s).
- Spend caps: the hourly cap stopped a runaway task.

## Broken (found by real runs, in priority order)

1. With cursor use "Never", Wingman cannot click a spot on a web canvas, and keys do not start a canvas game.
   The reaction test (humanbenchmark) and the Wickvale game both stop here. The Planner now writes the fast
   model's instruction and steps in, but its step needs a click. Needs either clicks posted to the app without
   the real cursor, or a watched real-cursor session (19 checks in `docs/real-cursor-checklist.md`).
   Runs: `~/.wingman/runs/20261218-124601-…`, `~/.wingman/bench/runs/20261218-124722`.
2. `wingman bench vale` runs the slow step brain (7 s a thought), not the fast model.
3. Local Planner (qwen3-vl 30B) is weak: names elements that are not there, cannot pick between two with the
   same label, fumbles Calculator's percent key. gpt-6.3-astra did the reading task in 19 s.
4. A skill is saved for the exact request only: "128 plus 256" does not help "12 times 12".
5. The spend ledger prices an unlisted model (gpt-6.3-astra) at a high default, so the cap trips early.
6. Fixed today but only checked with fakes: two apps in one task; the shortcut and menu allowlist.
7. A bad model name in a config file crashes with a traceback. Lessons that only restate the screen are still
   written after a corrected run.

## Not built or not tested

- Planner supervising the Reactive Model: checking "done", help when stuck, writing its own scripts (S3).
- Long tasks (hours), voice, the panel on the real screen, "watch me", scripts and macros.
- Repeat-task learning measured properly (five runs kept memory against five fresh).
- The RPG golden test (the Wickvale test game exists; Wingman has not played it).
- Real cursor: never used; 19 watched checks in `docs/real-cursor-checklist.md`.
- Clean-up: files over 800 lines, README as a product guide.

## Next three

1. Clicks and keys into a web canvas (broken 1), then re-run the reaction test and the game with the fast model.
2. A hosted Planner as the default beside the local fast model (broken 3 and 5).
3. Skills that take the numbers or words of a request as inputs (broken 4).

## Khang decides

- Planner: local only, gpt-5.4-mini (about $0.50 to 1.67 an hour), qwen4 on OpenRouter with zero retention
  (about $0.03 to 0.14 an hour), or gpt-6.3-astra (best so far; price not yet looked up).
- Delete `~/.wingman/runs/20261218-012412-open-textedit-and-write-a-two-line-note/` (holds text of his document)?
- Keep or remove `~/.wingman/prefs.json` (cursor "never", made by the UAT tester).
