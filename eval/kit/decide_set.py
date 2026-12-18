"""(d) The decision prompt regression set: 106 utterances, tests/data/decide_cases.json.

Three ways to run it, all scored as the committed `realmodel` test scores it:
  --realmodel           run the committed test as it is (tests/test_decide.py::test_the_measured_set_on_qwen4,
                        marker `realmodel`: the product's Ollama client, the `qwen4` profile, local only) and record
                        its printed line
  --profile NAME        the 106 cases through the product's own client for a configured local profile (for example
                        qwen3-vl-fast; JSON mode as the product sends it), as 2026-12-18-m5-planner/scripts/
                        decide_run.py "local" ran it
  --provider P --model M  the same 106 cases through wingman.decide.decide (table, gate, one call) with any
                        provider's model behind it. Hosted runs go through the owner's spend ledger and --max-spend.
Text only: no image is sent; frame gating and engine-drawn marks do not apply.

The bar (research, 2026-12-17, qwen4): kinds 106/106, triage set 15/15 (kind, timed, wait), long tasks >= 23/24
(ongoing), corrections 16/16 (teach or not), the owner's three sentences 3/3.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from statistics import median

from .common import REPO, Ledger, Result, SpendCapReached

CASES_PATH = REPO / "tests" / "data" / "decide_cases.json"
LINE = re.compile(r"kinds (\d+)/(\d+)\s+triage15 (\d+)/15\s+long24 (\d+)/24\s+told16 (\d+)/16\s+owner (\d+)/3\s+"
                  r"calls (\d+)\s+median ([\d.]+)s\s+max ([\d.]+)s")


def _ok_kind(case, kind):
    return kind in case["kind"] if isinstance(case["kind"], list) else kind == case["kind"]


def score(cases, got) -> dict:
    """The committed test's arithmetic (tests/test_decide.py)."""
    by = lambda src: [c for c in cases if c["src"] == src]  # noqa: E731
    attr_ok = lambda c, a: c[a] is None or getattr(got[c["id"]], a) == c[a]  # noqa: E731
    seconds = [d.seconds for d in got.values() if d.called]
    return {
        "kinds": sum(_ok_kind(c, got[c["id"]].kind) for c in cases), "cases": len(cases),
        "triage15": sum(_ok_kind(c, got[c["id"]].kind) and attr_ok(c, "timed") and attr_ok(c, "wait")
                        for c in by("triage15")),
        "long24": sum(got[c["id"]].kind == "act" and got[c["id"]].ongoing == c["ongoing"] for c in by("long24")),
        "told16": sum((got[c["id"]].kind == "teach") == (c["kind"] == "teach") for c in by("told16")),
        "owner3": sum(_ok_kind(c, got[c["id"]].kind) for c in by("khang")),
        "calls": len(seconds), "median_s": median(seconds) if seconds else None,
        "max_s": max(seconds) if seconds else None,
        "kind_misses": [f"#{c['id']} want {c['kind']} got {got[c['id']].kind}: {c['text'][:80]}"
                        for c in cases if not _ok_kind(c, got[c["id"]].kind)],
        "ongoing_misses": [f"#{c['id']}: {c['text'][:80]}" for c in by("long24")
                           if got[c["id"]].ongoing != c["ongoing"]],
    }


def passes(s: dict) -> bool:
    return (s["kinds"] == s["cases"] and s["triage15"] == 15 and s["told16"] == 16 and s["owner3"] == 3
            and s["long24"] >= 23)


