"""Does a routine look for texts that are really on the screen? A deterministic check, no model involved.

Measured with local coder models: programs failed far more often from misreading the screen than from wrong
logic. They filtered for "empty" where elements had no text, waited for "You win" where the page said "X wins",
or read the marks from el.value while they were in el.label. Each of those is visible without running a model:
collect the string literals the program uses to look at the screen, and compare them with the texts the World
actually showed. A repair is then given facts ("you look for 'You win'; the screen showed 'X wins'") rather than
being asked to guess again.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, replace

FIELDS = ("text", "label", "value")
CASE_FOLDS = ("lower", "upper", "casefold", "strip")
MESSAGE_CALLS = ("has_text", "wait_for")
FIND_PARAMS = ("role", "text", "label", "value")  # w.find's positional order
NO_TEXT_WORDS = {"empty", "blank", "none", "null", "nothing"}  # how models name an element with no text


@dataclass(frozen=True)
class Literal:
    text: str
    kind: str     # "message": w.has_text/w.wait_for · "filter": a w.find filter · "compare": compared with a field
    field: str    # "text" | "label" | "value"
    match: str    # "part": a substring is enough · "equal": the whole text
    line: int
    fold: bool = True  # case-insensitive
    role: str = ""     # a w.find filter's role ("" = any): the text must be on an element of that role


def screen_literals(code: str) -> list[Literal]:
    """The string literals a routine compares with what is on screen. Empty strings are structural ("no text")
    and left out. Returns [] for code that does not parse (validation reports that)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    out: list[Literal] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            out += _from_call(node)
        elif isinstance(node, ast.Compare):
            out += _from_compare(node)
    return [l for l in out if l.text]


