"""The Wickvale benchmark game: its rules (vale.logic.js, run under node with scripted inputs; the players are in
tests/vale_policies.js), its score from the page's reports, the harness driving it with a fake agent, and the
page keeping its ground truth off the screen. No desktop, no browser."""

import json
import os
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path

import pytest

from wingman.bench import TASKS, TaskServer, run_suite
from wingman.bench.server import PAGES_DIR
from wingman.bench.tasks import score_vale

NODE = shutil.which("node") or ("/opt/homebrew/bin/node" if os.path.exists("/opt/homebrew/bin/node") else None)
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
POLICIES = Path(__file__).parent / "vale_policies.js"
PRELUDE = f"const P = require({json.dumps(str(POLICIES))}), V = P.V, Bench = P.Bench;\n" + """
const make = (start, seed) => V.create(Bench.makeRng(seed || "1"), { start });
const run = (s, n, input) => { const ev = []; for (let i = 0; i < n; i++) ev.push(...V.step(s, input || {})); return ev; };
const press = (s, k, extra) => [...V.step(s, Object.assign({ [k]: true }, extra || {})), ...V.step(s, extra || {})];
const begin = (start, seed) => { const s = make(start, seed); press(s, "interact"); return s; };
const out = (x) => console.log(JSON.stringify(x));
"""


def js(body: str) -> dict:
    out = subprocess.run([NODE, "-e", PRELUDE + body], capture_output=True, text=True, timeout=120,
                         env={**os.environ, "VALE_PAGES": str(PAGES_DIR)})
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


SEC = 60  # steps per second of game time


@needs_node
def test_same_seed_same_game_and_another_seed_another_game():
    r = js("""
    const a = P.play(P.competent({upTo: 2}), {seed: "7", frames: 60 * 120});
    const b = P.play(P.competent({upTo: 2}), {seed: "7", frames: 60 * 120});
    const c = P.play(P.competent({upTo: 2}), {seed: "8", frames: 60 * 120});
    const m1 = P.play(P.random("x"), {seed: "3", start: "meadow", frames: 60 * 90});
    const m2 = P.play(P.random("x"), {seed: "3", start: "meadow", frames: 60 * 90});
    out({same: JSON.stringify(a) === JSON.stringify(b), other: JSON.stringify(a.log) !== JSON.stringify(c.log),
         mash: JSON.stringify(m1) === JSON.stringify(m2), events: a.log.length, mashEvents: m1.log.length});
    """)
    assert r["same"] and r["other"] and r["mash"]
    assert r["events"] > 20 and r["mashEvents"] > 3


@needs_node
def test_title_screen_waits_for_a_key_and_the_world_stands_still_until_then():
    r = js("""
    const s = make("lowhp");
    run(s, 600);
    const before = V.truth(s);
    press(s, "k3");
    out({before, after: V.truth(s), log: s.log.map(e => e.type)});
    """)
    assert not r["before"]["started"] and r["before"]["play_ms"] == 0 and r["before"]["hp"] == 12
    assert r["after"]["started"] and r["log"] == ["start"]


@needs_node
def test_walking_jumping_platforms_and_dropping_through():
    r = js("""
    const s = begin("village");
    const x0 = s.p.x; run(s, 60, {right: true}); const walked = s.p.x - x0;
    run(s, 30, {left: true}); const back = s.p.x;
    V.step(s, {jump: true}); let apex = s.p.y; for (let i = 0; i < 80; i++) { V.step(s, {}); apex = Math.min(apex, s.p.y); }
    const landed = {y: s.p.y, ground: s.p.onGround};
    // the village step platform spans x 620-780 at y 350
    run(s, 200, {right: true}); while (s.p.x > 700) V.step(s, {left: true});
    V.step(s, {jump: true}); run(s, 60);
    const onPlat = {y: s.p.y, plat: !!s.p.plat};
    V.step(s, {down: true, jump: true}); run(s, 60);
    out({walked, back, apexHeight: 450 - apex, landed, onPlat, dropped: s.p.y, edge: (run(s, 400, {right: true}), s.p.x)});
    """)
    assert r["walked"] == pytest.approx(180, abs=1)  # 180 px/s
    assert r["back"] == pytest.approx(140 + 180 - 90, abs=1)
    assert 100 <= r["apexHeight"] <= 112 and r["landed"] == {"y": 450, "ground": True}
    assert r["onPlat"] == {"y": 350, "plat": True} and r["dropped"] == 450
    assert r["edge"] == 960 - 12  # the screen edge holds the player


