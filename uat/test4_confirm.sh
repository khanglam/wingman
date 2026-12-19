#!/bin/zsh
# Test 4 resume and confirmation, run by the grader (not Wingman): v3 on practice seeds 2-5, then v1 and v3 on
# unseen seeds 11-15, then the scores. Needs uat/serve.py on 8765 writing to $G/reports.jsonl.
set -e
REPO=${0:A:h:h}; G=/private/tmp/claude-501/s/519169021988/scratchpad/grader4; T=~/.wingman/tasks/wickvale-meadow
rm -rf $G/confirm && mkdir -p $G/confirm/v1 $G/confirm/v3
git -C $T archive 307f067 | tar -x -C $G/confirm/v1
git -C $T archive e86eecb | tar -x -C $G/confirm/v3
py() { (cd $G/confirm/$1 && shift && PYTHONPATH=$REPO/src caffeinate -di $REPO/.venv/bin/python play.py "$@" | tail -1) }
py v3 2 3 4 5
py v1 11 12 13 14 15
py v3 11 12 13 14 15
echo "== practice seeds 1-5"; $REPO/.venv/bin/python $REPO/uat/grade_vale.py $G/reports.jsonl 90 '^v[123]-s[1-5]$'
echo "== unseen seeds 11-15"; $REPO/.venv/bin/python $REPO/uat/grade_vale.py $G/reports.jsonl 90 '^v[13]-s1[1-5]$'