def _strings(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return [s for e in node.elts for s in _strings(e)]
    return []


def _field(node: ast.AST) -> tuple[str, bool] | None:
    """el.text / el.label / el.value, possibly wrapped in .lower() and friends: (field, case-insensitive)."""
    fold = False
    while (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in CASE_FOLDS
           and not node.args):
        fold = fold or node.func.attr != "strip"
        node = node.func.value
    if isinstance(node, ast.Attribute) and node.attr in FIELDS:
        return node.attr, fold
    return None


def _from_call(node: ast.Call) -> list[Literal]:
    name, line = node.func.attr, node.lineno
    if name in MESSAGE_CALLS and node.args:
        return [Literal(s, "message", "text", "part", line) for s in _strings(node.args[0])]
    if name == "find":
        given = dict(zip(FIND_PARAMS, node.args)) | {k.arg: k.value for k in node.keywords if k.arg}
        roles = _strings(given.get("role", ast.Constant(None)))
        role = roles[0] if len(roles) == 1 else ""
        out = []
        for param in ("text", "label", "value"):
            for s in _strings(given.get(param, ast.Constant(None))):
                out.append(Literal(s, "filter", param, "equal" if param == "value" else "part", line,
                                   fold=param != "value", role=role))
        return out
    if name in ("startswith", "endswith") and node.args:
        field = _field(node.func.value)
        if field:
            return [Literal(s, "compare", field[0], "part", line, field[1]) for s in _strings(node.args[0])]
    return []


def _from_compare(node: ast.Compare) -> list[Literal]:
    out = []
    left = node.left
    for op, right in zip(node.ops, node.comparators):
        lf, rf = _field(left), _field(right)
        if isinstance(op, (ast.Eq, ast.NotEq)):
            for field, other in ((lf, right), (rf, left)):
                if field:
                    out += [Literal(s, "compare", field[0], "equal", node.lineno, field[1]) for s in _strings(other)]
        elif isinstance(op, (ast.In, ast.NotIn)):
            if rf:  # "won" in el.text
                out += [Literal(s, "compare", rf[0], "part", node.lineno, True) for s in _strings(left)]
            elif lf:  # el.text in ("X", "O")
                out += [Literal(s, "compare", lf[0], "equal", node.lineno, lf[1]) for s in _strings(right)]
        left = right
    return out


def _texts(field: str, labels, values) -> list[str]:
    return list(labels) if field == "label" else list(values) if field == "value" else [*labels, *values]


def _role(role: str) -> str:
    return role.strip().lower().removeprefix("ax")


def found(lit: Literal, labels, values, roles: dict | None = None) -> bool:
    """Is the literal's text on screen (where it is looked for: its field, and its role when it has one)?
    roles: role (lowercase, no AX) -> (labels, values) seen on elements of that role."""
    if lit.role and roles is not None:
        labels, values = roles.get(_role(lit.role), ((), ()))
    want = lit.text.lower() if lit.fold else lit.text
    for t in _texts(lit.field, labels, values):
        t = t.lower() if lit.fold else t
        if (want in t) if lit.match == "part" else (t.strip() == want.strip()):
            return True
    return False


@dataclass
class Grounding:
    missing: list[str]   # texts the program looks for that were never on screen
    appeared: list[str]  # texts that were
    hints: list[str]     # found, but in the other field

    def report(self, missing_cap: int = 15, appeared_cap: int = 40) -> str:
        parts = []
        if self.missing:
            parts.append("TEXTS YOUR PROGRAM LOOKS FOR THAT NEVER APPEARED ON SCREEN:\n"
                         + "\n".join(f'- "{t}"' for t in self.missing[:missing_cap]))
        if self.hints:
            parts.append("\n".join(f"- {h}" for h in self.hints))
        if self.appeared and (self.missing or self.hints):
            parts.append("TEXTS THAT DID APPEAR:\n" + ", ".join(f'"{t[:60]}"' for t in self.appeared[:appeared_cap]))
        return "\n\n".join(parts)


def check(code: str, labels, values) -> Grounding:
    """Compare the program's literals with what was seen (labels and values, in the order first seen)."""
    missing, hints = [], []
    for lit in screen_literals(code):
        if found(lit, labels, values):
            continue
        if lit.text.strip("() ").lower() in NO_TEXT_WORDS:
            hint = f'line {lit.line} looks for "{lit.text}": an element that shows nothing has el.text == ""'
            if hint not in hints:
                hints.append(hint)
            continue
        other = "label" if lit.field == "value" else "value" if lit.field == "label" else None
        if other and found(Literal(lit.text, lit.kind, other, lit.match, lit.line, lit.fold), labels, values):
            hint = (f'line {lit.line} reads "{lit.text}" from el.{lit.field}, but it appeared in el.{other}: '
                    "compare el.text instead")
            if hint not in hints:
                hints.append(hint)
        elif lit.text not in missing:
            missing.append(lit.text)
    appeared = list(dict.fromkeys([*labels, *values]))
    return Grounding(missing, appeared, hints)


def precheck(code: str, labels, values, request: str = "", roles: dict | None = None, seen=(),
             observed: str = "") -> list[str]:
    """Problems found before running, only for a program that cannot be grounded at all: NONE of the texts it looks
    for (w.find filters, has_text / wait_for messages, comparisons with el.text) is on the screen now, in the
    request, among `seen` (texts earlier runs in this task saw) or in `observed` (what trying the first actions
    showed). A program for a page that changes state must look for texts of later states that are not on screen
    yet ("Click to start", "Too soon"): when anything it looks for is grounded, the rest are taken as later-state
    texts and it runs; which of them never appeared is reported after the run (check). With `roles`, a filter with
    a role is grounded only by an element of that role. [] when it may run."""
    lits = [l for l in screen_literals(code) if re.search(r"\w", l.text)]
    if not lits:
        return []
    told, known, watched = request.lower(), [str(t) for t in seen], observed.lower()

    def grounded(lit: Literal) -> bool:
        if found(lit, labels, values, roles if lit.kind == "filter" else None) or lit.text.lower() in told:
            return True
        if lit.text.lower() in watched or found(replace(lit, role=""), known, known):
            return True
        return False

    if any(grounded(l) for l in lits):
        return []
    problems = []
    for lit in lits:
        if lit.kind == "filter":
            on = f'role="{lit.role}", ' if lit.role else ""
            problem = f'line {lit.line}: w.find({on}{lit.field}="{lit.text}")'
        elif lit.kind == "message":
            problem = f'line {lit.line}: "{lit.text}"'
        else:
            problem = f'line {lit.line}: el.{lit.field} compared with "{lit.text}"'
        if problem not in problems:
            problems.append(problem)
    return problems


def find_targets(code: str) -> list[dict]:
    """What a routine looks for to act on: the texts of its w.find filters, with their role ("" = any role), once
    each. Messages it waits for are left out (they appear later). For telling, before it runs, whether what it works
    on is on screen."""
    out: list[dict] = []
    for lit in screen_literals(code):
        need = {"text": lit.text.strip(), "role": lit.role}
        if lit.kind == "filter" and re.search(r"\w", lit.text) and need not in out:
            out.append(need)
    return out


def shows(need: dict, role: str, texts) -> bool:
    """An element of `role` showing one of `texts` is what `need` ({"text", "role"}) looks for: the role matches (or
    the need has none) and the text is there as whole words, any case ("X" is not found in "Next")."""
    want = str(need.get("text") or "").strip()
    if not want or (need.get("role") and _role(str(need["role"])) != _role(role)):
        return False
    pattern = re.compile(rf"(?<!\w){re.escape(want)}(?!\w)", re.IGNORECASE)
    return any(t and pattern.search(t) for t in texts)


def unseen_messages(code: str, labels, values, request: str = "") -> list[str]:
    """Texts the program waits for (has_text, wait_for) that are neither on the screen now nor in the request:
    often a guessed wording ("You win" where the page says "X wins"). A warning, not an error: a message that only
    appears later can be legitimate."""
    told, out = request.lower(), []
    shapes = [_shape(t) for t in [*labels, *values]]
    for lit in screen_literals(code):
        if lit.kind != "message" or found(lit, labels, values) or lit.text.lower() in told or lit.text in out:
            continue
        if any(_shape(lit.text) in shape for shape in shapes):
            continue  # same wording, other numbers ("Count 3" while the screen shows "Count 0"): not a guess
        out.append(lit.text)
    return out


def _shape(text: str) -> str:
    return re.sub(r"\d+", "#", text.lower())


# ---------------------------------------------------------------- a repair must use the evidence

GRID_SEARCHES = ("find_color", "count", "box", "centroid", "lowest", "highest")


def _region_of(node: ast.AST, assigned: dict[str, set[str]]) -> frozenset[str]:
    """The regions (each the source of a w.pixels(...) call's arguments, normalised) a grid expression reads: the
    call itself, or every region its variable was assigned from. Empty when it cannot be told."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "pixels":
        return frozenset({_args_source(node)})
    if isinstance(node, ast.Name):
        return frozenset(assigned.get(node.id, ()))
    return frozenset()


def _args_source(call: ast.Call) -> str:
    return ", ".join(ast.unparse(a) for a in call.args)


def pixel_searches(code: str) -> list[tuple[str, frozenset[str], str, int]]:
    """The colour searches a routine makes: (colour key as World.pixel_searches names it, the regions searched, the
    method, line). Only searches whose colour is written literally."""
    from wingman.world import color_key

    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    assigned: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            value = node.value
            if isinstance(value.func, ast.Attribute) and value.func.attr == "pixels":
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assigned.setdefault(target.id, set()).add(_args_source(value))
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in GRID_SEARCHES and node.args):
            continue
        try:
            colors = ast.literal_eval(node.args[0])
            key = color_key(colors)
        except (ValueError, TypeError, SyntaxError, IndexError):
            continue
        out.append((key, _region_of(node.func.value, assigned), node.func.attr, node.lineno))
    return out


def find_key(role=None, text=None, label=None, value=None) -> tuple:
    """How a w.find call is counted (World.find_searches) and compared: role without AX, any case; texts any case
    (value exact)."""
    return (role.strip().lower().removeprefix("ax") if isinstance(role, str) else None,
            text.lower() if isinstance(text, str) else None,
            label.lower() if isinstance(label, str) else None, value if isinstance(value, str) else None)


def find_searches(code: str) -> list[tuple[tuple, str, int]]:
    """The w.find calls a routine makes with only literal arguments: (find_key, how it reads, line)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "find"):
            continue
        given = dict(zip(FIND_PARAMS, node.args)) | {k.arg: k.value for k in node.keywords if k.arg}
        if not given or not all(isinstance(v, ast.Constant) and isinstance(v.value, (str, type(None)))
                                for v in given.values()):
            continue
        values = {k: v.value for k, v in given.items() if k in FIND_PARAMS}
        shown = ", ".join(f'{k}="{v}"' for k, v in values.items() if v is not None)
        out.append((find_key(**values), f"w.find({shown})", node.lineno))
    return out


