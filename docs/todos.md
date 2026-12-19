# Wingman: status and next steps

One page. Detail and old evidence are in git history (`git log -- docs/todos.md`).
How we work: real runs decide priorities; one agent per fix; an independent check only for code that can touch
Khang's files or windows; short docs.

## Works (real runs on this Mac, 2026-12-18)

- Wickvale RPG, first quest: accept, fight, hand in. The game's own score: quest done in 121 s, 5 kills,
  0 deaths, 13 hits taken, 108 key presses, $0.73 a run. The Planner (gpt-6.3-astra) walks and decides; for
  combat it hands 5 to 20 s phases to the local fast model (Holo) and rewrites its instruction between phases.
- Reaction test (humanbenchmark): the Planner writes the fast model's instruction; it clicks with the real
  cursor; trials under a second.
- Calculator sums; an exact repeat replays its saved skill (14 s, then 8 s, then 7 s).
- New TextEdit notes in about 10 s; his open documents are left alone.
- Told once: an instruction for an app is followed in a new session.
- Browser in a window of its own while he uses the Mac; read a page and answer (19 s).
- A task that goes nowhere ends itself. Spend caps stop a runaway task.

## Harness cleanup (2026-12-18)

Areas a–c done on local main (tag harness-baseline-2026-12-18 → now): src −81 lines, dead code 145 → 122,
unit suite same 3025 tests, 27 s with `-n auto`. Table: eval/results/2026-12-18-after/README.md; Planner rules
and what each guards: rules.md there (each now logs `e:rule_fired`). Real before/after golden run pending
(`uv run python eval/golden.py LABEL`, models pinned). Two window bugs found, not fixed: a window that opened
mid-task can be pinned without confirmation; a tab named only in a correction can be clicked but not read.

## Broken or weak (found by real runs, in priority order)

1. Learning does not pay off yet. A playbook is now saved after a win and reused, but three runs with the
   harness frozen were not faster or cheaper than the first win (121 s, $0.37): 242 s $0.63 (wrote the
   playbook), 156 s $0.72 (used it), and a third that finished the beetles then lost its way and was cut off
   at 320 s ($0.87). A playbook in the prompt does not cut the number of Planner decisions, which is what
   costs. Next: replay the walking segments directly and call the Planner only at milestones.
2. Combat is slow: about one action a second; the fast model is paused while the Planner looks (about 2 s in
   every 5); some phases make no actions; no tonic was drunk at 13 hits taken.
3. No perception helpers for a canvas (HP bar, quest counter, nearest monster), so scripts cannot be written
   for games and the Planner pays for a picture every time.
4. Form task: done but ended "stuck" because the result check had no evidence (raw response page, picture
   withheld while he was typing).
5. A skill is saved for the exact request only: "128 plus 256" does not help "12 times 12".
6. Checked with fakes only: two apps in one task; the shortcut and menu allowlist; "watch me".
7. Junk and false lessons from this morning are still in memory (seven entries).

## Not built or not tested

- Scoring a session on the game's own rewards and revising a controller from it (keep or roll back).
- Long tasks (hours), voice, the panel on the real screen.
- Clean-up: files over 800 lines, README as a product guide.

## Next three

1. Learn from a game run (broken 1), then run the quest twice and compare time, hits and cost.
2. Keep the fast model playing while the Planner looks (broken 2).
3. Perception helpers for canvas games (broken 3).

## Khang decides

- Set today at his request (`~/.config/wingman/config.toml`): Planner gpt-6.3-astra through OpenRouter (his
  OpenAI key by BYOK), real cursor when nothing else works, no confirmations, pictures of any window may go to
  the Planner. The earlier local-only file is kept beside it.
- Remove the seven junk lessons from memory?
- Delete `~/.wingman/runs/20261218-012412-open-textedit-and-write-a-two-line-note/` (holds text of his document)?
