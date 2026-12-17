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
from dataclasses import dataclass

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


def precheck(code: str, labels, values, request: str = "", roles: dict | None = None) -> list[str]:
    """Problems found before running: w.find filters for texts that are not on the screen now and that the
    request does not mention. With `roles`, a filter with a role must match an element of that role (on the catch
    page, find(role="StaticText", text="Ready") ran because "ready" was somewhere else on screen). Messages
    (has_text, wait_for) are left alone: they may appear later."""
    problems = []
    told = request.lower()
    for lit in screen_literals(code):
        if lit.kind != "filter" or found(lit, labels, values, roles) or lit.text.lower() in told:
            continue
        on = f'role="{lit.role}", ' if lit.role else ""
        problem = f'line {lit.line}: w.find({on}{lit.field}="{lit.text}") matches nothing on the screen now'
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