ACTION_CALLS = ("click", "double_click", "click_at", "key", "key_down", "key_up", "type", "select", "adjust",
                "scroll", "open_url", "open_app")


def actions_before(code: str) -> list[tuple[int, str]]:
    """The program's actions in source order: (line, "kind(target expression)"), e.g. (4, "click_at(cx, cy)")."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr in ACTION_CALLS and isinstance(n.func.value, ast.Name)]
    calls.sort(key=lambda n: (n.lineno, n.col_offset))
    return [(n.lineno, f"{n.func.attr}({', '.join(ast.unparse(a) for a in [*n.args, *n.keywords])})")
            for n in calls]


def _leading(actions: list[tuple[int, str]], line: int) -> tuple[str, ...]:
    return tuple(a for at, a in actions if at < line)


def seen_by_trying(observed: str, color: str = "", text: str = "") -> bool:
    """The scout's block (live/scout.py) shows the colour appearing, or the text added, after one of its actions."""
    for line in observed.splitlines():
        line = line.strip()
        if not line.startswith("+"):
            continue
        if color and "colours now" in line:
            shown = line.split("colours now", 1)[1]
            if re.search(rf"(?<!\w){re.escape(color)} \d+ %", shown, re.IGNORECASE):
                return True
        if text and "added " in line:
            added = line.split("added ", 1)[1].split(";")[0]
            if any(text.lower() in q.lower() for q in re.findall(r'"([^"]*)"', added)):
                return True
    return False