def cmd_decide(a):
    if a.realmodel:
        res = Result("decide-realmodel", {"test": "tests/test_decide.py::test_the_measured_set_on_qwen4",
                                          "profile": "qwen4 (config)"}, a.out, a.tag)
        res.model("ollama", "qwen4 profile", note="the product's client and settings")
        p = subprocess.run([sys.executable, "-m", "pytest", "-m", "realmodel", "-s", "-q",
                            "tests/test_decide.py::test_the_measured_set_on_qwen4"],
                           cwd=REPO, capture_output=True, text=True)
        m = LINE.search(p.stdout)
        res.data["summary"] = {"passed": p.returncode == 0, "line": m.group(0) if m else None}
        if m:
            k = ["kinds", "cases", "triage15", "long24", "told16", "owner3", "calls"]
            res.data["summary"].update({n: int(m.group(i + 1)) for i, n in enumerate(k)})
            res.data["summary"].update(median_s=float(m.group(8)), max_s=float(m.group(9)))
        res.data["rows"] = [{"stdout_tail": p.stdout[-4000:], "stderr_tail": p.stderr[-2000:]}]
        print(res.data["summary"])
        res.save()
        return
    if not (a.profile or (a.provider and a.model)):
        raise SystemExit("pass --realmodel, --profile NAME, or --provider and --model")
    from wingman import decide

    from .providers import Chat, CompleteClient, Refused, parse_price

    cases = json.loads(CASES_PATH.read_text())
    ledger = Ledger(a.max_spend, max_calls=a.max_calls)
    res = Result("decide", {"cases": str(CASES_PATH.relative_to(REPO)), "n": len(cases),
                            "system_prompt_chars": len(decide.SYSTEM), "max_tokens": a.max_tokens}, a.out, a.tag)
    chat = None
    if a.profile:
        from dataclasses import replace

        from wingman.config import load_settings
        from wingman.models import make_client

        profile = load_settings().profile(a.profile)
        if not profile.local:
            raise SystemExit(f"--profile runs local profiles only; {a.profile} is hosted: use --provider and --model "
                             "so this run's --max-spend applies")
        client = make_client(replace(profile, max_tokens=a.max_tokens))
        res.model(profile.provider, profile.model, profile=a.profile, client="the product's own (wingman.models)")
    else:
        try:
            chat = Chat(a.provider, a.model, ledger=ledger, price=parse_price(a.price),
                        allow_inspected=a.allow_inspected, network=res.data["network"], rpm=a.rpm)
        except Refused as e:
            res.note(f"refused: {e}")
            res.save(ledger)
            raise SystemExit(str(e)) from None
        opts = {**({"reasoning_effort": a.reasoning_effort} if a.reasoning_effort else {}),
                **({"extra": json.loads(a.extra)} if a.extra else {})}
        res.model(a.provider, a.model, temperature=0, **opts)
        client = CompleteClient(chat, a.max_tokens, opts=opts)
    got = {}
    try:
        client.complete(decide.SYSTEM, decide.user_text("open Safari"))  # warm the prefix, as the test does
        for c in cases:
            d = decide.decide(c["text"], client, c["task"], c["previous"], c["last"])
            got[c["id"]] = d
            res.row({"id": c["id"], "text": c["text"], "kind": d.kind, "timed": d.timed, "ongoing": d.ongoing,
                     "wait": d.wait, "called": d.called, "seconds": d.seconds})
    except SpendCapReached as e:
        res.note(f"{e}: scored {len(got)} of {len(cases)} cases")
        cases = [c for c in cases if c["id"] in got]
    if got:
        s = score(cases, got)
        s["passes_bar"] = passes(s) if len(cases) == 106 else None
        res.data["summary"] = s
        print({k: v for k, v in s.items() if not k.endswith("misses")})
    if chat is not None:
        chat.close()
    res.save(ledger)


def add_parser(sub):
    from .providers import PROVIDERS

    p = sub.add_parser("decide", help="(d) the decision prompt regression set (106 cases)")
    p.add_argument("--realmodel", action="store_true", help="run the committed realmodel test (local qwen4)")
    p.add_argument("--provider", choices=sorted(PROVIDERS))
    p.add_argument("--model")
    p.add_argument("--profile", help="a configured local profile, through the product's own client")
    p.add_argument("--max-tokens", type=int, default=1000)
    p.add_argument("--reasoning-effort", help="OpenAI reasoning_effort (none for gpt-5.4-mini, as measured)")
    p.add_argument("--extra", help="JSON merged into an OpenAI-compatible body (OpenRouter: reasoning off)")
    p.add_argument("--max-spend", type=float, default=0.25)
    p.add_argument("--allow-inspected", action="append", default=[], metavar="HOST")
    p.add_argument("--price")
    p.add_argument("--rpm", type=float, help="requests per minute (OpenRouter :free models: 20 by default)")
    p.add_argument("--max-calls", type=int, help="stop after this many requests (OpenRouter free tier: 50 a day)")
    p.add_argument("--out")
    p.add_argument("--tag")
    p.set_defaults(fn=cmd_decide)
