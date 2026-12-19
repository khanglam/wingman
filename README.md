# Wingman

An assistant on the Mac that does a task by hand first, then writes its own programs for the parts that repeat, and keeps or rolls back each version based on how it scored. The plan is in `Redesign.md`. Version 1 is preserved on `deprecated`.

## Run

Double-click `~/Applications/Wingman.app` in Finder. Opening it again brings Chat to the display under your pointer, even when Wingman is running with the dock hidden. You can also click the sparkle in the menu bar. For screen and input access, open **Set up Mac access** in Wingman, enable the listed permissions in System Settings and click **Check again**.

```
uv run wingman live          # development session without the installed app identity
uv run wingman "request"     # one task in the terminal (add --task NAME to pick its folder)
scripts/make_app.sh          # builds ~/Applications/Wingman.app, so it starts without a terminal
```

- **Ask.** Click the owl to type, or hold the talk key (right Option unless you record another in Settings) and speak. Your words show while you hold. A new instruction redirects the current turn and stops a running task program. While answering a question or narrating a demonstration, your words go to that activity. It remembers the whole session.
- **Use the current window.** Click the monitor in the expanded composer for one typed message, or start with “On this screen…” or `@screen` to attach the current foreground window to the first model call when pictures are enabled. Wingman can request an updated image with the last action in a sequence.
- **Check on a controller.** “How are you doing?” and “Status” read its latest report locally without interrupting the program.
- **Stop.** The word "stop" while it works, control-option-command-period, Stop in the bar or in the menu-bar menu. Stop cancels pending actions and signals running processes. A network reader may finish in the background.
- **Watch me.** Ask it to watch, do the task yourself and talk it through, then say or type "done". It records screen pictures and click locations. Text visible on screen can appear in those pictures.
- **Progress** (cmd-P) shows session costs, token totals, timings, retained skills with grader results and a separate chart of controller scores. **Settings** (cmd-comma): talk key, models, speaking, pictures.
- Click the owl to open Chat, Memory, Progress or Settings. CC toggles floating captions. The speaker toggles spoken answers. The red button hides the dock when idle and stops active work. Esc folds the conversation, then hides it. It comes back when Wingman speaks, when you hold the talk key, or from the ✦ in the menu bar.

In **Memory**, choose **History** on a task outcome to inspect the last 20 assessments, including earlier failed approaches. Only the current revision is automatically supplied to the planner. Personal preferences have no text history. Forget deletes the memory and its assessments. Separate session logs and task files can still contain the original conversation or work.

**Quit completely** by clicking ✦ in the Mac menu bar and selecting **Quit Wingman**, or choose **Settings → Quit Wingman** in the panel. The red handset hides the idle panel and leaves the talk shortcut available. If the menu icon is hidden on an older version, double-click [quit_wingman.command](scripts/quit_wingman.command) in Finder.

## Local voices

Run `uv sync` and `scripts/install_voices.sh` once on a new Mac, then quit and reopen Wingman. The script downloads and verifies about 354 MB of [Kokoro v1.0 files](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0) under `~/.wingman/voices`. The [model](https://huggingface.co/hexgrad/Kokoro-82M) runs locally. Speech synthesis has no per-use fee. The reasoning model can still incur charges.

Heart is the initial English voice on a fresh installation with local weights. Choose Bella, Michael, Fenrir, Emma or the Mac system voice in Settings. If the files are missing, Wingman uses the system voice. **Speech startup** in Progress measures synthesis through the first audio buffer write. Device and Bluetooth latency can add time.

## Design and verification

See the [design and roadmap](Redesign.md), [measured progress](PROGRESS.md) and [acceptance tasks](uat/README.md).
Run `uv run python -m unittest discover -s tests` for regression checks and `uv run python uat/bench_session.py` for local interruption timing.

## Practice

Ask Wingman to compare a repeatable computation against a known baseline. The practice tool evaluates standalone Python drafts on five fresh JSON inputs, using a separate trusted grader. It retains a passing baseline and compares future drafts against it on matching cases. A change must win at least three cases, improve the median and maintain the minimum score when both versions pass all cases. Practice also retests up to ten problem cases, starting with any seeds pinned through `regression_seeds`, then prior failures. Passing those checks never counts as a fresh win. Failing one prevents promotion. A failed draft leaves the active version available. Use apply to run the checked version on new JSON input, even after the draft is gone. Use status, rollback or copy to inspect, restore or transfer retained work. The scripts run with your account permissions.

For direct execution, open the owl, choose Progress and select a task. Expand **Run locally** beneath a retained skill and enter the JSON it expects. The panel checks that the selected snapshot is still current. Wingman runs it without model routing. Use only trusted skills.

When writing a controller, include a numeric `progress` in periodic reports for meaningful cumulative outcomes. During `wait`, the controller stops after 60 seconds without an increase by default. Adjust `stall` for slower work or set it to zero to disable this check. Reports without this field still support the normal quiet timeout.

## Where things live

- `~/.wingman/tasks/<name>`: one folder per task under git, with Wingman's notes (`README.md`), its programs and the run record `runs.jsonl` the core writes.
- `~/.wingman/memory.sqlite3` holds preferences and observed outcomes. The model receives up to 24 relevant global and task entries and can search older ones. Forget removes the saved entry. Conversation history and logs can still contain earlier mentions.
- `~/.wingman/khang.md`: legacy preferences shown with each request.
- `~/.wingman/logs/<time>.jsonl`: every step, its result and what was said. `~/.wingman/shots/`: what Wingman saw in the last ten minutes, deleted after that. Neither goes in git.
- `~/.config/wingman/settings.json`: model list, talk key, speaking, pictures. The OpenRouter key is read from the Keychain (service `wingman`, account `openrouter`).

## Behaviour worth knowing

- **Speaking.** Wingman speaks replies when your last request was spoken. Holding the talk key cuts it off. Choose **Settings → Voice → Preview** to audition a voice.
- **Pictures.** With the setting off, no screenshot goes to any model. Wingman then can't see the screen and works only through text, files and its own programs.
- **Helpers.** It can hand routine steps to a cheaper model (gpt-5.4-mini by default). Claude models are refused.
- **Windows.** It never closes anything when a task finishes. Quitting Wingman closes its own Chrome and any app it started, but not apps that were already running.
- **Long sessions.** When a conversation grows long, it starts fresh from the task folder, the run record and the recent words with you.
- **Starting.** It says which macOS permission is missing, and offers to resume a long request the last session didn't finish. If the model or the network is down, it says so once and keeps trying.
- **Input.** It waits while you type or move the mouse and masks password fields it can identify through Accessibility. It withholds screenshots when Accessibility permission is missing or a password scan times out. Other private information may still be visible. Keys and typing go to the target app in the background. A click takes the real cursor for a moment and puts it back.

For a live model timing test, run `uv run --with playwright python uat/bench_screen.py`. It sends synthetic browser screenshots to OpenRouter, runs 20 trials by default and checks the page after each run. API charges can apply. The browser runs headlessly with a temporary Wingman profile.

For the archived Wickvale comparison, run `zsh uat/test4_confirm.sh`. It requires the original local `wickvale-meadow` task history, Chrome, and the macOS Display P3 profile. Both browser benchmarks require Google Chrome. For new pixel-based controllers, use `lib.capture(profile="sRGB")` to make the training color space explicit.

Use the installed native launcher for a persistent menu bar icon. Building it requires the Xcode Command Line Tools and the project Python environment. The launcher uses an ad hoc signature. A rebuild can require a new macOS permission grant.
