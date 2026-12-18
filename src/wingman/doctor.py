"""`wingman doctor`: is Wingman ready on this Mac, and if not, exactly what to do.

Each check gives a mark, what the thing is for, and the fix as a command or a settings path. Everything that
touches the Mac or the network goes through `Probes`, so the checks can be tested with fakes. Nothing here
prompts for a permission (except `--ask-automation`, which he runs to be asked), and nothing spends model tokens: hosted models are checked by whether their key is set.
The one contact with cloud hosts is the inspected-connection check (net.inspection): a TLS handshake with each
cloud provider in use or with a saved key, no request and no key sent; providers in prefs.hidden_providers are
skipped.
"""

from __future__ import annotations

import os
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

PRIVACY = "System Settings → Privacy & Security → {} → enable your terminal app, then restart it"
ASK_HOW = "run `wingman doctor --ask-automation` while you are at the Mac and click OK for each browser"
OLLAMA_REPORTED_MIN = "0.40.21"  # the version qwen4 was run on here; reported as needed, not established
# The host each cloud provider (secrets.PROVIDERS ids) is reached at.
PROVIDER_HOSTS = {"anthropic": "api.anthropic.com", "openai": "api.openai.com", "openrouter": "openrouter.ai",
                  "ollama-cloud": "ollama.com"}


@dataclass
class Check:
    name: str
    ok: bool | None  # True pass, False must be fixed, None information only
    detail: str
    fix: str = ""
    section: str = ""

    def line(self) -> str:
        mark = {True: "✅", False: "❌", None: "•"}[self.ok]
        out = f"{mark} {self.name}: {self.detail}"
        return out + (f"\n   → {self.fix}" if self.fix and self.ok is not True else "")


class Probes:
    """The real Mac and network. Tests replace these methods."""

    def accessibility(self) -> bool:
        from ApplicationServices import AXIsProcessTrusted

        return bool(AXIsProcessTrusted())

    def screen_recording(self) -> bool:
        import Quartz

        return bool(Quartz.CGPreflightScreenCaptureAccess())

    def first_frame(self) -> str:
        """"" when the screen stream delivers a frame, else why not."""
        from wingman.live.headless import first_frame_problem
        from wingman.live.screen_stream import ScreenStream

        screen = ScreenStream(fps=4).start()
        try:
            return first_frame_problem(screen, timeout=5.0)
        finally:
            screen.stop()

    def input_monitoring(self) -> bool:
        from wingman.control import Control

        c = Control()
        try:
            return c.start()
        finally:
            c.stop()

    def microphone(self) -> bool | None:
        """Authorized or not, None if it cannot be read without asking."""
        try:
            from AVFoundation import AVCaptureDevice, AVMediaTypeAudio
        except ImportError:
            return None
        status = AVCaptureDevice.authorizationStatusForMediaType_(AVMediaTypeAudio)
        return {3: True, 1: False, 2: False}.get(int(status))  # authorized / restricted / denied; 0 = not asked

    def chrome_automation(self) -> bool | None:
        return None  # cannot be read without the system asking; the fix line says how to look

    def browser_automation(self, ask: bool = False) -> list[tuple[str, str]]:
        """(browser, "allowed" | "not allowed" | "not asked" | "unknown") for each running browser: may Wingman send
        it a web address (open_url). Read without asking; ask=True shows macOS's question for each one not asked."""
        from wingman.browsers import MacBrowsers
        from wingman.perception import running_apps

        b = MacBrowsers()
        out = []
        for name, pid in running_apps():
            if b.is_browser(pid) and (name, status := b.permission(pid, ask)) not in out:
                out.append((name, status))
        return out

    def asked_for(self) -> str:
        """The app macOS asks on behalf of: "" when Wingman runs as its own app, else the app it runs inside (the
        terminal: macOS's Automation question and setting name that app, not Wingman)."""
        import sys

        if ".app/Contents/" in sys.executable:  # the Wingman app bundle: macOS asks for Wingman itself
            return ""
        from wingman.perception import app_name_for, host_app_pid

        pid = host_app_pid()
        return (app_name_for(pid) if pid is not None else "") or "your terminal app"

    def ollama(self, base_url: str) -> tuple[str | None, dict[str, int]]:
        """(version, {model tag: size in bytes}); version None when Ollama does not answer."""
        from wingman.net import http_client

        base = base_url.rstrip("/")
        try:
            with http_client(timeout=3) as http:
                version = http.get(f"{base}/api/version").json().get("version")
                tags = http.get(f"{base}/api/tags").json().get("models", [])
        except Exception:  # noqa: BLE001 - not reachable
            return None, {}
        return version, {m.get("name", ""): int(m.get("size") or 0) for m in tags}

    def key_set(self, profile) -> bool:
        try:
            return bool(profile.api_key()) if profile.key_provider or profile.api_key_env else True
        except RuntimeError:
            return False

    def ram_bytes(self) -> int:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")

    def key_saved(self, provider: str) -> bool:
        from wingman import secrets

        return secrets.has(provider)

    def inspection(self, host: str):
        """net.Inspection for `host`: TLS handshakes only, nothing sent."""
        from wingman import net

        return net.inspection(host)

    def whisper(self, model: str) -> Path | None:
        """The cached folder of the voice model, read from the disk (None: not cached)."""
        from wingman.live.ears import whisper_cache

        return whisper_cache(model)


