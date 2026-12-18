"""Where does a decision's time go? python breakdown.py <repo> <size> [reps]
Stages (each forced with mx.eval): processor (resize+normalise+tokenise), vision encoder + merge (get_input_embeddings),
LM prefill of the whole prompt to first-token logits, and for comparison: LM prefill of the suffix only (prefix cached),
one decode step (cost of each extra generated token), and a text-only prompt of 1 token (fixed per-call LM overhead)."""
import sys, time, statistics as st
import mlx.core as mx
from frames import make_frame, view, uniq
from mlx_harness import MLXDecider

repo, size = sys.argv[1], sys.argv[2]
reps = int(sys.argv[3]) if len(sys.argv) > 3 else 15
size = int(size) if size.isdigit() else size
d = MLXDecider(repo)
G = view(make_frame("green"), size)
T = {k: [] for k in ("processor", "vision+embed", "lm_prefill_full", "lm_prefill_suffix", "decode_1tok", "lm_1tok_fresh", "total_logit")}
for i in range(reps + 3):
    img = uniq(G)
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
    out = d.model.language_model(y[None], cache=cache, logits_to_keep=1)
    mx.eval(out.logits)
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
        T["processor"].append(t1 - t0); T["vision+embed"].append(t2 - t1); T["lm_prefill_full"].append(t3 - t2)
        T["decode_1tok"].append(t4 - t3); T["lm_prefill_suffix"].append(t6 - t5); T["lm_1tok_fresh"].append(t7 - t6)
        T["total_logit"].append(t3 - t0)
ntok, nimg = ids.shape[1], ids.shape[1] - P
print(f"{repo} size={size} prompt_tokens={ntok} (prefix={P}, image+suffix={nimg}) pixel_values={tuple(inp['pixel_values'].shape) if 'pixel_values' in inp else None}")
for k, v in T.items():
    v = sorted(x * 1e3 for x in v)
    print(f"  {k:18s} median={st.median(v):7.1f} ms  min={v[0]:7.1f}  max={v[-1]:7.1f}")
