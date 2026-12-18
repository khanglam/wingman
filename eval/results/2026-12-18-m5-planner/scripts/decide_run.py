"""A4 / B5: the decision point's real-model case set (tests/data/decide_cases.json) against any model.

Runs exactly what tests/test_decide.py::test_the_measured_set_on_qwen4 runs (the `realmodel` marker): one warm-up
call, then src/wingman/decide.decide over all 106 cases (table, gate, then one model call where the gate says so),
scored the same way: kinds n/106, triage15 (kind + timed + wait), long24 (ongoing), told16 (teach or not), owner 3.
Per called case: seconds as decide() measures them (client wall time incl. network), tokens, cost.
Text only: no image is ever sent. Frame gating / marks: not applicable.

usage: decide_run.py OUT.jsonl local                   (the qwen3-vl-fast profile, Ollama, max_tokens 1000)
       decide_run.py OUT.jsonl openai gpt-4.1-mini [--extra '{"temperature": 0}']
       decide_run.py OUT.jsonl openrouter google/gemini-2.5-flash-lite [--extra ...]
"""
import argparse, json, os, sys
from dataclasses import replace as dc_replace
from statistics import median

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "../../../.."))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)

from wingman import decide  # noqa: E402

CASES = json.load(open(os.path.join(ROOT, "tests/data/decide_cases.json")))


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None


def ok_kind(case, kind):
    return kind in case["kind"] if isinstance(case["kind"], list) else kind == case["kind"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("provider")
    ap.add_argument("model", nargs="?", default="")
    ap.add_argument("--extra", default="{}")
    a = ap.parse_args()
    if a.provider == "local":
        from wingman.config import load_settings
        from wingman.models import make_client
        profile = load_settings().profile("qwen3-vl-fast")
        assert profile.provider == "ollama" and profile.local
        client = make_client(dc_replace(profile, max_tokens=1000))
        model = profile.model
        numbers = lambda: {"prompt_tokens": client.last_usage.input_tokens,  # noqa: E731
                           "out_tokens": client.last_usage.output_tokens, "usd": 0.0,
                           "ttft_s": client.last_usage.first_text_s}
    else:
        from hosted import Hosted
        client = Hosted(a.provider, a.model, max_tokens=1000, extra=json.loads(a.extra), tag="decide")
        model = a.model
        numbers = lambda: dict(client.last)  # noqa: E731
    client.complete(decide.SYSTEM, decide.user_text("open Safari"))  # warm the prefix, as the test does
    warm = numbers()
    got, rows = {}, []
    for c in CASES:
        d = decide.decide(c["text"], client, c["task"], c["previous"], c["last"])
        got[c["id"]] = d
        row = {"id": c["id"], "src": c["src"], "kind": d.kind, "timed": d.timed, "ongoing": d.ongoing,
               "wait": d.wait, "called": d.called, "seconds": d.seconds, "ok": ok_kind(c, d.kind)}
        if d.called:
            row.update(numbers())
            row["raw"] = d.raw[:120]
        rows.append(row)
    by = lambda src: [c for c in CASES if c["src"] == src]  # noqa: E731
    attr_ok = lambda c, x: c[x] is None or getattr(got[c["id"]], x) == c[x]  # noqa: E731
    kinds = sum(ok_kind(c, got[c["id"]].kind) for c in CASES)
    triage = sum(ok_kind(c, got[c["id"]].kind) and attr_ok(c, "timed") and attr_ok(c, "wait") for c in by("triage15"))
    long = sum(got[c["id"]].kind == "act" and got[c["id"]].ongoing == c["ongoing"] for c in by("long24"))
    told = sum((got[c["id"]].kind == "teach") == (c["kind"] == "teach") for c in by("told16"))
    owner = sum(ok_kind(c, got[c["id"]].kind) for c in by("khang"))
    called = [r for r in rows if r["called"]]
    secs = [r["seconds"] for r in called]
    usd = sum(r.get("usd", 0) for r in called)
    misses = [f"#{c['id']} want {c['kind']} got {got[c['id']].kind}: {c['text'][:70]}" for c in CASES
              if not ok_kind(c, got[c["id"]].kind)]
    summary = dict(provider=a.provider, model=model, extra=json.loads(a.extra), kinds=kinds, n=len(CASES),
                   triage15=triage, long24=long, told16=told, owner=owner, calls=len(called),
                   sec_med=round(median(secs), 3), sec_p90=round(q(secs, .9), 3), sec_max=round(max(secs), 3),
                   ttft_med=round(median(r["ttft_s"] for r in called if r.get("ttft_s") is not None), 3),
                   prompt_tokens_med=median(r["prompt_tokens"] or 0 for r in called),
                   out_tokens_med=median(r["out_tokens"] or 0 for r in called),
                   reasoning_tokens_sum=sum(r.get("reasoning_tokens", 0) for r in called),
                   usd_total=round(usd + warm.get("usd", 0), 5), usd_per_call=round(usd / len(called), 6),
                   usd_per_case=round(usd / len(CASES), 6), misses=misses)
    with open(a.out, "a") as f:
        f.write(json.dumps({"summary": summary}) + "\n")
    detail = a.out.replace(".jsonl", "_cases.jsonl")
    with open(detail, "a") as f:
        for r in rows:
            f.write(json.dumps({"model": model, **r}) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
