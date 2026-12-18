"""Reactive models (fast) for the engine (engine.py): one look at a frame, a word back, every frame.

- OpenAIReactive: OpenAI gpt-4.1-mini over one keep-alive HTTPS client (net.http_client: the Mac's trust store),
  streamed Chat Completions, temperature 0, an answer of about 2 tokens. Sent the changed region of the window,
  128 px on its long edge (what the hosted test used). Its key comes from wingman.secrets and is never logged.
- LocalReactive: an mlx-vlm model in this process (Holo-3.1-4B, LFM2.5-VL-450M), 256 px of the whole window, one
  fresh request per frame with the instruction's tokens cached, a short greedy answer. Makes no network call: the
  model must already be in the Hugging Face cache (`wingman doctor --get-reactive-model NAME` downloads it).

The instruction is fixed and short and the model decides on every frame: no routine, no colour rule in code.
Where to click is read from the answer by point_of() alone (a separate track is choosing the pointing format).
"""

from __future__ import annotations

import copy
import io
import os
import re
import threading
import time

from wingman.actions import Action
from wingman.config import ModelProfile
from wingman.live.brains import BrainEvent, Frame, Observation, RequestBrain

# gpt-4.1-mini, Standard tier, USD per 1M tokens: input 0.40, cached input 0.10, output 1.60
# (developers.openai.com/api/docs/pricing, read 2026-12-17).
GPT41_MINI = {"input_usd_per_mtok": 0.40, "cached_input_usd_per_mtok": 0.10, "output_usd_per_mtok": 1.60}
LOCAL_MODELS = {"holo": "mlx-community/Holo-3.1-4B-4bit", "lfm": "mlx-community/LFM2.5-VL-450M-8bit"}
OPENAI_HOST = "api.openai.com"
KEY_WORDS = {"space", "return", "enter", "tab", "up", "down", "left", "right", "escape"}
# A real-time phase (live/handoff.py) may offer a few named keys, each its own one-word reply: single letters and
# these words, no modifiers, never Escape (Esc Esc stops Wingman). Arrows are held a moment (a character walking).
PHASE_KEY_WORDS = KEY_WORDS - {"escape"}
HOLD_KEYS, HOLD_S, MAX_PHASE_KEYS = {"left", "right", "up", "down"}, 0.25, 6


def phase_keys(keys) -> tuple[str, ...]:
    """The named keys a phase may offer, in order: a single letter or one of PHASE_KEY_WORDS; anything else is left
    out (a modifier, Escape, a word that is not a key)."""
    out: list[str] = []
    for k in keys or ():
        k = str(k).strip().lower()
        if (k in PHASE_KEY_WORDS or (len(k) == 1 and "a" <= k <= "z")) and k not in out:
            out.append(k)
    return tuple(out[:MAX_PHASE_KEYS])


def use_keys(brain, keys) -> None:
    """Offer these named keys (a phase) instead of `press`, or () for the usual offer."""
    brain.keys = phase_keys(keys)
    brain.words = offered(bool(getattr(brain, "clicks", False)), brain.keys)


def instruction(goal: str, key: str, clicks: bool = False, keys: tuple = ()) -> str:
    """The fixed instruction: look, the task, a one-word reply. Measured on rendered frames of the bench page
    (docs/experiments.md): this wording got Start, Wait, GO, Done and a false start right on Holo-3.1-4B, where
    "`press` to press space now, otherwise `wait`" missed every GO. With named keys each is a word of its own."""
    click = " or `click X Y` (X, Y from 0 to 1000 across and down the image)" if clicks else ""
    words = ", ".join(f"`{k}`" for k in keys) + ", `wait`" if keys else "`press` or `wait`"
    return f"Look at the screen. {goal.strip().rstrip('.')}. Reply with exactly one word: {words}{click}."


def context(obs: Observation) -> str:
    """What changes from frame to frame, after the image: the guidance line and the last results."""
    lines = []
    if obs.guidance:
        lines.append(f"Guidance: {obs.guidance}")
    if obs.results:
        lines.append("Last: " + " | ".join(obs.results))
    return "\n".join(lines)


POINTING = ("element", "pixel_mark", "grounding")  # how an answer names a place (the pointing track decides)


