/* Test only the simulation. Game controllers never import this module. */
const assert = require("node:assert/strict");
const { test } = require("node:test");
const V = require("./vale.logic.js");
const { makeRng } = require("./bench.js");

function game(patrol) {
  const world = V.create(makeRng("patrol-test"), {start:"meadow", patrol});
  V.step(world, {taps:{any:true}});
  return world;
}

test("defeats stay permanent in standard mode and replenish in patrol", () => {
  for (const patrol of [false, true]) {
    const s = game(patrol);
    const target = s.monsters[0];
    s.p.x = target.x - 42;
    target.hp = 1;
    for (let i=0; i<4; i++) V.step(s, {attack:true});
    assert.equal(s.kills.snapbeetle, 1);
    assert.equal(s.monsters.length, 8);
    s.p.x = 55;
    for (let i=0; i<37*V.FPS; i++) V.step(s, {});
    assert.equal(s.monsters.length, patrol ? 9 : 8);
    assert.equal(s.log.filter(e => e.type === "replenish").length, patrol ? 1 : 0);
    assert.equal(new Set(s.monsters.map(m => m.spawn)).size, s.monsters.length);
  }
});

test("a patrol quest giver relocates on return without changing standard mode", () => {
  const s = game(true);
  const [start, end] = s.patrol.posts;
  s.quests[1].state = "ready";
  s.p.x = 40;
  V.step(s, {interact:true});
  assert.equal(s.map, "village");
  s.p.x = start;
  assert.equal(V.nearNpc(s), null);
  s.p.x = end;
  assert.equal(V.nearNpc(s).id, "tamsin");
  assert.equal(V.npcs(V.create(makeRng("original")))[0].x, 330);
});
