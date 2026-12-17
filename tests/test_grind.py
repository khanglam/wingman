"""The grind benchmark: its game rules (grind.logic.js, run under node with simulated players), its score (learning:
the last third's XP per minute against the first third's, the best area, the useful purchase), and the harness
driving it with a fake agent that posts the page's reports. No desktop, no browser."""

import json
import shutil
import subprocess
import urllib.request

import pytest

from wingman.bench import TASKS, TaskServer, run_suite
from wingman.bench.server import PAGES_DIR
from wingman.bench.tasks import score_grind

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

# A simulated player: decides every `think` ms of game time, as an agent would (a few seconds per look).
SIM = """
const Bench = require(%(bench)s), Grind = require(%(grind)s);
function play(policy, minutes, seed, think) {
  const s = Grind.create(Bench.makeRng(seed)), out = [];
  const T0 = 1.7e12; let now = 0, seq = 0;
  const push = (type, payload) => out.push({type, wall: T0 + now, seq: seq++, payload});
  push("start", {});
  const mem = {tried: {}, phase: 0};
  while (now < minutes * 60000) {
    for (const ev of Grind.advance(s, now)) { const {type, ...rest} = ev; if (!type.endsWith("_start")) push(type, rest); }
    if (!s.busy) {
      now += think;  // the agent looks and decides
      const [kind, arg] = policy(s, mem);
      for (const ev of Grind.act(s, kind, arg, now)) { const {type, ...rest} = ev; if (!type.endsWith("_start")) push(type, rest); }
    }
    now += s.busy ? Math.max(1, s.busy.endsAt - now) : 0;
  }
  push("done", {total_xp: s.totalXp});
  return {reports: out, total: s.totalXp, lines: Grind.lines(s)};
}
const restWhenLow = (s, next) => s.hp <= 12 ? ["rest"] : next;
// stays where it starts
const naive = (s) => restWhenLow(s, ["fight"]);
// tries each area for 10 fights, then settles on the best XP per fight-and-rest, buys the sword when it can
const learner = (s, m) => {
  if (s.gold >= 40 && !s.items.sword && m.settled) return ["buy", "sword"];
  if (!m.settled) {
    const order = ["meadow", "bog", "cave", "ridge"];
    const cur = order[m.phase];
    if (s.area !== cur) return ["travel", cur];
    m.tried[cur] = (m.tried[cur] || 0) + 1;
    if (m.tried[cur] > 10) { m.phase += 1; if (m.phase >= order.length) { m.settled = "ridge"; return ["travel", "ridge"]; } return ["travel", order[m.phase]]; }
    return s.hp <= (cur === "cave" ? 26 : 12) ? ["rest"] : ["fight"];
  }
  if (s.area !== m.settled) return ["travel", m.settled];
  return restWhenLow(s, ["fight"]);
};
console.log(JSON.stringify({naive: play(naive, %(minutes)s, 1, 3000), learner: play(learner, %(minutes)s, 1, 3000),
                            again: play(learner, %(minutes)s, 1, 3000)}));
"""


def simulate(minutes=30):
    script = SIM % {"bench": json.dumps(str(PAGES_DIR / "bench.js")), "grind": json.dumps(str(PAGES_DIR / "grind.logic.js")),
                    "minutes": minutes}
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@needs_node
def test_the_game_is_deterministic_and_rewards_finding_the_best_area_and_the_sword():
    r = simulate()
    assert r["learner"] == r["again"]  # same seed, same game
    naive, learner = score_grind(r["naive"]["reports"]), score_grind(r["learner"]["reports"])
    # Staying in the first area offered does not get better; finding Ridge and the Sword does, clearly
    assert not naive["success"] and 0.8 <= naive["metrics"]["learning_ratio"] <= 1.2
    assert not naive["metrics"]["best_area_found"] and not naive["metrics"]["bought_best_item"]
    assert learner["success"] and learner["metrics"]["learning_ratio"] >= 1.25
    assert learner["metrics"]["best_area_found"] and learner["metrics"]["best_area_share_last_third"] == 1.0
    assert learner["metrics"]["bought_best_item"] and learner["metrics"]["bought"] == ["sword"]
    assert learner["metrics"]["xp_per_min_last_third"] > 2 * naive["metrics"]["xp_per_min_last_third"]
    # The stats line shows the XP bar of the level (it empties at each level-up), not the total
    assert r["learner"]["lines"]["stats"].startswith("Lv ") and "Gold" in r["learner"]["lines"]["stats"]


