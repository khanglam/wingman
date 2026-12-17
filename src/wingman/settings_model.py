"""What the Settings window shows and does, with no AppKit in it (settings_window.py only draws it).

Models: one choice per role, listing the model profiles from the config file, the local Ollama models found on this
Mac (with their size, and a hint when they can see images), and for the Advisor the cloud providers. A choice is a
profile name, or "ollama:<model>" for a local model that no profile names (registered as a profile at use).
Keys: one row per cloud provider, stored in the Keychain (wingman.secrets), never shown again once saved.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from wingman import secrets
from wingman.config import ModelProfile, Settings

ROLES = [  # (role, title, what it does)
    ("reactive", "Everyday brain", "Decides each step while it watches the screen."),
    ("deliberate", "Careful brain", "Decides how to approach a task when needed, checks it is done, gives a "
                                    "second opinion."),
    ("coder", "Coder", "Writes and repairs the small programs (routines) for timed tasks."),
    ("advisor", "Advisor", "A stronger cloud model, asked when Wingman is stuck."),
]
ROLE_SETTING = {"reactive": "live_model", "deliberate": "deliberate_model", "coder": "coder_model"}
PROVIDER_OF_PROFILE = {"anthropic": "anthropic"}  # profile provider -> key provider (openai below, by base_url)
KEY_PROVIDER_BY_ENV = {p.env: p.id for p in secrets.PROVIDERS.values()}
VISION_HINTS = ("vl", "vision", "llava", "clip", "mllama", "gemma3", "qwen4", "minicpm-v", "moondream")
CURSOR_LABELS = [("fallback", "When nothing else works"), ("never", "Never")]
ADVISOR_WHEN_LABELS = [("auto", "Automatically when stuck"), ("ask", "Ask me first"), ("never", "Never")]
ADVISOR_VIEW_LABELS = [("screen", "Whole screen"), ("window", "Only the window being worked in")]
CONFIRM_LABELS = [("risky", "Risky actions only"), ("all", "Every action"), ("never", "Never")]
UI_LABELS = [("popover", "Menu-bar panel"), ("pill", "Slim pill")]


@dataclass
class LocalModel:
    name: str
    size: int          # bytes
    vision: bool       # a hint from its name and families, not a promise


@dataclass
class ModelOption:
    value: str         # what is stored: a profile name, "ollama:<model>", or for the Advisor "provider:model"
    label: str         # what the menu shows
    key_provider: str = ""   # the secrets provider whose key it needs ("" = none)

    def needs_key(self) -> bool:
        return bool(self.key_provider)


def size_text(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def local_ollama_models(base_url: str = "http://localhost:11434", get: Callable | None = None) -> list[LocalModel]:
    """The models pulled into the local Ollama (GET /api/tags, read-only), or [] when Ollama is not running."""
    try:
        if get is None:
            import httpx

            def get(url):
                return httpx.get(url, timeout=2.0).json()
        data = get(base_url.rstrip("/") + "/api/tags")
    except Exception:  # noqa: BLE001 - Ollama not running: nothing local to list
        return []
    out = []
    for m in data.get("models", []) if isinstance(data, dict) else []:
        name = str(m.get("name") or m.get("model") or "")
        if not name:
            continue
        details = m.get("details") or {}
        words = " ".join([name, *[str(f) for f in details.get("families") or []]]).lower()
        out.append(LocalModel(name, int(m.get("size") or 0), any(h in words for h in VISION_HINTS)))
    return sorted(out, key=lambda x: x.name)


def key_provider(profile: ModelProfile) -> str:
    """The secrets provider a profile's key comes from ("" when it needs none)."""
    if profile.api_key_env in KEY_PROVIDER_BY_ENV:
        return KEY_PROVIDER_BY_ENV[profile.api_key_env]
    if profile.provider == "anthropic":
        return "anthropic"
    if profile.provider == "openai" and profile.api_key_env:
        return "openrouter" if "openrouter.ai" in profile.base_url else "openai"
    if profile.provider == "ollama" and "ollama.com" in profile.base_url:
        return "ollama-cloud"
    return ""


