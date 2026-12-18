"""Fast path + gate + one classification call. Read-only use of the wingman repo (PYTHONPATH=src).
usage: decide.py PROMPT_FILE MODEL OUT.jsonl [all|gated|ids=1,2,3]   (MODEL=none: gate only, no calls)"""
import json, re, sys, time
from wingman import author
from wingman.live import instant
from wingman.live.demonstration import starts as demo_starts
from wingman.lessons import explicit_lesson

D = "/private/tmp/claude-502/s/461034819459/scratchpad/decide/"
KINDS = ("act", "answer", "about_agent", "teach", "control")

# ---- the no-call table ----
ACK = re.compile(r"(?:yes|yeah|yep|no|ok(?:ay)?|good(?: job)?|great|nice|thanks?(?: you)?|cool|perfect)", re.I)
def fast_path(text: str, task: str) -> tuple[str, str] | None:
    """(kind, why) decided with no model, or None."""
    n = instant.normalize(text)
    c = instant.control_intent(text)
    if c and (task or c != "resume"):
        return "control", f"control word: {c}"
    if demo_starts(text):
        return "teach", "watch me (whole utterance)"
    if explicit_lesson(text):
        return "teach", "remember ... (start)"
    if task and ACK.fullmatch(n):
        return "act", "acknowledgement (no-op)"
    if any(r.match(n) for r in instant.TABLE) or (instant.VERB_LABEL.fullmatch(n) and re.match(r"(?i)(click|press|tap|hit)\b", n)
            and not instant.TASKY.search(n) and len(n.split()) <= 6):
        return "act", "instant table"
    m = instant.OPEN.fullmatch(n)
    if m and (instant.DOMAIN.fullmatch(m.group("name")) or (len(m.group("name").split()) <= 3 and not instant.TASKY.search(n))):
        return "act", "instant open"
    return None

# ---- when the call is needed (no task running) ----
TIMED_EXTRA = re.compile(r"\b(?:every time|each time|as soon as|the moment|the instant)\b", re.I)  # proposed addition to TRIAGE_HINTS[0]
TEACH_HINT = re.compile(r"\b(watch(?:ing)? (?:me|how i|what i)|show you|demonstrate|learn|teach|remember)\b", re.I)
ABOUT_HINT = re.compile(r"\b(stuck|loop(?:ing)?|(?:why|what|how) (?:did|do|are|were|have) you|(?:did|do|have|are|were) you\b|"
                        r"you(?:'re| are| were)\b|what(?: is it)? that you)", re.I)
def gate(text: str, task: str, previous: str) -> str:
    """Why the classification call is needed, or "" (ordinary step request: act, no call)."""
    if task:
        return "a task is running (replaces the told-lesson call)"
    why = author.triage_hint(text, previous) or ("a timed task or a program" if TIMED_EXTRA.search(text) else "")
    if why:
        return why
    if TEACH_HINT.search(text):
        return "teaching words"
    if ABOUT_HINT.search(instant.POLITE.sub("", text)):
        return "about the assistant"
    return ""

def user_text(c: dict) -> str:
    lines = []
    if c["task"]:
        lines.append(f"TASK RUNNING: {c['task']}")
        if c["last"]:
            lines.append("ITS LAST ACTIONS:\n" + "\n".join(f"- {a}" for a in c["last"][-4:]))
    elif c["previous"]:
        lines.append(f"PREVIOUS REQUEST: {c['previous']}")
    else:
        lines.append("TASK RUNNING: none")
    lines.append(f"THE USER SAID: {c['text']}")
    return "\n".join(lines)

def truthy(v):
    return v is True or (isinstance(v, str) and v.strip().lower() in ("true", "yes"))

def parse(reply: str) -> dict:
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S)
    d = author._loose_json(reply) or {}
    k = str(d.get("kind") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if k not in KINDS:
        k = "act"
    return dict(kind=k, timed=truthy(d.get("timed")), ongoing=truthy(d.get("ongoing")), wait=truthy(d.get("wait")),
                goal=str(d.get("goal") or ""), raw=reply.strip()[:300])

def main():
    prompt_file, model, out = sys.argv[1:4]
    which = sys.argv[4] if len(sys.argv) > 4 else "all"
    system = open(prompt_file).read().strip()
    cases = json.load(open(D + "cases.json"))
    client = None
    if model != "none":
        from wingman.config import load_settings
        from wingman.models import make_client
        from dataclasses import replace
        s = load_settings()
        client = make_client(replace(s.profile(model), max_tokens=1000))
        client.complete(system, "TASK RUNNING: none\nTHE USER SAID: open Safari")  # warm the prefix
    ids = set(map(int, which[4:].split(","))) if which.startswith("ids=") else None
    with open(out, "w") as f:
        for c in cases:
            fp = fast_path(c["text"], c["task"])
            g = "" if fp else gate(c["text"], c["task"], c["previous"])
            row = dict(id=c["id"], text=c["text"], fast=fp, gate=g)
            want_call = ids is not None and c["id"] in ids or ids is None and (which == "all" or (which == "gated" and g) or (which == "nonfast" and not fp))
            if client and want_call:
                t = time.perf_counter()
                reply = client.complete(system, user_text(c))
                row["s"] = round(time.perf_counter() - t, 3)
                row.update(parse(reply))
            f.write(json.dumps(row) + "\n"); f.flush()
            print(json.dumps({k: row.get(k) for k in ("id", "fast", "gate", "kind", "timed", "ongoing", "wait", "s", "text")}), flush=True)

if __name__ == "__main__":
    main()
