"""The models on this Mac's Ollama: where they are on disk, deleting one, and pulling one. No AppKit.

Where: Ollama keeps a manifest per tag (a small JSON naming its blobs) under the models folder, which is
$OLLAMA_MODELS or ~/.ollama/models: manifests/registry.ollama.ai/<namespace>/<model>/<tag>, and since 0.40 also
manifests-v2/ollama.com/... (the namespace is "library" for a name without one). The blobs are shared between tags
by digest, so deleting a tag frees only the blobs no other tag uses; Ollama's own DELETE /api/delete removes the tag
and the blobs left unused.

Pulling: there is no searchable JSON list of the library (ollama.com/search is a web page; /api/search is a 404), so a
tag is typed and checked against the registry's manifest (GET registry.ollama.ai/v2/<ns>/<model>/manifests/<tag>),
which also gives its size for the disk-space check. POST /api/pull streams progress per blob; closing the connection
stops the pull (Ollama keeps what it downloaded and resumes from there next time).
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from wingman.config import LOCAL_HOSTS

REGISTRY = "https://registry.ollama.ai"
MANIFEST_TYPE = "application/vnd.docker.distribution.manifest.v2+json"
DEFAULT_BASE = "http://localhost:11434"
FREE_MARGIN = 2_000_000_000  # bytes left free after a pull


def models_dir() -> Path:
    return Path(os.environ.get("OLLAMA_MODELS") or "~/.ollama/models").expanduser()


def split_tag(tag: str) -> tuple[str, str, str, str]:
    """(host, namespace, model, tag) of an Ollama name: "qwen4:35b" -> ("registry.ollama.ai", "library", "qwen4",
    "35b"); "hf.co/org/m:q4" keeps its host; no tag is "latest"."""
    name, version = tag, "latest"
    if ":" in tag.rsplit("/", 1)[-1]:
        name, version = tag.rsplit(":", 1)
    parts = name.split("/")
    host = parts.pop(0) if len(parts) == 3 else "registry.ollama.ai"
    namespace = parts.pop(0) if len(parts) == 2 else "library"
    return host, namespace, parts[0], version


def manifest_path(tag: str, root: Path | None = None) -> Path | None:
    """The tag's manifest file on disk, or None when there is none to show."""
    root = root or models_dir()
    host, namespace, model, version = split_tag(tag)
    candidates = [root / "manifests" / host / namespace / model / version]
    if host == "registry.ollama.ai":
        candidates.insert(0, root / "manifests-v2" / "ollama.com" / namespace / model / version)
    return next((p for p in candidates if p.is_file()), None)


def manifests(root: Path | None = None) -> dict[str, dict[str, int]]:
    """{tag: {blob digest: size}} for every tag on disk (unreadable manifests are left out)."""
    root = root or models_dir()
    out: dict[str, dict[str, int]] = {}
    for top in ("manifests", "manifests-v2"):
        base = root / top
        for path in base.rglob("*") if base.is_dir() else ():
            parts = path.relative_to(base).parts
            if not path.is_file() or len(parts) != 4:
                continue
            host, namespace, model, version = parts
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            blobs = {b["digest"]: int(b.get("size") or 0) for b in [data.get("config") or {}, *(data.get("layers") or [])]
                     if isinstance(b, dict) and b.get("digest")}
            name = model if namespace == "library" else f"{namespace}/{model}"
            if host not in ("registry.ollama.ai", "ollama.com"):
                name = f"{host}/{name}"
            out.setdefault(f"{name}:{version}", {}).update(blobs)
    return out


@dataclass
class DeletePlan:
    """What deleting a local tag would do, for the confirmation sheet."""

    tag: str
    size: int                    # bytes the tag takes (its blobs)
    freed: int                   # bytes deleting it frees (blobs no other tag uses)
    shared_with: list[str] = field(default_factory=list)   # other tags that share some of its blobs
    profiles: list[str] = field(default_factory=list)      # models in the list that run it
    roles: list[str] = field(default_factory=list)         # "the Careful brain (qwen4-think)": blocks the delete

    @property
    def blocked(self) -> bool:
        return bool(self.roles)


def plan_delete(tag: str, size: int, s, prefs, disk: dict[str, dict[str, int]] | None = None) -> DeletePlan:
    """Who uses `tag` (models in the list that run it, roles that use those) and how much deleting it frees.
    `size` is what Ollama reports; the blob sharing comes from the manifests on disk (`disk`, else read)."""
    from wingman.model_list import in_use

    disk = manifests() if disk is None else disk
    names = {tag, tag.removesuffix(":latest")}
    profiles = sorted(n for n, p in s.models.items() if p.provider == "ollama" and urlsplit(p.base_url).hostname
                      in LOCAL_HOSTS and (p.model in names or f"{p.model}:latest" in names))
    roles = [f"{who} ({n})" for n in profiles for who in in_use(s, prefs, n)]
    mine = disk.get(tag) or disk.get(f"{tag}:latest") or {}
    others = {t: b for t, b in disk.items() if t not in names and t != f"{tag}:latest"}
    shared = {d for b in others.values() for d in b} & set(mine)
    shared_with = sorted(t for t, b in others.items() if set(b) & set(mine))
    freed = sum(n for d, n in mine.items() if d not in shared) if mine else size
    return DeletePlan(tag, size or sum(mine.values()), freed, shared_with, profiles, roles)


