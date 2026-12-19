"""eval/golden.py's rules column: the rules that acted in a scenario's runs, counted by name from run.jsonl."""
import json

from eval import golden


def test_the_rules_column_counts_each_rule_that_acted_by_name(tmp_path):
    records = [{"event": "e:rule_fired", "name": "repeat_in_reply"}, {"event": "e:rule_fired", "name": "repeat_in_reply"},
               {"event": "reactive_drop", "reason": "old"}, {"event": "same_actions"},
               {"event": "plan_check", "fired": False}, {"event": "plan_check", "fired": True},
               {"event": "pass", "nudged": True}, {"event": "pass", "nudged": False, "continued": False},
               {"event": "e:task_end", "outcome": "done", "result": "ok"}]
    (tmp_path / "run.jsonl").write_text("\n".join(json.dumps(r) for r in records))
    row = golden.Row("calc")
    golden.read_run(tmp_path, row)
    assert row.rules == {"repeat_in_reply": 2, "reactive_drop:old": 1, "same_actions": 1, "plan_check": 1, "nudge": 1}
    assert "nudge x1, plan_check x1, reactive_drop:old x1, repeat_in_reply x2, same_actions x1" in golden.table([row])
