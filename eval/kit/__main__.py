"""uv run python -m eval.kit <test> ...   (the guide: docs/model-evaluation.md)

A model is a candidate as PROVIDER + MODEL ID, given on the command line (--provider P --model ID); the kit keeps no
list of a provider's models. `list --candidate P:ID ...` prints the tests that apply to each candidate.

  list [--candidate P:ID ...] the tests, the providers, and the commands for each candidate
  machine                     the machine record every result carries (chip, RAM, macOS, Ollama's loaded models)
  frames OUT_DIR              write the synthetic reaction frames and print their fingerprints
  tls HOST [HOST ...]         is HTTPS to these hosts inspected here? (a handshake only, no request is sent)
  react    ...                (a) Reactive Model, local: decide, sim, robust, rolling, breakdown (MLX, Ollama)
  hosted   ...                (b) Reactive Model, hosted: timing, sim, realtime, realtime-sim, floor
  pointing ...                (c) pointing: run (any provider), ground (local grounding models), report
  decide   ...                (d) the decision set: 106 cases, scored as the realmodel test
  page     ...                (e) the live reaction page through the engine (opens a window; local models only)
  first-action ...            (f) request -> first action, speech -> first action (configured profiles, fake app)
  planner  ...                (g) Planner Model: step on a synthetic page; fit beside a Reactive Model
  replay   ...                (h) recorded Planner prompts on the local Planner (local only)

Every hosted call goes through Wingman's spend ledger (the owner's hourly and daily caps) and the run's own
--max-spend / --max-calls, refuses an inspected or blocked host, and carries only synthetic or recorded-for-eval
inputs (never a live screen capture, never anything from ~/.wingman/runs).
"""

from __future__ import annotations

import argparse
import json
import sys

from . import decide_set, hosted, planner, pointing, react_local, replay, wrappers
from .common import machine

# (test, what it measures, providers it takes, the command for a candidate {p} {m})
TESTS = [
    ("react decide|sim|robust", "Reactive Model, local: decision latency and correctness, simulated reaction, "
     "robustness, on synthetic frames", {"mlx", "ollama"},
     "react decide --provider {p} --model {m} --mode {mode} --sizes 256,crop64 --reps 5"),
    ("hosted timing|sim", "Reactive Model, hosted: per-request latency per frame size; simulated reaction",
     {"openai", "openrouter", "anthropic", "google", "ollama-cloud", "ollama"},
     "hosted timing --provider {p} --models {m} --n 24"),
    ("hosted realtime|realtime-sim", "Reactive Model over an OpenAI Realtime socket (realtime models only)", {"openai"},
     "hosted realtime --model {m}"),
    ("pointing run", "pointing on synthetic frames: raw, grids, coarse-to-fine, set-of-marks",
     {"openai", "openrouter", "anthropic", "google", "ollama-cloud", "ollama", "mlx"},
     "pointing run aim raw 768 --provider {p} --model {m} --n 80"),
    ("pointing ground", "local grounding models with their own prompt formats (holo4b, holo08b, offstage)",
     {"mlx"}, "pointing ground OUT_DIR holo4b aim:raw:768 --n 80"),
    ("decide", "the 106-case decision set, scored as the realmodel test",
     {"openai", "openrouter", "anthropic", "google", "ollama-cloud", "ollama", "mlx"},
     "decide --provider {p} --model {m}"),
    ("planner step", "a Planner step on a synthetic page: first token / total (cold, new page, tail), check line, "
     "usable reply", {"openai", "openrouter", "anthropic", "google", "ollama-cloud", "ollama"},
     "planner step --provider {p} --model {m} --n 20"),
    ("planner fit", "a local Planner's memory and swap alone and beside a Reactive Model", {"ollama"},
     "planner fit --model {m} --reactive mlx-community/Holo-3.1-4B-4bit"),
]
OTHER = [
    ("decide --realmodel | --profile NAME", "the decision set through the product's own client (configured profile)"),
    ("replay select|variant|brain|table", "recorded Planner prompts on the local Planner (qwen3-vl-fast profile)"),
    ("page", "the live reaction page through the engine (Holo, LFM; opens a window: --yes-window)"),
    ("first-action", "request / speech to first action with the configured profiles (fake app)"),
]


def cmd_list(a):
    from .providers import PROVIDERS, price_of

    print("Tests (candidates are PROVIDER:MODEL_ID, given by you):\n")
    for name, what, provs, _ in TESTS:
        print(f"  {name:32} {what}\n  {'':32} providers: {', '.join(sorted(provs))}")
    for name, what in OTHER:
        print(f"  {name:32} {what}")
    print("\nProviders: " + ", ".join(f"{k} ({'local' if v.local else v.host})" for k, v in PROVIDERS.items()))
    for cand in a.candidate:
        pid, _, model = cand.partition(":")
        if pid not in PROVIDERS or not model:
            raise SystemExit(f"candidate {cand!r}: give PROVIDER:MODEL_ID with a provider from the list above")
        local = PROVIDERS[pid].local
        price = price_of(pid, model)
        how = "local, no cost" if local else (f"hosted, ${price[0]}/${price[1]} per 1M tokens" if price else
                                              "hosted, price unknown: add --price IN,OUT to every command")
        print(f"\n{pid}:{model}  ({how})")
        for name, _, provs, cmd in TESTS:
            if pid in provs:
                mode = "prefix,logit,gen" if pid == "mlx" else "gen,tok1"
                line = cmd.format(p=pid, m=model, mode=mode) + ("" if price else " --price IN,OUT")
                print(f"  {name:32} uv run python -m eval.kit {line}")


def cmd_machine(a):
    print(json.dumps(machine(), indent=1))


def cmd_frames(a):
    from . import frames

    names = frames.write_samples(a.dir)
    print(f"{len(names)} frames in {a.dir}")
    print(json.dumps(frames.fingerprint(), indent=1))


def cmd_tls(a):
    from .providers import blocked_hosts

    from wingman import net

    for host in a.hosts:
        if host.lower() in blocked_hosts():
            print(f"{host}: blocked here (WINGMAN_EVAL_BLOCKED_HOSTS), not contacted")
            continue
        try:
            print(f"{host}: {'INSPECTED' if net.tls_inspected(host) else 'not inspected (public roots verify)'}")
        except Exception as e:  # noqa: BLE001
            print(f"{host}: {type(e).__name__}: {e}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m eval.kit", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("list", help="the tests, the providers, and the commands for each candidate")
    q.add_argument("--candidate", action="append", default=[], metavar="PROVIDER:MODEL_ID")
    q.set_defaults(fn=cmd_list)
    sub.add_parser("machine").set_defaults(fn=cmd_machine)
    q = sub.add_parser("frames")
    q.add_argument("dir")
    q.set_defaults(fn=cmd_frames)
    q = sub.add_parser("tls")
    q.add_argument("hosts", nargs="+")
    q.set_defaults(fn=cmd_tls)
    for mod in (react_local, hosted, pointing, decide_set, wrappers, planner, replay):
        mod.add_parser(sub)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
