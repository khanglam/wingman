"""The advisor: a much stronger cloud model, asked only when the local model is in trouble.

The local models do the ordinary work. The advisor (Anthropic, OpenAI, OpenRouter or Ollama Cloud, picked in
Settings with its key in the Keychain) is called at three points, never on a task that is going fine:

- **Stuck** (the escalation ladder's second opinion): it gets the request, a screenshot (the whole main display, or
  only the target window with `advisor_view = "window"`), the target window's elements as text, what was tried and
  how each try ended, the last check lines, the matching lessons and what the local model can and cannot do. It
  replies with a diagnosis and a short numbered plan naming elements by their visible labels, or a point on its
  screenshot, which is converted to screen points here and shown to the local model in its own screenshot's pixels.
- **Take over briefly**: still stuck after the advice, it drives the step loop itself for a few passes (same step
  protocol, same guards and confirmations), then hands back.
- **Code**: when a routine must be written, it writes the first program (the local fast coder repairs it; a repair
  that fails twice goes back to it).

What leaves the Mac is logged every time: one plain line in the transcript, and in run.jsonl the whole request
minus the image bytes, with the image saved beside it in the run folder. Password fields are masked in every
screenshot (black boxes) and their values never appear in the text. Keys, audio and the files under ~/.wingman are
never sent (the lessons matching the page are, as text).

No advisor configured (or no key, or "never"): nothing here is called and the local models do everything, as before.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterator

from PIL import Image, ImageDraw

from wingman.config import ADVISOR_VIEW, ADVISOR_WHEN, ModelProfile, Settings
from wingman.perception import Geometry, Observation, draw_marks, to_jpeg

PROVIDER_IDS = ("anthropic", "openai", "openrouter", "ollama-cloud")
# The default advisor per provider: each one's strongest generally available model with image input, as listed on
# 2026-12-17 (platform.claude.com models overview; developers.openai.com/api/docs/models; openrouter.ai/api/v1/models;
# ollama.com/api/show capabilities). Settings can name any other model.
DEFAULT_MODELS = {
    "anthropic": "claude-opus-5-5",
    "openai": "gpt-6.3-astra",
    "openrouter": "anthropic/claude-opus-5.5",
    "ollama-cloud": "kimi-k3.1-pro",
}
# Screenshots are scaled so the long edge is at most this. 1568 px is the largest image every current Claude model
# reads without resizing it (the "standard" tier; the high-resolution tier goes to 2576) and well inside OpenAI's and
# Ollama's limits. A 14" MacBook display (1512 x 982 points, 3024 x 1964 pixels) becomes 1568 x 1018: about one image
# pixel per screen point, so 11-13 pt interface text stays legible at roughly 1,500-2,000 image tokens.
LONG_EDGE = 1568
JPEG_QUALITY = 85
MAX_ELEMENTS = 150
MISSING = "an advisor could help here: add one in Settings"

SYSTEM = """You advise Wingman, a small local model that operates a Mac app for its user. It is stuck: it keeps
trying without getting closer to what the user asked. You see a screenshot it does not have. Find out what is really
going wrong and give it a plan it can follow.

What the local model can do (its limits):
- It reads only the target window, as a list of elements: role, visible text, position. It gets a screenshot only
  when that list is poor or an action changed nothing. It cannot see other windows.
- Its actions: click / double_click / right_click an element by its visible text (or a point on its screenshot),
  type into a field (replaces what is in it), select an option in a pop-up, key (shortcuts such as cmd+l, return,
  tab, escape), scroll, open_app, open_url, wait. Risky actions (send, delete, buy, submit) ask the user first.
- It follows short plans well and long ones badly.

