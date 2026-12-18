"""The push-to-talk trigger: a modifier (right Option), an ordinary key (F13) or an extra mouse button (Mouse 5).

Config / prefs accept a preset name ("right_option", "f13", "mouse5") or "key:<keycode>", "modifier:<keycode>",
"mouse:<button>" (CG button numbers: 2 = middle, 3 = Mouse 4, 4 = Mouse 5).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from wingman.executor import KEYCODES

# Device-specific modifier masks (NX_DEVICE*KEYMASK), so the left and right keys can be told apart.
MODIFIER_MASKS = {59: 0x01, 56: 0x02, 60: 0x04, 55: 0x08, 54: 0x10, 58: 0x20, 61: 0x40, 62: 0x2000, 63: 0x800000}
MODIFIER_NAMES = {59: "Left ⌃", 56: "Left ⇧", 60: "Right ⇧", 55: "Left ⌘", 54: "Right ⌘", 58: "Left ⌥",
                  61: "Right ⌥", 62: "Right ⌃", 63: "fn"}
EXTRA_KEYS = {105: "F13", 107: "F14", 113: "F15", 106: "F16", 64: "F17", 79: "F18", 80: "F19", 90: "F20"}
KEY_NAMES = {**{code: name.upper() if len(name) > 1 and name.startswith("f") else name.title()
                for name, code in KEYCODES.items()}, **EXTRA_KEYS}


@dataclass(frozen=True)
class TalkKey:
    kind: str  # "modifier" | "key" | "mouse"
    code: int

    @property
    def label(self) -> str:
        if self.kind == "modifier":
            return MODIFIER_NAMES.get(self.code, f"Modifier {self.code}")
        if self.kind == "mouse":
            return {2: "Middle mouse"}.get(self.code, f"Mouse {self.code + 1}")
        return KEY_NAMES.get(self.code, f"Key {self.code}")

    def to_str(self) -> str:
        return f"{self.kind}:{self.code}"

    def to_dict(self) -> dict:
        return asdict(self)


PRESETS = {
    "right_option": TalkKey("modifier", 61),
    "f13": TalkKey("key", 105),
    "mouse4": TalkKey("mouse", 3),
    "mouse5": TalkKey("mouse", 4),
}
TALK_PRESETS = [("Right ⌥", "right_option"), ("F13", "f13"), ("Mouse 4", "mouse4"), ("Mouse 5", "mouse5")]  # Settings


def parse_talk_key(spec: str) -> TalkKey:
    spec = spec.strip().lower()
    if spec in PRESETS:
        return PRESETS[spec]
    kind, _, code = spec.partition(":")
    if kind in ("key", "modifier", "mouse") and code.isdigit():
        key = TalkKey(kind, int(code))
        if kind == "modifier" and key.code not in MODIFIER_MASKS:
            raise ValueError(f"keycode {code} is not a modifier key")
        return key
    raise ValueError(f"talk key must be one of {sorted(PRESETS)} or key:/modifier:/mouse:<number>, got {spec!r}")
