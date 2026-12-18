"""Ollama decision harness (local server at 127.0.0.1:11434). Same decision as mlx_harness.

modes: gen (num_predict=max_tokens), tok1 (num_predict=1), logprob (num_predict=1 + top_logprobs readout)
Ollama keeps the runner's KV cache and reuses the longest identical token prefix of the next request,
so keeping the instruction text identical and before the image gives 'cached prefix' for free.
"""
import base64, io, json, time, os
import requests
from mlx_harness import PROMPTS

URL = "http://127.0.0.1:11434/api/chat"
INSTR = PROMPTS[os.environ.get("PROMPT", "p0")]


class OllamaDecider:
    def __init__(self, model, max_tokens=3, num_ctx=int(os.environ.get("OLLAMA_NUM_CTX", "4096"))):
        self.model, self.max_tokens, self.num_ctx = model, max_tokens, num_ctx
        self.s = requests.Session()
        self.roll = None

    def reset_rolling(self):
        self.roll = None

    def decide(self, img, mode):
        t0 = time.perf_counter()
        b = io.BytesIO()
        img.save(b, "PNG")
        b64 = base64.b64encode(b.getvalue()).decode()
        t_pre = time.perf_counter()
        n = {"gen": self.max_tokens, "tok1": 1, "logprob": 1}[mode]
        msgs = [{"role": "user", "content": INSTR, "images": [b64]}]
        body = dict(model=self.model, messages=msgs, stream=True, think=False, keep_alive="15m",
                    options=dict(temperature=0, num_predict=n, num_ctx=self.num_ctx, seed=0))
        if mode == "logprob":
            body.update(logprobs=True, top_logprobs=10)
        ttft, text, final, lps = None, "", None, []
        with self.s.post(URL, json=body, stream=True, timeout=120) as r:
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