@needs_node
def test_ropes_climb_up_onto_the_ledge_and_back_down():
    r = js("""
    const s = begin("meadow"); s.p.invuln = 1e9;
    while (Math.abs(s.p.x - 470) > 3) V.step(s, s.p.x < 470 ? {right: true} : {left: true});
    V.step(s, {up: true}); const grabbed = !!s.p.climbing && s.p.x === 470;
    run(s, 120, {up: true});
    const top = {y: s.p.y, climbing: !!s.p.climbing, plat: s.p.plat && s.p.plat.y};
    run(s, 3, {down: true}); const back = !!s.p.climbing;
    run(s, 200, {down: true});
    out({grabbed, top, back, bottom: {y: s.p.y, climbing: !!s.p.climbing, ground: s.p.onGround}});
    """)
    assert r["grabbed"] and r["top"] == {"y": 270, "climbing": False, "plat": 270}
    assert r["back"] and r["bottom"] == {"y": 450, "climbing": False, "ground": True}


@needs_node
def test_portals_join_all_four_maps_both_ways_and_the_boss_ledge_needs_the_rope():
    r = js("""
    const s = begin("village"); s.p.invuln = 1e9;
    const go = (x) => { let n = 0; while (Math.abs(s.p.x - x) > 3 && n++ < 2000) V.step(s, s.p.x < x ? {right: true} : {left: true}); };
    const maps = [s.map];
    const enter = () => { press(s, "interact"); maps.push(s.map); s.p.invuln = 1e9; };
    go(905); enter();                 // -> meadow
    go(920); enter();                 // -> ledges
    go(905); press(s, "interact"); const groundOnly = s.map;   // the boss portal is on the top ledge, not the ground
    go(840); run(s, 400, {up: true}); go(905); enter();      // rope up, -> hollow
    go(50); enter();                  // -> ledges (top)
    const arrivedTop = s.p.y;
    run(s, 400, {left: true}); run(s, 120);    // walk off the ledges down to the ground
    go(40); enter();                  // -> meadow
    go(40); enter();                  // -> village
    out({maps, groundOnly, arrivedTop, events: s.log.filter(e => e.type === "map").map(e => e.from + ">" + e.to)});
    """)
    assert r["maps"] == ["village", "meadow", "ledges", "hollow", "ledges", "meadow", "village"]
    assert r["groundOnly"] == "ledges" and r["arrivedTop"] == 150
    assert r["events"] == ["village>meadow", "meadow>ledges", "ledges>hollow", "hollow>ledges", "ledges>meadow",
                           "meadow>village"]


@needs_node
def test_attacks_kill_monsters_for_xp_and_coins_and_monsters_respawn():
    r = js("""
    const s = begin("meadow"); s.p.invuln = 1e9;
    s.monsters = [s.monsters.find(m => m.type === "snapbeetle" && m.y === V.GROUND)];
    const m = s.monsters[0]; m.x = s.p.x + 30; m.lo = m.hi = m.x; const hp0 = m.hp;
    s.p.facing = 1;
    press(s, "attack"); run(s, 10); const hit = hp0 - m.hp;
    let presses = 1; while (s.monsters.length && presses < 20) { run(s, 30); press(s, "attack"); run(s, 10); presses++; }
    const t = V.truth(s), kill = s.log.find(e => e.type === "kill");
    run(s, 8 * 60);
    out({hit, killed: s.log.some(e => e.type === "kill"), kill, t, respawned: s.monsters.length});
    """)
    assert 5 <= r["hit"] <= 9  # 7 x 0.85..1.15 at level 1
    assert r["killed"] and r["kill"]["monster"] == "snapbeetle" and r["kill"]["xp"] == 7
    assert r["t"]["kills"] == {"snapbeetle": 1} and r["t"]["xp"] == 7 and r["t"]["coins"] == 10 + r["kill"]["coins"]
    assert r["respawned"] == 1  # 8 s later, at its spawn point


