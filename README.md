# Wingman

A local computer-use agent for macOS, in the spirit of OpenAI's Skydive, where **you pick the model**.
It reads your screen, clicks and types across apps, and you stay in control: interrupt it, redirect it, or stop it
at any moment.

```
 you (keyboard or voice) ──► goal / new instructions
                                   │
 ┌──────────────── agent loop ─────▼──────────────────────────────┐
 │ observe:  Accessibility tree of the front app  (fast, exact)    │
 │           + screenshot with element ids drawn on it (vision)    │
 │ decide:   any model profile: Ollama, LM Studio/llama.cpp/MLX/   │
 │           vLLM/OpenAI (OpenAI-compatible), Anthropic             │
 │ gate:     risky actions (send/delete/pay/...) need your OK      │
 │ act:      CGEvent mouse + keyboard, open apps/URLs              │
 │ learn:    every run logged; lessons fed back into later runs    │
 └─────────────────────────────────────────────────────────────────┘
 input watcher: Esc Esc = kill · move the mouse / type = pause & take over
```

## Live mode (Skydive-style)

```bash
uv sync --extra local-omni
uv run wingman live                 # talk or type; it works while you watch
```

```
 mic (continuous) ── you start talking ──► cancel what it's doing (barge-in)
                  ├─ every second while you talk ─► early pass: may already open the right app
                  └─ you stop ─► full pass: your voice goes straight into the model (no transcription)
 screen (~4 fps) ── newest frame + "has it settled?" signal
 brain ── streams one JSON action per line; each runs the moment its line is complete
       └► after actions: wait for the screen to settle, look again, continue until "done"
```

The default live brain is **Qwen3-Omni 30B-A3B** (4-bit, MLX, on the Apple GPU): it hears audio and sees images
natively, and only ~3B of its parameters are active per token, so it is fast for its size. Download once with
`uv run hf download mlx-community/Qwen3-Omni-30B-A3B-Instruct-4bit` (~17 GB). Any other profile works as a live
brain with typed input (`wingman live --model qwen3-vl --no-mic`).

- **Talk over it** to correct it: it stops mid-action and follows the newest thing you said.
- **Move the mouse** to take over; press Enter in the terminal (or just speak) to continue.
- **Esc Esc** ends the current task. `/quit` exits.
- Each pass is logged with its timings to `~/.wingman/live/*.jsonl`.
- `uv run python scripts/bench_live.py` measures the brain on your screen with synthesized speech, acting on nothing.

How it differs from Skydive: each pass sends the newest frame, not a continuous video stream into a model
that keeps all of it in memory (mlx-vlm cannot yet extend a cached session with new images or audio).

## Setup

```bash
uv sync                    # add --extra voice for speech input
uv run wingman doctor      # checks permissions and the default model
uv run wingman models      # lists model profiles and whether each is reachable
```

Grant your terminal app these in **System Settings → Privacy & Security**, then restart the terminal:

| Permission | Why |
|---|---|
| Accessibility | read UI elements, click, type |
| Screen Recording | screenshots for vision models |
| Input Monitoring | double-Esc kill switch and pause-on-takeover |
| Microphone | only for `--voice` / `listen` |

A vision model is strongly recommended. `gemma3:12b` works out of the box if you have it in Ollama;
`ollama pull qwen2.5vl:7b` is usually better at UI work (`--model qwen-vl`).

## Use

```bash
uv run wingman run "open Notes and make a note titled groceries with milk and eggs"
uv run wingman run --model qwen-vl --dry-run "find the Wi-Fi settings"   # decide only, don't act
uv run wingman chat                 # type goals one after another; /model NAME to switch
uv run wingman chat --voice         # same, and steer runs by speaking
uv run wingman listen               # hands-free: speak goals; say "stop" or "pause"
```

While it runs:

- **Esc Esc** (within 1 s), anywhere: stop.
- **Move the mouse or type**: pause. The terminal then offers: Enter to resume, type a new instruction,
  `/model NAME` to switch models mid-task, `/stop`.
- **Risky actions** pop up a native Allow/Deny dialog. `--confirm all` asks for every action, `--confirm never`
  turns it off (don't).
- `--speed deliberate|balanced|fast` sets how long it waits for the UI to settle after each action.

## Models

Built-in profiles (`wingman models`): `gemma3`, `qwen-vl`, `qwen3-text` (text-only, works from the
Accessibility tree alone), `lmstudio`, `claude`. Add or override profiles in `~/.config/wingman/config.toml`;
see [`config.example.toml`](config.example.toml). A user file only needs the keys it changes.

| provider | talks to |
|---|---|
| `ollama` | Ollama's native API (raises the context window; Ollama's OpenAI-compatible endpoint silently truncates) |
| `openai` | any OpenAI-compatible server: LM Studio, llama.cpp `llama-server`, `mlx_lm.server`, vLLM, OpenAI |
| `anthropic` | Anthropic Messages API (`ANTHROPIC_API_KEY`) |

## Getting better over time

Every run is written to `~/.wingman/runs/*.jsonl` (goal, each step, the app, the action, the outcome). After a
run the model writes up to three reusable lessons ("In Safari, cmd+l focuses the address bar"), stored per app
in `~/.wingman/lessons.json` and shown to the model in later runs in that app. `--no-learn` turns this off.

The run logs are also the raw material for the next level: fine-tuning a local model (e.g. a LoRA with MLX) on
your most successful runs.

## Limits

- Main display only.
- Local models are slow (seconds per step) and miss more often than frontier models; fine for turn-based work, not
  for anything that needs reflexes.
- Apps with poor Accessibility support (games, canvases, some Electron apps) depend entirely on the vision model.
- It runs as you, on your desktop. Close password managers and anything private before starting it.

## Develop

```bash
uv run pytest
```