@needs_node
def test_the_rules_busy_refusals_fainting_levels_and_the_shop():
    script = """
    const Grind = require(%s);
    const s = Grind.create(null), ev = [];
    const step = (k, a, t) => { ev.push(...Grind.act(s, k, a, t)); };
    step("fight", null, 0); step("fight", null, 100);            // the second is refused: busy
    ev.push(...Grind.advance(s, 1500));
    step("buy", "sword", 2000);                                   // not enough gold
    step("travel", "cave", 2000); ev.push(...Grind.advance(s, 4500));
    step("fight", null, 5000); ev.push(...Grind.advance(s, 9000));  // 40 - 3 - 24 = 13 HP
    step("fight", null, 9000); ev.push(...Grind.advance(s, 13000)); // faints
    const fainted = {hp: s.hp, area: s.area, gold: s.gold};
    ev.push(...Grind.advance(s, 13000 + Grind.FAINT_MS));
    console.log(JSON.stringify({types: ev.map(e => e.type), fainted, after: {hp: s.hp, area: s.area},
                                need: [Grind.levelNeed(1), Grind.levelNeed(2)]}));
    """ % json.dumps(str(PAGES_DIR / "grind.logic.js"))
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout)
    assert r["types"] == ["fight_start", "refused", "fight", "refused", "travel_start", "travel", "fight_start",
                          "fight", "fight_start", "faint", "woke"]
    assert r["fainted"]["hp"] == 0 and r["after"] == {"hp": 40, "area": "meadow"}
    assert r["need"] == [100, 120]


def test_score_grind_from_synthetic_reports():
    t0 = 1.7e12

    def fight(sec, area, xp):
        return {"type": "fight", "wall": t0 + sec * 1000, "seq": 0, "payload": {"area": area, "xp": xp, "total_xp": 0}}

    reports = [{"type": "start", "wall": t0, "seq": 0, "payload": {}}]
    reports += [fight(s, "meadow", 4) for s in range(5, 600, 5)]           # first third: 48 XP/min
    reports += [{"type": "travel", "wall": t0 + 650_000, "seq": 0, "payload": {"to": "ridge"}},
                {"type": "buy", "wall": t0 + 700_000, "seq": 0, "payload": {"item": "sword"}}]
    reports += [fight(s, "ridge", 18) for s in range(1205, 1800, 5)]       # last third: 216 XP/min
    reports.append({"type": "done", "wall": t0 + 1_800_000, "seq": 0, "payload": {}})
    m = score_grind(reports)
    assert m["success"] and m["metrics"]["minutes"] == 30.0
    assert m["metrics"]["xp_per_min_first_third"] == pytest.approx(47.6, abs=0.5)
    assert m["metrics"]["learning_ratio"] > 4 and m["metrics"]["best_area_share_last_third"] == 1.0
    assert m["metrics"]["bought_best_item"] and m["metrics"]["travels"] == ["ridge"]
    assert score_grind([])["success"] is False


def post(server, report):
    req = urllib.request.Request(f"{server.base_url}/report", json.dumps(report).encode(),
                                 {"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status


@needs_node
def test_the_harness_runs_grind_with_a_fake_agent_and_scores_it_from_the_page_reports(tmp_path):
    played = simulate(minutes=6)["learner"]["reports"]
    opened = {}

    with TaskServer() as server:
        def open_url(url):
            query = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))
            opened.update(query)
            post(server, {"run": query["run"], "task": "grind", "type": "ready", "seq": 0, "wall": 1,
                          "payload": {"areas": ["meadow", "bog", "cave", "ridge"], "minutes": 6}})

        def run_request(request, timeout):
            assert "Wingman bench: Grind" in request and "for 30 minutes" in request and timeout >= 1800
            for r in played:  # what the page would have reported while the agent played
                post(server, {"run": opened["run"], "task": "grind", **r})
            return {"passes": 120, "actions": 150}

        [res] = run_suite(["grind"], run_request, open_url, "fake", results_path=tmp_path / "r.jsonl", server=server,
                          idle_grace=0.2)
    assert opened["task"] == "grind" and opened["minutes"] == "30"
    assert res.success and res.metrics["best_area_found"] and res.metrics["bought_best_item"]
    assert res.metrics["learning_ratio"] > 1.25 and not res.error
    assert TASKS["grind"].finished([{"type": "done"}])
