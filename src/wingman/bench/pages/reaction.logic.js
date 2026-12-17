/* Reaction test state machine. Pure: the page owns the timers and passes `now` (performance.now() ms) in.

Phases: idle -> (press) wait -> (go after a random 1-3 s) go -> (press) wait ... -> done after n trials.
A press while waiting is a false start: it is counted, and the page restarts the wait for the same trial.
*/
(function (root) {
  "use strict";

  const create = (n) => ({ phase: "idle", n, trial: 0, times: [], falseStarts: 0, goAt: null });

  const nextDelay = (rng, minMs, maxMs) => rng.int(minMs === undefined ? 1000 : minMs, maxMs === undefined ? 3000 : maxMs);

  function go(state, now) {
    if (state.phase !== "wait") return false;
    state.phase = "go";
    state.goAt = now;
    return true;
  }

  function press(state, now) {
    if (state.phase === "idle") {
      state.phase = "wait";
      return { type: "start" };
    }
    if (state.phase === "wait") {
      state.falseStarts++;
      return { type: "false_start", trial: state.trial + 1 };
    }
    if (state.phase === "go") {
      const rt = now - state.goAt;
      state.times.push(rt);
      state.trial++;
      state.goAt = null;
      state.phase = state.trial >= state.n ? "done" : "wait";
      return { type: "trial", trial: state.trial, rt_ms: rt, done: state.phase === "done" };
    }
    return { type: "ignored" };
  }

  const api = { create, nextDelay, go, press };
  root.Reaction = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
