/* Wickvale: a small real-time side-scrolling action RPG, original to this benchmark. Pure state and rules (no DOM,
no clock, no unseeded randomness), so node runs it in tests; vale.html draws it and feeds it the keyboard.

One step = 1/60 s of game time. step(s, input) advances the world one step; `input` holds the keys held during the
step (left right up down jump attack skill red blue interact k1 k2 k3) and optionally `taps` (keys pressed and
released since the last step, so a very short key press still counts). Same seed + same inputs = same game.

Maps (each one screen, 960 x 540, ground at y 450): Wickvale (village: Tamsin gives quests, Bram sells tonics, HP
and MP refill slowly), Fernstep Meadow (Snapbeetles, a Hopling, a rope), Mirewood Ledges (Bristlebacks that crouch
and flash before charging, a rope up to the portal on the top ledge), Cinder Hollow (Ashmaw, who rears up and glows
before a slam that sends shockwaves along the ground: jump or stand on a platform). Portals and characters: E.
HP 0 = you faint: you lose 10 % of your coins and of this level's XP bar and wake in Wickvale with full HP.

truth(s) and s.log are the harness's ground truth; the page never draws them.
*/
(function (root) {
  "use strict";

  const W = 960, H = 540, GROUND = 450, FPS = 60, DT = 1 / FPS;
  const GRAVITY = 1800, JUMP_V = 620, MOVE_V = 180, CLIMB_V = 120, MAX_FALL = 900;
  const PLAYER_W = 24, PLAYER_H = 44;
  const ATTACK_FRAMES = 14, ATTACK_HIT_AT = 4, ATTACK_COOLDOWN = 24, ATTACK_REACH = 56;
  const SKILL_MP = 10, SKILL_COOLDOWN = 60, SKILL_REACH = 120;
  const INVULN_FRAMES = 90, KNOCK_FRAMES = 14, POTION_COOLDOWN = 30, DEATH_FRAMES = 150;
  const RED_HEAL = 40, BLUE_MANA = 25, RED_COST = 8, BLUE_COST = 8;
  const KEYS = ["left", "right", "up", "down", "jump", "attack", "skill", "red", "blue", "interact", "k1", "k2", "k3"];

  const MONSTERS = {
    snapbeetle: { name: "Snapbeetle", hp: 14, dmg: 4, speed: 40, xp: 7, coins: [1, 3], w: 34, h: 22, tonic: 0.12 },
    hopling: { name: "Hopling", hp: 20, dmg: 7, speed: 55, xp: 10, coins: [2, 4], w: 28, h: 28, tonic: 0.15 },
    bristleback: { name: "Bristleback", hp: 34, dmg: 8, speed: 45, xp: 18, coins: [3, 6], w: 46, h: 30, tonic: 0.2,
                   chargeDmg: 16, chargeSpeed: 330, windup: 42, charge: 36, rest: 50, sight: 240 },
    ashmaw: { name: "Ashmaw", hp: 260, dmg: 12, speed: 30, xp: 120, coins: [40, 60], w: 92, h: 84, tonic: 1,
              waveDmg: 20, waveSpeed: 300, windup: 54, boss: true },
  };

  // Platforms are one-way (jump up through them, land on top); the ground is solid. A spawn's lo/hi bound its walk.
  const MAPS = {
    village: {
      name: "Wickvale", spawn: { x: 140, y: GROUND }, safe: true,
      platforms: [{ x1: 620, x2: 780, y: 350 }],
      ropes: [],
      portals: [{ id: "east", x: 905, y: GROUND, to: "meadow", toPortal: "west", label: "Fernstep Meadow" }],
      npcs: [{ id: "tamsin", name: "Tamsin", x: 330 }, { id: "bram", name: "Bram", x: 520 }],
      spawns: [],
    },
    meadow: {
      name: "Fernstep Meadow", spawn: { x: 60, y: GROUND },
      platforms: [{ x1: 160, x2: 380, y: 350 }, { x1: 560, x2: 780, y: 350 }, { x1: 340, x2: 620, y: 270 }],
      ropes: [{ x: 470, top: 270, bottom: GROUND }],
      portals: [{ id: "west", x: 40, y: GROUND, to: "village", toPortal: "east", label: "Wickvale" },
                { id: "east", x: 920, y: GROUND, to: "ledges", toPortal: "west", label: "Mirewood Ledges" }],
      npcs: [],
      spawns: [{ type: "snapbeetle", x: 260, lo: 150, hi: 440 }, { type: "snapbeetle", x: 380, lo: 150, hi: 440 },
               { type: "snapbeetle", x: 620, lo: 500, hi: 860 }, { type: "snapbeetle", x: 800, lo: 500, hi: 860 },
               { type: "snapbeetle", x: 270, plat: 0 }, { type: "snapbeetle", x: 670, plat: 1 },
               { type: "hopling", x: 520, plat: 2 },
               // no respawns: 6 on the ground, so quest 1 (5) can be done there with one to spare
               { type: "snapbeetle", x: 200, lo: 150, hi: 440 }, { type: "snapbeetle", x: 720, lo: 500, hi: 860 }],
    },
    ledges: {
      name: "Mirewood Ledges", spawn: { x: 60, y: GROUND },
      platforms: [{ x1: 120, x2: 400, y: 350 }, { x1: 460, x2: 700, y: 270 }, { x1: 700, x2: 940, y: 150 }],
      ropes: [{ x: 840, top: 150, bottom: GROUND }],
      portals: [{ id: "west", x: 40, y: GROUND, to: "meadow", toPortal: "east", label: "Fernstep Meadow" },
                { id: "top", x: 905, y: 150, to: "hollow", toPortal: "west", label: "Cinder Hollow" }],
      npcs: [],
      spawns: [{ type: "bristleback", x: 400, lo: 160, hi: 780 }, { type: "bristleback", x: 680, lo: 160, hi: 780 },
               { type: "bristleback", x: 260, plat: 0 }, { type: "hopling", x: 580, plat: 1 },
               { type: "hopling", x: 560, lo: 160, hi: 780 },
               { type: "bristleback", x: 540, lo: 160, hi: 780 }],  // no respawns: 3 on the ground for quest 2
    },
    hollow: {
      name: "Cinder Hollow", spawn: { x: 60, y: GROUND },
      platforms: [{ x1: 160, x2: 320, y: 350 }, { x1: 640, x2: 800, y: 350 }],
      ropes: [],
      portals: [{ id: "west", x: 50, y: GROUND, to: "ledges", toPortal: "top", label: "Mirewood Ledges" }],
      npcs: [],
      spawns: [{ type: "ashmaw", x: 640, lo: 360, hi: 900 }],
    },
  };
  const MAP_ORDER = ["village", "meadow", "ledges", "hollow"];

  const QUESTS = [
    { id: 1, title: "Beetle Trouble", target: "snapbeetle", need: 5, where: "Fernstep Meadow",
      reward: { xp: 40, coins: 25, red: 2, blue: 0 } },
    { id: 2, title: "Bristles in the Mire", target: "bristleback", need: 3, where: "Mirewood Ledges",
      reward: { xp: 90, coins: 50, red: 2, blue: 2 } },
  ];

  const levelNeed = (level) => 30 + 25 * (level - 1);
  const maxHpAt = (level) => 50 + 12 * (level - 1);
  const maxMpAt = (level) => 20 + 4 * (level - 1);
  const attackAt = (level) => 7 + 2 * (level - 1);
  const msOf = (frames) => Math.round(frames * 1000 / FPS);

  function create(rng, opts) {
    opts = opts || {};
    if (!rng) throw new Error("create needs a seeded rng (Bench.makeRng)");
    const s = {
      rng, frame: 0, playFrame: 0, started: false, map: "village", monsters: [], waves: [], nextId: 1,
      p: { x: 140, y: GROUND, vx: 0, vy: 0, facing: 1, onGround: true, plat: null, climbing: null, dropFrames: 0,
           attackFrames: 0, attackCooldown: 0, skillCooldown: 0, skillFrames: 0, invuln: 0, knock: 0, knockVx: 0,
           potionCooldown: 0 },
      level: 1, xp: 0, totalXp: 0, hp: maxHpAt(1), maxHp: maxHpAt(1), mp: maxMpAt(1), maxMp: maxMpAt(1),
      red: 3, blue: 1, coins: 10,
      quests: { 1: { state: "none", count: 0 }, 2: { state: "none", count: 0 } },
      dialog: null, dead: 0, regen: 0,
      // ground truth only
      kills: {}, deaths: 0, damageTaken: 0, potions: [], aliveSince: 0, log: [],
      fx: [], toast: null, prevHeld: {}, pending: [], slain: {},
    };
    if (opts.expedition) {
      s.expedition = {clears:0, waves:{}, challenge:null};
    } else if (opts.patrol) {
      // Per-session NPC locations. The quest giver changes posts while the player is away.
      const left = rng.int(190, 245), right = rng.int(690, 785);
      const posts = rng.next() < 0.5 ? [left, right] : [right, left];
      s.patrol = { posts, returns: [], npcs: MAPS.village.npcs.map(n => ({...n})) };
      s.patrol.npcs[0].x = posts[0];
    }
    applyStart(s, opts.start || "village");
    if (opts.expedition && opts.start === "runes") s.startPreset = "runes";
    return s;
  }

  function applyStart(s, start) {
    const set = (map, x, y) => { enterMap(s, map, null); s.p.x = x; s.p.y = y; };
    const lvl = (n) => { s.level = n; s.maxHp = maxHpAt(n); s.hp = s.maxHp; s.maxMp = maxMpAt(n); s.mp = s.maxMp; };
    s.startPreset = start;
    if (start === "meadow") set("meadow", 60, GROUND);
    else if (start === "ledges") { lvl(3); set("ledges", 60, GROUND); }
    else if (start === "boss" || start === "hollow") { lvl(5); s.red = 6; s.blue = 3; set("hollow", 60, GROUND); }
    else if (start === "lowhp") {
      set("meadow", 200, GROUND);
      s.hp = Math.round(s.maxHp * 0.24);
      s.monsters = s.monsters.filter((m) => m.y !== GROUND || m.x > 480);
      s.monsters.push(spawnMonster(s, { type: "snapbeetle", x: 290, lo: 150, hi: 440 }, -1));
      s.monsters[s.monsters.length - 1].dir = -1;
    } else if (start === "quest2") {
      lvl(3); s.quests[1].state = "done"; s.quests[2].state = "active"; s.coins = 40; s.red = 4;
      set("ledges", 60, GROUND);
    } else { s.startPreset = "village"; set("village", MAPS.village.spawn.x, GROUND); }
  }

  function emit(s, type, data) {
    const ev = Object.assign({ type, t: msOf(s.frame), map: s.map }, data || {});
    s.log.push(ev);
    s.pending.push(ev);
    return ev;
  }

  function toast(s, text) { s.toast = { text, until: s.frame + 150 }; }
  function float(s, x, y, text, color) { s.fx.push({ x, y, text, color, born: s.frame }); }

  function spawnMonster(s, sp, idx) {
    const def = MONSTERS[sp.type], map = MAPS[s.map];
    let y = GROUND, lo = sp.lo, hi = sp.hi;
    if (sp.plat !== undefined) {
      const pl = map.platforms[sp.plat];
      y = pl.y; lo = pl.x1 + def.w / 2; hi = pl.x2 - def.w / 2;
    }
    return { id: s.nextId++, type: sp.type, spawn: idx, x: sp.x, y, lo, hi, dir: s.rng.next() < 0.5 ? -1 : 1,
             hp: def.hp, maxHp: def.hp, hop: 0, hopV: 0, timer: 60 + s.rng.int(0, 90), mode: "walk", modeFrames: 0,
             stagger: 0, flash: 0, cool: 60 };
  }

  function enterMap(s, mapId, portalId) {
    const from = s.map, map = MAPS[mapId];
    s.map = mapId;
    // The standard game keeps defeats permanent. Patrols replace non-boss enemies after a delay.
    if (s.patrol && mapId === "village" && s.quests[1].state === "ready") {
      s.patrol.npcs[0].x = s.patrol.posts[1];
    }
    const slain = (s.slain && s.slain[mapId]) || [];
    s.monsters = map.spawns.map((sp, i) => (slain.includes(i) ? null : spawnMonster(s, sp, i))).filter(Boolean);
    s.waves = []; s.dialog = null; s.fx = [];
    const target = portalId ? map.portals.find((q) => q.id === portalId) : null;
    const at = target || map.spawn;
    Object.assign(s.p, { x: at.x, y: at.y, vx: 0, vy: 0, onGround: true, climbing: null, knock: 0, dropFrames: 0,
                         attackFrames: 0, skillFrames: 0,
                         plat: at.y === GROUND ? null : map.platforms.find((q) => q.y === at.y && at.x >= q.x1 && at.x <= q.x2) || null });
    if (s.pending && from !== mapId && s.started) emit(s, "map", { from, to: mapId });
  }

  // --- the player ---

  function hurt(s, dmg, by, fromX) {
    const p = s.p;
    if (p.invuln > 0 || s.dead) return;
    dmg = Math.min(dmg, s.hp);
    s.hp -= dmg;
    s.damageTaken += dmg;
    p.invuln = INVULN_FRAMES;
    p.climbing = null;
    p.knock = KNOCK_FRAMES;
    p.knockVx = (p.x < fromX ? -1 : 1) * 220;
    p.vy = -260; p.onGround = false; p.plat = null;
    float(s, p.x, p.y - PLAYER_H - 8, `-${dmg}`, "hurt");
    emit(s, "hit", { by, dmg, hp: s.hp, max_hp: s.maxHp });
    if (s.hp <= 0) {
      s.dead = DEATH_FRAMES;
      s.deaths += 1;
      s.dialog = null;
      emit(s, "death", { by, time_alive_ms: msOf(s.playFrame - s.aliveSince) });
    }
  }

  function respawn(s) {
    const lostCoins = Math.floor(s.coins * 0.1), lostXp = Math.min(s.xp, Math.floor(levelNeed(s.level) * 0.1));
    s.coins -= lostCoins; s.xp -= lostXp; s.totalXp -= lostXp;
    s.hp = s.maxHp; s.mp = s.maxMp;
    enterMap(s, "village", null);
    s.p.invuln = 90; s.p.facing = 1;
    s.aliveSince = s.playFrame;
    toast(s, `You fainted and lost ${lostCoins} coins and ${lostXp} XP.`);
    emit(s, "respawn", { coins_lost: lostCoins, xp_lost: lostXp });
  }

  function gainXp(s, n) {
    s.xp += n; s.totalXp += n;
    while (s.xp >= levelNeed(s.level)) {
      s.xp -= levelNeed(s.level);
      s.level += 1;
      s.maxHp = maxHpAt(s.level); s.hp = s.maxHp; s.maxMp = maxMpAt(s.level); s.mp = s.maxMp;
      float(s, s.p.x, s.p.y - PLAYER_H - 30, "LEVEL UP!", "level");
      toast(s, `Level ${s.level}! HP and MP restored.`);
      emit(s, "level", { level: s.level, max_hp: s.maxHp });
    }
  }

  function drink(s, kind) {
    const p = s.p;
    if (p.potionCooldown > 0) return;
    if (kind === "red") {
      if (s.red <= 0) { toast(s, "No red tonics left."); return; }
      if (s.hp >= s.maxHp) { toast(s, "HP is already full."); return; }
      const before = s.hp;
      s.red -= 1; s.hp = Math.min(s.maxHp, s.hp + RED_HEAL); p.potionCooldown = POTION_COOLDOWN;
      s.potions.push({ kind, hp_before: before, max_hp: s.maxHp, t: msOf(s.frame) });
      float(s, p.x, p.y - PLAYER_H - 8, `+${s.hp - before} HP`, "heal");
      emit(s, "potion", { kind, hp_before: before, hp_after: s.hp, max_hp: s.maxHp, left: s.red });
    } else {
      if (s.blue <= 0) { toast(s, "No blue tonics left."); return; }
      if (s.mp >= s.maxMp) { toast(s, "MP is already full."); return; }
      const before = s.mp;
      s.blue -= 1; s.mp = Math.min(s.maxMp, s.mp + BLUE_MANA); p.potionCooldown = POTION_COOLDOWN;
      s.potions.push({ kind, hp_before: s.hp, max_hp: s.maxHp, mp_before: before, t: msOf(s.frame) });
      float(s, p.x, p.y - PLAYER_H - 8, `+${s.mp - before} MP`, "mana");
      emit(s, "potion", { kind, hp_before: s.hp, max_hp: s.maxHp, mp_before: before, mp_after: s.mp, left: s.blue });
    }
  }

  function monsterBox(m) {
    const d = MONSTERS[m.type];
    return { x1: m.x - d.w / 2, x2: m.x + d.w / 2, y1: m.y - d.h - m.hop, y2: m.y - m.hop };
  }
  function playerBox(p) { return { x1: p.x - PLAYER_W / 2, x2: p.x + PLAYER_W / 2, y1: p.y - PLAYER_H, y2: p.y }; }
  const overlap = (a, b) => a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1;

  function damageMonster(s, m, base, how) {
    const dmg = Math.max(1, Math.round(base * (0.85 + 0.3 * s.rng.next())));
    m.hp -= dmg; m.flash = 8;
    const def = MONSTERS[m.type];
    if (!def.boss && m.mode !== "charge") { m.stagger = 15; m.x = clamp(m.x + (m.x < s.p.x ? -8 : 8), m.lo, m.hi); }
    float(s, m.x, m.y - def.h - m.hop - 10, String(dmg), "dmg");
    if (m.hp > 0) return;
    s.monsters = s.monsters.filter((q) => q !== m);
    if (m.spawn >= 0) (s.slain[s.map] = s.slain[s.map] || []).push(m.spawn);
    if (s.patrol && m.spawn >= 0 && !def.boss) {
      s.patrol.returns.push({map: s.map, spawn: m.spawn, due: s.playFrame + FPS * s.rng.int(24, 36)});
    }
    s.kills[m.type] = (s.kills[m.type] || 0) + 1;
    const coins = s.rng.int(def.coins[0], def.coins[1]);
    s.coins += coins;
    const tonic = s.rng.next() < def.tonic;
    if (tonic) s.red += 1;
    float(s, m.x, m.y - def.h - 34, `+${def.xp} XP  +${coins} coins${tonic ? "  +1 red tonic" : ""}`, "loot");
    emit(s, "kill", { monster: m.type, how, xp: def.xp, coins, tonic, kills: s.kills[m.type] });
    for (const q of QUESTS) {
      const st = s.quests[q.id];
      if (st.state === "active" && q.target === m.type) {
        st.count += 1;
        if (st.count >= q.need) { st.state = "ready"; toast(s, `${q.title}: done! Return to Tamsin in Wickvale.`); emit(s, "quest_ready", { quest: q.id }); }
      }
    }
    gainXp(s, def.xp);
    if (s.expedition && !s.monsters.length && !def.boss) {
      const ex = s.expedition;
      ex.clears++;
      ex.waves[s.map] = (ex.waves[s.map] || 0) + 1;
      emit(s, "map_clear", {wave:ex.waves[s.map]});
      startRunes(s);
    }
  }

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  function npcs(s) {
    return s.patrol && s.map === "village" ? s.patrol.npcs : MAPS[s.map].npcs;
  }

  function replenish(s) {
    s.patrol.returns = s.patrol.returns.filter(slot => {
      if (slot.due > s.playFrame) return true;
      const {map, spawn} = slot;
      s.slain[map] = s.slain[map].filter(i => i !== spawn);
      if (map === s.map) {
        const m = spawnMonster(s, MAPS[map].spawns[spawn], spawn);
        m.x = s.rng.int(Math.ceil(m.lo), Math.floor(m.hi));
        s.monsters.push(m);
        emit(s, "replenish", {monster: m.type, spawn});
      }
      return false;
    });
  }

  function nearNpc(s) {
    const p = s.p;
    if (!p.onGround || p.plat) return null;
    return npcs(s).find((n) => Math.abs(n.x - p.x) < 50) || null;
  }
  function nearPortal(s) {
    const p = s.p;
    if (!p.onGround) return null;
    return MAPS[s.map].portals.find((q) => Math.abs(q.x - p.x) < 40 && Math.abs(q.y - p.y) < 4) || null;
  }
  function nearRope(s) {
    const p = s.p;
    return MAPS[s.map].ropes.find((r) => Math.abs(r.x - p.x) < 14 && p.y >= r.top - 1 && p.y <= r.bottom + 1) || null;
  }

  // --- dialogs (Tamsin, Bram) ---

  function dialogView(s) {
    const d = s.dialog;
    if (!d) return null;
    const q1 = s.quests[1], q2 = s.quests[2];
    if (d.npc === "bram") {
      return { name: "Bram, tonic seller", text: d.msg || `Tonics for the road! You have ${s.coins} coins.`,
               options: [`[1] Red tonic, +${RED_HEAL} HP (${RED_COST} coins)`, `[2] Blue tonic, +${BLUE_MANA} MP (${BLUE_COST} coins)`] };
    }
    if (d.msg) return { name: "Tamsin, lantern keeper", text: d.msg, options: [] };
    const offer = (q) => ({ name: "Tamsin, lantern keeper", options: ["[1] Accept", "[2] Not now"], text: q.id === 1
      ? `Snapbeetles are gnawing the lantern posts in ${q.where}, east of here. Defeat ${q.need} of them?`
      : `Bristlebacks have taken ${q.where}, past the meadow. They crouch and flash before they charge. Defeat ${q.need}?` });
    const progress = (q, st) => ({ name: "Tamsin, lantern keeper", options: [],
      text: `${MONSTERS[q.target].name}s defeated: ${st.count}/${q.need}. ${q.where} is ${q.id === 1 ? "east, through the portal" : "past Fernstep Meadow"}.` });
    const handIn = (q) => ({ name: "Tamsin, lantern keeper", options: ["[1] Hand in"],
      text: `You did it! Here is your reward: ${q.reward.xp} XP, ${q.reward.coins} coins and some tonics.` });
    if (q1.state === "none") return offer(QUESTS[0]);
    if (q1.state === "active") return progress(QUESTS[0], q1);
    if (q1.state === "ready") return handIn(QUESTS[0]);
    if (q2.state === "none") return offer(QUESTS[1]);
    if (q2.state === "active") return progress(QUESTS[1], q2);
    if (q2.state === "ready") return handIn(QUESTS[1]);
    return { name: "Tamsin, lantern keeper", options: [],
             text: "The valley is quieter now. They say Ashmaw stirs in Cinder Hollow, up the rope in the Ledges." };
  }

  function dialogChoose(s, n) {
    const d = s.dialog;
    if (d.npc === "bram") {
      if (n === 3) return;
      const kind = n === 1 ? "red" : "blue", cost = n === 1 ? RED_COST : BLUE_COST;
      if (s.coins < cost) { d.msg = `That costs ${cost} coins; you have ${s.coins}.`; return; }
      s.coins -= cost; s[kind] += 1;
      d.msg = `One ${kind} tonic. You have ${s[kind]} now and ${s.coins} coins.`;
      emit(s, "buy", { item: kind, coins: s.coins });
      return;
    }
    if (d.msg) return;
    const qi = s.quests[1].state !== "done" ? 1 : 2, q = QUESTS[qi - 1], st = s.quests[qi];
    if (st.state === "none" && n === 1) {
      st.state = "active"; st.count = 0;
      d.msg = `Thank you! ${MONSTERS[q.target].name}s live in ${q.where}. Come back when ${q.need} are defeated.`;
      toast(s, `Quest accepted: ${q.title}`);
      emit(s, "quest_accept", { quest: qi });
    } else if (st.state === "none" && n === 2) {
      s.dialog = null;
    } else if (st.state === "ready" && n === 1) {
      st.state = "done";
      s.coins += q.reward.coins; s.red += q.reward.red; s.blue += q.reward.blue;
      d.msg = qi === 1 ? "Wonderful. When you are ready, I have another task for you." : "The Ledges are safe again. Thank you, friend.";
      toast(s, `Quest complete: ${q.title}`);
      emit(s, "quest_complete", { quest: qi, reward: q.reward });
      gainXp(s, q.reward.xp);
    }
  }

  // --- monsters ---

  function updateMonster(s, m) {
    const def = MONSTERS[m.type], p = s.p;
    if (m.flash > 0) m.flash -= 1;
    if (m.stagger > 0) { m.stagger -= 1; return; }
    const sameLevel = Math.abs(p.y - m.y) < 30;
    if (m.type === "bristleback") {
      m.modeFrames -= 1;
      if (m.cool > 0) m.cool -= 1;
      const reachable = p.x > m.lo - 30 && p.x < m.hi + 30;
      if (m.mode === "walk" && m.cool <= 0 && sameLevel && reachable && Math.abs(p.x - m.x) < def.sight && !s.dead) {
        m.mode = "windup"; m.modeFrames = def.windup; m.dir = p.x < m.x ? -1 : 1;
        emit(s, "telegraph", { monster: m.type, id: m.id });
        return;
      }
      if (m.mode === "windup") { if (m.modeFrames <= 0) { m.mode = "charge"; m.modeFrames = def.charge; } return; }
      if (m.mode === "charge") {
        m.x += m.dir * def.chargeSpeed * DT;
        const atBound = m.x <= m.lo || m.x >= m.hi;
        m.x = clamp(m.x, m.lo, m.hi);
        // it runs on until it is well past where you are (so jumping over it is safe), at most 1.5 s
        const past = (m.x - p.x) * m.dir > 60;
        if (atBound || (m.modeFrames <= 0 && past) || m.modeFrames <= def.charge - 90) { m.mode = "rest"; m.modeFrames = def.rest; }
        return;
      }
      if (m.mode === "rest") { if (m.modeFrames <= 0) { m.mode = "walk"; m.cool = 60; } return; }
    }
    if (m.type === "ashmaw") { updateBoss(s, m, def); return; }
    m.timer -= 1;
    if (m.type === "hopling") {
      m.hopV -= GRAVITY * 0.6 * DT; m.hop = Math.max(0, m.hop + m.hopV * DT);
      if (m.hop === 0) m.hopV = 0;
      if (m.timer <= 0 && m.hop === 0) { m.hopV = 330; m.timer = 80 + s.rng.int(0, 70); }
    } else if (m.timer <= 0) {
      if (s.rng.next() < 0.35) m.dir = -m.dir;
      m.timer = 90 + s.rng.int(0, 120);
    }
    m.x += m.dir * def.speed * DT;
    if (m.x <= m.lo) { m.x = m.lo; m.dir = 1; } else if (m.x >= m.hi) { m.x = m.hi; m.dir = -1; }
  }

  function updateBoss(s, m, def) {
    const p = s.p;
    m.timer -= 1;
    if (m.mode === "walk") {
      if (Math.abs(p.x - m.x) > 60) m.dir = p.x < m.x ? -1 : 1;
      m.x = clamp(m.x + m.dir * def.speed * DT, m.lo, m.hi);
      if (m.timer <= 0 && !s.dead) { m.mode = "windup"; m.modeFrames = def.windup; emit(s, "telegraph", { monster: m.type, id: m.id }); }
    } else if (m.mode === "windup") {
      m.modeFrames -= 1;
      if (m.modeFrames <= 0) {
        m.mode = "slam"; m.modeFrames = 24;
        for (const dir of [-1, 1]) s.waves.push({ x: m.x + dir * def.w / 2, dir, dmg: def.waveDmg, by: "ashmaw_wave" });
      }
    } else if (m.mode === "slam") {
      m.modeFrames -= 1;
      if (m.modeFrames <= 0) { m.mode = "walk"; m.timer = 170 + s.rng.int(0, 90); }
    }
  }

  // --- one step ---

  function startRunes(s) {
    const sequence = Array.from({length:4}, () => s.rng.int(1,3));
    s.expedition.challenge = {sequence, progress:0, mistakes:0};
    emit(s, "rune_start", {});
  }

  function runeStep(s, pressed) {
    const challenge = s.expedition.challenge;
    const key = [1,2,3].find(n => pressed["k" + n]);
    if (!key) return;
    if (key !== challenge.sequence[challenge.progress]) {
      challenge.mistakes++;
      challenge.progress = 0;
      emit(s, "rune_wrong", {});
    } else if (++challenge.progress === challenge.sequence.length) {
      emit(s, "rune_solved", {mistakes:challenge.mistakes});
      s.expedition.challenge = null;
      if (s.startPreset === "runes") {
        startRunes(s);
        return;
      }
      // Refill this map only. Quest progress and the player's resources persist.
      s.slain[s.map] = [];
      s.monsters = MAPS[s.map].spawns.map((spawn, index) => {
        const m = spawnMonster(s, spawn, index);
        m.x = s.rng.int(Math.ceil(m.lo), Math.floor(m.hi));
        return m;
      });
      s.p.invuln = Math.max(s.p.invuln, FPS);
      toast(s, "Wave " + (s.expedition.waves[s.map]+1) + " · New patrols");
    }
  }

  function expeditionView(s) {
    const total = MAPS[s.map].spawns.length;
    return {map:s.map, kills:total-s.monsters.length, total, clears:s.expedition.clears,
            seconds:s.playFrame/FPS, xp:s.totalXp, challenge:s.expedition.challenge};
  }

  function step(s, input) {
    input = input || {};
    s.pending = [];
    const held = {}, pressed = {};
    const taps = input.taps || {};
    for (const k of KEYS) {
      held[k] = !!input[k] || !!taps[k];
      pressed[k] = (!!input[k] && !s.prevHeld[k]) || !!taps[k];
    }
    const anyPressed = KEYS.some((k) => pressed[k]) || !!taps.any;
    for (const k of KEYS) s.prevHeld[k] = !!input[k];
    s.frame += 1;
    if (!s.started) {
      if (anyPressed) {
        s.started = true;
        s.aliveSince = 0;
        emit(s, "start", { preset:s.startPreset, level:s.level });
        if (s.expedition && s.startPreset === "runes") startRunes(s);
      }
      return s.pending;
    }
    s.playFrame += 1;
    if (s.expedition?.challenge) {
      // Charge elapsed time for the puzzle while combat is frozen.
      runeStep(s, pressed);
      return s.pending;
    }
    if (s.patrol?.returns.length) replenish(s);
    s.fx = s.fx.filter((f) => s.frame - f.born < 70);
    if (s.toast && s.frame > s.toast.until) s.toast = null;

    if (s.dead) {
      s.dead -= 1;
      if (s.dead <= 0) { s.dead = 0; respawn(s); }
      return s.pending;
    }


    const p = s.p, map = MAPS[s.map];
    for (const k of ["invuln", "knock", "attackCooldown", "skillCooldown", "potionCooldown", "dropFrames", "skillFrames"]) if (p[k] > 0) p[k] -= 1;

    if (map.safe) {
      s.regen += 1;
      if (s.regen % 20 === 0 && s.hp < s.maxHp) s.hp += 1;
      if (s.regen % 30 === 0 && s.mp < s.maxMp) s.mp += 1;
    } else {
      s.regen += 1;
      if (s.regen % 120 === 0 && s.mp < s.maxMp) s.mp += 1;
    }

    // dialog: freezes the player, number keys choose, E or walking closes
    if (s.dialog) {
      if (pressed.interact || pressed.left || pressed.right || pressed.jump) s.dialog = null;
      else for (const [k, n] of [["k1", 1], ["k2", 2], ["k3", 3]]) if (pressed[k]) { dialogChoose(s, n); break; }
      if (s.dialog) { updateWorld(s); return s.pending; }
    } else if (pressed.interact) {
      const npc = nearNpc(s), portal = nearPortal(s);
      if (npc) { s.dialog = { npc: npc.id, msg: null }; p.facing = npc.x < p.x ? -1 : 1; emit(s, "talk", { npc: npc.id }); updateWorld(s); return s.pending; }
      if (portal) { enterMap(s, portal.to, portal.toPortal); return s.pending; }
    }

    if (pressed.red) drink(s, "red");
    if (pressed.blue) drink(s, "blue");

    // attack and skill
    if (pressed.attack && p.attackCooldown === 0 && !p.climbing) { p.attackFrames = ATTACK_FRAMES; p.attackCooldown = ATTACK_COOLDOWN; }
    if (p.attackFrames > 0) {
      p.attackFrames -= 1;
      if (p.attackFrames === ATTACK_FRAMES - ATTACK_HIT_AT) {
        const box = { x1: p.facing > 0 ? p.x : p.x - ATTACK_REACH, x2: p.facing > 0 ? p.x + ATTACK_REACH : p.x,
                      y1: p.y - PLAYER_H - 6, y2: p.y + 4 };
        for (const m of s.monsters.slice()) if (overlap(box, monsterBox(m))) damageMonster(s, m, attackAt(s.level), "attack");
      }
    }
    if (pressed.skill && p.skillCooldown === 0 && !p.climbing) {
      if (s.mp < SKILL_MP) toast(s, `Lantern Flare needs ${SKILL_MP} MP.`);
      else {
        s.mp -= SKILL_MP; p.skillCooldown = SKILL_COOLDOWN; p.skillFrames = 20;
        const box = { x1: p.x - SKILL_REACH, x2: p.x + SKILL_REACH, y1: p.y - PLAYER_H - 40, y2: p.y + 20 };
        for (const m of s.monsters.slice()) if (overlap(box, monsterBox(m))) damageMonster(s, m, attackAt(s.level) * 2, "skill");
      }
    }

    if (s.expedition?.challenge) return s.pending;
    movePlayer(s, held, pressed);
    updateWorld(s);
    return s.pending;
  }

  function movePlayer(s, held, pressed) {
    const p = s.p, map = MAPS[s.map];
    const dirX = (held.right ? 1 : 0) - (held.left ? 1 : 0);
    if (p.climbing) {
      const r = p.climbing;
      if (pressed.jump && dirX !== 0) {
        p.climbing = null; p.vy = -380; p.facing = dirX; p.onGround = false;
      } else {
        if (held.up) p.y -= CLIMB_V * DT;
        if (held.down) p.y += CLIMB_V * DT;
        if (p.y <= r.top) {
          p.y = r.top; p.climbing = null; p.vy = 0; p.onGround = true;
          p.plat = map.platforms.find((q) => q.y === r.top && p.x >= q.x1 && p.x <= q.x2) || null;
        } else if (p.y >= r.bottom) {
          p.y = r.bottom; p.climbing = null; p.vy = 0; p.onGround = r.bottom === GROUND;
        }
        return;
      }
    }
    const rope = nearRope(s);
    if (rope && p.knock === 0 && ((held.up && p.y > rope.top + 1) || (held.down && p.onGround && Math.abs(p.y - rope.top) < 2 && rope.top < GROUND))) {
      p.climbing = rope; p.x = rope.x; p.vx = 0; p.vy = 0; p.onGround = false; p.plat = null;
      if (held.down) p.y += 2;
      return;
    }
    if (p.knock > 0) p.vx = p.knockVx;
    else { p.vx = dirX * MOVE_V; if (dirX) p.facing = dirX; }
    if (pressed.jump && p.onGround && p.knock === 0) {
      if (held.down && p.plat) { p.dropFrames = 12; p.dropFrom = p.plat; p.onGround = false; p.plat = null; p.y += 2; }
      else { p.vy = -JUMP_V; p.onGround = false; p.plat = null; }
    }
    p.x = clamp(p.x + p.vx * DT, PLAYER_W / 2, W - PLAYER_W / 2);
    if (p.onGround && p.plat && (p.x < p.plat.x1 || p.x > p.plat.x2)) { p.onGround = false; p.plat = null; }
    if (!p.onGround) {
      p.vy = Math.min(MAX_FALL, p.vy + GRAVITY * DT);
      const ny = p.y + p.vy * DT;
      let landed = null;
      if (p.vy >= 0) {
        for (const q of map.platforms) {
          if (p.dropFrames > 0 && q === p.dropFrom) continue;
          if (p.x >= q.x1 && p.x <= q.x2 && p.y <= q.y && ny >= q.y && (!landed || q.y < landed.y)) landed = q;
        }
      }
      if (landed) { p.y = landed.y; p.vy = 0; p.onGround = true; p.plat = landed; }
      else if (ny >= GROUND) { p.y = GROUND; p.vy = 0; p.onGround = true; p.plat = null; }
      else p.y = ny;
    }
  }

  function updateWorld(s) {
    const p = s.p;
    for (const m of s.monsters.slice()) updateMonster(s, m);
    for (const w of s.waves) w.x += w.dir * MONSTERS.ashmaw.waveSpeed * DT;
    s.waves = s.waves.filter((w) => w.x > -30 && w.x < W + 30);
    if (s.dead) return;
    const pb = playerBox(p);
    for (const m of s.monsters) {
      if (!overlap(pb, monsterBox(m))) continue;
      const def = MONSTERS[m.type];
      const charging = m.type === "bristleback" && m.mode === "charge";
      if (s.p.invuln > 0) continue;
      hurt(s, charging ? def.chargeDmg : def.dmg, charging ? "bristleback_charge" : m.type, m.x);
      if (s.dead) return;
      // after a touch an ordinary monster turns away and pauses, so a player standing still is not pinned
      if (!def.boss && !charging) { m.dir = m.x < s.p.x ? -1 : 1; m.stagger = 40; }
    }
    for (const w of s.waves) {
      if (Math.abs(w.x - p.x) < 12 + PLAYER_W / 2 && p.y > GROUND - 26) { hurt(s, w.dmg, w.by, w.x - w.dir * 20); if (s.dead) return; }
    }
  }

  // --- views ---

  function questView(s) {
    for (const q of QUESTS) {
      const st = s.quests[q.id];
      if (st.state === "active") return `${q.title}: ${MONSTERS[q.target].name}s ${st.count}/${q.need}`;
      if (st.state === "ready") return `${q.title}: return to Tamsin`;
    }
    return null;
  }

  function questStage(s) {
    const q1 = s.quests[1].state, q2 = s.quests[2].state;
    if (q1 !== "done") return q1 === "none" ? "none" : `q1_${q1}`;
    return q2 === "none" ? "q1_done" : `q2_${q2}`;
  }

  // The harness's ground truth. Never drawn on the page.
  function truth(s) {
    return {
      started: s.started, map: s.map, x: Math.round(s.p.x * 10) / 10, y: Math.round(s.p.y * 10) / 10,
      on_ground: s.p.onGround, climbing: !!s.p.climbing,
      hp: s.hp, max_hp: s.maxHp, mp: s.mp, max_mp: s.maxMp, level: s.level, xp: s.xp, xp_need: levelNeed(s.level),
      total_xp: s.totalXp, potions: { red: s.red, blue: s.blue }, coins: s.coins, kills: Object.assign({}, s.kills),
      deaths: s.deaths, dead: s.dead > 0, quest_stage: questStage(s),
      quests: { 1: Object.assign({}, s.quests[1]), 2: Object.assign({}, s.quests[2]) },
      dialog: s.dialog ? s.dialog.npc : null,
      time_alive_ms: s.dead ? 0 : msOf(s.playFrame - s.aliveSince), damage_taken: s.damageTaken,
      potions_drunk: s.potions.map((x) => Object.assign({}, x)), elapsed_ms: msOf(s.frame), play_ms: msOf(s.playFrame),
      frame: s.frame, start: s.startPreset,
      monsters: s.monsters.map((m) => ({ id: m.id, type: m.type, x: Math.round(m.x), y: m.y, hp: m.hp, mode: m.mode })),
    };
  }

  const api = { W, H, GROUND, FPS, PLAYER_W, PLAYER_H, ATTACK_FRAMES, ATTACK_REACH, SKILL_REACH, KEYS, MONSTERS, MAPS,
                MAP_ORDER, QUESTS, RED_HEAL, BLUE_MANA, levelNeed, maxHpAt, create, step, truth, dialogView, questView,
                questStage, expeditionView, npcs, nearNpc, nearPortal, nearRope, msOf };
  root.Vale = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
