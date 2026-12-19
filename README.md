# Wingman (rebuild)

An assistant on the Mac that does a task by hand first, then writes its own programs for the parts that repeat, and keeps or rolls back each version based on how it scored. The plan is in `Redesign.md`. The old version is on `main`.

## Run

```
uv run wingman --task <name> "what you want done"
```

- `--task` names the folder `~/.wingman/tasks/<name>`, kept under git. Reusing a name continues that task with its notes, programs and run record (`runs.jsonl`). If left out, it is `scratch`.
- `--model` picks any OpenRouter model. The default is `openai/gpt-6.3-astra`. The key is read from the Keychain (service `wingman`, account `openrouter`).
- Ctrl-C stops the task and any program it started, and lifts held keys.
- Each step prints in the terminal and goes to `~/.wingman/logs/<time>.jsonl`.

## What it can do now

- Run shell commands and any code it writes. Nothing is sandboxed.
- Open a page in its own Chrome window (profile `~/.wingman/chrome`), take screenshots, and send keys to that window in the background.
- Start its own programs, which report back as JSON lines while they run.

## Known gaps

- No UI window yet. Terminal only.
- Background mouse clicks don't reach the window, so tasks have to be keyboard-driven.
- The library assumes Chrome. Other apps' windows aren't supported yet.
- The model's reasoning isn't shown (no streaming yet).
- Tested only on the Wickvale meadow (`uat/`). Over five practice seeds, kills went from 3 per run (v1) to 6 to 7 (v2), and v3 got 9 out of 9 on one seed. v3 on the other seeds and the check on unseen seeds (`uat/test4_confirm.sh`) have not been run.
