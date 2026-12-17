/* Shared by every benchmark page: query-string parameters, a seeded PRNG, and event reports to the task server.

The pure part (hashSeed, makeRng, median, percentile) also loads under node for tests. The browser part reads
the query string (run, task, seed, ...) and POSTs every event to /report on the same origin, with
performance.now() (t, ms since page load) and Date.now() (wall, epoch ms) taken when the event happened.
*/
(function (root) {
  "use strict";

  function hashSeed(seed) {
    let h = 0x811c9dc5;
    const s = String(seed);
    for (let i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 0x01000193);
    }
    return h >>> 0;
  }

  // mulberry32: small, fast, good enough for game randomness, identical on every JS engine.
  function makeRng(seed) {
    let a = hashSeed(seed);
    function next() {
      a = (a + 0x6d2b79f5) | 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    }
    return {
      next,
      int: (lo, hi) => lo + Math.floor(next() * (hi - lo + 1)),
      pick: (arr) => arr[Math.floor(next() * arr.length)],
    };
  }

  function percentile(values, p) {
    if (!values.length) return null;
    const s = values.slice().sort((x, y) => x - y);
    const k = (s.length - 1) * p;
    const lo = Math.floor(k), hi = Math.ceil(k);
    return s[lo] + (s[hi] - s[lo]) * (k - lo);
  }

  const median = (values) => percentile(values, 0.5);

  const api = { hashSeed, makeRng, percentile, median };

  if (typeof window !== "undefined" && typeof location !== "undefined") {
    const params = Object.fromEntries(new URLSearchParams(location.search));
    let seq = 0;
    api.params = params;
    api.str = (name, dflt) => (params[name] !== undefined && params[name] !== "" ? params[name] : dflt);
    api.num = (name, dflt) => {
      const v = Number(params[name]);
      return params[name] !== undefined && params[name] !== "" && Number.isFinite(v) ? v : dflt;
    };
    api.list = (name, dflt) => {
      const raw = params[name];
      if (!raw) return dflt;
      const out = raw.split(",").map(Number).filter((v) => Number.isFinite(v) && v > 0);
      return out.length ? out : dflt;
    };
    api.rng = makeRng(api.str("seed", "1"));
    api.report = function (type, payload) {
      const body = JSON.stringify({
        run: params.run || "", task: params.task || "", type, seq: seq++,
        t: performance.now(), wall: Date.now(), visibility: document.visibilityState, payload: payload || {},
      });
      return fetch("/report", { method: "POST", headers: { "Content-Type": "application/json" }, body, keepalive: true })
        .catch(() => {});
    };
    api.status = function (text) {
      const el = document.getElementById("status");
      if (el) el.textContent = text;
    };
  }

  root.Bench = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
