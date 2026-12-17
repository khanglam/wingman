"""The screen capture helper: a child process that captures for a Wingman process that cannot capture itself.

macOS 27.2 lets only one process per executable path capture the screen (docs/experiments.md, "Screen capture
from more than one process"). A copy of the interpreter at another path is a different program to the system,
so pixels.CaptureHelper starts this module from such a private copy and asks it for images.

Protocol: one JSON request per line on stdin {"rect": [x, y, w, h] | null, "list": int, "wid": int, "img": int}
(the arguments of CGWindowListCreateImage); the reply on stdout is one JSON line {"ok", "w", "h", "bpr", "n",
"err"} followed by n bytes of BGRA pixels. The helper exits when stdin closes (its parent is gone).
"""

from __future__ import annotations

import json
import sys


def main() -> None:
    import Quartz

    out = sys.stdout.buffer
    for line in sys.stdin.buffer:
        try:
            req = json.loads(line)
            rect = Quartz.CGRectMake(*req["rect"]) if req.get("rect") else Quartz.CGRectNull
            cg = Quartz.CGWindowListCreateImage(rect, req["list"], req["wid"], req["img"])
            if cg is None:
                head, data = {"ok": True, "n": 0, "w": 0, "h": 0, "bpr": 0}, b""
            else:
                data = bytes(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg)))
                head = {"ok": True, "n": len(data), "w": Quartz.CGImageGetWidth(cg), "h": Quartz.CGImageGetHeight(cg),
                        "bpr": Quartz.CGImageGetBytesPerRow(cg)}
        except Exception as e:  # noqa: BLE001 - reported to the parent
            head, data = {"ok": False, "n": 0, "err": f"{type(e).__name__}: {e}"}, b""
        out.write(json.dumps(head).encode() + b"\n" + data)
        out.flush()


if __name__ == "__main__":
    main()
