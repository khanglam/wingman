"""A3a: where the ~1062 prompt tokens of the 64x64 decision come from (qwen3-vl 30B in Ollama).

Requests (num_predict 1, think off, temperature 0, num_ctx 16384), each image made byte-unique (frames.uniq):
  text_only          the decision instruction p0, no image
  empty_text         a single space as text, no image
  image_only_<S>     the red crop at SxS (crop of the reaction page, resized), text = one space
  instr+image_<S>    instruction p0 + the image at S (S=64 is planner_fit.py's decision)
  image_only_<W>x<H> non-square sizes, to see the image grid
Tokens = Ollama's prompt_eval_count. Frame gating: n/a (single requests). Engine-drawn marks: OFF.
usage: tokens_split.py OUT.jsonl
"""
import sys
from common import BIG, chat, png_b64, writer, load_avg
from frames import make_frame, view, uniq
from mlx_harness import PROMPTS

rec = writer(sys.argv[1])
INSTR = PROMPTS["p0"]
base = make_frame("red")
chat([{"role": "user", "content": "hi"}], num_predict=1)  # load


def run(name, text, img=None, size=None):
    m = {"role": "user", "content": text}
    if img is not None:
        m["images"] = [png_b64(uniq(img))]
    r = chat([m], num_predict=1)
    row = dict(name=name, size=size, prompt_tokens=r["prompt_tokens"], srv_prompt_ms=round(r["srv_prompt_ms"], 1),
               load=load_avg())
    rec(**row)
    print(row, flush=True)


run("text_only", INSTR)
run("empty_text", " ")
for s in (32, 64, 128, 256, 384, 512, 768, 1024):
    img = view(base, f"crop{s}") if s <= 400 else view(base, "crop64").resize((s, s))
    run(f"image_only_{s}", " ", img, s)
    run(f"instr+image_{s}", INSTR, img, s)
for w, h in ((64, 32), (128, 64), (512, 128), (1024, 512)):
    run(f"image_only_{w}x{h}", " ", view(base, "crop64").resize((w, h)), f"{w}x{h}")
