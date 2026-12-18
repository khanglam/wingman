"""The models Settings offers for each role, and adding, editing, hiding and removing them. No AppKit.

Every model is a ModelProfile that lives in exactly one place:
- built in (config.BUILTIN_MODELS), or in the config file's [models.*] tables. Settings can hide one from its menus
  (prefs.hidden_models) but not delete it, and edit it: the edit is an override kept in prefs.model_overrides
  ({name: the fields changed}), applied on top, and Reset drops it. The config file itself is never rewritten.
- added in Settings: kept in prefs.json under "models" ({name: the ModelProfile fields it sets}), where Settings edits
  and removes it. A name is unique across all three; an entry that clashes with a built-in or config name is skipped
  with a note.

The prefs are the layer Settings writes (as for the role choices, which already live there), so the hand-written TOML
is never rewritten and loses no comments; `apply` merges the entries into Settings.models when the panel starts.

`available(kind)` lists what a provider offers from its own API, with the saved key: the local Ollama's /api/tags
(pulled models, and the "-cloud" tags it only relays to ollama.com), ollama.com's /api/tags, Anthropic's, OpenAI's and
OpenRouter's /models. Cloud lists are read only when he asks (List models), never when a window opens.
`offered(prefs)` leaves out prefs.hidden_providers (also left out of the Advisor menu and doctor's checks). Where the provider says whether a model reads images (Ollama's capabilities, OpenRouter's input
modalities, every Claude model) that is used; OpenAI's list does not say, so the person adding it does.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable

from wingman.config import BUILTIN_MODELS, ModelProfile, Settings

# Names in a model id that suggest image input, for a local Ollama too old to report capabilities.
VISION_HINTS = ("vl", "vision", "llava", "clip", "mllama", "gemma3", "gemma4", "qwen4", "minicpm-v", "moondream")
# Fields an entry added in Settings may set (the rest keep ModelProfile's defaults).
ENTRY_FIELDS = ("provider", "model", "base_url", "api_key_env", "vision", "think", "effort", "max_tokens",
                "coord_scale", "num_ctx", "input_usd_per_mtok", "output_usd_per_mtok")
# What an edit of a built-in / config model may change (provider and server stay as the config says), with the value
# an empty field in the sheet means.
OVERRIDE_FIELDS = {"model": "", "vision": True, "think": None, "effort": None, "max_tokens": 0, "coord_scale": 0}
# The role settings a model can fill, with the words for "it is the ... " when it cannot be removed.
ROLE_ATTRS = {"live_model": "the Everyday brain", "deliberate_model": "the Careful brain", "coder_model": "the Coder",
              "coder_deep_model": "the deep coder (config file)", "triage_model": "Deciding",
              "verify_model": "Checking", "default_model": "the default model (config file)"}


@dataclass(frozen=True)
class Kind:
    """A provider as the Add model sheet offers it."""

    id: str
    label: str
    provider: str           # ModelProfile.provider
    key: str = ""           # the secrets provider whose saved key it needs ("" = none)
    api_key_env: str | None = None


KINDS: dict[str, Kind] = {k.id: k for k in (
    Kind("ollama", "Ollama on this Mac (pulled models and -cloud tags)", "ollama"),
    Kind("ollama-cloud", "Ollama Cloud (ollama.com, with your API key)", "ollama-cloud", "ollama-cloud"),
    Kind("anthropic", "Anthropic", "anthropic", "anthropic", "ANTHROPIC_API_KEY"),
    Kind("openai", "OpenAI", "openai", "openai", "OPENAI_API_KEY"),
    Kind("openrouter", "OpenRouter", "openrouter", "openrouter"),
)}


def offered(prefs) -> list[Kind]:
    """The providers the Add model sheet offers: all but prefs.hidden_providers."""
    hidden = set(getattr(prefs, "hidden_providers", []) or [])
    return [k for k in KINDS.values() if k.id not in hidden]


@dataclass
class Available:
    """One model a provider offers."""

    id: str
    vision: bool | None = None   # None: the provider does not say
    thinks: bool = False         # it can think before answering (Ollama "thinking", OpenRouter "reasoning")
    size: int = 0                # bytes on this Mac (local Ollama; a -cloud tag is a few hundred bytes)
    cloud: bool = False          # a local Ollama tag that runs on ollama.com
    retired: str = ""            # the provider's words when it has retired the model ("" = available)
    answers: bool = True         # it answers prompts (False: an embedding or classifier model, no use in a role)

    @property
    def unusable(self) -> str:
        """Why no role can use it, in plain words ("" = any role it fits)."""
        if self.retired:
            return self.retired
        return "" if self.answers else "It does not answer prompts (an embedding or classifier model)."
    input_usd_per_mtok: float = 0.0
    output_usd_per_mtok: float = 0.0


def _get_json(url: str, headers: dict, timeout: float) -> dict:
    from wingman import net

    net.before_send(url)
    r = net.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _show(url: str, model: str) -> dict:
    from wingman import net

    with net.http_client(timeout=5.0) as http:
        return http.post(url, json={"model": model}).json()


def available(kind: str, base_url: str = "", get: Callable | None = None,
              key: Callable[[str], str | None] | None = None, show: Callable | None = None,
              cloud_lookups: bool = False) -> tuple[list[Available], str]:
    """(the models `kind` offers, "") or ([], why not in plain words). Read-only: lists, never calls a model.
    Every kind but "ollama" contacts the provider: only on his action (the sheet's List models button).
    A cloud tag in the local Ollama stays listed after ollama.com retires its model; with `cloud_lookups` (his action)
    each one is looked up with /api/show (free, no tokens), which the local Ollama relays to ollama.com and which
    answers a retired model with an error saying so. Without it the local list contacts nothing beyond this Mac.
    `get(url, headers, timeout) -> dict`, `show(url, model) -> dict` and `key(provider)` are seams for tests."""
    from wingman import secrets
    from wingman.net import tls_problem

    k = KINDS[kind]
    get = get or _get_json
    key = key or secrets.get
    headers: dict = {}
    if k.key:
        secret = key(k.key)
        if not secret and kind != "openrouter":  # OpenRouter lists its models without a key
            return [], f"No {secrets.PROVIDERS[k.key].label} key is saved: add it under API keys, or type a model id."
        if secret:
            headers = {"x-api-key": secret, "anthropic-version": "2026-10-21"} if kind == "anthropic" else \
                {"Authorization": f"Bearer {secret}"}
    base = (base_url or ModelProfile(name="-", provider=k.provider, model="").base_url).rstrip("/")
    url = {"ollama": f"{base}/api/tags", "ollama-cloud": f"{base}/api/tags", "anthropic": f"{base}/v1/models",
           "openai": f"{base}/models", "openrouter": f"{base}/models"}[kind]
    try:
        data = get(url, headers, 3.0 if kind == "ollama" else 15.0)
    except Exception as e:  # noqa: BLE001 - said in the sheet; typing an id still works
        if kind == "ollama":
            return [], "Ollama is not running on this Mac (nothing answers at localhost:11434)."
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status in (401, 403):
            return [], "The saved key was not accepted. Check it under API keys."
        host = url.split("/")[2]
        return [], secrets.redact(tls_problem(e, host) or f"Could not list the models at {host}: {e}")[:300]
    found = _parse(kind, data if isinstance(data, dict) else {})
    for m in (m for m in found if m.cloud and cloud_lookups):
        try:
            error = str((show or _show)(f"{base}/api/show", m.id).get("error") or "")
        except Exception:  # noqa: BLE001 - not known to be retired
            error = ""
        if "retired" in error:
            m.retired = error.split(" (ref:")[0]
    return sorted(found, key=lambda m: m.id), ""


def _parse(kind: str, data: dict) -> list[Available]:
    out = []
    if kind in ("ollama", "ollama-cloud"):
        for m in data.get("models") or []:
            name = str(m.get("name") or m.get("model") or "")
            caps = m.get("capabilities")
            if not name:
                continue
            if isinstance(caps, list):
                vision: bool | None = "vision" in caps
            else:  # an Ollama from before capabilities were listed
                words = " ".join([name, *[str(f) for f in (m.get("details") or {}).get("families") or []]]).lower()
                vision = any(h in words for h in VISION_HINTS)
            out.append(Available(name, vision, isinstance(caps, list) and "thinking" in caps,
                                 int(m.get("size") or 0), kind == "ollama" and bool(m.get("remote_host")),
                                 answers=not isinstance(caps, list) or "completion" in caps))
    elif kind == "anthropic":
        out = [Available(str(m["id"]), True) for m in data.get("data") or [] if m.get("id")]
    elif kind == "openai":
        skip = ("embedding", "tts", "whisper", "dall-e", "moderation", "transcribe", "realtime", "audio", "image")
        out = [Available(str(m["id"])) for m in data.get("data") or []
               if m.get("id") and not any(w in str(m["id"]) for w in skip)]
    elif kind == "openrouter":
        for m in data.get("data") or []:
            if not m.get("id"):
                continue
            arch = m.get("architecture") or {}
            if "text" not in (arch.get("output_modalities") or ["text"]):
                continue
            price = m.get("pricing") or {}
            out.append(Available(str(m["id"]), "image" in (arch.get("input_modalities") or []),
                                 "reasoning" in (m.get("supported_parameters") or []),
                                 input_usd_per_mtok=_per_mtok(price.get("prompt")),
                                 output_usd_per_mtok=_per_mtok(price.get("completion"))))
    return out


def _per_mtok(per_token) -> float:
    try:
        return round(float(per_token) * 1_000_000, 4)
    except (TypeError, ValueError):
        return 0.0


def entry(kind: str, model: str, vision: bool, think: bool | str | None = None, effort: str | None = None,
          max_tokens: int = 0, coord_scale: int = 0, found: Available | None = None) -> dict:
    """The prefs entry for a model added in Settings: only what differs from ModelProfile's defaults."""
    k = KINDS[kind]
    spec: dict = {"provider": k.provider, "model": model.strip(), "vision": bool(vision)}
    if k.api_key_env:
        spec["api_key_env"] = k.api_key_env
    if think is not None:
        spec["think"] = think
    if effort:
        spec["effort"] = effort
    if max_tokens:
        spec["max_tokens"] = int(max_tokens)
    if coord_scale:
        spec["coord_scale"] = int(coord_scale)
    if found is not None and found.input_usd_per_mtok:
        spec["input_usd_per_mtok"] = found.input_usd_per_mtok
        spec["output_usd_per_mtok"] = found.output_usd_per_mtok
    return spec


def kind_of(profile: ModelProfile) -> str:
    """The Add-sheet provider a profile belongs to ("" for one it does not offer, e.g. a local server)."""
    if profile.provider == "openai":
        return "openai" if profile.key_provider == "openai" else ""
    return profile.provider if profile.provider in KINDS else ""


def default_name(model: str, kind: str, taken) -> str:
    """The model id, or "id · Provider" when that name is taken."""
    if model not in taken:
        return model
    name = f"{model} · {KINDS[kind].label.split(' (')[0]}"
    n = 2
    while name in taken:
        name, n = f"{model} · {KINDS[kind].label.split(' (')[0]} {n}", n + 1
    return name


def source(s: Settings, prefs, name: str) -> str:
    """Where a model is defined: "added" (in Settings), "built in" or "config file", plus ", edited" when Settings
    overrides it."""
    if name in (prefs.models or {}):
        return "added"
    base = prefs.bases.get(name) or s.models.get(name)
    built = name in BUILTIN_MODELS and base == ModelProfile(name=name, **BUILTIN_MODELS[name])
    return ("built in" if built else "config file") + (", edited" if name in prefs.model_overrides else "")


def apply(s: Settings, prefs) -> list[str]:
    """Add the models added in Settings to `s.models`, and apply its edits of built-in / config ones. Returns notes
    for entries that were skipped."""
    notes = []
    for name, spec in (prefs.models or {}).items():
        try:
            profile = ModelProfile(name=name, **{k: v for k, v in spec.items() if k in ENTRY_FIELDS})
        except (TypeError, ValueError) as e:
            notes.append(f"The model “{name}” in Settings could not be read ({e}); it is left out.")
            continue
        if s.models.get(name, profile) != profile:
            notes.append(f"The model “{name}” added in Settings has the same name as one in the config file; the "
                         "config file's is used.")
            continue
        s.models[name] = profile
    for name, changes in (prefs.model_overrides or {}).items():
        base = prefs.bases.get(name) or s.models.get(name)
        if base is None or name in prefs.models:
            continue  # its model is gone from the config file: the edit waits, unused
        prefs.bases[name] = base
        s.models[name] = replace(base, **{k: v for k, v in changes.items() if k in OVERRIDE_FIELDS})
    return notes


def editable(profile: ModelProfile) -> dict:
    """What the edit sheet shows for a model: the fields an edit may change."""
    return {k: getattr(profile, k) for k in OVERRIDE_FIELDS}


def edit(s: Settings, prefs, name: str, values: dict) -> str:
    """Edit a built-in or config model: the values that differ from it as the config has it become its override.
    "" or what is wrong."""
    base = prefs.bases.get(name) or s.models.get(name)
    if base is None or name in prefs.models:
        return f"“{name}” is not a built-in or config model."
    if not values.get("model"):
        return "Pick or type a model id."
    changes = {k: values.get(k, empty) for k, empty in OVERRIDE_FIELDS.items()}
    changes = {k: v for k, v in changes.items() if v != getattr(base, k) and not (k == "max_tokens" and not v)}
    try:
        profile = replace(base, **changes)
    except (TypeError, ValueError) as e:
        return str(e)
    prefs.bases[name] = base
    if changes:
        prefs.model_overrides = {**prefs.model_overrides, name: changes}
    else:
        prefs.model_overrides = {k: v for k, v in prefs.model_overrides.items() if k != name}
    s.models[name] = profile
    return ""


def reset(s: Settings, prefs, name: str) -> None:
    """Drop Settings' edit of a built-in / config model: back to what the config says."""
    if name in prefs.bases:
        s.models[name] = prefs.bases[name]
    prefs.model_overrides = {k: v for k, v in prefs.model_overrides.items() if k != name}


def model_page(profile: ModelProfile) -> str:
    """The web page about a model: its Ollama library page (also for cloud models), its OpenRouter page, the provider's
    models documentation; "" for a model with none (a local server)."""
    from wingman.ollama_local import split_tag

    if profile.provider in ("ollama", "ollama-cloud"):
        host, namespace, model, version = split_tag(profile.model)
        if host not in ("registry.ollama.ai", "ollama.com"):
            return f"https://{host}/{namespace}/{model}"
        path = f"library/{model}" if namespace == "library" else f"{namespace}/{model}"
        local_tag = version != "latest" and not version.endswith("cloud") and profile.provider == "ollama"
        return f"https://ollama.com/{path}" + (f":{version}" if local_tag else "")
    if profile.provider == "openrouter":
        return f"https://openrouter.ai/{profile.model}"
    if profile.provider == "anthropic":
        return "https://platform.claude.com/docs/en/about-claude/models/overview"
    if profile.provider == "openai" and profile.key_provider == "openai":
        return "https://developers.openai.com/api/docs/models"
    return ""


def in_use(s: Settings, prefs, name: str) -> list[str]:
    """What uses the model `name` ("the Careful brain", "the Advisor"): such a model cannot be removed or hidden."""
    out = [words for attr, words in ROLE_ATTRS.items() if getattr(s, attr, "") == name]
    if getattr(prefs, "advisor_model", "") == name:
        out.append("the Advisor")
    return out


def blocked(s: Settings, prefs, name: str, doing: str) -> str:
    """Why `name` cannot be removed or hidden now ("" when it can)."""
    users = in_use(s, prefs, name)
    if not users:
        return ""
    roles = users[0] if len(users) == 1 else ", ".join(users[:-1]) + " and " + users[-1]
    return f"“{name}” is {roles}. Pick another model there first, then {doing} it."


def add(s: Settings, prefs, name: str, spec: dict) -> str:
    """Add (or replace, for an entry added in Settings) a model. Returns "" or what is wrong, in plain words."""
    name = name.strip()
    if not name:
        return "Give it a name."
    if not spec.get("model"):
        return "Pick or type a model id."
    if name.partition(":")[0].lower() in KINDS:  # the advisor setting reads "provider:model" that way
        return f"A name cannot start with “{name.partition(':')[0]}:”; choose another name."
    if name in s.models and name not in (prefs.models or {}):
        return f"“{name}” is already a {source(s, prefs, name)} model: choose another name."
    try:
        profile = ModelProfile(name=name, **spec)
    except (TypeError, ValueError) as e:
        return str(e)
    prefs.models = {**(prefs.models or {}), name: spec}
    prefs.hidden_models = [n for n in prefs.hidden_models if n != name]
    s.models[name] = profile
    return ""


def remove(s: Settings, prefs, name: str) -> str:
    """Remove a model from the list: one added in Settings is deleted; a built-in or config one is left out
    (prefs.hidden_models; unhide puts it back). "" or why not (a role uses it)."""
    added = name in (prefs.models or {})
    why = blocked(s, prefs, name, "remove")
    if why:
        return why
    if added:
        prefs.models = {k: v for k, v in prefs.models.items() if k != name}
        s.models.pop(name, None)
    elif name not in prefs.hidden_models:
        prefs.hidden_models = [*prefs.hidden_models, name]
    return ""


def unhide(prefs, name: str) -> None:
    prefs.hidden_models = [n for n in prefs.hidden_models if n != name]


def can_fill(profile: ModelProfile, role: str) -> bool:
    """Whether the model can do the role. The Everyday brain needs a model that reads screenshots (canvases, games
    and poor element lists are seen only in pictures)."""
    return profile.vision or role != "reactive"
