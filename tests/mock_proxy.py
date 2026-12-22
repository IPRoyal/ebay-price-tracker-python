"""A tiny local HTTP proxy for offline tests.

It answers plain-HTTP proxy requests itself (it never connects anywhere),
asks for credentials with a 407 when they're missing, and echoes what it
received as JSON so tests can check the client's proxy settings.

Tests can queue canned responses (status, content type, body). The proxy
sends those first, in order, then goes back to echoing.
"""

from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _Handler(BaseHTTPRequestHandler):
    server_version = "MockProxy/1.0"

    def log_message(self, *args):  # keep test output quiet
        pass

    def do_GET(self):
        auth = self.headers.get("Proxy-Authorization")
        if not auth:
            self.send_response(407)
            self.send_header("Proxy-Authenticate", 'Basic realm="mock"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        scheme, _, encoded = auth.partition(" ")
        decoded = base64.b64decode(encoded).decode("utf-8") if scheme == "Basic" else ""
        username, _, password = decoded.partition(":")
        record = {
            "url": self.path,
            "username": username,
            "password": password,
            "user_agent": self.headers.get("User-Agent"),
            "cookie": self.headers.get("Cookie"),
        }
        self.server.seen.append(record)

        if self.server.queued:
            status, content_type, payload, headers = self.server.queued.pop(0)
        else:
            status, content_type, payload, headers = 200, "application/json", json.dumps(record).encode(), {}
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)


class MockProxy:
    def __init__(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.seen = []
        self.server.queued = []
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    @property
    def seen(self) -> list:
        return self.server.seen

    def queue(self, status: int, body: bytes, content_type: str = "text/html", headers: dict | None = None) -> None:
        """Send this response to the next request instead of the echo."""
        self.server.queued.append((status, content_type, body, headers or {}))

    def url(self, username: str, password: str) -> str:
        return f"http://{username}:{password}@127.0.0.1:{self.port}"

    def __enter__(self) -> "MockProxy":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
