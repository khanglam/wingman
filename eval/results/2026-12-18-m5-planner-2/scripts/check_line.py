"""Q2: can qwen3-vl-fast (30B) be made to write the Planner's check line structurally, and is the rest still usable?

The fake Planner step of 2026-12-18-m5-planner (planner_prompt.messages: Wingman's own live_system_prompt,
LiveContext stable/volatile text, 60 invented elements via step_elements), the same call as planner_step_local.py
(/api/chat, temperature 0, seed 0, think off, num_predict 256, num_ctx 16384), 20 trials per kind after one
unrecorded warm-up. Variants:
  base        unchanged prompt, no format (the live brain sets json_mode False, so no "format" is sent)
  fmt_check   format = JSON schema of the check object. The reply format is JSON Lines (a check line, then action
              lines), and a schema constrains ONE JSON value, so this can only produce the check line.
  fmt_wrap    format = schema of one object {check, complete, next, actions: [...]}; its actions are turned back into
              lines for scoring. A protocol change (src would have to parse it), measured only to see the ceiling.
  prefill     a trailing assistant message '{"check":' that Ollama continues; reply scored as prefill + text
  w_line1 / w_end_sys / w_end_user   one-line wording candidates (see WORDING)
Per trial: check_first, bad lines, actions, off-page labels, usable (common2.score), and whether the reply picks the
cheapest nonstop row when it clicks a "Select flight k" (a task-correctness hint; the page's rows are known).
Each variant starts with the model unloaded and reloaded, so no variant finds another's prompts cached.
"agree" = first non-check line has the same signature as the base reply for the same kind and trial.
usage: check_line.py OUT.jsonl [--variants base,...] [--kinds cold,newpage,tail] [--n 20]
"""
import argparse, json, re
from common2 import chat2, score, summ, writer, snapshot, unload_all
from planner_prompt import messages, _elements, SYSTEM
import wingman.actions as wa

FIRST = '"complete": false, "next": "<rest of plan>"}'
WORDING = {  # each is one line, for this model only (the system prompt stays byte-identical per brain)
    "w_line1": ("sys_replace", 'First: {"check"', 'Line 1, always: {"check"'),
    "w_end_sys": ("sys_append", "Every reply starts with the check line, even when the next action is obvious."),
    "w_end_user": ("user_append", "Reply now: the check line first, then the actions."),
}
CHECK_SCHEMA = {"type": "object", "properties": {"check": {"type": "string"}, "complete": {"type": "boolean"},
                                                   "next": {"type": "string"}},
                "required": ["check", "complete", "next"]}
KINDS = sorted(wa.KINDS | {"say", "look", "find"})
WRAP_SCHEMA = {"type": "object", "properties": {
    "check": {"type": "string"}, "complete": {"type": "boolean"}, "next": {"type": "string"},
    "actions": {"type": "array", "maxItems": 6, "items": {"type": "object", "properties": {
        "action": {"type": "string", "enum": KINDS}, "label": {"type": "string"}, "text": {"type": "string"},
        "keys": {"type": "string"}, "app": {"type": "string"}, "url": {"type": "string"}, "dy": {"type": "integer"},
        "seconds": {"type": "number"}, "element": {"type": "integer"}, "summary": {"type": "string"},
        "success": {"type": "boolean"}, "risky": {"type": "boolean"}}, "required": ["action"]}}},
    "required": ["check", "complete", "next", "actions"]}
SYSTEM_PROMPT = SYSTEM


def page_facts(kind, i):
    page = {"cold": 1000 + i, "newpage": 2 * i + 3, "tail": 1}[kind]
    _, lines = _elements(page)
    labels = [m for l in lines for m in re.findall(r'(?:text|label)="([^"]*)"', l)]
    rows, cur = [], {}
    for l in lines:
        m = re.search(r'text="([^"]*· (Nonstop|1 stop))"', l)
        if m:
            cur = {"nonstop": m.group(2) == "Nonstop"}
        m = re.search(r'text="\$(\d+)"', l)
        if m and cur:
            cur["price"] = int(m.group(1))
        m = re.search(r'text="Select flight (\d)"', l)
        if m and cur:
            rows.append(dict(cur, k=int(m.group(1)))); cur = {}
    ns = [r for r in rows if r["nonstop"]]
    best = min(ns, key=lambda r: r["price"])["k"] if ns else None
    return labels, best