def run_checks(settings, config_path: Path, probes: Probes | None = None) -> list[Check]:
    probes = probes or Probes()
    checks: list[Check] = []
    add = checks.append

    # --- permissions
    perm = "permissions"
    ok = probes.accessibility()
    add(Check("Accessibility", ok, "read apps' elements, press, type", PRIVACY.format("Accessibility"), perm))
    ok = probes.screen_recording()
    add(Check("Screen Recording", ok, "screenshots and window pixels", PRIVACY.format("Screen Recording"), perm))
    if ok:
        problem = probes.first_frame()
        add(Check("Screen capture", not problem, problem or "a frame arrived",
                  "try again; if it keeps failing, restart the terminal app", perm))
    ok = probes.input_monitoring()
    add(Check("Input Monitoring", ok, "Esc Esc to stop, the talk key, noticing when you take over",
              PRIVACY.format("Input Monitoring"), perm))
    mic = probes.microphone()
    add(Check("Microphone", None, "needed for voice only; " + {True: "allowed", False: "not allowed",
              None: "status cannot be read without asking"}[mic], PRIVACY.format("Microphone"), perm))
    auto = probes.chrome_automation()
    add(Check("Automation for Google Chrome", None, "needed by `wingman bench` only (it opens and closes its tabs); "
              + {True: "allowed", False: "not allowed", None: "cannot be read without macOS asking"}[auto],
              "System Settings → Privacy & Security → Automation → your terminal app → Google Chrome", perm))

    browsers = probes.browser_automation()
    if not browsers:
        add(Check("Automation for opening pages", None, "no browser is running: checked when one is", "", perm))
    else:
        said = "; ".join(f"{name}: {status}" for name, status in browsers)
        states = {status for _, status in browsers}
        ok = False if "not allowed" in states else None if states - {"allowed"} else True
        fix = ("System Settings → Privacy & Security → Automation → Wingman (or your terminal app) → each browser"
               if "not allowed" in states else ASK_HOW)
        add(Check("Automation for opening pages", ok, f"open_url sends the task's browser its pages; {said}", fix,
                  perm))

    # --- models
    roles = {role: settings.role_profile(role) for role in ("reactive", "deliberate", "coder", "triage", "verify")}
    if settings.deep_coder_profile() is not None:  # the fast coder repairs, the deep one writes first programs
        first = settings.coder_first == "deep"
        roles["coder (repairs)" if first else "coder"] = roles.pop("coder")
        roles["coder (first programs)" if first else "coder (deep)"] = settings.deep_coder_profile()
    ollama_urls = sorted({p.base_url for p in roles.values() if p.provider == "ollama"})
    pulled: dict[str, dict[str, int]] = {}
    for url in ollama_urls:
        version, models = probes.ollama(url)
        pulled[url] = models
        if version is None:
            add(Check("Ollama", False, f"not answering at {url}", "start it: `ollama serve` (or open the Ollama app)",
                      "models"))
        else:
            note = "" if _at_least(version, OLLAMA_REPORTED_MIN) else \
                f"; qwen4 was reported to need {OLLAMA_REPORTED_MIN} or later"
            add(Check("Ollama", True if not note else None, f"version {version} at {url}{note}",
                      "update Ollama from ollama.com" if note else "", "models"))
    for role, p in roles.items():
        if p.provider == "ollama":
            models = pulled.get(p.base_url, {})
            present = p.model in models or f"{p.model}:latest" in models
            reachable = bool(models) or probes.ollama(p.base_url)[0] is not None
            detail = f"{p.name} ({p.model}): " + ("pulled" if present else "not pulled" if reachable else
                                                   "Ollama not answering")
            add(Check(f"role {role}", present, detail, f"ollama pull {p.model}", "models"))
        else:
            ok = probes.key_set(p)
            from wingman import secrets

            env = p.api_key_env or (secrets.PROVIDERS[p.key_provider].env if p.key_provider else "")
            add(Check(f"role {role}", ok, f"{p.name} ({p.provider}, {p.model}): "
                      + ("API key set (not called)" if ok else f"no API key ({env} is not set, none saved in Settings)"),
                      f"save the key in Settings ▸ API keys, or export {env}=...", "models"))
    weights = {(p.base_url, p.model) for p in roles.values() if p.provider == "ollama"}
    if len(weights) > 1:
        sizes = {m: pulled.get(url, {}).get(m) or pulled.get(url, {}).get(f"{m}:latest") or 0 for url, m in weights}
        total, ram = sum(sizes.values()), probes.ram_bytes()
        each = ", ".join(f"{m} {_gb(n)}" for m, n in sorted(sizes.items()))
        tight = ram and total > ram * 0.75
        add(Check("Memory", False if tight else None,
                  f"the roles use {len(weights)} different models at once ({each}): {_gb(total)} of {_gb(ram)} RAM",
                  "use the same model in more roles (e.g. qwen4 and qwen4-think share weights)", "models"))

    from wingman.prefs import Prefs  # noqa: PLC0415

    prefs = Prefs.load(Path(settings.home)) if settings.home is not None else Prefs()
    checks += _network_checks(settings, prefs, roles, probes)
    checks += _voice_checks(settings, probes)

    # --- what it has learned
    checks += _home_checks(settings.home)

    # --- config
    if config_path.exists():
        try:
            tomllib.loads(config_path.read_text())
        except (OSError, tomllib.TOMLDecodeError) as e:
            add(Check("Config", False, f"{config_path} does not parse: {e}", "fix the file, or move it away", "config"))
        else:
            add(Check("Config", True, f"{config_path}", "", "config"))
    else:
        add(Check("Config", None, f"{config_path} does not exist: built-in defaults are used",
                  "copy config.example.toml there to change a setting", "config"))
    for note in getattr(settings, "load_notes", []):  # retired settings and profiles, a role naming a gone model
        if note != prefs.unreadable:
            add(Check("Config", None, note, "remove it from the file (the default is used meanwhile)", "config"))
    if prefs.unreadable:
        add(Check("Prefs", False, prefs.unreadable, "choose cursor use again in Settings, or fix or move the file",
                  "config"))
    for note in prefs.retired:
        add(Check("Prefs", None, note, "nothing to do: the key is left in the file and does nothing", "config"))
    return checks


