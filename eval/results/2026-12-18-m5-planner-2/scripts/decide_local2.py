"""Q2: the decide set on the local qwen3-vl-fast with a structural option, through the previous folder's decide_run.py
unchanged (same cases, scoring, warm-up). The real OllamaClient is used; only its request body is changed:
  json     unchanged: the profile's JSON mode, "format": "json" (today's baseline)
  schema   "format" = a JSON schema: {"kind": one of decide.KINDS, optional booleans timed / ongoing / wait}
  prefill  no format; a trailing assistant message '{"kind": "' that Ollama continues; the reply is prefill + text
usage: decide_local2.py OUT.jsonl json|schema|prefill
"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common2  # noqa: E402,F401  (paths)
import wingman.models as wm  # noqa: E402
from wingman import decide  # noqa: E402

MODE = sys.argv.pop(2)
SCHEMA = {"type": "object", "properties": {"kind": {"type": "string", "enum": list(decide.KINDS)},
                                           "timed": {"type": "boolean"}, "ongoing": {"type": "boolean"},
                                           "wait": {"type": "boolean"}}, "required": ["kind"]}
PREFILL = '{"kind": "'
_make = wm.make_client


def make_client(profile):
    c = _make(profile)
    req, complete = c._request, c.complete

    def _request(*a, **k):
        url, payload = req(*a, **k)
        if MODE == "schema":
            payload["format"] = SCHEMA
        elif MODE == "prefill":
            payload.pop("format", None)
            payload["messages"] = payload["messages"] + [{"role": "assistant", "content": PREFILL}]
        return url, payload

    c._request = _request
    if MODE == "prefill":
        c.complete = lambda *a, **k: PREFILL + complete(*a, **k)
    return c


wm.make_client = make_client
sys.argv = [sys.argv[0], sys.argv[1], "local"]
sys.path.insert(0, common2.PREV)
import decide_run  # noqa: E402
decide_run.main()
