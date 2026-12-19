"""wingman [--task NAME] [--model ID] ["request"]. With no request, a session stays up and takes request after request."""

import argparse
import sys
import threading

from wingman import lib
from wingman.loop import Loop, task_folder


def main() -> None:
    ap = argparse.ArgumentParser(prog="wingman")
    ap.add_argument("request", nargs="?")
    ap.add_argument("--task")
    ap.add_argument("--model", default="openai/gpt-6.3-astra")
    a = ap.parse_args()
    loop = Loop(a.model, task_folder(a.task) if a.task else None)
    try:
        if a.request:
            print(loop.run(a.request))
            return
        def typed() -> None:
            for line in sys.stdin:
                if line.strip():
                    loop.send(line.strip())
        threading.Thread(target=typed, daemon=True).start()
        loop.serve()
    except KeyboardInterrupt:
        if loop.program:
            loop.program.stop()
        lib.release_all()
        print("stopped")


if __name__ == "__main__":
    main()
