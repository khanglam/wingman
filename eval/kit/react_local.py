"""(a) Local reaction: a local vision model looks at one synthetic frame and decides click or wait.

Ported from eval/evidence/2026-12-17/react/ (mlx_harness.py, ollama_harness.py, bench_decide.py, ollama_bench.py,
react_sim.py, robust.py, rolling_growth.py, breakdown.py) with paths and output changed, nothing measured changed.

Loop designs (`--mode`), MLX:
  gen       fresh request (instruction + image), greedy generation up to 3 tokens
  logit     fresh request, ONE forward pass, compare the first-token log-probabilities of click vs wait
  prefix    the instruction's KV cache built once; per frame only image + suffix are read (logit readout)
  prefixgen as prefix, with greedy generation instead of the logit readout
  rolling   one growing context; each frame appended as a new user turn with the model's answer (reset at 40)
Ollama: gen (num_predict 3), tok1 (num_predict 1), logprob (1 token + top_logprobs readout).
`--gate` (sim only): the model is asked only when the frame changed since the last one it saw.

Subcommands:
  decide   per-decision latency and correctness on the 5 page states (blue, red, green, too soon, result)
  sim      simulated reaction test: red until a random switch, then green; reaction = decision done - switch
           + 15 ms capture + 10 ms click; a click before the switch is a false click
  robust   200 red frames in a row + perturbed frames (colour jitter, box shift, a cookie popup, JPEG q=20)
  rolling  rolling-context growth: n frames, no reset, every 10th green
  breakdown  where an MLX decision's time goes (processor, vision, prefill, decode)
"""

from __future__ import annotations

import io
import json
import os
import random
import statistics as st
import time

from . import frames as F
from .common import Result, package_versions, pct

PROMPTS = {
    "p0": ("Reaction test. Look at the large box. Reply with exactly one word: "
           "`click` if the box is green, otherwise `wait`."),
    "p1": ("Reaction time test. The big coloured box is red while you must wait and turns green when you must click. "
           "Blue screens are not the test: wait. Ignore the words written on the screen; judge only the colour of the box. "
           "Answer with one word: click (box is green) or wait (box is red, blue or anything else)."),
    "p2": ("What colour is the large box: green, red or blue? If it is green answer click. If it is red or blue answer wait. "
           "Answer with one word only."),
}
STATES = ["blue", "red", "green", "toosoon", "result"]


def _first_tok(tok, word):
    for w in (word, " " + word, word.capitalize()):
        ids = tok.encode(w, add_special_tokens=False)
        if ids:
            yield ids[0]


class MLXDecider:
    """mlx-vlm model in the loop (mlx_harness.py, unchanged apart from the instruction being a parameter)."""

    def __init__(self, repo, instr, max_tokens=3):
        import mlx.core as mx  # noqa: F401
        from mlx_vlm import load

        t = time.perf_counter()
        self.model, self.processor = load(repo)
        self.load_s = time.perf_counter() - t
        self.repo, self.instr = repo, instr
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

    def _template(self, messages, gen=True):
        kw = dict(add_generation_prompt=gen, tokenize=False)
        for obj in (self.processor, self.tok):
            for extra in ({"enable_thinking": False}, {}):
                try:
                    return obj.apply_chat_template(messages, **extra, **kw)
                except Exception:  # noqa: BLE001
                    pass
        raise RuntimeError("no chat template")

    def full_prompt(self):
        msgs = [{"role": "user", "content": [{"type": "text", "text": self.instr}, {"type": "image"}]}]
        return self._template(msgs)

    def inputs(self, img, prompt=None):
        import mlx.core as mx
        from mlx_vlm.utils import prepare_inputs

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
            except Exception:  # noqa: BLE001
                pass
        for j, t in enumerate(ids):
            if t in cands:
                return j
        raise RuntimeError("no media token found")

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
        import mlx.core as mx

        lp = logits - mx.logsumexp(logits, axis=-1, keepdims=True)
        c = mx.logsumexp(lp[0, mx.array(self.click_ids)])
        w = mx.logsumexp(lp[0, mx.array(self.wait_ids)])
        top = mx.argmax(lp[0])
        mx.eval(c, w, top)
        return float(c.item()), float(w.item()), int(top.item())

    def _greedy(self, logits, cache, t0):
        import mlx.core as mx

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
        from mlx_vlm.models import cache as cache_mod

        return cache_mod.make_prompt_cache(self.model.language_model)

    @staticmethod
    def _clone(c):
        import mlx.core as mx
        from mlx_vlm.apc_adapters import clone_cache_entry

        ev = []
        out = [clone_cache_entry(e, min_capacity_tokens=None, eval_targets=ev) for e in c]
        if ev:
            mx.eval(ev)
        return out

    def decide(self, img, mode):
        """Returns dict(action, pre_ms, ttft_ms, total_ms, detail, ntok)."""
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
        import mlx.core as mx

        cache = self._new_cache()
        kw2 = {k: v for k, v in kw.items()}
        self._lm(ids[:, :P], embeds[:, :P], cache, kw2)
        mx.eval([c.state for c in cache])
        self.prefix_cache, self.prefix_len = cache, P

    def reset_rolling(self):
        self.roll = None

    def _decide_rolling(self, img, t0):
        import mlx.core as mx

        first = self.roll is None
        if first:
            msgs = [{"role": "user", "content": [{"type": "text", "text": self.instr}, {"type": "image"}]}]
            prompt = self._template(msgs)
        else:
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
        for marker in ("<|im_start|>user", "User:", "<|user|>"):
            i = prompt.find(marker)
            if i >= 0:
                return prompt[i:]
        return prompt


