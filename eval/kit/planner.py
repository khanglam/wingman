"""(g) The Planner Model: one step on a synthetic page, and whether a local Planner fits beside a Reactive Model.

  step   One Planner step on a made-up 60-element flight-booking page, sent the way the live text brain sends it
         (system = live_system_prompt, a stable user message, a volatile user message), with any provider's model:
         local Ollama or hosted. Kinds (20 trials each after one unrecorded warm-up of the same kind):
           cold     a nonce starts the system prompt: nothing can come from a prompt cache
           newpage  system and stable part reused; the page and the recent actions changed
           tail     system, stable part and page reused; only "what you did" and the plan changed
         Variants (--variant): base; prefill (the reply starts with '{"check":', Ollama only); w_line1, w_end_sys,
         w_end_user (one-line wording candidates); fmt_check, fmt_wrap (Ollama `format` schemas, Ollama only).
         Each reply is read the way the session reads it (protocol.lines + parse_line): check line first, usable,
         bad lines, off-page labels, and whether a "Select flight k" click picks the cheapest nonstop row.
         Reported per kind: first token and total (median / p90), tokens, and for hosted models $ per step and per
         hour at one step every 3 s and every 10 s. Text only: frame gating and engine-drawn marks do not apply.
  fit    A local Ollama Planner's memory, swap and speed alone, beside an idle Reactive Model, and beside one
         deciding in a loop (one-word decisions on byte-unique crop64 frames, decode speed, vm_stat swap counters).
         Local only. Frame gating OFF, engine-drawn marks OFF.

The page, the variants and the scorer are the 2026-12-18 measurement scripts, used as they are:
eval/results/2026-12-18-m5-planner/scripts/planner_prompt.py and eval/results/2026-12-18-m5-planner-2/scripts/
check_line.py (`build`, `page_facts`, `as_lines`, and common2.score). `fit` runs
eval/results/2026-12-17-m5/scripts/planner_fit.py unchanged.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .common import REPO, Ledger, Result, SpendCapReached, pct

STEP_SCRIPTS = (REPO / "eval/results/2026-12-18-m5-planner-2/scripts", REPO / "eval/results/2026-12-18-m5-planner/scripts")
FIT_SCRIPT = REPO / "eval/results/2026-12-17-m5/scripts/planner_fit.py"
VARIANTS = ("base", "prefill", "w_line1", "w_end_sys", "w_end_user", "fmt_check", "fmt_wrap")
OLLAMA_ONLY = ("prefill", "fmt_check", "fmt_wrap")


def scripts():
    """check_line.py of 2026-12-18-m5-planner-2 as a module (its main() is not run), with planner_prompt beside it."""
    for d in reversed(STEP_SCRIPTS):
        if str(d) not in sys.path:
            sys.path.insert(0, str(d))
    import check_line

    return check_line


def step_call(chat, messages: list[dict], fmt, prefill, max_tokens: int, opts: dict) -> dict:
    """One Planner step: the three messages as system, stable and volatile parts of one call."""
    system, stable, volatile = (m["content"] for m in messages)
    o = dict(opts, **({"format": fmt} if fmt is not None else {}))
    return chat.call([{"text": volatile, "origin": "synthetic"}], max_tokens, o, system=system, stable=stable,
                     prefill=prefill or "")


def score_step(cl, variant: str, kind: str, i: int, r: dict, prefill) -> dict:
    labels, best = cl.page_facts(kind, i)
    full = cl.as_lines(variant, r.get("text", ""), prefill)
    sc = cl.score(full, labels, cut=r.get("finish") == "length")
    picks = [int(x.split()[-1].split(":")[0]) for x in sc["actions"] if x.startswith("click:Select flight")]
    return dict(sc, first_action=next(iter(sc["actions"]), None), pick=picks[0] if picks else None, best=best,
                text=full[:400])


def summarize_step(rows: list[dict]) -> dict:
    ok = [r for r in rows if not r.get("error")]
    if not ok:
        return {"n": 0, "errors": len(rows)}
    med_p90 = lambda k: [pct([r.get(k) for r in ok], .5), pct([r.get(k) for r in ok], .9)]  # noqa: E731
    picked = [r for r in ok if r["pick"] is not None]
    usd = sum(r.get("cost") or 0.0 for r in ok) / len(ok)
    return dict(n=len(ok), errors=len(rows) - len(ok), check_first=sum(r["check_first"] for r in ok),
                usable=sum(r["usable"] for r in ok), bad_lines=sum(r["bad"] for r in ok),
                off_page=sum(len(r["off_page"]) for r in ok), acts=sum(bool(r["actions"]) for r in ok),
                complete=sum(r["complete"] for r in ok), picks=len(picked),
                picks_best=sum(r["pick"] == r["best"] for r in picked), cut=sum(r.get("finish") == "length" for r in ok),
                first_token_ms=med_p90("ttft"), total_ms=med_p90("t_end"),
                prompt_tokens=pct([r.get("tin") for r in ok], .5), out_tokens=pct([r.get("tout") for r in ok], .5),
                cached_tokens_max=max((r.get("cached") or 0) for r in ok),
                usd_per_step=round(usd, 6), usd_per_hour_3s=round(usd * 1200, 3), usd_per_hour_10s=round(usd * 360, 3))


def _ollama_stop(model: str) -> None:
    try:
        subprocess.run(["ollama", "stop", model], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pass


def cmd_step(a):
    from .providers import Chat, Refused, parse_price

    if a.variant in OLLAMA_ONLY and a.provider != "ollama":
        raise SystemExit(f"--variant {a.variant} needs Ollama (a prefill or a format schema)")
    cl = scripts()
    kinds = a.kinds.split(",")
    opts = {"temperature": 0, "num_ctx": a.num_ctx}
    if a.reasoning_effort:
        opts["reasoning_effort"] = a.reasoning_effort
    if a.extra:
        opts["extra"] = json.loads(a.extra)
    ledger = Ledger(a.max_spend, max_calls=a.max_calls)
    res = Result("planner-step", {"page": "planner_prompt.py (60 invented elements, no screenshot)",
                                  "variant": a.variant, "kinds": kinds, "n": a.n, "max_tokens": a.max_tokens,
                                  "options": opts, "frame_gating": "n/a (text only)", "marks": "n/a (text only)",
                                  "unloaded_first": a.provider == "ollama" and not a.keep_loaded}, a.out, a.tag)
    try:
        chat = Chat(a.provider, a.model, ledger=ledger, price=parse_price(a.price), allow_inspected=a.allow_inspected,
                    network=res.data["network"], rpm=a.rpm, timeout=900.0 if a.provider == "ollama" else 120.0)
    except Refused as e:
        res.note(f"refused: {e}")
        res.save(ledger)
        raise SystemExit(str(e)) from None
    res.model(a.provider, a.model, **({"extra": opts["extra"]} if "extra" in opts else {}))
    try:
        if a.provider == "ollama":
            if not a.keep_loaded:  # as check_line.py: no variant finds another's prompts cached
                _ollama_stop(a.model)
            chat.call([{"text": "hi"}], 1, opts)  # load it
        for kind in kinds:
            m, fmt, pre = cl.build(a.variant, kind, 999)
            step_call(chat, m, fmt, pre, a.max_tokens, opts)  # warm-up, not recorded
            rows, load0 = [], os.getloadavg()[0]
            for i in range(a.n):
                m, fmt, pre = cl.build(a.variant, kind, i)
                r = step_call(chat, m, fmt, pre, a.max_tokens, opts)
                row = {"kind": kind, "i": i, **{k: r.get(k) for k in ("ttft", "t_end", "tin", "tout", "cached",
                                                                       "cost", "provider_cost", "finish", "error")}}
                if not r.get("error"):
                    row.update(score_step(cl, a.variant, kind, i, r, pre))
                rows.append(row)
                res.row(row)
            s = summarize_step(rows)
            s.update(load_start=round(load0, 2), load_end=round(os.getloadavg()[0], 2))
            res.data["summary"][kind] = s
            res.checkpoint()
            print(kind, json.dumps({k: v for k, v in s.items()}), flush=True)
    except SpendCapReached as e:
        res.note(str(e))
        print(e)
    finally:
        chat.close()
    res.save(ledger)


def cmd_fit(a):
    """Runs planner_fit.py unchanged (local Ollama and mlx-vlm only) and files its phases as one result."""
    res = Result("planner-fit", {"script": str(FIT_SCRIPT.relative_to(REPO)), "model": a.model,
                                 "reactive": a.reactive, "n": a.n, "num_ctx": 16384, "frame_gating": "OFF",
                                 "marks": "OFF"}, a.out, a.tag)
    res.model("ollama", a.model, role="Planner")
    if a.reactive:
        res.model("mlx", a.reactive, role="Reactive Model")
    out = Path(tempfile.mkdtemp()) / "fit.jsonl"
    cmd = [sys.executable, str(FIT_SCRIPT), a.model, str(out), "--n", str(a.n)]
    if a.reactive:
        cmd += ["--reactive", a.reactive]
    p = subprocess.run(cmd, cwd=REPO)
    for line in (out.read_text().splitlines() if out.exists() else []):
        if line.strip():
            rec = json.loads(line)
            res.row(rec)
            res.data["summary"][rec.get("phase", "?")] = {k: rec.get(k) for k in ("decide", "speed", "reactive_decide")
                                                          if k in rec}
    if p.returncode:
        res.note(f"planner_fit.py exit {p.returncode}")
    res.save()


def add_parser(sub):
    from .providers import PROVIDERS

    p = sub.add_parser("planner", help="(g) the Planner Model: a step on a synthetic page; fit beside a Reactive Model")
    s = p.add_subparsers(dest="sub", required=True)
    q = s.add_parser("step", help="one Planner step on a synthetic page: first token, total, check line, usable")
    q.add_argument("--provider", required=True, choices=[k for k, v in PROVIDERS.items() if v.kind != "mlx"])
    q.add_argument("--model", required=True)
    q.add_argument("--variant", default="base", choices=VARIANTS)
    q.add_argument("--kinds", default="cold,newpage,tail")
    q.add_argument("--n", type=int, default=20)
    q.add_argument("--max-tokens", type=int, default=256)
    q.add_argument("--num-ctx", type=int, default=16384, help="Ollama context (Wingman's default)")
    q.add_argument("--keep-loaded", action="store_true", help="Ollama: do not unload the model first")
    q.add_argument("--reasoning-effort", help="OpenAI reasoning_effort (none for gpt-5.4-mini, as measured)")
    q.add_argument("--extra", help="JSON merged into an OpenAI-compatible body, e.g. OpenRouter's "
                                    "'{\"reasoning\": {\"enabled\": false}}'")
    q.add_argument("--max-spend", type=float, default=0.25)
    q.add_argument("--max-calls", type=int)
    q.add_argument("--price", help="IN,OUT USD per 1M tokens when the kit does not know the model's price")
    q.add_argument("--rpm", type=float)
    q.add_argument("--allow-inspected", action="append", default=[], metavar="HOST")
    q.add_argument("--out")
    q.add_argument("--tag")
    q.set_defaults(fn=cmd_step)
    q = s.add_parser("fit", help="a local Planner's memory, swap and speed alone and beside a Reactive Model")
    q.add_argument("--model", required=True, help="Ollama tag of the Planner")
    q.add_argument("--reactive", default="", help="mlx-vlm repo of the Reactive Model (e.g. Holo-3.1-4B-4bit)")
    q.add_argument("--n", type=int, default=25)
    q.add_argument("--out")
    q.add_argument("--tag")
    q.set_defaults(fn=cmd_fit)
