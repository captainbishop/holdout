"""A paged list of payments. The first request for each page fails with 503."""

import json
import random
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

SIZE = 10
values = random.Random(7)
items = [{"id": n, "lamports": values.randrange(1, 10**12)} for n in range(47)]
refused = {}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/health":
            return self.reply(200, {})
        if url.path != "/payments":
            return self.reply(404, {"error": "not found"})
        page = int(parse_qs(url.query).get("page", ["1"])[0])
        since = refused.setdefault(page, time.monotonic())
        if time.monotonic() - since < 1:
            return self.reply(503, {"error": "try again"}, {"Retry-After": "1"})
        chosen = items[(page - 1) * SIZE:page * SIZE]
        self.reply(200, {"payments": chosen, "next": page + 1 if page * SIZE < len(items) else None})

    def reply(self, status, body, headers={}):
        data = json.dumps(body).encode()
        self.send_response(status)
        for name, value in {"Content-Length": str(len(data)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
