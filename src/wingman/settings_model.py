"""What the Settings window shows and does, with no AppKit in it (settings_window.py only draws it).

Models: one choice per role from the model list (model_list.py: built-in, config file and added in Settings, minus the
hidden ones), only models that can do the role, each labelled with where it runs and whether it sees images; for the
Advisor the cloud providers. Below the roles, the list itself, with Add model…, Edit, Remove and Hide.
Keys: one row per cloud provider, stored in the Keychain (wingman.secrets), never shown again once saved.
"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from wingman import model_list, secrets
from wingman.config import LOCAL_HOSTS, ModelProfile, Settings, is_cloud_tag
from wingman.model_list import Available

ROLES = [  # (role, title, what it does)
    ("reactive", "Everyday brain", "Decides each step while it watches the screen."),
    ("deliberate", "Careful brain", "Writes lessons, names skills, gives a second opinion when stuck."),
    ("coder", "Coder", "Writes and repairs the small programs (routines) for timed tasks."),
    ("triage", "Deciding", "Steps or a routine? One short call, only when a request hints at it."),
    ("verify", "Checking", "Checks from the screen's text that a task is really done."),
    ("advisor", "Advisor", "A stronger cloud model, asked when Wingman is stuck."),
]
ROLE_SETTING = {"reactive": "live_model", "deliberate": "deliberate_model", "coder": "coder_model",
                "triage": "triage_model", "verify": "verify_model"}
NOT_LISTED = "not in the list"
SAME_AS = {"triage": "Same as the Everyday brain", "verify": "Same as the Careful brain"}  # the empty choice
# What a role sends to the model at each call, for the line under a cloud choice. A cloud model gets exactly what a
# local model in the same role would: nothing is held back from it.
SAME = "the same lessons, step history and check lines a model on this Mac would get"
SENDS = {"reactive": "your request, a screenshot and the text of the screen it works on at every step (password "
                     f"fields blacked out), and {SAME}",
         "advisor": "screenshots and the screen's text when it is asked",
         "deliberate": f"your request, the screen's text and {SAME} whenever it is used (in a long task also one "
                       "screenshot, if it sees images, to find the numbers to track)"}
SENDS_OTHER = f"your request, the screen's text and {SAME}, no screenshots, whenever it is used"
CURSOR_LABELS = [("fallback", "When nothing else works"), ("never", "Never")]
ADVISOR_WHEN_LABELS = [("auto", "Automatically when stuck"), ("ask", "Ask me first"), ("never", "Never")]
ADVISOR_VIEW_LABELS = [("screen", "Whole screen"), ("window", "Only the window being worked in")]
CONFIRM_LABELS = [("risky", "Risky actions only"), ("all", "Every action"), ("never", "Never")]
# The spend caps' menus (live/spend.py; prefs spend_*): USD amounts offered, the current one added when it is another.
SPEND_CHOICES = {"spend_hourly_cap": (0.0, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0),
                 "spend_soft_target": (0.1, 0.25, 0.5, 1.0, 2.0, 5.0),
                 "spend_daily_cap": (0.0, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0)}
SPEND_LABELS = {"spend_hourly_cap": "Hard cap per hour", "spend_soft_target": "Slow down above, per hour",
                "spend_daily_cap": "Hard cap per day"}
THINK_LABELS = {  # the Add model sheet's Thinking menu: (stored value, title); Ollama's `think`, else `effort`
    "ollama": [(None, "Model's default"), (False, "Off"), (True, "On"), ("low", "Low"), ("medium", "Medium"),
               ("high", "High")],
    "effort": [(None, "Provider's default"), ("low", "Low"), ("medium", "Medium"), ("high", "High")],
}


@dataclass
class ModelOption:
    value: str         # what is stored: a model name, "" (the role's default), or for the Advisor "provider:model"
    label: str         # what the menu shows
    key_provider: str = ""   # the secrets provider whose key it needs ("" = none)
    profile: ModelProfile | None = None

    def needs_key(self) -> bool:
        return bool(self.key_provider)


@dataclass
class ListRow:
    """One row of Settings' model list: a model in the list, or a model pulled into the local Ollama that no model in
    the list runs (source "not in the list"; its name is the Ollama tag)."""

    name: str
    label: str
    source: str        # "added", "built in", "config file" (", edited"), or "not in the list"
    hidden: bool = False
    tag: str = ""      # the local Ollama tag it runs, when that is on this Mac's disk (Show in Finder, Delete)
    size: int = 0      # bytes of that tag
    page: str = ""     # its web page ("" = none)
    unusable: str = ""  # why no role can use it (retired, an embedding model): it cannot be added
    pullable: bool = False  # a model of this Mac's Ollama that is not pulled (Pull in its ⋯ menu)

    @property
    def listed(self) -> bool:
        return self.source != NOT_LISTED


def size_text(n: int) -> str:
    if n >= 1e9:
        return f"{n / 1e9:.1f} GB"
    return f"{n / 1e6:.0f} MB" if n >= 1e6 else f"{max(n / 1e3, 1):.0f} KB"


def provider_name(profile: ModelProfile) -> str:
    """Who runs a cloud model, as people know them: "Ollama", "Anthropic", "OpenAI", "OpenRouter"."""
    if profile.provider in ("ollama", "ollama-cloud"):
        return "Ollama"
    if profile.key_provider:
        return secrets.PROVIDERS[profile.key_provider].label
    return urlsplit(profile.base_url).hostname or profile.name


def leaves_mac(profile: ModelProfile, local: list[Available] = ()) -> bool:
    """Whether what this model is sent leaves the Mac, for the labels and notes: it is not ModelProfile.local, or the
    local Ollama's /api/tags (`local`) gives its tag a remote_host, as for a cloud model renamed with `ollama cp
    glm-4.6:cloud myglm`. A server on localhost is taken as local, so a localhost proxy to a cloud API reads as local."""
    if not profile.local:
        return True
    tag = disk_tag(profile, local)
    return tag is not None and tag.cloud


def where(profile: ModelProfile, local: list[Available]) -> str:
    """Where a model runs, for its label: "local, 19.6 GB", "cloud · Ollama", "local server"."""
    if retired(profile, local):
        return "retired by Ollama"
    if leaves_mac(profile, local):
        return f"cloud · {provider_name(profile)}"
    if profile.provider != "ollama":
        return "local server"
    pulled = next((m for m in local if m.id in (profile.model, f"{profile.model}:latest")), None)
    if pulled is not None:
        return f"local, {size_text(pulled.size)}"
    return "local, not pulled" if local else "local"


def retired(profile: ModelProfile, local: list[Available]) -> str:
    """Ollama's words if it has retired this cloud tag of the local Ollama, else ""."""
    if profile.provider != "ollama":
        return ""
    return next((m.retired for m in local if m.id == profile.model), "")


def option_label(name: str, profile: ModelProfile, local: list[Available]) -> str:
    sees = ", sees images" if profile.vision else ", text only"
    return f"{name} ({where(profile, local)}{sees})"


def think_options(kind: str) -> list[tuple]:
    """The Add model sheet's Thinking menu for a provider: Ollama's `think` levels, else the reasoning effort."""
    return THINK_LABELS["ollama" if kind in ("ollama", "ollama-cloud") else "effort"]


def suggested(kind: str, found: Available | None) -> dict:
    """What the Add model sheet fills in when a listed model is picked: whether it sees images (as the provider says,
    else on for Claude and off for an unknown), thinking off where it can think (a step needs a quick answer, and
    thinking counts against the Everyday brain's 300-token reply), and the 0-1000 click grid of Qwen-VL models."""
    model = found.id.lower() if found is not None else ""
    vision = found.vision if found is not None and found.vision is not None else kind == "anthropic"
    thinks = found is not None and found.thinks
    think = False if thinks and kind in ("ollama", "ollama-cloud") else "low" if thinks else None
    return {"vision": vision, "think": think, "grid": "qwen" in model and "vl" in model}


def vision_note(kind: str, found: Available | None) -> str:
    """Where the "sees images" tick came from."""
    if kind == "anthropic":
        return "Every current Claude model reads images."
    who = "Ollama" if kind in ("ollama", "ollama-cloud") else model_list.KINDS[kind].label
    if kind == "ollama" and found is None:
        return "Not pulled yet: once it is, Ollama says whether it reads images."
    if found is None or found.vision is None:
        return f"{who}'s list does not say: tick it only if the model reads images."
    return f"{who} says it {'reads' if found.vision else 'does not read'} images."


def sheet_note(kind: str, found: Available | None, vision: bool) -> str:
    """What choosing this model means for what leaves the Mac."""
    if kind == "ollama" and not (found is not None and found.cloud):
        said = "Runs on this Mac: nothing it is sent leaves it."
    else:
        who = "Ollama (ollama.com), through the Ollama app on this Mac" if kind == "ollama" else \
            model_list.KINDS[kind].label.split(" (")[0]
        said = f"A cloud model: whatever its role sends goes to {who}."
        if vision:
            return (f"{said} As the Everyday brain that is a screenshot and the screen's text at every step, whatever "
                    "is on screen.")
    return said if vision else f"{said} It cannot be the Everyday brain, which needs a model that sees images."


def apply_role_prefs(s: Settings, prefs) -> list[str]:
    """Put the models added in Settings and the roles chosen there into `s` (before the brains are made). Returns
    notes for what could not be used: those roles keep the config file's choice."""
    notes = model_list.apply(s, prefs)
    titles = {r: t for r, t, _ in ROLES}
    for role, attr in ROLE_SETTING.items():
        value = getattr(prefs, attr, None)
        if value is None or (value == "" and role not in SAME_AS):
            continue
        if value and value not in s.models:
            notes.append(f"{titles[role]}: {value} is no longer available; using {getattr(s, attr) or SAME_AS[role]}")
            continue
        setattr(s, attr, value)
    return notes


def current_role(s: Settings, role: str) -> str:
    value = getattr(s, ROLE_SETTING[role])
    return value or ("" if role in SAME_AS else s.deliberate_model if role == "coder" else "")


def role_options(s: Settings, prefs, role: str, local: list[Available]) -> list[ModelOption]:
    """The choices for a role: the models in the list that are not hidden and can do it, plus the current choice
    whatever it is. Deciding and Checking start with "Same as …" (empty)."""
    current = current_role(s, role)
    hidden = set(prefs.hidden_models)
    out = []
    if role in SAME_AS:  # the profile it comes to, for the line under the menu
        same = s.models.get(s.live_model if role == "triage" else s.deliberate_model)
        out.append(ModelOption("", SAME_AS[role], same.key_provider or "" if same else "", same))
    for name, p in sorted(s.models.items(), key=lambda kv: kv[0].lower()):
        if name != current and (name in hidden or not model_list.can_fill(p, role) or retired(p, local)):
            continue
        out.append(ModelOption(name, option_label(name, p, local), p.key_provider or "", p))
    return out


def disk_tag(profile: ModelProfile, local: list[Available]) -> Available | None:
    """The tag in this Mac's Ollama that a profile runs (a cloud tag too: its small entry is on disk), or None."""
    if profile.provider != "ollama" or urlsplit(profile.base_url).hostname not in LOCAL_HOSTS:
        return None
    return next((m for m in local if m.id in (profile.model, f"{profile.model}:latest")), None)


def list_rows(s: Settings, prefs, local: list[Available]) -> list[ListRow]:
    """Every model in the list (added ones first, then by name), then "Not in the list": the models pulled into the
    local Ollama that no model in the list runs, so the list reflects what is on disk."""
    hidden = set(prefs.hidden_models)
    rows = []
    for name, p in s.models.items():
        on_disk = disk_tag(p, local)
        pullable = bool(local) and on_disk is None and p.provider == "ollama" and p.local
        rows.append(ListRow(name, option_label(name, p, local), model_list.source(s, prefs, name), name in hidden,
                            on_disk.id if on_disk else "", on_disk.size if on_disk else 0, model_list.model_page(p),
                            retired(p, local), pullable))
    rows.sort(key=lambda r: (r.source != "added", r.name.lower()))
    run = {p.model for p in s.models.values() if p.provider == "ollama"}
    for m in local:
        if m.id in run or m.id.removesuffix(":latest") in run:
            continue
        p = ModelProfile(name=m.id, provider="ollama", model=m.id, vision=bool(m.vision))
        rows.append(ListRow(m.id, option_label(m.id, p, local), NOT_LISTED, tag=m.id,
                            size=m.size, page=model_list.model_page(p), unusable=m.unusable))
    return rows


def row_actions(row: ListRow) -> list[tuple[str, str]]:
    """The ⋯ menu of a row in the model list: (title, action). Every model in the list can be removed (one added in
    Settings is deleted from it; a built-in or config one is left out, and Put back restores it)."""
    out = [("Go to its page", "page")] if row.page else []
    if row.pullable:
        out.append(("Pull", "pull"))
    if row.tag:
        out.append(("Show in Finder", "finder"))
    if row.listed and row.hidden:
        out.append(("Put back in the list", "show"))
    elif row.listed:
        if row.source.endswith(", edited"):
            out.append(("Reset to the config file", "reset"))
        out.append(("Remove from the list", "remove"))
    if row.tag:
        out.append(("Delete from disk…", "delete"))
    return out


def delete_words(plan) -> tuple[str, str]:
    """(title, text) of the Delete from disk confirmation for an ollama_local.DeletePlan."""
    if plan.blocked:
        users = plan.roles[0] if len(plan.roles) == 1 else ", ".join(plan.roles[:-1]) + " and " + plan.roles[-1]
        return (f"{plan.tag} is in use", f"It is {users}. Pick another model there first, then delete it.")
    if is_cloud_tag(plan.tag):
        text = (f"It is only Ollama's {size_text(plan.size)} entry for a cloud model (the model itself runs on "
                "ollama.com). Ollama removes the entry from this Mac.")
    else:
        text = (f"It takes {size_text(plan.size)}. Ollama removes it from this Mac; pulling it again downloads it "
                "again.")
    if plan.shared_with:
        kept = plan.size - plan.freed
        text += (f" {size_text(kept)} of it is shared with {', '.join(plan.shared_with)}, which keep it: deleting "
                 f"this tag frees {size_text(plan.freed)}.")
    if plan.profiles:
        text += f" The models in the list that run it ({', '.join(plan.profiles)}) stay, shown as not pulled."
    return f"Delete {plan.tag} from disk?", text


def advisor_defaults() -> dict[str, str]:
    """{provider: model id} from the advisor engine, or {} when it is not available yet."""
    try:
        from wingman import advisor  # noqa: PLC0415 - optional until the advisor ships

        return dict(getattr(advisor, "DEFAULT_MODELS", {}) or {})
    except Exception:  # noqa: BLE001
        return {}


def advisor_options(s: Settings, prefs, current: str = "", defaults: dict[str, str] | None = None) \
        -> list[ModelOption]:
    """The Advisor's choices: "None", then every model in the list that runs in the cloud and sees images (it gets a
    screenshot; text-only and hidden ones are left out unless already chosen), stored by name; then each provider's
    default model as a preset ("provider:model") unless a list entry is that same model. The current choice is always
    there, so an older "provider:model" still shows."""
    defaults = advisor_defaults() if defaults is None else defaults
    hidden = set(prefs.hidden_models)
    gone = set(getattr(prefs, "hidden_providers", []) or [])  # hidden providers: neither their models nor presets
    out = [ModelOption("", "None")]
    for name, p in sorted(s.models.items(), key=lambda kv: kv[0].lower()):
        if name == current or (name not in hidden and not p.local and p.vision
                               and (p.key_provider or p.provider) not in gone):
            out.append(ModelOption(name, option_label(name, p, []), p.key_provider or "", p))
    listed = {(o.profile.key_provider, o.profile.model) for o in out[1:]}
    for p in secrets.PROVIDERS.values():
        if p.id in gone:
            continue
        model = defaults.get(p.id, "")
        if (p.id, model) in listed:
            continue
        value = f"{p.id}:{model}" if model else p.id
        out.append(ModelOption(value, f"{p.label} — {model} (preset)" if model else f"{p.label} (its default model)",
                               p.id))
    if current and all(o.value != current for o in out):
        provider = current.split(":", 1)[0]
        label = secrets.PROVIDERS[provider].label if provider in secrets.PROVIDERS else provider
        out.append(ModelOption(current, f"{label} — {current.split(':', 1)[1] if ':' in current else 'default'}",
                               provider if provider in secrets.PROVIDERS else ""))
    return out


def connection_note(provider: str = "", profile: ModelProfile | None = None) -> str:
    """The inspected-connection line for a provider or a cloud model, from what this session already found (never a
    check: opening Settings contacts nobody); "" when not inspected or not known yet."""
    from wingman import net
    from wingman.doctor import PROVIDER_HOSTS

    if profile is not None:
        if profile.local and not leaves_mac(profile):
            return ""
        host = "ollama.com" if profile.provider == "ollama" else urlsplit(profile.base_url).hostname or ""
    else:
        host = PROVIDER_HOSTS.get(provider, "")
    found = net.known(host) if host else None
    return found.line() if found is not None else ""


def key_status(provider: str, source: Callable[[str], str | None] = secrets.source) -> str:
    inspected = connection_note(provider)
    return _key_words(provider, source) + (f" {inspected}" if inspected else "")


def _key_words(provider: str, source: Callable[[str], str | None]) -> str:
    where = source(provider)
    if where == "keychain":
        return "Saved in Keychain"
    if where == "env":
        return f"From the {secrets.PROVIDERS[provider].env} environment variable"
    return "Not set"


def role_note(role: str, option: ModelOption | None, source: Callable[[str], str | None] = secrets.source,
              local: list[Available] = ()) -> str:
    """The line under a role's menu: where its model runs, what is sent there if that is not this Mac, and whether
    its key is saved. local: the local Ollama's models (leaves_mac)."""
    if option is None or not (option.value or option.profile):
        return ""
    p = option.profile
    if p is not None and not leaves_mac(p, local):
        return "Runs on this Mac. Nothing leaves it."
    who = provider_name(p) if p is not None else secrets.PROVIDERS[option.key_provider].label
    said = f"Runs at {who}, which gets {SENDS.get(role, SENDS_OTHER)}."
    if inspected := connection_note(option.key_provider, p):
        said += f" {inspected}"
    if p is not None and p.provider == "ollama":
        return f"{said} Reached through the Ollama app on this Mac, signed in to ollama.com."
    if not option.needs_key():
        return said
    label = secrets.PROVIDERS[option.key_provider].label
    if source(option.key_provider):
        return f"{said} Uses your {label} key."
    return f"{said} Needs an API key from {label}: add it in the API keys tab."


def cloud_roles(s: Settings, local: list[Available] = ()) -> str:
    """The roles whose model runs in the cloud, in words ("the Everyday brain (Ollama)"), or ""."""
    titles = {r: t for r, t, _ in ROLES}
    out = []
    for role in ROLE_SETTING:
        p = s.role_profile(role)
        if leaves_mac(p, local):
            out.append(f"{'the ' if role in ('reactive', 'deliberate', 'coder') else ''}{titles[role]} "
                       f"({provider_name(p)})")
    return ", ".join(out[:-1]) + " and " + out[-1] if len(out) > 1 else "".join(out)


def leaves_the_mac(enabled: bool, when: str, view: str, option: ModelOption | None, cloud: str = "") -> str:
    """The plain statement of what is sent when the Advisor is used, and by the roles whose model is in the cloud
    (`cloud`, from cloud_roles)."""
    roles = (f" Besides the advisor, {cloud} run in the cloud and get what those roles send (Settings ▸ Models)."
             if cloud else "")
    if not enabled or when == "never" or option is None or not option.value:
        return "The advisor is off." + (roles or " Nothing is sent anywhere.")
    who = secrets.PROVIDERS[option.key_provider].label if option.key_provider else "the provider"
    seen = "a screenshot of only the window it is working in"  # never the whole screen: the advisor is a cloud model
    ask = " It asks you before each time." if when == "ask" else ""
    return (f"When it is used, {seen}, the text of the window it works in, your request, what was tried and the "
            f"lessons for that page are sent to {who}. It may also drive a few steps itself or write a program, "
            f"sending the same each time. Password fields are blacked out and Wingman's own windows are never in the "
            f"picture; keys, audio and your files are never sent. Every call is listed in the task's log.{ask}{roles}")


def test_picture() -> bytes:
    """A small red square, for the Test button of a model said to see images."""
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (64, 64), (220, 30, 30)).save(out, "JPEG")
    return out.getvalue()


def test_model(profile: ModelProfile, make: Callable | None = None, clock: Callable[[], float] = time.monotonic) \
        -> tuple[bool, str, bool | None]:
    """One tiny real call, timed to its first words and to the end, with a red square asked for its colour, so whether
    the model sees images shows whatever its entry says. A model not said to see images that refuses the picture gets
    a text-only call instead. (ok, plain words, sees): sees is True when it named the colour, False when it answered
    something else, None when no picture went. Any key in an error is hidden."""
    if make is None:
        from wingman.models import make_client as make

    def call(picture: bool):
        client = make(replace(profile, json_mode=False, vision=picture,
                              max_tokens=profile.max_tokens if profile.provider == "anthropic" else 1000))
        t0, first, reply = clock(), None, ""
        for chunk in client.stream("Answer with one word.", "What colour is this picture?" if picture else "Say OK.",
                                   test_picture() if picture else None):
            if chunk and first is None:
                first = clock() - t0
            reply += chunk
        return reply, first, clock() - t0

    picture = True
    try:
        reply, first, took = call(True)
    except Exception as e:  # noqa: BLE001 - shown in the window
        if profile.vision:
            return False, plain_error(str(e)), None
        picture = False  # perhaps the picture is what it refused
        try:
            reply, first, took = call(False)
        except Exception as e2:  # noqa: BLE001
            return False, plain_error(str(e2)), None
    timing = f"first words after {first:.1f} s, done in {took:.1f} s" if first is not None else \
        f"an empty reply after {took:.1f} s"
    said = " ".join(reply.split())[:30]
    if not picture or not said:
        return True, f"Works: {timing}.", None
    if "red" in said.lower():
        if profile.vision:
            return True, f"Works, and sees images (it called the red test square red): {timing}.", True
        return True, f"Works: {timing}. It called the red test square red, so it sees images.", True
    if profile.vision:
        return True, f"Answers ({timing}), but called a red square “{said}”: it may not see images.", False
    return True, f"Works: {timing}. It did not read the test picture, so it stays text only.", False


def test_advisor(value: str, s: Settings) -> tuple[bool, str]:
    """The Advisor's Test button: the same tiny call as a role's Test (with the red square, since the advisor gets a
    screenshot), on the model as the advisor uses it."""
    from wingman import advisor

    profile = advisor.profile_for(value, s)
    if profile is None:
        return False, f"{value} is not a cloud model that sees images."
    return test_model(profile)[:2]


def plain_error(text: str) -> str:
    """An exception's text in plain words, with keys hidden."""
    text = secrets.redact(" ".join(str(text).split()))
    low = text.lower()
    if "not signed in to ollama.com" in low:
        return "The Ollama app on this Mac is not signed in to ollama.com: run “ollama signin” in Terminal."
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
    lessons: list[dict]   # flat: {"id", "where", "text", "told", "shown"}
    skills: list[dict]    # {"name", "description"}
    places: list = None   # per place: {"app", "site", "where", "lessons", "notes", "told", "strategy", "words"}
    tracked: list = None  # the unfinished long task's numbers: ["XP 1240 (+420/min)", ...]


def places_view(home: Path) -> list[dict]:
    """Per place (app and site) what the notebook holds, with the current strategy page for it, for Settings ▸
    Memory and `wingman memory`."""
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

    from wingman.memory import CapabilityStore  # noqa: PLC0415

    n = LessonStore(home).forget_scope(app, site)
    if not site:  # what he said about the app (its window, pictures of it off this Mac) is forgotten with it
        n += CapabilityStore(home).forget_choices(app)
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
                                 "told": bool(item.get("told")), "shown": item.get("source") == "shown"})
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


def skill_words(home: Path, name: str) -> str:
    """Settings ▸ Memory ▸ Show: the skill's steps or program in plain words (skills.skill_text)."""
    from wingman.skills import SkillStore, skill_text  # noqa: PLC0415

    skill = SkillStore(home).get(name)
    return skill_text(skill) if skill is not None else f"There is no skill named “{name}” any more."


def forget_skill(home: Path, name: str) -> bool:
    from wingman.skills import SkillStore  # noqa: PLC0415

    return SkillStore(home).delete(name)


def spend_options(name: str, current: float) -> list[tuple[str, str]]:
    """(value, title) for a spend cap's menu: the usual amounts, and the current one if it is another ("$0: no hosted
    calls" for a hard cap of 0)."""
    amounts = sorted(set(SPEND_CHOICES[name]) | {float(current)})

    def title(v: float) -> str:
        if v == 0 and name != "spend_soft_target":
            return "$0 (no hosted model calls)"
        return f"${v:.2f}"

    return [(f"{v:g}", title(v)) for v in amounts]


def spend_note(s: Settings) -> str:
    """What the caps do, today's spend, and any cap set out of the usual order."""
    from wingman.config import spend_cap_notes
    from wingman.live import spend

    ledger = spend.ledger()
    hour, day = spend.money(ledger.last_hour()), spend.money(ledger.today())
    words = (f"Every model call that leaves this Mac counts, whatever makes it. Spent: {hour} in the last hour, "
             f"{day} today. At a hard cap no hosted call starts and the task "
             "pauses with one line; local models carry on. Only you raise a cap.")
    odd = spend_cap_notes(s.spend_hourly_cap, s.spend_soft_target, s.spend_daily_cap)
    return words + ("" if not odd else " Note: " + "; ".join(odd) + ".")
