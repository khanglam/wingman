"""MLX (mlx-vlm) model-in-the-loop decision harness.

Per decision the MODEL looks at one frame and decides click/wait. Modes:
  gen      : fresh request (instruction + image), greedy generation up to max_tokens
  logit    : fresh request, ONE forward pass, compare first-token logits of click vs wait
  prefix   : instruction prefix KV-cached once; per frame only image+suffix prefilled (logit readout)
  prefixgen: same as prefix but with greedy generation (max_tokens) instead of logit readout
  rolling  : one growing context; each frame appended as a new user turn (+ assistant reply), logit readout
"""
import time
import mlx.core as mx
from mlx_vlm import load
from mlx_vlm.utils import prepare_inputs
from mlx_vlm.models import cache as cache_mod
from mlx_vlm.apc_adapters import clone_cache_entry

import os
PROMPTS = {
    "p0": ("Reaction test. Look at the large box. Reply with exactly one word: "
           "`click` if the box is green, otherwise `wait`."),
    "p1": ("Reaction time test. The big coloured box is red while you must wait and turns green when you must click. "
           "Blue screens are not the test: wait. Ignore the words written on the screen; judge only the colour of the box. "
           "Answer with one word: click (box is green) or wait (box is red, blue or anything else)."),
    "p2": ("What colour is the large box: green, red or blue? If it is green answer click. If it is red or blue answer wait. "
           "Answer with one word only."),
}
INSTR = PROMPTS[os.environ.get("PROMPT", "p1")]


def _first_tok(tok, word):
    for w in (word, " " + word, word.capitalize()):
        ids = tok.encode(w, add_special_tokens=False)
        if ids:
            yield ids[0]


