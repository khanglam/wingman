/* Scripted players for the Wickvale tests (tests/test_vale.py). They read the simulation's state directly, as a
test may; the agent only ever sees pixels. Each policy maps (state, memory) -> the keys held for one step. */
"use strict";
const path = require("path");
const PAGES = process.env.VALE_PAGES;
const Bench = require(path.join(PAGES, "bench.js"));
const V = require(path.join(PAGES, "vale.logic.js"));

// Keys that act on a press must be released between presses: tap() holds on even frames only.
const tap = (s, k, extra) => Object.assign(s.frame % 2 ? {} : { [k]: true }, extra || {});
const walk = (s, x, tol) => (Math.abs(s.p.x - x) <= (tol || 5) ? null : s.p.x < x ? { right: true } : { left: true });

const HUNT = { 1: ["meadow", "snapbeetle"], 2: ["ledges", "bristleback"] };
const ROUTE = ["village", "meadow", "ledges", "hollow"];
const EAST = { village: 905, meadow: 920 }, WEST = { meadow: 40, ledges: 40, hollow: 50 };

// Plays the quests: walks to Tamsin, accepts, hunts the target on the ground of its map, drinks a red tonic below
// `drinkAt` of max HP, jumps over a Bristleback's charge, returns and hands in. Stops after quest `upTo`.
function competent(opts) {
  opts = opts || {};
  const upTo = opts.upTo || 1, drinkAt = opts.drinkAt === undefined ? 0.35 : opts.drinkAt;
  return function (s) {
    const p = s.p;
    if (!s.started) return tap(s, "interact");
    if (s.dead) return {};
    if (drinkAt > 0 && s.hp < s.maxHp * drinkAt && s.red > 0 && p.potionCooldown === 0) return tap(s, "red");
    const q1 = s.quests[1].state, q2 = s.quests[2].state;
    const qi = q1 !== "done" ? 1 : 2, st = qi === 1 ? q1 : q2;
    if (qi > upTo || (qi === 2 && q2 === "done")) return s.dialog ? tap(s, "interact") : {};
    const wantMap = st === "active" ? HUNT[qi][0] : "village";
    if (s.map !== wantMap) {
      if (s.dialog) return tap(s, "interact");
      const here = ROUTE.indexOf(s.map), there = ROUTE.indexOf(wantMap);
      return walk(s, here < there ? EAST[s.map] : WEST[s.map], 20) || tap(s, "interact");
    }
    if (s.map === "village") {
      if (s.dialog && s.dialog.msg) return tap(s, "interact");
      if (s.dialog) return tap(s, "k1");
      return walk(s, 330, 30) || tap(s, "interact");
    }
    // hunting: dodge a charge coming at us, else go for the nearest target on the ground
    for (const m of s.monsters) {
      if (m.type === "bristleback" && m.mode === "charge" && m.y === V.GROUND && Math.sign(p.x - m.x) === m.dir
          && Math.abs(p.x - m.x) < 90 && p.onGround) return { jump: true };
    }
    const type = HUNT[qi][1];
    const ground = s.monsters.filter((m) => m.y === V.GROUND && m.type === type);
    const near = s.monsters.filter((m) => m.y === V.GROUND && Math.abs(m.x - p.x) < 46);
    const m = (near.length ? near : ground).sort((a, b) => Math.abs(a.x - p.x) - Math.abs(b.x - p.x))[0];
    if (!m) return walk(s, 450, 20) || {};
    const dir = m.x > p.x ? 1 : -1;
    if (Math.abs(m.x - p.x) < 46) return p.facing !== dir ? (dir > 0 ? { right: true } : { left: true }) : tap(s, "attack");
    return dir > 0 ? { right: true } : { left: true };
  };
}

// Presses a key to leave the title screen, then nothing.
const idle = () => (s) => (s.started ? {} : tap(s, "interact"));

// Mashes keys from its own seeded generator (for determinism checks).
function random(seed) {
  const r = Bench.makeRng(seed), keys = V.KEYS;
  let cur = {};
  return (s) => { if (s.frame % 6 === 0) { cur = {}; for (const k of keys) if (r.next() < 0.18) cur[k] = true; } return cur; };
}

// Runs a policy for at most `frames` steps (or until stop(s)), returning the final truth and the event log.
function play(policy, o) {
  const s = V.create(Bench.makeRng(o.seed || "1"), { start: o.start });
  const frames = o.frames || 60 * 60;
  for (let i = 0; i < frames; i++) {
    V.step(s, policy(s));
    if (o.stop && o.stop(s)) break;
  }
  return { truth: V.truth(s), log: s.log };
}

module.exports = { V, Bench, tap, walk, competent, idle, random, play };