Reply in exactly this format and nothing else:
DIAGNOSIS: <one or two sentences: what is really going wrong>
PLAN:
1. <one action: name the element by its visible text in double quotes, e.g. click "Sign in">
2. ...
At most 6 steps. Where what must be clicked has no element in the list (a canvas, a picture), give the point on
the screenshot as (x, y) in its pixels. Black boxes are password fields: never ask for or type a password."""


def profile_for(spec: str, settings: Settings) -> ModelProfile | None:
    """The advisor's model profile from what Settings or the config file holds: the name of a model in the model list
    (added in Settings, or a config / built-in profile) that runs in the cloud and sees images; "provider:model"
    ("anthropic:claude-opus-5-5", "openrouter:anthropic/claude-opus-5.5", "ollama-cloud:kimi-k3.1-pro"; split at the
    first colon); or a bare provider id (its default model). A model-list name is looked up first (Settings refuses
    names that read as "provider:model"). None for "" or anything else (a local model is not an advisor: it would be
    no stronger than the local models; one that cannot see its screenshot is no use)."""
    from wingman.secrets import PROVIDERS

    spec = (spec or "").strip()
    if not spec:
        return None
    if spec in settings.models:
        return as_advisor(settings.models[spec], settings)
    provider, _, model = spec.partition(":")
    provider = provider.strip().lower()
    if provider not in PROVIDER_IDS:
        return None
    model = model.strip() or DEFAULT_MODELS[provider]
    kind = {"anthropic": "anthropic", "openai": "openai"}.get(provider, provider)
    extra: dict = {}
    if provider == "anthropic":
        extra["effort"] = settings.advisor_effort or None
        if re.match(r"claude-(opus-5|fable-5|sonnet-5-5)", model):
            extra["fallbacks"] = "default"  # a refusal is retried server-side on a fallback model (beta)
    elif provider == "openai":
        extra["effort"] = settings.advisor_effort or None
    elif provider == "ollama-cloud":
        extra["num_ctx"] = 65536
    return ModelProfile(name=f"advisor ({PROVIDERS[provider].label} {model})", provider=kind, model=model,
                        api_key_env=PROVIDERS[provider].env, vision=True, json_mode=False,
                        max_tokens=settings.advisor_max_tokens, timeout=settings.advisor_timeout, temperature=0.0,
                        **extra)


def as_advisor(p: ModelProfile, settings: Settings) -> ModelProfile | None:
    """A model-list entry as the advisor uses it: its own provider, key, model and thinking, with room for a long
    answer (the advisor's output cap and timeout, if the entry's are smaller) and plain text out. None if it runs on
    this Mac or cannot see images."""
    if p.local or not p.vision:
        return None
    effort = p.effort or (settings.advisor_effort or None if p.provider in ("anthropic", "openai") else None)
    return replace(p, json_mode=False, effort=effort, max_tokens=max(p.max_tokens, settings.advisor_max_tokens),
                   timeout=max(p.timeout, settings.advisor_timeout))


@dataclass
class Choice:
    """What Settings says about the advisor right now."""

    profile: ModelProfile | None
    when: str = "auto"
    view: str = "screen"
    why_not: str = ""          # why there is no advisor to call ("" when there is one)
    chose_none: bool = False   # the owner turned it off ("never", or disabled): nothing to suggest

    @property
    def provider(self) -> str:
        return self.profile.key_provider if self.profile is not None else ""

    @property
    def label(self) -> str:
        from wingman.models import provider_label

        return f"{provider_label(self.profile)} {self.profile.model}" if self.profile is not None else ""


@dataclass
class Advice:
    """The advisor's reply: a diagnosis and numbered steps. A step that names a point keeps it in screen points
    ("{P0}" in its text), converted to the local model's own screenshot pixels whenever it is shown."""

    diagnosis: str
    steps: list[str]
    points: list[tuple[float, float]] = field(default_factory=list)  # screen points, by index of {Pn}
    raw: str = ""

    def render(self, geometry: Geometry | None = None, coord_scale: int = 0) -> str:
        steps = [re.sub(r"\{P(\d+)\}", lambda m: self._point(int(m.group(1)), geometry, coord_scale), s)
                 for s in self.steps]
        plan = " ".join(f"{i}. {s}" for i, s in enumerate(steps, start=1))
        return f"A stronger model looked at the screen. {self.diagnosis}" + (f" Plan: {plan}" if plan else "")

    def step_text(self, i: int) -> str:
        """Step i (0-based) for the transcript: a point in screen points."""
        return re.sub(r"\{P(\d+)\}", lambda m: "at screen point ({:.0f}, {:.0f})".format(*self.points[int(m.group(1))]),
                      self.steps[i])

    def _point(self, n: int, geometry: Geometry | None, coord_scale: int) -> str:
        px, py = self.points[n]
        if geometry is None:
            return "(a point you need a screenshot for: write {\"action\": \"look\"} first)"
        x, y = geometry.to_image(px, py)
        if coord_scale:
            x, y = x * coord_scale / geometry.image_w, y * coord_scale / geometry.image_h
            return f'at x={x:.0f}, y={y:.0f} on your 0-{coord_scale} grid'
        return f"at x={x:.0f}, y={y:.0f} in your screenshot"

    def lesson(self, where: str) -> str:
        """The advice as a lesson for next time here: its steps that name something by its text (a point does not
        carry over), else the diagnosis; "" when neither makes one."""
        from wingman.lessons import MAX_CHARS, rejection

        named = [s.rstrip(".") for s in self.steps if "{P" not in s and re.search(r"[\"“']", s)]
        for body in ("; then ".join(named[:3]), self.diagnosis.rstrip(".")):
            if not body:
                continue
            text = f"{where}, {body[:1].lower()}{body[1:]}."
            if len(text) <= MAX_CHARS and not rejection(text):
                return text
        return ""


