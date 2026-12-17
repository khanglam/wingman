# Wingman

A computer-use agent for macOS that runs on a local model you choose. You ask (typed or spoken); it works in the
app on screen while you watch, and it gets faster at things it has done before. You can talk over it, correct it
or stop it at any moment.

```bash
uv sync                      # add --extra voice for talking to it (Whisper speech-to-text)
uv run wingman doctor        # permissions and the default model
uv run wingman live          # a small panel: type or hold right ⌥ to talk
```

## How it acts

Every request ends one of three ways, fastest first:

| | What happens | When |
|---|---|---|
| **saved skill** | A recorded run or a program it wrote earlier is replayed, with no model call for the actions ("⚡ I know this one"). | You ask for something it has done before. |
| **routine** | A model writes a small Python program (`def run(w): ...`) that reads the screen and acts at machine speed; Wingman runs it, repairs it when it fails, and saves it as a skill. | Loops, games, reaction tasks, "until ...", many similar items. A short triage call at the start sends these here directly; a task that drags on or goes in circles is handed over too. |
| **step** | The live brain looks at the screen (the app's elements as text, a screenshot only when that is not enough) and decides the next action or two, pass after pass. | Everything else: a few distinct actions, like filling in a form. |

A task ends only when it is done, when you stop it, or when it is stuck. "Done" is checked: the brain's claim
is verified by a second model from the screen (every part of the request needs on-screen evidence) before the
task ends or anything is learned from it. Stuck means no progress: a routine that changes nothing for 20 s or 8
actions in a row is stopped and repaired; stepping that goes in circles is escalated (a routine, then advice from
the second model, then it stops and says what it is stuck on).

## Models and roles

| Role | Does | Default |
|---|---|---|
| reactive (`live_model`) | decides each step while it watches | `qwen4` (thinking off) |
| coder (`coder_model`) | writes and repairs routines | `qwen4-think` (thinking "low") |
| deliberate (`deliberate_model`) | lessons, skill names, advice when stuck | `qwen4-think` |
| verify (`verify_model`) | checks "it is done" from the screen | the deliberate model |
| triage (`triage_model`) | steps or routine, one short call per request | the reactive model |

Both Qwen4 profiles are the same weights (`qwen4:35b-a3b-q4_K_M` in Ollama), so only one model is loaded.
Other built-in profiles: `qwen3-vl-fast`, `qwen3-vl`, `claude` (`wingman models` lists them and whether each is
reachable).

To try another model, add a profile to `~/.config/wingman/config.toml` (see `config.example.toml`; a file only
needs the keys it changes) and put it in a role, then compare it on the benchmark:

```toml
coder_model = "mine"

[models.mine]
provider = "openai"                     # ollama | openai (any OpenAI-compatible server) | anthropic
base_url = "http://localhost:8080/v1"
model = "some-model"
vision = true
```

```bash
uv run wingman bench --coder mine       # or --model / --deliberate for the other roles
uv run wingman bench --compare "qwen4+qwen4-think" "qwen4+mine"
```

## Ways to use it

```bash
uv run wingman live                       # the panel; --terminal for this terminal instead (also talk with ⌥)
uv run wingman run "make a note titled groceries"   # one request; exit code 0 if it was done
uv run wingman chat                       # requests one after another; /model NAME, /models, /skills, /quit
```

While it works, a line you type (or something you say) is a correction, and `--dry-run` decides without acting.
`--say` (or "Speak replies" in the panel's menu, or `speak = true`) reads short replies aloud: its questions,
"done", "I'm stuck", watcher alerts. Logs are never read aloud.

**Watchers.** Ask "tell me when the download finishes" or "when the build is green, open the report": a model
writes a small read-only check, Wingman runs it every few seconds while it is not busy, and notifies you (or does
the "then" part) when it fires. `wingman watch` lists them; `wingman watch rm|on|off ID`.

## Stopping it

- **Esc Esc** (within a second), anywhere, or the panel's stop button: ends the task.
- **Talk or type over it**: it stops what it is doing and follows the newest instruction.
- Risky actions (send, delete, buy, submit, ...) ask first in a dialog; `--confirm all|never` changes that.

## Your input and its input

Wingman works through two lanes (measured in `docs/experiments.md`, "Background input lane"):

- **Background lane** (almost everything): Accessibility presses, field values, menu items and keystrokes posted
  to the target app. Your cursor does not move and the app you are in stays in front; you can keep working.
- **Foreground lane** (only when nothing else can do it): a click at a precise point inside one element (a
  canvas, a map, a game board), double-click, drag, and a few shortcuts. It waits for a quiet moment if you are
  typing or moving the mouse, says it is using your cursor, puts the cursor and the front app back afterwards,
  and for a few seconds treats your input as taking over (you move the mouse, it pauses instead of fighting you).
- **Covered Chrome:** Chrome stops painting a fully covered window and builds no page tree for pages loaded
  while covered. Wingman brings such a window forward once per task (`uncover_target = "auto" | "ask" | "never"`).
- In a browser the brain sees the page and the basic controls (address bar, back, forward, reload, tabs), not
  your bookmarks, extensions or menus.

## What it learns, and where

Everything is under `~/.wingman/`:

| | What | Inspect |
|---|---|---|
| `skills/` | saved macros and routines, with their track record and the last 3 versions of a repaired routine | `wingman skills`, `skills show NAME`, `skills rollback NAME`, `skills rm NAME` |
| `lessons.json` | up to 3 short lessons per finished task, per app, shown in later runs in that app | `wingman apps` |
| `capabilities.json` | which input method works in which app (so it is not relearned) | `wingman apps` |
| `scores.jsonl` | one line per task: how it was done, verified or not, seconds, passes | the file |
| `watchers/` | your watchers and their state | `wingman watch` |
| `live/`, `bench/` | per-session logs, benchmark results and each benchmark run's log and routine attempts | the files |

With a verifier (the default), only verified successes teach it skills. `--no-learn` turns learning off for a run.

## Benchmark and measured numbers

`wingman bench [TASK ...]` opens local test pages (tic-tac-toe, reaction, whack, catch, form) in Chrome, runs
each request through the engine, and scores it from the page's own reports, not from what the agent claims.
`--fresh` runs cold (nothing learned before), `--repeats N` shows the effect of learning, `--table` and
`--compare A B` read the results. `scripts/probe_coder.py` compares coder models on simulated apps, no desktop.

Measured on a MacBook Pro M3 Max, 64 GB, macOS 27.2, Qwen4-35B-A3B (q4_K_M, Ollama), from `docs/experiments.md`:

- **A step:** first action line 2.1 s, whole pass 3.8 s with the element list only; 3.6 s / 5.2 s with a 768 px
  screenshot; about 0.25 s to the first line when the prompt is cached. Output about 80 tokens/s.
- **Routines on the real pages** (written once, first attempt): tic-tac-toe won the first game in 2.2 s (48 s to
  write); reaction test 10 of 10, 0 false starts, median 76 ms (27 s to write); whack 35 of 35 targets down to
  the 250 ms window, median reaction 117 ms (41 s to write).
- **Full engine, cold:** reaction passed (median 74 ms, 80 s for the whole task, most of it writing the routine);
  tic-tac-toe against the medium opponent passed (213 s); whack failed (13 hits, 22 misses) because the game was
  started before its routine existed.
- **Learning, same request twice:** reaction 84.7 s, then 29.0 s with the saved skill; tic-tac-toe (medium)
  71.4 s, then 48.0 s.
- Speech-to-text (Whisper large-v3-turbo on MLX): 5.2 s of speech transcribed in 0.26 s.

## Permissions

Grant your terminal app these in **System Settings → Privacy & Security**, then restart it (`wingman doctor`
checks them):

| Permission | Why |
|---|---|
| Accessibility | read the app's elements, press, type |
| Screen Recording | screenshots and window pixels |
| Input Monitoring | Esc Esc, the talk key, noticing that you took over |
| Microphone | only for talking to it |

## Limits

- Local models take seconds per step (above); fine for forms and turn-based work, not for reflexes. Reflexes
  need a routine.
- The first run of a loop or a game costs roughly 30-150 s of routine writing before anything happens; later runs
  reuse the saved skill.
- Canvases and games: a click at a point needs the real cursor, and routines cannot click at a point yet (they
  can hold keys and read pixels).
- Hosted connectors (Anthropic, OpenAI) are built but not yet verified against the real APIs.
- Main display only. It runs as you, on your desktop: close password managers and anything private first.

## Develop

```bash
uv run pytest -q
```
