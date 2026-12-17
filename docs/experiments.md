# Experiments log

What has been tried, what was measured, and the verdict. Newest first within each section. Hardware for all
numbers: MacBook Pro M3 Max (16-core CPU, 40-core GPU), 64 GB unified memory, macOS 27.2. "First action" =
time from the start of a pass to the first complete action line from the brain.

## Brains (live mode)

| Brain | Runtime | First action (warm) | Judgment | Verdict |
|---|---|---|---|---|
| Qwen3-Omni 30B-A3B 4-bit (`omni`) | mlx-vlm | 1.2–3 s at 768 px screenshots (2.0 s at 1280, 1.6 s at 1024) | **removed from the menu**. Weak: invented grocery items nobody asked for; ignored "don't navigate", retyped the URL and broke the page; lost tic-tac-toe on Easy without blocking an obvious row | fast but not trustworthy on its own |
| Qwen3-VL 32B Instruct q4_K_M (`qwen3-vl`) | Ollama | 10.5–13 s (24 s on the first pass after load) | not yet measured on a full task | too slow for "snappy" |
| Qwen3-VL 30B-A3B Instruct q4_K_M (`qwen3-vl-fast`) | Ollama | 3.5–4 s per pass (16 s on the first pass after load) | won tic-tac-toe in 3 moves, then did not notice the win and kept clicking the locked board | default brain |
| Qwen3-VL 32B in step mode (screenshot loop, coordinates) | Ollama | ~1.1 s per call with the same cached image; grounding test hit 1 of 4 targets (the 3 misses were near-identical tab titles) | — | coordinate clicking is unreliable; use element ids |
| gemma3 12B (step mode) | Ollama | ~3.7 s per step | nested its JSON wrongly until the prompt showed full examples | dropped |

Speech-to-text (`live/ears.py`, Whisper large-v3-turbo on MLX): 5.2 s of speech -> 0.26 s, word-perfect.

## Eyes

- **Chrome page content was invisible** to Accessibility: only toolbar, tabs and bookmarks were read, so the
  brain clicked the only thing it could see (the address bar). Setting `AXManualAccessibility` does nothing in
  Chrome (Electron only). Setting `AXEnhancedUserInterface` returns error -25208 but Chrome still builds its web
  tree ~1.5 s later. Fix: ask, then wait for an `AXWebArea` (perception.py). Page elements are now listed first.
- `NSWorkspace.frontmostApplication()` never updates in a CLI process without a running run loop, so Wingman kept
  reading Terminal while Calculator was in front, and typed into its own terminal. Fix: pump the run loop for
  10 ms before reading.
- Screen capture: `CGWindowListCreateImage` ~10 ms/frame, `CGDisplayCreateImage` ~19 ms, `screencapture` CLI
  ~107 ms. A background app's window can be captured on its own even when covered.
- mlx-vlm can reuse a cached prefix only when the new suffix is text (`_apc_suffix_is_text_only`), so a true
  "append frames to a persistent session" (Skydive's design) is not available; each pass re-reads one frame.

## Hands

- `AXPress` on Chrome web buttons works with Chrome in the background: no pointer movement, no focus change
  (verified on the tic-tac-toe board while Terminal was frontmost).
- Selecting an option in a web `<select>`: options exist only while the menu is open. Focusing it via
  Accessibility and typing the option name ("Medium") with keystrokes posted to Chrome's pid (Chrome in the
  background) DID work: the value read empty right after, but "Medium" a few seconds later. Not yet wrapped as a
  `select` action.
- Keystrokes posted to a background app's pid reach web content (see the select test above).

## Interaction

- Takeover-pause on any mouse movement aborted passes while the model was thinking; on clicks it fired when the
  user answered Wingman's own Allow dialog. Live mode now does not pause on user input at all (it works on its
  target app through Accessibility); Esc Esc and the stop button stop it.
- Batching several actions per pass let the brain play several tic-tac-toe moves without waiting for the bot.
  A batch now ends after every click, open_app and open_url.