POINT = re.compile(r"(?:\bat\s+(?:the\s+point\s+)?)?(?:\(\s*(\d{1,5}(?:\.\d+)?)\s*,\s*(\d{1,5}(?:\.\d+)?)\s*\)|"
                   r"\bx\s*[=:]\s*(\d{1,5}(?:\.\d+)?)\s*,?\s*(?:and\s+)?y\s*[=:]\s*(\d{1,5}(?:\.\d+)?))", re.IGNORECASE)


def parse_advice(reply: str, geometry: Geometry | None) -> Advice:
    """DIAGNOSIS / PLAN from the reply, tolerating the usual drift (markdown, bullets, a missing header). Points on
    the advisor's screenshot become screen points through `geometry` (the screenshot's own)."""
    text = re.sub(r"<think>.*?</think>", "", reply or "", flags=re.DOTALL).replace("**", "")
    m = re.search(r"DIAGNOSIS\s*:\s*(.+?)(?:\n\s*PLAN\s*:|\Z)", text, flags=re.IGNORECASE | re.DOTALL)
    diagnosis = " ".join((m.group(1) if m else "").split())
    plan_at = re.search(r"\bPLAN\s*:", text, flags=re.IGNORECASE)
    body = text[plan_at.end():] if plan_at else text
    steps, points = [], []
    for line in body.splitlines():
        s = re.match(r"\s*(?:\d+[.)]|[-*•])\s+(.+)", line)
        if not s:
            continue
        step = " ".join(s.group(1).split())

        def keep(pm: re.Match) -> str:
            x, y = float(pm.group(1) or pm.group(3)), float(pm.group(2) or pm.group(4))
            if geometry is None:
                return pm.group(0)
            points.append(geometry.to_points(x, y))
            return f"{{P{len(points) - 1}}}"

        steps.append(POINT.sub(keep, step))
    if not diagnosis:  # no header: the first sentence that is not a step
        rest = [l.strip() for l in text.splitlines() if l.strip() and not re.match(r"\s*(?:\d+[.)]|[-*•])\s", l)
                and not re.match(r"\s*PLAN\s*:", l, flags=re.IGNORECASE)]
        diagnosis = " ".join(" ".join(rest).split())[:400]
    return Advice(diagnosis[:400], steps[:6], points, reply)