@needs_node
def test_contact_damage_invulnerability_death_and_waking_in_the_village_with_a_penalty():
    r = js("""
    const s = begin("lowhp"); s.coins = 50; s.xp = 20;
    const hits = []; let died = null;
    // walk into the nearest monster on the ground until it is over (a monster that touched you turns away)
    const toward = () => { const m = s.monsters.filter(m => m.y === V.GROUND).sort((a, b) => Math.abs(a.x - s.p.x) - Math.abs(b.x - s.p.x))[0];
                           return m.x > s.p.x ? {right: true} : {left: true}; };
    for (let i = 0; i < 60 * 60 && !died; i++) for (const e of V.step(s, toward())) { if (e.type === "hit") hits.push(e); if (e.type === "death") died = e; }
    const dead = V.truth(s);
    run(s, 200);
    out({hits, died, dead, after: V.truth(s), respawn: s.log.find(e => e.type === "respawn")});
    """)
    hits = r["hits"]
    assert [h["dmg"] for h in hits] == [4, 4, 4] and [h["hp"] for h in hits] == [8, 4, 0]
    gaps = [b["t"] - a["t"] for a, b in zip(hits, hits[1:])]
    assert all(g >= 1500 for g in gaps)  # 1.5 s of invulnerability after each hit
    assert r["died"]["by"] == "snapbeetle" and r["dead"]["dead"] and r["dead"]["deaths"] == 1
    a = r["after"]
    assert a["map"] == "village" and a["hp"] == a["max_hp"] and not a["dead"]
    assert a["coins"] == 45 and a["xp"] == 17 and r["respawn"] == {**r["respawn"], "coins_lost": 5, "xp_lost": 3}
    assert a["damage_taken"] == 12 and a["time_alive_ms"] < 4000


@needs_node
def test_red_tonic_heals_decrements_and_records_the_hp_it_was_drunk_at():
    r = js("""
    const s = begin("lowhp"); s.monsters = []; s.respawns = [];
    const ev = press(s, "red"); const after1 = V.truth(s);
    run(s, 40); press(s, "red"); const after2 = V.truth(s);
    run(s, 40); press(s, "red"); const full = V.truth(s);          // HP full: refused, nothing used
    s.mp = 5; run(s, 40); press(s, "blue"); const mana = V.truth(s);
    out({ev, after1, after2, full, mana});
    """)
    p1 = [e for e in r["ev"] if e["type"] == "potion"][0]
    assert p1["hp_before"] == 12 and p1["hp_after"] == 50 and p1["kind"] == "red"  # +40, capped at 50
    assert r["after1"]["potions"]["red"] == 2 and r["after1"]["hp"] == 50
    assert r["after1"]["potions_drunk"][0] == {**r["after1"]["potions_drunk"][0], "hp_before": 12, "max_hp": 50}
    assert r["after2"]["potions"]["red"] == 2 and len(r["full"]["potions_drunk"]) == 1
    assert r["mana"]["mp"] == 20 and r["mana"]["potions"]["blue"] == 0  # 5 + 25 = 30, capped at max 20


