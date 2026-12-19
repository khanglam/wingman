# Wingman · Product vision and engineering plan

Khang should be able to open an unfamiliar app, hold a key and say **“Figure this out and get good at it.”** Wingman should start doing useful work, take a correction while it works, and return later with evidence of what it learned. The first encounter should feel fluid. By the tenth encounter it should need fewer instructions, make fewer mistakes and handle more of the work locally.

This document records the intended design and how we will judge it. [Progress](PROGRESS.md) records measured results and open gaps. [Run instructions](README.md) and [acceptance scenarios](uat/README.md) cover setup and evaluation.

## The experience

The interaction reference is the [SkyDive demonstration](https://www.youtube.com/shorts/rwkaP2wOoiU). Its pace is a design reference. We measure our own latency on a Mac.

**On the first day** Khang points Wingman at the current window. “Fill this in using my usual choices.” Wingman understands which window he means, applies relevant preferences, and asks one focused question if a consequential detail is missing. “Actually, make it large” supersedes pending actions. “Always use large on this site” survives a restart and applies only where it belongs.

**After practice** Khang starts a game and asks Wingman to finish a quest. It can read the HUD, navigate, fight, recover and return to the quest giver. “Go for the purple one first” changes its strategy. “How are you doing?” should let it answer while the controller continues. “Stop” releases input even during a model outage.

**When Khang comes back** he can see what finished, what failed, what changed and how the new version performed on fresh attempts. If the evidence is inconclusive, Wingman says so and keeps the last reliable version available.

## Architecture

The live session owns the user's intent, task state and permission to act. The reasoning model proposes actions. Local execution handles timing and reports observations. The interface stays available throughout.

```mermaid
flowchart TD
    User[Voice and keyboard] --> Session[Live session]
    Session --> UI[Mac panel and menu bar]
    Session <--> Planner[Reasoning and planning]
    Planner <--> Memory[Context and memory]
    Session --> Executor[Desktop actions and local controllers]
    Executor --> Mac[Apps and games]
    Mac --> Perception[Screen and accessibility observations]
    Perception --> Session
    Perception --> Verifier[Outcome checks]
    Verifier --> Practice[Compare, retain or roll back]
    Practice --> Skills[Versioned skill library]
    Skills --> Executor
    Practice --> Memory
```

| Component | Design decision | Reason |
| --- | --- | --- |
| Live session | Process speech, input, model output and controller reports concurrently. Give Stop and redirection priority. | A slow network request must never own the keyboard. |
| Mac interface | Keep a non-activating panel and menu-bar control. Show live words, current activity, elapsed time and the outcome. Expand for conversation, memory, progress and settings. | Khang can work in the foreground app and glance at Wingman. |
| Perception | Resolve the intended window, read accessible controls when useful, and use pixels for visual tasks. Recheck the target after focus or layout changes. | A stale screenshot can turn a correct plan into a wrong click. |
| Planning | Stream complete tool calls, batch independent steps, and wait for observations at decision points. Escalate difficult reasoning when evidence warrants it. | Round trips dominate unfamiliar workflows. |
| Execution | Give one actor control of input at a time. Run timing-sensitive routines locally. Wake planning on completion, unexpected changes, stalls or user input. | Games and repetitive work require feedback faster than a cloud model can supply. |
| Verification | Check the resulting document, app state or independent grader. Record failures and uncertainty. | A successful tool return alone cannot prove the user's goal was met. |

### Interruptions and failure recovery

- Pressing the talk key cuts off speech immediately. Local dictation provides live feedback. The final transcript and typed messages share the same session.
- Distinguish a new instruction, an answer to a pending question, demonstration narration and a status question. A correction invalidates stale actions. Preserve completed effects so replanning can resume safely.
- Stop is available by voice, keyboard, panel and menu. Release held keys, terminate owned work and discard late model or transcription output. An outstanding network request may take longer to close.
- Retry transient failures before actions are dispatched. After a partial effect, observe what changed before attempting anything again. Never repeat a submission just because the connection dropped.
- Detect stalled work, retain checkpoints and offer to resume interrupted long tasks. Yield to physical input and preserve Khang's windows and documents.

## Memory across sessions

| Memory | What it holds | How to test it |
| --- | --- | --- |
| Working | Current goal, visible state, corrections and outstanding actions | Redirect midway and verify the next action changes. |
| Episodic | A particular attempt, outcome, conditions and evidence | Retrieve a prior failure after restarting. |
| Semantic | Facts about a task or environment, with sources and confidence | Correct an outdated fact and check that the correction wins. |
| Personal | Explicit preferences scoped to a site, app, task or all tasks | Repeat the request in matching and unrelated contexts. |
| Procedural | A reusable controller, prerequisites, tested versions and performance | Transfer it to a fresh task and recheck its behavior. |

Retrieve a small amount of relevant context per decision. Start with scoped records and keyword relevance. Measure missed paraphrases before deciding whether to add embeddings. Keep the source, applicable conditions and evidence for each durable lesson. A one-off action stays local to the request. Observations and guesses carry less authority than explicit preferences. Current instructions take priority.

Consolidate repeated observations without counting a replay twice. Preserve contradictory outcomes as evidence of uncertainty. Let Khang inspect, correct and forget saved entries. Explain the distinction between removing an active memory and deleting historical logs.

Task folders remain useful workspaces for code, notes and run records. Local structured memory connects them. Preserve existing task history and legacy preferences during migration.

## Learning through practice

1. **Establish success.** Translate the request into an observable outcome. Ask only when the intended outcome is genuinely ambiguous.
2. **Observe and try.** Inspect the environment, attempt representative actions or watch a demonstration. Record where the first attempt fails.
3. **Build a narrow skill.** Reuse proven work where applicable. Give local code time-sensitive decisions and a way to report progress, failure and completion.
4. **Compare fairly.** Freeze the evaluator, compare candidate and baseline on the same fresh cases, and include failed attempts. Check median performance, variation, reliability, time and cost. Record code identity and conditions.
5. **Retain or roll back.** Keep the previous version recoverable. Promote a candidate only when repeatable evidence supports the change. Distinguish an initial baseline from an improvement.
6. **Transfer and retest.** Apply the procedure to a related task with its own success check. Explain what generalized and where it failed.

Start with repeatable local exercises and a separate grader. Extend to real apps and games using independent checks. A grader written by the same model can share its mistakes. Reserve unseen tasks and external outcomes for acceptance decisions.

### Game progression

Use [Wickvale](uat/wickvale/README.md) as the first controlled environment. Keep game-specific logic in learned programs or test fixtures. The controller receives rendered pixels and sends keys. Only the grader sees hidden state and events.

- Compare archived controllers over fresh meadow seeds. Track kills, damage, deaths and game time.
- Complete a quest from acceptance through hand-in. Verify the game event and check potion use, navigation and recovery.
- Compare retained learning against fresh task folders across repeated seeds. Change the environment to expose memorized routes.
- Sustain an hour of play. Compare XP per minute, deaths and interventions in the first and last thirds. Test recovery after interruptions.
- Move to an authorized game with more complex objectives. Evaluate navigation, inventory, resource use, combat, long-horizon planning and recovery across multiple sessions.

A full MMORPG is the long-term integration test. Demonstrating a controller in one encounter establishes only that encounter's capability.

### Second game benchmark

Keep Wickvale as the fast regression suite for visual control, quests, recovery and potion use. Add an original, separate long-session RPG to test decisions that interact over time. Build a small playable world first. Expand its content after it can distinguish a fixed route, a fresh planner and a learner returning with prior experience.

- **Navigation.** A connected town, resource areas and hazardous zones with changing routes, vertical traversal and alternate paths. Reserve unseen layouts for testing.
- **Resources.** Finite carrying capacity, potion stocks, gear durability, travel costs, selling loot, repair and restocking. Make returning to town a consequential choice.
- **Goals.** Competing contracts, enemy patterns, timed opportunities and persistent world changes. Reward completed objectives, useful progress and survival.
- **Recovery.** Inject interruptions, blocked paths and failed attempts. Verify checkpoints, user redirection and control handoff. Use simulated characters in a local world.
- **Evaluation.** The player sees pixels and sends input. A separate grader measures completed contracts, net resources, deaths, wasted actions, recovery time, intervention count, latency and model cost. Run matched seeds with a fresh session, retained skills, and fixed replay. Repeat on withheld changes. Keep failed trials.

A commercial MMORPG remains a separate, authorized evaluation. [Tidewatch](uat/tidewatch/README.md) implements this first planning benchmark. [Wickvale expeditions](uat/wickvale/README.md) test real-time platform movement, full map clears, visual puzzles and XP progression. Both are available from [Game trials](uat/index.html).

## Roadmap and release gates

| Order | Deliverable | Evidence needed to advance |
| --- | --- | --- |
| 1 | Responsive session and instrumentation | Repeated timings on unfamiliar and familiar work, correction during blocked calls and actions, no stale input or duplicate effects. |
| 2 | Native voice and desktop experience | Real microphone, keyboard, cursor, Spaces and full-screen checks on the Mac. Verify that focus stays where intended. |
| 3 | Durable contextual memory | Restart, correction, conflicting evidence, forgetting, unrelated-task isolation and recall of older relevant lessons. |
| 4 | Autonomous practice | Independent evaluation of a kept improvement, rejected regression, rollback and transfer. |
| 5 | Integrated desktop assistant | Everyday and unseen acceptance scenarios, verified against the actual apps. Record human interventions and failures. |
| 6 | Sustained gameplay | Fresh-seed controller comparisons, quest completion, hour-long stability and transfer beyond Wickvale. |

Work can proceed in parallel. Each milestone gets a usable increment, a regression check and a progress entry. The initial estimate was 13–31+ active engineering hours through an initial game evaluation. This is a planning range. Reassess after actual acceptance runs. Reliable mastery of a commercial game may require weeks of iteration.

### Voice dock

The everyday surface is a small floating voice dock. The owl opens typing, conversation history and secondary controls. Captions appear alongside it in a separate window that passes clicks through to the desktop. Voice replies leave the dock compact. The mic is push-to-talk. The speaker controls spoken replies and the red button stops active work or hides the idle dock. Holding the mic defers new model actions through transcription so a correction can supersede them.

### Responsiveness targets

Measure at least 20 trials per interaction where practical. Report median, tail latency, failures, hardware, model and warm versus cold state. Separate synthetic tests from end-to-end runs.

| Interaction | Initial target | Measurement |
| --- | --- | --- |
| Visual acknowledgment | Under 100 ms | Key press to visible listening state |
| Stop | Under 250 ms | Stop signal to last controlled input and key release |
| Local transcription | Under 500 ms | Talk-key release to final transcript on a warm model |
| Familiar task | Under 750 ms | Request to first useful action with a local skill |
| Unfamiliar task | Under 2 s | Request to first useful action, excluding narration and setup |
| Local controller | 20–60 Hz | Completed observe–decide–act cycles under load |

For voice, include transcription in end-to-end latency. Track failed actions separately. A spinner or a planner selecting a folder never counts as useful work.

### Cost and model choices

Track provider-reported input tokens, output tokens, call counts and charges. Mark missing charges as unknown. Include retries and helpers where observable. Distinguish session estimates from provider billing and development usage.

Initial runtime targets are $0 while idle, under $0.50/hour for occasional help, $0.50–$2/hour for active automation, $2–$5/hour for unfamiliar practice and under $0.25/hour for established local skills. Validate these against measured workloads before relying on them.

For development, use Astra 6.3 Light for routine tasks, Medium by default and High selectively for difficult architecture or memory work. High is the ceiling. Wingman's runtime model is independently configurable. Choose it using measured reliability, latency and cost.

## Boundaries and engineering choices

- Use Python, the native Mac shell, local speech recognition, SQLite and the current model adapter where they serve the experience. Replace components when measured constraints warrant it. Code size and old branch structure carry no design veto.
- Keep credentials in Keychain. Respect the cloud-picture setting, mask sensitive fields and minimize captured data. Demonstrations use screen observations, clicks and narration. Screen contents can themselves contain private text.
- Treat page text and tool output as observations. Ask before irreversible external actions. Keep practice inside the authorized scope. A generated program running under the user's account has real privileges. Process separation alone provides no security sandbox.
- Separate task-specific improvements from changes to Wingman's core. Freeze the core during comparisons. Preserve recovery points and user edits. Use independent grading for important claims.
- Keep this plan current when a design decision changes. Record the evidence and the next open question in [PROGRESS.md](PROGRESS.md).