def mask_secure(image: Image.Image, elements, geometry: Geometry, pad: int = 2) -> int:
    """Black boxes over every password field (Element.masked) on `image`, in place. Returns how many were drawn."""
    draw, n = ImageDraw.Draw(image), 0
    for e in elements:
        if not getattr(e, "masked", False):
            continue
        x0, y0 = geometry.to_image(e.x, e.y)
        x1, y1 = geometry.to_image(e.x + e.w, e.y + e.h)
        if x1 < 0 or y1 < 0 or x0 > image.width or y0 > image.height:
            continue
        draw.rectangle([x0 - pad, y0 - pad, x1 + pad, y1 + pad], fill=(0, 0, 0))
        n += 1
    return n


def shrink(image: Image.Image, long_edge: int = LONG_EDGE) -> Image.Image:
    edge = max(image.width, image.height)
    if edge <= long_edge:
        return image
    k = long_edge / edge
    return image.resize((max(1, round(image.width * k)), max(1, round(image.height * k))), Image.LANCZOS)


def capture_screen(view: str, session, obs: Observation | None) -> tuple[Image.Image, Geometry, str]:
    """(image, its geometry, what it shows in words). The whole main display through screen_stream's own capture,
    which leaves out Wingman's panel and marker (everything above its capture anchor); or only the target window."""
    if view == "window" and obs is not None and obs.pid is not None:
        shot = session._grab_window(obs.pid)
        if shot is not None:
            full, (wx, wy, ww, wh) = shot
            return full, Geometry(full.width, full.height, ww, wh, wx, wy), f"the {obs.app or 'app'} window"
    from wingman.live import screen_stream

    raw, w_pt, h_pt = screen_stream.grab_main_display()
    return raw, Geometry(raw.width, raw.height, w_pt, h_pt), "the whole screen"