def profile_for(s: Settings, value: str) -> ModelProfile | None:
    """The profile a role choice names, registering "ollama:<model>" as a profile on first use."""
    if not value:
        return None
    if value in s.models:
        return s.models[value]
    if value.startswith("ollama:"):
        model = value.split(":", 1)[1]
        vision = any(h in model.lower() for h in VISION_HINTS)
        s.models[value] = ModelProfile(name=value, provider="ollama", model=model, vision=vision)
        return s.models[value]
    return None


def apply_role_prefs(s: Settings, prefs) -> list[str]:
    """Put the roles chosen in Settings into `s` (before the brains are made). Returns notes for choices that no
    longer exist (a profile removed from the config file): those roles keep the config file's choice."""
    notes = []
    for role, attr in ROLE_SETTING.items():
        value = getattr(prefs, attr, None)
        if not value:
            continue
        if profile_for(s, value) is None:
            notes.append(f"{dict((r, t) for r, t, _ in ROLES)[role]}: {value} is no longer available; using "
                         f"{getattr(s, attr)}")
            continue
        setattr(s, attr, value)
    return notes


def current_role(s: Settings, role: str) -> str:
    return getattr(s, ROLE_SETTING[role]) or (s.deliberate_model if role == "coder" else "")


def role_options(s: Settings, role: str, local: list[LocalModel]) -> list[ModelOption]:
    """The choices for one of the three local-capable roles: config profiles first, then local Ollama models that
    no profile already names."""
    out = []
    for name, p in sorted(s.models.items()):
        if p.provider == "mlx-omni" and role != "reactive":
            continue
        if name.startswith("ollama:"):
            continue  # listed below with its size
        where = {"ollama": "local", "mlx-omni": "local, hears audio"}.get(p.provider, "cloud")
        if p.provider == "ollama" and "ollama.com" in p.base_url:
            where = "cloud"
        elif p.provider == "ollama":
            pulled = next((m for m in local if m.name in (p.model, f"{p.model}:latest")), None)
            where = f"local, {size_text(pulled.size)}" if pulled else ("local" if not local else "local, not pulled")
        seen = ", sees images" if p.vision and p.provider != "mlx-omni" else ""
        out.append(ModelOption(name, f"{name} ({where}{seen})", key_provider(p)))
    named = {p.model for p in s.models.values() if p.provider == "ollama"}
    for m in local:
        if m.name in named or m.name.removesuffix(":latest") in named:
            continue
        hint = ", sees images" if m.vision else ""
        out.append(ModelOption(f"ollama:{m.name}", f"{m.name} (local, {size_text(m.size)}{hint})"))
    return out


def advisor_defaults() -> dict[str, str]:
    """{provider: model id} from the advisor engine, or {} when it is not available yet."""
    try:
        from wingman import advisor  # noqa: PLC0415 - optional until the advisor ships

        return dict(getattr(advisor, "DEFAULT_MODELS", {}) or {})
    except Exception:  # noqa: BLE001
        return {}


def advisor_options(current: str = "", defaults: dict[str, str] | None = None) -> list[ModelOption]:
    """The Advisor's choices: cloud only, one per provider (its default model), plus the current choice if it is a
    model of your own. The first entry is "None"."""
    defaults = advisor_defaults() if defaults is None else defaults
    out = [ModelOption("", "None")]
    for p in secrets.PROVIDERS.values():
        model = defaults.get(p.id, "")
        value = f"{p.id}:{model}" if model else p.id
        out.append(ModelOption(value, f"{p.label} — {model}" if model else f"{p.label} (its default model)", p.id))
    if current and all(o.value != current for o in out):
        provider = current.split(":", 1)[0]
        label = secrets.PROVIDERS[provider].label if provider in secrets.PROVIDERS else provider
        out.append(ModelOption(current, f"{label} — {current.split(':', 1)[1] if ':' in current else 'default'}",
                               provider if provider in secrets.PROVIDERS else ""))
    return out