def cloud_hosts(settings, prefs, roles: dict, key_saved) -> dict[str, str]:
    """{host: provider id} of the cloud providers Wingman may reach: the roles' cloud models (a cloud tag of the local
    Ollama is relayed to ollama.com by the Ollama app), the advisor, and every provider with a saved key; minus the
    hidden providers."""
    from wingman import advisor, secrets

    found: dict[str, str] = {}
    profiles = list(roles.values())
    if getattr(prefs, "advisor_enabled", True):
        profiles.append(advisor.profile_for(getattr(prefs, "advisor_model", "") or settings.advisor_model, settings))
    for p in profiles:
        if p is None or p.local:
            continue
        if p.provider == "ollama":
            found.setdefault("ollama.com", "ollama-cloud")
        elif host := urlsplit(p.base_url).hostname:
            found.setdefault(host, p.key_provider or p.provider)
    for provider in secrets.PROVIDERS:
        if key_saved(provider):
            found.setdefault(PROVIDER_HOSTS[provider], provider)
    hidden = set(getattr(prefs, "hidden_providers", []) or [])
    return {h: p for h, p in found.items() if p not in hidden}


def _network_checks(settings, prefs, roles: dict, probes) -> list[Check]:
    out = []
    for host, provider in sorted(cloud_hosts(settings, prefs, roles, probes.key_saved).items()):
        found = probes.inspection(host)
        if found.inspected:
            out.append(Check(f"Connection to {host}", None, found.line(),
                             "use another network for it, or a model on this Mac", "network"))
        elif found.inspected is False:
            out.append(Check(f"Connection to {host}", True, "not inspected (its certificate verifies with the public "
                             "roots)", "", "network"))
        else:
            out.append(Check(f"Connection to {host}", None, f"could not check: {found.problem}", "", "network"))
    return out