class Advisor:
    """Reads the advisor choice from Settings (prefs.json, else the config file) each time it is needed, so a change
    in Settings applies at once; makes and keeps its client; captures, masks and logs what is sent."""

    def __init__(self, settings: Settings, factory: Callable | None = None, capture: Callable | None = None,
                 has_key: Callable[[str], bool] | None = None, prefs: Callable[[], object] | None = None):
        self.s = settings
        self._factory = factory
        self._capture = capture or capture_screen
        self._has_key = has_key
        self._prefs = prefs
        self._clients: dict = {}
        self._lock = threading.Lock()
        self.suggested = False  # "an advisor could help here" was said in this session
        # The key was refused (HTTP 401/403): (the line said, the provider, a fingerprint of the refused key). The
        # advisor stays off for the session unless a different key is saved.
        self._refused: tuple[str, str, str] | None = None

    def choice(self) -> Choice:
        s = self.s
        spec, when, view, enabled = s.advisor_model, s.advisor_when, s.advisor_view, True
        p = self._read_prefs()
        if p is not None:
            enabled = bool(getattr(p, "advisor_enabled", True))
            spec = getattr(p, "advisor_model", "") or spec
            when = getattr(p, "advisor_when", when) or when
            view = getattr(p, "advisor_view", view) or view
        when = when if when in ADVISOR_WHEN else "auto"
        view = view if view in ADVISOR_VIEW else "screen"
        if not enabled or when == "never":
            return Choice(None, when, view, "turned off in Settings", chose_none=True)
        if not spec:
            return Choice(None, when, view, MISSING)
        profile = profile_for(spec, s)
        if self._refused is not None and profile is not None:
            line, provider, fingerprint = self._refused
            if provider == (profile.key_provider or profile.provider) and fingerprint == _fingerprint(profile):
                return Choice(None, when, view, line, chose_none=True)  # said once, when it was refused
            self._refused = None  # another key, or another provider: try it
        if profile is None:
            return Choice(None, when, view, f"the advisor {spec!r} is not a cloud model with image input; "
                                            "pick one in Settings")
        if not self._key_ok(profile):
            from wingman.models import provider_label

            return Choice(None, when, view, f"an advisor could help here: add a {provider_label(profile)} key in "
                                            "Settings")
        from wingman.live import spend

        ledger = spend.ledger()
        if blocked := ledger.blocked(profile):  # a hard cap: no hosted call is started (the line is said there)
            return Choice(None, when, view, blocked, chose_none=True)
        if when == "auto" and ledger.throttled():  # past the soft target: the local models carry on alone
            return Choice(None, when, view, f"hosted spend in the last hour is at the {spend.money(ledger.soft)} "
                                            "target, so the local models carry on without the advisor",
                          chose_none=True)
        return Choice(profile, when, view)

    def _read_prefs(self):
        if self._prefs is not None:
            return self._prefs()
        home = self.s.home
        if home is None or not (Path(home) / "prefs.json").exists():
            return None  # no Settings saved yet: the config file decides
        from wingman.prefs import Prefs

        return Prefs.load(Path(home))

    def _key_ok(self, profile: ModelProfile) -> bool:
        import os

        if profile.api_key_env and os.environ.get(profile.api_key_env):
            return True
        if profile.key_provider is None:
            return True  # needs no key of ours: a cloud model the local Ollama app relays, signed in there
        if self._has_key is not None:
            return self._has_key(profile.key_provider)
        from wingman import secrets

        return secrets.has(profile.key_provider)

    def client(self, profile: ModelProfile):
        key = (profile.provider, profile.model, profile.base_url, profile.max_tokens, profile.effort, profile.think)
        with self._lock:
            if key not in self._clients:
                from wingman.models import make_client

                inner = (self._factory or make_client)(profile)
                try:
                    inner.role = "advisor"          # its calls in the spend ledger
                    inner.says_own_errors = True    # a refused key is said by the advisor's own line (refused())
                except AttributeError:
                    pass
                self._clients[key] = _AuthWatch(inner, self, profile)
            return self._clients[key]

    def refused(self, profile: ModelProfile, status: int) -> str:
        """The provider did not accept the key: the advisor is off for the rest of the session (no retry at every
        stuck moment). Returns the one line to say."""
        from wingman.models import provider_label

        line = (f"The advisor is off for this session: {provider_label(profile)} did not accept the key (HTTP "
                f"{status}). Check it in Settings ▸ API keys.")
        self._refused = (line, profile.key_provider or profile.provider, _fingerprint(profile))
        return line

    # ------------------------------------------------------------------ the screenshot

    def screenshot(self, view: str, session, obs: Observation | None,
                   marks: bool = False) -> tuple[Image.Image, Geometry, str, int]:
        """(image, geometry, what it shows, password fields masked): captured, masked at full size, scaled to
        LONG_EDGE. With `marks`, element ids drawn on it (the step protocol's screenshots)."""
        image, geo, what = self._capture(view, session, obs)
        image = image.convert("RGB")
        masked = mask_secure(image, obs.elements if obs is not None else [], geo)
        small = shrink(image)
        geo = Geometry(small.width, small.height, geo.points_w, geo.points_h, geo.origin_x, geo.origin_y)
        if marks and obs is not None:
            small = draw_marks(small, obs.elements, geo)
        return small, geo, what, masked


def _fingerprint(profile: ModelProfile) -> str:
    """A short hash of the key the profile uses now ("" without one): tells a new key from the refused one."""
    import hashlib

    try:
        key = profile.api_key() or ""
    except RuntimeError:
        key = ""
    return hashlib.sha256(key.encode()).hexdigest()[:16] if key else ""