- "Reset" on the risky-word list blocked resetting a game; narrowed to "factory reset" / "reset password".

## Task: "In Google Chrome I already have the game opened, play tic tac toe against the bot until you can beat it"

Page: data.bangtech.com/algorithm/tic-tac-toe.htm. Bot = minimax with Easy (random) / Medium (75 % best move) /
Hard (90 %) / Unbeatable (100 %, cannot be beaten, only drawn). Board = 9 HTML buttons whose text is X / O / "".

| Run | Brain | Result |
|---|---|---|
| 1 | omni, before fixes | broke the difficulty menu (blank), played 3 moves in one batch, lost (no block on the bottom row), then looped on a denied Reset |
| 2 | omni, one move per pass, Reset allowed | **won** game 1 (~3 s per move), did not notice, clicked occupied squares, reset, stopped by the loop guard |
| 3 | qwen3-vl-fast | **won** in 3 moves (~3.5–4 s each), did not notice, clicked the locked board until the loop guard stopped it |

| 4 | qwen3-vl-fast + "nothing on screen changed" note | clicked occupied squares 38 times; the note was WRONG (a whole-screen 64x40 thumbnail missed one X appearing), so its correct moves were reported as no-ops; game was a draw and it never reset |
| 5 | qwen3-vl-fast, no-op detection from Accessibility state | resets and replays correctly; **won** game 1 ("Player (X) has won!" in its element list) but ignored it 3 passes, lost game 2 playing squares in reading order |
| 6 | qwen3-vl-fast + mandatory {"check", "complete"} line | ignored the check line entirely; played 5 games taking squares in reading order (no strategy), never won; passes slowed to 7–16 s because Chrome was in the background and the window-only capture is a fresh, larger image each pass |

| 7 | qwen3-vl (32B) | follows the check line and describes the state correctly ("AI (O) has won", resets at the right time), but plays weakly: lost 3 games, won 0 in 14 passes; ~26 s per pass with Chrome in the background (6–8 s on a few passes) |

Verdict so far: the plumbing works (reads the board, presses squares through Accessibility with Chrome in the
background, resets, detects no-ops), but Qwen3-VL 30B-A3B does not reason about the game state or act on a
visible "won" message. Qwen3-VL 32B understands the state and follows the protocol but still plays badly and is
far too slow. Neither local brain is good enough for this task; next lever is a frontier model.

## Routines: can a local model write the program? (simulated tasks, no desktop)

`uv run python scripts/probe_coder.py MODEL --seeds 1 2 -v`. The model gets the request and the screen as text,
writes `def run(w)`, and the simulation (not the program's own claim) decides whether it solved the task.

| Run | Coder | Task | Result |
|---|---|---|---|
| 1 | qwen3-vl (32B) | tic-tac-toe, random opponent | 0 of 3 attempts; ~2 min and ~175 lines per program; read the marks from `value` while they were in `label` |
| 2 | qwen3-vl-fast (30B-A3B) | tic-tac-toe, random opponent | 0 of 3 attempts; 4–12 s per program; filtered `label == "empty"` (the screen text printed "(empty)") and tested for messages that were never on screen ("You win") |
| 3 | qwen3-vl-fast, after the fixes below | tic-tac-toe random, seeds 1–2 | **solved 2 of 2 on the first attempt**, ~3 s per program, 30 lines |
| 4 | qwen3-vl-fast, after the fixes | paginated list (click Next until a row appears, open it), seeds 1–2 | **solved 2 of 2 on the first attempt**, 2–3 s per program, 13 lines |

What changed between runs 2 and 3: one text field per element (`el.text`, `w.find(text=...)`), a screen
description that prints an empty element literally as `text=""`, prompt rules against guessing the wording of
messages, and a grounding check that tells a repair which texts the program looked for that never appeared.
Verdict: the failures in runs 1–2 were caused by an ambiguous screen description, not by the model's ability to
write the loop. Not yet tested: a stronger opponent (the program has to play well, not just legally), and the
real page on the real desktop.
