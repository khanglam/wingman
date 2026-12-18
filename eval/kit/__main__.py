"""uv run python -m eval.kit <test> ...   (docs/model-evaluation.md)

  machine                     the machine record every result carries (chip, RAM, macOS, Ollama's loaded models)
  frames OUT_DIR              write the synthetic reaction frames and print their fingerprints
  tls HOST [HOST ...]         is HTTPS to these hosts inspected here? (a handshake only, no request is sent)
  react    ...                (a) local reaction (MLX, Ollama)
  hosted   ...                (b) hosted reaction (per request, realtime), spend-capped
  pointing ...                (c) pointing
  decide   ...                (d) the decision prompt regression set
  page     ...                (e) the live reaction page through the engine (opens a window)
  first-action ...            (f) request -> first action, speech -> first action
"""

from __future__ import annotations

import argparse
import json
import sys

from . import decide_set, hosted, pointing, react_local, wrappers
from .common import machine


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
    sub.add_parser("machine").set_defaults(fn=cmd_machine)
    q = sub.add_parser("frames")
    q.add_argument("dir")
    q.set_defaults(fn=cmd_frames)
    q = sub.add_parser("tls")
    q.add_argument("hosts", nargs="+")
    q.set_defaults(fn=cmd_tls)
    for mod in (react_local, hosted, pointing, decide_set, wrappers):
        mod.add_parser(sub)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