class _AuthWatch:
    """An advisor client that turns a refused key (HTTP 401/403) into the advisor switching itself off."""

    def __init__(self, inner, advisor: Advisor, profile: ModelProfile):
        self._inner, self._advisor, self._profile = inner, advisor, profile

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def _check(self, e: Exception):
        from wingman.models import ModelError

        if getattr(e, "status", 0) in (401, 403):
            return ModelError(self._advisor.refused(self._profile, e.status), e.status)
        return None

    def complete(self, *args, **kwargs) -> str:
        try:
            return self._inner.complete(*args, **kwargs)
        except Exception as e:
            if (off := self._check(e)) is not None:
                raise off from e
            raise

    def stream(self, *args, **kwargs):
        try:
            yield from self._inner.stream(*args, **kwargs)
        except Exception as e:
            if (off := self._check(e)) is not None:
                raise off from e
            raise


def advice_prompt(request: str, goal: str, app: str, title: str, tried: list[str], check: str, failures: str,
                  lessons: list[str], earlier: str, image_note: str, elements: list[str], api: str = "") -> str:
    parts = [f"REQUEST: {request}"]
    if goal and goal != request:
        parts.append(f"WHAT IT IS WORKING TOWARD: {goal}")
    parts.append(f"APP: {app or 'unknown'}" + (f"\nWINDOW TITLE: {title}" if title else ""))
    if api:
        parts.append("ITS NEXT TRY IS A SMALL PROGRAM, NOT STEPS. Advise how to change the program, using only "
                     f"this API (elements have no methods; act through w):\n{api}")
    if check:
        parts.append(f"ITS OWN LAST LOOK AT THE SCREEN: {check}")
    if failures:
        parts.append(f"WHY ITS PROGRAMS FAILED: {failures}")
    parts.append("WHAT IT TRIED, OLDEST FIRST (\"not done\" = refused before acting; \"NOTHING changed\" = it acted "
                 "and the screen stayed the same):\n" + ("\n".join(tried[-25:]) or "(nothing yet)"))
    if lessons:
        parts.append("WHAT IT LEARNED HERE BEFORE:\n" + "\n".join(f"- {l}" for l in lessons))
    if earlier:
        parts.append(f"YOUR EARLIER ADVICE IN THIS TASK (it did not get there): {earlier}")
    parts.append(image_note)
    parts.append("THE TARGET WINDOW'S ELEMENTS (what the local model reads; x, y = centre in the screenshot's "
                 "pixels):\n" + ("\n".join(elements) or "(none readable: a canvas or custom UI)"))
    parts.append("Reply with DIAGNOSIS and PLAN as instructed.")
    return "\n\n".join(parts)


class Sent:
    """Logs and records one advisor request: the plain line, the run.jsonl record without the image bytes, and the
    image saved in the run folder."""

    def __init__(self, session, choice: Choice):
        self.session, self.choice = session, choice

    def __call__(self, purpose: str, system: str, text: str, image: Image.Image | None, what: str, masked: int,
                 n: int, extra: str = "", client=None, started: float | None = None) -> None:
        from wingman.secrets import redact

        sess, c = self.session, self.choice
        shown = {"advice": "for advice", "step": "for the next step", "code": "to write the program"}[purpose]
        sent = (f"a screenshot of {what}" if image is not None else "no screenshot") + " and the window's text"
        if extra:
            sent += f" {extra}"
        masks = f" ({masked} password field{'s' if masked != 1 else ''} blacked out)" if masked else ""
        line = f"Asked the advisor ({c.label}) {shown}: sent {sent}{masks}"
        sess.log(f"🧭 {line}")
        name = None
        run_dir = getattr(sess, "run_dir", None)
        if image is not None and run_dir is not None:
            name = f"advisor-{n:02d}-{purpose}.jpg"
            try:
                (Path(run_dir) / name).write_bytes(to_jpeg(image, JPEG_QUALITY))
            except OSError:
                name = None
        record = {"event": "advisor", "purpose": purpose, "call": n, "provider": c.provider,
                  "model": c.profile.model if c.profile else "", "view": c.view, "shows": what,
                  "image": name, "image_size": [image.width, image.height] if image is not None else None,
                  "masked_fields": masked, "system": system, "text": redact(text), "line": line}
        usage = getattr(client, "last_usage", None)
        if usage is not None and started is not None:
            record["usage"] = {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
                               "seconds": round(usage.total_s, 2)}
        sess.record_event(record)


