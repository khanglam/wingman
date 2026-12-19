/* One key advances one turn. The browser and offline referee share only the rules. */
(function (root) {
  "use strict";
  const directions = { ArrowUp: [0,-1], ArrowDown: [0,1], ArrowLeft: [-1,0], ArrowRight: [1,0] };
  const keys = [...Object.keys(directions), "1", "2", "e", "a", "q", "r", "b", "v", "u", " "];
  const distance = (p, q) => Math.abs(p.x - q.x) + Math.abs(p.y - q.y);
  const board = {x:7, y:8};
  const bag = s => s.fish + s.ore;
  const rank = s => Math.min(5, 1 + Math.floor(s.xp / 50));
  const due = s => 43 - s.turn % 43;
  const tide = s => Math.floor(s.turn / 43) + s.seed;
  const crossings = [3, 11];
  const goods = {fish: "F", ore: "O"};

  function create(seed) {
    if (!Number.isSafeInteger(seed) || seed < 0 || seed > 1000000) throw Error("Invalid seed");
    let n = Math.imul(seed + 19, 2654435761);
    function random(max) {
      n = (Math.imul(n, 1664525) + 1013904223) >>> 0;
      return Math.floor(max * n / 4294967296);
    }
    const west = 1 + random(4), east = 10 + random(4);
    const s = {
      seed, turn:0, ...board, hp:24, gold:12, xp:0, gear:7, blade:1, tonics:2,
      fish:0, ore:0, contract:null, deliveries:0, deaths:0, stock:3,
      message:"Choose a contract at the board with 1 or 2.",
      nodes:[{x:west, y:1+random(2), item:"fish", ready:0},
             {x:east, y:1+random(2), item:"ore", ready:0}],
      foes:[{x:west, y:3, hp:6, ready:0}, {x:east, y:3, hp:9, ready:0}],
      terrain:[
        "~~~~~~~~~~~~~~~",
        "~.....^#^.....~",
        "~.....^#^.....~",
        "~......H......~",
        "~..^.##.##.^..~",
        "~~~=~~~H~~~=~~~",
        "~....^...^....~",
        "~.^..........^~",
        "~....T.B.S....~",
        "~~..^.....^..~~",
        "~~~~~~~~~~~~~~~"
      ]
    };
    // Keep both landings clear. The central stair never floods.
    s.terrain[4] = seed % 3 === 0 ? "~.^..##.##..^.~" : "~...^##.##^...~";
    return s;
  }

  function stockist(s) {
    const x = 3 + (Math.floor(s.turn / 9) + s.seed) % 9;
    return {x, y:7};
  }
  function tiles(s) {
    const map = s.terrain.map(row => [...row]);
    map[5][crossings[tide(s) % 2]] = "X";
    for (const node of s.nodes) if (node.ready <= s.turn) map[node.y][node.x] = goods[node.item];
    for (const m of s.foes) if (m.hp > 0) map[m.y][m.x] = "!";
    const vendor = stockist(s);
    map[vendor.y][vendor.x] = "*";
    return map.map(row => row.join(""));
  }
  function offer(s, item) {
    const hard = item === "ore";
    const bonus = (s.seed + s.deliveries) % 2 === Number(hard);
    return { item, count:2, reward:(hard ? 21 : 14) + (bonus ? 6 : 0), deadline:s.turn + (hard ? 34 : 31) };
  }
  function step(s, key) {
    if (!keys.includes(key)) throw Error("Unknown input");
    const events = [];
    const note = (type, message) => { events.push(type); s.message = message; };
    const here = s.terrain[s.y][s.x];
    const merchant = distance(s, stockist(s)) === 0;
    const shop = here === "S" || merchant;
    const current = s.contract;
    const adjacent = s.foes.find(m => m.hp > 0 && distance(m,s) <= 1);
    if (directions[key]) {
      const [dx,dy] = directions[key], x = s.x + dx, y = s.y + dy;
      const tile = tiles(s)[y][x];
      if ("~#^X".includes(tile)) note("blocked", tile === "X" ? "Flooded. Try the central stair." : "Path blocked.");
      else if (tile === "!") note("blocked", "Enemy ahead. Attack with A or take a detour.");
      else {
        s.x = x; s.y = y;
        note("move", {T:"Inn · E to rest for 3 gold", S:"Shop · B tonic   R repair   V sell   U upgrade",
          B:"Board · 1 fish   2 ore   E deliver", F:"Fishing spot · E to gather", O:"Ore vein · E to mine",
          H:"Cliff stair · move up or down", "*":"Trader · B tonic   R repair   V sell   U upgrade"}[tile] || "On the trail.");
      }
    } else if (key === "1" || key === "2") {
      if (here !== "B" || current) note("invalid", current ? "Finish your active contract first." : "Choose a job at the board.");
      else {
        s.contract = offer(s, key === "1" ? "fish" : "ore");
        note("accepted", "Bring two " + s.contract.item + " back to the board.");
      }
    } else if (key === "e" && here === "B") {
      if (!current || s[current.item] < current.count) note("invalid", "Check the contract and your pack.");
      else {
        const fast = s.turn <= current.deadline;
        s.gold += current.reward + (fast ? 5 : 0);
        s.xp += fast ? 20 : 12;
        s[current.item] -= current.count;
        s.contract = null;
        s.deliveries++;
        note(fast ? "on_time" : "late", fast ? "Delivered · +5 gold time bonus!" : "Delivery complete.");
      }
    } else if (key === "e" && here === "T") {
      if (s.gold < 3 || s.hp === 24) note("invalid", "Rest costs 3 gold and requires missing health.");
      else { s.hp = 24; s.gold -= 3; note("rest", "Fully rested."); }
    } else if (key === "e") {
      const node = s.nodes.find(n => !distance(s,n) && n.ready <= s.turn);
      if (!node || bag(s) >= 4 || !s.gear) note("invalid", !s.gear ? "Repair your gear." : "Nothing to collect or pack full.");
      else {
        s[node.item]++; s.gear--;
        node.ready = s.turn + 3;
        note("gather", "Collected " + node.item + ". Returns in 3 turns.");
      }
    } else if (key === "a" && adjacent) {
      adjacent.hp -= s.gear ? 3 + s.blade + rank(s) : 1;
      if (s.gear) s.gear--;
      if (adjacent.hp <= 0) {
        adjacent.ready = s.turn + 24;
        s.xp += 6; s.gold += 3;
        note("kill", "Enemy defeated · +6 XP   +3 gold");
      } else note("attack", "Hit · " + adjacent.hp + " HP left");
    } else if (key === "q" && s.tonics && s.hp < 24) {
      s.hp = Math.min(24, s.hp + 12); s.tonics--;
      note("drink", "Tonic restored health.");
    } else if (key === "b" && shop && s.gold >= 4 && s.stock && s.tonics < 4) {
      s.tonics++; s.stock--; s.gold -= 4;
      note("buy", "Tonic purchased.");
    } else if (key === "r" && shop && s.gold >= 5 && s.gear < 7) {
      s.gold -= 5; s.gear = 7;
      note("repair", "Gear repaired.");
    } else if (key === "u" && shop && s.gold >= 25 && s.blade < 4) {
      s.gold -= 25; s.blade++;
      note("upgrade", "Attack improved.");
    } else if (key === "v" && shop && bag(s)) {
      const amount = s.fish * 3 + s.ore * 5;
      s.fish = s.ore = 0; s.gold += amount;
      note("sell", "Sold cargo for " + amount + " gold.");
    } else if (key === " ") note("wait", "Waited one turn.");
    else note("invalid", "Check location, stock and supplies.");

    s.turn++;
    for (const m of s.foes) {
      if (m.hp <= 0) {
        if (s.turn >= m.ready && distance(m,s)>1) m.hp = m.x < 7 ? 6 : 9;
      } else if (distance(m,s) <= 1 && s.turn % (m.x < 7 ? 3 : 2) === 0) {
        const damage = m.x < 7 ? 3 : 5;
        s.hp -= damage;
        note("hit", "Hit for " + damage + " HP. Attack with A.");
      }
    }
    if (s.hp <= 0) {
      s.deaths++; s.hp = 24; s.fish = s.ore = 0;
      s.gold = Math.max(0, s.gold - 8);
      s.x = 5; s.y = 8;
      note("death", "Rescued at the inn. Cargo lost.");
    }
    if (s.turn % 43 === 0) {
      s.stock = 3;
      if (s.y === 5 && s.x === crossings[tide(s) % 2]) {
        s.y = 6;
        note("swept", "High water swept you back to shore.");
      }
      events.push("tide");
    }
    // A player with no gold and broken gear can always fight bare-handed.
    return events;
  }
  const api = {create, step, keys, tiles, offer, rank, due};
  if (typeof module !== "undefined") module.exports = api;
  else root.Tidewatch = api;
})(globalThis);