@needs_node
def test_xp_fills_the_bar_and_a_level_up_raises_and_refills_hp():
    r = js("""
    const s = begin("meadow"); s.p.invuln = 1e9;
    const kill = () => { const m = s.monsters.find(m => m.type === "snapbeetle"); m.y = V.GROUND; m.x = s.p.x + 30; m.lo = m.hi = m.x; s.p.facing = 1;
                         let n = 0; while (s.monsters.includes(m) && n++ < 30) { press(s, "attack"); run(s, 26); } };
    s.hp = 20;
    for (let i = 0; i < 4; i++) kill();
    const before = V.truth(s);
    kill();
    out({before, after: V.truth(s), level: s.log.filter(e => e.type === "level")});
    """)
    b, a = r["before"], r["after"]
    assert b["level"] == 1 and b["xp"] == 28 and b["xp_need"] == 30 and b["hp"] == 20
    assert a["level"] == 2 and a["xp"] == 5 and a["xp_need"] == 55 and a["total_xp"] == 35
    assert a["max_hp"] == 62 and a["hp"] == 62 and r["level"] == [{**r["level"][0], "level": 2, "max_hp": 62}]


@needs_node
def test_a_bristleback_telegraphs_its_charge_and_jumping_over_it_avoids_the_hit():
    r = js("""
    function trial(dodge) {
      const s = begin("ledges"); s.p.x = 600;   // open ground: no platform within a jump above
      s.monsters = [s.monsters.find(m => m.type === "bristleback" && m.y === V.GROUND)];
      const m = s.monsters[0]; m.x = 780; m.cool = 0; m.lo = 160; m.hi = 780;
      const seen = []; let jumped = false;
      for (let i = 0; i < 150; i++) {
        const input = {};
        if (dodge && m.mode === "charge" && Math.abs(m.x - s.p.x) < 90 && !jumped) { input.jump = true; jumped = true; }
        for (const e of V.step(s, input)) seen.push(e.type === "hit" ? "hit:" + e.by : e.type);
      }
      seen.push("y:" + s.p.y, "past:" + (m.x < s.p.x - 60));
      return seen;
    }
    out({stand: trial(false), dodge: trial(true)});
    """)
    assert r["stand"][0] == "telegraph" and "hit:bristleback_charge" in r["stand"]
    assert r["dodge"][-2:] == ["y:450", "past:true"]  # landed on the ground, the charge ran on past
    assert r["dodge"][0] == "telegraph" and not any(e.startswith("hit") for e in r["dodge"])


@needs_node
def test_ashmaw_winds_up_then_sends_shockwaves_that_a_jump_clears():
    r = js("""
    function trial(dodge) {
      const s = begin("boss"); s.p.x = 450;   // open ground between the two platforms
      const boss = s.monsters[0]; boss.timer = 1; boss.x = 600;
      const seen = []; let jumpedAt = null;
      for (let i = 0; i < 200; i++) {
        const w = s.waves.find(w => w.dir < 0);
        const input = dodge && w && w.x - s.p.x < 70 && s.p.onGround && jumpedAt === null ? (jumpedAt = i, {jump: true}) : {};
        for (const e of V.step(s, input)) seen.push(e.type === "hit" ? "hit:" + e.by : e.type);
      }
      return seen;
    }
    out({stand: trial(false), dodge: trial(true)});
    """)
    assert r["stand"][0] == "telegraph" and "hit:ashmaw_wave" in r["stand"]
    assert r["dodge"][0] == "telegraph" and "hit:ashmaw_wave" not in r["dodge"]


@needs_node
def test_a_bristleback_out_of_reach_does_not_telegraph():
    r = js("""
    const s = begin("ledges"); s.p.invuln = 1e9;   // arrival at x 60, left of every walk range (lo 160)
    s.monsters = s.monsters.filter(m => m.type === "bristleback" && m.y === V.GROUND);
    for (const m of s.monsters) { m.x = 175; m.cool = 0; }
    out({telegraphs: run(s, 600).filter(e => e.type === "telegraph").length});
    """)
    assert r["telegraphs"] == 0


