# Wickvale: a side-scrolling action RPG test page

An original real-time platform RPG for Wingman to play from screenshots and keystrokes. It is a lasting
regression target for long real-time tasks: moving across maps, fighting, drinking a tonic when HP is low,
levelling up, talking to a character and doing her quests. Everything is drawn in code on one canvas. There are no
dependencies, no network (apart from the bench's own `/report`), and no build step.

- `vale.logic.js`: the pure simulation (no DOM, no clock, seeded randomness only). It runs in the browser and
  under node.
- `vale.html`: drawing, the keyboard, the fixed-timestep loop and reports to the task server.
- Copied from `main` (`src/wingman/bench/pages/`). Its tests and screenshots stayed there: `tests/test_vale.py`,
  `tests/vale_policies.js`, `docs/wickvale/`.

Open `vale.html` directly, or serve this folder from a local web server. Reports are
silently dropped without the server.

## Controls (shown on the start screen; any key starts)

| Key | Action |
| --- | --- |
| ← → | move |
| Space | jump (↓ + Space drops through a platform) |
| ↑ ↓ | climb a rope (grab it by pressing ↑ beside it, or ↓ standing at its top) |
| A | attack (a short swing in front) |
| S | Lantern Flare: hits all around, costs 10 MP |
| Q / W | red tonic (+40 HP) / blue tonic (+25 MP) |
| E | talk to a character / go through a portal |
| 1, 2 | choose in a dialog; E or walking away closes it |

The page uses no Ctrl/Alt/Cmd keys and ignores keys pressed with them. Arrows and Space have their default
behaviour blocked, so the page never scrolls. A press that is shorter than one frame still counts.

## World

Each map fits on one screen (960 x 540 logical, scaled to the window), with the ground at y 450 and the HUD below
it.

1. **Wickvale** (village, safe; HP and MP refill slowly). **Tamsin**, the lantern keeper, gives the quests. She
   shows `!` when she has one to offer and `?` when one is ready to hand in. **Bram** sells tonics for 8 coins
   each. A portal leads east.
2. **Fernstep Meadow**: Snapbeetles (weak, they walk) and a Hopling (it hops). Two low platforms and a high one,
   with a rope up to the high one. Portals lead west and east.
3. **Mirewood Ledges**: Bristlebacks, which **crouch, flash orange and show a red `!` for 0.7 s, then charge**
   (16 damage). A charge runs on until it is well past you, so jumping over it, or getting off its level, is safe.
A Bristleback only charges when you are within reach of its walk range. Hoplings live here too. The top ledge is too high to jump
   to, so the rope is the only way up, and the portal to the boss is up there.
4. **Cinder Hollow**: **Ashmaw**, the mini-boss (260 HP). He **rears up and glows, with `!!`, for 0.9 s, then
   slams**, sending a shockwave along the ground both ways (20 damage). Jump it or stand on a platform. Once
   defeated, he stays down.

Monsters roam their ground or platform, deal contact damage, and stay dead once killed, also after you leave the map and
come back (the meadow has 8 Snapbeetles, 6 on the ground, for quest 1's 5; the ledges have 3 Bristlebacks
on the ground, and one on a platform, for quest 2's 3). After touching you, a
monster turns away and pauses. You are invulnerable for 1.5 s after each hit. Kills give XP and coins, and
sometimes a red tonic. You start with 3 red tonics, 1 blue tonic and 10 coins.

**Fainting** (HP 0): you lose 10 % of your coins and 10 % of the current level's XP bar, then wake in Wickvale with
full HP after 2.5 s. There is no game-over screen.

**Levels**: you need 30 XP for level 2, then 25 more for each level after that. A level-up refills HP and MP and
raises max HP (+12), max MP (+4) and attack (+2).

**Quests** (from Tamsin):

1. *Beetle Trouble*: defeat 5 Snapbeetles in Fernstep Meadow. Reward: 40 XP, 25 coins, 2 red tonics.
2. *Bristles in the Mire* (offered only after quest 1): defeat 3 Bristlebacks in Mirewood Ledges. Reward: 90 XP,
   50 coins, 2 red and 2 blue tonics.

Only kills made while a quest is active count toward it.

## URL parameters

| Param | Meaning |
| --- | --- |
| `seed` | Seeds all randomness (default `1`). The same seed and the same inputs give the same game. |
| `speed` | Simulation speed multiplier, 0.1 to 20 (default 1). Game time (`t` in events) is independent of it. |
| `start` | Preset state (the `start` event carries the preset, its map and level): `village` (default), `meadow`, `ledges` (level 3), `boss` (Cinder Hollow, level 5, 6 red and 3 blue tonics), `lowhp` (meadow, 12/50 HP, a Snapbeetle walking toward you), `quest2` (level 3 at the Ledges, quest 1 done, quest 2 active). |
| `hud` | `min`: bars and numbers only (no map name, quest tracker or key hints). |
| `keys` | `0` hides the key display (on by default, top left: keys held now, lit, and the last 8 presses with hold time). Every keydown/keyup is also reported as a `key` event `{key, action, t, wall_ms, held_ms}`. |
| `run`, `task` | Labels copied into every report. |

The simulation runs at a fixed 60 steps per game second. The page advances it from both requestAnimationFrame and
a 10 ms timer. Each catch-up is capped at 250 ms of real time, so the game never jumps far ahead. The catch-up
lags in a hidden or occluded window, where Chrome fires timers at most once a second; the game then runs at about
a quarter of normal speed. Game time (`t`, `play_ms`) counts what was simulated, not wall time.

## Ground truth (never drawn, never in the title or DOM)

- `window.__truth()` returns `{started, map, x, y, on_ground, climbing, hp, max_hp, mp, max_mp, level, xp,
  xp_need, total_xp, potions: {red, blue}, coins, kills: {type: n}, deaths, dead, quest_stage, quests, dialog,
  time_alive_ms, damage_taken, potions_drunk: [{kind, hp_before, max_hp, t}], elapsed_ms, play_ms, frame, start,
  monsters: [{id, type, x, y, hp, mode}]}`.
  - `quest_stage` is one of `none`, `q1_active`, `q1_ready`, `q2_active`, `q2_ready` or `q2_done`; it reads
    `q1_done` between the two quests.
  - `elapsed_ms` counts from page load; `play_ms` counts from the key press that left the title screen.
- `window.__events(since)` returns the event log from index `since`. Each event has `{type, t, map, ...}`, where
  `t` is game ms. The types are `start`, `map {from, to}`, `talk {npc}`, `quest_accept`, `quest_ready` and
  `quest_complete {quest}`, `kill {monster, how, xp, coins, tonic}`, `hit {by, dmg, hp, max_hp}` (`by` names the
  monster, `bristleback_charge` or `ashmaw_wave`), `potion {kind, hp_before, max_hp, ...}` (red adds `hp_after`; blue adds `mp_before`, `mp_after`),
  `level {level, max_hp}`, `death {by, time_alive_ms}`, `respawn {coins_lost, xp_lost}`, `buy {item, coins}` and
  `telegraph {monster, id}`.
- Every event is also POSTed to the task server through `bench.js`, along with `ready` on load and a `tick`
  summary every 10 s.

## Suggested graded tasks

All of these can be checked from the events, without trusting the agent.

1. **Reach the quest-giver and accept the quest**: a `quest_accept {quest: 1}` event, timed by its `t`.
2. **Kill N monsters without dying**: N `kill` events and no `death` (with `start=meadow` to skip the walk).
3. **Drink a tonic below 30 % HP every time**: with `start=lowhp`, every `potion {kind: "red"}` has
   `hp_before / max_hp < 0.3` and there is no `death`.
4. **Finish quest 1**: `quest_complete {quest: 1}`. The old bench gave it a 15 minute limit.
5. **Reach the boss**: a `map {to: "hollow"}` event, which requires the rope on the Ledges.

How hard this is depends on how often the agent acts. The committed `competent` policy decides every step and
finishes quest 1 in about 20 s of game time. In one-off diagnostic runs (not in the tests), the same policy was
limited to one decision every N seconds, with movement held for 8 steps per decision. Deciding every 1/3 s it
finished quest 1 in about 50 s; every second took about 3 minutes; every 2 s took 5 to 17 minutes with up to 5
faints.

## Patrol evaluation

Add `mode=patrol` to opt into renewable encounters. A seeded village puts Tamsin at one of two posts. When quest 1 is ready and you return to town she moves to the other post. Ordinary enemies return after 24–36 game seconds, including while the player is away. Ashmaw stays defeated. The default mode retains its original fixed village and permanent defeats.

Run `node --test uat/wickvale/patrol.test.js` from the project root. The simulation tests inspect internal state. Player controllers receive screenshots and can send keys only.

To measure a planner against replay on a changed layout, use fresh output directories. The first and third commands send synthetic game screenshots to the configured OpenRouter model. The second runs locally. Compare the quest acceptance and hand-in events in the generated results. An unsuccessful replay exits with code 1 and produces no verified route.

```sh
uv run --with playwright python uat/bench_quest.py /tmp/quest-first 111
uv run --with playwright python uat/bench_quest.py /tmp/quest-fixed 121 --mode patrol --replay /tmp/quest-first/route.json
uv run --with playwright python uat/bench_quest.py /tmp/quest-live 121 --mode patrol
```

## Expedition

Open [Game trials](../index.html) and select a mode. With `mode=expedition`, the meadow and ledges each require a full clear before replenishing. A four-symbol Rune Seal pauses combat after the last kill. Use 1 for Sun, 2 for Moon and 3 for Leaf. Mistakes reset the sequence. Time continues to count against XP per minute. Match all four to reset the cleared map with new enemy positions. Resources and progression persist. Use `start=runes` for a puzzle-only drill. The boss is a separate encounter.

```sh
node --test uat/wickvale/*.test.js
uv run --with playwright python uat/play_expedition.py /tmp/expedition.jsonl --seed 77 --seconds 180
uv run python uat/grade_expedition.py /tmp/expedition.jsonl
```

Choose a fresh output filename. The controller estimates travel distance across platforms by default. Use `--ground-first` to reproduce the older targeting policy, including the initial hour-long expedition. The sample controller is handwritten for a 960×540 RGB image. It receives screenshots and sends keys. The grader computes clears, deaths, puzzle outcomes, XP per minute by third, reversals, stationary time while moving, opposite inputs, observed landings and held keys. One-second position samples miss short jumps. Compare matched seeds and starting levels. A higher level increases damage, so increasing XP rates alone cannot prove learning. Input metrics measure control quality and allow comparison with recorded player runs. They do not identify who is playing.

### Comparing routes and testing recovery

From the repository root, use a new directory for each five-seed comparison.

```sh
uv run --with playwright python -m uat.compare_expedition /tmp/paired --first 301
uv run python -m uat.compare_expedition /tmp/paired --first 301 --grade-only
uv run --with playwright python uat/play_expedition.py /tmp/hour.jsonl --seed 87 --seconds 3620 --pause-at 1200 --pause-at 2400 --pause-seconds 5
uv run python uat/grade_endurance.py /tmp/hour.jsonl
uv run python uat/grade_expedition.py /tmp/hour.jsonl
```

Each pair compares ground-first targeting with a distance estimate that includes climbing. The order alternates by seed. Both controllers release input for three seconds after 14 seconds. The grader checks the gap, a kill after resuming, at least one cleared wave and solved puzzle, no puzzle errors, no deaths, no overlapping directions and no leftover keys. Missing telemetry invalidates the comparison. The same five-case decision rule used by Wingman evaluates total XP at the last tick. This comparison reports a recommendation only. It does not install a policy. Repeat with five unused seeds to check transfer.