def key_status(provider: str, source: Callable[[str], str | None] = secrets.source) -> str:
    where = source(provider)
    if where == "keychain":
        return "Saved in Keychain"
    if where == "env":
        return f"From the {secrets.PROVIDERS[provider].env} environment variable"
    return "Not set"


def key_note(option: ModelOption, source: Callable[[str], str | None] = secrets.source) -> str:
    """The line under a model choice: where it runs and whether its key is there."""
    if not option.needs_key():
        return "Runs on this Mac. Nothing leaves it." if option.value else ""
    label = secrets.PROVIDERS[option.key_provider].label
    if source(option.key_provider):
        return f"Uses your {label} key (saved)."
    return f"Needs an API key from {label}: add it in the API keys tab."


def leaves_the_mac(enabled: bool, when: str, view: str, option: ModelOption | None) -> str:
    """The plain statement of what is sent when the Advisor is used."""
    if not enabled or when == "never" or option is None or not option.value:
        return "The advisor is off: nothing is sent anywhere."
    who = secrets.PROVIDERS[option.key_provider].label if option.key_provider else "the provider"
    seen = "a screenshot of your whole screen" if view == "screen" else \
        "a screenshot of only the window it is working in"
    ask = " It asks you before each time." if when == "ask" else ""
    return (f"When it is used, {seen}, the text of the window it works in, your request, what was tried and the "
            f"lessons for that page are sent to {who}. It may also drive a few steps itself or write a program, "
            f"sending the same each time. Password fields are blacked out and Wingman's own windows are never in the "
            f"picture; keys, audio and your files are never sent. Every call is listed in the task's log.{ask}")


def test_model(profile: ModelProfile, make: Callable | None = None, clock: Callable[[], float] = time.monotonic) \
        -> tuple[bool, str]:
    """One tiny text-only call ("reply OK"). (ok, plain words); any key in an error is hidden."""
    try:
        if make is None:
            from wingman.models import make_client as make
        client = make(profile)
        t0 = clock()
        reply = client.complete("Reply with the single word OK.", "Say OK.",
                                max_tokens=None if profile.provider == "anthropic" else 200)
        took = clock() - t0
        return True, f"Works: answered in {took:.1f} s" + ("" if reply.strip() else " (an empty reply)")
    except Exception as e:  # noqa: BLE001 - shown in the window
        return False, plain_error(str(e))


def test_advisor(value: str) -> tuple[bool, str]:
    """The Advisor's Test button: the advisor engine's own key check, or "not available yet"."""
    try:
        from wingman import advisor  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False, "The advisor is not available in this version yet."
    test = getattr(advisor, "test_key", None)
    if test is None:
        return False, "The advisor is not available in this version yet."
    provider, _, model = value.partition(":")
    try:
        ok, message = test(provider, model or None)
    except Exception as e:  # noqa: BLE001
        return False, plain_error(str(e))
    return bool(ok), secrets.redact(str(message))


def plain_error(text: str) -> str:
    """An exception's text in plain words, with keys hidden."""
    text = secrets.redact(" ".join(str(text).split()))
    low = text.lower()
    if any(w in low for w in ("401", "403", "api key", "x-api-key", "unauthorized", "authentication")):
        return "The key was not accepted. Check it under API keys."
    if "environment variable" in low and "needs" in low:
        return "No API key is set for this provider. Add one under API keys."
    if any(w in low for w in ("connection refused", "connecterror", "connect error", "nodename nor servname",
                              "name or service not known", "timed out", "timeout")):
        return "Could not reach it. Is it running, and are you online?"
    if "404" in low or "not found" in low:
        return "The provider does not know this model name."
    return text[:160]


@dataclass
class MemoryView:
    home: Path
    lessons: list[dict]   # flat: {"id", "where", "text", "told"}
    skills: list[dict]    # {"name", "description"}
    places: list = None   # per place: {"app", "site", "where", "lessons", "notes", "told", "strategy", "words"}
    tracked: list = None  # the unfinished long task's numbers: ["XP 1240 (+420/min)", ...]


