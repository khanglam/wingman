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

1. Reaction tasks do nothing: on humanbenchmark's reaction test the fast model (Holo, 123 ms a frame) answered
   "wait" 1,407 times in 4 minutes and never clicked to start. Nothing supervises the fast model: no instruction
   check, no "no progress" stop. This is the S3 work and it blocks the RPG test.
   Run: `~/.wingman/runs/20261218-122159-do-the-reaction-time-test-on-humanbenchm`.
2. Wickvale through `wingman bench vale` ends after 10 s with nothing recorded.
3. Local Planner (qwen3-vl 30B) is weak: cannot pick between two elements with the same label, fumbles
   Calculator's percent key, cannot find a fact down a long page. gpt-6.3-astra did the reading task in 19 s.
4. In Background mode a web page cannot be scrolled by wheel; only page keys work.
5. The spend ledger prices an unlisted model (gpt-6.3-astra) at a high default, so the cap trips early; add real
   prices for the models in use.
6. Fixed today but only checked with fakes: two apps in one task; skills saved only from clean runs; the
   shortcut and menu allowlist.
7. A bad model name in a config file crashes with a traceback.

Fixed today and confirmed by a real run: browser tasks while he uses the Mac; typing into an empty document;
a line typed twice; junk lessons; page text cut too short for the result check; a task that loops without
acting now ends (130 s, was 41 min).

## Not built or not tested

- Planner supervising the Reactive Model: checking "done", help when stuck, writing its own scripts (S3).
- Long tasks (hours), voice, the panel on the real screen, "watch me", scripts and macros.
- Repeat-task learning measured properly (five runs kept memory against five fresh).
- The RPG golden test (the Wickvale test game exists; Wingman has not played it).
- Real cursor: never used; 19 watched checks in `docs/real-cursor-checklist.md`.
- Clean-up: files over 800 lines, README as a product guide.

## Next three

1. Planner supervises the fast model (broken 1): writes its instruction, checks progress, stops it when stuck.
2. Fix the Wickvale bench run (broken 2), then the first game run.
3. Repeat-task learning test and "told once" recall, with a hosted Planner doing the result check.

## Khang decides

- Planner: local only, gpt-5.4-mini (about $0.50 to 1.67 an hour), qwen4 on OpenRouter with zero retention
  (about $0.03 to 0.14 an hour), or gpt-6.3-astra (best so far; price not yet looked up).
- Delete `~/.wingman/runs/20261218-012412-open-textedit-and-write-a-two-line-note/` (holds text of his document)?
- Keep or remove `~/.wingman/prefs.json` (cursor "never", made by the UAT tester).
