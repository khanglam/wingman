# Wingman

A computer-use agent for macOS that runs on a local model you choose. You ask (typed or spoken); it works in the
app on screen while you watch, and it gets faster at things it has done before. You can talk over it, correct it
or stop it at any moment.

```bash
uv sync                      # add --extra voice for talking to it (Whisper speech-to-text)
uv run wingman doctor        # permissions, a model for every role, memory, config
uv run wingman live          # a menu-bar item: type in its panel, or hold right ⌥ to talk
```

## How it acts

Every request ends one of four ways, fastest first:

| | What happens | When |
|---|---|---|
| **instant** | A small table turns the request into actions with no model call at all ("⚡ scroll down: no model needed"). | "scroll up/down", "scroll to the top/bottom", "go back", "go forward", "reload", "new tab", "close tab" (only a tab it opened), "find <text>", "open <app>", "open <domain>", and "click <label>" (or just the label) when exactly one control on the window shows it. |
| **saved skill** | A recorded run or a program it wrote earlier is replayed, with no model call for the actions ("⚡ I know this one"). | You ask for something it has done before. |
| **step** | The live brain looks at the screen (the app's elements as text, a screenshot only when that is not enough) and decides the next actions, pass after pass. | The default: forms, pages, apps, turn-based games, repetition over a list. |
| **routine** | A model writes a small Python program (`def run(w): ...`) that reads the screen and acts at machine speed; Wingman runs it, repairs it when it fails, and saves it as a skill. | Rare: only a task that must react within a second or two (a reaction test, an arcade game), or when you ask for a script. Never for a task being stepped, however stuck: that gets advice, then stops. |

**Instant requests.** Speech punctuation and politeness are ignored ("Open amazon.com.", "please scroll down"). Their
actions go through the same runner as the brain's (the safety gate, the guard on your own page, the input lanes) and
are logged as `instant` events; the task ends with what the action did, and nothing is learned from it. Anything
longer, anything ambiguous ("click Save" with "Save" and "Save As…" on screen), and a match that does not apply
("back" outside a browser, a "find" with no match on the page) goes on to the usual path. The browser keys only fire
in a browser; elsewhere "back" may still name the app's one Back button. "Close tab" closes only a tab whose title
Wingman's own tab showed, never one of the pages that were open before it opened one. Typed or said on their own,
"stop", "pause" and "resume" act on the running task.

**Triage only when hinted.** Stepping is the default, so the triage call (1.2-3.3 s on Qwen4) is made only when the
request hints at something else: a timed task or a script, something to wait for, a question, or a follow-up to the
previous request (which triage restates). Otherwise the task is stepped with no call first. If the brain then asks
for a routine (`automate`), triage is called at that point and decides as it would have at the start (a
routine whose subject is not on screen still gets its setup first); if it says "steps", no routine is written and the
brain is told to carry on step by step. `triage_always = true` brings back the call for every request.

**Routines only where they are needed.** A routine is written or repaired only in a task that needs one: triaged
"routine" (it must react within a second or two, or you asked for a program), or a saved routine replayed for the
very request it was written for. Every other task is stepped to the end, however long it takes.

A step's reply can carry several actions (up to 6) as long as their targets stay where they are: the digits and
operators of a calculation, the fields of a form. Each action runs as soon as its line has streamed, while the model
writes the next. Before the first action its target is read again on its own (role, text, place within 4 points);
if it moved or went while the model was writing, it is not acted on and the brain is told. Before each further
action the app is read again, and the reply stops when the last action changed what it acted on (a game square
became "X"), when the next target is gone or has moved, or when a dialog appears. A line cut off at the output cap
never runs. The brain can leave itself a one-line plan ("then 7, then Equals"), which the next pass shows as "YOUR
PLAN FROM THE LAST LOOK"; its check line is asked to be under 10 words, because the first action waits for it.

After a reply's actions, "nothing changed" is judged from the elements and from a 32 x 20 print of the window's
pixels; cells that were already changing between the read and the first action (a video, a spinner) are ignored, so
a canvas that changed counts as a change and a ticking clock does not. The same action on the same target that
changed nothing twice in a row is refused the third time ("you did exactly this 2 times and nothing changed; do
something else"); refused twice in a row, the escalation ladder decides.

A task ends only when it is done, when you stop it, or when it is stuck. "Done" is checked: the brain's claim
is verified by a second model from the screen (every part of the request needs on-screen evidence) before the
task ends or anything is learned from it. For a routine, the check is also told what the program did ("pressed
0 keys, clicked 1 times"), so a game that merely ended does not pass for a game that was played; and a routine
that says it finished while a colour it kept searching for never once matched is repaired instead, with what
its searches found and what the screen really showed. Stuck means no progress:
- A routine that changes nothing for 20 s or 8 actions in a row is stopped and repaired; so is one that waits
  for a text while the screen stands still, and the repair is told what it waited for and what the screen showed.
- A routine that keeps busy without getting anywhere (it plays game after game and loses) is reviewed by the
  verifier after a minute, then at doubling intervals up to 10 minutes; two "not getting closer" verdicts in a
  row stop it and the next attempt is told why.
- Stepping that stops making progress (going in circles, empty passes, claims of "done" that the check rejects) is
  escalated: advice (the cloud advisor when one is set up, which may then drive a few passes itself; else the local
  deliberate model), then it stops and says what it is stuck on, why it stopped, its last tries and the help it got
  ("I'm stuck: the count is not 9 yet. I was repeating the same action without getting anywhere. Last tries: ...
  Also tried: the advisor's advice."). A stepped task never goes to a routine. A task that needs a routine and is
  being stepped (its saved skill did not finish the job) goes to one after `automate_after` passes, and before any
  routine is written the verifier is asked whether the request is already done.
- A loop or a game is never stepped through: when its routine attempts run out, it gets advice written in terms
  of the routine API and as many attempts again, then it stops and says what failed last.

A routine is written only for something on screen. Triage judges the request against the window it starts in;
when what the routine would act on is not there (a game you asked it to play, with a different page open), it
gets a setup goal ("open ... in a new browser tab"), which is stepped and verified like any step task. The task
then works in the window the setup left, and the routine is written against that screen. If the setup fails, or
triage gives none, it stops and says so, and no program is written. While a task sets itself up, nothing it does
lands on your own page in a browser: with your page in front it may only open a new tab or window, so typing
(the address bar too), clicks, scrolls and keys there are refused, and so is switching to your other tabs.

A saved skill gets the same check before it replays. It keeps what it looks for on screen (the texts its program
or steps search for that were there when it was learned), the window title it was learned in, and the setup goal
it needed, if any. If that window is in front, or something it looks for is on the page, it replays at once with
no model call. If none of it is there, its setup runs first (triage writes one if none was kept), and the skill
replays in the window the setup left. If the setup fails, the skill is not run. A skill with nothing to look for
asks triage. Skill files from before this read what they look for off their program.

**A skill is for where it was learned.** It keeps its app and its site (the page's host in a browser, "*.ext" for a
document window, nothing for the rest of an app: the same scope as lessons), and it is offered to the brain
("SKILLS YOU KNOW"), replayed on the fast path and run only there: a tic-tac-toe routine learned on one site reads
another site's board wrong. Asked for on another site, it is not run ("not done here; do it step by step") and nothing
about it changes: no failure counted, no repair. The request it was learned for, made on another site, runs its kept
setup first (which takes it back to its own site), else it is stepped. A skill that opens its own page fits anywhere.
Skill files from before sites were recorded get their site when a session starts, from the run logs: the step
prompts there show the browser's selected tab and its address together, and a title seen with one host at least twice
(and 80 % of its sightings; "New Tab" and the like never count) is that host's. Titles are compared as the page names
itself: no browser name, no unread count ("(3) "), no Chrome "High memory usage" note. The files are copied to
`skills/.backup-<date>/` before the first change, and run logs that have not changed since are not read again. Until
its site is known such a skill is not offered or run on any page with a site (two sites can share a title; the log
says so once per session), and elsewhere keeps to its app. A skill also does not run when the window cannot be read.

A saved routine that fails in a task being stepped (the brain called it) is not repaired there: the failure is
counted and the brain carries on step by step. It is repaired at once only in a task that needs a routine (above);
when the task got done anyway, the repair is written in the background.

**A repair must use the evidence.** A repaired program in which nothing that could change a failed search's
outcome has changed is not run: the same search that matched nothing (the same colour in the same region, or the
same `w.find` filters) after the same actions (kind, target expression, order). The coder is told which search and
what the region showed instead; if the next program repeats it again, the one after is written afresh. A search
after a changed action runs (the fixed click may be what makes the colour appear). The facts of a failed run lead with what was there ("the regions you captured showed blue 92 %").

**Texts of later states are allowed.** A program for a page that changes state has to look for texts that are not
on screen yet ("Click to start", "Too soon"). It is held back only when nothing it looks for is known at all: not on
screen, not in the request, not seen by an earlier run of the task. Then
the coder is warned once, and the same program runs if it sends it again. Which of its texts never appeared is told
to the repair after the run.

**Follow-ups.** Triage is shown the previous request and how it ended, and restates a follow-up ("try again") as
a request that stands alone; the setup, the coder, the verifier and the skills work on that, never on
the follow-up's own words.

Routines find things on a canvas by colour name (`grid.box("red")`, any shade, in any colour space) or by an
exact (r, g, b).

Typing into a field replaces what is in it (`"append": true` adds to it), and each typing is read back. A plain
key pressed right after typing (Return, Tab, an arrow) goes to the field typed into, wherever the keyboard focus is:
setting a field's text does not focus it, so Return after a URL in Chrome's address bar used to reach the page. A
control that is disabled, a read-only field and an element under an open sheet are refused before any input is
tried (pressing a disabled button through Accessibility reports success and does nothing), and the brain hears
"that button is disabled right now; wait until it is enabled, or do something else".

## Models and roles

| Role | Does | Default |
|---|---|---|
| reactive (`live_model`) | decides each step while it watches | `qwen4` (thinking off) |
| deep coder (`coder_deep_model`) | writes a routine's first program, and a fresh one after `coder_deep_after` (3) failed repairs in a row | `qwen4-think` (thinking "low", temperature 0) |
| coder (`coder_model`) | repairs routines, fast | `qwen4-code` (thinking off, temperature 0.7, top_p 0.8, presence_penalty 1.5) |
| deliberate (`deliberate_model`) | lessons, skill names, advice when stuck | `qwen4-think` |
| verify (`verify_model`) | checks "it is done" from the screen | the deliberate model |
| triage (`triage_model`) | steps, routine, answer or wait: one short call, only when the request hints at one of the last three or follows up the previous one | the reactive model |

All Qwen4 profiles are the same weights (`qwen4:35b-a3b-q4_K_M` in Ollama), so only one model is loaded. The other
built-in profile is `claude` (`wingman doctor` lists every profile and whether each is reachable).

Why two coders, in this order (`docs/experiments.md`, "The coder's sampling settings", "Coder without thinking"
and "Full benchmark on the two-speed coder, fast first"): on simulated tasks a fast attempt takes 5-22 s and a thinking one 40-140 s.
Thinking gets programs that need strategy (tic-tac-toe) right at the first attempt, so it writes the first
program (`coder_first = "deep"`). A thinking repair spent about 20,000 characters thinking before its code and
overflowed its token limit, so repairs go to the fast coder, and when the deep coder gets another go it writes
afresh from the request, the screen and a short note of what went wrong. A deep write cut off at its limit hands
over to the fast coder for the rest of the task, and a thinking coder is never retried at a higher temperature.
A deep write is also bounded before its first line of code: past `coder_think_tokens` (2500) thinking tokens or
`coder_first_code_seconds` (60) it is aborted at once and the fast coder writes the program (two real deep writes
on 2026-12-17 ran 174 s and 190 s and returned nothing). Ollama streams thinking apart from the answer, so the
tokens are counted as they stream; a provider that does not is bounded by time. The judgment calls cap their own output (`verify_max_tokens`, `deliberate_max_tokens`,
`triage_max_tokens`).

**Any role can use a cloud model**, not just the advisor: Ollama Cloud, Anthropic, OpenAI or OpenRouter, with the
key saved in Settings ▸ API keys (or the provider's environment variable). The easy way is Settings ▸ Models ▸
**Add model…**: pick the provider, then a model from its own list (read with the saved key: the local Ollama's
`/api/tags`, `https://ollama.com/api/tags`, Anthropic's, OpenAI's and OpenRouter's `/models`) or type an id. Where
the provider says whether a model reads images (Ollama's capabilities, OpenRouter's input modalities, every Claude
model) "Sees images" is ticked for you; OpenAI's list does not say, so you tick it. Thinking starts off for a model
that can think (a step needs a quick answer); it can be set to on, low, medium or high (Ollama), or a reasoning
effort (the others). Only the Everyday brain and the Advisor need a model that sees images (both get
screenshots); the Careful brain, Coder, Deciding and Checking are sent text (the Careful brain also one screenshot
in a long task, to find the numbers to track, and only if its model sees images), so text-only models are
offered there, labelled "text only". The Advisor menu lists every model in the list that runs in the cloud and
sees images, stored by its name, then each provider's default model as a preset (`provider:model`, which older
settings also used and which still load); a model works the same whether it is a role or the Advisor, with its
own provider, key and thinking, given the advisor's larger output cap. A name in the list cannot start with a
provider id and a colon, so the two kinds of value never collide.

Where a model runs decides what leaves the Mac, and Settings says so under each role:

| Model | Runs | Label |
|---|---|---|
| pulled into the local Ollama (`qwen4:35b-a3b-q4_K_M`) | on this Mac; nothing leaves it | `(local, 37.0 GB, sees images)` |
| a `-cloud` tag in the local Ollama (`kimi-k3:cloud`, `gpt-oss:120b-cloud`) | on ollama.com: the Ollama app relays it, signed in with `ollama signin` (no key of ours) | `(cloud · Ollama, …)`; `(retired by Ollama, …)` once ollama.com has retired it (looked up with the free `/api/show`), and then left out of the menus |
| Ollama Cloud (`provider = "ollama-cloud"`) | on ollama.com, with your Ollama API key, through `https://ollama.com/api/chat` | `(cloud · Ollama, …)` |
| Anthropic, OpenAI, OpenRouter | at that provider, with its key | `(cloud · Anthropic, …)` |

**What a cloud model is sent.** A model in the cloud, in any role, gets what a local model in that role gets, with
nothing held back: your request, the screen it works on (the Everyday brain a screenshot and the screen's text at every
step, password fields blacked out; the other roles the screen's text), and the same lessons, notes, step history and
check lines. That holds for the Careful brain, Deciding and Checking too: they get the task's history and check lines
whenever they are used. Keys stay in the Keychain and are never sent. Whether a model leaves the Mac is read from its
provider and address, and for a tag in the local Ollama from `/api/tags`: a tag with a `remote_host` (a `-cloud` tag,
or one copied from it under another name with `ollama cp`) runs on ollama.com. A server on localhost is taken as local,
so a localhost proxy to a cloud API is labelled local. A cloud call is retried once on a transient failure, its errors
name the provider (a rejected key, no credits, a retired model, an Ollama app that is not signed in), and it skips the
extra prompt-prefix call a local Ollama model gets (that cache is on this Mac only).

**Where the list lives.** Built-in profiles (below) and the config file's `[models.*]` tables can be edited in
Settings too: the edit is an override in `~/.wingman/prefs.json` (`model_overrides`: only the fields changed: model
id, sees images, thinking or effort, max reply tokens, the 0-1000 click grid), applied on top, and "Reset to the
config file" drops it; the config file is never rewritten. Any model can be removed from the list: one added in
Settings (kept in `prefs.json` under `"models"`, the profile fields it sets) is deleted, a built-in or config one is
left out (`hidden_models`) and "Show removed models" puts it back. A model that fills a role (or is the advisor)
cannot be removed until another takes its place; a
name is unique across the three, and an older choice of a pulled model (`"ollama:<model>"`) became a list entry.
Every entry point loads settings the same way (`prefs.user_settings`: the config file, then the models and roles
chosen in Settings, then that command's flags): `live`, `run` and `doctor`.
Only `bench` reads the config file alone, on purpose, so its results compare the configured models run to run.

To try another model by hand, add a profile to `~/.config/wingman/config.toml` (see `config.example.toml`; a file only
needs the keys it changes) and put it in a role, then compare it on the benchmark:

```toml
coder_model = "mine"

[models.mine]
provider = "openai"                     # ollama | ollama-cloud | openai (any OpenAI-compatible server) | anthropic | openrouter
base_url = "http://localhost:8080/v1"
model = "some-model"
vision = true
```

```bash
uv run wingman bench --coder mine       # or --model / --deliberate for the other roles
uv run wingman bench --compare "qwen4+qwen4-code" "qwen4+mine"
```

## The advisor (optional, cloud)

A much stronger cloud model that the local models can call on when they are in trouble: Anthropic, OpenAI,
OpenRouter or Ollama Cloud. Pick one in Settings and enter its API key once; the key is kept in the macOS Keychain
(or read from `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `OLLAMA_API_KEY`) and never written to
prefs, config or logs. Defaults per provider: `claude-opus-5-5`, `gpt-6.3-astra`, `anthropic/claude-opus-5.5`
(OpenRouter), `kimi-k3.1-pro` (Ollama Cloud, called through ollama.com's own `/api/chat`); any other model can be
named (`advisor_model = "provider:model"`). Settings' Test button makes one tiny text-only call.

**When it is called.** Never on the fast path, never in a task that is going fine. Only:
- **Stuck:** at the escalation ladder's second opinion, in place of the local deliberate model. It replies with a
  one- or two-sentence diagnosis and a short numbered plan naming elements by their visible text, or a point on its
  screenshot, which Wingman converts to screen points and shows the local model in its own screenshot's pixels.
- **Taking over briefly:** still stuck after that advice, it drives the step loop itself for up to
  `advisor_takeover_passes` (6) passes with the same step protocol, guards and confirmations, then hands back; if
  the task is still stuck it stops and says the advisor could not do it either.
- **Code:** when a routine must be written (timed tasks, or on request) it writes the first program; the fast local
  coder repairs it, and two failed repairs in a row go back to it.

At most `advisor_max_calls` (10) calls per task, all purposes together. `advisor_when = "ask"` asks before the first
call of each task ("Wingman is stuck. Send the whole screen to Anthropic for advice?"), through the same Allow/Deny
card as a risky action; no means the local models carry on alone. `"never"` (or turning it off in Settings) means it
is never used. With no advisor set up, everything works as before, and the transcript says once per session "an
advisor could help here: add one in Settings".

**What is sent, and what is not.** A screenshot of the whole main display (`advisor_view = "screen"`, the default;
Wingman's own panel and marker are left out of it) or only the window being worked in (`"window"`), scaled to at
most 1568 pixels on its long edge (about one image pixel per screen point on a 14" MacBook, so interface text stays
legible); the window's elements as text; the request; what was tried and how each try ended (refusals and "nothing
changed" included); its last check line; the lessons for that app and site; and, for code, the routine API and what
trying the first actions showed. Password fields (Accessibility role or subrole `AXSecureTextField`, which covers
native and web password inputs) are blacked out in the screenshot and their values never appear in the text, in both
views. In the whole-screen view only the target app's password fields are known, so other windows on screen are
sent as they are: close what you do not want sent. API keys, audio and the files under `~/.wingman` are never sent.
Every call is logged: one plain line in the transcript ("🧭 Asked the advisor (Anthropic claude-opus-5-5) for
advice: sent a screenshot of the whole screen and the window's text"), and an `advisor` record in the task's
`run.jsonl` with the whole request text, the image saved beside it (`advisor-01-advice.jpg`).

**It teaches the local model.** Advice that led to a verified success is saved as a lesson for that app and site
(source `advisor`), so the next time the local model meets the same point it is told what worked and the advisor is
not needed.

**Cost.** Each call is billed by the provider at its own prices. Measured on 2026-12-17 (OpenAI `gpt-6.3-astra`, low
effort, a synthetic 1568 x 1018 screenshot): an advice call read about 2,400 input tokens and wrote 51. A takeover
pass is a similar call with a step prompt, so a fully used task (advice, 6 passes, a program) is around ten such
calls. Thinking models bill their thinking as output.

**Errors** say who to blame in plain words: a rejected key names the provider and points to Settings, a rate limit
or spend cap, out of credits, an unknown model, no network. A transient failure (no connection, 408/429/5xx/529) is
retried once. If the advisor fails, the local second opinion is asked instead.

## The Reactive model (fast) (`--brain fast`, first slice)

For a task that must react within a fraction of a second (a reaction test), `wingman live --brain fast` or
`wingman run --brain fast "..."` replaces the look-think-act pass with one engine loop (`live/engine.py`): frames of
the working window only (never the whole screen; on whichever display it is, mapped to that display's points), what
changed in them (cells that change all the time, a video or a spinner, are masked), a reactive model that looks at each
frame and answers with one word (`press` or `wait`), and the action through the same runner as every other action
(confirmations, the guard on your own pages, the lanes, the etiquette). The model decides on every frame: there is
no routine and no colour rule in the engine. It stops on "stop", Esc Esc, a new request, or when the page is done,
and waits (asks nothing) while the window is not on screen or is fully covered.

| `reactive_model` | Runs | Sent | Notes |
|---|---|---|---|
| `holo` (default candidate) | this Mac, `mlx-community/Holo-3.1-4B-4bit` (3.7 GB) in Wingman's own process | 256 px of the whole window | needs `uv sync --extra fast-local` (mlx-vlm 0.8.5: 36 more packages, +0.4 GB) and `wingman doctor --get-reactive-model holo` once |
| `lfm` | this Mac, `mlx-community/LFM2.5-VL-450M-8bit` (1.1 GB) | 256 px of the whole window | fastest, but sensitive to the request's wording |
| `openai` | OpenAI `gpt-4.1-mini` | the part of the window that changed, 128 px (the whole window at 256 px before anything changed) | your OpenAI key from Settings; metered |

A local reactive model makes no network call (it loads from the Hugging Face cache offline; the download is the doctor
action you start). A cloud reactive model: Wingman says once "Live mode: sending this window to OpenAI (gpt-4.1-mini)",
its actions carry ☁ in the log, password fields are blacked out in every frame (as for the advisor), and nothing is
sent without a fresh read of the window to find them. Before the first call it checks whether HTTPS to
api.openai.com is inspected on this network (the certificate verifies only with a root installed on this Mac, not
with the public roots) and refuses to start unless you allowed that host (`reactive_inspected_ok`). Every call is
metered from the usage it returns at list price ($0.40 / $1.60 per million input / output tokens); the panel shows
the running cost and rate per hour, `run.jsonl` the cost per task. Near `spend_soft_target` ($0.50 an hour) it keeps
one request in flight, then asks less often; at a hard cap it pauses with one plain line until you say resume.

Spend caps cover every model call that leaves the Mac, whatever makes it (the Reactive model, a hosted text brain,
the advisor, the careful / coder / triage / checking roles, script writing, a Settings test): `spend_hourly_cap`
($5.00 in any rolling hour), `spend_soft_target` ($0.50 an hour: the Reactive model slows and the advisor waits past
it) and `spend_daily_cap` ($10.00 a calendar day, kept in `~/.wingman/spend.json` across restarts). They are in
Settings ▸ Behaviour too; only you raise them. A call is priced from the usage the provider returns; a missing count
is filled with a high estimate (never $0), and a model with no prices set is counted at $15 / $75 per million tokens,
said once. Calls in flight are reserved against the caps, so parallel calls cannot overshoot. An unreadable
`spend.json` counts as the cap reached; the line says how to start again. `wingman run` prints each task's hosted
spend and the day's total.

What it acts on is held to what its prompt offered, in code: "press" always presses the set key, "click X Y" (a
point on a 0-1000 grid of the frame) only with the real-cursor switch on, nothing else. A key is pressed only while
the app's focused window is the one being watched (two Chrome windows: the key would go to the other one), and never
when the task does not know its window; it says so once. A reply is never acted on when it belongs to a run that was
stopped, paused or replaced, when its frame is from before the last action or older than a frame whose reply was
already handled, or, in the seconds after an action, when the window has visibly changed since the frame it decided
on (a GO that went back to Wait) or it is older than `reactive_max_age` (0.3 s) or twice the model's median decision
time, whichever is longer. Frame differences are used only to reject a decision, never to make one. The end record
in `run.jsonl` counts the replies dropped, by reason.

Settings: `reactive_overlap` (1-3 requests in flight, default 1; above 1 only in the seconds after an action),
`reactive_gating` (ask only when the frame changed; off by default, with the request rate capped by
`reactive_max_hz`), `reactive_key` (what "press" presses, default space), `reactive_results` (last action
results shown to it, default 0: a "Last: Pressed space" line made the small model press on red), and
`reactive_real_cursor` (off): with it on, a click where no element can be pressed (a canvas) may use your real
cursor; it says so once, gives it back the moment you move the mouse or press a key, and only takes it again after
you say resume. Ordinary actions stay on the background lane.

## Ways to use it

```bash
uv run wingman live                       # the menu-bar panel
uv run wingman run "make a note titled groceries"   # one request; exit code 0 if it was done
uv run wingman run resume                 # carry on with an unfinished long task here (12 hours at most)
uv run wingman doctor                     # what is missing, and how to fix it (--json; --models lists every profile)
uv run wingman memory                     # what it remembers: lessons and notes, skills, input methods, strategy pages
uv run wingman memory show SKILL          # a saved skill's steps (a macro) or program (a routine), readable
uv run wingman memory forget ID           # forget one lesson or note (--place APP [SITE]: a whole place)
uv run wingman memory remove SKILL        # remove a saved skill
uv run wingman bench [TASK ...]           # the benchmark (below)
uv run wingman bench --passes [RUN]       # where each pass of a run went: read, first token, first action, model,
                                          # actions, settle; tokens in and out (default: the newest run)
```

`wingman doctor` also names what an older config or prefs file still holds of removed features (a retired setting,
a removed model profile or provider, a role naming a model that is gone): each is reported and ignored, and a role
falls back to its default, so old files never stop Wingman from starting. Latency can be reproduced with
`scripts/e2e_first_action.py` (request to first action) and `scripts/speech_first_action.py` (speech end to first
action, with the voice extra); both drive a fake app, never the desktop.

While it works, a line you type (or something you say) is a correction, and `--dry-run` decides without acting.

## The panel

`wingman live` puts a small diamond in the menu bar. Click it for the panel (click again, or Esc, to close it; a
click in another app closes it unless a task is running or it is asking you something). Drag the panel's header to
float it on its own: a detached panel stays open, is resized from its edges, and its flow fills its height. Its size,
place and whether it floats are kept in `prefs.json`. Clicking the diamond brings a hidden detached panel back, and
attaches a shown one under the menu bar again (right-click the diamond: Attach / Float, Settings…, Quit). Settings ▸
Behaviour has the panel's text size (small, medium, large).

- **Header:** ◆ Wingman, a chip with the working model and where it runs ("qwen4 · local", "gpt-4.1-mini · ☁ cloud";
  a click switches it through the same path as Settings), the state (Idle, Listening, Thinking, Loading model,
  Working, Watching you, Waiting for you, Paused, Error, Done, Couldn't finish) and the gear for Settings.
- **Ask box:** type a request and press Return, or hold the mic button (or the talk key shown on the right). The
  panel never activates Wingman, so the app you are in stays in front while you type. While you hold the key your
  words appear in the box as you say them (Apple's on-device recogniser; the words it is still unsure of are
  lighter); Whisper's transcript is what is sent. The box grows to four lines, then its newest lines stay in view.
- **The task card:** the request as the title (two lines; click it for the rest), the app and site, a running clock
  and Stop (Resume when paused). Under it, **Now** and **Next** exactly as the working model wrote them, whole (no
  plan is made up for it; its newest check line is the Now, so it is not repeated in the flow); on a long task also
  its **Strategy** page, the tracked **Numbers** and, for a cloud Reactive Model (Fast), the **Cost** so far and an
  hour. Each card shows only its own task: anything stamped with another task's number is left off.
- **The flow**, in time order:

```
┊ the search field is empty                          the working model's earlier check lines (faint)
✓ Clicked “Search”                                   an action, past tense, by its visible name
✓ Pressed Return (2×)                                repeats grouped
✗ Click “Go”   it is not on screen now               a failure with its cause in a few words
✓ Clicked a spot in the window       [your cursor]   the real cursor was used
╭ Advisor · gpt-5 · ☁ cloud · 6.4 s ───────────╮    every other model call (Planner Model (Slow), Advisor,
│ Wait until it turns green, then click once.  │    Result check, Script writer, Request sorting, Read-back):
│ ▸ Show reasoning                             │    role, model, local or ☁ cloud, measured time, its
╰──────────────────────────────────────────────╯    conclusion in words, and its reasoning (or "No reasoning returned")
                         💬 wait for it to turn green   what you typed or said during the task
✓ Done: the Voyager 1 article is open.               the ending in plain words, never cut, with what it learned
   Learned: search from the box at the top.          (✗ Couldn't finish, ■ Stopped, ? Waiting for your answer)
                                         Open log ↗
```

  Everything is said once: what it said just before the end, or the refusal that ended it, is the ending's own
  sentence. When the result check's evidence is an element dump (`StaticText label="Input" value="1,813"`), the ending
  reads as the working model's own claim ("Done: Calculator shows 1,813") and "▸ Show what the check saw" opens the
  evidence as written. No timings in action rows (hover a row for its time). The acting model is tagged on an action only when it is not the one
  in the header. When it asks before a risky action the card shows the question with Deny and Allow (Return allows;
  no answer in a minute is Deny). "Dry run is on" sits above the card while dry run is on.

**One stream, two renderers.** Everything shown comes from the engine's event stream (`live/events.py`,
`docs/events.md`); nothing is drawn that the engine did not record. The same events are written to the task's
`agent.log` (`live/log_text.py`): human-readable, with every action's time, model, lane and method, every model
call's reply and full reasoning, and every row the panel folded away. `run.jsonl` stays the machine record (each
event as `"e:<kind>"`), so a finished task replays as the same rows. Drawing never holds up the session: events are
queued and drawn together on the main thread, at most ten times a second. Growth is bounded: the last 120 rows stay
as rows, older ones fold into one line per checkpoint stretch ("After checkpoint 2: 240 actions (14 failed), 1 model
call · 10 min").

**Your clicks and Wingman's.** While Wingman uses the real cursor for an action, every Wingman window (the panel, the
marker, Settings) lets the mouse through, and is put back after, also when the action fails
(`live/click_through.py`, on the executor's foreground hooks). The panel stays out of Wingman's own captures.

## Settings

A normal window (the panel's gear, or right-click the menu-bar diamond ▸ Settings…), in tabs:

- **Models:** one menu per role: Everyday brain (the reactive role), Careful brain (lessons, skill names, a second
  opinion), Coder, Deciding (triage; "Same as the Everyday brain" by default), Checking (verify; "Same as the Careful
  brain") and Advisor (cloud only). Each menu lists the model list's models that can do the role, labelled with where
  they run and whether they see images: "(local, 19.6 GB, sees images)", "(cloud · Ollama, text only)". The line under
  each menu says where it runs, what is sent there if that is not this Mac, and whether its key is saved. **Test**
  makes one tiny real call and reports the time to its first words and to the end; a model said to see images is
  shown a red square and asked its colour, so a wrong "sees images" shows. Changes apply from the next model call (a
  changed Everyday brain is reloaded).
- **Model list:** every model alike: its label (cut in the middle when long; the whole label as a tooltip), where it
  comes from ("built in", "config file", "added", ", edited", ", removed"), **Edit…**, and a ⋯ menu: Go to its page
  (its Ollama library page, ollama.com for cloud models, openrouter.ai/<id>, the Anthropic or OpenAI models docs),
  Pull (a model of this Mac's Ollama that is not pulled), Show in Finder (a local Ollama model's manifest, under
  `$OLLAMA_MODELS` or `~/.ollama/models`), Reset to the config file (an edited one), **Remove from the list** (every
  model; "Show removed models (N)" under the list shows them again with Put back), and **Delete from disk…** for
  every tag in this Mac's Ollama, a cloud tag's small entry included (a retired one too). That asks first in a sheet naming the model and its size, what deleting it frees when another tag shares its
  weights ("18.6 GB of it is shared with …, which keep it: deleting this tag frees 1.0 GB") and the list's models
  that run it; while a role uses it the sheet only says which, and nothing is deleted. Delete calls Ollama's
  `DELETE /api/delete`. Below the list, **Pulled into Ollama, not in the list**: every local model no list entry
  runs, with Add… (off, with the reason, for a retired model or an embedding model, which no role can use), so the
  list shows what is on disk. **Add model… ▸ Ollama on this Mac** can **Pull** a typed tag (ollama.com has no
  searchable JSON list of its library): it is checked against the registry's manifest (`registry.ollama.ai`), which
  also gives its size for a disk-space check (2 GB kept free), then pulled with `POST /api/pull` with a progress bar
  (bytes of total and speed) and Stop. It runs in the background; when a task is running on a model on this Mac the
  sheet says the pull will slow it. When it is done the model's capabilities fill the sheet, and Add puts it in
  the list. Where a provider's list does not say whether a model reads images (OpenAI), picking it in the sheet
  makes one tiny call with the red test square ("Checking…") and ticks Sees images by the answer; a role's or the
  Advisor's Test does the same check for every model, and turns Sees images on for an entry that turns out to read
  images, saying so.
- **API keys:** Anthropic, OpenAI, OpenRouter and Ollama Cloud, each with a secure field, Save, Remove and where the
  key comes from ("Saved in Keychain", "From the … environment variable", "Not set").
- **Advisor:** on/off; when to ask it (Automatically when stuck / Ask me first / Never); what it sees (Whole screen /
  Only the window being worked in); and a plain statement of what leaves the Mac when it is used, and which roles
  run in the cloud besides it.
- **Behaviour:** ask before risky actions; **Use my cursor and keyboard: When nothing else works** (the default) or
  **Never**; **Dry run: show what it would do, do nothing**; the talk key (presets or Record…); speak replies; show
  the marker; Quit.
- **Memory:** where it is stored (Reveal in Finder), how many lessons, notes and saved skills; per place (app and
  site) how many lessons and notes it holds and its current strategy page, with **Reset** (forgets that place's
  lessons, notes and strategy pages); the numbers an unfinished long task tracks, with their last value and rate;
  each lesson ("you said this" for the ones you told it, "you showed this" for the ones you showed it) and each
  skill, with Forget; a skill's **Show** opens its steps or its program, readable.
- **History:** the last 25 tasks, how they ended and how long they took, each with "Log" for its `agent.log`.

Choices are kept in `~/.wingman/prefs.json`. Prefs written before cursor use was a setting had a `"mode"`; a saved
`"background"` (the old panel's default, which refused every click that needs the real cursor) is reset once to
"When nothing else works", and the log says so.

| Setting | What it does |
|---|---|
| Use my cursor and keyboard: When nothing else works | As described under "Your input and its input": the background lane first, your cursor only when nothing else can do it, after a quiet moment, and given back. |
| Use my cursor and keyboard: Never | The foreground lane is off and no window is brought forward. What only your cursor could do (a click on a canvas, a double-click, a covered page's scroll) is not done; the log says "it needs your cursor, and cursor use is set to Never in Settings" and the brain is told why. Apps and pages open behind your window. |
| Dry run | Decides and shows the steps, carries out none ("Would click “Send”"). Every guard still runs, nothing is asked, the task ends at its first decision, no routine is written, no saved skill runs, and nothing is scored or learned. `--dry-run` keeps it on for the run. |

**HTTPS trusts what the Mac trusts.** Every outbound HTTPS call (the advisor, cloud model profiles, `wingman doctor`,
Settings) checks certificates against the macOS trust store (`truststore`), not Python's own list, so a work network
that inspects HTTPS with its own root certificate works as it does in Safari and Chrome. A certificate that the Mac
does not trust either is reported as such ("ollama.com's security certificate is not trusted by this Mac ... install
and trust its root certificate in Keychain Access"), not as "no network", and is not retried.

**API keys are kept in the macOS login Keychain**, as generic passwords with service `wingman` and the provider as
the account (`anthropic`, `openai`, `openrouter`, `ollama-cloud`). They are handed to Security.framework in memory,
never on a command line, never written to prefs, the config file or a log, and never shown again in the field. A key
is used whenever a call needs it; when there is none in the Keychain, the provider's environment variable is used
(`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`, `OLLAMA_API_KEY`). Error messages pass through
`secrets.redact`, which hides any known key and anything shaped like one. A key that a provider rejects shows as
"<Provider> did not accept the saved API key" in the live log; click it to open Settings.

**The marker:** a small diamond that appears only when it has something to tell you: beside your cursor with rings
while it listens, at the spot it acts on while it works (with a label and a stop button), amber when it waits for you
or is paused, a red shake and the reason on an error, a green tick when done. It is hidden while Wingman is idle,
never moves your cursor, ignores clicks except on its stop button (and lets Wingman's own clicks through). Turn it
off in Settings, or `marker = false`.

**Kept out of what Wingman sees, not out of your screenshots.** Every full-screen capture Wingman makes (for its
models and the advisor) leaves out the windows at or above an invisible anchor window ordered in below the panel and
the marker. The panel and the marker are not hidden from screen capture, so they show in your own screenshots (they
used to be, which made the panel look see-through in them).

`--say` (or "Speak replies" in Settings, or `speak = true`) reads short replies aloud: its questions, "done", "I'm
stuck". Logs are never read aloud.

**"Tell me when ..." is not supported yet.** Wording that may ask to wait for something later ("tell me when", "let
me know", "notify me", "keep an eye on") only brings in the triage call; when the model says the request waits for
an event that has not happened yet ("tell me when the download finishes"), it gets one plain line saying so and
nothing is done. "Tell me when my next meeting is", "remind me to buy milk" or "notify me in Slack settings" are
ordinary requests.

More than one Wingman process can run at once (a benchmark while you use the panel): macOS lets only one
process of a program capture the screen, so later processes capture through a small helper (+1 ms per window
region, +10 ms per full display, about 0.7 s once at start).

## Stopping it

- **Esc Esc** (within a second), anywhere, or the panel's (or the marker's) stop button: ends the task. So does typing or saying
  "stop" on its own; "pause" and "resume" pause and resume it.
- **Talk or type over it**: it stops what it is doing and follows the newest instruction.
- Risky actions (send, delete, buy, submit, ...) ask first (in the panel); `--confirm
  all|never` changes that.

## Your input and its input

**Which window it works in.** Every task starts with a line naming its target, "🎯 working in Google Chrome:
<window title>" (also in the run log and the score), and says so again when the target changes. When the request
quotes a window or page title ("the Chrome window titled \"Wingman bench: Reaction\"") the task works only in a
window whose title contains it: it looks in every process of that app (a second Chrome, for example), brings that
window forward if needed, and if there is no such window it does nothing and says which window is in front. A
request that names an app ("In Calculator, ...") works in that app even when another is in front. Otherwise it
works in the app you were looking at when you asked. A question stops and says what it sees rather than keep
using your cursor to search. Whether a request is a question is triage's verdict when triage ran; otherwise how it
reads: "what is ..." or "can you tell me ..." is, "can you try X?" is a request, question mark or not.

Wingman works through two lanes (measured in `docs/experiments.md`, "Background input lane"):

- **Background lane** (almost everything): Accessibility presses, field values, menu items and keystrokes posted
  to the target app. Your cursor does not move and the app you are in stays in front; you can keep working.
- **Foreground lane** (only when nothing else can do it): a click at a precise point inside one element (a
  canvas, a map, a game board), double-click, drag, and a few shortcuts. It waits for a quiet moment if you are
  typing or moving the mouse, says it is using your cursor and in which window, puts the cursor and the front app
  back afterwards, and for a few seconds treats your input as taking over (you move the mouse, it pauses instead
  of fighting you).
  What worked in the foreground is never remembered per app, so one canvas click does not make it take your
  cursor for buttons.
- **Covered Chrome:** Chrome stops painting a fully covered window and builds no page tree for pages loaded
  while covered. Wingman brings such a window forward once per task (`uncover_target = "auto" | "ask" | "never"`).
- In a browser the brain sees the page and the basic controls (address bar, back, forward, reload, tabs), not
  your bookmarks, extensions or menus. Screenshots and pixels are in sRGB, so colours match what the page sets.

## Watch how I do it

When it is struggling (or before it starts), say or type "watch me", "let me show you" or "watch how I do it", and do
the thing yourself. It stops acting at once: no model passes, no actions. The panel and the marker (beside your
cursor) say **Watching you** for the whole time, and the log has a line at the start and the end. Say or type
"done", "that's it" or "your turn", press Resume, or press Esc twice (Esc is common in apps, so this keeps what you
showed) when you are finished; "cancel", "discard", "never mind" or the Stop button throw it away ("stop" also ends a
running task); after 5 minutes with no input from you it ends by itself and keeps what you showed. The phrases are
matched on the whole utterance (no model call; "watch me play and tell me who wins" is a request). Said aloud, they
are transcribed first (Whisper, about 0.25 s) and work the same. Anything else you say or type meanwhile is kept with
the steps as narration and starts no task.

**What it records: what you did, not what the screen said once you began entering text** (limits below). Only while
it watches, and not what you do in Wingman's own panel. It starts *clean* and stays so until your first entry, which
is any of: a key that types, Tab, Return or an arrow with the focus in a text field (as read just after the key; a
focus seen in a field earlier was already an entry), a paste (⌘V or any menu item whose shortcut is V), a fill (⌘\),
undo or redo, a drag, Fn pressed twice with nothing between (macOS's default dictation shortcut; Globe is the same
key; another dictation shortcut, or the mic key, is not seen as one, and what it puts in a field counts only through
the focus or the character count below), secure input, a click into a text field or on something it cannot read or
has not seen while clean, the focus seen in a text field (or not readable) at any moment it looks, whoever put it
there (so a page that focuses a field itself is after entry from the start), a field whose character count changed
(or could not be read) with no key seen, a moment macOS switched the input watcher off, input that came too fast to
read, or a click whose element could not be read in time. A window read that fails only adds nothing to what is
clean. While clean, what you click is named by its label
and what changed may name new labels ("now on x.com; shows 'Start'"). *After entry*, to the end, an element is named
only if its exact label was seen while clean and it is a control (button, link, tab, menu item, checkbox, radio button,
pop-up) or the field you type into; anything else is told by role and place ("the second Row from the top"), and what
changed is a kind only (a new page opened, the window title changed, the list grew, the page changed, nothing visible
changed). Every event is numbered as the input watcher sees it, and a read of the window may add to what is clean
only if it ended before any entry (one function decides this). If macOS gives only a listen-only input watcher, it
is after entry from the start and says so. With Input Monitoring off there is no input watcher: watching starts,
records nothing, and the log says so. If you typed in the 2 minutes before it began (outside Wingman's own
panel), nothing on screen then counts.

**Privacy, in short.**
- *Protected:* everything typed on the keyboard, pasted, filled by shortcut, or dragged in, and what the screen shows
  after it.
- *Not guaranteed:* text entered with no key event while no field is seen with the focus (a replacement of the same
  length, a page filling a field during its first read); text already on the page before the demonstration began;
  personal details a page shows as ordinary buttons or links; a field whose accessible name repeats its content.

Typing is a kind of thing and the field ("typed an email address into 'Email'", "a card number", "a date", "some
text"); the characters are held only while one field is being typed in, to classify them, and nothing compares them
with the screen. The one text kept is an address typed into the browser's own address bar (Chrome, Edge, Brave,
Safari, Firefox, Arc: known by role and label, and in the window's toolbar, not inside the page): it must have a
scheme, or be a host of plain lowercase labels ending in a known top-level domain (`secrets.py`, `notes.md`,
`John.Li`, `hunter2.de` are searches), and it is kept as its host and at most three path words of lowercase letters
and hyphens, stopping before a word such as `reset`, `invite`, `u`, `in`, `to` or `transfer` (`x.com/reset/…`,
`venmo.com/u/…`; `humanbenchmark.com/tests/reactiontime` whole). Anything else typed there is "typed a search into" it.
**Password fields keep nothing**: while secure input is on no characters reach it at all, and a field whose role or
subrole is `AXSecureTextField` is a password field.

Each event is read as it arrives on a thread of its own (nothing inside the input watcher, which would hold up every
key on the Mac), in light Accessibility reads of that one app, each bounded to 0.25 s, all of one event's reads
sharing one 0.3 s deadline that each read keeps to (any event past it is unreadable, scrolls and drags included),
never a field's value; what a read had of fields' values and of the browser's own controls is dropped at once.
Typing is one step per visit to a field, however it was read: no count of keys anywhere. An error while watching ends
it with a plain line and nothing kept. No screenshots. At most 200 steps, and input that comes faster than it can be
read is counted; the read-back says which happened, and no skill is saved from it. The two Escs that end it are not steps.

**When it ends** it says in a sentence or two what it understood, in the log and aloud when speech is on: "You pressed
'cmd+L', typed 'humanbenchmark.com/tests/reactiontime' into 'Address and search bar' and pressed 'Return'. Next time
I'll go straight to that address." The model that words it is given the steps as above: never what you typed into an
app, but an address kept as above, and what you said to Wingman while showing it. Then it keeps:
- **Lessons** (source "shown", ranked and kept like the ones you told it) for the app and site where you began, through
  the lessons pipeline's rules: the careful brain (else triage), wherever that model runs, words them from the
  recorded steps, and a wording that names nothing you clicked, pressed, or typed or reached as an address is
  dropped; the steps' own wording stands in when none is left or there is no such model. A correction is worded the
  same way.
- **A macro** (the usual recorded-macro format) when the steps replay cleanly: 2 to 25 steps in one app, every
  target found by a label seen while clean and backed by a read of the same page with nothing after it that could
  change the page, no password, no paste or fill, nothing lost. Everything typed becomes a parameter: filled from the
  request when the request names the value, else left for the brain to supply when it calls the skill (such a skill
  is never replayed straight from a request). It is filed under the running task's request when the task had done
  nothing yet, else under what the model says the steps do.
- If a task was running, it carries on from the screen as you left it, with your steps and the lessons in its prompt
  ("THE USER JUST SHOWED YOU HOW"), and its own run is no longer taken as a clean macro.

Reply to correct what it understood: while the task runs this is the usual "told by you" path; with no task, a reply
in the next 2 minutes that starts like a correction is kept as a lesson only if the model reads it as being about the
demonstration ("no, I used the search box"); anything else ("actually, open my calendar") is a request as usual.
Everything stays in `~/.wingman` (the lessons, the macro, the run folder whose `run.jsonl` holds every step as above);
a model in the cloud gets them as any model does (see "What a cloud model is sent"). The wording and correction
prompts were checked on the real local model, text only (`docs/experiments.md`, "watch how I do it"); recording on
the real desktop has not run yet.

## What it learns, and where

Everything is under `~/.wingman/`:

| | What | Inspect |
|---|---|---|
| `skills/` | saved macros and routines, with their track record; a recorded run whose values cannot be changed (51 × 17) replays only for that exact request | `wingman memory`, `memory show NAME`, `memory remove NAME`, Settings ▸ Memory (Show, Forget) |
| `lessons.json` | the notebook: short lessons and many more notes per app and site, each with the run and events it came from (see below and "Long tasks") | `wingman memory` (`--all`, `forget ID`, `forget --place APP [SITE]`) |
| `strategies.json` | one strategy page per place and kind of goal, every version with the rate it achieved | `wingman memory` |
| `ongoing.json` | the state of a long task while it runs (removed when it ends normally) | offered when `wingman live` starts |
| `capabilities.json` | which background input method works in which app (so it is not relearned) | `wingman memory` |
| `scores.jsonl` | one line per task: how it was done, verified or not, seconds, passes | the file |
| `runs/` | one folder per task: every pass with where its time went (`timing`: read, first token, first action, model, actions, settle), every action with its own timing and input lane, routine attempts (their code too), verdicts and escalation steps (`run.jsonl`); the printed log plus one `⏱` line per pass (`agent.log`); each routine attempt as a file (`routines/`); the newest 50 are kept (`keep_runs`) | `wingman run` prints the folder when a task fails |
| `bench/` | benchmark results and each benchmark run's log and routine attempts | `wingman bench --table` |

With a verifier (the default), only verified successes teach it skills. `--no-learn` turns learning off for a run.

**Lessons.** `wingman memory` prints what it has learned, grouped by app and then site, one line per lesson with how
many times it was confirmed and when it was last used; lessons you told it are marked "told by you", those from
what you showed it "shown by you" (see "Watch how I do it"). They live in
`~/.wingman/lessons.json`.
- *Where they come from.* After each task, facts are read off what happened: an action that was refused or failed
  followed by one that worked, an action that changed nothing twice, a popup choice that worked, a click at a point
  where no element was listed, and (after a verified success only) the text the verifier quoted. The deliberate
  model only phrases those facts. A lesson is rejected when it names nothing seen in the run, repeats what the engine
  already does (screenshots, element ids, retries, verifying), or talks about scripts or routines; the fact's own
  wording is used instead when the model's is rejected.
- *Told by you.* What you say or type while it works is recorded with what it had just done; if the deliberate model
  reads it as a correction or a tip ("no, wait for green first", "use the search box instead"), not a redirect ("ok
  now open Notes", "stop"), it is saved in your meaning and the log says `📝 Noted for <site>: …` at once. A
  sentence starting "remember", "note that", "next time" or "from now on" is always saved, even with no task running
  (and then starts no task). Lessons you told it come first in prompts and are never retired by a run: only a later
  instruction from you on the same point replaces one, or `wingman memory forget ID`.
- *Scope.* App, site (the page's host in a browser, `*.ext` for a document window, nothing for the rest of the app)
  and an optional task kind. A prompt gets only the lessons for the app and page it is on, the most specific and the
  most recently confirmed first, within about 150 tokens.
- *Confirmation.* A lesson gains a confirmation when its fact is seen again or when it was shown in a run that was
  verified a success. One contradicted by a later run (it worked, now it changes nothing, or the reverse), shown in
  3 failed runs and no successful one, or unused for 90 days is retired; retired lessons stay in the file
  (`--all`). Near-duplicates in one scope are merged (word overlap, the model asked when it is unclear).
- *Old files.* A `lessons.json` from before (a plain list) still loads: its lessons are marked unverified and reach a
  prompt only if they name something specific (a quoted text, a site, a key combination); those from failed runs are
  retired.

## Long tasks that get better with time

"Play this RPG and work out the best way to grind", "farm gold for two hours", "keep doing this and get better at
it": a task with **no finish**. Triage recognises one (a gate on how such requests are phrased, a stretch of time,
"until I stop you", "keep ...ing", "get better", decides whether the call is made; the model decides), and the
task then never ends on a "done": it ends when you stop it, at the time limit the request gave, or on a hard
failure. Stepping stays the way it works (a long task the model calls a "routine" is stepped unless the request
reads as timed). What is added, all general (nothing in the code knows any game):

- **The notebook.** The lessons store now has two tiers. *Lessons* (as before) go into the short block every prompt
  in their place gets (4, about 150 tokens). *Notes* are reached only by retrieval: per pass, the entries for this app
  and site (or, for a native game, the kind of window it shows) are ranked by BM25 against the window title, the
  texts on screen, the brain's own check line, its plan and the request, lessons you told it first, within
  `notes_tokens` (400). Notes come from facts read off the run's actions (as lessons do), from the model at
  checkpoints (each must cite words or numbers found in what happened or on the screen, or it is not kept), and from
  the advisor. A lesson pushed out of the per-app cap of 30 becomes a note; a place keeps up to 400 notes. The notes
  sit in the prompt's stable part and change only when most of the top-ranked ones are new (at most every 3 passes,
  or at a checkpoint), because every change there costs a fresh read of that part; a place with no notes costs a
  file stat and nothing else. Ranking 400 notes takes 0.5 ms.
- **The strategy page.** One short page per place and kind of goal ("how I am doing this now and why"), always in
  the prompt during a long task, rewritten only at checkpoints, by the deliberate model, or by the advisor when it
  is set up, allowed and the number stalled twice in a row. Every version is kept with the rate the tracked number
  grew at while it was current (summed across sessions); a version that has run 5 minutes and does more than 15 %
  worse than the best earlier one is rolled back automatically ("Back to strategy v2: v3 gave 280/min against 420").
- **Tracked numbers.** At the start the deliberate model says what measures progress (XP, gold, score). A number in
  an element's text is read every pass; one drawn on a canvas is found in a window capture by Apple's Vision text
  recognition (its label and number) and read from that region every `track_seconds` (15) of work. The series goes
  to the run folder (`tracked.jsonl`); rates per minute of work overall, per checkpoint and per strategy version;
  a level-up that empties an XP bar counts as growth, a jump that looks like a misread waits for the next sample,
  unreadable samples are counted, and 5 in a row mean the tracker is lost. You can add one by saying "track gold
  too".
- **Checkpoints** every `checkpoint_minutes` (10) of work, and early when the tracked number stops growing for 3
  minutes or a tracker is lost: facts from the stretch become notes; the deliberate model summarises it, adds,
  confirms or retires notes and rewrites the strategy if the numbers say so; the step history is compacted to a
  summary line and its last 8 lines; the logs rotate; a screenshot is kept; the state is saved; and one line goes to
  the live log: "10 min: 420 XP/min, up from 310. New strategy v2. Fighting on the Ridge because it gives more per
  fight." The progress review of a routine in a long task uses the tracked rate, not "is it done". Stuck handling
  is unchanged, except that progress since the last checkpoint resets the ladder and the advisor's budget is
  `advisor_calls_per_hour` (4) instead of per task.

**Surviving hours.** The Mac and its display are kept awake while any task runs (an IOKit power assertion, released
when the task ends or Wingman quits; macOS drops it if the process dies). A model call, capture or read that fails
is retried with backoff (1, 2, 4 s); a local Ollama that stopped answering is waited for (`model_wait_seconds`,
120); past `failure_retries` (3) a long task pauses with a plain message instead of ending, and Resume carries on.
The state (goal, place, strategy version, trackers and their numbers, last checkpoint, notes pending) is written
atomically to `~/.wingman/ongoing.json`; after a crash, `wingman live` offers it when it
starts, and "resume" said or typed in the panel (or its Resume with nothing running) continues it; it never starts
by itself. `wingman run` mentions it once, and `wingman run resume` carries it on in the terminal for at most 12
hours (with nothing saved it says so and asks no model). Logs rotate at checkpoints (the first and the newest `keep_segments`
segments are kept), screenshots are kept only for checkpoints and failures, and everything the session keeps
between passes is capped (a simulated 5,000-pass session is a test). When you take over, it pauses as before and
says how long you did ("resuming (you took over for 40 s)"); paused time is not counted in any rate.

**Screens with no readable elements** (most games): every pass carries a screenshot, the prompt says to act by
point or key and how to hold a key (`{"action": "key", "keys": "right", "hold": 0.5}`, up to 3 s), "nothing
changed" and waiting for a change use the window's pixels, and the same key or click repeated with a visible effect
each time is not taken for going in circles.

## Benchmark and measured numbers

`wingman bench [TASK ...]` runs each request through the engine and scores it from ground truth, not from what
the agent claims: local test pages in Chrome (tic-tac-toe against the medium opponent, stepped; reaction, the one timed task; form;
grind) and native apps
(Calculator, TextEdit; the harness opens its own document and quits what it opened). `--fresh` runs cold
(nothing learned before), `--repeats N` shows the effect of learning, `--table` and `--compare A B` read the
results. The whack, catch and random tic-tac-toe pages were removed on 2026-12-17:
they measured only the routine path. The results below that name them are from before.

Measured on a MacBook Pro M3 Max, 64 GB, macOS 27.2, Qwen4-35B-A3B (q4_K_M, Ollama), from `docs/experiments.md`:

- **A step:** 1.0-1.7 s to the first action, 1.2-1.9 s per pass, at about 1,000 input tokens without a
  screenshot.
- **From the request to the first action** (the real session and the real Qwen4 brain and triage, driving a fake
  app, no desktop, 2026-12-17): 2.6-3.1 s before the changes of that evening, 1.4-1.7 s after (no triage call for an
  ordinary request, a shorter check line); an instant request about 0 s.
- **Full benchmark, cold, local models only: 7, 8 and 8 of 8** in three runs on consecutive commits (catch 28,
  29 and 28 of 29). The latest: tic-tac-toe against the medium opponent won the first game (57 s) and against the
  random one (50 s); reaction 10 of 10, median 43 ms (91 s); whack 35 of 35 down to the 250 ms window, median
  41 ms (55 s); catch on a canvas, from pixels with held keys, caught 28 of 29 in its third game (247 s, after a
  rejected early "done", two programs with errors, a fresh program that stalled and a repair that played); the
  web form 19 s; Calculator (51 × 17) 47 s; TextEdit 12 s.
- **Learning: every task twice with skills kept, 16 of 16.** Where a saved routine applied, the second run took
  11-30 s instead of 62-323 s with the same results: tic-tac-toe 62 s, then 30 s; reaction 68 s, then 28 s
  (median 52 ms, then 49 ms); whack 323 s, then 29 s (35 of 35 both times). Catch took as long the second time
  (167 s, then 175 s): the saved skill started before the page was ready and recovered after the progress review
  fired. A saved skill now waits for the screen to hold still first; not rerun yet.
- **Everyday tasks across three seeds, cold: 9 of 9.** Calculator 32, 61 and 16 s; the web form 20, 19 and 19 s
  (filled and submitted 4-6 s after the request is taken up, one submission each); TextEdit 17, 13 and 14 s. The
  model named its target by text in 22 of 44 actions.
- **Two sites it was not built against.** The owner's original request on a public tic-tac-toe page ("play tic tac
  toe against the bot until you can beat it"): pass in 57 s, cold, the first program won the first game. Repeating
  it in the same window "passed" by doing nothing on the already-won board; a routine that takes no action no
  longer counts as success. Searching Wikipedia and opening an article: 127 s by the long route the first time
  (three replies with a plan and no action, then a routine); on the current engine 25 s (type, click, verified)
  with a two-step macro `search_wikipedia(search_term)` learned, which then opened a different article in 6.5 s
  with no step-model call.
- **Routines on the real pages** (written once, first attempt): tic-tac-toe won the first game in 2.2 s (48 s to
  write); reaction test 10 of 10, 0 false starts, median 76 ms (27 s to write); whack 35 of 35 targets down to
  the 250 ms window, median reaction 117 ms (41 s to write).
- **Typing that replaces a field:** 15-44 ms through the field's value, 184-480 ms through the fallback, all in
  the background.
- Speech-to-text (Whisper large-v3-turbo on MLX): 5.2 s of speech transcribed in 0.26 s.
- **`grind` measures learning** (not yet run for real): a turn-based game drawn on a canvas (four areas, the best
  one offered last; a shop where one of two items raises the rate; HP to manage; numbers on the canvas). Scored from
  the page's own reports: XP per minute in the last third of the session against the first third (success at
  +25 %), whether the best area was found and the useful item bought. A scripted player that explores and settles
  scores 1.42 and finds both; one that stays put scores 1.01.
- **Long-task pieces on the real models** (2026-12-17, model calls only, synthetic screens): 400 tokens of notes in
  the stable part left the first action at 1.08 s (1.0 s with none) and got 10 of 10 actions right; in the per-pass
  part the first action took 1.72 s at 400 tokens and 3.23 s at 1,600. Triage of 24 requests: 23 right as long or
  not. Clicks from a screenshot alone on a canvas game: 24 of 24 inside the button, median 7.8 points off. Vision
  read 150 of 150 synthetic number crops (26 ms each); the local model 30 of 30 (0.41 s each). Checkpoint calls: 7.6-
  7.9 s, every note citing what was observed. Details in `docs/experiments.md`.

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
  need a routine, and the first run of a loop or a game costs tens of seconds of routine writing before anything
  happens; later runs reuse the saved skill.
- **The step brain still slips** (a neighbouring element number, a reply with a plan and no action, a field
  skipped); the checks and the ladder (verify, repair, a routine) are what make tasks come out right, often at two
  to three times the time of a clean pass.
- **The benchmark is six tasks** on pages and apps built or chosen for it; three seeds were run for the everyday
  tasks and two unseen sites were tried. That is not broad coverage.
- **Not yet acted in a real run** (`docs/experiments.md` has no run where they did): the no-stepping
  rule for real-time tasks, the blind-run check, the setup before a routine or a saved skill and the guard on your
  own page, exact-request-only macros, the "already done" and "answered" outcomes, the settle wait before a
  saved skill, the bounds on a deep write, follow-ups restated by triage, refusing a
  repair that repeats an empty search, instant requests, triage only when hinted, the target re-check before
  acting, the pixel print for "nothing changed", the same-actions refusal, the per-pass timings, dry run and cursor
  use "Never", watching how you do it (recording from the real input watcher and Accessibility), and the panel, marker and Settings window (shown on screen and captured, but not yet used for a real
  task). They are tested
  with simulated apps and fakes only (the prompt changes and the triage gate were also checked against the real
  model, text only).
- **"The same actions before a search" is read from the source**, in the order the lines are written, not traced
  at run time: an action later in a loop body that runs before the search on the next round does not count.
- **Every benchmark task starts with its page already open**, so the 8 of 8 results say nothing about a request
  whose subject is not on screen. The one real run of that kind (2026-12-17) failed and acted on the owner's own tab.
- **Whether a saved skill's subject is on screen is a text match.** One of its texts on an unrelated page (a
  "New game" button) counts as on screen; a page whose texts changed since it was learned counts as not, and gets
  a setup it did not need.
- **Every number here is from one machine:** a MacBook Pro M3 Max, 64 GB, macOS 27.2, local models only.
- A native combo box that ignores its value cannot have its text replaced in the background; that typing is
  refused rather than sent elsewhere.
- Hosted connectors: OpenAI was called for real (text and an image, streamed, 2026-12-17); Anthropic, OpenRouter
  and Ollama Cloud are built from their docs and tested with fakes only. The advisor has not yet run in a real stuck
  task.
- **Long tasks have not run on the real desktop**, nor has the grind benchmark: checkpoints, tracking from a real
  window, resume after a real crash, hours of uptime, and whether play actually improves are tested with fakes and
  model calls on synthetic screens only. The tracking proposal from the local model gave no screen region for a
  canvas number (so Vision finds it), and the time it adds before a long task's first action has not been measured.
- **The decision point (`decide.py`) is English only and not yet wired into the loop.** Its word lists (control
  words, the instant table, acknowledgements, the gate) are English; another language finds none of them, so with
  no task running it is taken as a request with no model call.
- Main display only. It runs as you, on your desktop: close password managers and anything private first.

## Documentation

- [docs/model-evaluation.md](docs/model-evaluation.md): how models were chosen, the evaluation kit (`eval/`), results
  so far, and how to rerun them on another Mac.
- [docs/experiments.md](docs/experiments.md): everything tried and measured, dated.
- [docs/todos.md](docs/todos.md): open bugs and ideas from real runs.

## Develop

```bash
uv run pytest -q
```
