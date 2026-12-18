"""Method (d): local grounding models (mlx-vlm) on the same scenes as pointeval.py.

  raw    model answers a click position on its native 0-1000 grid for the whole-window frame
  marks  same cvmarksXI frame as the cloud run (harness blobs, boxed labels); model answers a label

Usage (venv with mlx-vlm; HF_HOME pointing at the model cache; HF_HUB_OFFLINE=1):
  python dground.py holo4b aim raw 768 --n 80
Models are only read. No network, no cost.
"""
import argparse, json, math, os, random, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pointeval as pe  # scenes, rendering, detector, scoring (no API calls made from here)

import mlx.core as mx
from mlx_vlm import load, generate

MODELS = {
    "holo4b": "mlx-community/Holo-3.1-4B-4bit",
    "holo08b": "mlx-community/Holo-3.1-0.8B-4bit",
    "offstage": "exla-ai/offstage-macos-ground-v2-4b-mlx-8bit",
}
# Offstage model card's system prompt, verbatim
OFFSTAGE_SYS = """# Tools

You may call one or more functions to assist with the user query.

You are provided with function signatures within <tools></tools> XML tags:
<tools>
{"type": "function", "function": {"name": "computer_use", "description": "Use a mouse to interact with a computer.\\n* The screen's resolution is 1000x1000.\\n* Make sure to click any buttons, links, icons, etc with the cursor tip in the center of the element. Don't click boxes on their edges unless asked.\\n* you can only use the left_click and mouse_move action to interact with the computer.", "parameters": {"properties": {"action": {"description": "The action to perform.", "enum": ["mouse_move", "left_click"], "type": "string"}, "coordinate": {"description": "(x, y): The x and y coordinates in 0..1000 screen space.", "type": "array"}}, "required": ["action"], "type": "object"}}}
</tools>

For each function call, return a json object with function name and arguments within <tool_call></tool_call> XML tags:
<tool_call>
{"name": <function-name>, "arguments": <args-json-object>}
</tool_call>"""
HOLO_TMPL = ('Localize an element on the GUI image according to the provided target and output a click position.\n'
             ' * You must output a valid JSON following the format: {{"x": int, "y": int}}\n'
             ' * x and y are integers in [0, 1000], relative to the image width and height.\n'
             'Your target is: {target}')


class Local:
    def __init__(self, name):
        self.name = name
        mx.reset_peak_memory()
        t = time.perf_counter()
        self.model, self.proc = load(MODELS[name])
        self.load_s = time.perf_counter() - t
        self.mem_loaded_gb = mx.get_active_memory() / 1e9

    def ask(self, img, text, system=None, max_tokens=48, parts=None):
        """One image + text, or `parts`: a list of str / PIL images in order (multi-frame)."""
        if parts is None:
            parts = [img, text]
        content = [{"type": "text", "text": x} if isinstance(x, str) else {"type": "image"} for x in parts]
        imgs = [x for x in parts if not isinstance(x, str)]
        msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": content}]
        tok = self.proc.tokenizer if hasattr(self.proc, "tokenizer") else self.proc
        for o in (self.proc, tok):
            try:
                prompt = o.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False, enable_thinking=False)
                break
            except Exception:
                continue
        t = time.perf_counter()
        out = generate(self.model, self.proc, prompt, image=imgs, max_tokens=max_tokens, temperature=0.0, verbose=False)
        ms = (time.perf_counter() - t) * 1000
        return out.text, ms, getattr(out, "prompt_tokens", None)

    def point(self, img, target):
        if self.name == "offstage":
            txt, ms, nt = self.ask(img, f"Click {target}", system=OFFSTAGE_SYS, max_tokens=64)
        else:
            txt, ms, nt = self.ask(img, HOLO_TMPL.format(target=target), max_tokens=32)
        n = pe.nums(txt)
        return ((n[0], n[1]) if len(n) >= 2 else None), txt, ms, nt


