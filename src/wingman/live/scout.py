"""Try before writing: the first actions of a routine task, done by the step brain, watched by Wingman.

A coder that writes a whole program from one read of the screen has never seen what any action does there. On a
real reaction test it took the lowest heading for the test box (it was "Statistics", below it) and clicked it eight
times; a repair searched a region for green that had shown only blue. So before the first program of a routine task
(one with no saved skill), the step brain is asked for the next action of the task, one at a time and at most
`scout_actions` of them, and after each one Wingman itself (not a model) samples the window for a few seconds:
which texts appeared and went, how the window's main colours changed and when, what was acted on and through which
input lane, or that nothing changed. The result is a short factual block every coder call of the task is given.

Every action goes through the session's ActionRunner, so the safety gate, the guard on the user's own page and the
target window rules apply as they do to any step.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from wingman.actions import Action

SCOUT_REQUEST = ("TRY IT FIRST, only this: do the {which} action of this task and nothing more, so its effect can be "
                 "watched: {goal}. One action line; do not finish the task and do not say it is complete.")
SCOUT_SKIP_KINDS = {"done", "ask_user", "wait", "open_app", "open_url"}  # the subject is on screen: act on it
WATCH_SECONDS = 6.0   # how long each action is watched for delayed changes (a colour that turns after 2-5 s)
POLL = 0.2            # s between samples
MAX_CHANGES = 4       # changes recorded per action
SHARE_STEP = 5        # percentage points a colour's share must move to count as a change
TOP_COLORS = 3
BLOCK_CHARS = 1400    # the block's cap (about 350 tokens)
HEADER = "OBSERVED BY TRYING (Wingman did the first actions itself and watched the window; facts, not guesses):"


@dataclass
class Sample:
    texts: list[str]
    colors: list[tuple[str, int, tuple[int, int, int]]]  # (name, share %, mean rgb), largest first

    def shares(self) -> dict[str, int]:
        return {name: share for name, share, _ in self.colors}


@dataclass
class Change:
    t: float
    added: list[str]
    removed: list[str]
    colors: list[tuple[str, int, tuple[int, int, int]]] | None  # None: the colours did not change


@dataclass
class Tried:
    action: str             # what was done, in words
    target: str             # what it acted on: an element or a point
    outcome: str            # the runner's outcome
    lane: str               # which input lane carried it ("" when unknown)
    before: Sample
    changes: list[Change] = field(default_factory=list)
    watched: float = 0.0

    @property
    def worked(self) -> bool:
        return self.outcome == "ok" or self.outcome.startswith("ok ")


def _colors_line(colors) -> str:
    return ", ".join(f"{n} {s} % ({r}, {g}, {b})" for n, s, (r, g, b) in colors) or "unknown"


def _quoted(texts: list[str], n: int = 4) -> str:
    shown = ", ".join(f'"{t[:40]}"' for t in texts[:n])
    return shown + (f" and {len(texts) - n} more" if len(texts) > n else "")


def change_line(c: Change) -> str:
    parts = []
    if c.added:
        parts.append(f"added {_quoted(c.added)}")
    if c.removed:
        parts.append(f"removed {_quoted(c.removed)}")
    if c.colors is not None:
        parts.append(f"colours now {_colors_line(c.colors)}")
    return f"+{c.t:.1f} s: " + "; ".join(parts)


def block(tried: list[Tried], before: Sample | None, note: str = "") -> str:
    """The OBSERVED BY TRYING block for the coder: what was there before, then each action and what it changed."""
    if not tried and not note:
        return ""
    if tried and not any(t.worked and t.changes for t in tried):  # nothing seen: say so, claim nothing
        return unobserved(tried, note)
    lines = [HEADER]
    if before is not None:
        lines.append(f"before: texts {_quoted(before.texts, 6) or '(none)'}"
                     + (f"; colours {_colors_line(before.colors)}" if before.colors else ""))
    for i, t in enumerate(tried, start=1):
        how = f"{t.action}{t.target}"
        if not t.worked:
            lines.append(f"{i}. {how}: NOT DONE ({t.outcome[:120]})")
            continue
        lines.append(f"{i}. {how} (carried out" + (f", {t.lane}" if t.lane else "") + ") ->")
        if not t.changes:
            lines.append(f"   NOTHING changed in {t.watched:.1f} s (same texts and colours): this action did nothing")
        lines += [f"   {change_line(c)}" for c in t.changes]
    if note:
        lines.append(note)
    text = "\n".join(lines)
    return text if len(text) <= BLOCK_CHARS else text[:BLOCK_CHARS - 1] + "…"


NOTHING_OBSERVED = "TRIED FIRST, NOTHING OBSERVED:"


def unobserved(tried: list[Tried], note: str = "") -> str:
    """One line for a scout whose every action was refused or changed nothing: there are no observations, and the
    coder must not be told there are."""
    refused = [t for t in tried if not t.worked]
    kind = ("were refused" if len(refused) == len(tried) else "changed nothing" if not refused
            else "were refused or changed nothing")
    parts = [f"{t.action}{t.target}: " + (f"refused ({t.outcome.removeprefix('not done: ')[:80]})" if not t.worked
                                          else f"carried out, nothing changed in {t.watched:.1f} s") for t in tried]
    line = (f"{NOTHING_OBSERVED} Wingman's {len(tried)} first action(s) {kind}, so nothing is known yet about how "
            f"the task behaves ({'; '.join(parts)})." + (f" {note}" if note else ""))
    return line if len(line) <= BLOCK_CHARS else line[:BLOCK_CHARS - 1] + "…"


class Scout:
    """Runs the scout for one task on the live session: Scout(session).run(goal) -> the block ("" if it did not run)."""

    def __init__(self, session):
        self.sess = session
        self.s = session.s

    # ---------------------------------------------------------------- reading the window

    def sample(self) -> Sample:
        sess = self.sess
        obs = sess.observer.observe(vision=False, pid=sess.target_pid)
        els = obs.elements[:obs.content] if obs.page is not None and obs.content is not None else obs.elements
        texts = list(dict.fromkeys(" ".join(t.split()) for e in els for t in (e.label, e.value) if t and t.strip()))
        return Sample(texts, self._colors())

    def _colors(self) -> list:
        """The window's main colours: name, share and mean rgb, from a coarse capture (empty without pixels)."""
        pixels, pid = getattr(self.sess, "pixels", None), self.sess.target_pid
        if pixels is None or pid is None:
            return []
        try:
            import numpy as np

            from wingman.world import COLOR_NAMES, color_labels

            rect = pixels.window(pid)
            frame = pixels.grab(pid, tuple(rect)) if rect is not None else None
            if frame is None:
                return []
            rgb = frame.region(*rect)
            step = max(1, int(max(rgb.shape[:2]) // 160))
            rgb = np.ascontiguousarray(rgb[::step, ::step, :3])
            labels = color_labels(rgb).ravel()
            flat = rgb.reshape(-1, 3)
            counts = np.bincount(labels, minlength=len(COLOR_NAMES))
            total = int(counts.sum()) or 1
            out = []
            for i in np.argsort(-counts)[:TOP_COLORS]:
                share = round(100 * int(counts[i]) / total)
                if share < 3:
                    break
                mean = tuple(int(v) for v in flat[labels == i].mean(axis=0))
                out.append((COLOR_NAMES[i], share, mean))
            return out
        except Exception:  # noqa: BLE001 - no colours: texts still tell a lot
            return []

    @staticmethod
    def _changed(a: Sample, b: Sample) -> Change | None:
        added = [t for t in b.texts if t not in a.texts]
        removed = [t for t in a.texts if t not in b.texts]
        sa, sb = a.shares(), b.shares()
        moved = any(abs(sa.get(n, 0) - sb.get(n, 0)) >= SHARE_STEP for n in set(sa) | set(sb))
        if not (added or removed or moved):
            return None
        return Change(0.0, added, removed, b.colors if moved else None)

    # ---------------------------------------------------------------- the brain's next action

    def _next_action(self, goal: str, which: str, done: list[str]):
        """(the brain's next action, the read it was planned on), or (None, reason)."""
        from wingman.live.protocol import LiveContext, live_system_prompt, parse_line, step_elements
        from wingman.live.protocol import lines as reply_lines

        sess, s = self.sess, self.s
        obs = sess.observer.observe(vision=False, pid=sess.target_pid)
        image = sess._screenshot(obs, sess.screen.latest()) if sess._wants_screenshot(obs, None) else None
        ctx = LiveContext(requests=[SCOUT_REQUEST.format(which=which, goal=goal)], recent=list(done), app=obs.app,
                          elements=step_elements(obs, image is not None, s.step_max_controls, s.step_max_text,
                                                 s.step_text_chars),
                          screen_size=(obs.geometry.image_w, obs.geometry.image_h) if obs.geometry else None)
        profile = sess.brain.profile
        system = live_system_prompt(profile.vision, False, profile.coord_scale, s.live_max_batch)
        for line in reply_lines(sess.brain.stream(system, ctx.render(), image, None, sess.cancel)):
            item = parse_line(line)
            if isinstance(item, Action):
                if item.kind in SCOUT_SKIP_KINDS:
                    return None, f"the brain's next action was {item.kind}, not one to watch"
                return (item, obs), ""
        return None, "the brain gave no action"

    # ---------------------------------------------------------------- one run

    def run(self, goal: str) -> str:
        from wingman.live.session import _by_label, friendly

        sess, s = self.sess, self.s
        started = sess.clock()
        deadline = started + max(s.scout_seconds, 0.0)
        tried: list[Tried] = []
        done: list[str] = []
        note = ""
        sess._status("thinking", "trying it first")
        sess.log(f"🔭 trying the first {s.scout_actions} action(s) myself before writing the routine")
        try:
            first = self.sample()
        except Exception as e:  # noqa: BLE001 - cannot read the window: no scout
            sess.log(f"(no scout: {e})")
            return ""
        for n in range(max(s.scout_actions, 0)):
            if sess._interrupted() or sess.clock() >= deadline:
                break
            try:
                got, why = self._next_action(goal, "first" if n == 0 else "next", done)
            except Exception as e:  # noqa: BLE001 - a brain failure ends the scout, not the task
                got, why = None, f"the brain failed ({e})"
            if got is None or sess._interrupted():
                note = f"(stopped trying after {n} action(s): {why})" if got is None else ""
                break
            item, obs = got
            _, why_not = _by_label(item, obs)
            target = ""
            if item.element is not None and obs.element(item.element) is not None:
                el = obs.element(item.element)
                text = (el.label or el.value)[:40]
                target = f' on {el.role.removeprefix("AX")} "{text}" at {el.center[0]:.0f},{el.center[1]:.0f}'
            elif item.x is not None and item.y is not None:
                target = f" at {item.x:.0f},{item.y:.0f}"
            if sess.control.takeover_pauses and not sess.control.wait_user_idle():
                sess.control.paused.set()  # you kept moving the mouse: taking over, as in a step
                break
            before = self.sample()
            if why_not:
                outcome = f"not done: {why_not}"
            else:
                sess.control.executing.set()
                try:
                    outcome = sess.runner.run(item, obs, sess.brain.profile.coord_scale)
                finally:
                    sess.control.executing.clear()
            last = getattr(sess.runner, "last", None)
            o = last[2] if last else None
            lane = f"{o.lane} lane, {o.method}" if o is not None and o.lane else ""
            t = Tried(item.kind, target, outcome, lane, before)
            tried.append(t)
            done.append(f"[{obs.app}] {friendly(item, obs)} -> {outcome}")
            if t.worked:
                sess.skills._task().actions += 1
                self._watch(t, deadline)
            self._report(len(tried), t)
        seconds = sess.clock() - started
        text = block(tried, first, note)
        sess.record_event({"event": "scout", "stage": "done", "actions": len(tried), "seconds": round(seconds, 2),
                           "note": note, "block": text})
        return text

    def _watch(self, t: Tried, deadline: float) -> None:
        """Sample the window after an action until its watch time is up (or the scout's), recording each change."""
        sess = self.sess
        start = sess.clock()
        end = min(start + WATCH_SECONDS, deadline)
        last = t.before
        while sess.clock() < end and not sess._interrupted():
            sess.sleep(POLL)
            try:
                now = self.sample()
            except Exception:  # noqa: BLE001 - a read that failed: try again
                continue
            change = self._changed(last, now)
            if change is not None:
                change.t = sess.clock() - start
                t.changes.append(change)
                last = now
                if len(t.changes) >= MAX_CHANGES:
                    break
        t.watched = sess.clock() - start

    def _report(self, n: int, t: Tried) -> None:
        sess = self.sess
        how = f"{t.action}{t.target}"
        sess.record_event({"event": "scout", "step": n, "action": t.action, "target": t.target.strip(),
                           "outcome": t.outcome, "lane": t.lane, "watched": round(t.watched, 2),
                           "before": {"texts": t.before.texts[:12], "colors": t.before.colors},
                           "changes": [{"t": round(c.t, 2), "added": c.added[:12], "removed": c.removed[:12],
                                        "colors": c.colors} for c in t.changes],
                           "nothing": t.worked and not t.changes})
        if not t.worked:
            sess.log(f"🔭 try {n}: {how}: not done ({t.outcome})")
        elif not t.changes:
            sess.log(f"🔭 try {n}: {how}: nothing changed in {t.watched:.1f} s")
        for c in t.changes:
            sess.log(f"🔭 try {n}: {how}: {change_line(c)}")
