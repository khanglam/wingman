#!/bin/zsh
# Replay both pinned controllers without touching the desktop or the original task.
set -euo pipefail
cd "${0:A:h:h}"
results=$(mktemp -d "${TMPDIR:-/private/tmp}/wingman-meadow.XXXXXXXX")
echo "Reports in $results"
for profile in srgb p3; do
  flags=()
  if [[ "$profile" == p3 ]]; then
    flags=(--p3)
  fi
  for seed in 11 12 13 14 15; do
    for version in v1 v3; do
      uv run --with playwright python uat/replay_meadow.py "$version" "$seed" "$results/$profile.jsonl" "${flags[@]}"
    done
  done
  echo "$profile"
  uv run python uat/grade_vale.py "$results/$profile.jsonl" 90
done