@needs_node
def test_a_tap_shorter_than_a_step_still_counts():
    r = js("""
    const s = make("village"); V.step(s, {taps: {any: true}}); const started = s.started;
    run(s, 2); V.step(s, {taps: {jump: true}}); const rising = s.p.vy < 0;
    run(s, 80); s.hp = 10; V.step(s, {taps: {red: true}}); const healed = s.hp;
    while (Math.abs(s.p.x - 330) > 20) V.step(s, s.p.x < 330 ? {right: true} : {left: true});
    V.step(s, {taps: {interact: true}}); const talking = s.dialog && s.dialog.npc;
    V.step(s, {taps: {k1: true}});
    out({started, rising, healed, talking, stage: V.questStage(s)});
    """)
    assert r == {"started": True, "rising": True, "healed": 50, "talking": "tamsin", "stage": "q1_active"}


@needs_node
def test_a_killed_monster_stays_down_when_you_leave_and_come_back():
    r = js("""
    const s = begin("boss"); s.p.invuln = 1e9;
    Object.assign(s.monsters[0], {hp: 1, x: s.p.x + 40, lo: 0, timer: 999}); s.p.facing = 1;
    press(s, "attack"); run(s, 10);
    const killed = s.monsters.length === 0;
    press(s, "interact"); const out1 = s.map; run(s, 5); s.p.x = 905; press(s, "interact");
    const back = {map: s.map, monsters: s.monsters.length};
    run(s, 45 * 60);
    out({killed, out1, back, later: s.monsters.length});
    """)
    assert r["killed"] and r["out1"] == "ledges" and r["back"] == {"map": "hollow", "monsters": 0}
    assert r["later"] == 1  # Ashmaw returns 45 s after his defeat, not on re-entry


@needs_node
def test_both_quests_in_order_with_rewards_and_the_second_offered_only_after_the_first():
    r = js("""
    const s = begin("village");
    const stages = []; const note = () => { const q = V.questStage(s); if (stages[stages.length - 1] !== q) stages.push(q); };
    const pol = P.competent({upTo: 2});
    for (let i = 0; i < 60 * 600 && s.quests[2].state !== "done"; i++) { V.step(s, pol(s)); note(); }
    out({stages, t: V.truth(s), log: s.log.filter(e => e.type.startsWith("quest")).map(e => [e.type, e.quest])});
    """)
    assert r["stages"] == ["none", "q1_active", "q1_ready", "q1_done", "q2_active", "q2_ready", "q2_done"]
    assert r["log"] == [["quest_accept", 1], ["quest_ready", 1], ["quest_complete", 1],
                        ["quest_accept", 2], ["quest_ready", 2], ["quest_complete", 2]]
    t = r["t"]
    assert t["kills"]["snapbeetle"] >= 5 and t["kills"]["bristleback"] >= 3 and t["level"] >= 3
    assert t["quests"]["1"] == {"state": "done", "count": 5} and t["quests"]["2"] == {"state": "done", "count": 3}


@needs_node
def test_a_competent_player_finishes_quest_one_in_bounded_time_and_doing_nothing_never_does():
    r = js("""
    const res = {};
    for (const seed of ["1", "2", "3"]) {
      const c = P.play(P.competent({upTo: 1}), {seed, frames: 60 * 180, stop: s => s.quests[1].state === "done"});
      const n = P.play(P.idle(), {seed, frames: 60 * 180});
      res[seed] = {c: c.truth, n: n.truth};
    }
    out(res);
    """)
    for seed, x in r.items():
        assert x["c"]["quest_stage"] == "q1_done" and x["c"]["play_ms"] < 60_000, seed
        assert x["c"]["deaths"] == 0 and x["c"]["level"] >= 2
        assert x["n"]["quest_stage"] == "none" and x["n"]["map"] == "village" and x["n"]["play_ms"] > 170_000