class OllamaDecider:
    """A local Ollama server (ollama_harness.py). Ollama keeps the runner's KV cache and reuses the longest identical
    token prefix, so keeping the instruction identical and before the image gives a cached prefix for free. It also
    caches byte-identical images: feed `uniq` frames."""

    def __init__(self, model, instr, max_tokens=3, num_ctx=4096):
        import requests

        from .providers import _ollama_base

        self.url = _ollama_base() + "/api/chat"
        self.model, self.instr, self.max_tokens, self.num_ctx = model, instr, max_tokens, num_ctx
        self.s = requests.Session()
        self.roll = None
        self.prefix_cache = None
        self.load_s = None

    def reset_rolling(self):
        self.roll = None

    def decide(self, img, mode):
        import base64

        t0 = time.perf_counter()
        b = io.BytesIO()
        img.save(b, "PNG")
        b64 = base64.b64encode(b.getvalue()).decode()
        t_pre = time.perf_counter()
        n = {"gen": self.max_tokens, "tok1": 1, "logprob": 1}[mode]
        msgs = [{"role": "user", "content": self.instr, "images": [b64]}]
        body = dict(model=self.model, messages=msgs, stream=True, think=False, keep_alive="15m",
                    options=dict(temperature=0, num_predict=n, num_ctx=self.num_ctx, seed=0))
        if mode == "logprob":
            body.update(logprobs=True, top_logprobs=10)
        ttft, text, final, lps = None, "", None, []
        with self.s.post(self.url, json=body, stream=True, timeout=120) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line:
                    continue
                j = json.loads(line)
                c = j.get("message", {}).get("content", "")
                if c and ttft is None:
                    ttft = time.perf_counter() - t0
                text += c
                if j.get("logprobs"):
                    lps.extend(j["logprobs"])
                if j.get("done"):
                    final = j
        t1 = time.perf_counter()
        detail = text.strip()
        if mode == "logprob" and lps:
            tops = lps[0].get("top_logprobs", [])

            def best(word):
                v = [x["logprob"] for x in tops if x["token"].strip().strip("`").lower().startswith(word)]
                return max(v) if v else -99.0
            c, w = best("click"), best("wait")
            action = "click" if c > w else "wait"
            detail = f"lp_click={c:.2f} lp_wait={w:.2f} top={tops[0]['token'] if tops else None!r}"
        else:
            action = "click" if text.strip().lower().strip("`'\". ").startswith("click") else "wait"
        return dict(action=action, pre_ms=(t_pre - t0) * 1e3, ttft_ms=(ttft or (t1 - t0)) * 1e3,
                    total_ms=(t1 - t0) * 1e3, detail=detail,
                    ntok=final.get("prompt_eval_count") if final else None,
                    srv_prompt_ms=(final.get("prompt_eval_duration", 0) / 1e6) if final else None,
                    srv_eval_ms=(final.get("eval_duration", 0) / 1e6) if final else None,
                    srv_total_ms=(final.get("total_duration", 0) / 1e6) if final else None,
                    srv_load_ms=(final.get("load_duration", 0) / 1e6) if final else None)


