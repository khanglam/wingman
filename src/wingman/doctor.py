"""`wingman doctor`: is Wingman ready on this Mac, and if not, exactly what to do.

Each check gives a mark, what the thing is for, and the fix as a command or a settings path. Everything that
touches the Mac or the network goes through `Probes`, so the checks can be tested with fakes. Nothing here
prompts for a permission, and nothing spends model tokens: hosted models are checked by whether their key is set.
"""

from __future__ import annotations

import os
import tempfile
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

PRIVACY = "System Settings → Privacy & Security → {} → enable your terminal app, then restart it"
STALE_SETTINGS = ("max_steps", "speed", "history_steps")  # read by nothing since run/chat use the live engine
OLLAMA_REPORTED_MIN = "0.40.21"  # the version qwen4 was run on here; reported as needed, not established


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

    def live_only_status(self, profile) -> str:
        from wingman.models import check_reachable

        return check_reachable(profile)

    def ram_bytes(self) -> int:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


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
        elif p.provider == "mlx-omni":
            status = probes.live_only_status(p)
            add(Check(f"role {role}", status.startswith("downloaded"), f"{p.name} ({p.model}): {status}",
                      f"uv run hf download {p.model}", "models"))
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

    # --- what it has learned
    checks += _home_checks(settings.home)

    # --- config
    if config_path.exists():
        try:
            keys = set(tomllib.loads(config_path.read_text()))
        except (OSError, tomllib.TOMLDecodeError) as e:
            add(Check("Config", False, f"{config_path} does not parse: {e}", "fix the file, or move it away", "config"))
            keys = set()
        else:
            add(Check("Config", True, f"{config_path}", "", "config"))
        stale = sorted(keys & set(STALE_SETTINGS))
        if stale:
            add(Check("Config", None, f"{', '.join(stale)} no longer do anything (run and chat use the live engine)",
                      "remove them; live_max_steps limits passes", "config"))
    else:
        add(Check("Config", None, f"{config_path} does not exist: built-in defaults are used",
                  "copy config.example.toml there to change a setting", "config"))
    return checks


def _home_checks(home: Path) -> list[Check]:
    from wingman.memory import CapabilityStore, Memory
    from wingman.skills import SkillStore
    from wingman.watchers import WatcherStore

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
        counts = (f"{len(skills)} skills, {lessons} lessons, {len(WatcherStore(home).all())} watchers, "
                  f"{len(CapabilityStore(home).load())} capability records")
        out.append(Check("Home", True, f"{home}: {counts}", "", "home"))
        disabled = [s.name for s in skills if not s.enabled]
        if disabled:
            out.append(Check("Skills", None, f"disabled after failing: {', '.join(disabled)}",
                             "`wingman skills rollback NAME` or `wingman skills rm NAME`", "home"))
    return out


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
