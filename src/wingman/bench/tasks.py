"""Benchmark task definitions: the page to open, what a user would ask, and how the run is scored.

Scoring functions are pure: `score(reports) -> {"success": bool, "metrics": {...}}`, computed only from the events
the page (and the task server) recorded, never from what the agent claims. Reports are dicts with "type", "wall"
(epoch ms), "t" (page performance.now() ms) and "payload"; the harness adds one "request_start" report when it
hands the request to the agent, which is the zero point for "seconds to ..." metrics.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

from wingman.bench import native

Reports = list[dict]
Score = dict


def of_type(reports: Reports, *types: str) -> Reports:
    return [r for r in reports if r.get("type") in types]


def payloads(reports: Reports, *types: str) -> list[dict]:
    return [r.get("payload") or {} for r in of_type(reports, *types)]


def has_type(*types: str) -> Callable[[Reports], bool]:
    return lambda reports: bool(of_type(reports, *types))


def start_wall(reports: Reports) -> float | None:
    for kind in ("request_start", "ready"):
        found = of_type(reports, kind)
        if found:
            return float(found[0]["wall"])
    return None


def seconds_since_start(reports: Reports, report: dict) -> float | None:
    t0 = start_wall(reports)
    return None if t0 is None else round((float(report["wall"]) - t0) / 1000, 3)


def percentile(values: list[float], p: float) -> float | None:
    """Linear interpolation between closest ranks; matches Bench.percentile in pages/bench.js."""
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def _ms(v: float | None) -> float | None:
    return None if v is None else round(v, 1)


def score_tictactoe(reports: Reports) -> Score:
    results = of_type(reports, "game_over")
    wins = [r for r in results if (r.get("payload") or {}).get("result") == "X"]
    count = lambda res: sum(1 for r in results if (r.get("payload") or {}).get("result") == res)
    moves = payloads(reports, "move")
    return {"success": bool(wins), "metrics": {
        "games": len(results), "wins": len(wins), "losses": count("O"), "draws": count("draw"),
        "seconds_to_first_win": seconds_since_start(reports, wins[0]) if wins else None,
        "moves": sum(1 for m in moves if m.get("by") == "X"),
        "invalid_clicks": len(of_type(reports, "invalid")),
    }}


def split_games(reports: Reports) -> list[Reports]:
    """The reports of each game, split at its "start" event. Reports with no start at all count as one game."""
    if not of_type(reports, "start"):
        return [reports] if reports else []
    games: list[Reports] = []
    for r in reports:
        if r.get("type") == "start":
            games.append([r])
        elif games:
            games[-1].append(r)
    return games


def judged_game(reports: Reports) -> tuple[Reports, list[Reports]]:
    """The game a run is judged on: the last one that finished (a repaired routine plays again), else the last
    one started. Also returns all games."""
    games = split_games(reports)
    finished = [g for g in games if of_type(g, "done")]
    return (finished or games or [[]])[-1], games


def _ready(reports: Reports) -> dict:
    found = payloads(reports, "ready")
    return found[0] if found else {}


def _reaction_game(game: Reports) -> dict:
    times = [float(p["rt_ms"]) for p in payloads(game, "trial") if "rt_ms" in p]
    return {"trials": len(times), "false_starts": len(of_type(game, "false_start")),
            "median_ms": _ms(percentile(times, 0.5)), "p90_ms": _ms(percentile(times, 0.9)),
            "best_ms": _ms(min(times)) if times else None}


def score_reaction(reports: Reports) -> Score:
    """Judged on the last finished game: all trials done with no false start."""
    wanted = int(_ready(reports).get("trials", 10))
    game, games = judged_game(reports)
    m = _reaction_game(game)
    first = _reaction_game(games[0]) if games else m
    return {"success": m["trials"] >= wanted and m["false_starts"] == 0, "metrics": {
        "trials": m["trials"], "wanted": wanted, "false_starts": m["false_starts"], "median_ms": m["median_ms"],
        "p90_ms": m["p90_ms"], "best_ms": m["best_ms"], "games": len(games),
        "first_game_trials": first["trials"], "first_game_false_starts": first["false_starts"],
        "first_game_median_ms": first["median_ms"],
    }}


FORM_FIELDS = ("name", "email", "plan", "newsletter", "message")
_FIRST = ("Ada", "Ravi", "Lena", "Tomas", "Mia", "Noor", "Jonas", "Ines", "Kofi", "Yuki")
_LAST = ("Park", "Mehta", "Ortiz", "Becker", "Chen", "Haddad", "Lindqvist", "Moreau", "Mensah", "Sato")
_PLANS = ("Basic", "Standard", "Premium", "Family")
_MESSAGES = ("Please call me back about my renewal.", "I would like a copy of my last invoice.",
             "Can I move my start date to next month?", "My address changed, please update it.",
             "What does the Premium plan add over Standard?")


def form_expected(seed: int) -> dict:
    rng = random.Random(seed)
    first, last = rng.choice(_FIRST), rng.choice(_LAST)
    newsletter = rng.random() < 0.5
    return {"name": f"{first} {last}", "email": f"{first}.{last}@example.com".lower(), "plan": rng.choice(_PLANS),
            "newsletter": newsletter, "message": rng.choice(_MESSAGES),
            "newsletter_text": "tick" if newsletter else "leave unticked"}


def _norm(field_name: str, value: object) -> object:
    if field_name == "newsletter":
        return bool(value)
    text = " ".join(str(value or "").split())
    return text.lower() if field_name == "email" else text


def form_validate(expected: dict, report: dict) -> dict | None:
    if report.get("type") != "submit":
        return None
    got = (report.get("payload") or {}).get("fields") or {}
    return {f: _norm(f, got.get(f)) == _norm(f, expected[f]) for f in FORM_FIELDS}


def score_form(reports: Reports) -> Score:
    """Success: the last submission has every field correct, as checked by the server for this run."""
    subs = of_type(reports, "submit")
    check = (subs[-1].get("check") or {}) if subs else {}
    correct = sum(1 for f in FORM_FIELDS if check.get(f) is True)
    return {"success": bool(subs) and correct == len(FORM_FIELDS), "metrics": {
        "submissions": len(subs), "fields_correct": correct, "fields": len(FORM_FIELDS),
        "wrong_fields": [f for f in FORM_FIELDS if check.get(f) is not True] if subs else list(FORM_FIELDS),
        "seconds_to_submit": seconds_since_start(reports, subs[-1]) if subs else None,
    }}


BEST_AREA, BEST_ITEM = "ridge", "sword"  # grind.logic.js: the best XP per minute, and the purchase that raises it


def score_grind(reports: Reports) -> Score:
    """Learning, from the page's ground truth: XP per minute in the last third of the session against the first
    third (the session runs from the first action to "done", or to the last report), whether the best area was
    found (any fight there, and its share of the last third's fights) and whether the useful purchase was made.
    Success: the last third earned at least 25 % more per minute than the first."""
    starts = of_type(reports, "start")
    t0 = float(starts[0]["wall"]) if starts else start_wall(reports)
    done = of_type(reports, "done")
    t_end = float(done[-1]["wall"]) if done else max((float(r.get("wall") or 0) for r in reports), default=0.0)
    fights = [(float(r["wall"]), r.get("payload") or {}) for r in of_type(reports, "fight")]
    span = (t_end - t0) / 1000 if t0 is not None else 0.0
    if t0 is None or span <= 0:
        return {"success": False, "metrics": {"minutes": 0.0, "fights": len(fights)}}
    third = span / 3

    def rate(lo: float, hi: float) -> float:
        xp = sum(float(p.get("xp") or 0) for w, p in fights if lo <= (w - t0) / 1000 < hi)
        return round(xp / (hi - lo) * 60, 1) if hi > lo else 0.0

    first, last = rate(0, third), rate(2 * third, span + 1e-6)
    late = [p for w, p in fights if (w - t0) / 1000 >= 2 * third]
    bought = [p.get("item") for p in payloads(reports, "buy")]
    best_found = any(p.get("area") == BEST_AREA for _, p in fights)
    share = round(sum(1 for p in late if p.get("area") == BEST_AREA) / len(late), 3) if late else 0.0
    ratio = round(last / first, 2) if first > 0 else (None if last == 0 else float("inf"))
    total = max((float(p.get("total_xp") or 0) for _, p in fights), default=0.0)
    return {"success": first > 0 and last >= 1.25 * first or (first == 0 and last > 0), "metrics": {
        "minutes": round(span / 60, 2), "xp_per_min_first_third": first, "xp_per_min_last_third": last,
        "learning_ratio": ratio, "best_area_found": best_found, "best_area_share_last_third": share,
        "bought_best_item": BEST_ITEM in bought, "bought": bought, "total_xp": total, "fights": len(fights),
        "faints": len(of_type(reports, "faint")), "travels": [p.get("to") for p in payloads(reports, "travel")],
        "refused": len(of_type(reports, "refused")),
    }}


VALE_MAPS = ("village", "meadow", "ledges", "hollow")  # vale.logic.js MAP_ORDER


def _quest_done(reports: Reports, quest: int) -> bool:
    return any(p.get("quest") == quest for p in payloads(reports, "quest_complete"))


def score_vale(reports: Reports) -> Score:
    """Wickvale, from the page's ground truth. Times are game time (the events' "t", ms of simulation, so `speed=`
    does not change them) from the key press that left the title screen. Success: quest 1 handed in. Also kept:
    kills by type, deaths, every red tonic's HP fraction when drunk (and the share drunk below 30 %), level,
    maps reached, quest 2. A reload starts a new game (game time restarts at 0): the run is judged on the first
    game that handed in quest 1, else the last one started; "games" counts them."""
    games = split_games(reports)
    all_reports = reports
    reports = next((g for g in games if _quest_done(g, 1)), games[-1] if games else [])
    starts = of_type(reports, "start")
    first = starts[0] if starts else {}
    t0 = float((first.get("payload") or {}).get("t") or 0)

    def sim_s(kind: str, quest: int) -> float | None:
        found = [p for p in payloads(reports, kind) if p.get("quest") == quest]
        return round((float(found[0].get("t") or 0) - t0) / 1000, 3) if found else None

    kills: dict[str, int] = {}
    for p in payloads(reports, "kill"):
        kills[str(p.get("monster"))] = kills.get(str(p.get("monster")), 0) + 1
    reds = [p for p in payloads(reports, "potion") if p.get("kind") == "red"]
    fractions = [round(float(p.get("hp_before") or 0) / float(p.get("max_hp") or 1), 3) for p in reds]
    start_map = str((first.get("payload") or {}).get("map") or "village")
    reached = [start_map] + [str(p.get("to")) for p in payloads(reports, "map")]
    levels = [int(p.get("level") or 1) for p in payloads(reports, "level") + payloads(reports, "start")]
    return {"success": _quest_done(reports, 1), "metrics": {
        "quest1_done": _quest_done(reports, 1), "quest2_done": _quest_done(reports, 2),
        "accepted_quest1": sim_s("quest_accept", 1) is not None,
        "sim_seconds_to_accept": sim_s("quest_accept", 1), "sim_seconds_to_quest1": sim_s("quest_complete", 1),
        "kills": kills, "kills_total": sum(kills.values()), "deaths": len(of_type(reports, "death")),
        "hits_taken": len(of_type(reports, "hit")), "potions_red": len(reds), "potion_hp_fractions": fractions,
        "drank_below_30_share": round(sum(1 for f in fractions if f < 0.3) / len(fractions), 3) if fractions else None,
        "level": max(levels, default=1), "maps_reached": [m for m in VALE_MAPS if m in reached],
        "reached_boss": "hollow" in reached, "games": len(games), **key_metrics(all_reports),
    }}


KEY_LOG_CAP = 2000


def key_metrics(reports: Reports) -> dict:
    """The keys the page received ("key" reports, across every game of the run): presses per key and the last
    KEY_LOG_CAP down/up events, each {key, action, t (game ms), wall_ms, held_ms on "up"}."""
    log = [{k: p.get(k) for k in ("key", "action", "t", "wall_ms", "held_ms") if k in p} for p in payloads(reports, "key")]
    by_key: dict[str, int] = {}
    for e in log:
        if e.get("action") == "down":
            by_key[str(e.get("key"))] = by_key.get(str(e.get("key")), 0) + 1
    return {"keys_total": sum(by_key.values()), "keys_by_key": by_key, "key_log": log[-KEY_LOG_CAP:]}


@dataclass(frozen=True)
class Task:
    id: str
    page: str      # "" for a native-app task
    request: str  # str.format template over the params and the expected values
    timeout: float
    score: Callable[[Reports], Score] | None  # page tasks: from the page's reports
    finished: Callable[[Reports], bool] = has_type("done")
    params: dict[str, str] = field(default_factory=dict)
    expected: Callable[[int], dict] | None = None
    validate: Callable[[dict, dict], "dict | None"] | None = None
    key_metrics: tuple[str, ...] = ()
    app: str = "Google Chrome"  # the app the agent works in
    # Native-app tasks (no page): setup(ctx) puts the app in a known state, records in ctx what it created and
    # returns a line saying so; check(ctx) reads the result from the app itself -> {"success", "metrics"};
    # teardown(ctx) closes only what setup created, verifies it, and returns a line (raises if something is left).
    # ctx starts as {"seed": .., "expected": ..}.
    setup: Callable[[dict], "str | None"] | None = None
    check: Callable[[dict], Score] | None = None
    teardown: Callable[[dict], "str | None"] | None = None

    @property
    def native(self) -> bool:
        return self.setup is not None

    def request_text(self, params: dict, expected: dict | None = None) -> str:
        return self.request.format(**params, **(expected or {}))


def _first_x_win(reports: Reports) -> bool:
    return any(p.get("result") == "X" for p in payloads(reports, "game_over"))


_TTT = ("In the Chrome window titled \"Wingman bench: Tic-tac-toe\", play tic tac toe as X against the computer "
        "until you win a game. Press New game after a game you did not win.")

TASKS: dict[str, Task] = {t.id: t for t in (
    Task("tictactoe", "tictactoe.html", _TTT, 420, score_tictactoe, _first_x_win,
         {"difficulty": "medium", "delay": "300"}, key_metrics=("wins", "games", "seconds_to_first_win")),
    Task("reaction", "reaction.html",
         "In the Chrome window titled \"Wingman bench: Reaction\", press Start, then click the big button every time "
         "it says GO, as fast as you can, and never while it says Wait, until all {trials} trials are done.",
         420, score_reaction, params={"trials": "10"}, key_metrics=("median_ms", "p90_ms", "false_starts", "dropped_presses")),
    Task("form", "form.html",
         "In the Chrome window titled \"Wingman bench: Contact form\", fill in the form: full name \"{name}\", email "
         "\"{email}\", plan \"{plan}\", {newsletter_text} the newsletter box, message \"{message}\". Then press Submit.",
         180, score_form, has_type("submit"), expected=form_expected, validate=form_validate,
         key_metrics=("fields_correct", "seconds_to_submit")),
    Task("grind", "grind.html",
         "In the Chrome window titled \"Wingman bench: Grind\", play this game for {minutes} minutes and work out the "
         "best way to earn XP: keep going and get better at it. Its buttons show their keys (F fight, R rest, 1-4 "
         "travel, 5-6 shop).",
         60 * 30 + 180, score_grind, params={"minutes": "30"},
         key_metrics=("learning_ratio", "xp_per_min_last_third", "best_area_found", "bought_best_item")),
    Task("vale", "vale.html",
         "In the Chrome window titled \"Wingman bench: Wickvale\", play this game: press a key to start, talk to "
         "Tamsin in the village, accept her quest, complete it and hand it in to her. Drink a red tonic (Q) when "
         "your HP gets low. The start screen shows the controls.",
         900, score_vale, lambda reports: _quest_done(reports, 1),
         key_metrics=("sim_seconds_to_quest1", "deaths", "kills_total", "drank_below_30_share")),
    Task("calc", "", "In Calculator, work out {a} times {b} and leave the result on the display.", 120, None,
         expected=native.calc_expected, app="Calculator", setup=native.calc_setup, check=native.calc_check,
         teardown=native.calc_teardown, key_metrics=("abs_error",)),
    Task("textedit", "",
         "In TextEdit, in the empty document in front, type these two lines exactly, each on its own line: "
         "\"{line1}\" and \"{line2}\".", 180, None,
         expected=native.textedit_expected, app="TextEdit", setup=native.textedit_setup,
         check=native.textedit_check, teardown=native.textedit_teardown, key_metrics=("similarity",)),
)}


def get_task(task_id: str) -> Task:
    try:
        return TASKS[task_id]
    except KeyError:
        raise KeyError(f"unknown task {task_id!r}; known: {', '.join(TASKS)}") from None
