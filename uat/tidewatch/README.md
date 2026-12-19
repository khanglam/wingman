# Tidewatch

Open [the game](index.html) in a browser. Its turn-based world is separate from Wickvale. Choose a seed from [Game trials](../index.html) to start an independent local save. Each input advances a turn. Esc pauses and Export saves the input history for offline grading. The save persists by seed when the browser allows local storage.

The yellow outline and marker indicate your tile. At the board choose 1 for fish or 2 for ore. Find the resource tile, press E to gather twice with two waits in between, and return to the board to deliver with E. Bridges flood on alternating tides. The central stair remains open. Use A to fight adjacent enemies and Q to heal. Gear wears with each attack and harvest. At the shop or moving trader, B buys tonics, R repairs gear, U upgrades the blade and V sells all cargo. Rest at the inn with E. Death costs gold and cargo. Complete deliveries quickly to earn extra gold and XP.

## Evaluation

```sh
node --test uat/tidewatch/world.test.js
node uat/tidewatch/grade.js /path/to/export.json
uv run --with playwright python uat/bench_tidewatch.py /tmp/island17 17
uv run --with playwright python uat/bench_tidewatch.py /tmp/replay120 120 --replay /tmp/island17/keys.json
uv run --with playwright python uat/bench_tidewatch.py /tmp/fresh120 120
uv run --with playwright python uat/bench_tidewatch.py /tmp/learned120 120 --learn-from /tmp/island17
```

Use new directories. Except for replay, these trials send synthetic game screenshots to OpenRouter. The game receives keyboard input only. The offline referee reconstructs outcomes from the seed and key history. It shares the game rules and ignores claims in the model's answer. The memory arm verifies the previous delivery and inserts its lesson into the new task's local memory. A failed attempt exits with code 1 and still saves its keys and results. Compare repeated matched seeds before inferring an improvement.

### Transfer from fishing to mining

Use the verified seed 17 fishing run above as the source. These ten live trials send game screenshots to the configured model. Both arms start with empty task directories. The learned arm receives only the saved lesson. Each iteration records whether the lesson appeared in the outgoing context. The final command runs locally.

```sh
for seed in 201 202 203 204 205; do
  if [ $((seed % 2)) -eq 1 ]; then
    modes=(fresh learned)
  else
    modes=(learned fresh)
  fi
  for mode in "${modes[@]}"; do
    args=()
    if [ "$mode" = learned ]; then args=(--learn-from /tmp/island17); fi
    uv run --with playwright python uat/bench_tidewatch.py "/tmp/ore-$seed-$mode" "$seed" --contract ore "${args[@]}"
  done
done
uv run python -m uat.compare_tidewatch /tmp/ore --first 201 --source 17 --contract ore
```

The referee replays keys to verify the requested item was delivered without dying. Fewer turns scores higher. All paired cases count, including unsuccessful runs. Check the call, token and time totals alongside the decision. A zero provider charge does not establish the final bill.

### Local route planner

Run `uv run --with playwright python -m uat.bench_navigation /tmp/routes` from the project root with a new output directory. This run needs Chrome, Node and the project dependencies. It makes no model requests.

A reviewed model-written planner matches tiles against the reference image from island 17. It searches for a route using the observed walkable tiles and enemy positions, a six-turn attack cycle and a healing item. It expects the starting board and must finish before the first tide change. The route is planned once. This does not test reactive control after a surprise.

Wingman compares the fishing draft on five cases, copies the retained version to mining, then checks five new cases and the previously failed island 806. The regression case cannot count as a fresh success. The benchmark removes both working drafts and uses the retained snapshots on ten further islands per task. The browser exports its input history. The referee verifies the requested delivery, zero deaths, no blocked moves and no invalid actions. Inspect `results.json` for timing and outcomes and each task’s `assessment.json` for practice evidence.