def repeated_empty_searches(new: str, old: str, pixel_tally: dict, find_tally: dict, observed: str = "") -> list[str]:
    """Searches in `new` that matched nothing in the failed run of `old` and that nothing could make match now: the
    same colour(s) in the same region (the same literal or the same expression), or the same w.find filters, AND the
    same actions before it (kind, target expression, order). A search after changed actions may find its thing now
    (the click that starts the test was fixed), and so may one for a colour or text the scout saw appear (`observed`).
    pixel_tally / find_tally: the failed run's counts, key -> [searches, matches]."""
    problems = []
    old_acts, new_acts = actions_before(old), actions_before(new)
    empty = {k: n for k, (n, hit) in pixel_tally.items() if n and not hit}
    if empty:
        before: dict[tuple[str, str], set[tuple]] = {}  # (colour, region) -> the actions before it in `old`
        for key, regions, _, line in pixel_searches(old):
            if key in empty:
                for region in regions:
                    before.setdefault((key, region), set()).add(_leading(old_acts, line))
        for key, regions, method, line in pixel_searches(new):
            names = re.findall(r'"([a-z]+)"', key)
            if key not in empty or (names and all(seen_by_trying(observed, color=c) for c in names)):
                continue
            lead = _leading(new_acts, line)
            same = sorted(r for r in regions if lead in before.get((key, r), set()))
            if same:
                problems.append(f"line {line}: grid.{method}({key}) on w.pixels({same[0]}) after the same actions "
                                f"matched 0 of {empty[key]} times in the last run")
    old_finds: dict[tuple, set[tuple]] = {}
    for key, _, line in find_searches(old):
        old_finds.setdefault(key, set()).add(_leading(old_acts, line))
    for key, shown, line in find_searches(new):
        n, hit = find_tally.get(key, (0, 0))
        if not n or hit or _leading(new_acts, line) not in old_finds.get(key, set()):
            continue
        if any(t and seen_by_trying(observed, text=t) for t in key[1:3]):
            continue
        problems.append(f"line {line}: {shown} after the same actions found nothing in any of its {n} reads in the "
                        "last run")
    return list(dict.fromkeys(problems))
