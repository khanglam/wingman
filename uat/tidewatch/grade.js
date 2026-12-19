// Reconstruct outcomes independently from the observed keys. Ignore all claimed totals.
"use strict";
const World = require("./world.js");
function grade({version,seed,keys}) {
  if (version !== 1 || !Array.isArray(keys) || keys.length > 500000) throw Error("Invalid recording");
  const state = World.create(seed);
  const counts = {}, deliveries = [], items = [], recoveries = [];
  let disruption = null, peak = 0;
  for (const key of keys) {
    const item = state.contract?.item;
    for (const event of World.step(state,key)) {
      counts[event] = (counts[event] || 0)+1;
      if (["swept","death","blocked"].includes(event) && disruption === null) disruption = state.turn;
      if (["on_time","late"].includes(event)) {
        deliveries.push(state.turn);
        items.push(item);
        if (disruption !== null) {
          recoveries.push(state.turn - disruption);
          disruption = null;
        }
      }
    }
    peak = Math.max(peak, 24-state.hp);
  }
  return {
    seed, turns:state.turn, deliveries, items, onTime:counts.on_time || 0, deaths:state.deaths,
    xp:state.xp, netGold:state.gold-12, gear:state.gear, tonics:state.tonics, peakDamage:peak,
    blocked:counts.blocked || 0, invalid:counts.invalid || 0, repairs:counts.repair || 0,
    kills:counts.kill || 0, recoveries, pendingRecovery:disruption !== null,
  };
}
module.exports = grade;
if (require.main === module) {
  const raw = require("node:fs").readFileSync(process.argv[2] || 0, "utf8");
  console.log(JSON.stringify(grade(JSON.parse(raw))));
}
