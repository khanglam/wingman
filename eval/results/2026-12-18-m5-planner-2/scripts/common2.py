"""Shared helpers for 2026-12-18-m5-planner-2. Reuses ../../2026-12-18-m5-planner/scripts (common.py, planner_prompt.py,
decide_run.py, hosted.py) so numbers stay comparable; adds an /api/chat call that can send Ollama's `format` and a
trailing assistant message (prefill), and a scorer for a whole Planner reply using Wingman's own line parser.
"""
import json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PREV = os.path.abspath(os.path.join(HERE, "../../2026-12-18-m5-planner/scripts"))
for p in (PREV, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import requests  # noqa: E402
from common import BIG, URL, ROOT, summ, writer, snapshot, load_avg, unload_all  # noqa: E402,F401
from wingman.live import protocol  # noqa: E402
from wingman.actions import Action  # noqa: E402


def chat2(messages, model=BIG, num_ctx=16384, num_predict=256, fmt=None, prefill=None, keep_alive="15m",
          timeout=900):
    """common.chat with two extras: fmt -> body["format"]; prefill -> a trailing assistant message. Same options
    (temperature 0, seed 0, think off). Returns the text exactly as streamed (without the prefill) and timings."""
    msgs = list(messages) + ([{"role": "assistant", "content": prefill}] if prefill is not None else [])
    body = dict(model=model, messages=msgs, stream=True, think=False, keep_alive=keep_alive,
                options=dict(temperature=0, num_predict=num_predict, num_ctx=num_ctx, seed=0))
    if fmt is not None:
        body["format"] = fmt
    t0 = time.perf_counter()
    ttft, text, final = None, "", {}
    with requests.post(f"{URL}/api/chat", json=body, stream=True, timeout=timeout) as r:
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
        for line in r.iter_lines():
            if not line:
                continue
            j = json.loads(line)
            if j.get("error"):
                raise RuntimeError(j["error"])
            c = j.get("message", {}).get("content", "")
            if c and ttft is None:
                ttft = time.perf_counter() - t0
            text += c
            if j.get("done"):
                final = j
    t1 = time.perf_counter()
    return dict(ttft_ms=(ttft or (t1 - t0)) * 1e3, total_ms=(t1 - t0) * 1e3, text=text,
                prompt_tokens=final.get("prompt_eval_count"), out_tokens=final.get("eval_count"),
                done_reason=final.get("done_reason"))


def _sig(item):
    """A short comparable signature of one parsed line."""
    if isinstance(item, Action):
        tgt = item.label or (f"#{item.element}" if item.element is not None else "")
        return f"{item.kind}:{tgt}:{item.text or item.keys or item.app or item.url or item.dy or ''}"
    return type(item).__name__


def score(reply, labels, cut=False):
    """A whole reply, read as the live session reads it (protocol.lines + protocol.parse_line).
    check_first: the first non-empty line is a Check. bad: lines that parse to nothing, Invalid or Unknown (an
    unfinished last line cut by the output cap is not counted: the session drops it too). actions: Action
    signatures in order. off_page: actions naming a label that no element on the page carries. usable: no bad line,
    no off-page label, and it either acts or ends with complete true (a reply the session can run as is)."""
    items, raw = [], list(protocol.lines([reply], cut=lambda: cut))
    for ln in raw:
        items.append(protocol.parse_line(ln))
    bad = sum(1 for x in items if x is None or type(x).__name__ in ("Invalid", "Unknown"))
    checks = [x for x in items if isinstance(x, protocol.Check)]
    acts = [x for x in items if isinstance(x, Action)]
    off = [a.label for a in acts if a.label and not any(a.label.lower() in l.lower() for l in labels)]
    complete = any(c.complete for c in checks)
    return dict(check_first=bool(items) and isinstance(items[0], protocol.Check), n_lines=len(items), bad=bad,
                n_checks=len(checks), complete=complete, actions=[_sig(x) for x in items if not isinstance(x, protocol.Check)],
                off_page=off, usable=bad == 0 and not off and (bool(acts) or complete))
