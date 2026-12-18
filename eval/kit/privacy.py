"""What the kit may send to a hosted model: synthetic inputs and inputs recorded for evaluation, nothing else.

Every image the kit attaches says where it came from (`origin`): "synthetic" (drawn by the kit from a fixed seed) or
"recorded-for-eval" (a file made for the evaluation and kept in the repository). A hosted call refuses any other
origin, an image with none, and a live screen capture ("screen"), before anything is sent.

Recorded prompts in Wingman's run logs (<home>/runs, ~/.wingman/runs) hold what was on the owner's screen. The kit
may replay them on a local model only. Kit code that reads a run log in-process must use `read_input`, which marks
the process: from then on every hosted call in it is refused, whatever its parts say. (Today the only replays are the
`replay` wrappers, whose scripts read the logs in child processes on a profile checked to be local; they mark this
process too.) A text or image part that names a path in the run
logs is refused too.
"""

from __future__ import annotations

from pathlib import Path

ALLOWED = frozenset({"synthetic", "recorded-for-eval"})
_touched: list[str] = []  # why this process may hold private inputs (a run log was read)


class PrivateInput(RuntimeError):
    """A hosted call would carry something that is not synthetic or recorded for evaluation; nothing was sent."""


def run_log_dirs() -> list[Path]:
    dirs = [Path("~/.wingman/runs").expanduser()]
    try:
        from wingman.config import DEFAULT_HOME

        dirs.append(DEFAULT_HOME / "runs")
    except Exception:  # noqa: BLE001 - the kit's own default is enough
        pass
    return [d.resolve() for d in dict.fromkeys(dirs)]


def is_run_log(path) -> bool:
    p = Path(path).expanduser().resolve()
    return any(p == d or d in p.parents for d in run_log_dirs())


def read_input(path, binary: bool = False):
    """Read an input file for a test. A file from the run logs marks the process: no hosted call after it."""
    p = Path(path).expanduser()
    if is_run_log(p):
        mark(f"read {p.name} from Wingman's run logs")
    return p.read_bytes() if binary else p.read_text(encoding="utf-8")


def mark(why: str) -> None:
    if why not in _touched:
        _touched.append(why)


def touched() -> list[str]:
    return list(_touched)


def check_hosted(parts: list[dict], system: str = "") -> None:
    """Before a hosted call: raise PrivateInput unless every part is synthetic or recorded for evaluation."""
    if _touched:
        raise PrivateInput(f"this process has private inputs ({'; '.join(_touched)}): no hosted call is made from "
                           "it. Replay run logs on a local model, in a run of their own.")
    for x in parts:
        if "image" in x and x.get("origin") not in ALLOWED:
            raise PrivateInput(f"an image of origin {x.get('origin')!r} would be sent to a hosted model: only "
                               f"{' or '.join(sorted(ALLOWED))} images may be (never a live screen capture)")
        if "text" in x and x.get("origin") is not None and x["origin"] not in ALLOWED:
            raise PrivateInput(f"a text of origin {x['origin']!r} would be sent to a hosted model")
        if x.get("path") and is_run_log(x["path"]):
            raise PrivateInput(f"{x['path']} is in Wingman's run logs: it is never sent to a hosted model")
    for d in run_log_dirs():
        if str(d) in system or any(str(d) in (x.get("text") or "") for x in parts):
            raise PrivateInput("a prompt that names Wingman's run logs would be sent to a hosted model")
