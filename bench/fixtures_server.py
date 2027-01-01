"""Serves the two fixture pages on 127.0.0.1, so the accuracy cases in the
benchmark are deterministic and offline."""

from __future__ import annotations

import http.server
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent / "fixtures"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        name = "blocked-200.html" if self.path.startswith("/blocked-200") else "widget-live.html"
        path = HERE / name
        if not path.exists():
            self.send_error(404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        return


def start() -> tuple[str, http.server.ThreadingHTTPServer]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{server.server_address[1]}", server