def _voice_checks(settings, probes) -> list[Check]:
    model = getattr(settings, "voice_model", "")
    if not model:
        return []
    cached = probes.whisper(model)
    if cached is not None:
        return [Check("Voice model", True, f"{model}: cached at {cached}; loaded from there with Hugging Face offline",
                      "", "voice")]
    return [Check("Voice model", None, f"{model}: not cached; the first start with voice downloads it (about 1.6 GB) "
                  "from huggingface.co", "", "voice")]


def _home_checks(home: Path) -> list[Check]:
    from wingman.memory import CapabilityStore, Memory
    from wingman.skills import SkillStore

    out = []
    try:
        home.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=home, prefix=".doctor-"):
            pass
        writable = True
    except OSError as e:
        writable = False
        out.append(Check("Home", False, f"{home} is not writable: {e}", f"chmod u+w {home}", "home"))
    if writable:
        skills = SkillStore(home).all()
        try:
            lessons = len(Memory(home).lessons())
        except ValueError:
            lessons = 0
        counts = (f"{len(skills)} skills, {lessons} lessons, "
                  f"{len(CapabilityStore(home).load())} capability records")
        out.append(Check("Home", True, f"{home}: {counts}", "", "home"))
        disabled = [s.name for s in skills if not s.enabled]
        if disabled:
            out.append(Check("Skills", None, f"disabled after failing: {', '.join(disabled)}",
                             "`wingman memory remove NAME` (it is learned again from a task that works)", "home"))
    return out


HF_HOST = "huggingface.co"


def get_reactive_model(name: str, log=print, inspect=None, download=None) -> str:
    """`wingman doctor --get-reactive-model NAME`: download one of the known local reactive models (live/reactive.py's
    table: holo, lfm, or their repo ids) into the Hugging Face cache. Any other name is refused. The inspected-connection
    check of huggingface.co runs first and is said; no Hugging Face token is sent (the models are public). Returns the
    cached folder; raises ValueError for an unknown name."""
    from wingman.live.reactive import LOCAL_MODELS

    wanted = name.strip()
    repo = LOCAL_MODELS.get(wanted.lower()) or next(
        (r for r in LOCAL_MODELS.values() if wanted in (r, r.split("/")[-1])), None)
    if repo is None:
        known = ", ".join(f"{k} ({r})" for k, r in LOCAL_MODELS.items())
        raise ValueError(f"{name!r} is not a known reactive model; known: {known}")
    found = (inspect or Probes().inspection)(HF_HOST)
    if found.inspected:
        log(f"🔍 {found.line()} (no token is sent; the download itself is public)")
    elif found.inspected is False:
        log(f"{HF_HOST}: not inspected (its certificate verifies with the public roots)")
    else:
        log(f"{HF_HOST}: could not check whether it is inspected ({found.problem})")
    if download is None:
        try:
            from huggingface_hub import snapshot_download
        except ImportError:
            raise RuntimeError("the local reactive model needs mlx-vlm: uv sync --extra fast-local") from None

        def download(r):
            return snapshot_download(r, token=False)  # never a saved HF token
    log(f"downloading {repo} into the Hugging Face cache ...")
    path = str(download(repo))
    log(f"{repo}: ready ({path})")
    return path


def verdict(checks: list[Check]) -> str:
    bad = sum(1 for c in checks if c.ok is False)
    return "ready" if not bad else f"{bad} thing{'s' if bad != 1 else ''} to fix"


def report(checks: list[Check]) -> str:
    return "\n".join([c.line() for c in checks] + ["", verdict(checks)])


def as_json(checks: list[Check]) -> dict:
    return {"verdict": verdict(checks), "ready": verdict(checks) == "ready", "checks": [asdict(c) for c in checks]}


def _at_least(version: str, minimum: str) -> bool:
    def parts(v: str) -> tuple:
        return tuple(int(x) for x in v.split("-")[0].split(".") if x.isdigit())
    try:
        return parts(version) >= parts(minimum)
    except ValueError:
        return True


def _gb(n: int) -> str:
    return f"{n / 1e9:.0f} GB" if n else "? GB"