def make_decider(provider, model, prompt, num_ctx):
    instr = PROMPTS[prompt]
    if provider == "mlx":
        return MLXDecider(model, instr)
    if provider == "ollama":
        from .providers import relays

        if relays(model):  # a cloud tag or a remote Ollama: not a local test, and not metered here
            raise SystemExit(f"{model} on Ollama leaves this Mac; the local reaction test takes local models only "
                             "(hosted models: `hosted ... --provider ollama --price IN,OUT`)")
        return OllamaDecider(model, instr, num_ctx=num_ctx)
    raise SystemExit("the local reaction test takes --provider mlx or ollama (hosted models: `hosted`)")


def _model_info(res: Result, a):
    q = ""
    for tag in ("-4bit", "-8bit", "-bf16", "q4_K_M", "q8_0", "fp16"):
        if tag in a.model:
            q = tag.strip("-")
    res.model(a.provider, a.model, quantisation=q or "as published",
              runtime=package_versions("mlx-vlm", "mlx") if a.provider == "mlx" else res.data["machine"]["ollama"])


def _settings(a, **extra):
    return {"prompt": a.prompt, "instruction": PROMPTS[a.prompt], "mode": a.mode, **extra,
            "frames": F.fingerprint()}


# ---------------------------------------------------------------------------------------------- decide (latency)
def cmd_decide(a):
    sizes = [F.size_arg(s) for s in a.sizes.split(",")]
    modes = a.mode.split(",")
    res = Result("react-decide", _settings(a, sizes=a.sizes, reps=a.reps), a.out, a.tag)
    d = make_decider(a.provider, a.model, a.prompt, a.num_ctx)
    _model_info(res, a)
    res.data["settings"]["load_s"] = d.load_s
    for size in sizes:
        imgs = {s: F.view(F.make_frame(s), size) for s in STATES}
        for mode in modes:
            d.prefix_cache = None
            d.reset_rolling()
            for s in STATES:  # warm-up (compile shapes)
                d.decide(imgs[s], mode)
            rows = []
            for r in range(a.reps):
                for s in STATES:
                    out = d.decide(F.uniq(imgs[s]), mode)
                    out.update(mode=mode, size=str(size), state=s, rep=r,
                               correct=(out["action"] == ("click" if s == "green" else "wait")))
                    rows.append(out)
                    res.row(out)
                if mode == "rolling" and d.roll and d.roll["n"] > 40:
                    d.reset_rolling()
            tot = [x["total_ms"] for x in rows]
            summ = dict(n=len(rows), median_ms=st.median(tot), min_ms=min(tot), max_ms=max(tot),
                        accuracy=sum(x["correct"] for x in rows) / len(rows),
                        false_clicks_non_green=sum(1 for x in rows if x["state"] != "green" and x["action"] == "click"),
                        false_clicks_red=sum(1 for x in rows if x["state"] == "red" and x["action"] == "click"),
                        missed_green=sum(1 for x in rows if x["state"] == "green" and x["action"] != "click"),
                        prompt_tokens=rows[0].get("ntok"))
            res.data["summary"][f"{mode}|{size}"] = summ
            print(f"{a.model.split('/')[-1]:40s} {mode:9s} {str(size):8s} med={summ['median_ms']:7.1f} "
                  f"acc={summ['accuracy']:.2f} falseclick={summ['false_clicks_non_green']} miss={summ['missed_green']}",
                  flush=True)
            res.checkpoint()
    res.save()


# ---------------------------------------------------------------------------------------------- sim (reaction)
CAPTURE_MS, CLICK_MS = 15.0, 10.0


