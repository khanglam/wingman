"""wingman [live] opens the app: the window, the menu-bar icon and a session that takes request after request.
wingman [--task NAME] [--model ID] "request" does one task in the terminal. --terminal: a session on stdin."""

import argparse
import sys
import threading

from wingman import lib
from wingman.loop import Loop, task_folder


def main() -> None:
    ap = argparse.ArgumentParser(prog="wingman")
    ap.add_argument("request", nargs="?")
    ap.add_argument("--task")
    ap.add_argument("--model", default="openai/gpt-6.2-sol")
    ap.add_argument("--terminal", action="store_true")
    a = ap.parse_args()
    loop = Loop(a.model, task_folder(a.task) if a.task else None)
    try:
        if a.request and a.request != "live":
            answer = loop.run(a.request)
            # The model may send usage after the finish tool. Only batch mode waits.
            totals = loop.meter.snapshot(timeout=0 if loop.halt.is_set() else 3)
            if totals["pending"]:
                loop.log.emit("usage_incomplete", **totals)
            print(answer)
            return
        if not a.terminal:
            from wingman import window
            window.run(loop)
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
        lib.close_opened()
        print("stopped")


if __name__ == "__main__":
    main()