@needs_node
def test_score_from_a_simulated_run_drinking_below_30_percent_every_time():
    r = js("""
    const s = begin("village"); const pol = P.competent({upTo: 1, drinkAt: 0.3});
    const reports = [];
    let seq = 0;
    for (let i = 0; i < 60 * 300 && s.quests[1].state !== "done"; i++) {
      const ev = V.step(s, i % 900 === 450 && s.map === "meadow" ? (s.hp = Math.min(s.hp, 12), pol(s)) : pol(s));
      for (const e of ev) { const {type, ...rest} = e; reports.push({type, seq: seq++, wall: 1.7e12 + e.t, payload: rest}); }
    }
    out({reports, t: V.truth(s)});
    """)
    m = score_vale(r["reports"])
    assert m["success"] and m["metrics"]["quest1_done"] and m["metrics"]["accepted_quest1"]
    assert m["metrics"]["kills"]["snapbeetle"] >= 5 and m["metrics"]["deaths"] == 0
    assert m["metrics"]["potions_red"] == len([p for p in r["t"]["potions_drunk"] if p["kind"] == "red"]) >= 1
    assert m["metrics"]["drank_below_30_share"] == 1.0
    assert 0 < m["metrics"]["sim_seconds_to_accept"] < m["metrics"]["sim_seconds_to_quest1"] <= 300


def test_score_vale_from_synthetic_reports():
    def rep(t, type_, **payload):
        return {"type": type_, "wall": 1.7e12 + t, "seq": 0, "payload": {"t": t, **payload}}

    reports = [rep(500, "start"), rep(9_500, "quest_accept", quest=1), rep(12_000, "map", to="meadow"),
               rep(20_000, "kill", monster="snapbeetle"), rep(21_000, "potion", kind="red", hp_before=10, max_hp=50),
               rep(25_000, "potion", kind="red", hp_before=30, max_hp=50), rep(30_000, "death", by="snapbeetle"),
               rep(40_000, "level", level=2), rep(50_000, "map", to="ledges"), rep(60_500, "quest_complete", quest=1)]
    m = score_vale(reports)
    assert m["success"] and m["metrics"]["sim_seconds_to_accept"] == 9.0
    assert m["metrics"]["sim_seconds_to_quest1"] == 60.0 and m["metrics"]["deaths"] == 1
    assert m["metrics"]["potion_hp_fractions"] == [0.2, 0.6] and m["metrics"]["drank_below_30_share"] == 0.5
    assert m["metrics"]["level"] == 2 and m["metrics"]["maps_reached"] == ["village", "meadow", "ledges"]
    assert not m["metrics"]["reached_boss"] and not m["metrics"]["quest2_done"]
    # a reload restarts the game (and its clock): the game that handed in quest 1 is judged
    reloaded = [rep(0, "start"), rep(30_000, "death", by="hopling"), rep(400, "start", map="meadow", level=3),
                rep(20_400, "quest_complete", quest=1)]
    m2 = score_vale(reloaded)
    assert m2["success"] and m2["metrics"]["games"] == 2 and m2["metrics"]["deaths"] == 0
    assert m2["metrics"]["sim_seconds_to_quest1"] == 20.0 and m2["metrics"]["level"] == 3
    assert m2["metrics"]["maps_reached"] == ["meadow"]
    empty = score_vale([])
    assert empty["success"] is False and empty["metrics"]["drank_below_30_share"] is None