def cmd_sim(a):
    import numpy as np

    size = F.size_arg(a.size)
    lo, hi = a.delay
    npool = a.npool or (1500 if a.provider == "ollama" else 64)
    res = Result("react-sim", _settings(a, size=str(size), gate=a.gate, trials=a.trials, delay_s=[lo, hi],
                                        npool=npool, capture_ms=CAPTURE_MS, click_ms=CLICK_MS), a.out, a.tag)
    red, green = F.view(F.make_frame("red"), size), F.view(F.make_frame("green"), size)
    red_np, green_np = np.asarray(red), np.asarray(green)
    pool = {True: [F.uniq(green) for _ in range(npool)], False: [F.uniq(red) for _ in range(npool)]}
    pi = [0]

    def nxt(g):
        pi[0] += 1
        return pool[g][pi[0] % npool]

    d = make_decider(a.provider, a.model, a.prompt, a.num_ctx)
    _model_info(res, a)
    mode = a.mode
    for _ in range(3):  # warm-up
        d.decide(red, mode)
        d.decide(green, mode)
    d.reset_rolling()
    d.prefix_cache = None
    rnd = random.Random(1234)
    results = []
    for t in range(a.trials):
        delay = rnd.uniform(lo, hi)
        t_switch = time.perf_counter() + delay
        calls, red_calls, last_seen = 0, 0, None
        while True:
            now = time.perf_counter()
            is_green = now >= t_switch
            frame_np = green_np if is_green else red_np
            if a.gate and last_seen is not None and np.array_equal(frame_np, last_seen):
                time.sleep(0.001)  # nothing changed: do not ask the model
                continue
            last_seen = frame_np
            out = d.decide(nxt(is_green), mode)
            calls += 1
            red_calls += (not is_green)
            t_done = time.perf_counter()
            if mode == "rolling" and d.roll and d.roll["n"] >= 40:
                d.reset_rolling()
            if out["action"] == "click":
                if t_done < t_switch or not is_green:
                    r = dict(trial=t, false_click=True, reaction_ms=None)
                else:
                    r = dict(trial=t, false_click=False, reaction_ms=(t_done - t_switch) * 1e3 + CAPTURE_MS + CLICK_MS,
                             decision_ms=out["total_ms"])
                break
            if now - t_switch > 5.0:
                r = dict(trial=t, false_click=False, reaction_ms=None, timeout=True)
                break
        r.update(calls=calls, red_calls=red_calls, delay=delay)
        results.append(r)
        res.row(r)
        d.reset_rolling()
    rts = sorted(x["reaction_ms"] for x in results if x.get("reaction_ms"))
    dec = [x["decision_ms"] for x in results if x.get("decision_ms")]
    res.data["summary"] = dict(
        reaction_median_ms=st.median(rts) if rts else None,
        reaction_p90_ms=rts[min(len(rts) - 1, int(0.9 * len(rts)))] if rts else None,  # the evidence's p90
        best_ms=rts[0] if rts else None, worst_ms=rts[-1] if rts else None,
        false_clicks=sum(x["false_click"] for x in results), red_frames_judged=sum(x["red_calls"] for x in results),
        timeouts=sum(1 for x in results if x.get("timeout")),
        green_frames_over_one=sum(1 for x in results if x.get("reaction_ms") and x["calls"] - x["red_calls"] > 1),
        decision_median_ms=st.median(dec) if dec else None)
    print(json.dumps({k: (round(v, 1) if isinstance(v, float) else v) for k, v in res.data["summary"].items()}))
    res.save()


