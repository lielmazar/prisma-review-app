"""Local development server: serves web/ and the API with a folder store and pretend users.

  python -m backend.dev_server --data data --port 8000

No sign-in: the page offers a user picker, and the chosen user travels in the X-Dev-User
header. The MCP endpoint (/mcp) takes "Authorization: Bearer dev-rater:<name>" as a pretend AI rater
account. Never expose this server to a network.
"""
import argparse
import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import app, mcp
from .store import LocalStore


class DevRunner:
    """No CodeBuild locally: the Run button says so, and nothing is ever running."""

    def start(self, item, argv):
        raise app.HttpError(501, "running pipeline commands needs the AWS stack; locally: python -m pipeline " + " ".join(argv))

    def status(self, ids):
        return {}


app.RUNNER = DevRunner()

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
DEV_USERS = {
    "liel@example.org": {"researcher": True},
    "reviewer2@example.org": {"researcher": True},
}


def make_handler(store):
    class H(BaseHTTPRequestHandler):
        def _send(self, status, body, ctype):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _api(self, method):
            u = urlparse(self.path)
            email = self.headers.get("X-Dev-User", "")
            if email not in DEV_USERS:
                return self._send(401, json.dumps({"error": "pick a dev user"}), "application/json")
            user = {"sub": email.split("@")[0], "email": email, **DEV_USERS[email]}
            n = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            query = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                res = app.dispatch(store, user, method, u.path, query, body)
            except app.HttpError as e:
                return self._send(e.status, json.dumps({"error": e.msg}), "application/json")
            if isinstance(res, str):
                return self._send(200, res, "text/csv; charset=utf-8")
            self._send(200, json.dumps(res), "application/json")

        def _mcp(self, method):
            authz = self.headers.get("authorization", "")
            if not authz.startswith("Bearer dev-rater:"):
                return self._send(401, json.dumps({"error": "use Bearer dev-rater:<name>"}), "application/json")
            name = authz.split(":", 1)[1].strip()
            n = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(n).decode("utf-8") if n else ""
            headers = {k.lower(): v for k, v in self.headers.items()}
            status, h, out = mcp.handle_http(store, {"sub": "ai-dev-" + name, "label": name}, method, headers, body)
            data = out.encode("utf-8")
            self.send_response(status)
            for k, v in h.items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if urlparse(self.path).path == "/mcp":
                return self._mcp("POST")
            self._send(404, "{}", "application/json")

        def do_DELETE(self):
            if urlparse(self.path).path == "/mcp":
                return self._mcp("DELETE")
            self._send(404, "{}", "application/json")

        def do_GET(self):
            path = urlparse(self.path).path
            if path == "/mcp":
                return self._mcp("GET")
            if path.startswith("/api/"):
                return self._api("GET")
            if path == "/config.js":
                cfg = {"mode": "dev", "devUsers": list(DEV_USERS)}
                return self._send(200, "window.APP_CONFIG = " + json.dumps(cfg) + ";", "application/javascript")
            f = os.path.normpath(os.path.join(WEB, path.lstrip("/") or "index.html"))
            if not f.startswith(WEB) or not os.path.isfile(f):
                f = os.path.join(WEB, "index.html")
            with open(f, "rb") as fh:
                self._send(200, fh.read(), mimetypes.guess_type(f)[0] or "application/octet-stream")

        def do_PUT(self):
            self._api("PUT")

        def log_message(self, *a):
            pass

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(LocalStore(a.data)))
    print(f"dev server on http://127.0.0.1:{a.port}  (data: {os.path.abspath(a.data)})")
    srv.serve_forever()


if __name__ == "__main__":
    main()