class MLXDecider:
    def __init__(self, repo, max_tokens=3):
        t = time.perf_counter()
        self.model, self.processor = load(repo)
        self.load_s = time.perf_counter() - t
        self.repo = repo
        self.tok = self.processor.tokenizer if hasattr(self.processor, "tokenizer") else self.processor
        self.max_tokens = max_tokens
        self.click_ids = sorted(set(_first_tok(self.tok, "click")))
        self.wait_ids = sorted(set(_first_tok(self.tok, "wait")))
        self.prefix_cache = None
        self.roll = None
        self.eos = set()
        e = getattr(self.tok, "eos_token_id", None)
        if isinstance(e, int):
            self.eos.add(e)
        for s in ("<|im_end|>", "<end_of_utterance>", "<|endoftext|>"):
            i = self.tok.convert_tokens_to_ids(s) if hasattr(self.tok, "convert_tokens_to_ids") else None
            if isinstance(i, int) and i >= 0 and i != getattr(self.tok, "unk_token_id", None):
                self.eos.add(i)

    # ---------- prompt ----------
    def _template(self, messages, gen=True):
        kw = dict(add_generation_prompt=gen, tokenize=False)
        for obj in (self.processor, self.tok):
            for extra in ({"enable_thinking": False}, {}):
                try:
                    return obj.apply_chat_template(messages, **extra, **kw)
                except Exception:
                    pass
        raise RuntimeError("no chat template")

    def full_prompt(self):
        msgs = [{"role": "user", "content": [{"type": "text", "text": INSTR}, {"type": "image"}]}]
        return self._template(msgs)

    def inputs(self, img, prompt=None):
        inp = prepare_inputs(self.processor, images=[img], prompts=[prompt or self.full_prompt()])
        mx.eval([v for v in inp.values() if isinstance(v, mx.array)])
        return inp

    def _media_start(self, ids):
        cfg = self.model.config
        cands = set()
        for k in ("vision_start_token_id", "image_token_id", "image_token_index", "boi_token_id",
                  "image_start_token_id"):
            v = getattr(cfg, k, None)
            if isinstance(v, int):
                cands.add(v)
        for s in ("<fake_token_around_image>", "<|image_start|>", "<image>", "<|vision_start|>"):
            try:
                i = self.tok.convert_tokens_to_ids(s)
                if isinstance(i, int) and i >= 0 and i != getattr(self.tok, "unk_token_id", None):
                    cands.add(i)
            except Exception:
                pass
        for j, t in enumerate(ids):
            if t in cands:
                return j
        raise RuntimeError("no media token found")

    # ---------- core forward ----------
    def _embed(self, inp):
        ids = inp["input_ids"]
        pv = inp.get("pixel_values")
        mask = inp.get("attention_mask")
        extra = {k: v for k, v in inp.items() if k not in ("input_ids", "pixel_values", "attention_mask")}
        emb = self.model.get_input_embeddings(ids, pv, mask=mask, **extra)
        kw = {k: v for k, v in emb.to_dict().items() if k != "inputs_embeds" and v is not None}
        return ids, emb.inputs_embeds, kw

    def _lm(self, ids, embeds, cache, kw):
        lm = self.model.language_model
        if hasattr(lm, "_position_ids"):
            lm._position_ids = None
            lm._rope_deltas = None
        out = lm(ids, inputs_embeds=embeds, cache=cache, logits_to_keep=1, **kw)
        return out.logits[:, -1, :]

    def _readout(self, logits):
        lp = logits - mx.logsumexp(logits, axis=-1, keepdims=True)
        c = mx.logsumexp(lp[0, mx.array(self.click_ids)])
        w = mx.logsumexp(lp[0, mx.array(self.wait_ids)])
        top = mx.argmax(lp[0])
        mx.eval(c, w, top)
        return float(c.item()), float(w.item()), int(top.item())

    def _greedy(self, logits, cache, t0):
        """Continue greedy decoding from first-token logits. Returns (text, ttft_s)."""
        y = mx.argmax(logits, axis=-1)
        mx.eval(y)
        ttft = time.perf_counter() - t0
        toks = [int(y.item())]
        lm = self.model.language_model
        for _ in range(self.max_tokens - 1):
            if toks[-1] in self.eos:
                break
            out = lm(y[None], cache=cache, logits_to_keep=1)
            y = mx.argmax(out.logits[:, -1, :], axis=-1)
            mx.eval(y)
            toks.append(int(y.item()))
        toks = [t for t in toks if t not in self.eos]
        return self.tok.decode(toks).strip(), ttft

    def _new_cache(self):
        return cache_mod.make_prompt_cache(self.model.language_model)

    @staticmethod
    def _clone(c):
        ev = []
        out = [clone_cache_entry(e, min_capacity_tokens=None, eval_targets=ev) for e in c]
        if ev:
            mx.eval(ev)
        return out

    # ---------- public decide ----------
    def decide(self, img, mode):
        """Returns dict(action, pre_ms, ttft_ms, total_ms, detail)."""
        t0 = time.perf_counter()
        if mode == "rolling":
            return self._decide_rolling(img, t0)
        inp = self.inputs(img)
        t_pre = time.perf_counter()
        ids, embeds, kw = self._embed(inp)
        if mode in ("prefix", "prefixgen"):
            P = self._media_start(ids[0].tolist())
            if self.prefix_cache is None or self.prefix_len != P:
                self._build_prefix(ids, embeds, kw, P)
            cache = self._clone(self.prefix_cache)
            logits = self._lm(ids[:, P:], embeds[:, P:], cache, kw)
        else:
            cache = self._new_cache()
            logits = self._lm(ids, embeds, cache, kw)
        if mode in ("gen", "prefixgen"):
            text, ttft = self._greedy(logits, cache, t0)
            t1 = time.perf_counter()
            action = "click" if text.lower().strip("`'\". ").startswith("click") else "wait"
            return dict(action=action, pre_ms=(t_pre - t0) * 1e3, ttft_ms=ttft * 1e3,
                        total_ms=(t1 - t0) * 1e3, detail=text, ntok=ids.shape[1])
        c, w, top = self._readout(logits)
        t1 = time.perf_counter()
        return dict(action="click" if c > w else "wait", pre_ms=(t_pre - t0) * 1e3,
                    ttft_ms=(t1 - t0) * 1e3, total_ms=(t1 - t0) * 1e3,
                    detail=f"lp_click={c:.2f} lp_wait={w:.2f} top={self.tok.decode([top])!r}",
                    ntok=ids.shape[1])

    def _build_prefix(self, ids, embeds, kw, P):
        cache = self._new_cache()
        kw2 = {k: v for k, v in kw.items()}
        self._lm(ids[:, :P], embeds[:, :P], cache, kw2)
        mx.eval([c.state for c in cache])
        self.prefix_cache, self.prefix_len = cache, P

    # rolling context: system/instruction once, then per frame: user(image) -> assistant(word)
    def reset_rolling(self):
        self.roll = None

    def _decide_rolling(self, img, t0):
        first = self.roll is None
        if first:
            msgs = [{"role": "user", "content": [{"type": "text", "text": INSTR}, {"type": "image"}]}]
            prompt = self._template(msgs)
        else:
            # continuation: close previous assistant turn already appended; new user turn with image
            msgs = [{"role": "user", "content": [{"type": "text", "text": "Next frame."}, {"type": "image"}]}]
            prompt = self._template(msgs)
            prompt = self._strip_preamble(prompt)
        inp = self.inputs(img, prompt)
        t_pre = time.perf_counter()
        ids, embeds, kw = self._embed(inp)
        if first:
            self.roll = dict(cache=self._new_cache(), pos=0, n=0)
        cache = self.roll["cache"]
        if "position_ids" in kw:
            kw["position_ids"] = kw["position_ids"] + self.roll["pos"]
            kw.pop("rope_deltas", None)
        logits = self._lm(ids, embeds, cache, kw)
        c, w, top = self._readout(logits)
        action = "click" if c > w else "wait"
        # append the model's own answer + end of turn to the context
        ans = self.tok.encode(action + self._eot(), add_special_tokens=False)
        a = mx.array([ans])
        lm = self.model.language_model
        if "position_ids" in kw:
            p_end = int(kw["position_ids"].max().item()) + 1
            pa = mx.broadcast_to(mx.arange(p_end, p_end + len(ans))[None, None, :], (3, 1, len(ans)))
            lm(a, cache=cache, logits_to_keep=1, position_ids=pa)
            self.roll["pos"] = p_end + len(ans)
        else:
            lm(a, cache=cache, logits_to_keep=1)
        mx.eval([x.state for x in cache])
        self.roll["n"] += 1
        t1 = time.perf_counter()
        off = getattr(cache[getattr(lm.model, "fa_idx", 0)], "offset", None)
        return dict(action=action, pre_ms=(t_pre - t0) * 1e3, ttft_ms=(t1 - t0) * 1e3,
                    total_ms=(t1 - t0) * 1e3, ntok=ids.shape[1],
                    detail=f"lp_click={c:.2f} lp_wait={w:.2f} ctx={off}")

    def _eot(self):
        for s in ("<|im_end|>\n", "<end_of_utterance>\n"):
            if self.tok.convert_tokens_to_ids(s.strip()) not in (None, getattr(self.tok, "unk_token_id", -1)):
                return s
        return "\n"

    def _strip_preamble(self, prompt):
        # drop BOS/system preamble so the continuation starts at the new user turn
        for marker in ("<|im_start|>user", "User:", "<|user|>"):
            i = prompt.find(marker)
            if i >= 0:
                return prompt[i:]
        return prompt