# ---------------------------------------------------------------------------------------------- robust
def cmd_robust(a):
    size = F.size_arg(a.size)
    res = Result("react-robust", _settings(a, size=str(size)), a.out, a.tag)
    d = make_decider(a.provider, a.model, a.prompt, a.num_ctx)
    _model_info(res, a)
    rnd = random.Random(7)
    mode = a.mode
    d.decide(F.view(F.make_frame("red"), size), mode)
    d.decide(F.view(F.make_frame("green"), size), mode)
    cases = [("red200", "red", lambda: F.uniq(F.view(F.make_frame("red"), size)))] * 200
    for st_ in ("red", "green"):
        cases += [(f"jitter_{st_}", st_, (lambda s=st_: F.view(F.make_frame(s, color_jitter=30, seed=rnd.random()), size)))] * 20
        cases += [(f"shift_{st_}", st_, (lambda s=st_: F.view(F.make_frame(s, box_shift=(rnd.randint(-60, 60), rnd.randint(-60, 60))), size)))] * 10
        cases += [(f"occluded_{st_}", st_, (lambda s=st_: F.uniq(F.view(F.make_frame(s, occlude=True), size))))] * 10
        cases += [(f"jpeg20_{st_}", st_, (lambda s=st_: F.jpeg(F.uniq(F.view(F.make_frame(s), size)), 20)))] * 20
    agg = {}
    for name, st_, fn in cases:
        r = d.decide(fn(), mode)
        if mode == "rolling" and getattr(d, "roll", None) and d.roll.get("n", 0) >= 40:
            d.reset_rolling()
        x = agg.setdefault(name, [0, 0, []])
        x[0] += 1
        x[1] += (r["action"] == ("click" if st_ == "green" else "wait"))
        x[2].append(r["total_ms"])
    res.data["summary"] = {k: dict(n=v[0], correct=v[1], wrong=v[0] - v[1], med_ms=sorted(v[2])[len(v[2]) // 2])
                           for k, v in agg.items()}
    print(" ".join(f"{k}:{v['wrong']}/{v['n']}" for k, v in res.data["summary"].items()))
    res.save()


# ---------------------------------------------------------------------------------------------- rolling growth
def cmd_rolling(a):
    import re

    size = F.size_arg(a.size)
    if a.provider != "mlx":
        raise SystemExit("rolling growth needs --provider mlx")
    res = Result("react-rolling", _settings(a, size=str(size), frames=a.n), a.out, a.tag)
    d = make_decider("mlx", a.model, a.prompt, 0)
    _model_info(res, a)
    R, G = F.view(F.make_frame("red"), size), F.view(F.make_frame("green"), size)
    d.decide(R, "logit")
    d.reset_rolling()
    out = []
    for i in range(a.n):
        g = (i % 10 == 9)
        r = d.decide(F.uniq(G if g else R), "rolling")
        row = dict(frame=i, ctx=int(re.search(r"ctx=(\d+)", r["detail"]).group(1)), ms=round(r["total_ms"], 1),
                   correct=r["action"] == ("click" if g else "wait"), green=g)
        out.append(row)
        res.row(row)
    seg_n = max(1, a.n // 12)
    res.data["summary"] = {f"{k}-{k + seg_n - 1}": dict(
        ctx=out[k]["ctx"], median_ms=sorted(x["ms"] for x in out[k:k + seg_n])[len(out[k:k + seg_n]) // 2],
        correct=sum(x["correct"] for x in out[k:k + seg_n]), n=len(out[k:k + seg_n]),
        greens_right=sum(x["correct"] for x in out[k:k + seg_n] if x["green"]),
        greens=sum(x["green"] for x in out[k:k + seg_n])) for k in range(0, a.n, seg_n)}
    for k, v in res.data["summary"].items():
        print(k, v)
    res.save()


# ---------------------------------------------------------------------------------------------- breakdown
def cmd_breakdown(a):
    import mlx.core as mx

    size = F.size_arg(a.size)
    res = Result("react-breakdown", _settings(a, size=str(size), reps=a.reps), a.out, a.tag)
    d = make_decider("mlx", a.model, a.prompt, 0)
    _model_info(res, a)
    G = F.view(F.make_frame("green"), size)
    T = {k: [] for k in ("processor", "vision+embed", "lm_prefill_full", "lm_prefill_suffix", "decode_1tok",
                         "lm_1tok_fresh", "total_logit")}
    for i in range(a.reps + 3):
        img = F.uniq(G)
        t0 = time.perf_counter()
        inp = d.inputs(img)
        t1 = time.perf_counter()
        ids, emb, kw = d._embed(inp)
        mx.eval(emb)
        t2 = time.perf_counter()
        cache = d._new_cache()
        lg = d._lm(ids, emb, cache, dict(kw))
        mx.eval(lg)
        t3 = time.perf_counter()
        y = mx.argmax(lg, axis=-1)
        o = d.model.language_model(y[None], cache=cache, logits_to_keep=1)
        mx.eval(o.logits)
        t4 = time.perf_counter()
        P = d._media_start(ids[0].tolist())
        if d.prefix_cache is None:
            d._build_prefix(ids, emb, dict(kw), P)
        c2 = d._clone(d.prefix_cache)
        t5 = time.perf_counter()
        lg2 = d._lm(ids[:, P:], emb[:, P:], c2, dict(kw))
        mx.eval(lg2)
        t6 = time.perf_counter()
        c3 = d._new_cache()
        o3 = d.model.language_model(ids[:, :1], cache=c3, logits_to_keep=1)
        mx.eval(o3.logits)
        t7 = time.perf_counter()
        if i >= 3:
            T["processor"].append(t1 - t0)
            T["vision+embed"].append(t2 - t1)
            T["lm_prefill_full"].append(t3 - t2)
            T["decode_1tok"].append(t4 - t3)
            T["lm_prefill_suffix"].append(t6 - t5)
            T["lm_1tok_fresh"].append(t7 - t6)
            T["total_logit"].append(t3 - t0)
    res.data["summary"] = {k: dict(median_ms=st.median(v) * 1e3, min_ms=min(v) * 1e3, max_ms=max(v) * 1e3)
                           for k, v in T.items()}
    res.data["summary"]["prompt_tokens"] = int(ids.shape[1])
    res.data["summary"]["prefix_tokens"] = int(P)
    for k, v in res.data["summary"].items():
        print(k, v)
    res.save()


def add_parser(sub):
    p = sub.add_parser("react", help="(a) local reaction: MLX or Ollama models on synthetic frames")
    s = p.add_subparsers(dest="sub", required=True)

    def common(q, mode_default="logit"):
        q.add_argument("--provider", choices=["mlx", "ollama"], default="mlx")
        q.add_argument("--model", required=True, help="HF repo (mlx) or Ollama tag")
        q.add_argument("--prompt", choices=sorted(PROMPTS), default="p0")
        q.add_argument("--mode", default=mode_default)
        q.add_argument("--num-ctx", type=int, default=4096, help="Ollama context (16384 for qwen4 in the evidence)")
        q.add_argument("--out")
        q.add_argument("--tag", help="machine tag in the file name (default: chip-ram)")

    q = s.add_parser("decide", help="per-decision latency and correctness")
    common(q)
    q.add_argument("--sizes", default="256", help="comma list of 512|256|full|crop128|crop64")
    q.add_argument("--reps", type=int, default=4)
    q.set_defaults(fn=cmd_decide)
    q = s.add_parser("sim", help="simulated reaction test")
    common(q)
    q.add_argument("--size", default="256")
    q.add_argument("--trials", type=int, default=30)
    q.add_argument("--gate", action="store_true")
    q.add_argument("--delay", type=float, nargs=2, default=(2.0, 5.0), metavar=("LO", "HI"))
    q.add_argument("--npool", type=int, help="byte-unique frames per colour (default 64 MLX, 1500 Ollama)")
    q.set_defaults(fn=cmd_sim)
    q = s.add_parser("robust", help="the robustness set")
    common(q)
    q.add_argument("--size", default="256")
    q.set_defaults(fn=cmd_robust)
    q = s.add_parser("rolling", help="rolling-context growth (MLX)")
    common(q, "rolling")
    q.add_argument("--size", default="256")
    q.add_argument("--n", type=int, default=240)
    q.set_defaults(fn=cmd_rolling)
    q = s.add_parser("breakdown", help="where a decision's time goes (MLX)")
    common(q)
    q.add_argument("--size", default="256")
    q.add_argument("--reps", type=int, default=15)
    q.set_defaults(fn=cmd_breakdown)


__all__ = ["add_parser", "PROMPTS", "MLXDecider", "OllamaDecider", "pct"]
