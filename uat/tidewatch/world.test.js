"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const world = require("./world.js");
const grade = require("./grade.js");

test("objective tiles are reachable on either tide without stepping on enemies", () => {
  for (let seed=0; seed<300; seed++) {
    const s = world.create(seed);
    for (const turn of [0,43]) {
      s.turn = turn;
      const tiles = world.tiles(s);
      const seen = new Set(["7,8"]);
      for (const cell of seen) {
        const [x,y] = cell.split(",").map(Number);
        for (const [i,j] of [[x-1,y],[x+1,y],[x,y-1],[x,y+1]]) {
          if (!"~^#X!".includes(tiles[j][i])) seen.add(i+","+j);
        }
      }
      for (const n of s.nodes) assert.ok(seen.has(n.x+","+n.y), "seed "+seed);
    }
  }
});

test("independent key replay ignores forged performance totals", () => {
  const sequence = "1UUUUULLLLLUULE..ERDDRRRRRDDDDDE";
  const moves = {U:"ArrowUp", D:"ArrowDown", L:"ArrowLeft", R:"ArrowRight", ".":" ", "1":"1", E:"e"};
  const log = {seed:17,version:1,keys:[...sequence].map(c => moves[c]),xp:9999};
  const result = grade(log);
  assert.equal(result.deliveries.length,1);
  assert.deepEqual(result.items,["fish"]);
  assert.deepEqual(grade({...log,items:["fish"],keys:["2",...log.keys.slice(1)]}).items,[]);
  assert.equal(result.onTime,1);
  assert.equal(result.xp,20);
  assert.equal(result.gear,5);
  assert.equal(result.invalid,0);
  assert.equal(result.blocked,0);
  assert.equal(grade({...log,seed:120}).deliveries.length,0);
  assert.throws(()=>grade({...log,keys:["teleport"]}));
});

test("shifting tide sweeps a player to safety, then a checkpoint can be replayed", () => {
  const s = world.create(17);
  const keys = [...Array(35).fill(" "), "ArrowLeft","ArrowLeft","ArrowLeft","ArrowLeft","ArrowUp","ArrowUp","ArrowUp"," "];
  for (const k of keys) world.step(s,k);
  assert.equal(s.turn,43);
  assert.equal(s.y,6);
  assert.equal(world.tiles(s)[5][3],"X");
  const restored = world.create(17);
  for (const k of keys) world.step(restored,k);
  assert.deepEqual(s,restored);
});

test("restocking, repairs and upgrades charge actual resources", () => {
  const s = world.create(12);
  s.x=9; s.gear=2;
  for (const k of ["b","r","u"]) world.step(s,k);
  assert.equal(s.gear,7);
  assert.equal(s.blade,1);
  assert.equal(s.stock,2);
  assert.equal(s.tonics,3);
  assert.equal(s.gold,3);
  s.ore=4;
  world.step(s,"v");
  assert.equal(s.gold,23);
  assert.equal(s.ore,0);
  s.fish=1;
  world.step(s,"v");
  world.step(s,"u");
  assert.equal(s.blade,2);
  assert.equal(s.gold,1);
});

test("defeated foes return, and dying loses cargo but keeps the contract", () => {
  const s = world.create(12);
  world.step(s,"1");
  const crab=s.foes[0];
  s.x=crab.x; s.y=2;
  world.step(s,"a"); world.step(s,"a");
  assert.ok(crab.hp<=0);
  s.x=7; s.y=8;
  for (let i=0; i<24; i++) world.step(s," ");
  assert.equal(crab.hp,6);
  s.hp=1; s.fish=2; s.x=crab.x; s.y=2;
  for (let i=0; i<3; i++) world.step(s," ");
  assert.equal(s.deaths,1);
  assert.equal(s.fish,0);
  assert.equal(s.contract.item,"fish");
  assert.equal(s.terrain[s.y][s.x],"T");
});