def build(variant, kind, i):
    m = messages(kind, i)
    fmt = prefill = None
    if variant == "fmt_check":
        fmt = CHECK_SCHEMA
    elif variant == "fmt_wrap":
        fmt = WRAP_SCHEMA
    elif variant == "prefill":
        prefill = '{"check":'
    elif variant in WORDING:
        how, *args = WORDING[variant]
        if how == "sys_replace":
            assert args[0] in m[0]["content"]
            m[0] = dict(m[0], content=m[0]["content"].replace(*args, 1))
        elif how == "sys_append":
            m[0] = dict(m[0], content=m[0]["content"] + "\n" + args[0])
        else:
            m[2] = dict(m[2], content=m[2]["content"] + "\n\n" + args[0])
    return m, fmt, prefill


def as_lines(variant, text, prefill):
    if prefill:
        return prefill + text
    if variant == "fmt_wrap":
        try:
            o = json.loads(text)
        except Exception:
            return text
        acts = o.pop("actions", []) or []
        return "\n".join([json.dumps(o)] + [json.dumps(a) for a in acts])
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--variants", default="base,fmt_check,fmt_wrap,prefill,w_line1,w_end_sys,w_end_user")
    ap.add_argument("--kinds", default="cold,newpage,tail")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--num-ctx", type=int, default=16384)
    a = ap.parse_args()
    rec = writer(a.out)
    trials = writer(a.out.replace(".jsonl", "_trials.jsonl"))
    base_first = {}
    for variant in a.variants.split(","):
        # Unload between variants: Ollama keeps several cached prompt slots, and base / fmt_* / prefill send the same
        # messages, so a later variant would otherwise find whole prompts cached and look faster than it is.
        unload_all()
        chat2([{"role": "user", "content": "hi"}], num_predict=1, num_ctx=a.num_ctx)
        for kind in a.kinds.split(","):
            m, fmt, pre = build(variant, kind, 999)
            chat2(m, fmt=fmt, prefill=pre, num_ctx=a.num_ctx)  # warm-up, not recorded
            s0, rows = snapshot(), []
            for i in range(a.n):
                m, fmt, pre = build(variant, kind, i)
                r = chat2(m, fmt=fmt, prefill=pre, num_ctx=a.num_ctx)
                labels, best = page_facts(kind, i)
                full = as_lines(variant, r["text"], pre)
                sc = score(full, labels, cut=r["done_reason"] == "length")
                first = next((x for x in sc["actions"]), None)
                if variant == "base":
                    base_first[(kind, i)] = first
                picks = [int(x.split()[-1].split(":")[0]) for x in sc["actions"]
                         if x.startswith("click:Select flight")]
                row = dict(variant=variant, kind=kind, i=i, ttft_ms=round(r["ttft_ms"]), total_ms=round(r["total_ms"]),
                           prompt_tokens=r["prompt_tokens"], out_tokens=r["out_tokens"], done=r["done_reason"],
                           first_action=first, agree=(first == base_first.get((kind, i))) if base_first else None,
                           pick=picks[0] if picks else None, best=best, text=full[:400], **sc)
                trials(**row)
                rows.append(row)
            s1 = snapshot()
            picked = [r for r in rows if r["pick"] is not None]
            s = dict(variant=variant, kind=kind, n=a.n, num_ctx=a.num_ctx,
                     check_first=sum(r["check_first"] for r in rows), usable=sum(r["usable"] for r in rows),
                     bad_lines=sum(r["bad"] for r in rows), off_page=sum(len(r["off_page"]) for r in rows),
                     acts=sum(bool(r["actions"]) for r in rows), complete=sum(r["complete"] for r in rows),
                     agree=sum(bool(r["agree"]) for r in rows) if base_first else None,
                     picks=len(picked), picks_best=sum(r["pick"] == r["best"] for r in picked),
                     cut=sum(r["done"] == "length" for r in rows),
                     ttft_ms=summ([r["ttft_ms"] for r in rows]), total_ms=summ([r["total_ms"] for r in rows]),
                     prompt_tokens=summ([r["prompt_tokens"] for r in rows]),
                     out_tokens=summ([r["out_tokens"] for r in rows]),
                     load_start=s0["load"], load_end=s1["load"], free_pct=[s0["mem_free_pct"], s1["mem_free_pct"]],
                     swap_gb=[s0["swap_used_gb"], s1["swap_used_gb"]], ollama_ps=s1["ollama_ps"])
            rec(**s)
            print(json.dumps({k: v for k, v in s.items() if k != "ollama_ps"}), flush=True)


if __name__ == "__main__":
    main()
