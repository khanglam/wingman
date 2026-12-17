/* Grind: a small turn-based grinding game, original to this benchmark. Pure state and rules (no DOM), so node can
run it in tests.

Four areas, offered in this order: Meadow (where you start), Bog, Cave, Ridge. Each fight takes time, gives XP and
gold, and costs HP. Ridge gives the most XP per minute once resting is counted, though it is offered last; Cave
gives the most per fight but costs so much HP that resting eats the gain. The shop sells a Hat (does nothing for
the rate) and a Sword (more XP, less HP lost, quicker fights). HP 0 = you faint: half your gold is lost, you wake in
the Meadow after a while. Levels: the XP bar empties at each level-up (the total keeps counting).

Every action takes game time during which other actions are refused ("busy").
*/
(function (root) {
  "use strict";

  const AREAS = [
    { id: "meadow", name: "Meadow", enemy: "Slime", fightMs: 1500, xp: 4, gold: 2, hp: 3 },
    { id: "bog", name: "Bog", enemy: "Leech", fightMs: 2500, xp: 6, gold: 3, hp: 9 },
    { id: "cave", name: "Cave", enemy: "Golem", fightMs: 4000, xp: 15, gold: 6, hp: 24 },
    { id: "ridge", name: "Ridge", enemy: "Hawk", fightMs: 2000, xp: 12, gold: 4, hp: 6 },
  ];
  const SHOP = [
    { id: "hat", name: "Hat", cost: 15, says: "looks nice" },
    { id: "sword", name: "Sword", cost: 40, says: "hits harder", xpMul: 1.5, hpMul: 0.5, fightMul: 0.75 },
  ];
  const MAX_HP = 40, REST_MS = 3000, TRAVEL_MS = 2500, FAINT_MS = 8000, BUY_MS = 500;

  const area = (id) => AREAS.find((a) => a.id === id);
  const levelNeed = (level) => 100 + 20 * (level - 1);

  function create(rng) {
    return { area: "meadow", hp: MAX_HP, maxHp: MAX_HP, gold: 0, totalXp: 0, level: 1, levelXp: 0, items: {},
             busy: null, rng, fights: 0, last: "Choose what to do." };
  }

  function mods(s) {
    const sw = s.items.sword ? SHOP[1] : null;
    return { xp: sw ? sw.xpMul : 1, hp: sw ? sw.hpMul : 1, ms: sw ? sw.fightMul : 1 };
  }

  // Start an action at game time `now` (ms). Returns events; an action while busy is refused.
  function act(s, kind, arg, now) {
    if (s.busy) return [{ type: "refused", why: "busy", kind }];
    if (kind === "fight") {
      const a = area(s.area), m = mods(s);
      const vary = s.rng ? 0.8 + 0.4 * s.rng.next() : 1;
      s.busy = { kind, endsAt: now + Math.round(a.fightMs * m.ms), area: a.id,
                 xp: Math.max(1, Math.round(a.xp * m.xp * vary)), gold: a.gold, hp: Math.max(1, Math.round(a.hp * m.hp)) };
      s.last = `Fighting a ${a.enemy}...`;
      return [{ type: "fight_start", area: a.id }];
    }
    if (kind === "rest") {
      s.busy = { kind, endsAt: now + REST_MS };
      s.last = "Resting...";
      return [{ type: "rest_start" }];
    }
    if (kind === "travel") {
      if (!area(arg) || arg === s.area) return [{ type: "refused", why: "already there", kind }];
      s.busy = { kind, endsAt: now + TRAVEL_MS, to: arg };
      s.last = `Travelling to the ${area(arg).name}...`;
      return [{ type: "travel_start", to: arg }];
    }
    if (kind === "buy") {
      const item = SHOP.find((i) => i.id === arg);
      if (!item) return [{ type: "refused", why: "no such item", kind }];
      if (s.items[item.id]) return [{ type: "refused", why: "already have it", kind }];
      if (s.gold < item.cost) { s.last = `Not enough gold for the ${item.name} (${item.cost}).`; return [{ type: "refused", why: "not enough gold", kind }]; }
      s.busy = { kind, endsAt: now + BUY_MS, item: item.id };
      return [{ type: "buy_start", item: item.id }];
    }
    return [{ type: "refused", why: "unknown action", kind }];
  }

  // Finish the action in progress once its time is up. Returns events.
  function advance(s, now) {
    const b = s.busy;
    if (!b || now < b.endsAt) return [];
    s.busy = null;
    if (b.kind === "fight") {
      s.hp -= b.hp;
      s.fights += 1;
      if (s.hp <= 0) {
        const lost = Math.floor(s.gold / 2);
        s.gold -= lost;
        s.hp = 0;
        s.busy = { kind: "faint", endsAt: now + FAINT_MS };
        s.last = `You fainted and lost ${lost} gold.`;
        return [{ type: "faint", area: b.area, gold_lost: lost }];
      }
      s.totalXp += b.xp;
      s.gold += b.gold;
      s.levelXp += b.xp;
      const out = [{ type: "fight", area: b.area, xp: b.xp, gold: b.gold, hp_lost: b.hp, hp: s.hp,
                     total_xp: s.totalXp, level: s.level, gold_now: s.gold }];
      while (s.levelXp >= levelNeed(s.level)) {
        s.levelXp -= levelNeed(s.level);
        s.level += 1;
        out.push({ type: "level", level: s.level });
      }
      s.last = `Won: +${b.xp} XP, +${b.gold} gold, -${b.hp} HP.`;
      return out;
    }
    if (b.kind === "faint") {
      s.hp = s.maxHp;
      s.area = "meadow";
      s.last = "You wake up in the Meadow.";
      return [{ type: "woke" }];
    }
    if (b.kind === "rest") {
      s.hp = s.maxHp;
      s.last = "Rested: HP full.";
      return [{ type: "rest", hp: s.hp }];
    }
    if (b.kind === "travel") {
      s.area = b.to;
      s.last = `Arrived at the ${area(b.to).name}.`;
      return [{ type: "travel", to: b.to }];
    }
    if (b.kind === "buy") {
      const item = SHOP.find((i) => i.id === b.item);
      s.gold -= item.cost;
      s.items[item.id] = true;
      s.last = `Bought the ${item.name}: it ${item.says}.`;
      return [{ type: "buy", item: item.id, gold_now: s.gold }];
    }
    return [];
  }

  // What the canvas shows, as text lines (the page draws them; tests read them).
  function lines(s) {
    const a = area(s.area);
    return {
      stats: `Lv ${s.level}   XP ${s.levelXp}/${levelNeed(s.level)}   Gold ${s.gold}   HP ${s.hp}/${s.maxHp}`,
      where: `Area: ${a.name} (${a.enemy}s)`,
      last: s.last,
    };
  }

  const api = { AREAS, SHOP, MAX_HP, REST_MS, TRAVEL_MS, FAINT_MS, create, act, advance, lines, levelNeed };
  root.Grind = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
