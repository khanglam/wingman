# Wingman (rebuild)

An assistant on the Mac that does a task by hand first, then writes its own programs for the parts that repeat, and keeps or rolls back each version based on how it scored. The plan is in `Redesign.md`. The old version is on `main`.

## Run

```
uv run wingman live          # the app: the bar, the menu-bar icon, a session that takes request after request
uv run wingman "request"     # one task in the terminal (add --task NAME to pick its folder)
scripts/make_app.sh          # builds ~/Applications/Wingman.app, so it starts without a terminal
```

- **Ask.** Type in the bar, or hold the talk key (right Option unless you record another in Settings) and speak. Your words show while you hold. A message sent while Wingman works reaches it at its next step. It remembers the whole session.
- **Stop.** The word "stop" while it works, control-option-command-period, Stop in the bar or in the menu-bar menu. Everything it started ends within a second.
- **Watch me.** Ask it to watch, do the task yourself and talk it through, then say or type "done". It records screen pictures and where you clicked, never your keys or typed text.
- **Progress** (cmd-P) charts the `score` of each run, for any task. **Settings** (cmd-comma): talk key, models, speaking, pictures.
- Esc folds the bar, then hides it. It comes back when Wingman speaks, when you hold the talk key, or from the ✦ in the menu bar.

## Where things live

- `~/.wingman/tasks/<name>`: one folder per task under git, with Wingman's notes (`README.md`), its programs and the run record `runs.jsonl` the core writes.
- `~/.wingman/khang.md`: what you told it once and your preferences. Wingman keeps it, and it's shown with every request.
- `~/.wingman/logs/<time>.jsonl`: every step, its result and what was said. `~/.wingman/shots/`: what Wingman saw in the last ten minutes, deleted after that. Neither goes in git.
- `~/.config/wingman/settings.json`: model list, talk key, speaking, pictures. The OpenRouter key is read from the Keychain (service `wingman`, account `openrouter`).

## Behaviour worth knowing

- **Speaking.** Wingman speaks answers, questions and endings with the Mac's own voice, only when you spoke to it last. Holding the talk key cuts it off.
- **Pictures.** With the setting off, no screenshot goes to any model. Wingman then can't see the screen and works only through text, files and its own programs.
- **Helpers.** It can hand routine steps to a cheaper model (gpt-5.4-mini by default). Claude models are refused.
- **Windows.** It never closes anything when a task finishes. Quitting Wingman closes its own Chrome and any app it started, but not apps that were already running.
- **Long sessions.** When a conversation grows long, it starts fresh from the task folder, the run record and the recent words with you.
- **Starting.** It says which macOS permission is missing, and offers to resume a long request the last session didn't finish. If the model or the network is down, it says so once and keeps trying.
- **Input.** It waits while you type or move the mouse, and blacks out password fields in what it sees. Keys and typing go to the target app in the background. A click takes the real cursor for a moment and puts it back.

## Not built, and why

- **A stable signature for Wingman.app.** It is signed ad hoc, so macOS may ask for its permissions again after each rebuild. A self-signed identity would fix that, but creating one changes your Keychain, so it waits for your yes.
- **The model's reasoning as it streams.** OpenAI models return it only encrypted, so each step shows a one-line "why" instead.
- **Patches to the core proposed by Wingman.** The plan describes this as a process between sessions, not a feature, so it isn't built.

## Tested

- Wickvale meadow (`uat/`): over five practice seeds, kills per run went from 3 (v1) to 6 to 7 (v2), and v3 got 9 out of 9 on one seed. The check on unseen seeds (`uat/test4_confirm.sh`) has not been run.
- Each feature had one smoke check from the terminal or a headless render. None of the real tests in `uat/README.md` have been run.
