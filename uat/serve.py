"""Serve uat/wickvale and append every /report the page posts to a JSONL file. There is no way to read reports
back over HTTP: they are for the grader only. Usage: serve.py PORT REPORTS.jsonl"""

import json
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).parent / "wickvale"
OUT = Path(sys.argv[2])


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(ROOT), **k)

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.startswith("/report"):
            with OUT.open("a") as f:
                f.write(body.decode("utf-8", "replace").strip() + "\n")
        self.send_response(204)
        self.end_headers()


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
