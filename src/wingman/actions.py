"""The action vocabulary the model speaks, and a forgiving parser for model output."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

POINTER_KINDS = {"click", "double_click", "right_click"}
KINDS = POINTER_KINDS | {"type", "key", "scroll", "select", "open_app", "open_url", "wait", "done", "ask_user"}
# Only skills use these (through the World); a model's reply never contains them.
SKILL_KINDS = {"adjust", "key_down", "key_up", "click_at"}


MAX_HOLD = 3.0  # seconds a step may hold a key down ({"action": "key", "keys": "right", "hold": 0.5})


class ActionParseError(ValueError):
    pass


@dataclass
class Action:
    kind: str
    thought: str = ""
    element: int | None = None
    x: float | None = None
    y: float | None = None
    text: str | None = None
    keys: str | None = None
    dy: int | None = None
    app: str | None = None
    url: str | None = None
    seconds: float | None = None
    summary: str | None = None
    success: bool = True
    question: str | None = None
    risky: bool = False
    button: str = "left"  # click_at
    count: int = 1        # click_at: 2 = double click
    append: bool = False  # for type: add to the field's text instead of replacing it
    label: str = ""       # the target's text as the model read it: checked against the element number

    @property
    def targets_screen(self) -> bool:
        return self.element is not None or (self.x is not None and self.y is not None)

    def describe(self) -> str:
        parts = {
            "click": lambda: f"click {self._target()}",
            "double_click": lambda: f"double-click {self._target()}",
            "right_click": lambda: f"right-click {self._target()}",
            "type": lambda: f"{'append' if self.append else 'type'} {self.text!r}"
                            + (f" into {self._target()}" if self.targets_screen else ""),
            "key": lambda: f"press {self.keys}" + (f" for {self.seconds:g}s" if self.seconds else ""),
            "select": lambda: f"choose {self.text!r} in {self._target()}",
            "adjust": lambda: f"adjust {self._target()} by {self.dy}",
            "key_down": lambda: f"hold {self.keys}",
            "click_at": lambda: f"{'double-' if self.count == 2 else ''}click at ({self.x:.0f}, {self.y:.0f})",
            "key_up": lambda: f"release {self.keys}",
            "scroll": lambda: f"scroll {self.dy}" + (f" at {self._target()}" if self.targets_screen else ""),
            "open_app": lambda: f"open app {self.app}",
            "open_url": lambda: f"open {self.url}",
            "wait": lambda: f"wait {self.seconds}s",
            "done": lambda: f"done ({'success' if self.success else 'failed'}): {self.summary}",
            "ask_user": lambda: f"ask: {self.question}",
        }
        return parts[self.kind]()

    def _target(self) -> str:
        if self.element is not None:
            return f"element [{self.element}]"
        return f"({self.x:.0f}, {self.y:.0f})"

    def to_dict(self) -> dict:
        d = {k: v for k, v in asdict(self).items() if v not in (None, "", False) or k == "kind"}
        if self.kind != "click_at":
            d.pop("button", None), d.pop("count", None)
        return d


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def _extract_json(raw: str) -> dict:
    text = _FENCE.sub("", raw.strip())
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    start = text.find("{")
    if start < 0:
        raise ActionParseError("no JSON object found in the reply")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : i + 1])
                except json.JSONDecodeError as e:
                    raise ActionParseError(f"invalid JSON: {e}") from None
    raise ActionParseError("unterminated JSON object")


def _num(value, name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ActionParseError(f"{name} must be a number, got {value!r}") from None


def _flatten(data: dict) -> dict:
    """Small models often nest: {"action": {"click": {"element": 4}}}, {"action": {"type": "click", ...}}
    or {"click": {"element": 4}}. Normalise all of them to the flat shape."""
    action = data.get("action", data.get("kind"))
    if isinstance(action, dict):
        rest = {k: v for k, v in data.items() if k not in ("action", "kind")}
        if len(action) == 1 and next(iter(action)) in KINDS:
            kind, fields = next(iter(action.items()))
            return {**rest, **(fields if isinstance(fields, dict) else {}), "action": kind}
        inner = action.get("action") or action.get("type") or action.get("name")
        if inner in KINDS:
            return {**rest, **{k: v for k, v in action.items() if k not in ("action", "type", "name")}, "action": inner}
    if action is None:
        nested = [k for k in data if k in KINDS]
        if len(nested) == 1:
            k = nested[0]
            fields = data[k] if isinstance(data[k], dict) else {}
            return {**{x: v for x, v in data.items() if x != k}, **fields, "action": k}
    return data


def parse_action(raw: str) -> Action:
    data = _flatten(_extract_json(raw))
    kind = str(data.get("action") or data.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise ActionParseError(f"'action' must be one of {sorted(KINDS)}, got {kind!r}")

    a = Action(kind=kind, thought=str(data.get("thought", "")), risky=bool(data.get("risky", False)))

    if data.get("element") is not None:
        element = data["element"]
        if isinstance(element, list):  # [6]: one element, written as a list
            if len(element) != 1:
                raise ActionParseError(f'"element" must be one number, got {element}: one element per action')
            element = element[0]
        a.element = int(_num(element, "element"))
    if data.get("x") is not None or data.get("y") is not None:
        a.x, a.y = _num(data.get("x"), "x"), _num(data.get("y"), "y")
    if isinstance(data.get("label"), (str, int, float)) and str(data["label"]).strip():
        a.label = str(data["label"]).strip()

    if kind in POINTER_KINDS and not a.targets_screen and not a.label:
        raise ActionParseError(f"{kind} needs 'element' or both 'x' and 'y'")
    if kind == "type":
        if not isinstance(data.get("text"), str) or data["text"] == "":
            raise ActionParseError("type needs a non-empty 'text'")
        a.text = data["text"]
        a.append = data.get("append") is True
    elif kind == "select":
        if (a.element is None and not a.label) or not isinstance(data.get("text"), str) or not data["text"].strip():
            raise ActionParseError('select needs "label" (or "element") and the option\'s "text"')
        a.text = data["text"]
    elif kind == "key":
        if not data.get("keys"):
            raise ActionParseError("key needs 'keys', e.g. \"cmd+l\" or \"return\"")
        a.keys = str(data["keys"]).strip().lower()
        if data.get("hold") is not None:  # hold the key down this long (a game character walking)
            a.seconds = max(0.05, min(_num(data["hold"], "hold"), MAX_HOLD))
    elif kind == "scroll":
        a.dy = int(_num(data.get("dy", 0), "dy"))
        if a.dy == 0:
            raise ActionParseError("scroll needs a non-zero 'dy' (negative = down)")
    elif kind == "open_app":
        if not data.get("app"):
            raise ActionParseError("open_app needs 'app'")
        a.app = str(data["app"])
    elif kind == "open_url":
        if not data.get("url"):
            raise ActionParseError("open_url needs 'url'")
        a.url = str(data["url"])
    elif kind == "wait":
        a.seconds = max(0.0, min(_num(data.get("seconds", 1), "seconds"), 30.0))
    elif kind == "done":
        a.summary = str(data.get("summary", ""))
        a.success = bool(data.get("success", True))
    elif kind == "ask_user":
        if not data.get("question"):
            raise ActionParseError("ask_user needs 'question'")
        a.question = str(data["question"])
    return a