def trial(m, task, method, size, i):
    sc = pe.GEN[task](i)
    base = pe.render(sc)
    v = pe.view_for(base, size, sc)
    W, H = v.size
    t = next(o for o in sc["objs"] if o.get("target"))
    rec = {"task": task, "method": f"{m.name}-{method}", "size": size, "i": i, "d": t["d"], "busy": sc.get("busy", False),
           "tx": t["x"], "ty": t["y"]}
    if method == "raw":
        p, txt, ms, nt = m.point(v.img, sc["ask"])
        pred = v.to_pt(p[0] * W / 1000, p[1] * H / 1000) if p else None
    else:  # marks: identical frame to pointeval's cvmarksXI
        cands = [c for c in pe.detect(base) if v.x0 <= c[0] <= v.x0 + v.w and v.y0 <= c[1] <= v.y0 + v.h]
        random.Random(sc["seed"] + "-cv").shuffle(cands)
        pts = [(*v.to_px(x, y), r * v.k) for x, y, r in cands]
        img = pe.draw_marks(v.img, pts, False, None, True, True)
        q = ("Each object in the image is outlined by a yellow box with a number label inside its top-left corner, "
             f"or touching a corner of the box if the object is small. Which number labels {sc['ask']}? "
             "Reply with only the number.")
        txt, ms, nt = m.ask(img, q, max_tokens=8)
        mm = re.search(r"\d+", txt or "")
        j = int(mm.group(0)) - 1 if mm else -1
        pred = cands[j][:2] if 0 <= j < len(cands) else None
    rec.update({"text": txt, "ms": ms, "prompt_tokens": nt, "pred": pred,
                "err": math.hypot(pred[0] - t["x"], pred[1] - t["y"]) if pred else None,
                "hit": bool(pred and pe.hit(t, *pred))})
    return rec


def _board_rc(task, idx):
    n = 3 if task == "seq" else 4
    return n, idx // n + 1, idx % n + 1