def point_of(text: str, frame: Frame | None, mode: str = "grounding",
             marks: list | None = None) -> tuple[float, float] | int | None:
    """Where an answer says to click, the one place that reads it. Modes:
    - "element": a numbered Accessibility element's id ("click 12", "click [12]"): returned as the int id. Only for a
      prompt that shows numbered elements (none does yet).
    - "pixel_mark": the id of a candidate mark found in the pixels (`marks`: [(id, (x, y) screen points)]); behind
      its own switch, off by default, and no detector is built yet (S1 leaves the seam).
    - "grounding": a point on a 0-1000 grid of the frame ("click 512 300", "(512, 300)", a tool call's
      {"x": 512, "y": 300}), as screen points (a grounding model: Holo, Offstage). A lone number is no point.
    None: no position."""
    nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text)]
    if mode == "pixel_mark":
        if nums and nums[0].is_integer():
            return next((pt for mid, pt in marks or [] if mid == int(nums[0])), None)
        return None
    if mode == "element":
        return int(nums[0]) if nums and nums[0].is_integer() else None
    if mode == "grounding" and len(nums) >= 2 and frame is not None:
        if not all(0 <= n <= 1000 for n in nums[:2]):
            return None
        g = frame.geometry
        return g.to_points(nums[0] * g.image_w / 1000.0, nums[1] * g.image_h / 1000.0)
    return None


def offered(clicks: bool, keys: tuple = ()) -> frozenset[str]:
    """The answer words the instruction offers (instruction()): only these are ever acted on."""
    base = {*keys, "wait"} if keys else {"press", "wait"}
    return frozenset(base | {"click"} if clicks else base)


def tools(clicks: bool) -> frozenset[str]:
    """The action kinds a Reactive model may cause, the same offer in the engine's terms."""
    return frozenset({"key", "click_at"} if clicks else {"key"})


def parse(text: str, obs: Observation, key: str, pointing: str = "grounding",
          words: frozenset[str] = frozenset({"press", "wait"})) -> BrainEvent:
    """The answer as an event. Only the words the instruction offered (`words`) count: "press" is always the set key
    (whatever follows it), "click" needs a point in the offered pointing mode. Anything else is a wait, marked
    invalid when it named something not offered (kept in `raw`)."""
    raw = text
    t = text.strip().strip("`'\".,!:").lower()
    now = time.monotonic()
    word = (re.match(r"[a-z]+", t) or [""])[0]

    def invalid(why: str) -> BrainEvent:
        return BrainEvent("action", obs, Action("wait"), raw=raw, decided=now, invalid=why)

    if word in ("press", "click", "done") and word not in words:
        return invalid(f"\"{word}\" was not offered")
    if word == "press":
        return BrainEvent("action", obs, Action("key", keys=key), raw=raw, decided=now)
    if word in words and word not in ("wait", "click", "done"):  # a named key of a phase
        hold = HOLD_S if word in HOLD_KEYS else None
        return BrainEvent("action", obs, Action("key", keys=word, seconds=hold), raw=raw, decided=now)
    if word == "click":
        where = point_of(t[5:], obs.frame, pointing)
        if isinstance(where, int):
            return BrainEvent("action", obs, Action("click", element=where), raw=raw, decided=now)
        if where is not None:
            return BrainEvent("action", obs, Action("click_at", x=where[0], y=where[1]), raw=raw, decided=now)
        return invalid("a click with no point on the 0-1000 grid")
    if word == "done":
        return BrainEvent("propose_done", obs, text=t[4:].strip(), raw=raw, decided=now)
    return BrainEvent("action", obs, Action("wait"), raw=raw, decided=now)


def decided(text: str, keys: tuple = ()) -> bool:
    """Enough of the answer has streamed to act on (a press needs no more; a click needs its numbers; a named key
    once it is whole and no longer key starts with it)."""
    t = text.strip().strip("`'\"").lower()
    w = t.strip(".,!: ")
    if keys and w in keys and not any(k != w and k.startswith(w) for k in (*keys, "wait")):
        return True
    return t.startswith(("press", "wait", "done")) and len(t) >= 4


def _jpeg(image, quality: int = 85) -> bytes:
    b = io.BytesIO()
    image.convert("RGB").save(b, "JPEG", quality=quality)
    return b.getvalue()


