"""The screen capture helper: a child process that captures for a Wingman process that cannot capture itself.

macOS 27.2 lets only one process per executable path capture the screen (docs/experiments.md, "Screen capture
from more than one process"). A copy of the interpreter at another path is a different program to the system,
so pixels.CaptureHelper starts this module from such a private copy and asks it for images.

Protocol: one JSON request per line on stdin {"rect": [x, y, w, h] | null, "list": int, "wid": int, "img": int,
"srgb": bool} (the arguments of CGWindowListCreateImage, and whether to convert to sRGB); the reply on stdout is
one JSON line {"ok", "w", "h", "bpr", "n", "err"} followed by n bytes of BGRA pixels. The helper exits when stdin
closes (its parent is gone).
"""

from __future__ import annotations

import json
import sys

_SRGB = None


def image_data(cg, srgb: bool = True) -> tuple[bytes, int, int, int]:
    """(BGRA bytes, width, height, bytes per row) of a captured CGImage. A capture is in the display's colour space
    (sRGB green reads (117, 251, 76) on a Display P3 screen); with srgb=True it is colour-matched by Quartz into an
    sRGB bitmap first, so page colours read back as specified (worst error 3 of 255 measured on nine pure colours)."""
    import Quartz

    if srgb:
        global _SRGB
        if _SRGB is None:
            _SRGB = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
        w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
        ctx = Quartz.CGBitmapContextCreate(None, w, h, 8, w * 4, _SRGB,
                                           Quartz.kCGImageAlphaPremultipliedFirst | Quartz.kCGBitmapByteOrder32Little)
        Quartz.CGContextSetBlendMode(ctx, Quartz.kCGBlendModeCopy)
        Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationNone)
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), cg)
        cg = Quartz.CGBitmapContextCreateImage(ctx)
    return (bytes(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg))), Quartz.CGImageGetWidth(cg),
            Quartz.CGImageGetHeight(cg), Quartz.CGImageGetBytesPerRow(cg))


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
                data, w, h, bpr = image_data(cg, req.get("srgb", True))
                head = {"ok": True, "n": len(data), "w": w, "h": h, "bpr": bpr}
        except Exception as e:  # noqa: BLE001 - reported to the parent
            head, data = {"ok": False, "n": 0, "err": f"{type(e).__name__}: {e}"}, b""
        out.write(json.dumps(head).encode() + b"\n" + data)
        out.flush()


if __name__ == "__main__":
    main()