def trial_mem(m, task, method, size, i, words=None):
    """raw: multi-frame, model answers 0-1000 points in the last frame. marksA: labels on every frame, model answers
    numbers. hyb: gpt-4.1-mini's row,column answer (raw/<task>__words__512.jsonl) is pointed by the local model on the
    last frame, one call per click. hybgt: the same with the true row,column (pointing only)."""
    sc = pe.GEN[task](i)
    frames = [pe.render(sc, lit=(j,)) for j in sc["answer"]] if task == "seq" else [pe.render(sc, lit=sc["answer"])]
    frames.append(pe.render(sc))
    views = [pe.View(b, (0, 0, pe.WIN_W, pe.WIN_H), int(size)) for b in frames]
    last, tiles, ans = views[-1], sc["objs"], sc["answer"]
    W, H = last.size
    lab = lambda v: pe.draw_marks(v.img, [(*v.to_px(o["x"], o["y"]), o["d"] * v.k / 2) for o in tiles], boxed=True, inside=True)
    if task == "seq":
        intro = (f"These are {len(views)} consecutive frames of a memory game. In each of the first {len(views) - 1} "
                 "frames one tile flashes white. The last frame is the board waiting for your answer: "
                 "click the tiles that flashed, in the order they flashed.")
    else:
        intro = ("These are 2 consecutive frames of a memory game. The first frame shows some tiles lit white. "
                 "The last frame is the board waiting for your answer: click every tile that was lit.")
    ms, extra_ms, txt = 0.0, 0.0, ""
    if method in ("raw", "marksA"):
        parts = [intro]
        for j, v in enumerate(views):
            parts += [f"Frame {j + 1}:", lab(v) if method == "marksA" else v.img]
        if method == "marksA":
            parts.append("In every frame each tile is outlined by a yellow box with a number label inside its top-left "
                         "corner. Reply with only the tile numbers, comma separated.")
        else:
            parts.append('Reply with only the click points in the last frame as a JSON list like [{"x": int, "y": int}, ...], '
                         "x and y integers in [0, 1000] relative to the image width and height.")
        txt, ms, _ = m.ask(None, None, max_tokens=120, parts=parts)
        n = pe.nums(txt)
        if method == "marksA":
            clicks = [int(x) - 1 if 1 <= x <= len(tiles) else None for x in n]
        else:
            clicks = [pe.which_tile(sc, *last.to_pt(n[a] * W / 1000, n[a + 1] * H / 1000)) for a in range(0, len(n) - 1, 2)]
    else:
        want = ans if method == "hybgt" else words["clicks"]
        extra_ms = 0.0 if method == "hybgt" else words["calls"][0].get("done_ms", 0.0)
        clicks = []
        for idx in want:
            if idx is None:
                clicks.append(None)
                continue
            nb, r, c = _board_rc(task, idx)
            p, t, cms, _ = m.point(last.img, f"the tile in row {r}, column {c} of the {nb}x{nb} board of blue tiles "
                                             f"(row 1 is the top row, column 1 is the left column)")
            ms += cms
            txt += t + " | "
            clicks.append(pe.which_tile(sc, *last.to_pt(p[0] * W / 1000, p[1] * H / 1000)) if p else None)
    if task == "seq":
        ok = clicks == ans
        frac = sum(1 for a, b in zip(clicks, ans) if a == b) / len(ans)
    else:
        ok = sorted(c for c in clicks if c is not None) == ans and len(clicks) == len(ans)
        frac = len(set(c for c in clicks if c is not None) & set(ans)) / len(ans)
    rec = {"task": task, "method": f"{m.name}-{method}", "size": size, "i": i, "L": len(ans), "answer": ans,
           "clicks": clicks, "recall_ok": ok, "recall_frac": frac, "clicks_in_a_tile": None, "text": txt[:400],
           "calls": [{"done_ms": ms + extra_ms, "local_ms": ms, "cost": 0.0, "tin": 0}]}
    if method == "hybgt":  # pointing accuracy per click, given the right target
        rec["point_acc"] = sum(a == b for a, b in zip(clicks, ans)) / len(ans)
    if method == "hyb":
        rec["calls"][0]["cost"] = words["calls"][0].get("cost", 0.0)
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("model", choices=list(MODELS))
    ap.add_argument("jobs", nargs="+", help="task:method:size, e.g. aim:raw:768")
    ap.add_argument("--n", type=int, default=40)
    a = ap.parse_args()
    m = Local(a.model)
    os.makedirs(pe.RAW, exist_ok=True)
    # warm-up (not recorded): two calls on an unrelated scene
    for _ in range(2):
        sc = pe.GEN["aim"](999)
        m.point(pe.view_for(pe.render(sc), "768", sc).img, sc["ask"])
    meta = {"model": MODELS[a.model], "load_s": m.load_s, "mem_loaded_gb": m.mem_loaded_gb}
    for job in a.jobs:
        task, method, size = job.split(":")
        path = os.path.join(pe.RAW, f"{task}__{a.model}-{method}__{size}.jsonl")
        done = {json.loads(l)["i"] for l in open(path)} if os.path.exists(path) else set()
        mx.reset_peak_memory()
        words = {}
        if method == "hyb":
            words = {json.loads(l)["i"]: json.loads(l) for l in open(os.path.join(pe.RAW, f"{task}__words__512.jsonl"))}
        with open(path, "a") as f:
            for i in range(a.n):
                if i in done:
                    continue
                if task in ("seq", "vis"):
                    if method == "hyb" and i not in words:
                        continue
                    r = trial_mem(m, task, method, size, i, words.get(i))
                else:
                    r = trial(m, task, method, size, i)
                    r["calls"] = [{"done_ms": r["ms"], "cost": 0.0, "tin": r["prompt_tokens"] or 0}]
                f.write(json.dumps(r) + "\n")
                f.flush()
        meta[job] = {"peak_gb": mx.get_peak_memory() / 1e9}
        print(job, meta[job], flush=True)
    mp = os.path.join(pe.OUT, "dground_meta.json")
    allm = json.load(open(mp)) if os.path.exists(mp) else {}
    allm.setdefault(a.model, {}).update(meta)
    json.dump(allm, open(mp, "w"), indent=1)
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
