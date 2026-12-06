"""A local HTTP/1.1 service that records the TCP connections its clients open and close.

Tests of outbound clients use it to check connection reuse (keep-alive) and
closing, on a real socket, without any remote call.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class LocalHttpService:
    """Answer every GET and POST with ``status`` and ``body``; record connections, cookies and paths."""

    def __init__(self, *, status: int = 200, body: bytes = b"", headers: dict[str, str] | None = None):
        self.connections: set[tuple[str, int]] = set()
        self.closed: set[tuple[str, int]] = set()
        self.cookies: list[str | None] = []
        self.paths: list[str] = []
        self.all_closed = threading.Condition()
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            # One segment per answer (flushed after each request): unbuffered, the
            # body leaves apart from the headers and waits for the client's delayed
            # ACK, about 40 ms per answer on a kept connection.
            wbufsize = -1

            def _answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                service.connections.add(self.client_address)
                service.cookies.append(self.headers.get("Cookie"))
                service.paths.append(self.path)
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = _answer
            do_POST = _answer

            def finish(self):
                super().finish()
                with service.all_closed:
                    service.closed.add(self.client_address)
                    service.all_closed.notify_all()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def wait_all_closed(self, timeout: float = 5.0) -> bool:
        """Wait until every connection a client opened is closed; return whether they are."""
        with self.all_closed:
            return self.all_closed.wait_for(lambda: self.closed >= self.connections, timeout=timeout)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
