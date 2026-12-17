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


def score_whack(reports: Reports) -> Score:
    """Judged on the last finished game: it ran to the end and at least half its targets were hit. A level is
    cleared when every target in it was hit; best_level_cleared is the highest such level (0 = none)."""
    ready = _ready(reports)
    per_level, total = int(ready.get("per_level", 5)), int(ready.get("targets", 0))
    game, games = judged_game(reports)
    hits = payloads(game, "hit")
    by_level: dict[int, int] = {}
    windows: dict[int, int] = {}
    for h in hits:
        by_level[h["level"]] = by_level.get(h["level"], 0) + 1
        windows[h["level"]] = h["window_ms"]
    best = max((lvl for lvl, n in by_level.items() if n >= per_level), default=0)
    finished = bool(of_type(game, "done"))
    rts = [float(h["rt_ms"]) for h in hits]
    first = games[0] if games else game
    return {"success": finished and total > 0 and len(hits) * 2 >= total, "metrics": {
        "targets": total, "hits": len(hits), "misses": len(of_type(game, "miss")),
        "wrong_clicks": len(of_type(game, "wrong")), "finished": finished, "best_level_cleared": best,
        "best_window_cleared_ms": windows.get(best),
        "fastest_window_hit_ms": min((h["window_ms"] for h in hits), default=None),
        "median_reaction_ms": _ms(percentile(rts, 0.5)), "games": len(games),
        "first_game_hits": len(of_type(first, "hit")), "first_game_misses": len(of_type(first, "miss")),
    }}


def _catch_counts(game: Reports) -> tuple[int, int]:
    done = payloads(game, "done")
    if done:
        return int(done[-1].get("caught", 0)), int(done[-1].get("missed", 0))
    return len(of_type(game, "catch")), len(of_type(game, "miss"))


def score_catch(reports: Reports) -> Score:
    """Judged on the last finished game: it ran to the end and at least half the objects were caught."""
    game, games = judged_game(reports)
    caught, missed = _catch_counts(game)
    first_caught, first_missed = _catch_counts(games[0]) if games else (caught, missed)
    done = payloads(game, "done")
    total = caught + missed
    ratio = round(caught / total, 3) if total else 0.0
    return {"success": bool(done) and total > 0 and ratio >= 0.5, "metrics": {
        "caught": caught, "missed": missed, "ratio": ratio, "finished": bool(done),
        "key_downs": done[-1].get("key_downs") if done else None, "games": len(games),
        "first_game_caught": first_caught, "first_game_missed": first_missed,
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
    Task("tictactoe", "tictactoe.html", _TTT, 300, score_tictactoe, _first_x_win,
         {"difficulty": "medium", "delay": "300"}, key_metrics=("wins", "games", "seconds_to_first_win")),
    Task("tictactoe-random", "tictactoe.html", _TTT, 300, score_tictactoe, _first_x_win,
         {"difficulty": "random", "delay": "300"}, key_metrics=("wins", "games", "seconds_to_first_win")),
    Task("reaction", "reaction.html",
         "In the Chrome window titled \"Wingman bench: Reaction\", press Start, then click the big button every time "
         "it says GO, as fast as you can, and never while it says Wait, until all {trials} trials are done.",
         180, score_reaction, params={"trials": "10"}, key_metrics=("median_ms", "p90_ms", "false_starts")),
    Task("whack", "whack.html",
         "In the Chrome window titled \"Wingman bench: Whack\", press Start, then keep clicking the square that says "
         "TARGET before it disappears, until the game is over.",
         180, score_whack, key_metrics=("hits", "misses", "best_level_cleared", "median_reaction_ms")),
    Task("catch", "catch.html",
         "In the Chrome window titled \"Wingman bench: Catch\", press Start, then hold the Left and Right arrow keys "
         "to move the green paddle under the falling red squares and catch as many as you can until time is up.",
         300, score_catch, params={"difficulty": "medium", "duration": "30"}, key_metrics=("caught", "missed", "ratio")),
    Task("form", "form.html",
         "In the Chrome window titled \"Wingman bench: Contact form\", fill in the form: full name \"{name}\", email "
         "\"{email}\", plan \"{plan}\", {newsletter_text} the newsletter box, message \"{message}\". Then press Submit.",
         180, score_form, has_type("submit"), expected=form_expected, validate=form_validate,
         key_metrics=("fields_correct", "seconds_to_submit")),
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