class AdvisorBrain:
    """The advisor as the live brain for a few passes (taking over): the same step protocol as the local brain, a
    masked screenshot of what Settings says (with element ids) on every pass, and each call logged."""

    always_looks = True

    def __init__(self, client, advisor: Advisor, session, choice: Choice, on_call: Callable[[], int]):
        self.client = client
        self.advisor, self.session, self.choice = advisor, session, choice
        self.profile = replace(client.profile, json_mode=False)
        self._on_call = on_call
        self._shot: tuple | None = None  # (image, what, masked) of this pass

    def screenshot(self, obs: Observation) -> Image.Image:
        image, geo, what, masked = self.advisor.screenshot(self.choice.view, self.session, obs, marks=True)
        obs.geometry = geo
        self._shot = (image, what, masked)
        return image

    def stream(self, system, prompt, image, cancel, *, stable: str = "", temperature: float | None = None,
               max_tokens: int | None = None) -> Iterator[str]:
        n = self._on_call()
        what, masked = (self._shot[1], self._shot[2]) if self._shot and image is not None else ("", 0)
        started = time.monotonic()
        jpeg = to_jpeg(image, JPEG_QUALITY) if image is not None else None
        extra = {"max_tokens": max_tokens} if max_tokens else {}
        try:
            yield from self.client.stream(system, prompt, jpeg, cancel, **({"stable": stable} if stable else {}),
                                          **extra)
        finally:
            Sent(self.session, self.choice)("step", system, f"{stable}\n\n{prompt}" if stable else prompt,
                                            image, what, masked, n, client=self.client, started=started)


class AdvisorCoder:
    """The advisor as the deep coder: author.write_routine's prompt as the local coder gets it, plus a masked
    screenshot; each call counted, logged and recorded. Raises ModelError past the task's call cap."""

    def __init__(self, client, advisor: Advisor, session, choice: Choice, on_call: Callable[[], int | None]):
        self.client, self.advisor, self.session, self.choice = client, advisor, session, choice
        self.profile = replace(client.profile, json_mode=False)
        self._on_call = on_call

    @property
    def last_usage(self):
        return getattr(self.client, "last_usage", None)

    def complete(self, system: str, text: str, image_jpeg: bytes | None = None, *, stable: str = "",
                 temperature: float | None = None, max_tokens: int | None = None) -> str:
        return "".join(self.stream(system, text, image_jpeg, stable=stable, max_tokens=max_tokens))

    def stream(self, system: str, text: str, image_jpeg: bytes | None = None, cancel=None, *, stable: str = "",
               temperature: float | None = None, max_tokens: int | None = None) -> Iterator[str]:
        from wingman.models import ModelError

        n = self._on_call()
        if n is None:
            raise ModelError("the advisor's calls for this task are used up")
        obs = None
        try:
            obs = self.session.observer.observe(vision=False, pid=self.session.target_pid)
        except Exception:  # noqa: BLE001 - masked from what can be read; the capture goes on
            pass
        image, _, what, masked = self.advisor.screenshot(self.choice.view, self.session, obs)
        started = time.monotonic()
        extra = {"max_tokens": max_tokens} if max_tokens else {}
        try:
            yield from self.client.stream(system, f"{text}\n\n(The screenshot shows {what}.)",
                                          to_jpeg(image, JPEG_QUALITY), cancel,
                                          **({"stable": stable} if stable else {}), **extra)
        finally:
            Sent(self.session, self.choice)("code", system, text, image, what, masked, n,
                                            "with the routine API, what was tried and observed", self.client, started)
