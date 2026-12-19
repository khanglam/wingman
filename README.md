# Wingman (rebuild)

An assistant on the Mac that does a task by hand first, then writes its own programs for the parts that repeat, and keeps or rolls back each version based on how it scored. The plan is in `Redesign.md`. The old version is on `main`.

## Run

```
uv run wingman live          # the app: window, menu-bar icon, a session that takes request after request
uv run wingman "request"     # one task in the terminal (add --task NAME to pick its folder)
```

- Type in the window, or hold right Option and speak (words show while you hold; Whisper's transcript is sent on release). A message sent while Wingman works reaches it at its next step.
- Stop: the Stop button, the menu-bar item, or control-option-command-period. Everything Wingman started ends within a second.
- Each task has a folder `~/.wingman/tasks/<name>` kept under git, with Wingman's notes, its programs and the run record `runs.jsonl`. Progress in the window charts each run's `score`.
- Settings (model, talk key) live in `~/.config/wingman/settings.json`. The OpenRouter key is read from the Keychain (service `wingman`, account `openrouter`).
- Each step goes to `~/.wingman/logs/<time>.jsonl`.

## What it can do

- Run shell commands and any code it writes. Nothing is sandboxed.
- Open pages in its own Chrome window, or work in any app's window (`use_app`). Keys and typing go in the background; a click takes the real cursor for a moment and puts it back.
- Wait while you type or move the mouse. Black out password fields in what it sees.
- Write its own programs, which report back while they run.

## Not built yet

- A signed launcher app (run it from the terminal for now), speaking answers aloud, a settings form beyond model and talk key.
- The model's own reasoning: OpenAI models return it only encrypted, so the window shows a one-line "why" Wingman gives with each step.

## Tested

- Wickvale meadow (`uat/`): over five practice seeds, kills per run went from 3 (v1) to 6 to 7 (v2), and v3 got 9 out of 9 on one seed. The check on unseen seeds (`uat/test4_confirm.sh`) has not been run.
- Session, mid-task messages, Stop within 0.8 s, voice from recorded speech, background typing and password blackout were each checked in a real run. Typing in the window and the talk key held by hand have not been tried by a person yet.