def _client(timeout):
    from wingman import net

    return net.http_client(timeout=timeout)


def delete(tag: str, base: str = DEFAULT_BASE, send: Callable | None = None) -> str:
    """DELETE /api/delete for `tag`. "" when Ollama deleted it, else what went wrong."""
    try:
        if send is None:
            with _client(30.0) as http:
                r = http.request("DELETE", f"{base.rstrip('/')}/api/delete", json={"model": tag})
                status, body = r.status_code, r.text
        else:
            status, body = send(tag)
    except Exception as e:  # noqa: BLE001 - said in the window
        return f"Ollama did not answer ({e}). Is it running?"
    if status == 200:
        return ""
    try:
        said = json.loads(body).get("error") or body
    except ValueError:
        said = body
    return f"Ollama could not delete {tag}: {str(said)[:200]}"


def registry_size(tag: str, get: Callable | None = None) -> tuple[int | None, str]:
    """(bytes to download, "") from the registry's manifest, or (None, why not): "no such model" for a tag the
    registry does not know, or a network problem (the pull may still work; it is then not checked)."""
    host, namespace, model, version = split_tag(tag)
    if host != "registry.ollama.ai":
        return None, ""  # another registry (hf.co): not checked here, Ollama will say
    url = f"{REGISTRY}/v2/{namespace}/{model}/manifests/{version}"
    try:
        if get is None:
            from wingman import net

            r = net.get(url, headers={"Accept": MANIFEST_TYPE}, timeout=15.0)
            status, data = r.status_code, (r.json() if r.status_code == 200 else {})
        else:
            status, data = get(url)
    except Exception as e:  # noqa: BLE001
        return None, f"Could not check it at registry.ollama.ai ({e}); pulling may still work."
    if status == 404:
        return None, f"Ollama's library has no model “{tag}”. Check the name and tag on ollama.com/library."
    if status != 200:
        return None, f"registry.ollama.ai answered HTTP {status}; pulling may still work."
    blobs = [data.get("config") or {}, *(data.get("layers") or [])]
    return sum(int(b.get("size") or 0) for b in blobs if isinstance(b, dict)), ""


def space_problem(size: int | None, free: int | None = None) -> str:
    """"" when `size` bytes fit on the models disk with a margin left, else what is short."""
    if not size:
        return ""
    if free is None:
        root = models_dir()
        free = shutil.disk_usage(root if root.exists() else Path.home()).free
    if size + FREE_MARGIN <= free:
        return ""
    from wingman.settings_model import size_text

    return f"Not enough disk space: it needs {size_text(size)} and {size_text(free)} is free."


@dataclass
class Progress:
    status: str = ""       # Ollama's words: "pulling manifest", "pulling 884457e7…", "verifying sha256 digest"
    completed: int = 0     # bytes, over every blob seen so far
    total: int = 0
    rate: float = 0.0      # bytes per second, over the last few seconds

    def words(self) -> str:
        from wingman.settings_model import size_text

        if not self.total:
            return self.status.capitalize() or "Starting…"
        speed = f" · {size_text(int(self.rate))}/s" if self.rate else ""
        return f"{size_text(self.completed)} of {size_text(self.total)}{speed}"


def pull(tag: str, on_progress: Callable[[Progress], None], cancel: threading.Event, base: str = DEFAULT_BASE,
         lines: Callable | None = None, clock: Callable[[], float] = time.monotonic) -> str:
    """POST /api/pull, streamed. Calls on_progress as it goes; returns "" when done, "cancelled", or the error.
    `lines(tag)` yields the NDJSON lines (a seam for tests)."""
    blobs: dict[str, tuple[int, int]] = {}
    progress = Progress()
    window: list[tuple[float, int]] = []

    def stream():
        with _client(None) as http, http.stream("POST", f"{base.rstrip('/')}/api/pull",
                                                 json={"model": tag, "stream": True}) as r:
            if r.status_code >= 400:
                r.read()
                yield json.dumps({"error": f"HTTP {r.status_code}: {r.text[:200]}"})
                return
            yield from r.iter_lines()

    try:
        for line in (lines or (lambda _: stream()))(tag):
            if cancel.is_set():
                return "cancelled"  # leaving the stream closes the connection, which stops Ollama's pull
            if not line.strip():
                continue
            obj = json.loads(line)
            if obj.get("error"):
                return f"Ollama could not pull {tag}: {obj['error']}"
            progress.status = str(obj.get("status") or "")
            if obj.get("digest") and obj.get("total"):
                blobs[obj["digest"]] = (int(obj.get("completed") or 0), int(obj["total"]))
                progress.completed = sum(c for c, _ in blobs.values())
                progress.total = sum(t for _, t in blobs.values())
                now = clock()
                window = [(t, c) for t, c in window if now - t <= 5.0] + [(now, progress.completed)]
                span = window[-1][0] - window[0][0]
                progress.rate = (window[-1][1] - window[0][1]) / span if span > 0 else 0.0
            on_progress(progress)
            if progress.status == "success":
                return ""
    except Exception as e:  # noqa: BLE001 - said in the sheet
        return "cancelled" if cancel.is_set() else f"The pull stopped: {e}"
    return "cancelled" if cancel.is_set() else f"The pull of {tag} ended before Ollama said it was done."
