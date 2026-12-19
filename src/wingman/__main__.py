"""wingman [--task NAME] [--model ID] "request" """

import argparse

from wingman import lib
from wingman.loop import Loop, task_folder


def main() -> None:
    ap = argparse.ArgumentParser(prog="wingman")
    ap.add_argument("request")
    ap.add_argument("--task", default="scratch")
    ap.add_argument("--model", default="openai/gpt-6.3-astra")
    a = ap.parse_args()
    loop = Loop(a.model, task_folder(a.task))
    try:
        print(loop.run(a.request))
    except KeyboardInterrupt:
        if loop.program:
            loop.program.stop()
        lib.release_all()
        print("stopped")


if __name__ == "__main__":
    main()
