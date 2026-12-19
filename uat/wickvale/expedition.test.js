"use strict";
const assert = require("node:assert/strict");
const {test} = require("node:test");
const {makeRng} = require("./bench.js");
const V = require("./vale.logic.js");

function start(preset) {
  const s=V.create(makeRng("21"),{start:preset,expedition:true});
  V.step(s,{taps:{any:true}});
  return s;
}

test("a full clear unlocks a puzzle, charges elapsed time and renews the wave",()=>{
  const s=start("meadow");
  const original = s.monsters.length;
  for (const monster of s.monsters.slice()) {
    // Control combat setup to exercise every spawn, including the upper ledges.
    s.p.x=monster.x; s.p.y=monster.y; s.p.invuln=100;
    s.p.skillCooldown=0; s.mp=20; monster.hp=1;
    V.step(s,{taps:{skill:true}});
    if (s.expedition.challenge) break;
  }
  assert.equal(s.monsters.length,0);
  assert.equal(V.expeditionView(s).kills,original);
  const {sequence} = s.expedition.challenge;
  const before = [s.p.x, s.p.y, s.totalXp, s.hp];
  const turn = s.playFrame;
  V.step(s,{right:true,jump:true,interact:true});
  V.step(s,{taps:{["k"+(sequence[0]%3+1)]:true}});
  assert.equal(s.expedition.challenge.mistakes,1);
  assert.equal(s.expedition.challenge.progress,0);
  assert.deepEqual([s.p.x, s.p.y, s.totalXp, s.hp],before);
  for (const n of sequence) V.step(s,{taps:{["k"+n]:true}});
  assert.equal(s.playFrame,turn+6);
  assert.equal(s.expedition.challenge,null);
  assert.equal(s.monsters.length,original);
  assert.deepEqual(s.slain.meadow,[]);
  assert.equal(s.totalXp,before[2]);
  for (const type of ["map_clear","rune_start","rune_wrong","rune_solved"])
    assert.equal(s.log.filter(e=>e.type===type).length,1);
});

test("rune practice supports repeated digits and cannot award kills or XP",()=>{
  const s=start("runes");
  for (let i=0; i<10; i++) {
    for (const n of s.expedition.challenge.sequence)
      V.step(s,{taps:{["k"+n]:true}});
  }
  assert.equal(s.log.filter(e=>e.type==="rune_solved").length,10);
  assert.equal(s.expedition.clears,0);
  assert.equal(s.totalXp,0);
});
