"""Run:  python3 server.py   (listens on http://127.0.0.1:8000, override with PORT / HOST)."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from alcovia.service import Service

ROOT = Path(__file__).parent
service = Service(ROOT / "data", ROOT / "actions_log.jsonl")


class Handler(BaseHTTPRequestHandler):
    def _send(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self):
        if self.path.split("?")[0].rstrip("/") == "/tools":
            return self._send(200, service.catalogue())
        self._send(404, {"ok": False, "error": {"code": "not_found", "message": "Unknown path."}})

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        try:
            body = self._body()
        except (ValueError, UnicodeDecodeError):
            return self._send(400, {"ok": False, "error": {"code": "invalid_request", "message": "Body is not valid JSON."}})
        if path == "/reset":
            return self._send(200, service.reset())
        if path.startswith("/tools/"):
            result = service.call(path[len("/tools/"):], body)
            return self._send(404 if result.get("error", {}).get("message", "").startswith("Unknown tool") else 200, result)
        self._send(404, {"ok": False, "error": {"code": "not_found", "message": "Unknown path."}})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", 8000))
    print(f"Alcovia tool service on http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
