"""The local task server: serves the benchmark pages and collects the events they report.

Ground truth for a benchmark must come from the task, never from the agent saying it succeeded. Each page POSTs
every meaningful event (a move, a reaction, a submission) to /report with the run id it was opened with; the
harness reads those reports back to score the run. It binds to 127.0.0.1 on an ephemeral port, needs only the
standard library, and serves nothing but the files in pages/.

A run may register a validator (`expect`): the server applies it to every report of that run as it arrives and
stores the verdict under "check", so expected values (the form task) are checked server-side and never reach the
page the agent is reading.
"""

from __future__ import annotations

import json
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlencode, urlparse

PAGES_DIR = Path(__file__).parent / "pages"
MAX_BODY = 64 * 1024
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8"}

Report = dict
Validator = Callable[[Report], "dict | None"]


class _Server(ThreadingHTTPServer):
    # The default listen backlog of 5 resets connections when a page reports a burst of events (a whack hit, the
    # next target, a status...); Chrome then retries seconds later, or the report is lost.
    request_queue_size = 256
    daemon_threads = True


def _order(r: Report) -> tuple[float, int]:
    return float(r.get("wall") or 0.0), int(r.get("seq") or 0)


class TaskServer:
    def __init__(self, pages_dir: Path = PAGES_DIR, host: str = "127.0.0.1", port: int = 0):
        self.pages_dir = pages_dir.resolve()
        self._reports: dict[str, list[Report]] = {}
        self._last_seen: dict[str, float] = {}
        self._validators: dict[str, Validator] = {}
        self._cond = threading.Condition()
        self._httpd = _Server((host, port), _handler_for(self))
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "TaskServer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._httpd.serve_forever, name="bench-server", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        if self._thread is not None:
            self._httpd.shutdown()
            self._thread.join(timeout=5)
            self._thread = None
        self._httpd.server_close()

    def __enter__(self) -> "TaskServer":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    def url(self, page: str, **params: object) -> str:
        query = urlencode({k: v for k, v in params.items() if v is not None})
        return f"{self.base_url}/{page}" + (f"?{query}" if query else "")

    def expect(self, run_id: str, validator: Validator) -> None:
        with self._cond:
            self._validators[run_id] = validator

    def add(self, run_id: str, report: Report) -> Report:
        """Store one report (from a page, or a synthetic one from the harness such as request_start)."""
        report = dict(report, run=run_id, received=time.time())
        validator = self._validators.get(run_id)
        if validator is not None:
            check = validator(report)
            if check is not None:
                report["check"] = check
        with self._cond:
            self._reports.setdefault(run_id, []).append(report)
            self._last_seen[run_id] = time.monotonic()
            self._cond.notify_all()
        return report

    def reports(self, run_id: str) -> list[Report]:
        with self._cond:
            return sorted(self._reports.get(run_id, []), key=_order)

    def runs(self) -> list[str]:
        with self._cond:
            return list(self._reports)

    def wait(self, run_id: str, predicate: Callable[[list[Report]], bool], timeout: float,
             idle: float | None = None) -> bool:
        """Wait until predicate(reports) is true. False on timeout, or after `idle` seconds without a new report."""
        start = time.monotonic()
        deadline = start + max(0.0, timeout)
        with self._cond:
            while True:
                if predicate(sorted(self._reports.get(run_id, []), key=_order)):
                    return True
                now = time.monotonic()
                if now >= deadline:
                    return False
                if idle is not None and now - max(start, self._last_seen.get(run_id, start)) >= idle:
                    return False
                self._cond.wait(min(0.2, deadline - now))


def _handler_for(server: TaskServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def _send(self, status: int, body: bytes = b"", content_type: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self) -> None:
            url = urlparse(self.path)
            if url.path == "/reports":
                run = parse_qs(url.query).get("run", [""])[0]
                return self._send(HTTPStatus.OK, json.dumps(server.reports(run)).encode())
            name = url.path.lstrip("/") or "index.html"
            path = (server.pages_dir / name).resolve()
            if path.parent != server.pages_dir or path.suffix not in CONTENT_TYPES or not path.is_file():
                return self._send(HTTPStatus.NOT_FOUND, b'{"error": "not found"}')
            self._send(HTTPStatus.OK, path.read_bytes(), CONTENT_TYPES[path.suffix])

        def do_POST(self) -> None:
            if urlparse(self.path).path != "/report":
                return self._send(HTTPStatus.NOT_FOUND, b'{"error": "not found"}')
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > MAX_BODY:
                return self._send(HTTPStatus.BAD_REQUEST, b'{"error": "bad length"}')
            try:
                report = json.loads(self.rfile.read(length))
            except ValueError:
                return self._send(HTTPStatus.BAD_REQUEST, b'{"error": "bad json"}')
            if not isinstance(report, dict) or not isinstance(report.get("run"), str) or not report["run"] \
                    or not isinstance(report.get("type"), str):
                return self._send(HTTPStatus.BAD_REQUEST, b'{"error": "need run and type"}')
            server.add(report["run"], report)
            self._send(HTTPStatus.NO_CONTENT)

    return Handler