class InspectedConnection(RuntimeError):
    pass


class OpenAIReactive(RequestBrain):
    name = "gpt-4.1-mini"
    provider = "OpenAI"
    cloud = True
    max_inflight = 3
    view = "region"
    px = 128
    pointing = "grounding"  # told "click X Y" on a 0-1000 grid when the real-cursor switch is on
    keys: tuple = ()        # a phase's named keys (use_keys)

    def __init__(self, key: str = "space", clicks: bool = False, allowed_inspected: list | tuple = (),
                 overlap: int = 1, client=None, tls_inspected=None, max_tokens: int = 2):
        super().__init__()
        self.key, self.clicks = key, clicks
        self.words, self.tools = offered(clicks), tools(clicks)
        self.allowed_inspected = set(allowed_inspected)
        self.warm_connections = max(1, overlap)
        self.profile = ModelProfile(name="fast-openai", provider="openai", model="gpt-4.1-mini",
                                    api_key_env="OPENAI_API_KEY", vision=True, temperature=0.0, json_mode=False,
                                    timeout=20.0, max_tokens=12 if clicks else max_tokens, **GPT41_MINI)
        self._client = client
        self._tls_inspected = tls_inspected
        self.warm_usage: list = []  # the warming calls' usage: the engine meters them too
        self.warm_seconds: list[float] = []

    def client(self):
        if self._client is None:
            from wingman.models import OpenAICompatClient

            self._client = OpenAICompatClient(self.profile)
            self._client.role = "reactive model"  # its calls in the spend ledger
            self._client.own_backoff = True       # the engine's loop backs off and stops it (engine_frames)
        return self._client

    def check_connection(self) -> None:
        """Before the first send: refuse a host whose HTTPS is inspected (verifies only with the Mac's own store,
        not certifi's public roots) unless you allowed that host."""
        from wingman import net

        check = self._tls_inspected or net.tls_inspected
        if check(OPENAI_HOST) and OPENAI_HOST not in self.allowed_inspected:
            raise InspectedConnection(
                f"HTTPS to {OPENAI_HOST} is inspected on this network (its certificate is trusted only through a root "
                f"installed on this Mac), so the window would be readable by the network; add \"{OPENAI_HOST}\" to "
                "reactive_inspected_ok in the config file to allow it")

    def warm(self) -> None:
        """Check the connection, then open and warm as many connections as requests may be in flight (a cold first
        call costs a TLS handshake: measured here, not paid in a timed phase)."""
        from wingman.live.spend import CapReached

        self.check_connection()
        self.profile.api_key()  # no key: a plain error now, not on the first frame
        client = self.client()
        errors: list[str] = []
        capped: list[CapReached] = []
        self.warm_usage, self.warm_seconds = [], []  # this warming's (it is done again after each task)

        def one() -> None:
            t = time.monotonic()
            try:
                "".join(client.stream("Reply with one word.", "Say ok.", max_tokens=1))
                self.warm_usage.append(client.last_usage)
                self.warm_seconds.append(time.monotonic() - t)
            except CapReached as e:  # a spend cap: not a failure to start, the task pauses with its line
                capped.append(e)
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))

        threads = [threading.Thread(target=one) for _ in range(self.warm_connections)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        if capped and not self.warm_usage:
            raise capped[0]
        if errors and not self.warm_usage:
            raise RuntimeError(errors[0])

    def decide(self, obs: Observation) -> BrainEvent:
        """Acts on the word as soon as it has streamed (an early event), then reads the stream to its end for the
        usage, which comes last and is what the call is metered by."""
        client = copy.copy(self.client())  # its own usage record, over the one keep-alive connection pool
        image = _jpeg(obs.frame.image) if obs.frame is not None else None
        text = instruction(obs.goal, self.key, self.clicks, self.keys)
        extra = context(obs)
        got, first, sent = "", None, False
        for delta in client.stream("You operate a computer by looking at it.", text + ("\n" + extra if extra else ""),
                                   image):
            if first is None:
                first = time.monotonic()
            got += delta
            if not sent and decided(got, self.keys) and not self.clicks:
                sent = True
                early = parse(got, obs, self.key, self.pointing, self.words)
                early.first_token = first
                self._emit(early)
        if not sent:
            event = parse(got, obs, self.key, self.pointing, self.words)
            event.first_token = first
            self._emit(event)
        return BrainEvent("usage", obs, usage=client.last_usage, raw=got, decided=time.monotonic())


class LocalReactive(RequestBrain):
    """An mlx-vlm model in this process. All of its work runs on one thread (mlx)."""

    provider = "local"
    cloud = False
    profile = None
    max_inflight = 1
    single_thread = True
    view = "window"
    px = 256
    pointing = "grounding"  # Holo answers on a 0-1000 grid
    keys: tuple = ()        # a phase's named keys (use_keys)

    def __init__(self, which: str = "holo", key: str = "space", clicks: bool = False, max_tokens: int = 3,
                 repo: str | None = None):
        super().__init__()
        self.repo = repo or LOCAL_MODELS.get(which, which)
        self.name = self.repo.split("/")[-1].removesuffix("-4bit").removesuffix("-8bit")
        self.key, self.clicks = key, clicks
        self.words, self.tools = offered(clicks), tools(clicks)
        self.max_tokens = 16 if clicks else max_tokens
        self.model = self.processor = self.tok = None
        self._prefix: tuple | None = None   # (prefix token ids, cache)
        self.load_seconds = 0.0

    def warm(self) -> None:
        from PIL import Image

        t = time.monotonic()
        # Offline before anything of Hugging Face is imported (it reads the switch at import), and the model loaded
        # from its folder in the cache, never by its repo name: load(repo) asks huggingface.co about the repo.
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        try:
            from mlx_vlm import load
        except ImportError as e:
            raise RuntimeError("the local reactive model needs mlx-vlm: uv sync --extra fast-local") from e
        path = local_path(self.repo)
        if path is None:
            raise RuntimeError(f"{self.repo} is not downloaded yet: run `wingman doctor --get-reactive-model "
                               f"{self.repo}` once (it downloads the model; the brain itself never goes online)")
        self.model, self.processor = load(path)
        self.tok = getattr(self.processor, "tokenizer", self.processor)
        self._eos = _eos_ids(self.tok)
        blank = Image.new("RGB", (256, 160), (200, 200, 200))
        for _ in range(2):  # compile the kernels and fill the instruction's cache
            self._generate("Warm up. Reply with exactly one word: `wait`.", "", blank)
        self.load_seconds = time.monotonic() - t

    def decide(self, obs: Observation) -> BrainEvent:
        text, first = self._generate(instruction(obs.goal, self.key, self.clicks, self.keys), context(obs),
                                     obs.frame.image)
        event = parse(text, obs, self.key, self.pointing, self.words)
        event.first_token = first
        return event

    # --- mlx plumbing (from the measured harness: fresh request per frame, the tokens before the image cached)

    def _generate(self, prefix: str, suffix: str, image) -> tuple[str, float]:
        import mlx.core as mx
        from mlx_vlm.utils import prepare_inputs

        content = [{"type": "text", "text": prefix}, {"type": "image"}]
        if suffix:
            content.append({"type": "text", "text": suffix})
        prompt = self._template([{"role": "user", "content": content}])
        inp = prepare_inputs(self.processor, images=[image], prompts=[prompt])
        ids = inp["input_ids"]
        pv, mask = inp.get("pixel_values"), inp.get("attention_mask")
        extra = {k: v for k, v in inp.items() if k not in ("input_ids", "pixel_values", "attention_mask")}
        emb = self.model.get_input_embeddings(ids, pv, mask=mask, **extra)
        kw = {k: v for k, v in emb.to_dict().items() if k != "inputs_embeds" and v is not None}
        embeds = emb.inputs_embeds
        p = self._media_start(ids[0].tolist())
        head = tuple(ids[0, :p].tolist())
        if self._prefix is None or self._prefix[0] != head:
            cache = self._new_cache()
            self._lm(ids[:, :p], embeds[:, :p], cache, dict(kw))
            mx.eval([c.state for c in cache])
            self._prefix = (head, cache)
        cache = self._clone(self._prefix[1])
        logits = self._lm(ids[:, p:], embeds[:, p:], cache, kw)
        y = mx.argmax(logits, axis=-1)
        mx.eval(y)
        first = time.monotonic()
        toks = [int(y.item())]
        lm = self.model.language_model
        while len(toks) < self.max_tokens and toks[-1] not in self._eos:
            if decided(self.tok.decode([t for t in toks if t not in self._eos]), self.keys) and not self.clicks:
                break
            out = lm(y[None], cache=cache, logits_to_keep=1)
            y = mx.argmax(out.logits[:, -1, :], axis=-1)
            mx.eval(y)
            toks.append(int(y.item()))
        return self.tok.decode([t for t in toks if t not in self._eos]).strip(), first

    def _template(self, messages) -> str:
        for obj in (self.processor, self.tok):
            for extra in ({"enable_thinking": False}, {}):
                try:
                    return obj.apply_chat_template(messages, add_generation_prompt=True, tokenize=False, **extra)
                except Exception:  # noqa: BLE001 - try the next way
                    pass
        raise RuntimeError(f"{self.repo} has no chat template")

    def _media_start(self, ids: list[int]) -> int:
        cfg, cands = self.model.config, set()
        for k in ("vision_start_token_id", "image_token_id", "image_token_index", "boi_token_id", "image_start_token_id"):
            v = getattr(cfg, k, None)
            if isinstance(v, int):
                cands.add(v)
        for s in ("<fake_token_around_image>", "<|image_start|>", "<image>", "<|vision_start|>"):
            i = _token_id(self.tok, s)
            if i is not None:
                cands.add(i)
        return next((j for j, t in enumerate(ids) if t in cands), 0)

    def _lm(self, ids, embeds, cache, kw):
        lm = self.model.language_model
        if hasattr(lm, "_position_ids"):
            lm._position_ids = None
            lm._rope_deltas = None
        return lm(ids, inputs_embeds=embeds, cache=cache, logits_to_keep=1, **kw).logits[:, -1, :]

    def _new_cache(self):
        from mlx_vlm.models import cache as cache_mod

        return cache_mod.make_prompt_cache(self.model.language_model)

    @staticmethod
    def _clone(c):
        import mlx.core as mx
        from mlx_vlm.apc_adapters import clone_cache_entry

        ev: list = []
        out = [clone_cache_entry(e, min_capacity_tokens=None, eval_targets=ev) for e in c]
        if ev:
            mx.eval(ev)
        return out


def _token_id(tok, s: str) -> int | None:
    try:
        i = tok.convert_tokens_to_ids(s)
    except Exception:  # noqa: BLE001
        return None
    return i if isinstance(i, int) and i >= 0 and i != getattr(tok, "unk_token_id", None) else None


def _eos_ids(tok) -> set[int]:
    out = set()
    e = getattr(tok, "eos_token_id", None)
    if isinstance(e, int):
        out.add(e)
    for s in ("<|im_end|>", "<end_of_utterance>", "<|endoftext|>"):
        if (i := _token_id(tok, s)) is not None:
            out.add(i)
    return out


def local_path(repo: str) -> str | None:
    """The model's folder in the Hugging Face cache, or None when it is not there (no network asked)."""
    if os.path.isdir(repo):
        return repo
    try:
        from huggingface_hub import snapshot_download

        return snapshot_download(repo, local_files_only=True)
    except Exception:  # noqa: BLE001 - not there (or no huggingface_hub)
        return None


def cached(repo: str) -> bool:
    """The model's files are in the Hugging Face cache (no network asked)."""
    return local_path(repo) is not None


def download(name: str, log=print) -> str:
    """Download a local reactive model's model into the Hugging Face cache (you asked for it: a doctor action)."""
    repo = LOCAL_MODELS.get(name, name)
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        raise RuntimeError("the local reactive model needs mlx-vlm: uv sync --extra fast-local") from None
    log(f"downloading {repo} into the Hugging Face cache ...")
    path = snapshot_download(repo)
    log(f"{repo}: ready ({path})")
    return path


def make_reactive_model(settings):
    """The reactive model Settings name: "openai" (cloud) or a local model ("holo", "lfm", or an mlx-community repo)."""
    clicks = settings.reactive_real_cursor
    if settings.reactive_model == "openai":
        return OpenAIReactive(settings.reactive_key, clicks, settings.reactive_inspected_ok,
                              settings.reactive_overlap)
    return LocalReactive(settings.reactive_model, settings.reactive_key, clicks)