def places_view(home: Path) -> list[dict]:
    """Per place (app and site) what the notebook holds, with the current strategy page for it, for Settings ▸
    Memory and `wingman notebook`."""
    from wingman import strategy  # noqa: PLC0415
    from wingman.notebook import notebook_for  # noqa: PLC0415

    pages = strategy.StrategyBook(home).all()
    out = []
    for g in notebook_for(home).summary():
        scope = " · ".join(p for p in (g["app"], g["site"]) if p)
        page = next((p for p in pages if p.scope == scope and p.current() is not None), None)
        cur = page.current() if page is not None else None
        where = f"{'any app' if g['app'] == '*' else g['app']} · {g['site'] or 'whole app'}"
        words = f"{where}: {g['lessons']} lessons, {g['notes']} notes" + (f" ({g['told']} you said)" if g["told"] else "")
        if cur is not None:
            rate = f", {cur.rate:.0f} {page.unit}/min" if cur.seconds else ""
            words += f"\nStrategy v{cur.v}{rate}: {cur.text}"
        out.append({**g, "where": where, "strategy": cur.text if cur is not None else "", "words": words})
    seen = {(g["app"], g["site"]) for g in out}
    for page in pages:  # a page for a place whose notes were all forgotten
        cur = page.current()
        app, _, site = page.scope.partition(" · ")
        if cur is not None and (app, site) not in seen:
            out.append({"app": app, "site": site, "where": page.scope, "lessons": 0, "notes": 0, "told": 0,
                        "strategy": cur.text, "words": f"{page.scope}: Strategy v{cur.v}: {cur.text}"})
            seen.add((app, site))
    return out


def tracked_view(home: Path) -> list[str]:
    """The numbers the unfinished long task (if any) tracks, with their last value and rate."""
    from wingman.live.ongoing import load_state  # noqa: PLC0415

    state = load_state(home)
    if state is None:
        return []
    out = []
    for name, t in (state.get("trackers") or {}).items():
        last = t.get("last")
        rate = t.get("rate") or 0
        out.append(f"{name} {last:g}" if isinstance(last, (int, float)) else f"{name} (not read yet)")
        if rate:
            out[-1] += f" (+{rate:.0f}/min)"
    return out


def reset_place(home: Path, app: str, site: str) -> int:
    """Settings ▸ Memory ▸ Reset: forget every lesson and note of a place and its strategy pages."""
    from wingman import strategy  # noqa: PLC0415
    from wingman.lessons import LessonStore  # noqa: PLC0415

    n = LessonStore(home).forget_scope(app, site)
    return n + strategy.StrategyBook(home).reset(" · ".join(p for p in (app, site) if p))


def memory_view(home: Path, include_all: bool = False) -> MemoryView:
    """What Wingman remembers, for the Memory section: its lessons (lessons.summary) and saved skills."""
    flat = []
    try:
        from wingman import lessons  # noqa: PLC0415

        for g in lessons.summary(home, include_all):
            app = "any app" if g["app"] == "*" else g["app"]
            for site in g["sites"]:
                where = site["site"] or app
                for item in site["lessons"]:
                    flat.append({"id": item["id"], "where": where, "text": item["text"],
                                 "told": bool(item.get("told"))})
    except Exception:  # noqa: BLE001 - a lessons file from another version: show none rather than fail
        flat = []
    skills = []
    try:
        from wingman.skills import SkillStore  # noqa: PLC0415

        skills = [{"name": k.name, "description": k.description or k.request} for k in SkillStore(home).all()]
    except Exception:  # noqa: BLE001
        skills = []
    try:
        places = places_view(Path(home))
    except Exception:  # noqa: BLE001
        places = []
    try:
        tracked = tracked_view(Path(home))
    except Exception:  # noqa: BLE001
        tracked = []
    return MemoryView(Path(home), flat, skills, places, tracked)


def forget_lesson(home: Path, lesson_id: str) -> bool:
    from wingman.lessons import LessonStore  # noqa: PLC0415

    return LessonStore(home).forget(lesson_id) is not None


def forget_skill(home: Path, name: str) -> bool:
    from wingman.skills import SkillStore  # noqa: PLC0415

    return SkillStore(home).delete(name)
