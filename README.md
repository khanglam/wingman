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
request hints at something else: a timed task or a script, something to watch for, a question, or a follow-up to the
previous request (which triage restates). Otherwise the task is stepped with no call first. If the brain then asks
for a routine (`automate`) or a watcher, triage is called at that point and decides as it would have at the start (a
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

**A skill written from something kept local is kept local.** When any prompt of a task held something kept local
(a lesson from what you typed while showing it, a local note, the steps you showed), or a local skill ran in it, what
the task saves (a routine, a macro, a repair) has `local: true`. A model off this Mac is never offered it in "SKILLS
YOU KNOW", never repairs or practises it (with only a cloud coder it is not repaired; a cloud deep coder or the
advisor is left out), never generalises its steps, and is told how its runs ended without its program's own words.
Files from before read as not local.

A saved routine that fails in a task being stepped (the brain called it) is not repaired there: the failure is
counted and the brain carries on step by step. It is repaired at once only in a task that needs a routine (above);
when the task got done anyway, the repair is written in the background.

**Trying before writing.** A routine's first program is not written from one read of the screen alone. Before
it, the step brain does the first actions of the task itself, one at a time (`scout_actions`, 2), and Wingman (not
a model) watches the window for a few seconds after each: which texts appeared and went, how the window's main
colours changed and when ("+3.0 s: colours now green 70 %"), what was acted on and through which input lane, or
that nothing changed. Every coder call of the task gets that as an "OBSERVED BY TRYING" block. It is bounded
(`scout_seconds`, 30) and off with `scout = false`; it never runs before a saved skill or for a task triaged as
steps, and its actions go through the same guards as any step.

**A repair must use the evidence.** A repaired program in which nothing that could change a failed search's
outcome has changed is not run: the same search that matched nothing (the same colour in the same region, or the
same `w.find` filters) after the same actions (kind, target expression, order). The coder is told which search and
what the region showed instead; if the next program repeats it again, the one after is written afresh. A search
after a changed action runs (the fixed click may be what makes the colour appear), and so does one for a colour or
text the scout saw appear. The facts of a failed run lead with what was there ("the regions you captured showed blue 92 %").

**Texts of later states are allowed.** A program for a page that changes state has to look for texts that are not
on screen yet ("Click to start", "Too soon"). It is held back only when nothing it looks for is known at all: not on
screen, not in the request, not seen while trying the first actions, not seen by an earlier run of the task. Then
the coder is warned once, and the same program runs if it sends it again. Which of its texts never appeared is told
to the repair after the run. When the first actions tried were all refused or changed nothing, the coder is told that
in one line instead of being given "observations".

**Follow-ups.** Triage is shown the previous request and how it ended, and restates a follow-up ("try again") as
a request that stands alone; the setup, the scout, the coder, the verifier and the skills work on that, never on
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
| triage (`triage_model`) | steps, routine, watch or answer: one short call, only when the request hints at one of the last three or follows up the previous one | the reactive model |

All Qwen4 profiles are the same weights (`qwen4:35b-a3b-q4_K_M` in Ollama), so only one model is loaded. Other
built-in profiles: `qwen3-vl-fast` and `claude` (`wingman models` lists them and whether each is reachable).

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

A cloud model as the Everyday brain gets a screenshot and the screen's text at every step (password fields
blacked out); in the other roles, your request and the screen's text whenever the role is used. A cloud call is
retried once on a transient failure, its errors name the provider (a rejected key, no credits, a retired model, an
Ollama app that is not signed in), and it skips the extra prompt-prefix call a local Ollama model gets (that cache
is on this Mac only).

