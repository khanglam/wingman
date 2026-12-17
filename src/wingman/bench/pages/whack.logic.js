/* Whack-a-target schedule and scoring state. Pure: the page owns the timers and passes `now` (ms) in.

The schedule has `perLevel` targets for each window in `windows` (ms, shrinking), each on a cell 0-8 that differs
from the previous one, with a seeded 300-800 ms gap before it appears. A target is hit by clicking its cell inside
its window, missed when the window runs out; a click on any other cell is a wrong click (the target stays).
*/
(function (root) {
  "use strict";

  const DEFAULT_WINDOWS = [2000, 1500, 1000, 700, 500, 350, 250];

  function makeSchedule(windows, perLevel, rng) {
    const out = [];
    let prev = -1;
    windows.forEach((w, level) => {
      for (let k = 0; k < perLevel; k++) {
        let cell = rng.int(0, 8);
        if (cell === prev) cell = (cell + 1 + rng.int(0, 7)) % 9;
        prev = cell;
        out.push({ index: out.length, level: level + 1, window_ms: w, cell, gap_ms: rng.int(300, 800) });
      }
    });
    return out;
  }

  const create = (schedule) => ({ schedule, i: 0, active: false, shownAt: null, hits: 0, misses: 0, wrong: 0, over: false });

  const current = (s) => s.schedule[s.i];

  function show(s, now) {
    if (s.over || s.active) return null;
    s.active = true;
    s.shownAt = now;
    return current(s);
  }

  function advance(s) {
    s.active = false;
    s.shownAt = null;
    s.i++;
    if (s.i >= s.schedule.length) s.over = true;
  }

  function expire(s, now) {
    if (!s.active) return null;
    const t = current(s);
    s.misses++;
    advance(s);
    return { type: "miss", index: t.index, level: t.level, window_ms: t.window_ms, late_ms: now - (s.shownAt || now) };
  }

  function click(s, cell, now) {
    if (s.over) return { type: "ignored" };
    const t = current(s);
    if (s.active && now - s.shownAt > t.window_ms) return expire(s, now);
    if (!s.active || cell !== t.cell) {
      s.wrong++;
      return { type: "wrong", index: t.index, cell };
    }
    const rt = now - s.shownAt;
    s.hits++;
    advance(s);
    return { type: "hit", index: t.index, level: t.level, window_ms: t.window_ms, rt_ms: rt };
  }

  const api = { DEFAULT_WINDOWS, makeSchedule, create, current, show, expire, click };
  root.Whack = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