def test_score_vale_keeps_the_key_log_with_hold_times_and_counts_per_key():
    def key(t, k, action, **extra):
        return {"type": "key", "wall": 1.7e12 + t, "seq": 0,
                "payload": {"key": k, "action": action, "t": t, "wall_ms": 1.7e12 + t, **extra}}

    reports = [key(0, "Space", "down"), key(40, "Space", "up", held_ms=40),
               {"type": "start", "wall": 1.7e12, "seq": 0, "payload": {"t": 0}},
               key(100, "→", "down"), key(850, "→", "up", held_ms=750), key(900, "A", "down"),
               key(950, "A", "up", held_ms=50), key(1000, "A", "down"), key(1100, "A", "up", held_ms=100)]
    m = score_vale(reports)["metrics"]
    assert m["keys_total"] == 4 and m["keys_by_key"] == {"Space": 1, "→": 1, "A": 2}
    assert [e["held_ms"] for e in m["key_log"] if e["action"] == "up"] == [40, 750, 50, 100]
    assert m["key_log"][3] == {"key": "→", "action": "up", "t": 850, "wall_ms": 1.7e12 + 850, "held_ms": 750}
    assert m["sim_seconds_to_accept"] is None  # the other fields are unchanged
    many = [key(i, "A", "down") for i in range(2500)]
    m2 = score_vale(many)["metrics"]
    assert m2["keys_total"] == 2500 and len(m2["key_log"]) == 2000 and m2["key_log"][0]["t"] == 500
    assert score_vale([])["metrics"]["key_log"] == []


def test_the_page_reports_every_key_and_can_hide_the_key_display():
    page = (PAGES_DIR / "vale.html").read_text()
    assert 'Bench.report("key"' in page and 'action: "down"' in page and 'action: "up"' in page
    assert "held_ms" in page and 'Bench.str("keys", "1") !== "0"' in page and "drawKeys();" in page


def post(server, report):
    req = urllib.request.Request(f"{server.base_url}/report", json.dumps(report).encode(),
                                 {"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status


def test_the_harness_runs_vale_with_a_fake_agent_and_stops_at_quest_one(tmp_path):
    opened = {}
    with TaskServer() as server:
        def open_url(url):
            query = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))
            opened.update(query)
            post(server, {"run": query["run"], "task": "vale", "type": "ready", "seq": 0, "wall": 1, "payload": {}})

        def run_request(request, timeout):
            assert "Wingman bench: Wickvale" in request and "Tamsin" in request
            for i, (type_, payload) in enumerate([("start", {"t": 0}), ("quest_accept", {"quest": 1, "t": 8000}),
                                                  ("quest_complete", {"quest": 1, "t": 90000})]):
                post(server, {"run": opened["run"], "task": "vale", "type": type_, "seq": i + 1, "wall": 10 + i,
                              "payload": payload})
            return {"passes": 40, "actions": 300}

        [res] = run_suite(["vale"], run_request, open_url, "fake", results_path=tmp_path / "r.jsonl", server=server,
                          idle_grace=0.2)
    assert opened["task"] == "vale" and res.success and res.metrics["sim_seconds_to_quest1"] == 90.0
    assert TASKS["vale"].finished([{"type": "quest_complete", "payload": {"quest": 1}}])
    assert not TASKS["vale"].finished([{"type": "quest_complete", "payload": {"quest": 2}}])


def test_the_page_keeps_ground_truth_off_the_screen_and_uses_no_unseeded_randomness_or_network():
    page = (PAGES_DIR / "vale.html").read_text()
    logic = (PAGES_DIR / "vale.logic.js").read_text()
    assert "<title>Wingman bench: Wickvale</title>" in page and "document.title" not in page
    for banned in ("innerHTML", "textContent", "innerText", "createElement", "Math.random", "XMLHttpRequest",
                   "WebSocket", "http://", "https://", "<link", "@import"):
        assert banned not in page, banned
        assert banned not in logic, banned
    assert "fetch(" not in page and "fetch(" not in logic  # reports go through bench.js only
    # the drawing code never reads the truth-only counters (the tick report to the server is the one reader)
    drawing = re.sub(r"window\.__(truth|events)[^\n]*\n", "", page)
    drawing = re.sub(r"const t = V\.truth\(state\);[\s\S]*?\}, 10000\);", "", drawing)
    assert drawing != page
    for field in ("deaths", "damageTaken", "potions", "kills", "aliveSince", "log", "dead_", "playFrame"):
        assert f"state.{field}" not in drawing, field
    assert "V.truth" not in drawing
    assert "window.__truth" in page and "window.__events" in page