**What is kept local stays local, whichever role a cloud model fills.** A lesson kept local (one from a demonstration
in which you typed something other than an address) and the steps you showed it mid-task are never sent to a model
that runs off this Mac, in any role or as the advisor: every prompt is built for the model that reads it
(`models.leaves_mac`), so such a model gets lessons and notes only in their cloud form (built from a whitelist of step
kinds, labels, keys and hosts; none when a lesson kept local has no such form), the shown steps only in their
whitelist form (or not at all), and is never asked to compare a lesson kept local. A note or strategy page that a
model on this Mac writes from a prompt holding something kept local is kept local too. Wording a
demonstration (what it understood, a correction right after) is done only by a model on this Mac; with none, the
steps' own words stand in. What a cloud Everyday brain sees on screen (the screenshot and the screen's text) is the
price of choosing one, and Settings says so under that role.

**Where the list lives.** Built-in profiles (below) and the config file's `[models.*]` tables can be edited in
Settings too: the edit is an override in `~/.wingman/prefs.json` (`model_overrides`: only the fields changed: model
id, sees images, thinking or effort, max reply tokens, the 0-1000 click grid), applied on top, and "Reset to the
config file" drops it; the config file is never rewritten. Any model can be removed from the list: one added in
Settings (kept in `prefs.json` under `"models"`, the profile fields it sets) is deleted, a built-in or config one is
left out (`hidden_models`) and "Show removed models" puts it back. A model that fills a role (or is the advisor)
cannot be removed until another takes its place; a
name is unique across the three, and an older choice of a pulled model (`"ollama:<model>"`) became a list entry.
Every entry point loads settings the same way (`prefs.user_settings`: the config file, then the models and roles
chosen in Settings, then that command's flags): `live`, `run`, `chat`, `resume`, `doctor`, `models` and `practice`.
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

## Ways to use it

```bash
uv run wingman live                       # the menu-bar panel; --ui pill for the slim bar; --terminal for this terminal
uv run wingman run "make a note titled groceries"   # one request; exit code 0 if it was done
uv run wingman chat                       # requests one after another; /model NAME, /models, /skills, /quit
uv run wingman doctor                     # what is missing, and how to fix it (--json for scripts)
uv run wingman resume                     # carry on with a long task a crash, a restart or quitting interrupted
uv run wingman notebook                   # what it knows per place, its strategy pages, a long task's numbers
```

While it works, a line you type (or something you say) is a correction, and `--dry-run` decides without acting.

## The panel

`wingman live` puts a small diamond in the menu bar. Click it for the panel (click again, or Esc, to close it; a
click in another app closes it unless a task is running or it is asking you something). Right-click the diamond for
Settings… and Quit.

- **Header:** the state (Idle, Listening, Thinking, Working, Watching you, Waiting for you, Paused, Error, Done) and a gear that
  opens the Settings window.
- **Ask box:** type a request and press Return, or hold the mic button (or the talk key shown on the right). The
  panel never activates Wingman, so the app you are in stays in front while you type. While you hold the key your
  words appear in the box as you say them (Apple's on-device recogniser; the words it is still unsure of are
  lighter); when you let go, Whisper's more accurate transcript replaces them and is sent. The box grows with what
  it holds, typed or spoken, up to four lines (then its newest lines stay in view), and shrinks back once it is sent.
- **The task card:** the request as the title (two lines; click it for all of it), a running clock and Stop (Resume
  when paused), then the live log, where a line wraps to two lines (what it said to you and how the task ended: four)
  and a click on a cut-off line shows the rest, and "Open log ↗", which shows the task's detailed log in Finder. When it asks before a risky action the card shows
  the question with Deny and Allow (Return allows; no answer in a minute is Deny). A line "Dry run is on" sits above
  the card while dry run is on.

**The live log** is plain words, one line per thing that happened, in order:

```
  The task requires interacting with a human benchmark test (likely a reaction-time test)…   its understanding (quiet)
  No Human Benchmark visible; need to open it                                     the model's own check line (quiet)
✓ Opened humanbenchmark.com/tests/reactiontime                            0.2 s
✗ Click a spot in the window   it needs your cursor, and cursor use is set to Never in Settings
✗ Didn't do it   the page changed while it was thinking
✓ Waited 1 s ×3                                                           3.0 s   identical lines collapse
✓ Second opinion: click the box itself, and wait for green              (the cloud advisor: "The advisor's advice: …")
  Noted for humanbenchmark.com: Wait for the box to turn green before clicking
✗ Anthropic did not accept the saved API key   click to open Settings
✗ Stopped: you pressed Esc twice
```

Actions are in the past tense with the visible name of their target; refusals and failures give a plain reason
(what follows a ";" in the engine's message is advice to the model and is left out); a line still in progress shows a
live timer; durations are shown only for actions (the card's clock is the total). Lines with the model's thinking
behind them have a ▸ and open on a click. There are no element ids, input methods, JSON, coordinates or per-pass
timings here.

**Where the detail is.** Everything else goes to the task's folder, `~/.wingman/runs/<run>/`: `agent.log` (one
technical line per action, e.g. `▶ click element [16]  (6.2s)  → ok`, with the ⏱ timing of each pass, refusal
details, element ids and lanes) and `run.jsonl` (every record, including each thinking model's full thinking).
`agent.log` holds each action once. The terminal and `wingman chat` print the plain lines.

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
  the marker; the interface (panel or pill, from the next launch); Quit.
- **Memory:** where it is stored (Reveal in Finder), how many lessons, notes and saved skills; per place (app and
  site) how many lessons and notes it holds and its current strategy page, with **Reset** (forgets that place's
  lessons, notes and strategy pages); the numbers an unfinished long task tracks, with their last value and rate;
  each lesson ("you said this" for the ones you told it, "you showed this" for the ones you showed it) and each
  skill, with Forget.
- **History:** the last 25 tasks, how they ended and how long they took, each with "Log" for its `agent.log`.

Choices are kept in `~/.wingman/prefs.json`. Prefs written before cursor use was a setting had a `"mode"`; a saved
`"background"` (the old panel's default, which refused every click that needs the real cursor) is reset once to
"When nothing else works", and the log says so.

| Setting | What it does |
|---|---|
| Use my cursor and keyboard: When nothing else works | As described under "Your input and its input": the background lane first, your cursor only when nothing else can do it, after a quiet moment, and given back. |
| Use my cursor and keyboard: Never | The foreground lane is off and no window is brought forward. What only your cursor could do (a click on a canvas, a double-click, a covered page's scroll) is not done; the log says "it needs your cursor, and cursor use is set to Never in Settings" and the brain is told why. Apps and pages open behind your window. |
| Dry run | Decides and shows the steps, carries out none ("Would click “Send”"). Every guard still runs, nothing is asked, the task ends at its first decision, no routine is written, no saved skill or watcher runs, and nothing is scored or learned. `--dry-run` keeps it on for the run. |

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

**The old pill:** `wingman live --ui pill`, Settings ▸ Behaviour ▸ Interface (from the next launch), or `ui = "pill"`
in the config. Its ⋯ menu has Settings… too. Both interfaces run on the same session wiring.

`--say` (or "Speak replies" in Settings, or `speak = true`) reads short replies aloud: its questions, "done", "I'm
stuck", watcher alerts. Logs are never read aloud.

**Watchers.** Ask "tell me when the download finishes" or "when the build is green, open the report": a model
writes a small read-only check, Wingman runs it every few seconds while it is not busy, and notifies you (or does
the "then" part) when it fires. A watcher is set up only when triage says the request asks for one; something to
do now is never answered with a watcher. `wingman watch` lists them; `wingman watch rm|on|off ID`.

**Practice.** A routine can report how well a run went with `w.score(12, "catches")` (higher is better).
`wingman practice SKILL [--rounds 5] [--confirm-runs 2]` runs the saved version through the engine, asks the
coder for a version that changes one thing, runs that the same way, and keeps it only if it scores higher (by
more than `practice_margin`); otherwise it keeps the old one. It stops after two rounds without a better version.
Kept versions go through the skill's history, so `wingman skills rollback` undoes them; `wingman skills show
NAME` lists the scores per version.

More than one Wingman process can run at once (a benchmark while you use the panel): macOS lets only one
process of a program capture the screen, so later processes capture through a small helper (+1 ms per window
region, +10 ms per full display, about 0.7 s once at start).

## Stopping it

- **Esc Esc** (within a second), anywhere, or the panel's (or the marker's) stop button: ends the task. So does typing or saying
  "stop" on its own; "pause" and "resume" pause and resume it.
- **Talk or type over it**: it stops what it is doing and follows the newest instruction.
- Risky actions (send, delete, buy, submit, ...) ask first (in the panel, or the pill turns amber); `--confirm
  all|never` changes that.

## Your input and its input

**Which window it works in.** Every task starts with a line naming its target, "🎯 working in Google Chrome:
<window title>" (also in the run log and the score), and says so again when the target changes. When the request
quotes a window or page title ("the Chrome window titled \"Wingman bench: Catch\"") the task works only in a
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
matched on the whole utterance (no model call; "watch me play and tell me who wins" is a request). With a brain that
hears audio itself, a short utterance (under 3 s) is transcribed first so "watch me", "done" and "stop" said aloud
work the same. Anything else you say or type meanwhile is kept with the steps as narration and starts no task.

**What it records,** from the same input watcher that notices you taking over, only while it watches and never what
you do in Wingman's own panel. Nothing is read inside the input watcher itself (a slow app would hold up every key on
the Mac); each event is read as it arrives on a thread of its own, in light Accessibility reads of that one app,
each bounded to 0.25 s, never a field's value: for a click the element hit (role and label), for a key the focused
field (role, subrole, name), and the app, window and page address at that moment. Then shortcuts and keys (⌘L,
Return, Tab), pastes, scrolls (merged), and typing as one step per field. When you pause, the window is read once to
say what your steps since the last pause changed ("after steps 2-3: now at x.com/y; shows 'Start'"). No
screenshots. At most 200 steps, and input that comes faster than it can be read is counted; the read-back says which
happened, and no skill is saved from it. The two Escs that end it are not steps.

**What you type is not kept (default deny).** A typing step says what kind of thing went into which field ("typed an
email address into 'Email'", "a card number", "a date", "an address", "some text"); a paste says "pasted into 'X'".
The characters stay in memory only, to recognise them, and are dropped when it stops watching. The one exception is
an address typed into the browser's own address bar (Chrome, Edge, Brave, Safari, Firefox and Arc, known by role and
label; any other field gets no exception): it must have a scheme, or be a host of plain lowercase labels ending in a
known top-level domain (a two-letter one that is also a file extension, like `.py` or `.md`, only with a path after
it), so `secrets.py`, `notes.md`, `John.Li` and `hunter2.de` are searches. It is kept as its host without labels that
look like ids, and the path's segments while they are lowercase words and hyphens of at most 15 characters; at the
first other one the rest becomes "…" (`docs.google.com/document/d/…`; `humanbenchmark.com/tests/reactiontime`
whole).
Anything else typed there is "typed a search into" it. Addresses read off the screen are cut the same way, and to
their host when the path holds something you typed. **What you typed showing up again is not kept either**: a new text
on screen or window title that overlaps it (compared on letters and digits, so "(555) 123-4567" matches "5551234567"),
appears next to the field you typed into, or follows typing that could not be read or a paste, is told only as "the
page showed what was typed" or "the window title changed". Window titles are kept only as they were before you typed
anything, as the page names itself. **Password fields keep nothing**: while macOS's secure input is on the input
watcher passes on no characters at all, a field whose role or subrole is `AXSecureTextField` is a password field, and
typing whose field could not be told for sure keeps nothing: read more than 100 ms after the key (a light read takes
0.2 ms; a fast typist's next key comes 50-120 ms later), read after a later click or focus-moving key was already
waiting, the focus moving with no key or click between, or an unreadable field after a click on a password field or
on something that was not read.

**When it ends** it says in a sentence or two what it understood, in the log and aloud when speech is on: "You pressed
'cmd+L', typed 'humanbenchmark.com/tests/reactiontime' into 'Address and search bar' and pressed 'Return'. Next time
I'll go straight to that address." The model that words it is given the steps as above, never what you typed. Then it
keeps:
- **Lessons** (source "shown", ranked and kept like the ones you told it) for the app and site where you began, through
  the lessons pipeline's rules: the deliberate model words them from the recorded steps, and a wording that names
  nothing you clicked, pressed, or typed or reached as an address is dropped; the steps' own wording stands in when
  none is left. Their text never leaves this Mac. What a model off this Mac (the cloud advisor) may be told of a
  demonstration is built from a whitelist, not by taking things out: the kind of each step, labels that were on screen
  before you typed anything, keys and hosts ("In Google Chrome, as the user showed: press 'cmd+L', then type into
  'Address and search bar', then press 'Return'"), in place of the first lesson and of your steps while it drives;
  the other lessons, and a correction of a demonstration, are kept local. The read-back, the lessons and a
  correction are worded only by a model on this Mac (the steps' own wording when there is none).
- **A macro** (the usual recorded-macro format) when the steps replay cleanly: 2 to 25 steps in one app, every click
  and field with a name to find it by and backed by a read of the same page (a click right after the page moved on,
  with no pause, is not), no password, nothing typed that could not be told, no field typed into twice, nothing lost.
  What you typed becomes a parameter: filled from the request when the request names the value, else left for the
  brain to supply when it calls the skill (such a skill is never replayed straight from a request). An address stays
  in it as kept (host and path); one cut at an id is a parameter too, filled from the request. A demonstration with a
  paste in it gives no macro. It is filed under the running task's request when the task had done nothing yet, else
  under what the model says the steps do.
- If a task was running, it carries on from the screen as you left it, with your steps and the lessons in its prompt
  ("THE USER JUST SHOWED YOU HOW"), and its own run is no longer taken as a clean macro.

Reply to correct what it understood: while the task runs this is the usual "told by you" path; with no task, a reply
in the next 2 minutes that starts like a correction is kept as a lesson only if the model reads it as being about the
demonstration ("no, I used the search box"); anything else ("actually, open my calendar") is a request as usual.
Everything stays in `~/.wingman` (the lessons, the macro, the run folder whose `run.jsonl` holds every step as above).
A model off this Mac (a cloud role or the advisor) is never told a lesson kept local, gets other lessons and the steps
you showed only in their cloud form, and never words a demonstration (see "What is kept local stays local"). The
wording and correction prompts were checked on the real local model, text only (2026-12-17, Qwen4 thinking, four
demonstrations with typed values redacted and six replies: 2-5 s, all six replies judged right); recording on the
real desktop has not run yet.

## What it learns, and where

Everything is under `~/.wingman/`:

| | What | Inspect |
|---|---|---|
| `skills/` | saved macros and routines, with their track record, scores, and the last 3 versions of a changed routine; a recorded run whose values cannot be changed (51 × 17) replays only for that exact request | `wingman skills`, `skills show NAME`, `skills rollback NAME`, `skills rm NAME` |
| `lessons.json` | the notebook: short lessons and many more notes per app and site, each with the run and events it came from (see below and "Long tasks") | `wingman lessons` (`--all`, `--forget ID`, `--path`), `wingman notebook` |
| `strategies.json` | one strategy page per place and kind of goal, every version with the rate it achieved | `wingman notebook` |
| `ongoing.json` | the state of a long task while it runs (removed when it ends normally) | `wingman resume` |
| `capabilities.json` | which background input method works in which app (so it is not relearned) | `wingman apps` |
| `scores.jsonl` | one line per task: how it was done, verified or not, seconds, passes | the file |
| `runs/` | one folder per task: every pass with where its time went (`timing`: read, first token, first action, model, actions, settle), every action with its own timing and input lane, routine attempts (their code too), verdicts and escalation steps (`run.jsonl`); the printed log plus one `⏱` line per pass (`agent.log`); each routine attempt as a file (`routines/`); the newest 50 are kept (`keep_runs`) | `wingman run` prints the folder when a task fails |
| `watchers/` | your watchers and their state | `wingman watch` |
| `bench/` | benchmark results and each benchmark run's log and routine attempts | `wingman bench --table` |

With a verifier (the default), only verified successes teach it skills. `--no-learn` turns learning off for a run.

**Lessons.** `wingman lessons` prints what it has learned, grouped by app and then site, one line per lesson with how
many times it was confirmed and when it was last used; lessons you told it are marked "told by you", those from
what you showed it "shown by you" (see "Watch how I do it"). They live in
`~/.wingman/lessons.json` (`wingman lessons --path`).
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
  instruction from you on the same point replaces one, or `wingman lessons --forget ID`.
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
atomically to `~/.wingman/ongoing.json`; after a crash, `wingman resume`, or "resume" typed in the panel (or its
Resume with nothing running), continues it. Logs rotate at checkpoints (the first and the newest `keep_segments`
segments are kept), screenshots are kept only for checkpoints and failures, and everything the session keeps
between passes is capped (a simulated 5,000-pass session is a test). When you take over, it pauses as before and
says how long you did ("resuming (you took over for 40 s)"); paused time is not counted in any rate.

**Screens with no readable elements** (most games): every pass carries a screenshot, the prompt says to act by
point or key and how to hold a key (`{"action": "key", "keys": "right", "hold": 0.5}`, up to 3 s), "nothing
changed" and waiting for a change use the window's pixels, and the same key or click repeated with a visible effect
each time is not taken for going in circles.

## Benchmark and measured numbers

`wingman bench [TASK ...]` runs each request through the engine and scores it from ground truth, not from what
the agent claims: local test pages in Chrome (tic-tac-toe, reaction, whack, catch, form, grind) and native apps
(Calculator, TextEdit; the harness opens its own document and quits what it opened). `--fresh` runs cold
(nothing learned before), `--repeats N` shows the effect of learning, `--table` and `--compare A B` read the
results. `scripts/probe_coder.py` compares coders on simulated apps, no desktop (`--deep MODEL --deep-after N`
for the two-speed schedule).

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
- **Practice on the live catch page, two sessions:** every score it read off the screen matched the page's own.
  At medium speed the saved version caught 29 of 29 twice (nothing to gain; candidates 28 and 27); at hard speed
  it caught 33 and then 39 of 42, the candidates 26 and 31. All four candidates were rejected and the skill was
  left as it was.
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
- **Real-time canvas games: one game.** Catch passed in the last full runs (28, 29, 28 of 29, and 27 and 23 with
  learning), sometimes only after several repairs. One game on one page is not a general result.
- **The step brain still slips** (a neighbouring element number, a reply with a plan and no action, a field
  skipped); the checks and the ladder (verify, repair, a routine) are what make tasks come out right, often at two
  to three times the time of a clean pass.
- **The benchmark is eight tasks** on pages and apps built or chosen for it; three seeds were run for the everyday
  tasks and two unseen sites were tried. That is not broad coverage.
- **Practice has not yet produced an improvement.** It has run for real and is safe (it never made a skill worse),
  but four candidates from the fast coder were all worse than the program the thinking coder wrote first. The same
  program scored 33 and 39 in two games, so one run per version cannot tell a small gain from luck: practice now
  runs each version twice and keeps a candidate only if it beats the current average by more than half that
  version's own spread, and the thinking coder proposes the first candidate. Neither change has run for real yet.
- **Not yet acted in a real run** (`docs/experiments.md` has no run where they did): watchers, the no-stepping
  rule for real-time tasks, the blind-run check, the setup before a routine or a saved skill and the guard on your
  own page, exact-request-only macros, the "already done" and "answered" outcomes, the settle wait before a
  saved skill, trying before writing, the bounds on a deep write, follow-ups restated by triage, refusing a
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
- Main display only. It runs as you, on your desktop: close password managers and anything private first.

## Develop

```bash
uv run pytest -q
```
