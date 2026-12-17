/* Catch game simulation. Pure: fixed 1/120 s steps so the same seed and the same key timeline give the same game.

Geometry (canvas pixels, origin top-left): playfield 480 x 360; paddle 80 x 12 with its top at y = 332, starts
centred (x = 200) and moves 360 px/s; objects are 16 x 16 squares spawned at y = 0 with a seeded x in [0, 464].
When an object's bottom reaches the paddle top it is caught if it overlaps the paddle horizontally, else missed;
either way it is removed. The game ends after `durationMs`.
*/
(function (root) {
  "use strict";

  const STEP_MS = 1000 / 120;
  const W = 480, H = 360, SIZE = 16, PADDLE_W = 80, PADDLE_H = 12, PADDLE_Y = 332, PADDLE_SPEED = 360;
  const DIFFICULTY = {
    easy: { fall: 120, spawnMs: 1400 },
    medium: { fall: 200, spawnMs: 1000 },
    hard: { fall: 300, spawnMs: 700 },
  };

  function create(difficulty, durationMs, rng) {
    const d = DIFFICULTY[difficulty] || DIFFICULTY.medium;
    return {
      rng, fall: d.fall, spawnMs: d.spawnMs, durationMs, elapsed: 0, nextSpawn: 0, acc: 0,
      paddleX: (W - PADDLE_W) / 2, objects: [], caught: 0, missed: 0, over: false,
    };
  }

  function step(s, dir) {
    const events = [];
    const dt = STEP_MS / 1000;
    s.paddleX = Math.min(W - PADDLE_W, Math.max(0, s.paddleX + dir * PADDLE_SPEED * dt));
    if (s.elapsed >= s.nextSpawn) {
      s.objects.push({ x: s.rng.int(0, W - SIZE), y: 0 });
      s.nextSpawn += s.spawnMs;
    }
    const keep = [];
    for (const o of s.objects) {
      o.y += s.fall * dt;
      if (o.y + SIZE >= PADDLE_Y) {
        const hit = o.x < s.paddleX + PADDLE_W && o.x + SIZE > s.paddleX;
        if (hit) s.caught++; else s.missed++;
        events.push({ type: hit ? "catch" : "miss", x: Math.round(o.x), paddle_x: Math.round(s.paddleX),
                      caught: s.caught, missed: s.missed });
      } else keep.push(o);
    }
    s.objects = keep;
    s.elapsed += STEP_MS;
    if (s.elapsed >= s.durationMs) {
      s.over = true;
      events.push({ type: "done", caught: s.caught, missed: s.missed });
    }
    return events;
  }

  // Advance by real elapsed time `dtMs` (any size) in fixed steps; returns all events in order.
  function advance(s, dtMs, dir) {
    const events = [];
    s.acc += dtMs;
    while (!s.over && s.acc >= STEP_MS) {
      s.acc -= STEP_MS;
      events.push(...step(s, dir));
    }
    return events;
  }

  const api = { STEP_MS, W, H, SIZE, PADDLE_W, PADDLE_H, PADDLE_Y, PADDLE_SPEED, DIFFICULTY, create, step, advance };
  root.Catch = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
